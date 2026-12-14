"""Task 8.x — the co-located hub's match persistence (frames + record + session).

Verifies persist_completed_match writes the S3 frames doc, the af-matches record
(float-sanitised to Decimal), and flips the session to completed — using in-memory
stubs (no AWS). Mirrors the artefacts the old runner Lambda produced so replay +
history keep working.
"""

import json
import os
import sys
from dataclasses import dataclass, field
from decimal import Decimal

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from hub import persist as P  # noqa: E402


# --- in-memory AWS doubles -------------------------------------------------
class _Table:
    def __init__(self, store, key_names):
        self._store = store
        self._keys = key_names

    def put_item(self, Item):
        k = tuple(Item[k] for k in self._keys)
        self._store[k] = Item

    def update_item(self, Key, UpdateExpression, ExpressionAttributeNames,
                    ExpressionAttributeValues):
        # Minimal SET-expression applier for the test: merge the resolved
        # #name=:val pairs onto the existing item (preserving other fields —
        # the whole point of using update_item instead of put_item).
        k = tuple(Key[n] for n in self._keys)
        item = dict(self._store.get(k, {}))
        item.update(Key)
        # parse "SET a = :x, #b = :y, c = if_not_exists(c, :z)" — split on
        # top-level commas only (not the comma inside if_not_exists(...)).
        body = UpdateExpression[len("SET "):]
        parts, depth, cur = [], 0, ""
        for ch in body:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            if ch == "," and depth == 0:
                parts.append(cur); cur = ""
            else:
                cur += ch
        if cur.strip():
            parts.append(cur)
        for part in parts:
            lhs, rhs = part.split("=", 1)
            name = lhs.strip()
            name = ExpressionAttributeNames.get(name, name)
            rhs = rhs.strip()
            if rhs.startswith("if_not_exists("):
                inner_val = rhs[rhs.index(",") + 1:rhs.rindex(")")].strip()
                if name not in item:
                    item[name] = ExpressionAttributeValues[inner_val]
            else:
                item[name] = ExpressionAttributeValues[rhs]
        self._store[k] = item


class _DDB:
    def __init__(self):
        self.sessions = {}
        self.matches = {}

    def Table(self, name):
        if "session" in name:
            return _Table(self.sessions, ("session_id",))
        return _Table(self.matches, ("match_id",))


class _S3:
    def __init__(self):
        self.objects = {}

    def put_object(self, Bucket, Key, Body, ContentType=None):
        self.objects[Key] = Body


@dataclass
class _Spec:
    match_id: str = "m-1"
    session_id: str = "s-1"
    owner_id: str = "owner-A"
    tournament_id: str = ""              # practice → no standings
    away_bot_key: str = "balanced"
    home: dict = field(default_factory=lambda: {
        "team_id": "t-1", "name": "My FC", "formation": "1-2-1",
        "players": [{"position": 0, "name": "Dbro"}], "coach_name": "Mark",
    })
    away: dict = field(default_factory=lambda: {
        "team_key": "balanced", "name": "Strands Balanced FC", "formation": "1-2-1",
        "players": [{"player_idx": 0, "runtime_arn": "arn:...:runtime/x"}],
    })
    runtime_arns: dict = field(default_factory=dict)


@dataclass
class _Ctx:
    tallies: dict = field(default_factory=lambda: {0: {"MOVE_TO": 3}, 1: {"PRESS_BALL": 2}})
    raw_replies: list = field(default_factory=lambda: [{"tick": 0, "players": []}])
    invocations: int = 20
    timeouts: int = 1
    errors: int = 0


def _engine_record():
    # Shape run_match returns, with floats that MUST become Decimal in DDB.
    return {
        "status": "completed",
        "result": {"home_score": 2, "away_score": 1},
        "winner": "home",
        "ended_game_time": 118.4,
        "went_to_golden_goal": False,
        "goals": [{"team": "home", "game_time": 37.25, "pos": [3.5, -1.0]}],
        "home_formation": "1-2-1", "away_formation": "1-2-1",
        "match_duration_seconds": 120,
        "snapshot_count": 2,
        "snapshots": [
            {"t": 0.0, "playMode": "OPEN_PLAY", "score": {"home": 0, "away": 0},
             "ball": {"x": 0.0, "y": 0.0, "possessor": None},
             "players": [{"team": tm, "idx": i, "x": 0.0, "y": 0.0, "stamina": 1.0}
                         for tm in (0, 1) for i in range(5)]},
        ],
    }


