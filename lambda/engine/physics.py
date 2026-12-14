"""Task 3.4 — 50 Hz physics sub-step, kinematics and possession.

Between two agent decisions (~2s) the engine advances `SUBSTEPS_PER_TICK` (=100)
sub-steps at `SUBSTEP_DT_S` (=0.02s). Numbers are in constants.py. Each sub-step:

  1. Players: walk 1.0 / sprint 1.5 u/s. Speed changes by at most
     PLAYER_ACCEL_PER_FRAME (0.2) per frame; the heading turns at most
     PLAYER_TURN_MAX_DEG (14.4) per frame; velocity is along the heading and
     orientation = atan2(vx, vy) (0 = +y). Position += v_new * dt, clamped to
     |x| <= 6.4, |y| <= 3.6. Stamina (f5) drains 0.165/s sprinting and recovers
     0.15/s otherwise; it does NOT scale speed.
  2. Ball: no drag. Horizontal velocity is constant; gravity acts on height h
     (floor 0.143, restitution 0.25); side walls |y|=3.6 and end walls |x|=6.6
     (outside the posts) reflect with restitution 0.25. A carried ball eases to
     the carrier's foot (0.2 ahead along orientation).
  3. Possession: a free, non-lofted ball is acquired by the nearest player in
     reach (radii and speed limits in constants.py); a non-acquired ball within
     BALL_PLAYER_CONTACT_RADIUS of a player bounces off him.
     A ChaseBall defender near an opposing outfield carrier starts a slide
     tackle (lunge, behavior_slide / constants SLIDE_*), and a Pressure/CoachPress
     defender starts a standing tackle (TACKLE_*) that steals or knocks the ball
     loose; opposing outfield players also take the ball by contact (CONTACT_STEAL_*).
  4. There is no out-of-play: the ball is only stopped by the walls. Goals are
     detected by goals.check_and_apply_goal (|x| >= 7.0, |y| <= 0.917, h <= 0.82).

This module is pure and deterministic: same state in → same state out. It reads
the resolved movement intent that Task 3.5 (actions) writes onto each player as
`move_target` / `follow_target` / `is_sprinting`; when neither is set the player
decelerates to a stop (a held position). Nothing here calls agents or I/O.
"""

from __future__ import annotations

import math
import zlib
from typing import Optional

from . import constants as c
from .state import MatchState, Player, Ball
# Open play runs in regulation and in golden goal (the default AI must not freeze at 120 s).
LIVE_PHASES = ("live", "golden_goal")


# ---------------------------------------------------------------------------
# Small vector helpers
# ---------------------------------------------------------------------------
def _dist(ax: float, ay: float, bx: float, by: float) -> float:
    return math.hypot(ax - bx, ay - by)


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


def clamp_to_pitch(x: float, y: float) -> tuple[float, float]:
    """Clamp a PLAYER position to the player bounds (|x| <= 6.4, |y| <= 3.6)."""
    return (_clamp(x, -c.PLAYER_BOUND_X, c.PLAYER_BOUND_X),
            _clamp(y, -c.PLAYER_BOUND_Y, c.PLAYER_BOUND_Y))


# ---------------------------------------------------------------------------
def _update_stamina(p: Player, moving: bool, dt: float) -> None:
    """Sprinting (while moving) drains STAMINA_DRAIN_PER_S_SPRINT; anything else
    recovers STAMINA_REGEN_PER_S. Stamina never scales speed."""
    if p.is_sprinting and moving:
        p.stamina -= c.STAMINA_DRAIN_PER_S_SPRINT * dt
    else:
        p.stamina += c.STAMINA_REGEN_PER_S * dt
    p.stamina = _clamp(p.stamina, c.STAMINA_MIN, c.STAMINA_MAX)


def max_speed(p: Player) -> float:
    """Top speed available to a player: 1.5 sprinting, 1.0 otherwise."""
    return c.PLAYER_SPRINT_SPEED if p.is_sprinting else c.PLAYER_WALK_SPEED


# ---------------------------------------------------------------------------
# Movement intent
# ---------------------------------------------------------------------------
def _target_for(p: Player, state: MatchState) -> Optional[tuple[float, float]]:
    """Resolve the (x, y) a player is trying to reach this sub-step.

    Precedence:
      1. An explicit command target — `move_target` (MOVE_TO) or `follow_target`
         (FOLLOW_PLAYER, (team_id, idx), resolved live). This is the Layer-3 LLM
         command override.
      2. Otherwise the Layer-2 deterministic positional behaviour
         (behavior.decide_behavior) — chase/cover/support from live state. This
         is what keeps every player moving even when the
         LLM command (e.g. SHOOT with no ball) implies no movement.

    Also records the player's behaviour action string for the renderer. Returns
    None only if even Layer 2 yields no target (rare; then the player holds).
    """
    if p.press_active:
        if _hash(state, p, "pressend") % 100000 < int(c.PRESS_END_HAZARD * 100000):
            p.press_active = False
            p.move_target = None
            p.coach_label = ""
            p.is_sprinting = False
        else:
            p.move_target = (state.ball.x, state.ball.y)
    mt = getattr(p, "move_target", None)
    if mt is not None:
        if p.move_arrive and _dist(p.x, p.y, float(mt[0]), float(mt[1])) <= c.MOVE_TO_ARRIVE:
            p.move_target = None         # run ends on arrival; default AI resumes
            p.move_arrive = False
            p.is_sprinting = False
            p.last_action = p.coach_label or "CoachMoveTo"   # label shows on the arrival frame
            return None
        else:
            p.last_action = p.coach_label or "CoachMoveTo"
            return (float(mt[0]), float(mt[1]))
    mk = getattr(p, "mark_target", None)
    if mk is not None:
        other = state.player(int(mk[0]), int(mk[1]))
        if other is not None:
            adir = 1 if p.team_id == c.HOME_TEAM_ID else -1
            p.last_action = p.coach_label or "CoachMark"
            return (other.x - adir * c.MARK_GOALSIDE, other.y)
    ft = getattr(p, "follow_target", None)
    if ft is not None:
        other = state.player(int(ft[0]), int(ft[1]))
        if other is not None and other is not p:
            p.last_action = p.coach_label or "CoachFollow"
            d = p.follow_distance
            if d:
                dx, dy = p.x - other.x, p.y - other.y
                n = math.hypot(dx, dy)
                if n > 1e-9:
                    d += c.FOLLOW_DISTANCE_SLACK
                    return (other.x + dx / n * d, other.y + dy / n * d)
            return (other.x, other.y)
    if (getattr(state, "autonomous_behavior", True)
            and getattr(state, "phase", None) in LIVE_PHASES
            and state.play_mode == "OPEN_PLAY"):
        from . import behavior
        intent = behavior.decide_behavior(state, p)
        if intent.action:
            p.last_action = intent.action
        p.is_sprinting = bool(intent.sprint)
        _default_shot(state, p, intent.action)
        _default_pass(state, p, intent.action)
        if _holding(state, p):
            return None
        return intent.target
    return None


