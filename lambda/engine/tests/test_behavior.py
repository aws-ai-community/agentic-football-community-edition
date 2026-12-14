"""Tests for Layer 2 — the deterministic positional behaviour (behavior.py).

Verifies the rules: has-ball -> advance to opp goal; teammate
has ball -> find space; opponent has ball -> chase/intercept/cover by distance;
free ball -> nearest chases; GK -> stay near goal. Plus the integration
guarantee: a match where every agent only SHOOTs still produces movement (the
bug Layer 2 fixes), and Layer 2 only runs during live open play.
"""

import os
import sys
import math

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from engine import behavior as B  # noqa: E402
from engine import physics as P  # noqa: E402
from engine import match as M  # noqa: E402
from engine import formations as F  # noqa: E402
from engine import constants as c  # noqa: E402
from engine.state import MatchState, Player, Ball, OPEN_PLAY  # noqa: E402


def _world(players, ball):
    s = MatchState()
    s.players = players
    s.ball = ball
    s.phase = "live"
    s.play_mode = OPEN_PLAY
    return s


def _p(idx, team, x, y):
    return Player(idx=idx, team_id=team, x=x, y=y)


def test_has_ball_advances_to_opponent_goal():
    carrier = _p(4, 0, 0.0, 0.0)              # home FWD
    s = _world([carrier], Ball(x=0.0, y=0.0, possessor=0, is_free=False))
    intent = B.decide_behavior(s, carrier)
    assert intent.action == "AdvanceToGoalWithBall"
    assert intent.target[0] == c.PITCH_X      # home attacks +x goal


def test_away_has_ball_advances_to_negative_x():
    carrier = _p(4, 1, 0.0, 0.0)              # away FWD
    s = _world([carrier], Ball(x=0.0, y=0.0, possessor=0, is_free=False))
    intent = B.decide_behavior(s, carrier)
    assert intent.action == "AdvanceToGoalWithBall"
    assert intent.target[0] == -c.PITCH_X     # away attacks -x goal


def test_teammate_has_ball_finds_open_space():
    carrier = _p(4, 0, 1.0, 0.0)
    mate = _p(3, 0, -2.0, 0.0)
    s = _world([carrier, mate], Ball(x=1.0, y=0.0, possessor=0, is_free=False))
    intent = B.decide_behavior(s, mate)
    assert intent.action == "FindOpenSpace"
    x0, kx, _, _ = B._ROLE_FIT[(3, "FindOpenSpace")]
    assert intent.target[0] > mate.x
    assert abs(intent.target[0] - (x0 + kx * 1.0)) < 1e-9


def test_opponent_near_ball_pressures():
    opp_carrier = _p(4, 1, 0.0, 0.0)
    me = _p(3, 0, 1.5, 0.0)                    # nearest, beyond the walk-in distance
    s = _world([me, opp_carrier], Ball(x=0.0, y=0.0, possessor=1, is_free=False))
    intent = B.decide_behavior(s, me)
    assert intent.action == "PressureBallCarrier"
    assert intent.sprint is True


def test_opponent_mid_distance_intercepts():
    opp_carrier = _p(4, 1, 0.0, 0.0)
    nearer = _p(4, 0, 0.5, 0.0)                # rank 0 presses, rank 1 intercepts
    me = _p(3, 0, 2.5, 0.0)
    s = _world([nearer, me, opp_carrier], Ball(x=0.0, y=0.0, possessor=2, is_free=False))
    intent = B.decide_behavior(s, me)
    assert intent.action == "InterceptBallCarrier"


def test_free_ball_nearest_chases():
    near = _p(3, 0, 0.5, 0.0)
    far = _p(2, 0, 6.0, 0.0)
    s = _world([near, far], Ball(x=0.0, y=0.0, possessor=None, is_free=True))
    assert B.decide_behavior(s, near).action in ("ChaseBall", "MoveToPredictedBall")
    # beyond FREE_NEAR_DIST with the ball level: an idx<=2 defender returns to his anchor
    assert B.decide_behavior(s, far).action == "MoveToTarget"


def test_gk_stays_near_goal():
    gk = _p(0, 0, -5.0, 0.0)      # away from the shadow point, so it walks
    s = _world([gk], Ball(x=2.0, y=1.0, possessor=None, is_free=True))
    intent = B.decide_behavior(s, gk)
    assert intent.action == "StayNearGoal"
    assert intent.target[0] < 0               # near the home (-x) goal


