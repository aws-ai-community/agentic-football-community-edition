"""Restart state machine tests: goal -> dead window
-> formation reset -> phase-5 countdown at the conceding kicker -> OPEN_PLAY, plus
golden-goal intro and full time."""
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from engine import constants as c  # noqa: E402
from engine import formations as F  # noqa: E402
from engine import lifecycle as L  # noqa: E402
from engine import match as M  # noqa: E402
from engine import physics as P  # noqa: E402
from engine import goals as G  # noqa: E402
from engine.state import MatchState, Ball  # noqa: E402


def _state(autonomous=False):
    s = MatchState()
    s.home_formation = s.away_formation = "2-1-1"
    s.players = F.place_all("2-1-1", "2-1-1")
    s.phase = "live"
    s.play_mode = "OPEN_PLAY"
    s.autonomous_behavior = autonomous
    return s


def _goal(s, team="home"):
    s.ball = Ball(x=c.PITCH_X if team == "home" else -c.PITCH_X, y=0.0)
    return G.check_and_apply_goal(s)


def _frames(s):
    out = []
    while L.restart_active(s):
        P.substep(s)
        out.append((s.play_mode, s.wire_phase, s.game_time, list(s.events)))
        s.events.clear()
    return out


def test_goal_returns_to_open_play_and_clock_resumes():
    s = _state()
    s.game_time = 10.0
    _goal(s)
    _frames(s)
    assert s.play_mode == "OPEN_PLAY" and s.wire_phase == 7
    t = s.game_time
    P.substep(s)
    assert s.game_time > t


def test_restart_segments_match_spec():
    s = _state()
    s.game_time = 10.0
    _goal(s, "home")
    fr = [(s.play_mode, s.wire_phase)] + [(m, ph) for m, ph, _, _ in _frames(s)]
    assert len([f for f in fr if f == ("GOAL", 7)]) == 555
    assert len([f for f in fr if f == ("KICK_OFF", 5)]) == 153
    assert fr[-1] == ("OPEN_PLAY", 7)


def test_clock_frozen_and_events_in_order():
    s = _state()
    s.game_time = 33.0
    _goal(s, "away")
    assert s.events == [{"type": "goal", "team": 1, "home": 0, "away": 1}]
    s.events.clear()
    fr = _frames(s)
    assert all(abs(g - 33.0) < 1e-9 for _, _, g, _ in fr)
    flat = [e for _, _, _, es in fr for e in es]
    assert flat[0] == {"type": "go_live", "value": 1}      # home concedes->kicks: team 0 + 1
    assert [(e["mode"], e["value"]) for e in flat if e["type"] == "countdown"] == [
        (5, 3.0), (7, 0.0)]
    idx = [i + 1 for i, (_, _, _, es) in enumerate(fr) for e in es if e["type"] == "countdown"]
    assert idx == [555, 555 + 153]


def test_players_decelerate_then_teleport_to_formation():
    s = _state()
    for p in s.players:
        p.vx, p.vy, p.speed = 1.5, 0.0, 1.5
        p.x, p.y = 1.0, 1.0
    _goal(s)
    speeds = []
    for _ in range(12):
        P.substep(s)
        speeds.append(max(p.speed for p in s.players))
    assert abs(speeds[0] - 1.3) < 1e-9 and speeds[-1] == 0.0
    assert all(a >= b for a, b in zip(speeds, speeds[1:]))
    assert all(p.x > 0.9 for p in s.players)
    for _ in range(c.RESTART_RESET_FRAME - 12):
        P.substep(s)
    gk = s.player(0, 0)
    assert (gk.x, gk.y) == F.positions_for("2-1-1", 0)[0]
    assert (s.ball.x, s.ball.y) == c.HOME_KICKOFF_BALL


def test_kicker_placement_home_and_away():
    for scorer, kick_team, ky in (("away", 0, -0.5), ("home", 1, 0.5)):
        s = _state()
        _goal(s, scorer)
        _frames(s)
        k = s.player(kick_team, 4)
        assert (k.x, k.y) == (0.0, ky)
        assert s.players[s.ball.possessor] is k
        assert s.mode_team_id == kick_team


def test_two_goals_in_a_row_both_restart():
    s = _state()
    _goal(s, "home")
    _frames(s)
    _goal(s, "away")
    _frames(s)
    assert (s.score_home, s.score_away) == (1, 1)
    assert s.play_mode == "OPEN_PLAY"


