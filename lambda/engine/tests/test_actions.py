"""Task 3.5 tests — per-action application incl. invalid-possession no-ops.
Run: python3 engine/tests/test_actions.py
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

import pytest  # noqa: E402
from engine import actions as A  # noqa: E402
from engine import constants as c  # noqa: E402
from engine.commands import Command  # noqa: E402
from engine.state import MatchState, Player, Ball  # noqa: E402


def _fire(s, team, idx):
    """Release the player's pending strike now (skips the wind-up)."""
    p = s.player(team, idx)
    assert A.execute_strike(s, p, p.pending)
def _state():
    s = MatchState()
    # HOME 0-4, AWAY 0-4 at simple spots
    s.players = [
        Player(idx=0, team_id=0, x=-5.5, y=0.0),
        Player(idx=1, team_id=0, x=-3.0, y=1.0),
        Player(idx=2, team_id=0, x=0.0, y=0.0),
        Player(idx=3, team_id=0, x=2.0, y=-1.0),
        Player(idx=4, team_id=0, x=4.0, y=0.0),
        Player(idx=0, team_id=1, x=5.5, y=0.0),
        Player(idx=1, team_id=1, x=3.0, y=1.0),
        Player(idx=2, team_id=1, x=0.5, y=0.0),
        Player(idx=3, team_id=1, x=-2.0, y=-1.0),
        Player(idx=4, team_id=1, x=-4.0, y=0.0),
    ]
    return s


def _cmd(ct, pid, **params):
    return Command(command_type=ct, player_id=pid, parameters=params, duration=0)


def _give_ball(s, team, idx):
    for i, p in enumerate(s.players):
        if p.team_id == team and p.idx == idx:
            s.ball.possessor = i
            s.ball.is_free = False
            s.ball.x, s.ball.y = p.x, p.y
            return


# --- movement -------------------------------------------------------------
def test_move_to_sets_target_and_sprint():
    s = _state()
    A.apply_command(s, 0, _cmd("MOVE_TO", 2, target_x=6.0, target_y=1.0, sprint=True))
    p = s.player(0, 2)
    assert p.move_target == (6.0, 1.0)
    assert p.is_sprinting is True
    assert p.follow_target is None


def test_move_to_malformed_is_noop():
    s = _state()
    ok = A.apply_command(s, 0, _cmd("MOVE_TO", 2))    # no coords
    assert s.player(0, 2).move_target is None         # unchanged


def test_follow_player_resolves_target():
    s = _state()
    A.apply_command(s, 0, _cmd("FOLLOW_PLAYER", 1, target_player_id=2, target_team="HOME", distance=1.0))
    assert s.player(0, 1).follow_target == (0, 2)
    assert s.player(0, 1).move_target is None


# --- SHOOT ----------------------------------------------------------------
def test_shoot_requires_possession_noop():
    s = _state()                                       # nobody has the ball
    A.apply_command(s, 0, _cmd("SHOOT", 4, aim_location="BL", power=0.9))
    assert s.ball.possessor is None
    assert (s.ball.vx, s.ball.vy) == (0.0, 0.0)        # no launch


def test_shoot_launches_toward_home_goal():
    s = _state()
    _give_ball(s, 0, 4)                                # HOME fwd has ball
    A.apply_command(s, 0, _cmd("SHOOT", 4, aim_location="CENTER", power=1.0))
    assert s.player(0, 4).pending is not None          # held pending, not instant
    _fire(s, 0, 4)
    assert s.ball.possessor is None
    assert s.ball.vx > 0                               # toward +x (HOME attacks +x)
    speed = math.hypot(s.ball.vx, s.ball.vy)
    assert speed <= c.BALL_SPEED_MAX + 1e-6
    assert speed > 0


def test_shoot_away_toward_negative_x():
    s = _state()
    _give_ball(s, 1, 4)
    A.apply_command(s, 1, _cmd("SHOOT", 4, aim_location="CENTER", power=0.8))
    _fire(s, 1, 4)
    assert s.ball.vx < 0                               # AWAY attacks -x


def test_shoot_power_scales_speed():
    def launch(power):
        s = _state(); _give_ball(s, 0, 4)
        A.apply_command(s, 0, _cmd("SHOOT", 4, aim_location="CENTER", power=power))
        _fire(s, 0, 4)
        return math.hypot(s.ball.vx, s.ball.vy)
    assert launch(1.0) > launch(0.1)
    assert launch(1.0) == pytest.approx(c.SHOT_SPEED_BASE + c.SHOT_SPEED_PER_POWER, abs=0.5)