def _holding(state: MatchState, p: Player) -> bool:
    """Standing still for a strike: a command wind-up, or the kick-off taker's wait."""
    if p.recv_freeze > 0 or p.blip_freeze > 0 or (p.windup > 0 and p.windup_cmd is not None
                             and p.windup_cmd[0] != "SHOOT"):
        return True                 # a shooter keeps dribbling through his wind-up
    return state.kickoff_wait > 0 and state.kickoff_kicker is not None \
        and state.players[state.kickoff_kicker] is p
def _shot_commit_pct(state: MatchState, p: Player) -> int:
    """Chance a CoachShoot goes on to release, by situation at the label start
    (constants.SHOT_COMMIT_*)."""
    from . import actions
    if p.ball_age >= c.SHOT_HELD_FRAMES:
        return c.SHOT_COMMIT_HELD_PCT
    if _dist(p.x, p.y, actions.attacking_goal_x(p.team_id), 0.0) < c.SHOT_NEAR_DIST:
        return c.SHOT_COMMIT_NEAR_PCT
    return c.SHOT_COMMIT_FAR_PCT
def _service_strike(state: MatchState, p: Player) -> None:
    """Pending SHOOT/PASS/GK_DISTRIBUTE: start the wind-up at the first frame the
    player controls the ball; release when it ends (cancelled if the ball is lost)."""
    from . import actions, behavior_gk
    p.ball_age = p.ball_age + 1 if actions._has_ball(state, p) else 0
    if p.is_gk:
        if p.ball_age == 0:
            p.gk_release_at = 0
        elif p.windup == 0 and behavior_gk.service(state, p):
            return
    if p.windup > 0:
        if not actions._has_ball(state, p):
            p.windup, p.windup_cmd = 0, None
            return
        if p.windup_cmd[0] == "SHOOT":
            total = actions.WINDUP["SHOOT"]
            if total - p.windup >= c.SHOT_LABEL_FRAMES - 1:
                p.last_action = "AdvanceToGoalWithBall"
            else:
                p.last_action = "CoachShoot"
        p.windup -= 1
        if p.windup == 0:
            cmd, p.windup_cmd = p.windup_cmd, None
            actions.execute_strike(state, p, cmd)
        return
    kicker_wait = state.kickoff_wait > 0 and state.kickoff_kicker is not None \
        and state.players[state.kickoff_kicker] is p
    if p.pending is not None and actions._has_ball(state, p) and p.shot_windup == 0 \
            and not kicker_wait:
        cmd, p.pending = p.pending, None
        if cmd[0] == "SHOOT":
            p.last_action = "CoachShoot"
            p.start_pose = p.ball_age < c.SHOT_HELD_FRAMES
        if cmd[0] == "SHOOT" and not _roll(state, p, "commit", _shot_commit_pct(state, p)):
            return                  # CoachShoot shows but no shot follows
        p.windup_cmd = cmd
        p.windup = actions.WINDUP.get(cmd[0], c.SHOT_WINDUP_FRAMES)
        _strike_begin(state, p)
def _strike_begin(state: MatchState, p: Player) -> None:
    """Start the strike pose clip at the wind-up start of an outfield strike that will
    release (clip lengths: constants STRIKE_CLIP_*)."""
    p.strike_kind = "out"
    p.strike_age = 0
    p.strike_rel = -1
    p.strike_total = c.STRIKE_CLIP_LONG if _roll(state, p, "kickclip", c.STRIKE_CLIP_LONG_PCT) \
        else c.STRIKE_CLIP_SHORT
def _strike_clear(p: Player) -> None:
    p.strike_kind = ""
    p.strike_age = 0
    p.strike_rel = -1
    p.strike_total = 0
def _strike_clock(state: MatchState, p: Player) -> None:
    """Advance the strike pose clip once per substep. No release without a pose and no pose
    without a release: the clip ends when the ball is lost (or the wind-up is dropped)
    before the release, otherwise it runs to its clip length."""
    from . import actions
    has = actions._has_ball(state, p)
    if not p.strike_kind:
        if (p.is_gk and has and p.gk_release_at > 0 and p.ball_age >= c.GK_STRIKE_START_AGE
                and not (p.pending is not None and p.pending[0] == "SHOOT")):
            p.strike_kind, p.strike_age, p.strike_rel = "gk", 0, -1
            p.strike_total = c.GK_CLIP_HOME if p.team_id == c.HOME_TEAM_ID else c.GK_CLIP_AWAY
        return
    p.strike_age += 1
    if p.strike_rel < 0:
        if not has:
            _strike_clear(p)
        elif p.strike_kind == "out" and p.windup == 0 and p.shot_windup == 0 and p.pass_windup == 0:
            _strike_clear(p)                # wind-up dropped / release failed
        elif p.strike_kind == "gk" and p.strike_age > c.GK_CLIP_AWAY:
            _strike_clear(p)
    elif p.strike_age >= p.strike_total:
        _strike_clear(p)
