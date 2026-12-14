"""Task 7.1/7.2 tests — async Match Runner lifecycle + persisted match record.
Run: python3 runner/tests/test_match_runner.py
"""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from runner.match_runner import (  # noqa: E402
    RunnerDeps, MatchSpec, run_match_spec, runtime_arn_map, build_match_state,
)
from runner.match_record import TeamSide, build_match_record  # noqa: E402
from engine import constants as c  # noqa: E402


def _bot_reply(arn, payload, session):
    pid = payload["myPlayers"][0]
    return json.dumps([{"commandType": "PRESS_BALL", "playerId": pid,
                        "parameters": {"intensity": 0.6}, "duration": 0}]), {}


class _Recorder:
    def __init__(self):
        self.sessions = []          # list of session patches in order
        self.matches = []           # persisted match records
        self.frames = {}            # match_id -> snapshots
        self.raw_replies = {}       # match_id -> per-tick raw agent replies
        self.recomputed = []        # tournament_ids standings were recomputed for
    def deps(self, invoke=_bot_reply):
        return RunnerDeps(
            put_session=lambda sid, patch: self.sessions.append(patch),
            put_match=lambda rec: self.matches.append(rec),
            put_frames=self._put_frames,
            put_raw_replies=self._put_raw_replies,
            invoke_fn=invoke,
            recompute_standings=lambda tid: self.recomputed.append(tid),
        )
    def _put_frames(self, match_id, snaps):
        self.frames[match_id] = snaps
        return f"s3://af-frames/matches/{match_id}/frames.json"
    def _put_raw_replies(self, match_id, raw):
        self.raw_replies[match_id] = raw
        return f"s3://af-frames/matches/{match_id}/raw-replies.json"


def _spec(collect=True):
    arns = {}
    for i in range(5):
        arns[(c.HOME_TEAM_ID, i)] = f"arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/home-{i}"
        arns[(c.AWAY_TEAM_ID, i)] = f"arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/bot-{i}"
    return MatchSpec(
        match_id="m-1", session_id="s-1",
        home=TeamSide("home-1", "My FC", "1-2-1", is_ai_team=False),
        away=TeamSide("bot-agg", "Strands Attackers", "1-1-2", is_ai_team=True),
        runtime_arns=arns, tournament_id="tour-1", is_practice=True,
        collect_snapshots=collect,
    )


# --- lifecycle ------------------------------------------------------------
def test_session_lifecycle_starting_to_completed():
    rec = _Recorder()
    record = run_match_spec(_spec(), rec.deps())
    statuses = [s["status"] for s in rec.sessions]
    assert statuses[0] == "in_progress"
    assert statuses[-1] == "completed"
    assert rec.sessions[-1]["result"] == record["result"]


def test_match_persisted_with_frames_ref():
    rec = _Recorder()
    record = run_match_spec(_spec(), rec.deps())
    assert len(rec.matches) == 1
    assert record["frames_ref"].startswith("s3://af-frames/matches/m-1/")
    # frames written to the store, not inline on the DDB record
    assert "snapshots" not in record
    assert "m-1" in rec.frames
    assert len(rec.frames["m-1"]) > 0        # ~50 Hz snapshots captured


def test_raw_agent_replies_persisted_with_ref():
    # Req 10.1: every agent's raw per-tick reply must be stored (ground truth)
    # and referenced from the record, not held inline on the DDB item.
    rec = _Recorder()
    record = run_match_spec(_spec(), rec.deps())
    assert record["raw_replies_ref"].startswith("s3://af-frames/matches/m-1/raw-replies.json")
    assert "raw_replies" not in record       # not inline on the DDB record
    stored = rec.raw_replies["m-1"]
    assert len(stored) > 0                    # one entry per decision tick
    # each tick logs the verbatim reply text + outcome for every invoked player
    first_tick = stored[0]
    assert "tick" in first_tick and "players" in first_tick
    player = first_tick["players"][0]
    for key in ("team_id", "player_id", "outcome", "held", "text", "n_commands"):
        assert key in player


def test_failure_records_session_failed_and_reraises():
    rec = _Recorder()
    def boom(arn, payload, session):
        raise RuntimeError("agent infra down")
    # a broken agent alone does NOT fail the match (engine holds); force a real
    # failure by making put_frames throw.
    deps = rec.deps()
    def bad_frames(mid, snaps):
        raise RuntimeError("s3 write failed")
    deps.put_frames = bad_frames
    raised = False
    try:
        run_match_spec(_spec(), deps)
    except RuntimeError:
        raised = True
    assert raised
    assert rec.sessions[-1]["status"] == "failed"
    assert "s3 write failed" in rec.sessions[-1]["error"]


def test_broken_agent_does_not_abort_match():
    rec = _Recorder()
    def broken_gk(arn, payload, session):
        if payload["myPlayers"][0] == 0:
            raise RuntimeError("gk down")
        return _bot_reply(arn, payload, session)
    record = run_match_spec(_spec(), rec.deps(invoke=broken_gk))
    assert record["status"] == "completed"      # match still completed
    assert record["agent_errors"] > 0           # errors recorded