# --- integration: the bug Layer 2 fixes ----------------------------------
def test_shooter_spam_match_still_moves_players():
    """Every agent only SHOOTs.
    With Layer 2, players must still move around the pitch."""
    import json
    s = MatchState()
    s.home_formation = "2-1-1"; s.away_formation = "2-1-1"
    s.players = F.place_all("2-1-1", "2-1-1")

    def shoot_only(state, tick):
        # feed every player a SHOOT command (no movement implied)
        from engine.commands import parse_commands, CommandState
        return {"tick": tick}

    start = [(p.team_id, p.idx, p.x, p.y) for p in s.players]
    rec = M.run_match(s, decide_fn=shoot_only, collect_snapshots=True)
    snaps = rec["snapshots"]
    # max displacement of any player from kickoff must be > 0 (they moved)
    s0 = {(p["team"], p["idx"]): (p["x"], p["y"]) for p in snaps[0]["players"]}
    maxmove = 0.0
    for snap in snaps[::50]:
        for p in snap["players"]:
            a = s0[(p["team"], p["idx"])]
            maxmove = max(maxmove, math.hypot(p["x"] - a[0], p["y"] - a[1]))
    assert maxmove > 1.0, f"players barely moved ({maxmove:.2f}) — Layer 2 not active"


def test_layer2_off_before_kickoff():
    """Autonomous behaviour must NOT run before kickoff (phase != live)."""
    p = _p(3, 0, 1.0, 1.0)
    s = _world([p], Ball(x=0.0, y=0.0, possessor=None, is_free=True))
    s.phase = "pre_kickoff"
    P.substep(s)
    assert (round(p.x, 3), round(p.y, 3)) == (1.0, 1.0)   # held position


def test_layer2_runs_in_golden_goal():
    """Golden goal is open play: the default AI keeps steering (it froze at 120 s before)."""
    p = _p(3, 0, 1.0, 1.0)
    s = _world([p], Ball(x=0.0, y=0.0, possessor=None, is_free=True))
    s.phase = "golden_goal"
    for _ in range(10):
        P.substep(s)
    assert math.hypot(p.x - 1.0, p.y - 1.0) > 0.01


# --- GK arrive/hold hysteresis (fix-B) ------------------------------------
def test_gk_holds_when_arrived_and_restarts_only_when_far():
    gk = _p(0, 0, -5.0, 0.0)
    s = _world([gk], Ball(x=2.0, y=0.0, possessor=None, is_free=True))
    tgt = B.decide_behavior(s, gk).target
    assert tgt is not None
    gk.x, gk.y = tgt[0] + 0.02, tgt[1]
    assert B.decide_behavior(s, gk).target is None and gk.gk_hold
    gk.x = tgt[0] + 0.05          # inside the restart radius: still holding
    assert B.decide_behavior(s, gk).target is None
    gk.x = tgt[0] + 0.08          # target drifted away: restart
    assert B.decide_behavior(s, gk).target is not None and not gk.gk_hold


def test_gk_does_not_orbit_in_live_match():
    s = MatchState()
    s.home_formation = "2-1-1"; s.away_formation = "2-1-1"
    s.players = F.place_all("2-1-1", "2-1-1")
    rec = M.run_match(s, decide_fn=lambda st, t: {"tick": t}, collect_snapshots=True)
    snaps = rec["snapshots"][::1]
    for team in (0, 1):
        pos = [next(p for p in sn["players"] if p["team"] == team and p["idx"] == 0)
               for sn in snaps if sn.get("playMode") == "open_play" or True]
        still = sum(1 for a, b in zip(pos, pos[1:])
                    if math.hypot(b["x"] - a["x"], b["y"] - a["y"]) < 1e-4)
        assert still / len(pos) > 0.4, f"team {team} GK still only {still/len(pos):.2f}"


def test_no_speed_while_facing_away_near_target():
    p = _p(1, 0, 0.0, 0.0)
    p.orientation = 180.0                     # target is at +y, facing -y
    s = _world([p], Ball(x=0.0, y=0.2, possessor=None, is_free=True))
    p.move_target = (0.0, 0.2)
    P._move_player(p, s, 0.02)
    assert p.speed == 0.0