def _kickoff_pass(state: MatchState) -> None:
    """The kick-off taker waits KICKOFF_WAIT_FRAMES, then passes backward at
    4.13 u/s (attack-relative -3.65 back, the rest lateral to the side opposite
    his own y). Cancelled if he loses the ball."""
    from . import actions
    if state.kickoff_wait <= 0 or state.kickoff_kicker is None:
        return
    k = state.players[state.kickoff_kicker]
    if not actions._has_ball(state, k):
        state.kickoff_wait, state.kickoff_kicker = 0, None
        return
    state.kickoff_wait -= 1
    if state.kickoff_wait > 0:
        return
    side = 1.0 if k.y <= 0.0 else -1.0
    mates = [j for j, q in enumerate(state.players)
             if q.team_id == k.team_id and q is not k and q.idx in (1, 2)]
    recv = max(mates, key=lambda j: state.players[j].y * side, default=None)
    if recv is None:
        state.kickoff_kicker, state.kickoff_wait = None, 0
        return
    r = state.players[recv]
    actions._launch_ball(state, k, r.x, r.y, c.KICKOFF_PASS_SPEED, vh=c.PASS_GROUND_VH)
    state.ball.target = recv
    k.last_action = "CoachPass"
    state.kickoff_kicker = None
    state.kickoff_wait = 0
    k.pending = None
def _wrap180(a: float) -> float:
    return (a + 180.0) % 360.0 - 180.0


def _move_player(p: Player, state: MatchState, dt: float) -> bool:
    """Advance one player one sub-step toward its target. Returns whether it moved.

    Kinematic model: desired speed (walk/sprint, braking near the target) is
    approached by at most 0.2 u/s per frame; the heading turns toward the target
    by at most 14.4 deg per frame; velocity lies along the heading."""
    if p.slide_frames > 0:
        return _slide_step(p, dt)
    if p.post_frames > 0:
        # after a lunge (stand / fall) or a fall as the tackled carrier: no movement at all.
        # A standing tackler keeps running the default AI (labels evolve) and turns on the
        # spot toward its target, so it moves off at once when the stand ends. A fallen
        # player's labels evolve too (else a stolen-from carrier shows AdvanceToGoalWithBall
        # beside the new carrier), unless he still holds the ball (no strike from the ground).
        holder = state.ball.possessor is not None and state.players[state.ball.possessor] is p
        if p.post_kind == "stand" or not holder:
            target = _target_for(p, state)
            if target is not None and p.post_kind == "stand":
                want = math.degrees(math.atan2(target[0] - p.x, target[1] - p.y))
                turn = _clamp(_wrap180(want - p.orientation), -c.PLAYER_TURN_MAX_DEG, c.PLAYER_TURN_MAX_DEG)
                p.orientation = (p.orientation + turn) % 360.0
        p.post_frames -= 1
        if p.post_frames == 0:
            p.post_kind = ""
        p.vx = p.vy = p.speed = 0.0
        p.is_sprinting = False
        return False
    target = _target_for(p, state)
    if _holding(state, p):
        target = None
    accel = c.PLAYER_ACCEL_PER_FRAME
    desired = 0.0
    if target is not None:
        tx, ty = clamp_to_pitch(float(target[0]), float(target[1]))
        dx, dy = tx - p.x, ty - p.y
        d = math.hypot(dx, dy)
        if d > 0.01:
            # brake so the ramp-down (accel/dt) stops us on the target
            desired = min(max_speed(p), math.sqrt(2.0 * (accel / dt) * d))
            want = math.degrees(math.atan2(dx, dy))        # 0 = +y
            err = _wrap180(want - p.orientation)
            turn = _clamp(err, -c.PLAYER_TURN_MAX_DEG, c.PLAYER_TURN_MAX_DEG)
            p.orientation = (p.orientation + turn) % 360.0
            # close to the target, no speed while still facing well away (stops orbiting)
            if d < c.TURN_FIRST_DIST and abs(err) > c.TURN_FIRST_DEG:
                desired = 0.0
    if p.tackle_frames > 0:
        desired = min(desired, c.TACKLE_MOVE_SPEED)
    speed = math.hypot(p.vx, p.vy)
    speed += _clamp(desired - speed, -accel, accel)
    if speed < 1e-9:
        speed = 0.0
    ang = math.radians(p.orientation)
    p.vx = speed * math.sin(ang)
    p.vy = speed * math.cos(ang)
    p.speed = speed
    p.x, p.y = clamp_to_pitch(p.x + p.vx * dt, p.y + p.vy * dt)
    return speed > 0.0


def _slide_step(p: Player, dt: float) -> bool:
    """One frame of a slide tackle: fixed heading, speed decaying each frame (constants
    SLIDE_SPEED0 / SLIDE_DECEL); the label stays ChaseBall."""
    k = c.SLIDE_FRAMES - p.slide_frames + 1            # 1..SLIDE_FRAMES
    speed = max(0.0, c.SLIDE_SPEED0 - c.SLIDE_DECEL * k)
    p.last_action = "ChaseBall"
    p.is_sprinting = False
    p.vx, p.vy = p.slide_dir[0] * speed, p.slide_dir[1] * speed
    p.speed = speed
    p.x, p.y = clamp_to_pitch(p.x + p.vx * dt, p.y + p.vy * dt)
    return speed > 0.0


# ---------------------------------------------------------------------------
# Ball
# ---------------------------------------------------------------------------
def _carry_offset(p: Player) -> tuple[float, float]:
    """Where a carried ball sits: CARRY_OFFSET ahead along orientation (0 = +y)."""
    ang = math.radians(p.orientation)
    return (p.x + math.sin(ang) * c.CARRY_OFFSET,
            p.y + math.cos(ang) * c.CARRY_OFFSET)


