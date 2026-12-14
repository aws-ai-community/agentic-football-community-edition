"""Seeding tests for the k-step harness: a CE-generated recording must re-seed to the same
state, and the CE goal hook must run inside `ce_step`."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from engine import constants as c  # noqa: E402
from engine import lifecycle as L  # noqa: E402
from engine import replay as R  # noqa: E402
from engine.state import MatchState  # noqa: E402


def _frame_of(st, tick):
    b = st.ball
    carrier = -1 if b.possessor is None else b.possessor
    return R.Frame(
        tick=tick, gt=st.game_time, pm=1, phase=7, score=(st.score_home, st.score_away),
        bx=b.x, by=b.y, bh=b.h, bvx=b.vx, bvy=b.vy, bvh=b.vh, free=b.possessor is None,
        poss=carrier % 5 if carrier >= 0 else -1,
        owner=st.players[carrier].team_id if carrier >= 0 else -1,
        players=[(p.x, p.y, p.vx, p.vy, p.orientation, p.last_action, p.stamina)
                 for p in st.players])


def _synthetic_capture(n=60):
    st = MatchState()
    st.match_id = "synthetic"
    st.home_formation = st.away_formation = "2-1-1"
    L.run_pre_kickoff(st)
    st.phase, st.wire_phase = "live", 7
    L.place_kicker(st, 0)
    L.arm_kickoff(st)
    frames = [_frame_of(st, 0)]
    for i in range(1, n + 1):
        R.ce_step(st)
        frames.append(_frame_of(st, i))
    return R.Capture(name="synthetic", meta=["", "", "2-1-1", "2-1-1"], frames=frames,
                     commands=[])


def test_seed_state_reproduces_recorded_frame():
    cap = _synthetic_capture()
    st = R.seed_state(cap, 30)
    fr = cap.frames[30]
    assert (st.ball.x, st.ball.y) == (fr.bx, fr.by)
    assert [(p.x, p.y) for p in st.players] == [(q[0], q[1]) for q in fr.players]
    assert st.home_formation == "2-1-1"


def test_ce_goal_is_scored_by_ce_step():
    cap = _synthetic_capture(n=5)
    f = cap.frames[0]
    f.bx, f.by, f.bh, f.bvx, f.bvy, f.bvh, f.free, f.poss, f.owner = (
        c.GOAL_NET_X, 0.0, c.BALL_FLOOR_H, 0.0, 0.0, 0.0, True, -1, -1)
    st = R.seed_state(cap, 0)
    R.ce_step(st)
    assert (st.score_home, st.score_away) != (0, 0)
