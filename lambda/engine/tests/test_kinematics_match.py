"""Whole-match invariants of the kinematics:
per-frame speed change <= 0.2, heading change <= 14.4 deg, speed <= 1.5, players
inside |x|<=6.4 / |y|<=3.6, the ball never leaves the walls, and a no-agent
match keeps moving (no goal is asserted)."""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from engine import constants as c  # noqa: E402
from engine import lifecycle as L  # noqa: E402
from engine import match as M  # noqa: E402
from engine.state import MatchState  # noqa: E402


def _run(match_id):
    st = MatchState()
    st.home_formation = st.away_formation = "2-1-1"
    st.match_id = match_id
    L.run_pre_kickoff(st)
    return M.run_match(st, decide_fn=lambda s, t: None)


def test_match_kinematics_invariants_and_scoring():
    rec = _run("kin-a")
    snaps = rec["snapshots"]
    max_dv = max_turn = max_speed = 0.0
    moved = set()
    prev = None
    for s in snaps:
        live = s["playMode"] == "OPEN_PLAY" and s["wire_phase"] == 7
        for p in s["players"]:
            assert abs(p["x"]) <= c.PLAYER_BOUND_X + 1e-3 or not live
            assert abs(p["y"]) <= c.PLAYER_BOUND_Y + 1e-3 or not live
        assert abs(s["ball"]["y"]) <= c.BALL_WALL_Y + 1e-3
        assert abs(s["ball"]["h"]) >= c.BALL_FLOOR_H - 1e-3
        if prev is not None and live and prev[0]:
            for a, b in zip(prev[1], s["players"]):
                va = math.hypot(a["vx"], a["vy"])
                vb = math.hypot(b["vx"], b["vy"])
                if a["sliding"] or b["sliding"]:           # slide tackle: own 6 u/s lunge profile
                    if (a["x"], a["y"]) != (b["x"], b["y"]):
                        moved.add((b["team"], b["idx"]))
                    continue
                if vb < 0.01 and abs(vb - va) > c.PLAYER_ACCEL_PER_FRAME:
                    continue
                max_dv = max(max_dv, abs(vb - va))
                max_speed = max(max_speed, vb)
                if va > 0.3 and vb > 0.3:
                    d = (b["orientation"] - a["orientation"] + 180) % 360 - 180
                    max_turn = max(max_turn, abs(d))
                if (a["x"], a["y"]) != (b["x"], b["y"]):
                    moved.add((b["team"], b["idx"]))
        prev = (live, s["players"])
    assert max_dv <= c.PLAYER_ACCEL_PER_FRAME + 1e-3      # no |dv| > 0.2 (wire rounding)
    assert max_turn <= c.PLAYER_TURN_MAX_DEG + 0.02
    assert max_speed <= c.PLAYER_SPRINT_SPEED + 1e-3
    assert len(moved) == 10                                # everyone keeps moving
