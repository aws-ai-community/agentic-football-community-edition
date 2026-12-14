"""Task 7.1 — Match Runner Lambda entry point.

Invoked asynchronously (`InvocationType="Event"`) by the practice-match trigger
with an event describing the match to run:

  { "match_id", "session_id", "home": {team_id, agents:[{position, agentArn}]},
    "away_bot_key": "aggressive", "tournament_id"? }

It loads the chosen bot team's ARNs from af-bot-teams, resolves the runtime-ARN
map, and runs `run_match_spec` with real AWS-backed deps. boto3 is imported
lazily so the pure runner stays unit-testable without it.
"""

from __future__ import annotations

import json
import os
from typing import Optional

from engine import constants as c
from engine.agentcore_client import invoke_players as _sdk_invoke_players  # noqa: F401

from .match_runner import RunnerDeps, MatchSpec, run_match_spec, runtime_arn_map
from .match_record import TeamSide

SESSIONS_TABLE = os.environ.get("SESSIONS_TABLE", "af-sessions")
MATCHES_TABLE = os.environ.get("MATCHES_TABLE", "af-matches")
STANDINGS_TABLE = os.environ.get("STANDINGS_TABLE", "af-standings")
TEAMS_TABLE = os.environ.get("TEAMS_TABLE", "af-teams")
AGENTS_TABLE = os.environ.get("AGENTS_TABLE", "af-agents")
BOT_TEAMS_TABLE = os.environ.get("BOT_TEAMS_TABLE", "af-bot-teams")
FRAME_BUCKET = os.environ.get("FRAME_BUCKET", "")


def _clients():
    import boto3
    return boto3.resource("dynamodb"), boto3.client("s3")


# Float→Decimal DynamoDB sanitiser (shared with the co-located hub task).
from engine.ddb_util import to_ddb as _to_ddb  # noqa: E402


def _real_deps(ddb, s3) -> RunnerDeps:
    sessions = ddb.Table(SESSIONS_TABLE)
    matches = ddb.Table(MATCHES_TABLE)

    def put_session(session_id: str, patch: dict) -> None:
        # Sanitise floats → Decimal: a session patch can carry `result` scores and
        # other engine-derived numbers that DynamoDB rejects as raw floats.
        sessions.put_item(Item=_to_ddb(patch))

    def put_match(record: dict) -> None:
        # The match record is dense with engine floats (ended_game_time, goal
        # timestamps/positions, nested stats). Convert them all to Decimal, else
        # boto3 raises "Float types are not supported." and the match never
        # persists — leaving the session stuck and the viewer on "Waiting for
        # server" because no completed record / hub frames are ever produced.
        matches.put_item(Item=_to_ddb(record))

    def put_frames(match_id: str, snapshots: list) -> str:
        key = f"matches/{match_id}/frames.json"
        s3.put_object(
            Bucket=FRAME_BUCKET, Key=key,
            Body=json.dumps(snapshots).encode("utf-8"),
            ContentType="application/json",
        )
        return f"s3://{FRAME_BUCKET}/{key}"

    def put_raw_replies(match_id: str, raw_replies: list) -> str:
        # Ground-truth per-tick agent replies (Req 10.1): store next to the
        # frames so an operator can inspect exactly what each agent decided.
        key = f"matches/{match_id}/raw-replies.json"
        s3.put_object(
            Bucket=FRAME_BUCKET, Key=key,
            Body=json.dumps(raw_replies).encode("utf-8"),
            ContentType="application/json",
        )
        return f"s3://{FRAME_BUCKET}/{key}"

    def invoke_fn(runtime_arn: str, payload: dict, session_id: Optional[str]):
        # Single-runtime invoke via the shared SSE client (data plane).
        from engine.agentcore_client import _do_invoke
        return _do_invoke(runtime_arn, payload, session_id)

    def recompute_standings(tournament_id: str) -> None:
        # Reproduce standings from the tournament's completed matches (Task 10.2).
        from . import standings as st
        from boto3.dynamodb.conditions import Key
        standings_table = ddb.Table(STANDINGS_TABLE)

        def load_matches(tid: str) -> list:
            resp = matches.query(
                IndexName="tournament_id-index",
                KeyConditionExpression=Key("tournament_id").eq(tid),
            )
            return resp.get("Items", [])

        def put_standings(tid: str, rows: list) -> None:
            with standings_table.batch_writer() as bw:
                for row in rows:
                    bw.put_item(Item={"tournament_id": tid, **row})

        st.recompute_for_tournament(tournament_id, load_matches, put_standings)

    def load_coach_chat(match_id: str) -> list:
        # Poll the match's coach_chat thread (Task 10.3) for teamChat delivery.
        item = matches.get_item(Key={"match_id": match_id}).get("Item") or {}
        return item.get("coach_chat", []) or []

    return RunnerDeps(
        put_session=put_session, put_match=put_match,
        put_frames=put_frames, put_raw_replies=put_raw_replies,
        invoke_fn=invoke_fn,
        recompute_standings=recompute_standings,
        load_coach_chat=load_coach_chat,
    )


def _load_bot_registration(ddb, bot_key: str) -> dict:
    reg = ddb.Table(BOT_TEAMS_TABLE).get_item(Key={"team_key": bot_key}).get("Item")
    if not reg:
        raise ValueError(f"unknown bot team {bot_key!r}")
    return reg


def handler(event: dict, _context=None) -> dict:
    ddb, s3 = _clients()
    deps = _real_deps(ddb, s3)

    home = event["home"]
    bot = _load_bot_registration(ddb, event["away_bot_key"])
    arns = runtime_arn_map(home.get("agents", []), bot)

    # Player roster (name + appearance per slot) for the renderer. The bot side
    # is AI and has no cosmetics, so only the home side carries a roster.
    home_players = [
        {
            "position": a.get("position"),
            "name": a.get("name", ""),
            "character": a.get("character"),
            "skin_color": a.get("skin_color"),
        }
        for a in home.get("agents", [])
    ]

    spec = MatchSpec(
        match_id=event["match_id"],
        session_id=event["session_id"],
        home=TeamSide(home["team_id"], home.get("name", "Home"),
                      home.get("formation", c.DEFAULT_FORMATION), is_ai_team=False,
                      players=home_players,
                      coach_name=home.get("coach_name", "") or "",
                      coach_appearance=home.get("coach_appearance", "") or ""),
        away=TeamSide(bot["team_key"], bot.get("name", "Bot"),
                      bot.get("formation", c.DEFAULT_FORMATION), is_ai_team=True),
        runtime_arns=arns,
        tournament_id=event.get("tournament_id", ""),
        owner_id=event.get("owner_id", ""),
        is_practice=True,
    )
    record = run_match_spec(spec, deps)
    return {"match_id": record["match_id"], "status": record["status"], "result": record["result"]}