# --- record shape (7.2) ---------------------------------------------------
def test_record_shape_home_away_is_ai_team():
    rec = _Recorder()
    record = run_match_spec(_spec(), rec.deps())
    for k in ("match_id", "home_team_id", "away_team_id", "status", "result",
              "match_duration_seconds", "home_team", "away_team",
              "home_formation", "away_formation", "command_tallies"):
        assert k in record, f"missing {k}"
    assert record["home_team"]["is_ai_team"] is False
    assert record["away_team"]["is_ai_team"] is True
    assert record["home_formation"] == "1-2-1"
    assert record["away_formation"] == "1-1-2"
    assert record["match_duration_seconds"] == c.MATCH_SECONDS
    assert record["status"] == "completed"


def test_command_tallies_present_per_team():
    rec = _Recorder()
    record = run_match_spec(_spec(), rec.deps())
    assert "home" in record["command_tallies"]
    assert "away" in record["command_tallies"]
    # PRESS_BALL was issued by the stub for every player over many ticks
    assert record["command_tallies"]["home"].get("PRESS_BALL", 0) > 0
    assert record["command_tallies"]["away"].get("PRESS_BALL", 0) > 0


def test_build_match_state_places_both_formations():
    state = build_match_state(_spec())
    assert len(state.players) == 10
    home_gk = state.player(0, 0)
    away_gk = state.player(1, 0)
    assert home_gk.x == -5.5
    assert away_gk.x == 5.5


def test_runtime_arn_map_from_records():
    agents = [
        {"position": 0, "agentArn": "arn:aws:bedrock-agentcore:us-east-1:1:runtime/gk"},
        {"position": 1, "agentArn": "arn:aws:bedrock-agentcore:us-east-1:1:runtime/def"},
        {"position": 2, "agentArn": None},        # empty slot skipped
    ]
    bot = {"players": [
        {"player_idx": 0, "runtime_arn": "arn:aws:bedrock-agentcore:us-east-1:1:runtime/bgk"},
        {"player_idx": 3, "runtime_arn": "arn:aws:bedrock-agentcore:us-east-1:1:runtime/bf1"},
    ]}
    arns = runtime_arn_map(agents, bot)
    assert arns[(c.HOME_TEAM_ID, 0)].endswith("/gk")
    assert arns[(c.HOME_TEAM_ID, 1)].endswith("/def")
    assert (c.HOME_TEAM_ID, 2) not in arns
    assert arns[(c.AWAY_TEAM_ID, 0)].endswith("/bgk")
    assert arns[(c.AWAY_TEAM_ID, 3)].endswith("/bf1")


def test_coach_chat_injected_into_team_chat():
    # A coach line delivered mid-match should reach the HOME team's teamChat, so
    # the agent payload carries it. We capture payloads via a recording invoker.
    seen_chat = {"home": 0}
    def invoke(arn, payload, session):
        if payload["teamId"] == 0:
            seen_chat["home"] = max(seen_chat["home"], len(payload["gameState"]["teamChat"]))
        return _bot_reply(arn, payload, session)
    rec = _Recorder()
    deps = rec.deps(invoke=invoke)
    deps.load_coach_chat = lambda mid: [{"seq": 1, "from": "owner", "text": "press higher", "ts": "t"}]
    run_match_spec(_spec(), deps)
    assert seen_chat["home"] >= 1        # the coach line reached HOME agents


def test_recomputes_standings_for_a_tournament_match():
    rec = _Recorder()
    run_match_spec(_spec(), rec.deps())      # _spec has tournament_id="tour-1"
    assert rec.recomputed == ["tour-1"]


def test_no_standings_recompute_for_practice_only_match():
    rec = _Recorder()
    spec = _spec()
    spec.tournament_id = ""                  # pure practice, no tournament
    run_match_spec(spec, rec.deps())
    assert rec.recomputed == []


def test_winner_sets_mvp_team():
    # force a home win by shaping the engine record directly
    home = TeamSide("h", "H", "1-2-1", False)
    away = TeamSide("a", "A", "2-1-1", True)
    eng = {"result": {"home_score": 2, "away_score": 0}, "winner": "home", "goals": []}
    r = build_match_record("m", home, away, eng, {0: {}, 1: {}})
    assert r["mvp_team_id"] == "h"
    assert r["winner"] == "home"


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn(); print(f"PASS {name}")
            except AssertionError as e:
                failures += 1; print(f"FAIL {name}: {e}")
            except Exception as e:  # noqa: BLE001
                failures += 1; print(f"ERROR {name}: {type(e).__name__}: {e}")
    print(f"\n{'ALL PASSED' if not failures else str(failures)+' FAILED'}")
    sys.exit(1 if failures else 0)
