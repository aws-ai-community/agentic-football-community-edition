"""Task 3.4 tests — 50 Hz physics sub-step: movement toward targets, stamina-
scaled speed, ball carry/possession, ±7/±3.5 bounds, determinism.
Run: python3 engine/tests/test_physics.py
"""

import copy
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from engine import physics as P  # noqa: E402
from engine import constants as c  # noqa: E402
from engine.state import MatchState, Player, Ball  # noqa: E402


def _player(idx=1, team=0, x=0.0, y=0.0, **kw):
    return Player(idx=idx, team_id=team, x=x, y=y, **kw)


def _state(players, ball=None):
    s = MatchState()
    s.players = players
    if ball is not None:
        s.ball = ball
    return s


# --- movement -------------------------------------------------------------
def _run(s, n):
    for _ in range(n):
        P.substep(s)


def test_moves_toward_move_target():
    p = _player(x=0.0, y=0.0)
    p.move_target = (3.0, 0.0)
    s = _state([p])
    P.substep(s)
    assert p.speed == c.PLAYER_ACCEL_PER_FRAME      # ramps +0.2 from rest
    assert p.orientation == c.PLAYER_TURN_MAX_DEG   # 0 (=+y) turns toward +x
    assert p.x > 0.0
    _run(s, 100)
    assert p.x > 1.8 and abs(p.orientation - 90.0) < 5.0     # 90 = +x


def test_reaches_and_stops_at_target():
    p = _player(x=0.0, y=0.0)
    p.move_target = (0.0, 2.0)            # straight along +y (orientation 0)
    s = _state([p])
    _run(s, 300)
    assert abs(p.y - 2.0) < 0.05 and abs(p.x) < 1e-9
    assert p.speed == 0.0                 # braked to rest on the target


def test_follow_target_tracks_live():
    chaser = _player(idx=1, team=0, x=0.0, y=0.0)
    prey = _player(idx=2, team=0, x=5.0, y=0.0)
    chaser.follow_target = (0, 2)         # follow team 0 idx 2
    s = _state([chaser, prey])
    P.substep(s)
    assert chaser.x > 0.0                 # moved toward prey


def test_idle_player_holds_position():
    p = _player(x=1.0, y=1.0)
    s = _state([p])
    P.substep(s)
    assert (p.x, p.y) == (1.0, 1.0)
    assert p.speed == 0.0


# --- bounds ---------------------------------------------------------------
def test_players_never_leave_pitch():
    p = _player(x=6.9, y=3.4)
    p.move_target = (100.0, 100.0)        # way off-pitch
    p.is_sprinting = True
    s = _state([p])
    for _ in range(c.SUBSTEPS_PER_TICK):
        P.substep(s)
    assert -c.PLAYER_BOUND_X <= p.x <= c.PLAYER_BOUND_X
    assert -c.PLAYER_BOUND_Y <= p.y <= c.PLAYER_BOUND_Y


# --- stamina --------------------------------------------------------------
def test_sprint_drains_stamina():
    p = _player(x=0.0, y=0.0, stamina=1.0, is_sprinting=True)
    p.move_target = (7.0, 0.0)
    s = _state([p])
    for _ in range(c.SUBSTEPS_PER_TICK):
        P.substep(s)
    # ~2s of sprint ≈ 0.165*2 = 0.33 drop
    assert p.stamina < 1.0
    assert abs((1.0 - p.stamina) - c.STAMINA_DRAIN_PER_S_SPRINT * 2.0) < 0.02


def test_idle_regenerates_stamina():
    p = _player(x=0.0, y=0.0, stamina=0.5)   # idle, no target
    s = _state([p])
    for _ in range(c.SUBSTEPS_PER_TICK):
        P.substep(s)
    assert p.stamina > 0.5
    assert abs((p.stamina - 0.5) - c.STAMINA_REGEN_PER_S * 2.0) < 0.02


def test_stamina_clamped_0_1():
    p = _player(stamina=0.01, is_sprinting=True)
    p.move_target = (7.0, 0.0)
    s = _state([p])
    for _ in range(c.SUBSTEPS_PER_TICK * 5):
        P.substep(s)
    assert 0.0 <= p.stamina <= 1.0


def test_stamina_does_not_scale_speed():
    p = _player(x=0.0, stamina=0.0, is_sprinting=True)
    p.move_target = (0.0, 6.0)
    s = _state([p])
    _run(s, 60)
    assert abs(p.speed - c.PLAYER_SPRINT_SPEED) < 1e-9    # sprint 1.5 at 0 stamina


# --- ball / possession ----------------------------------------------------
def test_nearest_player_gains_loose_ball():
    near = _player(idx=1, team=0, x=0.2, y=0.0)
    far = _player(idx=2, team=0, x=5.0, y=0.0)
    ball = Ball(x=0.0, y=0.0, possessor=None)
    s = _state([near, far], ball)
    P.substep(s)
    assert s.ball.possessor == 0          # index of `near`
    assert not s.ball.is_free