def _bounce_walls(ball: Ball) -> None:
    r = c.BALL_RESTITUTION
    if abs(ball.y) > c.BALL_WALL_Y:
        ball.y = math.copysign(c.BALL_WALL_Y, ball.y)
        if ball.vy * ball.y > 0:
            ball.vy = -ball.vy * r
    # end wall outside the posts; behind the goal mouth only the backstop
    wall_x = c.BALL_WALL_X if abs(ball.y) > c.GOAL_MOUTH_Y else c.BALL_BACKSTOP_X
    if abs(ball.x) > wall_x:
        ball.x = math.copysign(wall_x, ball.x)
        if ball.vx * ball.x > 0:
            ball.vx = -ball.vx * r


def _advance_ball(ball: Ball, players: list[Player], dt: float) -> None:
    if ball.possessor is not None and 0 <= ball.possessor < len(players):
        # Carried: ease toward the carrier's foot; inherit their velocity.
        carrier = players[ball.possessor]
        ball.last_toucher = ball.possessor
        fx, fy = _carry_offset(carrier)
        ball.x += (fx - ball.x) * c.CARRY_EASE
        ball.y += (fy - ball.y) * c.CARRY_EASE
        ball.vx, ball.vy = carrier.vx, carrier.vy
        ball.h, ball.vh = c.BALL_FLOOR_H, 0.0
        ball.is_free = False
        return

    # Loose ball: no drag. Horizontal velocity is constant; gravity on height.
    ball.is_free = True
    ball.release_age += 1
    sp = math.hypot(ball.vx, ball.vy)
    if c.BALL_ROLL_FLOOR < sp <= c.BALL_ROLL_MAX_SPEED and ball.h <= c.BALL_ROLL_MAX_H:
        k = max(c.BALL_ROLL_FLOOR, sp - c.BALL_ROLL_DECEL * dt) / sp
        ball.vx *= k
        ball.vy *= k
    ball.x += ball.vx * dt
    ball.y += ball.vy * dt
    ball.h += ball.vh * dt
    ball.vh -= c.BALL_GRAVITY * dt
    if ball.h <= c.BALL_FLOOR_H:
        ball.h = c.BALL_FLOOR_H
        ball.vh = 0.0 if abs(ball.vh) < 0.5 else -ball.vh * c.BALL_RESTITUTION
    _bounce_walls(ball)


def _resolve_possession(state: MatchState) -> None:
    """A free ball is claimed by the nearest eligible player in reach.
    Outfield: radius 2.0 for a moving ball (1 < |v| <= 10), 1.0 for a stationary
    one, and NO acquisition above OUTFIELD_MAX_ACQ_SPEED. GK: radius 1.3 at any
    speed; a shot faster than SHOT_MIN_SPEED is held with p = GK_SAVE_PCT %, rolled
    ONCE per shot (Ball.gk_save). A player on kick cooldown is skipped; a lofted
    ball (h > POSSESSION_MAX_H) passes over everyone. Ties break on lowest
    (team_id, idx). A ball that already has a possessor stays with them."""
    ball = state.ball
    if ball.possessor is not None or ball.h > c.POSSESSION_MAX_H:
        return
    speed = math.hypot(ball.vx, ball.vy)
    fast = speed > c.SHOT_MIN_SPEED
    best_i: Optional[int] = None
    best_key = None
    blip_i: Optional[int] = None
    blip_d = 1e9
    kicker_team = (state.players[ball.last_toucher].team_id
                   if ball.last_toucher is not None else None)
    for i, p in enumerate(state.players):
        if p.kick_cooldown > 0:
            continue
        if ball.release_age < c.OPP_LOCKOUT_FRAMES and p.team_id != kicker_team:
            continue                    # opponents react ~12 frames after a strike
        if p.team_id == kicker_team and i != ball.last_toucher:
            lock = c.TEAMMATE_LOCKOUT_GK_FRAMES if state.players[ball.last_toucher].is_gk \
                else c.TEAMMATE_LOCKOUT_FRAMES
            if ball.release_age < lock:
                continue
            if p.is_gk and fast:
                continue                # a GK does not catch his own team's shot
        if (ball.target is not None and i != ball.target and p.team_id == kicker_team
                and speed > c.SLOW_BALL_SPEED):
            continue                    # a pass in flight is for its receiver, not his mates
        d = _dist(p.x, p.y, ball.x, ball.y)
        if p.is_gk:
            reach = c.GK_CATCH_RADIUS
        elif speed > c.OUTFIELD_MAX_ACQ_SPEED:
            continue
        else:
            reach = (c.POSSESSION_RADIUS if (i == ball.target and speed > c.SLOW_BALL_SPEED)
                     else c.POSSESSION_RADIUS_SLOW)
            if kicker_team is not None and p.team_id != kicker_team:
                reach = min(reach, c.POSSESSION_RADIUS_OPP)
            elif reach < d <= c.POSSESSION_RADIUS_BLIP and d < blip_d and ball.blip_by != i \
                    and p.blip_freeze == 0:
                blip_i, blip_d = i, d
        if d <= reach:
            if p.is_gk and fast:
                if ball.gk_save is None:
                    ball.gk_save = _roll(state, p, "save", c.GK_SAVE_PCT)
                if not ball.gk_save:
                    continue                    # shot beat the GK
            key = (round(d, 6), p.team_id, p.idx)
            if best_key is None or key < best_key:
                best_key = key
                best_i = i
    if best_i is not None:
        if best_i == ball.target and speed > c.SLOW_BALL_SPEED and not state.players[best_i].is_gk:
            state.players[best_i].recv_freeze = c.RECEIVE_FREEZE_FRAMES   # receiver stops dead
        ball.possessor = best_i
        ball.last_toucher = best_i
        ball.is_free = False
        ball.target = None
        ball.gk_save = None
        ball.vx = ball.vy = 0.0
        ball.vh = 0.0
        ball.blip_by = -1
    elif blip_i is not None:
        ball.blip_by = blip_i
        state.players[blip_i].blip_freeze = c.BLIP_FREEZE_FRAMES