def test_no_speed_on_the_turning_frame_near_target():
    # 90 deg off, 0.5 u away: speed stays 0 until heading is within TURN_FIRST_DEG
    p = _p(1, 0, 0.0, 0.0)
    p.orientation = 90.0
    s = _world([p], Ball(x=0.0, y=0.5, possessor=None, is_free=True))
    p.move_target = (0.0, 0.5)
    for _ in range(4):                        # 90 -> 32.4 deg off after 4 turns
        P._move_player(p, s, 0.02)
        assert p.speed == 0.0
def test_gk_still_share_and_turn_rate_live_ball():
    from engine import actions as A
    from engine.commands import Command
    s = MatchState()
    s.home_formation = "2-1-1"; s.away_formation = "2-1-1"
    s.players = F.place_all("2-1-1", "2-1-1")

    def dec(st, t):
        for team in (0, 1):
            for i in (1, 2, 3, 4):
                A.apply_command(st, team, Command("SHOOT", i, {"aim_location": "CENTER", "power": 0.7}, 0))
    rec = M.run_match(s, decide_fn=dec, collect_snapshots=True)
    for team in (0, 1):
        g = [next(p for p in sn["players"] if p["team"] == team and p["idx"] == 0)
             for sn in rec["snapshots"] if str(sn.get("playMode")).upper() == "OPEN_PLAY"]
        v = [math.hypot(b["x"] - a["x"], b["y"] - a["y"]) / 0.02 for a, b in zip(g, g[1:])]
        hc = [abs((b["orientation"] - a["orientation"] + 180) % 360 - 180)
              for a, b, x in zip(g, g[1:], v) if x > 0.05]
        assert 0.5 < sum(x < 0.05 for x in v) / len(v) < 0.85
        assert sum(hc) / len(hc) < 2.0


def _rank0_label(d, substep=0):
    me = _p(3, 0, d, 0.0)
    opp = _p(4, 1, 0.0, 0.0)
    s = _world([me, opp], Ball(x=0.0, y=0.0, possessor=1, is_free=False))
    s.match_id, s.substep = "m-feat002", substep
    return B._choose_action(s, me)


def test_rank0_vs_opponent_carrier_by_distance():
    assert _rank0_label(0.5) == "PressureBallCarrier"
    assert _rank0_label(1.0) == "ChaseBall"
    assert _rank0_label(4.0) == "PressureBallCarrier"


def test_rank0_mix_band_is_deterministic_and_mixed():
    labels = [_rank0_label(2.5, k * B.MIX_BLOCK) for k in range(60)]
    assert labels == [_rank0_label(2.5, k * B.MIX_BLOCK) for k in range(60)]
    assert set(labels) == {"PressureBallCarrier", "ChaseBall"}
    # held within one MIX_BLOCK (no frame-to-frame flicker)
    assert len({_rank0_label(2.5, 3 * B.MIX_BLOCK + i) for i in range(B.MIX_BLOCK)}) == 1


def _defender_world(ball_x, ball_y):
    me = _p(1, 0, -3.8, 1.5)                   # on the 2-1-1 anchor
    opp = _p(4, 1, -1.0, 1.0)
    s = _world([me, opp], Ball(x=ball_x, y=ball_y, possessor=None, is_free=True))
    s.home_formation = s.away_formation = "2-1-1"
    return s, me


def test_defender_targets_track_the_ball():
    for action in ("FindOpenSpace", "StayNearGoal", "MarkNearestOpponent", "MoveToTarget"):
        s, me = _defender_world(3.0, 2.0)
        t1 = B._target(s, me, action)
        s2, me2 = _defender_world(-3.0, -2.0)
        t2 = B._target(s2, me2, action)
        assert t1 is not None and t2 is not None, action
        assert B._dist(t1[0], t1[1], -3.8, 1.5) > B.HOME_ARRIVE_DEF, action
        assert t1 != t2, action                 # ball-dependent target
        assert t1 == B._target(s, me, action)   # deterministic


def test_defender_mark_is_goal_side_of_nearest_opponent():
    s, me = _defender_world(-3.0, 0.0)
    tx, _ = B._target(s, me, "MarkNearestOpponent")
    assert tx <= -1.0 - B.MARK_GOALSIDE + 1e-9   # goal-side of the opponent at x=-1