def test_loose_ball_out_of_range_stays_free():
    p = _player(idx=1, team=0, x=5.0, y=0.0)
    ball = Ball(x=0.0, y=0.0, possessor=None)
    s = _state([p], ball)
    P.substep(s)
    assert s.ball.possessor is None
    assert s.ball.is_free


def test_carried_ball_follows_possessor():
    p = _player(idx=1, team=0, x=0.0, y=0.0, orientation=0.0)
    p.move_target = (5.0, 0.0)
    ball = Ball(x=0.0, y=0.0, possessor=0)
    s = _state([p], ball)
    P.substep(s)
    # ball should sit near the carrier, not at origin
    assert P._dist(s.ball.x, s.ball.y, p.x, p.y) <= c.POSSESSION_RADIUS
    assert not s.ball.is_free


def test_loose_ball_has_no_drag():
    # at or below the 2.93 u/s rolling floor a loose ball keeps constant velocity
    ball = Ball(x=0.0, y=0.0, vx=2.5, vy=0.0, possessor=None)
    s = _state([_player(x=-5.0, y=3.0)], ball)     # no one near
    _run(s, 50)
    assert s.ball.vx == 2.5                         # constant horizontal velocity
    assert abs(s.ball.x - 2.5) < 1e-9
def test_rolling_ball_slows_to_floor():
    ball = Ball(x=0.0, y=0.0, vx=4.13, vy=0.0, possessor=None)
    s = _state([_player(x=-5.0, y=3.0)], ball)
    _run(s, 10)
    assert 2.93 < s.ball.vx < 3.5
    _run(s, 40)
    assert abs(s.ball.vx - c.BALL_ROLL_FLOOR) < 1e-9
def test_possession_tie_break_deterministic():
    # two equidistant players -> lowest (team_id, idx) wins
    a = _player(idx=3, team=1, x=0.1, y=0.0)
    b = _player(idx=1, team=0, x=-0.1, y=0.0)
    ball = Ball(x=0.0, y=0.0, possessor=None)
    a.tackle_cooldown = b.tackle_cooldown = 1000      # isolate possession from tackles
    s = _state([a, b], ball)
    P.substep(s)
    # b is team 0 idx 1 -> wins; it's index 1 in the list
    assert s.ball.possessor == 1
    assert s.players[s.ball.possessor].team_id == 0