def _bounce_off_players(state: MatchState) -> None:
    """A free ball within BALL_PLAYER_CONTACT_RADIUS of a player that
    did not acquire it reflects about the contact normal, relative to the player's
    velocity, with restitution 0.25 (tangential unchanged). Only an approaching
    ball bounces (a ball leaving the kicker's foot does not)."""
    ball = state.ball
    if ball.possessor is not None or ball.h > c.POSSESSION_MAX_H:
        return
    best = None
    in_flight = ball.target is not None and ball.last_toucher is not None
    kicker_team = state.players[ball.last_toucher].team_id if in_flight else None
    for i, p in enumerate(state.players):
        if in_flight and i != ball.target and p.team_id == kicker_team:
            continue                    # a pass passes through its own side's other players
        d = _dist(ball.x, ball.y, p.x, p.y)
        if d <= c.BALL_PLAYER_CONTACT_RADIUS and (best is None or d < best[0]):
            best = (d, p)
    if best is None:
        return
    d, p = best
    if d < 1e-9:
        return
    if p.is_gk and ball.gk_save is False:
        return                  # a shot that beat the GK passes through (3131 goals in the data)
    nx, ny = (ball.x - p.x) / d, (ball.y - p.y) / d
    vn = (ball.vx - p.vx) * nx + (ball.vy - p.vy) * ny
    if vn >= -c.BALL_PLAYER_MIN_APPROACH:
        return
    dv = -(1.0 + c.BALL_PLAYER_RESTITUTION) * vn
    ball.vx += dv * nx
    ball.vy += dv * ny


def _hash(state: MatchState, p: Player, tag: str) -> int:
    """Seeded hash (seed = match_id + substep + player + tag): the engine's only
    source of 'randomness', so it stays pure and deterministic."""
    return zlib.crc32(
        f"{state.match_id}:{tag}:{state.substep}:{p.team_id}:{p.idx}".encode("utf-8"))


def _roll(state: MatchState, p: Player, tag: str, pct: int) -> bool:
    """Deterministic pct % roll."""
    return _hash(state, p, tag) % 100 < pct


def _gauss(state: MatchState, p: Player, tag: str) -> float:
    """Deterministic standard-normal draw (Box-Muller on two seeded hashes)."""
    u1 = (_hash(state, p, tag + "#a") + 1) / 4294967297.0
    u2 = _hash(state, p, tag + "#b") / 4294967296.0
    return math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2)


def _default_shot(state: MatchState, p: Player, action: str) -> None:
    """Default-AI ShootAtGoal. A non-GK carrier steered by the default
    AI, within DEFAULT_SHOOT_RANGE of the goal centre, starts a shot with
    probability DEFAULT_SHOOT_PERMILLE/1000 per frame; after DEFAULT_SHOOT_WINDUP_FRAMES
    the ball is released (DEFAULT_SHOOT_* constants). The wind-up is abandoned if
    the ball is lost."""
    from . import actions
    if p.shot_windup > 0:
        if not actions._has_ball(state, p):
            p.shot_windup = 0
            return
        if c.DEFAULT_SHOOT_WINDUP_FRAMES - p.shot_windup < c.SHOT_LABEL_FRAMES - 1:
            p.last_action = "ShootAtGoal"
        p.shot_windup -= 1
        if p.shot_windup == 0:
            gx = actions.attacking_goal_x(p.team_id)
            aim_y = c.DEFAULT_SHOOT_AIM_MEAN + c.DEFAULT_SHOOT_AIM_SD * _gauss(state, p, "aim")
            actions._launch_ball(state, p, gx, aim_y, c.DEFAULT_SHOOT_SPEED,
                                 vh=c.DEFAULT_SHOOT_VH)
        return
    if p.is_gk or action != "AdvanceToGoalWithBall" or not actions._has_ball(state, p):
        return
    gx = actions.attacking_goal_x(p.team_id)
    if (_dist(p.x, p.y, gx, 0.0) <= c.DEFAULT_SHOOT_RANGE
            and _hash(state, p, "dshoot") % 1000 < c.DEFAULT_SHOOT_PERMILLE):
        p.shot_windup = c.DEFAULT_SHOOT_WINDUP_FRAMES
        _strike_begin(state, p)
        p.last_action = "ShootAtGoal"
        p.start_pose = False


def _default_pass(state: MatchState, p: Player, action: str) -> None:
    """Default-AI PassToTeammate (behavior_pass): an AdvanceToGoalWithBall outfield carrier far
    enough from the goal starts a pass at a small per-frame hazard; the label shows
    DEFAULT_PASS_LABEL_FRAMES frames, the ball leaves a sampled number of frames later in
    DEFAULT_PASS_RELEASE_PCT % of starts (else he dribbles on). Abandoned if the ball is lost."""
    from . import actions, behavior_pass
    if p.pass_windup > 0:
        if not actions._has_ball(state, p) or p.pending is not None or p.windup > 0 or p.shot_windup > 0:
            p.pass_windup, p.pass_release = 0, False
            return
        if p.pass_label > 0:
            p.last_action = "PassToTeammate"
            p.pass_label -= 1
        p.pass_windup -= 1
        if p.pass_windup == 0 and p.pass_release:
            p.pass_release = False
            mate = behavior_pass.choose_receiver(state, p, _hash(state, p, "prank") % 100,
                                                 _hash(state, p, "pgk") % 100)
            if mate is not None:
                speed = max(2.0, c.DEFAULT_PASS_SPEED + c.DEFAULT_PASS_SPEED_SD * _gauss(state, p, "pspeed"))
                actions._launch_ball(state, p, mate.x, mate.y, speed, vh=c.PASS_GROUND_VH)
                state.ball.target = state.players.index(mate)
        return
    if (p.is_gk or action != "AdvanceToGoalWithBall" or not actions._has_ball(state, p)
            or p.pending is not None or p.windup > 0 or p.shot_windup > 0
            or state.kickoff_wait > 0 or state.kickoff_age < c.KICKOFF_TABLE_FRAMES):
        return
    gd = _dist(p.x, p.y, actions.attacking_goal_x(p.team_id), 0.0)
    if _hash(state, p, "dpass") % 10000 < behavior_pass.start_per10k(gd):
        p.pass_release = _roll(state, p, "prel", c.DEFAULT_PASS_RELEASE_PCT)
        p.pass_windup = behavior_pass.delay_frames(_u(state, p, "pdelay")) if p.pass_release \
            else c.DEFAULT_PASS_LABEL_FRAMES
        p.pass_label = c.DEFAULT_PASS_LABEL_FRAMES - 1
        if p.pass_release:
            _strike_begin(state, p)
        p.last_action = "PassToTeammate"
        p.start_pose = False


