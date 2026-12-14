"""Task 7.1 — async Match Runner.

Runs one single-player match (a user team HOME vs a bundled bot team AWAY) end
to end and persists the result. Invoked asynchronously (`InvocationType="Event"`)
so the browser never blocks; the UI polls the session status.

Lifecycle (Req 6.2):
  starting → in_progress → completed        (or → failed on error)

Flow:
  1. mark the session `in_progress`
  2. build the MatchState: place HOME (player formation) + AWAY (bot formation)
     via engine.formations; map each (team, player_idx) → its runtime ARN
     (player ARNs from af-agents; bot ARNs from the af-bot-teams registration)
  3. run the intro (lifecycle.run_pre_kickoff) then the match
     (match.run_match) with a decide_fn wired to invoke_players (Task 3.8)
  4. persist the ~50 Hz frame stream to S3 and the match record to af-matches
     (Task 7.2 shape); store the frames_ref pointer on the record
  5. mark the session `completed` (or `failed` with a diagnostic reason, Req 6.5)

All I/O (DynamoDB, S3, agent invocation) is injected via a `RunnerDeps` object
so the whole runner is unit-testable offline with stubs.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from engine import constants as c
from engine import formations as F
from engine import lifecycle as L
from engine import match as M
from engine import tick as T
from engine import agent_payload as AP
from engine.state import MatchState

from .match_record import TeamSide, build_match_record


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class RunnerDeps:
    """Injected side-effect surface (real AWS in Lambda; stubs in tests)."""
    # session status: put_session(session_id, patch: dict)
    put_session: Callable[[str, dict], None]
    # persist the final match record item
    put_match: Callable[[dict], None]
    # write the frame stream, return the storage ref (e.g. s3://.../frames.json)
    put_frames: Callable[[str, list], str]
    # invoke_fn(runtime_arn, payload, session_id) -> (text, usage) — Task 3.8 shape
    invoke_fn: Callable[[str, dict, Optional[str]], tuple]
    # persist each agent's raw per-tick reply (ground truth, Req 10.1) -> storage ref.
    # Default no-op so tests/practice can skip it; the Lambda wires it to S3.
    put_raw_replies: Callable[[str, list], str] = lambda _mid, _raw: ""
    # recompute + persist tournament standings after a completed match (Task 10.2).
    # Called with the tournament_id; default no-op for practice matches / tests.
    recompute_standings: Callable[[str], None] = lambda _tid: None
    # poll new coach-chat lines for the match (Task 10.3) -> list of {seq,from,text,ts}.
    # Default returns nothing; the Lambda wires this to the af-matches coach_chat.
    load_coach_chat: Callable[[str], list] = lambda _mid: []


@dataclass
class MatchSpec:
    """What to run: the two teams + their agent runtime ARNs."""
    match_id: str
    session_id: str
    home: TeamSide
    away: TeamSide
    # runtime_arns[(team_id 0|1, player_idx 0..4)] = ARN
    runtime_arns: dict
    tournament_id: str = ""
    owner_id: str = ""          # the player who owns this match (match-history GSI)
    is_practice: bool = True
    collect_snapshots: bool = True


def build_match_state(spec: MatchSpec) -> MatchState:
    """Place both teams in their formations and set the match formations."""
    state = MatchState()
    state.home_formation = spec.home.formation
    state.away_formation = spec.away.formation
    state.players = F.place_all(spec.home.formation, spec.away.formation)
    return state


def run_match_spec(spec: MatchSpec, deps: RunnerDeps) -> dict:
    """Run one match to completion and persist it. Returns the match record.

    Raises on unrecoverable failure AFTER recording the session as `failed`, so
    the async invocation surfaces the error while the user still sees a reason.
    """
    started = time.time()
    deps.put_session(spec.session_id, {
        "session_id": spec.session_id,
        "match_id": spec.match_id,
        "status": "in_progress",
        "updated_at": _now_iso(),
    })

    try:
        state = build_match_state(spec)

        # intro (pre-kickoff countdown + go-live + kickoff) then the match
        lifecycle_events = L.run_pre_kickoff(state)
        base_decide, ctx = T.make_decide_fn(spec.runtime_arns, invoke_fn=deps.invoke_fn)

        # Coach-chat delivery (Task 10.3): before each decision tick, pull any new
        # coach lines and inject them into the HOME team's teamChat so the agents
        # read them next tick (Req 8.3). `_seen` tracks the last delivered seq.
        _seen = {"seq": 0}

        def decide(st, tick):
            for line in deps.load_coach_chat(spec.match_id):
                if int(line.get("seq", 0)) > _seen["seq"]:
                    AP.add_coach_chat(st, c.HOME_TEAM_ID, line)
                    _seen["seq"] = int(line["seq"])
            return base_decide(st, tick)

        engine_record = M.run_match(
            state, decide_fn=decide, collect_snapshots=spec.collect_snapshots,
        )
        engine_record["match_duration_seconds"] = c.MATCH_SECONDS

        # persist frames to S3, keep only a pointer on the DDB item
        snapshots = engine_record.pop("snapshots", [])
        frames_ref = deps.put_frames(spec.match_id, snapshots)

        # persist each agent's raw per-tick reply (ground truth, Req 10.1) to S3,
        # keeping only a pointer on the record so the DDB item stays small. This
        # is what lets an operator inspect exactly what each agent decided.
        raw_replies_ref = deps.put_raw_replies(spec.match_id, ctx.raw_replies)

        completed_at = _now_iso()
        record = build_match_record(
            spec.match_id, spec.home, spec.away,
            engine_record, ctx.tallies,
            tournament_id=spec.tournament_id,
            owner_id=spec.owner_id,
            is_practice=spec.is_practice,
            frames_ref=frames_ref,
            created_at=datetime.fromtimestamp(started, timezone.utc).isoformat(),
            completed_at=completed_at,
        )
        record["lifecycle_event_count"] = len(lifecycle_events)
        record["agent_invocations"] = ctx.invocations
        record["agent_timeouts"] = ctx.timeouts
        record["agent_errors"] = ctx.errors
        if raw_replies_ref:
            record["raw_replies_ref"] = raw_replies_ref
        deps.put_match(record)

        # Recompute tournament standings from the stored matches (Task 10.2) —
        # only for a tournament match; practice matches don't affect standings.
        if spec.tournament_id:
            deps.recompute_standings(spec.tournament_id)

        deps.put_session(spec.session_id, {
            "session_id": spec.session_id,
            "match_id": spec.match_id,
            "status": "completed",
            "result": record["result"],
            "updated_at": completed_at,
        })
        return record

    except Exception as e:  # noqa: BLE001 — record the failure (Req 6.5) then re-raise
        deps.put_session(spec.session_id, {
            "session_id": spec.session_id,
            "match_id": spec.match_id,
            "status": "failed",
            "error": str(e)[:500],
            "updated_at": _now_iso(),
        })
        raise


# ---------------------------------------------------------------------------
# Helpers to assemble a MatchSpec from stored records (used by the Lambda entry).
# ---------------------------------------------------------------------------
def runtime_arn_map(player_agents: list, bot_registration: dict) -> dict:
    """Build the (team_id, player_idx) → ARN map.

    HOME (team 0) = the user's agents (af-agents items: {position, agentArn}).
    AWAY (team 1) = the chosen bot team registration (players: {player_idx,
    runtime_arn}).
    """
    arns: dict = {}
    for a in player_agents:
        pos = a.get("position")
        arn = a.get("agentArn")
        if isinstance(pos, int) and arn:
            arns[(c.HOME_TEAM_ID, pos)] = arn
    for p in bot_registration.get("players", []):
        idx = p.get("player_idx")
        arn = p.get("runtime_arn")
        if isinstance(idx, int) and arn:
            arns[(c.AWAY_TEAM_ID, idx)] = arn
    return arns