def test_shoot_is_pending_and_fires_when_ball_gained():
    s = _state()
    A.apply_command(s, 0, _cmd("SHOOT", 4, aim_location="CENTER", power=0.9))
    p = s.player(0, 4)
    assert p.pending is not None and (s.ball.vx, s.ball.vy) == (0.0, 0.0)
    s.ball.x, s.ball.y, s.ball.possessor, s.ball.is_free = p.x, p.y, 4, False
    from engine import physics
    for _ in range(c.SHOT_WINDUP_FRAMES + 2):
        physics.substep(s)
    assert s.ball.possessor is None and s.ball.vx > 8     # released after the wind-up
def test_shoot_corner_aims_follow_attacker_frame():
    assert A._aim_point(0, "TL")[1] == pytest.approx(c.SHOT_CORNER_Y)
    assert A._aim_point(0, "BR")[1] == pytest.approx(-c.SHOT_CORNER_Y)
    assert A._aim_point(1, "BR")[1] == pytest.approx(c.SHOT_CORNER_Y)   # AWAY mirrored in y
    assert A._aim_point(0, "TL")[2] is True and A._aim_point(0, "BL")[2] is False


# --- PASS -----------------------------------------------------------------
def test_pass_requires_possession_noop():
    s = _state()
    A.apply_command(s, 0, _cmd("PASS", 2, target_player_id=4, type="GROUND"))
    assert s.ball.possessor is None
    assert (s.ball.vx, s.ball.vy) == (0.0, 0.0)


def test_pass_launches_toward_teammate():
    s = _state()
    _give_ball(s, 0, 2)                                # HOME mid at (0,0)
    A.apply_command(s, 0, _cmd("PASS", 2, target_player_id=4, type="GROUND"))
    _fire(s, 0, 2)
    assert s.ball.possessor is None
    # teammate 4 at (4,0) -> ball heads +x
    assert s.ball.vx > 0
    assert math.hypot(s.ball.vx, s.ball.vy) <= c.BALL_SPEED_MAX + 1e-6


def test_pass_to_self_or_missing_noop():
    s = _state()
    _give_ball(s, 0, 2)
    A.apply_command(s, 0, _cmd("PASS", 2, target_player_id=2, type="GROUND"))  # self
    assert s.ball.possessor is not None                # still held (no-op)


# --- GK_DISTRIBUTE --------------------------------------------------------
def test_gk_distribute_only_gk():
    s = _state()
    _give_ball(s, 0, 2)                                # outfield has it
    A.apply_command(s, 0, _cmd("GK_DISTRIBUTE", 2, target_player_id=4, method="KICK"))
    assert s.ball.possessor is not None                # non-GK -> no-op


def test_gk_distribute_launches():
    s = _state()
    _give_ball(s, 0, 0)                                # GK has it
    A.apply_command(s, 0, _cmd("GK_DISTRIBUTE", 0, target_player_id=2, method="KICK"))
    _fire(s, 0, 0)
    assert s.ball.possessor is None
    assert math.hypot(s.ball.vx, s.ball.vy) == pytest.approx(c.GK_KICK_SPEED)


# --- defensive ------------------------------------------------------------
def test_press_ball_opponent_holds_accepted_and_sprints():
    s = _state()
    _give_ball(s, 1, 2)                                # AWAY idx2 at (0.5, 0) holds
    A.apply_command(s, 0, _cmd("PRESS_BALL", 3, intensity=0.9))
    p = s.player(0, 3)
    assert p.press_active and p.move_target == (0.5, 0.0)
    assert p.is_sprinting is True and p.coach_label == "CoachPressBall"


def test_press_ball_low_intensity_no_sprint():
    s = _state()
    _give_ball(s, 1, 2)
    A.apply_command(s, 0, _cmd("PRESS_BALL", 3, intensity=0.2))
    assert s.player(0, 3).is_sprinting is False


def test_press_ball_free_or_teammate_ball_is_noop():
    for holder in (None, (0, 2)):
        s = _state()
        if holder:
            _give_ball(s, *holder)
        before = dict(vars(s.player(0, 3)))
        A.apply_command(s, 0, _cmd("PRESS_BALL", 3, intensity=0.9))
        assert vars(s.player(0, 3)) == before