SLIDE_ACTIONS = frozenset({"ChaseBall"})
TACKLE_ACTIONS = frozenset({"PressureBallCarrier", "CoachPressBall"})
def _u(state: MatchState, p: Player, tag: str) -> float:
    """Deterministic uniform draw in [0, 1)."""
    return _hash(state, p, tag) / 4294967296.0
def _freeze(state: MatchState, p: Player, tag: str, fall: bool) -> None:
    """Stand still (`fall` False) or lie on the ground for a sampled number of frames."""
    from . import behavior_slide
    u = _u(state, p, tag)
    p.post_kind = "fall" if fall else "stand"
    p.post_frames = behavior_slide.fall_frames(u) if fall else behavior_slide.stand_frames(u)
def _start_slide(state: MatchState, p: Player, carrier_idx: int) -> None:
    """Begin a slide tackle (lunge) at the carrier; the outcome is rolled now."""
    from . import behavior_slide
    carrier = state.players[carrier_idx]
    d = _dist(p.x, p.y, carrier.x, carrier.y)
    if p.tackle_lockout > 0:
        pct = c.TACKLE_VICTIM_SUCCESS_PCT
    else:
        pct = 100.0 * behavior_slide.steal_probability(p, carrier)
    dx, dy = (carrier.x - p.x) / d, (carrier.y - p.y) / d     # d > 0 (start needs a hazard hit)
    p.slide_frames = c.SLIDE_FRAMES
    p.slide_dir = (dx, dy)
    p.slide_target = carrier_idx
    p.orientation = math.degrees(math.atan2(dx, dy)) % 360.0
    p.tackle_cooldown = c.SLIDE_COOLDOWN_FRAMES
    p.stamina = _clamp(p.stamina - c.STAMINA_TACKLE_COST, c.STAMINA_MIN, c.STAMINA_MAX)
    p.slide_win = _hash(state, p, "tackle") % 10000 < pct * 100
    p.slide_clock = 0
    p.label_hold_until = (state.substep + c.SLIDE_FRAMES + c.POST_SLIDE_DWELL_MIN
                          + _hash(state, p, "slidedwell") % c.POST_SLIDE_DWELL_SPAN)
    p.slide_steal_at = behavior_slide.steal_frame(_u(state, p, "stealframe")) if p.slide_win else 0
    p.slide_fall_at = 0
    if not p.slide_win and _roll(state, p, "cfallfail", c.SLIDE_CARRIER_FALL_FAIL_PCT):
        p.slide_fall_at = 13 + _hash(state, p, "cfallat") % 8
def _clear_slide(p: Player) -> None:
    p.pass_windup, p.pass_release, p.pass_label, p.dive_frames = 0, False, 0, 0
    p.slide_frames = p.slide_clock = p.slide_steal_at = p.slide_fall_at = 0
    p.slide_win = False
    p.post_frames = 0
    p.post_kind = ""
    _clear_attempt(p)
    _strike_clear(p)
def _knock(state: MatchState, p: Player, carrier: Player) -> None:
    """Attempt knock: the carrier loses the ball (it turns free with his velocity). The tackler's
    team holds the ball afterwards in TACKLE_KNOCK_TACKLER_PCT % (the carrier gets a re-take
    lockout); otherwise the carrier takes it straight back."""
    ball = state.ball
    ball.possessor = None
    ball.is_free = True
    ball.gk_save = None
    ball.target = None
    ball.release_age = 10_000           # not a strike: no opponent / teammate lockout
    if _roll(state, p, "knockwin", c.TACKLE_KNOCK_TACKLER_PCT):
        carrier.kick_cooldown = c.KICK_COOLDOWN_FRAMES
def _start_attempt(state: MatchState, p: Player, carrier_idx: int) -> None:
    """Begin a standing tackle (pose (4,3)); length and outcome are rolled now. The clip always
    plays out (>= TACKLE_MIN_FRAMES) even when the ball is lost earlier."""
    from . import actions, behavior_slide
    p.tackle_target = carrier_idx
    p.tackle_age = 0
    p.tackle_wait = c.TACKLE_ATTEMPT_COOLDOWN
    p.tackle_win_at = p.tackle_knock_at = 0
    if _roll(state, p, "tkwin", c.TACKLE_WIN_PCT):
        p.tackle_win_at = behavior_slide.sample_bins(c.TACKLE_WIN_BINS, _u(state, p, "tkwinat"))
        total = max(c.TACKLE_MIN_FRAMES, p.tackle_win_at + c.TACKLE_WIN_TAIL)
    else:
        total = behavior_slide.sample_bins(c.TACKLE_LEN_BINS, _u(state, p, "tklen"))
        if _roll(state, p, "tkknock", c.TACKLE_KNOCK_PCT):
            p.tackle_knock_at = min(total, behavior_slide.sample_bins(c.TACKLE_KNOCK_BINS,
                                                                      _u(state, p, "tkknockat")))
    p.tackle_frames = total
    actions.flash_label(p, "TackleBall", c.TACKLE_LABEL_FRAMES)
def _clear_attempt(p: Player) -> None:
    p.tackle_frames = p.tackle_age = p.tackle_win_at = p.tackle_knock_at = 0
    p.tackle_target = -1
