"""Task 3.7 tests — match timing (regulation, golden goal, draw), record, and
~50 Hz snapshot emission.
Run: python3 engine/tests/test_match.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from engine import match as M  # noqa: E402
from engine import constants as c  # noqa: E402
from engine import formations as F  # noqa: E402
from engine.state import MatchState  # noqa: E402


def _match():
    s = MatchState()
    s.home_formation = "1-2-1"
    s.away_formation = "1-2-1"
    s.players = F.place_all("1-2-1", "1-2-1")
    # These tests control scoring explicitly (via decide_fn) to verify match
    # timing/lifecycle (golden goal, full-time, record shape). Disable the
    # Layer-2 autonomous AI so players don't chase/score on their own and
    # perturb the controlled counts — Layer 2 has its own tests.
    s.autonomous_behavior = False
    return s


def _score_on_tick(target_tick, team="home"):
    """decide_fn that puts the ball in `team`'s attacking goal on target_tick."""
    def decide(state, tick):
        if tick == target_tick:
            state.ball.x = c.PITCH_X if team == "home" else -c.PITCH_X
            state.ball.y = 0.0
            state.ball.vx = state.ball.vy = 0.0
            state.ball.possessor = None
        return {"tick": tick}
    return decide


# --- regulation ------------------------------------------------------------
def test_goalless_draw_ends_at_150_after_golden():
    # 0-0 at 120s -> golden goal -> no goal -> draw at 150s
    s = _match()
    rec = M.run_match(s, decide_fn=None, collect_snapshots=False)
    assert rec["result"] == {"home_score": 0, "away_score": 0}
    assert rec["winner"] == "draw"
    assert rec["went_to_golden_goal"] is True
    assert abs(rec["ended_game_time"] - c.MATCH_MAX_SECONDS) < 0.05
    assert s.phase == "ended"


def test_decisive_score_ends_at_full_time():
    # home scores once early; leads 1-0 -> ends at 120s (no golden goal)
    s = _match()
    rec = M.run_match(s, decide_fn=_score_on_tick(2, "home"), collect_snapshots=False)
    assert rec["result"] == {"home_score": 1, "away_score": 0}
    assert rec["winner"] == "home"
    assert rec["went_to_golden_goal"] is False
    assert abs(rec["ended_game_time"] - c.MATCH_SECONDS) < 0.05


def test_golden_goal_sudden_death_ends_early():
    # level 0-0 through regulation, then away scores in golden goal -> ends there
    golden_tick = int(c.MATCH_SECONDS / c.DECISION_TICK_S) + 1   # first GG tick
    s = _match()
    rec = M.run_match(s, decide_fn=_score_on_tick(golden_tick, "away"),
                      collect_snapshots=False)
    assert rec["result"] == {"home_score": 0, "away_score": 1}
    assert rec["winner"] == "away"
    assert rec["went_to_golden_goal"] is True
    # ended in sudden death, before the 150s cap
    assert rec["ended_game_time"] < c.MATCH_MAX_SECONDS
    assert rec["ended_game_time"] >= c.MATCH_SECONDS


def test_regulation_tick_count():
    # 60 decision ticks fill regulation (120s / 2s)
    s = _match()
    rec = M.run_match(s, decide_fn=None, collect_snapshots=False)
    reg_ticks = [t for t in rec["decision_ticks"]
                 if t["game_time"] <= c.MATCH_SECONDS + 1e-6]
    # at least the 60 regulation ticks happened
    assert len(reg_ticks) >= int(c.MATCH_SECONDS / c.DECISION_TICK_S)


# --- snapshots -------------------------------------------------------------
def test_snapshots_emitted_at_50hz():
    s = _match()
    seen = []
    rec = M.run_match(s, decide_fn=_score_on_tick(2, "home"),
                      collect_snapshots=True, on_snapshot=lambda snap: seen.append(snap))
    # decisive 1-0 -> 60 ticks * 100 substeps = 6000 clock frames, plus the frozen-
    # clock restart (555 dead + 153 countdown frames) and the 393-frame full time
    expected = (int(c.MATCH_SECONDS / c.DECISION_TICK_S) * c.SUBSTEPS_PER_TICK
                + c.RESTART_PREKICK_FRAME + c.RESTART_PREKICK_FRAMES + c.FULLTIME_FRAMES)
    assert rec["snapshot_count"] == expected
    assert len(seen) == expected
    # snapshot shape
    snap = seen[0]
    assert set(snap) >= {"t", "substep", "score", "ball", "players", "phase"}
    assert len(snap["players"]) == 10


def test_snapshot_time_monotonic():
    s = _match()
    rec = M.run_match(s, decide_fn=_score_on_tick(2, "home"), collect_snapshots=True)
    ts = [snap["t"] for snap in rec["snapshots"]]
    assert ts == sorted(ts)
    assert ts[0] > 0.0
    assert abs(ts[-1] - c.MATCH_SECONDS) < 0.05


# --- record shape ----------------------------------------------------------
def test_record_shape():
    s = _match()
    rec = M.run_match(s, decide_fn=_score_on_tick(2, "home"), collect_snapshots=False)
    for k in ("status", "result", "winner", "goals", "home_formation",
              "away_formation", "decision_ticks", "match_duration_seconds"):
        assert k in rec, f"missing {k}"
    assert rec["status"] == "completed"
    assert rec["home_formation"] == "1-2-1"
    assert len(rec["goals"]) == 1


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