def test_autonomous_players_move_after_goal():
    s = _state(autonomous=True)
    s.game_time = 5.0
    _goal(s)
    _frames(s)
    before = [(p.x, p.y) for p in s.players]
    for _ in range(100):
        P.substep(s)
    assert any(abs(p.x - b[0]) > 0.05 for p, b in zip(s.players, before))


def test_coin_toss_deterministic_balanced_and_used():
    assert L.coin_toss("abc") == L.coin_toss("abc")
    assert 60 < sum(L.coin_toss(f"match-{i}") for i in range(200)) < 140
    s = MatchState()
    s.match_id = "match-7"
    L.run_pre_kickoff(s)
    assert s.mode_team_id == L.coin_toss("match-7")


def test_golden_intro_then_draw_full_time():
    s = _state()
    s.game_time = 119.9
    rec = M.run_match(s, collect_snapshots=True)
    S = rec["snapshots"]
    segs = []
    for sn in S:
        key = (sn["playMode"], sn["wire_phase"])
        if not segs or segs[-1][0] != key:
            segs.append([key, 0])
        segs[-1][1] += 1
    d = {k: n for k, n in segs}
    assert d[("OPEN_PLAY", 10)] == c.GOLDEN_INTRO_FRAMES
    assert segs[-1] == [("GOAL", 11), c.FULLTIME_FRAMES]
    ev = [e for sn in S for e in sn.get("events", [])]
    assert {"type": "countdown", "mode": 10, "value": 0.0} in ev
    assert {"type": "countdown", "mode": 11, "value": 10.0} in ev
    assert len([e for e in ev if e["type"] == "summary"]) == 1
    assert rec["winner"] == "draw"


def test_golden_goal_runs_dead_window_then_full_time():
    s = _state()
    s.game_time = 119.9

    def decide(state, tick):
        if state.phase == "golden_goal" and state.restart_kind is None and not state.goals:
            state.ball.x, state.ball.y, state.ball.possessor = c.PITCH_X, 0.0, None
        return None
    rec = M.run_match(s, decide_fn=decide, collect_snapshots=True)
    assert rec["winner"] == "home" and len(rec["goals"]) == 1
    S = rec["snapshots"]
    phases = [sn["wire_phase"] for sn in S]
    assert 5 not in phases                       # no kickoff countdown after a golden goal
    assert phases[-1] == 11
    ev = [e for sn in S for e in sn.get("events", [])]
    assert [e for e in ev if e["type"] == "goal"]
    assert [e for e in ev if e["type"] == "summary"][0]["home"] == 1


def _run_to(s, gt_end, collect=None):
    while s.game_time < gt_end:
        P.substep(s)
        if collect is not None:
            collect.extend(e for e in s.events if e["type"] == "countdown" and e["mode"] == 9)
        s.events.clear()
def test_no_clock_events_before_gt_90():
    s = _state()
    ev = []
    _run_to(s, 12.0, ev)
    assert ev == [] and s.wire_phase == 7 and not s.last30_entered
def test_last30_clock_remaining_time_and_phase_9():
    s = _state()
    s.game_time, s.clock_next = 88.0, 88
    ev = []
    _run_to(s, 92.5, ev)
    assert [e["value"] for e in ev] == [30.0, 29.0, 28.0]   # marker, then 1 Hz remaining
    assert s.wire_phase == 9 and s.countdown == 30.0
def test_last30_goal_keeps_phase_9_then_restart_returns_to_7():
    s = _state()
    s.game_time, s.clock_next = 91.0, 91
    P.substep(s)
    assert s.wire_phase == 9
    _goal(s, "home")
    assert s.wire_phase == 9 and s.countdown == 30.0        # dead window still phase 9
    fr = _frames(s)
    assert 9 in [w for _, w, _, _ in fr] and 5 in [w for _, w, _, _ in fr]
    assert s.wire_phase == 7 and s.last30_entered
    ev = []
    _run_to(s, 94.0, ev)                                      # no re-entry of phase 9
    assert s.wire_phase == 7
    assert all(e["value"] < 30.0 for e in ev)
def test_last30_clock_stops_at_full_time():
    s = _state()
    s.game_time, s.clock_next, s.last30_entered = 117.5, 118, True
    ev = []
    _run_to(s, 120.0, ev)
    assert [e["value"] for e in ev] == [2.0, 1.0]
def test_no_rewind_to_phase_9_after_goal_before_90():
    s = _state()
    s.game_time, s.clock_next = 60.0, 60
    _goal(s, "away")
    assert s.wire_phase == 7