def _assert_no_float(v):
    assert not isinstance(v, float), f"stray float in DDB item: {v!r}"
    if isinstance(v, dict):
        for x in v.values():
            _assert_no_float(x)
    elif isinstance(v, (list, tuple)):
        for x in v:
            _assert_no_float(x)


def test_persist_writes_frames_record_and_completes_session():
    ddb, s3 = _DDB(), _S3()
    spec, ctx = _Spec(), _Ctx()
    lifecycle = [{"type": "go_live"}]

    record = P.persist_completed_match(
        ddb, s3, spec, _engine_record(), lifecycle, ctx,
        frame_bucket="af-frames", matches_table="af-matches",
        sessions_table="af-sessions", standings_table="",
    )

    # frames.json written in the ReplayFrameSource shape {lifecycle, snapshots}
    body = json.loads(s3.objects["matches/m-1/frames.json"].decode())
    assert body["lifecycle"] == lifecycle
    assert len(body["snapshots"]) == 1
    # raw replies written
    assert "matches/m-1/raw-replies.json" in s3.objects

    # match record persisted + fully float-sanitised
    rec = ddb.matches[("m-1",)]
    _assert_no_float(rec)
    assert rec["ended_game_time"] == Decimal("118.4")
    assert rec["winner"] == "home"
    assert rec["result"] == {"home_score": 2, "away_score": 1}
    assert rec["agent_invocations"] == 20 and rec["agent_timeouts"] == 1

    # session flipped to completed with the result
    sess = ddb.sessions[("s-1",)]
    assert sess["status"] == "completed"
    assert sess["result"] == {"home_score": 2, "away_score": 1}

    # returned record matches what was stored (pre-sanitise shape)
    assert record["winner"] == "home"


def test_session_completed_only_after_before_complete_hook():
    """The session must not be completed until the stream drained."""
    ddb, s3 = _DDB(), _S3()
    seen = []
    def hook():
        seen.append(ddb.sessions.get(("s-1",), {}).get("status"))
    P.persist_completed_match(
        ddb, s3, _Spec(), _engine_record(), [], _Ctx(),
        frame_bucket="af-frames", matches_table="af-matches",
        sessions_table="af-sessions", standings_table="", before_complete=hook,
    )
    assert seen and seen[0] != "completed"
    assert ddb.sessions[("s-1",)]["status"] == "completed"


def test_mark_session_updates_in_place_preserving_spec_fields():
    # startMatch wrote the spec fields; mark_session must UPDATE (not clobber)
    # them, else a browser-refresh rejoin can't reload the match spec.
    ddb = _DDB()
    ddb.sessions[("s-9",)] = {
        "session_id": "s-9", "match_id": "m-9", "owner_id": "owner-A",
        "team_id": "team-1", "away_bot_key": "balanced", "status": "starting",
    }
    P.mark_session(ddb, "af-sessions", "s-9", "m-9", "in_progress")
    row = ddb.sessions[("s-9",)]
    assert row["status"] == "in_progress"
    # spec fields SURVIVE the status update (the regression we're guarding)
    assert row["team_id"] == "team-1"
    assert row["away_bot_key"] == "balanced"
    assert row["owner_id"] == "owner-A"

    P.mark_session(ddb, "af-sessions", "s-9", "m-9", "failed", error="boom")
    row = ddb.sessions[("s-9",)]
    assert row["status"] == "failed" and row["error"] == "boom"
    assert row["team_id"] == "team-1"   # still preserved


if __name__ == "__main__":
    import subprocess
    raise SystemExit(subprocess.call([sys.executable, "-m", "pytest", "-q", os.path.abspath(__file__)]))