def test_press_ends_geometric_median_about_36_frames():
    from engine import physics
    lens = []
    for k in range(300):
        s = _state()
        s.match_id = f"m{k}"
        _give_ball(s, 1, 2)
        A.apply_command(s, 0, _cmd("PRESS_BALL", 3, intensity=0.9))
        p = s.player(0, 3)
        n = 0
        while p.press_active and n < 2000:
            s.substep += 1
            physics._target_for(p, s)
            n += 1
        assert p.coach_label == "" and p.move_target is None
        lens.append(n)
    lens.sort()
    assert 30 <= lens[len(lens) // 2] <= 42


def test_press_retargets_live_ball():
    from engine import physics
    s = _state()
    _give_ball(s, 1, 2)
    A.apply_command(s, 0, _cmd("PRESS_BALL", 3, intensity=0.9))
    s.ball.x, s.ball.y = -1.0, 2.0
    p = s.player(0, 3)
    s.substep = 7
    while physics._hash(s, p, "pressend") % 100000 < int(c.PRESS_END_HAZARD * 100000):
        s.substep += 1                                 # skip a frame where the press happens to end
    assert physics._target_for(p, s) == (-1.0, 2.0)


def test_mark_follows_opponent():
    s = _state()
    A.apply_command(s, 0, _cmd("MARK", 1, target_player_id=1, tightness="TIGHT"))
    # HOME idx1 marks AWAY idx1
    assert s.player(0, 1).mark_target == (1, 1)
    assert s.player(0, 1).is_sprinting is False        # MARK walks (1.0)


def test_intercept_sets_target():
    s = _state()
    s.ball.x, s.ball.y, s.ball.vx = 0.0, 0.0, 2.0
    A.apply_command(s, 0, _cmd("INTERCEPT", 3, aggressive=True))
    p = s.player(0, 3)
    assert p.move_target is not None
    assert p.is_sprinting is True


def test_intercept_teammate_holds_is_noop_opponent_accepted():
    s = _state()
    _give_ball(s, 0, 2)
    A.apply_command(s, 0, _cmd("INTERCEPT", 3, aggressive=True))
    assert s.player(0, 3).move_target is None
    s = _state()
    _give_ball(s, 1, 2)
    A.apply_command(s, 0, _cmd("INTERCEPT", 3, aggressive=True))
    assert s.player(0, 3).move_target is not None


def test_follow_distance_target_point():
    from engine import physics
    s = _state()
    A.apply_command(s, 0, _cmd("FOLLOW_PLAYER", 2, target_player_id=4, target_team="AWAY", distance=2))
    p = s.player(0, 2)
    assert p.follow_distance == 2.0
    tgt = s.player(1, 4)                               # (-4, 0); follower at (0, 0)
    x, y = physics._target_for(p, s)
    assert math.hypot(x - tgt.x, y - tgt.y) == pytest.approx(2.0 + c.FOLLOW_DISTANCE_SLACK)
    assert x > tgt.x                                   # on the follower's side
    A.apply_command(s, 0, _cmd("FOLLOW_PLAYER", 2, target_player_id=4, target_team="AWAY"))
    assert p.follow_distance is None
    assert physics._target_for(p, s) == (tgt.x, tgt.y)


def test_gk_throw_speed_distribution_and_kick_fixed():
    speeds = []
    for k in range(400):
        s = _state()
        s.match_id = f"t{k}"
        s.substep = k
        _give_ball(s, 0, 0)
        A.apply_command(s, 0, _cmd("GK_DISTRIBUTE", 0, target_player_id=2, method="THROW"))
        _fire(s, 0, 0)
        speeds.append(math.hypot(s.ball.vx, s.ball.vy))
    assert set(round(v, 2) for v in speeds) == {round(c.GK_THROW_SLOW_SPEED, 2), round(c.GK_KICK_SPEED, 2)}
    slow = sum(1 for v in speeds if v < 6) / len(speeds)
    assert abs(slow - c.GK_THROW_SLOW_P) < 0.08


@pytest.mark.parametrize("ct,params", [("SLIDE_TACKLE", {}), ("SET_STANCE", {"stance": 1})])
def test_slide_tackle_and_set_stance_change_nothing(ct, params):
    s = _state()
    _give_ball(s, 1, 2)                                # carrier within TACKLE_RADIUS of HOME idx2
    before = [dict(vars(p)) for p in s.players]
    ball = dict(vars(s.ball))
    assert A.apply_command(s, 0, _cmd(ct, 2, **params)) is False
    assert [dict(vars(p)) for p in s.players] == before
    assert dict(vars(s.ball)) == ball


def test_clear_override_clears_movement():
    s = _state()
    p = s.player(0, 2)
    p.move_target = (5.0, 5.0); p.is_sprinting = True
    A.apply_command(s, 0, Command("CLEAR_OVERRIDE", 2, {}, 0))
    assert p.move_target is None and p.is_sprinting is False


def test_unknown_command_noop():
    s = _state()
    ok = A.apply_command(s, 0, Command("NONSENSE", 2, {}, 0))
    assert ok is False


def test_missing_player_noop():
    s = _state()
    ok = A.apply_command(s, 0, _cmd("MOVE_TO", 9, target_x=1, target_y=1))  # pid 9 invalid slot
    # player() returns None for idx 9 -> no crash
    assert ok is False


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

def test_apply_command_does_not_store_command_name_in_last_action():
    s = _state()
    A.apply_command(s, 0, Command(command_type="SHOOT", player_id=1, parameters={}))
    assert s.player(0, 1).last_action == "Stay"