def _steal(state: MatchState, i: int, carrier: Player, may_fall: bool = True) -> None:
    """Player i wins the ball from `carrier` (lunge, attempt or contact); after a lunge the
    carrier may fall (`may_fall`)."""
    ball = state.ball
    carrier.kick_cooldown = c.KICK_COOLDOWN_FRAMES
    carrier.tackle_lockout = c.TACKLE_VICTIM_LOCKOUT_FRAMES
    ball.gk_save = None
    ball.target = None
    ball.possessor = i
    ball.last_toucher = i
    ball.vx = ball.vy = 0.0
    if may_fall and _roll(state, state.players[i], "cfallsteal", c.SLIDE_CARRIER_FALL_STEAL_PCT):
        _freeze(state, carrier, "cfalldur", fall=True)
def _resolve_tackles(state: MatchState) -> None:
    """Slide tackles and standing-tackle attempts (behavior_slide / constants SLIDE_*,
    TACKLE_*). A ChaseBall defender near the opposing outfield carrier may start a
    SLIDE_FRAMES lunge; a failed tackler then stands or falls. Otherwise a
    PressureBallCarrier / CoachPressBall defender may start a standing tackle whose
    outcome (steal / knock / nothing) is rolled at the start."""
    from . import behavior_slide
    ball = state.ball
    carrier = None
    if ball.possessor is not None and 0 <= ball.possessor < len(state.players):
        carrier = state.players[ball.possessor]
    kickoff_taker = state.kickoff_wait > 0 and state.kickoff_kicker == ball.possessor
    for i, p in enumerate(state.players):
        if p.tackle_wait > 0:
            p.tackle_wait -= 1
        if p.tackle_frames > 0:
            p.tackle_age += 1
            if carrier is not None and ball.possessor == p.tackle_target:
                if p.tackle_win_at and p.tackle_age == p.tackle_win_at:
                    _steal(state, i, carrier, may_fall=False)
                    carrier = None              # one steal per frame
                elif p.tackle_knock_at and p.tackle_age == p.tackle_knock_at:
                    _knock(state, p, carrier)
                    carrier = None
            p.tackle_frames -= 1
            if p.tackle_frames == 0:
                _clear_attempt(p)
            continue
        if p.slide_frames > 0 or p.slide_steal_at > 0 or p.slide_fall_at > 0:
            p.slide_clock += 1
            ended = False
            if p.slide_frames > 0:
                p.slide_frames -= 1
                ended = p.slide_frames == 0
            if p.slide_steal_at and p.slide_clock == p.slide_steal_at:
                p.slide_steal_at = 0
                if carrier is not None and ball.possessor == p.slide_target:
                    _steal(state, i, carrier)
                    carrier = None              # one steal per frame
            if p.slide_fall_at and p.slide_clock == p.slide_fall_at:
                p.slide_fall_at = 0
                tgt = state.players[p.slide_target]
                if ball.possessor == p.slide_target and tgt.post_frames == 0:
                    _freeze(state, tgt, "cfalldur", fall=True)
            if ended and not p.slide_win:
                _freeze(state, p, "postdur", fall=not _roll(state, p, "postkind", c.SLIDE_STAND_PCT))
            continue
        if (carrier is None or kickoff_taker or p.is_gk or carrier.is_gk or p.team_id == carrier.team_id
                or p.post_frames > 0 or carrier.post_frames > 0 or p.flash_frames > 0
                or p.strike_kind):
            continue
        d = _dist(p.x, p.y, carrier.x, carrier.y)
        if d < 1e-6:
            continue
        if p.last_action in SLIDE_ACTIONS and p.tackle_cooldown == 0 and p.ai_since < state.substep:
            pm = behavior_slide.start_permille(d, math.hypot(p.vx, p.vy),
                                               math.hypot(carrier.vx, carrier.vy))
            if pm and _hash(state, p, "slide") % 1000 < pm:
                _start_slide(state, p, ball.possessor)
                continue
        if p.last_action in TACKLE_ACTIONS and p.tackle_wait == 0 and p.slide_frames == 0:
            for edge, pmm in c.TACKLE_ATTEMPT_BANDS[p.last_action]:
                if d < edge:
                    if _hash(state, p, "tackle") % 1000000 < pmm * c.TACKLE_ATTEMPT_SCALE_PCT:
                        _start_attempt(state, p, ball.possessor)
                    break
def _resolve_contact_steal(state: MatchState) -> None:
    """Contact steal: the nearest opposing outfield player who is not in a lunge /
    attempt clip takes the ball DIRECTLY from an outfield carrier at a per-frame hazard by distance
    and ball age (constants CONTACT_STEAL_*). Same exclusions as _resolve_contact."""
    ball = state.ball
    if (ball.possessor is None or not state.autonomous_behavior or state.phase not in LIVE_PHASES
            or state.play_mode != "OPEN_PLAY"
            or state.kickoff_wait > 0 or state.kickoff_age < c.KICKOFF_TABLE_FRAMES):
        return
    p = state.players[ball.possessor]
    if (p.is_gk or p.post_frames > 0 or p.windup > 0 or p.shot_windup > 0 or p.pass_windup > 0):
        return
    best_d, best_i = 99.0, -1
    for i, q in enumerate(state.players):
        if q.team_id == p.team_id or q.is_gk:
            continue
        d = _dist(p.x, p.y, q.x, q.y)
        if d < best_d:
            best_d, best_i = d, i
    if best_i < 0 or best_d >= c.CONTACT_STEAL_DIST_EDGES[-1]:
        return
    q = state.players[best_i]
    if (q.slide_frames > 0 or q.slide_steal_at > 0 or q.tackle_frames > 0 or q.post_frames > 0
            or q.flash_frames > 0):
        return
    col = next(k for k, e in enumerate(c.CONTACT_STEAL_DIST_EDGES) if best_d < e)
    row = sum(1 for e in c.CONTACT_STEAL_AGE_EDGES if p.ball_age >= e)
    pm = c.CONTACT_STEAL_PER10K[row][col]
    if pm and _hash(state, q, "cstl") % 1000000 < pm * c.CONTACT_STEAL_SCALE_PCT:
        _steal(state, best_i, p, may_fall=False)