def test_speed_change_and_turn_are_clamped_per_frame():
    p = _player(x=0.0, y=0.0, is_sprinting=True)
    s = _state([p])
    prev_v, prev_o = 0.0, p.orientation
    targets = [(6.0, 3.0), (-6.0, -3.0), (6.0, -3.0), (-5.0, 3.0)]
    for k in range(800):
        p.move_target = targets[(k // 100) % len(targets)]   # forces reversals
        P.substep(s)
        assert abs(p.speed - prev_v) <= c.PLAYER_ACCEL_PER_FRAME + 1e-9
        do = (p.orientation - prev_o + 180.0) % 360.0 - 180.0
        assert abs(do) <= c.PLAYER_TURN_MAX_DEG + 1e-9
        assert p.speed <= c.PLAYER_SPRINT_SPEED + 1e-9
        prev_v, prev_o = p.speed, p.orientation


def test_walk_caps_at_one_and_sprint_at_one_and_a_half():
    walker = _player(idx=1, x=-3.0, y=-3.0)
    sprinter = _player(idx=2, x=-3.0, y=3.0, is_sprinting=True)
    walker.move_target = (3.0, -3.0)
    sprinter.move_target = (3.0, 3.0)
    s = _state([walker, sprinter])
    _run(s, 100)
    assert abs(walker.speed - 1.0) < 1e-9
    assert abs(sprinter.speed - 1.5) < 1e-9


def test_orientation_is_atan2_vx_vy_zero_is_plus_y():
    p = _player(x=0.0, y=0.0)
    p.move_target = (0.0, -3.0)           # straight along -y => 180 deg
    s = _state([p])
    _run(s, 40)
    assert abs(p.orientation - 180.0) < 5.0      # heading converges on the target
    assert p.vy < 0


def test_reversal_takes_about_13_frames_of_turning():
    p = _player(x=0.0, y=0.0, is_sprinting=True)
    p.move_target = (0.0, 5.0)
    s = _state([p])
    _run(s, 30)
    p.move_target = (0.0, -5.0)
    n = 0
    while abs(p.orientation - 180.0) > 10.0 and n < 50:
        P.substep(s)
        n += 1
    assert 11 <= n <= 14                  # ~180 deg / 14.4 deg per frame


# --- ball physics ---------------------------------------------------------
def test_ball_gravity_floor_and_bounce():
    ball = Ball(x=0.0, y=0.0, h=1.0, vh=0.0, possessor=None)
    s = _state([_player(x=-6.0, y=3.0)], ball)
    for _ in range(25):
        P.substep(s)
    assert s.ball.h < 1.0                               # falling
    peak_after_bounce = 0.0
    for _ in range(200):
        P.substep(s)
        assert s.ball.h >= c.BALL_FLOOR_H - 1e-12
        peak_after_bounce = max(peak_after_bounce, s.ball.h)
    assert s.ball.h == c.BALL_FLOOR_H and s.ball.vh == 0.0   # settled


def test_side_wall_reflects_with_restitution():
    ball = Ball(x=0.0, y=3.55, vx=1.0, vy=2.0, possessor=None)
    s = _state([_player(x=-6.0, y=-3.0)], ball)
    _run(s, 5)
    assert s.ball.y <= c.BALL_WALL_Y
    assert s.ball.vy < 0 and abs(s.ball.vy + 0.5) < 1e-9     # -2.0 * 0.25
    assert s.ball.vx == 1.0


def test_end_wall_outside_posts_reflects_but_mouth_is_open():
    wall = Ball(x=6.55, y=2.0, vx=4.0, vy=0.0, possessor=None)
    s = _state([_player(x=-6.0, y=-3.0)], wall)
    _run(s, 5)
    assert s.ball.x <= c.BALL_WALL_X and s.ball.vx < 0
    mouth = Ball(x=6.55, y=0.0, vx=4.0, vy=0.0, possessor=None)
    s2 = _state([_player(x=-6.0, y=-3.0)], mouth)
    _run(s2, 15)
    assert s2.ball.x > 6.95                                # runs through the mouth


def test_goal_requires_mouth_and_height():
    from engine import goals
    assert goals.is_goal(7.0, 0.9, 0.5) == c.HOME_TEAM_ID
    assert goals.is_goal(7.0, 0.95, 0.5) is None
    assert goals.is_goal(7.0, 0.0, 0.9) is None
    assert goals.is_goal(-7.0, -0.9, 0.2) == c.AWAY_TEAM_ID


# --- possession / steals / GK --------------------------------------------
def test_acquire_within_one_and_a_half_units_not_beyond():
    near = _player(idx=1, x=1.4, y=0.0)
    s = _state([near], Ball(x=0.0, y=0.0, vx=1.5, target=0))   # own-side receiver: radius 1.5
    P.substep(s)
    assert s.ball.possessor == 0
    blip = _player(idx=1, x=1.9, y=0.0)        # 1.5 < d <= 2.0: a one-frame touch, ball rolls on
    s = _state([blip], Ball(x=0.0, y=0.0, vx=1.5, target=0))
    P.substep(s)
    assert s.ball.possessor is None and s.players[0].blip_freeze > 0
    far = _player(idx=1, x=2.1, y=0.0)
    s = _state([far], Ball(x=0.0, y=0.0, vx=1.5, target=0))
    P.substep(s)
    assert s.ball.possessor is None
    other = _player(idx=1, x=1.9, y=0.0)                  # not the receiver: no possession
    s = _state([other], Ball(x=0.0, y=0.0, vx=1.5))
    P.substep(s)
    assert s.ball.possessor is None


def test_lofted_ball_is_not_acquired():
    s = _state([_player(idx=1, x=0.5)], Ball(x=0.0, y=0.0, h=2.0, vh=0.0))
    P.substep(s)
    assert s.ball.possessor is None


def test_kicker_cooldown_blocks_reacquire():
    p = _player(idx=1, x=0.0, y=0.0)
    p.kick_cooldown = c.KICK_COOLDOWN_FRAMES
    s = _state([p], Ball(x=0.3, y=0.0))
    _run(s, c.KICK_COOLDOWN_FRAMES - 1)
    assert s.ball.possessor is None
    _run(s, 2)
    assert s.ball.possessor == 0


def _gk_shot(sub, vx=-14.0, gk_y=0.0):
    gk = _player(idx=0, team=0, x=-6.0, y=gk_y)
    s = _state([gk], Ball(x=-4.6, y=0.0, vx=vx, vy=0.0))
    s.substep = sub
    _run(s, 6)
    return s


def test_gk_slow_ball_caught_certainly_within_radius_only():
    for sub in range(0, 200, 7):
        s = _state([_player(idx=0, team=0, x=-6.0, y=0.0)],
                   Ball(x=-5.0, y=0.0, vx=-5.0, vy=0.0))
        s.substep = sub
        P.substep(s)
        assert s.ball.possessor == 0
    miss = _player(idx=0, team=0, x=-6.0, y=2.5)
    s = _state([miss], Ball(x=-4.6, y=0.0, vx=-3.0, vy=0.0))
    P.substep(s)
    assert s.ball.possessor is None


def test_gk_holds_about_45_percent_of_shots_rolled_once_per_shot():
    n = 400
    held = sum(_gk_shot(sub * 13).ball.possessor == 0 for sub in range(n))
    assert 0.35 * n <= held <= 0.55 * n
    assert [_gk_shot(sub * 13).ball.possessor for sub in range(30)] == \
        [_gk_shot(sub * 13).ball.possessor for sub in range(30)]       # deterministic
    # a missed shot is not re-rolled on later frames inside the radius
    miss = next(_gk_shot(k) for k in range(100) if _gk_shot(k).ball.possessor is None)
    assert miss.ball.gk_save is False


def test_outfielder_never_acquires_ball_faster_than_ten():
    for vx in (10.5, 14.0):
        p = _player(idx=1, team=0, x=0.3, y=0.0)
        s = _state([p], Ball(x=-0.6, y=0.0, vx=vx))
        P.substep(s)                      # in reach (2.0) but too fast
        assert s.ball.possessor is None
    p = _player(idx=1, team=0, x=0.3, y=0.0)
    s = _state([p], Ball(x=-0.6, y=0.0, vx=9.0))
    P.substep(s)
    assert s.ball.possessor == 0


def test_stationary_ball_acquired_within_reach_not_beyond():
    s = _state([_player(idx=1, x=0.9)], Ball(x=0.0, y=0.0))
    P.substep(s)
    assert s.ball.possessor == 0
    s = _state([_player(idx=1, x=1.4)], Ball(x=0.0, y=0.0))
    P.substep(s)
    assert s.ball.possessor == 0                        # own side (no last toucher): 1.5
    s = _state([_player(idx=1, x=1.7)], Ball(x=0.0, y=0.0))
    P.substep(s)
    assert s.ball.possessor is None


def test_fast_ball_bounces_off_player_with_restitution_quarter():
    # still player, ball arriving at 14 u/s head-on: normal speed -> -0.25*14
    p = _player(idx=1, team=0, x=0.0, y=0.0)
    s = _state([p], Ball(x=0.3, y=0.0, vx=-14.0))
    P.substep(s)           # ball now at x=0.02 (within 0.4), approaching
    assert s.ball.possessor is None
    assert abs(s.ball.vx - 3.5) < 1e-6 and abs(s.ball.vy) < 1e-9
    # oblique hit on a player: normal relative speed * -0.25, tangent kept
    p = _player(idx=1, team=0, x=0.0, y=0.0)
    s = _state([p], Ball(x=0.3, y=0.2, vx=-10.0, vy=-2.0))
    b = s.ball
    bx, by = b.x + b.vx * 0.02, b.y + b.vy * 0.02       # position after the move step
    nx, ny = bx - p.x, by - p.y
    d = math.hypot(nx, ny)
    nx, ny = nx / d, ny / d
    tx, ty = -ny, nx
    rel = (b.vx - p.vx, b.vy - p.vy)
    vn0, vt0 = rel[0] * nx + rel[1] * ny, rel[0] * tx + rel[1] * ty
    P.substep(s)
    assert s.ball.possessor is None
    rel = (b.vx - p.vx, b.vy - p.vy)
    assert abs((rel[0] * nx + rel[1] * ny) - (-0.25 * vn0)) < 0.05
    assert abs((rel[0] * tx + rel[1] * ty) - vt0) < 0.05


def test_ball_leaving_kicker_does_not_bounce():
    p = _player(idx=1, team=0, x=0.0, y=0.0)
    s = _state([p], Ball(x=0.2, y=0.0, vx=5.0))
    p.kick_cooldown = 28
    P.substep(s)
    assert s.ball.vx > 4.9                               # only the rolling decel, no bounce




def _carrier_state(x, team=0, match_id="m"):
    c_ = _player(idx=2, team=team, x=x, y=0.0)
    s = _state([c_], Ball(x=x, y=0.0, possessor=0))
    s.match_id = match_id
    s.phase = "live"
    s.play_mode = "OPEN_PLAY"
    return s, c_


def test_default_ai_shoots_weakly_inside_5_55_only_and_deterministically():
    def run(x, mid="m", frames=1500):
        s, p = _carrier_state(x, match_id=mid)
        released = None
        for f in range(frames):
            p.last_action = "x"
            P._default_shot(s, p, "AdvanceToGoalWithBall")
            s.substep += 1
            if s.ball.possessor is None:
                released = (f, math.hypot(s.ball.vx, s.ball.vy), s.ball.vh, s.ball.vx, s.ball.vy)
                break
        return released
    assert run(0.0) is None                          # 7.0 from goal: never
    r = run(4.0)                                     # 3.0 from goal
    assert r is not None
    f, spd, vh, vx, vy = r
    assert f >= c.DEFAULT_SHOOT_WINDUP_FRAMES - 1    # wind-up first
    assert abs(spd - c.DEFAULT_SHOOT_SPEED) < 1e-6 and vh == c.DEFAULT_SHOOT_VH
    assert vx > 0
    assert run(4.0) == r                             # same seed -> same shot
    assert run(4.0, mid="other") != r                # different seed -> different


def test_default_ai_shot_rate_is_the_tuned_permille_per_frame():
    s, p = _carrier_state(5.0)
    starts = 0
    for f in range(20000):
        p.shot_windup = 0
        P._default_shot(s, p, "AdvanceToGoalWithBall")
        starts += p.shot_windup > 0
        s.substep += 1
    assert 0.8 * c.DEFAULT_SHOOT_PERMILLE / 1000 * 20000 <= starts <= 1.25 * c.DEFAULT_SHOOT_PERMILLE / 1000 * 20000


def test_default_ai_gk_and_commanded_carrier_never_auto_shoot():
    s, p = _carrier_state(6.0)
    p.idx = 0
    for _ in range(3000):
        P._default_shot(s, p, "AdvanceToGoalWithBall")
        s.substep += 1
    assert p.shot_windup == 0 and s.ball.possessor == 0


def test_carried_ball_sits_point_two_ahead_along_orientation():
    p = _player(idx=1, x=0.0, y=0.0, orientation=90.0)      # facing +x
    s = _state([p], Ball(x=0.0, y=0.0, possessor=0))
    _run(s, 20)
    assert abs(s.ball.x - (p.x + 0.2)) < 1e-6 and abs(s.ball.y - p.y) < 1e-6


def _slide_scene(dist=0.8, label="ChaseBall", seed=0, facing=False):
    carrier = _player(idx=1, team=0, x=0.0, y=0.0)
    tackler = _player(idx=1, team=1, x=dist, y=0.0)
    if facing:                                      # running at the carrier
        tackler.orientation, tackler.vx = 270.0, -1.0
    tackler.last_action = label
    s = _state([carrier, tackler], Ball(x=0.0, y=0.0, possessor=0))
    s.substep = 1000 + seed * 7
    return s, carrier, tackler
def _forced_slide(dist, seed, lockout=0):
    """Start a slide now (skipping the hazard roll) and run it to the end."""
    s, carrier, tackler = _slide_scene(dist, seed=seed)
    tackler.tackle_lockout = lockout
    P._start_slide(s, tackler, 0)
    for _ in range(40):
        P.substep(s)
        if tackler.tackle_lockout > 0:
            tackler.tackle_lockout = lockout            # hold the lockout constant
        carrier.tackle_lockout = 0
        if s.ball.possessor == 1:
            break
        s.ball.possessor = 0 if s.ball.possessor is None else s.ball.possessor
    return s.ball.possessor == 1
def test_slide_start_hazard_by_distance_band():
    """Per-frame start chance follows SLIDE_HAZARD_BANDS (deterministic hashes, many seeds)."""
    from engine import behavior_slide as BS
    n = 1500
    for dist, pm in ((0.3, 8), (1.0, 70), (1.4, 120), (2.2, 140), (4.5, 0)):
        assert BS.start_permille(dist, 1.0, 1.0) == pm
        started = 0
        for k in range(n):
            s, _, tackler = _slide_scene(dist, seed=k)
            P.substep(s)
            started += tackler.slide_frames > 0
        assert abs(started / n - pm / 1000.0) <= 0.03 + 0.2 * pm / 1000.0, (dist, started)
def test_slide_start_distance_spread_matches_lunge_not_contact():
    """Tacklers spread over a distance range (uniform via hashes): starts are far from the
    carrier, not on top of him."""
    from engine import behavior_slide as BS
    dists = []
    for k in range(4000):
        d = 0.3 + 2.2 * (P.zlib.crc32(f"d{k}".encode()) % 10000) / 10000.0
        s, _, tackler = _slide_scene(d, seed=k)
        P.substep(s)
        if tackler.slide_frames > 0:
            dists.append(d)
    dists.sort()
    med = dists[len(dists) // 2]
    assert 1.2 <= med <= 2.0 and dists[len(dists) // 10] >= 0.6
    assert BS.start_permille(2.2, 1.5, 1.5) == c.SLIDE_PURSUIT_PERMILLE   # tail chase
def test_slide_needs_chase_label_opponent_and_range():
    for dist, label, team in ((1.0, "TackleBall", 1), (1.0, "MarkNearestOpponent", 1),
                              (1.0, "PressureBallCarrier", 1), (1.0, "ChaseBall", 0),
                              (4.5, "ChaseBall", 1)):
        for k in range(30):
            s, _, tackler = _slide_scene(dist, label, seed=k)
            tackler.team_id = team
            _run(s, 3)
            assert tackler.slide_frames == 0, (dist, label, team)
def test_slide_profile_21_frames_burst_then_decay_label_chaseball():
    s, carrier, tackler = _slide_scene(1.3)
    P._start_slide(s, tackler, 0)
    x0 = tackler.x
    speeds, labels = [], []
    for _ in range(c.SLIDE_FRAMES):
        P.substep(s)
        speeds.append(tackler.speed)
        labels.append(tackler.last_action)
    assert tackler.slide_frames == 0
    assert 5.8 <= max(speeds) <= 6.0 and speeds[0] == max(speeds)
    assert all(a >= b for a, b in zip(speeds, speeds[1:])) and speeds[-1] == 0.0
    assert set(labels) == {"ChaseBall"}
    travelled = abs(tackler.x - x0)
    assert 1.1 <= travelled <= 1.35 and tackler.x < x0      # lunges toward the carrier
def test_slide_steal_frame_is_sampled_mostly_13_to_20():
    offs = []
    for k in range(3000):
        s, carrier, tackler = _slide_scene(1.2, seed=k, facing=True)
        P._start_slide(s, tackler, 0)
        if not tackler.slide_win:
            continue
        want = tackler.slide_steal_at
        for f in range(1, 40):
            P.substep(s)
            if s.ball.possessor == 1:
                offs.append(f)
                assert f == want
                break
    assert len(offs) > 200 and min(offs) >= 1 and max(offs) <= 32
    mid = sum(1 for f in offs if 13 <= f <= 20) / len(offs)
    assert 0.6 <= mid <= 0.8
def test_steal_probability_monotone_in_facing_and_speed_conditioned():
    from engine import behavior_slide as BS
    carrier = _player(idx=1, team=0, x=0.0, y=0.0)
    probs = []
    for ori in (90.0, 315.0, 290.0, 270.0):        # facing -> cos 0 (away), 0.71, 0.94, 1.0
        t = _player(idx=1, team=1, x=1.0, y=0.0, orientation=ori, vx=-1.0)
        probs.append(BS.steal_probability(t, carrier))
    assert all(a < b for a, b in zip(probs, probs[1:]))
    assert probs[0] < 0.06 and 0.2 <= probs[-1] <= 0.3
    still = _player(idx=1, team=1, x=1.0, y=0.0, orientation=270.0)
    assert BS.steal_probability(still, carrier) < 0.12
def _failed_slides(n=600):
    out = []
    for k in range(n):
        s, carrier, tackler = _slide_scene(1.2, seed=k)
        P._start_slide(s, tackler, 0)
        if tackler.slide_win:
            continue
        _run(s, c.SLIDE_FRAMES)
        kind, frames = tackler.post_kind, tackler.post_frames
        moved = 0.0
        for _ in range(frames):
            x = tackler.x
            P.substep(s)
            moved += abs(tackler.x - x) + tackler.speed
        out.append((kind, frames + 1, moved, tackler.post_kind))
    return out
def test_failed_tackler_stands_or_falls_still():
    rows = _failed_slides()
    stand = [f for k, f, _, _ in rows if k == "stand"]
    fall = [f for k, f, _, _ in rows if k == "fall"]
    assert 0.65 <= len(stand) / len(rows) <= 0.85
    stand.sort()
    assert 16 <= stand[len(stand) // 2] <= 18 and min(stand) >= 16 and max(stand) <= 25
    assert set(fall) <= {37, 53}
    assert all(m == 0.0 for _, _, m, _ in rows)             # v = 0 while standing / fallen
    assert all(after == "" for _, _, _, after in rows)      # the state ends
def test_successful_tackler_resumes_and_carrier_often_falls():
    falls = wins = 0
    for k in range(3000):
        s, carrier, tackler = _slide_scene(1.2, seed=k, facing=True)
        P._start_slide(s, tackler, 0)
        if not tackler.slide_win:
            continue
        wins += 1
        _run(s, 40)
        assert tackler.post_frames == 0
        falls += carrier.post_kind == "fall" or carrier.post_frames > 0 or s.ball.possessor != 1
    assert wins > 200
    rate = falls / wins
    assert 0.44 <= rate <= 0.64
def test_snapshot_exposes_pose():
    from engine import match
    s, carrier, tackler = _slide_scene(1.2)
    tackler.post_frames, tackler.post_kind = 10, "fall"
    snap = match.snapshot(s)
    assert snap["players"][1]["pose"] == "fall" and snap["players"][0]["pose"] is None
def test_restart_clears_slide_and_post_states():
    from engine import lifecycle
    s, carrier, tackler = _slide_scene(1.2)
    P._start_slide(s, tackler, 0)
    carrier.post_frames, carrier.post_kind = 30, "fall"
    s.restart_kind = "goal"
    orig = lifecycle.advance_restart
    lifecycle.advance_restart = lambda state, dt: None
    try:
        P.substep(s)
    finally:
        lifecycle.advance_restart = orig
    for p in (carrier, tackler):
        assert p.slide_frames == 0 and p.post_frames == 0 and p.post_kind == ""
        assert p.slide_steal_at == 0 and p.slide_fall_at == 0
def test_no_slide_on_gk_carrier():
    for k in range(60):
        s, carrier, tackler = _slide_scene(1.2, seed=k)
        carrier.idx = 0                               # the carrier is a goalkeeper
        _run(s, 2)
        assert tackler.slide_frames == 0
def test_slide_victim_lockout_lowers_success():
    n = 400
    locked = sum(_forced_slide(1.2, k, lockout=50) for k in range(n))
    assert locked < 0.08 * n
def test_slide_reattempt_needs_150_frames():
    s, carrier, tackler = _slide_scene(1.2)
    P._start_slide(s, tackler, 0)
    assert tackler.tackle_cooldown == c.SLIDE_COOLDOWN_FRAMES == 150
def test_slide_rate_is_cooldown_limited():
    s, carrier, tackler = _slide_scene(1.4)
    starts, prev = 0, 0
    for _ in range(1500):
        s.ball.possessor = 0
        tackler.x, tackler.y = 1.4, 0.0                 # keep him in range
        P.substep(s)
        starts += tackler.slide_frames > prev
        prev = tackler.slide_frames
    assert 7 <= starts <= 10                                # 1500 frames / >= 150 gap
def test_goalkeeper_never_slides():
    s, _, tackler = _slide_scene(1.2)
    tackler.idx = 0
    _run(s, 100)
    assert tackler.slide_frames == 0
def test_lunge_and_attempt_never_on_same_player_frame():
    for k in range(3000):
        s, carrier, tackler = _slide_scene(0.35, seed=k)
        P.substep(s)
        assert not (tackler.slide_frames > 0 and tackler.flash_label == "TackleBall")
def test_default_match_slides_are_deterministic():
    from engine import match
    from engine import lifecycle
    from engine.state import MatchState
    def run():
        st = MatchState()
        st.home_formation, st.away_formation = "2-1-1", "2-1-1"
        lifecycle.run_pre_kickoff(st)
        st.match_id = "det-slide"
        out = []
        def decide(state, t):
            for p in state.players:
                p.move_target = None
        rec = match.run_match(st, decide_fn=decide, collect_snapshots=True)
        for f, sn in enumerate(rec["snapshots"]):
            for i, pd in enumerate(sn["players"]):
                if pd["sliding"] or pd["pose"] or pd["action"] == "TackleBall":
                    out.append((f, i, pd["sliding"], pd["pose"], pd["action"]))
        return out
    assert run() == run()
# --- determinism ----------------------------------------------------------
def test_deterministic_same_input_same_output():
    def build():
        p1 = _player(idx=1, team=0, x=0.0, y=0.0, stamina=0.8, is_sprinting=True)
        p1.move_target = (6.0, 2.0)
        p2 = _player(idx=2, team=1, x=1.0, y=-1.0, stamina=0.6)
        p2.follow_target = (0, 1)
        ball = Ball(x=0.5, y=0.5, vx=3.0, vy=-1.0, possessor=None)
        return _state([p1, p2], ball)

    a = build()
    b = build()
    for _ in range(c.SUBSTEPS_PER_TICK):
        P.substep(a)
        P.substep(b)
    for pa, pb in zip(a.players, b.players):
        assert (pa.x, pa.y, pa.stamina, pa.speed) == (pb.x, pb.y, pb.stamina, pb.speed)
    assert (a.ball.x, a.ball.y, a.ball.possessor) == (b.ball.x, b.ball.y, b.ball.possessor)


def test_run_decision_tick_advances_game_time():
    p = _player(x=0.0, y=0.0)
    s = _state([p])
    t0 = s.game_time
    snaps = []
    P.run_decision_tick(s, on_substep=lambda st, i: snaps.append((st.substep, st.game_time)))
    assert len(snaps) == c.SUBSTEPS_PER_TICK
    assert abs((s.game_time - t0) - c.DECISION_TICK_S) < 1e-6
    assert s.substep == c.SUBSTEPS_PER_TICK


def test_speeds_within_range():
    p = _player(x=-6.0, y=0.0, stamina=1.0, is_sprinting=True)
    p.move_target = (6.0, 0.0)
    s = _state([p])
    peak = 0.0
    for _ in range(c.SUBSTEPS_PER_TICK):
        P.substep(s)
        peak = max(peak, p.speed)
    assert peak <= c.PLAYER_SPEED_MAX + 1e-6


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
def _commit_rate(x, age, n=3000):
    s, p = _carrier_state(x)
    fired = 0
    for i in range(n):
        s.substep = i
        p.ball_age = age
        p.pending, p.windup, p.windup_cmd = ("SHOOT", {"aim_location": "CENTER", "power": 0.7}), 0, None
        P._service_strike(s, p)
        fired += p.windup > 0
    return fired / n
def test_shot_commit_table_by_ball_age_and_distance():
    assert _commit_rate(0.0, 10) > 0.90               # held, 7 from goal
    assert _commit_rate(-6.0, 10) > 0.90
    assert 0.60 < _commit_rate(0.0, 0) < 0.76          # picked up on the label frame, near
    assert 0.18 < _commit_rate(-6.0, 0) < 0.32         # picked up, far
def test_coach_shoot_label_three_frames_then_advance_until_release():
    s, p = _carrier_state(4.0)
    p.ball_age = 10
    p.pending = ("SHOOT", {"aim_location": "CENTER", "power": 0.7})
    while p.windup == 0:                             # first substep whose commit roll passes
        P._service_strike(s, p)
        s.substep += 1
        p.pending = p.pending or ("SHOOT", {"aim_location": "CENTER", "power": 0.7})
    labels = [p.last_action]
    while s.ball.possessor is not None:
        P._service_strike(s, p)
        labels.append(p.last_action)
    assert labels[:3] == ["CoachShoot"] * 3
    assert set(labels[3:-1]) == {"AdvanceToGoalWithBall"}
def test_shoot_at_goal_label_three_frames_then_advance():
    s, p = _carrier_state(4.0)
    p.shot_windup = 0
    labels = []
    for i in range(200):
        s.substep = i
        p.last_action = "AdvanceToGoalWithBall"
        P._default_shot(s, p, "AdvanceToGoalWithBall")
        if p.shot_windup > 0 or labels:
            labels.append(p.last_action)
        if s.ball.possessor is None:
            break
    assert labels[:3] == ["ShootAtGoal"] * 3 and labels[3] == "AdvanceToGoalWithBall"
    assert "ShootAtGoal" not in labels[3:]
def _strike_trace(s, p, frames, begin=None):
    """Run service + clock per frame; list of (pose_active, released) per frame."""
    out = []
    for _ in range(frames):
        if begin is not None:
            begin(s, p)
        P._service_strike(s, p)
        P._strike_clock(s, p)
        s.substep += 1
        active = bool(p.strike_kind) and (p.strike_kind == "gk" or p.strike_age >= c.STRIKE_POSE_DELAY)
        out.append((active, p.strike_rel >= 0))
    return out
def _pose_runs(trace):
    runs, cur = [], 0
    for active, _ in trace:
        if active:
            cur += 1
        elif cur:
            runs.append(cur)
            cur = 0
    return runs + ([cur] if cur else [])
def _cmd_state(cmd, mid="strike"):
    s, p = _carrier_state(0.0, match_id=mid)
    s.players.append(_player(idx=3, team=0, x=3.0, y=0.0))
    p.ball_age = 10
    p.pending = cmd
    return s, p
def test_commanded_shoot_and_pass_pose_runs_from_windup_to_clip_end():
    for cmd, windup in ((("SHOOT", {"aim_location": "CENTER", "power": 0.7}), c.SHOT_WINDUP_FRAMES),
                        (("PASS", {"target_player_id": 3}), c.PASS_WINDUP_FRAMES)):
        found = False
        for k in range(40):                              # a SHOOT may fail its commit roll: retry seeds
            s, p = _cmd_state(cmd, mid="strike-%d" % k)
            tr = _strike_trace(s, p, 120)
            if not any(r for _, r in tr):
                continue
            found = True
            first = next(i for i, (a, _) in enumerate(tr) if a)
            rel = next(i for i, (_, r) in enumerate(tr) if r)
            assert rel - first >= 14
            assert rel - first == windup - c.STRIKE_POSE_DELAY + 1
            runs = _pose_runs(tr)
            assert runs in ([c.STRIKE_CLIP_SHORT - c.STRIKE_POSE_DELAY], [c.STRIKE_CLIP_LONG - c.STRIKE_POSE_DELAY])
            assert not p.strike_kind                      # clip over
            break
        assert found
def test_strike_without_release_leaves_no_pose_and_cancelled_windup_clears():
    # SHOOT whose commit roll fails: label only, never a pose
    cmd = ("SHOOT", {"aim_location": "CENTER", "power": 0.7})
    saw_label_only = False
    for k in range(60):
        s, p = _cmd_state(cmd, mid="nocommit-%d" % k)
        p.ball_age = 0
        tr = _strike_trace(s, p, 5)
        if not p.windup and p.last_action == "CoachShoot":
            saw_label_only = True
            assert not any(a for a, _ in tr) and not p.strike_kind
            break
    assert saw_label_only
    # wind-up under way, then the ball is lost: the clip ends at once and no later pose appears
    for k in range(40):
        s, p = _cmd_state(cmd, mid="strike-%d" % k)
        _strike_trace(s, p, 12)
        if p.windup > 0:
            break
    assert p.windup > 0 and p.strike_kind == "out"
    s.ball.possessor = None
    tr = _strike_trace(s, p, 100)
    assert not any(a for a, _ in tr) and not p.strike_kind
def test_default_shot_and_pass_pose_and_determinism():
    def run(mid):
        s, p = _carrier_state(4.0, match_id=mid)
        s.players.append(_player(idx=3, team=0, x=1.0, y=0.5))
        p.ball_age = 10
        tr = []
        for _ in range(400):
            P._default_shot(s, p, "AdvanceToGoalWithBall")
            P._default_pass(s, p, "AdvanceToGoalWithBall")
            P._strike_clock(s, p)
            s.substep += 1
            tr.append((p.strike_kind, p.strike_age, p.strike_rel))
            if s.ball.possessor is None:
                break
        return tr
    tr = run("dflt-a")
    assert tr == run("dflt-a")
    kinds = [k for k, _, _ in tr]
    assert "out" in kinds
    rels = [r for _, _, r in tr if r >= 0]
    assert rels and rels[0] >= 14
def test_gk_hold_then_strike_pose_ends_after_release_deterministically():
    def run():
        s, p = _carrier_state(-6.0, match_id="gkstrike")
        p.idx = 0
        s.players.append(_player(idx=3, team=0, x=-2.0, y=0.5))
        s.ball.possessor = 0
        tr = []
        for _ in range(c.GK_HOLD_BASE_AWAY + c.GK_CLIP_AWAY + 20):
            P._service_strike(s, p)
            P._strike_clock(s, p)
            s.substep += 1
            tr.append((p.ball_age, p.strike_kind, p.strike_age, p.strike_rel))
        return tr
    tr = run()
    assert tr == run()
    start = next(a for a, k, _, _ in tr if k == "gk")
    assert start == c.GK_STRIKE_START_AGE
    rel = next(a for _, k, a, r in tr if k == "gk" and r >= 0)
    assert 12 <= rel
    assert tr[-1][1] == ""                                # clip ended