def _resolve_contact(state: MatchState) -> None:
    """Touch bump / contact dispossession (behavior_loose): an outfield carrier loses the ball
    to free at a per-frame hazard by ball age and nearest opposing outfield distance; the ball
    rolls off slowly and he cannot re-take it for a few frames. Never a GK, never the
    kick-off taker or the kick-off script window, never mid wind-up or while down."""
    from . import behavior_loose
    ball = state.ball
    if (ball.possessor is None or not state.autonomous_behavior or state.phase not in LIVE_PHASES
            or state.play_mode != "OPEN_PLAY"
            or state.kickoff_wait > 0 or state.kickoff_age < c.KICKOFF_TABLE_FRAMES):
        return
    p = state.players[ball.possessor]
    if (p.is_gk or p.post_frames > 0 or p.windup > 0 or p.shot_windup > 0 or p.pass_windup > 0):
        return
    opp = min((_dist(p.x, p.y, q.x, q.y) for q in state.players
               if q.team_id != p.team_id and not q.is_gk), default=99.0)
    pm = behavior_loose.loss_permille(p.ball_age, opp)
    if pm and _hash(state, p, "contact") % 1000 < pm:
        vx, vy = behavior_loose.loose_velocity(p, _gauss(state, p, "lspeed"), _gauss(state, p, "langle"))
        ball.possessor = None
        ball.is_free = True
        ball.gk_save = None
        ball.target = None
        ball.release_age = 0                # nearby players react ~12 frames later (lockouts)
        ball.vx, ball.vy, ball.vh = vx, vy, 0.0
        p.kick_cooldown = c.LOOSE_COOLDOWN_BASE + _hash(state, p, "lcool") % c.LOOSE_COOLDOWN_SPAN
        p.label_hold_until = (state.substep + c.POST_RELEASE_DWELL_MIN
                              + _hash(state, p, "reldwell") % c.POST_RELEASE_DWELL_SPAN)
        if _roll(state, p, "ltail", c.LOOSE_TAIL_PCT):
            tail = c.LOOSE_TAIL_BASE + _hash(state, p, "ltaild") % c.LOOSE_TAIL_SPAN
            p.kick_cooldown += tail
            ball.release_age = -tail       # nobody reacts to it for that long either
# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------
def substep(state: MatchState, dt: float = c.SUBSTEP_DT_S) -> None:
    """Advance the whole match state by a single physics sub-step (default 0.02s).

    While a restart / interlude is active (goal dead window, pre-kickoff
    countdown, golden-goal intro, full time) the lifecycle state machine runs
    instead and the match clock is frozen."""
    if state.restart_kind is not None:
        from . import lifecycle
        state.substep += 1
        for p in state.players:
            _clear_slide(p)             # a dead ball ends any slide and its stand / fall
        lifecycle.advance_restart(state, dt)
        return
    for p in state.players:
        if p.kick_cooldown > 0:
            p.kick_cooldown -= 1
        if p.tackle_cooldown > 0:
            p.tackle_cooldown -= 1
        if p.tackle_lockout > 0:
            p.tackle_lockout -= 1
        if p.blip_freeze > 0:
            p.blip_freeze -= 1
        if p.recv_freeze > 0:
            p.recv_freeze -= 1
            p.vx = p.vy = p.speed = 0.0
        moved = _move_player(p, state, dt)
        if (p.is_gk and state.autonomous_behavior and state.phase in LIVE_PHASES
                and state.play_mode == "OPEN_PLAY"):
            from . import behavior_gk
            behavior_gk.jump(state, p)
        if p.flash_frames > 0:
            p.last_action = p.flash_label       # 3-frame pass/GK label after the release
            p.flash_frames -= 1
        _service_strike(state, p)
        _strike_clock(state, p)
        _update_stamina(p, moving=moved, dt=dt)
    _advance_ball(state.ball, state.players, dt)
    _kickoff_pass(state)
    _resolve_possession(state)
    _bounce_off_players(state)
    _resolve_tackles(state)
    _resolve_contact_steal(state)
    _resolve_contact(state)
    state.substep += 1
    if state.kickoff_age < c.KICKOFF_TABLE_FRAMES:
        state.kickoff_age += 1
    state.game_time += dt
    gt = state.game_time + 1e-9      # 50 Hz float accumulation: 89.9999999 counts as 90
    if state.phase in LIVE_PHASES and gt >= state.clock_next:
        if gt >= c.LAST_30_START_S:
            left = round(c.MATCH_SECONDS - state.game_time, 2)
            if not state.last30_entered:
                state.last30_entered = True
                state.wire_phase = c.WIRE_PHASE_LAST_30
                state.countdown = c.LAST_30_COUNTDOWN
                state.events.append({"type": "countdown", "mode": 9,
                                     "value": c.LAST_30_COUNTDOWN})
                if left == c.LAST_30_COUNTDOWN:
                    left = None          # already announced by the marker
            if left is not None and state.game_time < c.MATCH_SECONDS - 1e-6:
                state.events.append({"type": "countdown", "mode": 9, "value": left})
        state.clock_next = int(gt) + 1


def run_decision_tick(state: MatchState,
                      substeps: int = c.SUBSTEPS_PER_TICK,
                      dt: float = c.SUBSTEP_DT_S,
                      on_substep=None) -> None:
    """Advance a full decision tick (100 sub-steps ≈ 2s of match time).

    `on_substep(state, i)`, if given, is called after each sub-step so callers
    (Task 3.7) can capture ~50 Hz render snapshots and (Task 3.6) can check for
    goals mid-tick. Kept side-effect free beyond mutating `state`.
    """
    for i in range(substeps):
        substep(state, dt)
        if on_substep is not None:
            on_substep(state, i)
        if state.halt_tick or state.match_over:
            break
