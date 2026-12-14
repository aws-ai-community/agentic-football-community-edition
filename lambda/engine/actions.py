"""Task 3.5 — apply an agent Command to the match state.

Two kinds of commands:

  * MOVEMENT / POSITIONING (MOVE_TO, FOLLOW_PLAYER, PRESS_BALL, MARK, INTERCEPT) set *intent* on the player that the 50 Hz physics
    (Task 3.4) consumes each sub-step: `move_target` / `follow_target` /
    `is_sprinting` / `stance`. They persist until superseded (the CommandState in
    Task 3.2 governs how long an intent stays active).

  * BALL-LAUNCH (SHOOT, PASS, GK_DISTRIBUTE) act *instantaneously*: they require
    possession, set the ball's velocity and free it from the possessor. Physics
    then flies/rolls it (no drag, gravity on height).

Parameter names:
  MOVE_TO       target_x, target_y, sprint(bool)
  FOLLOW_PLAYER target_player_id, target_team("HOME"|"AWAY"), distance
  SHOOT         aim_location("TL"|"TR"|"BL"|"BR"|"CENTER"), power(0..1)
  PASS          target_player_id, type("GROUND"|"AERIAL"|"THROUGH")
  GK_DISTRIBUTE target_player_id, method("THROW"|"KICK")
  PRESS_BALL    intensity(0..1)   (>0.5 sprints)
  MARK          target_player_id, tightness("LOOSE"|"TIGHT")
  INTERCEPT     aggressive(bool)
  SET_STANCE    stance(int 0..2)

Commands without a handler are ignored: apply_command returns False (still parsed
and tallied, never an error) and the player stays on the default AI.
Coordinates are on the canonical ±7/±3.5 frame (the agent payload already uses
it). HOME (team 0) attacks toward +x (goal at x=+7); AWAY (team 1) toward -x.

Every handler is defensive: an invalid command (shoot without the ball, missing
params, bad target) is a **no-op** — it never raises and never corrupts state.
"""

from __future__ import annotations

import math
from typing import Optional

from . import constants as c
from .commands import Command
from .state import MatchState, Player


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _finder(state: MatchState, team_id: int, idx: int) -> Optional[Player]:
    return state.player(team_id, idx)


def _team_from_str(s, default: int) -> int:
    if isinstance(s, str):
        u = s.strip().upper()
        if u == "HOME":
            return c.HOME_TEAM_ID
        if u == "AWAY":
            return c.AWAY_TEAM_ID
    return default


def _has_ball(state: MatchState, p: Player) -> bool:
    """True if this player currently possesses the ball."""
    b = state.ball
    if b.possessor is None or not (0 <= b.possessor < len(state.players)):
        return False
    return state.players[b.possessor] is p


def _num(params: dict, key: str, default=None):
    v = params.get(key, default)
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else default


def attacking_goal_x(team_id: int) -> float:
    """The x of the goal this team attacks."""
    return c.PITCH_X if team_id == c.HOME_TEAM_ID else -c.PITCH_X


def _aim_point(team_id: int, aim: str, noise: float = 0.0) -> tuple[float, float, bool]:
    """(x, y, lofted) a SHOOT aim_location targets on the attacked goal line.
    Corner aims target SHOT_CORNER_Y, L = +y for HOME and -y for AWAY (attacker frame); T aims are lofted;
    CENTER carries aim noise (passed in as `noise`)."""
    gx = attacking_goal_x(team_id)
    flip = 1.0 if team_id == c.HOME_TEAM_ID else -1.0
    a = str(aim).upper()
    if a not in ("TL", "TR", "BL", "BR"):
        return (gx, noise, False)
    side = flip * (c.SHOT_CORNER_Y if a.endswith("L") else -c.SHOT_CORNER_Y)
    return (gx, side, a.startswith("T"))
def _launch_ball(state: MatchState, frm: Player, tx: float, ty: float,
                 speed: float, vh: float = 0.0) -> None:
    """Detach the ball from `frm` and send it toward (tx, ty) at `speed`."""
    b = state.ball
    dx, dy = tx - frm.x, ty - frm.y
    d = math.hypot(dx, dy)
    speed = max(0.0, min(speed, c.BALL_SPEED_MAX))
    if d < 1e-9:
        b.vx = b.vy = 0.0
    else:
        b.vx = dx / d * speed
        b.vy = dy / d * speed
    b.possessor = None
    b.is_free = True
    b.gk_save = None
    b.target = None
    b.release_age = 0
    b.vh = vh
    if frm.strike_kind and frm.strike_rel < 0:
        frm.strike_rel = frm.strike_age         # the strike pose clip saw its release
    # kick cooldown: the kicker can't re-acquire for a few frames
    frm.kick_cooldown = c.KICK_COOLDOWN_FRAMES
    frm.label_hold_until = state.substep + c.POST_RELEASE_DWELL_MIN + _hash(state, frm, "reldwell") % c.POST_RELEASE_DWELL_SPAN
    # place the ball at the foot, just ahead of the striker
    if d >= 1e-9:
        b.x = frm.x + dx / d * c.CARRY_OFFSET
        b.y = frm.y + dy / d * c.CARRY_OFFSET


def _clear_movement(p: Player) -> None:
    p.move_target = None
    p.follow_target = None
    p.mark_target = None
    p.move_arrive = False
    p.is_sprinting = False


# ---------------------------------------------------------------------------
# Individual action handlers. Each mutates `state`/`p` and returns nothing.
# ---------------------------------------------------------------------------
def _do_move_to(state: MatchState, p: Player, params: dict) -> None:
    tx = _num(params, "target_x")
    ty = _num(params, "target_y")
    if tx is None or ty is None:
        return                       # malformed -> no-op
    p.follow_target = None
    p.mark_target = None
    p.move_target = (float(tx), float(ty))
    p.move_arrive = True             # run ends within MOVE_TO_ARRIVE of the target
    p.is_sprinting = bool(params.get("sprint", False))
    p.coach_label = "CoachMoveTo"
    p.current_action = "MOVE_TO"
def _do_follow(state: MatchState, p: Player, params: dict) -> None:
    tpid = params.get("target_player_id")
    if not isinstance(tpid, int) or not (0 <= tpid <= 4):
        return
    tteam = _team_from_str(params.get("target_team"), default=p.team_id)
    if state.player(tteam, tpid) is None:
        return
    p.move_target = None
    p.mark_target = None
    dist = _num(params, "distance")
    p.follow_distance = float(dist) if dist is not None and dist >= 0 else None
    p.follow_target = (tteam, tpid)
    p.is_sprinting = False
    p.coach_label = "CoachFollow"
    p.current_action = "FOLLOW_PLAYER"
def _arm_pending(state: MatchState, p: Player, ctype: str, params: dict) -> None:
    """SHOOT / PASS / GK_DISTRIBUTE are held PENDING for the coach window and fire
    at the first frame the player controls the ball; with no
    ball nothing happens meanwhile (the default AI keeps steering). The next coach
    tick clears an unfired one (tick.run_tick)."""
    p.pending = (ctype, dict(params))
    p.current_action = ctype
def _do_shoot(state: MatchState, p: Player, params: dict) -> None:
    _arm_pending(state, p, "SHOOT", params)
def _do_pass(state: MatchState, p: Player, params: dict) -> None:
    tpid = params.get("target_player_id")
    if not isinstance(tpid, int):
        return
    mate = state.player(p.team_id, tpid)
    if mate is None or mate is p:
        return
    _arm_pending(state, p, "PASS", params)
def _do_gk_distribute(state: MatchState, p: Player, params: dict) -> None:
    if not p.is_gk:
        return                       # GK only
    tpid = params.get("target_player_id")
    if not isinstance(tpid, int):
        return
    mate = state.player(p.team_id, tpid)
    if mate is None or mate is p:
        return
    _arm_pending(state, p, "GK_DISTRIBUTE", params)
WINDUP = {"SHOOT": c.SHOT_WINDUP_FRAMES, "PASS": c.PASS_WINDUP_FRAMES,
          "GK_DISTRIBUTE": c.GK_WINDUP_FRAMES}
COACH_LABEL = {"SHOOT": "CoachShoot", "PASS": "CoachPass", "GK_DISTRIBUTE": "CoachGKDistribute"}
def _hash(state: MatchState, p: Player, tag: str) -> int:
    import zlib
    return zlib.crc32(f"{state.match_id}:{tag}:{state.substep}:{p.team_id}:{p.idx}".encode("utf-8"))
def _gauss(state: MatchState, p: Player, tag: str) -> float:
    u1 = (_hash(state, p, tag + "#a") + 1) / 4294967297.0
    u2 = _hash(state, p, tag + "#b") / 4294967296.0
    return math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2)
def gk_release_speed(state: MatchState, p: Player, method) -> float:
    """GK_DISTRIBUTE release speed: KICK (and the default AI) GK_KICK_SPEED; THROW is slow
    (GK_THROW_SLOW_SPEED) with probability GK_THROW_SLOW_P, else the kick speed."""
    if str(method or "KICK").upper() == "THROW" and _hash(state, p, "gkthrow") % 1000 < int(c.GK_THROW_SLOW_P * 1000):
        return c.GK_THROW_SLOW_SPEED
    return c.GK_KICK_SPEED


def flash_label(p: Player, label: str, frames: int = c.FLASH_LABEL_FRAMES) -> None:
    """Show `label` for `frames` frames (default FLASH_LABEL_FRAMES) starting the frame after the
    release (pass / GK labels run FLASH_LABEL_FRAMES frames)."""
    p.flash_label = label
    p.flash_frames = frames


def execute_strike(state: MatchState, p: Player, cmd: tuple) -> bool:
    """Release the ball for a pending SHOOT / PASS / GK_DISTRIBUTE. Needs the ball."""
    if not _has_ball(state, p):
        return False
    ctype, params = cmd
    if ctype == "SHOOT":
        power = _num(params, "power", 0.8)
        power = max(0.0, min(float(power if power is not None else 0.8), 1.0))
        noise = c.SHOT_CENTER_AIM_SD * _gauss(state, p, "caim")
        tx, ty, loft = _aim_point(p.team_id, params.get("aim_location", "CENTER"), noise)
        speed = c.SHOT_SPEED_BASE + c.SHOT_SPEED_PER_POWER * power
        _launch_ball(state, p, tx, ty, speed, vh=c.SHOT_VH_LOFT if loft else c.SHOT_VH_FLAT)
    elif ctype == "PASS":
        mate = state.player(p.team_id, params.get("target_player_id"))
        if mate is None or mate is p:
            return False
        ptype = str(params.get("type", "GROUND")).upper()
        tx, ty = mate.x, mate.y
        if ptype == "THROUGH":
            gx = attacking_goal_x(p.team_id)
            tx = mate.x + math.copysign(1.2, gx - mate.x)
        dist = math.hypot(tx - p.x, ty - p.y)
        if ptype == "THROUGH":
            speed, vh = c.PASS_THROUGH_BASE + c.PASS_THROUGH_PER_DIST * dist, c.PASS_THROUGH_VH
        else:
            speed, vh = c.PASS_GROUND_BASE + c.PASS_GROUND_PER_DIST * dist, c.PASS_GROUND_VH
        _launch_ball(state, p, tx, ty, speed, vh=vh)
        state.ball.target = state.players.index(mate)
    elif ctype == "GK_DISTRIBUTE":
        mate = state.player(p.team_id, params.get("target_player_id"))
        if mate is None or mate is p:
            return False
        err = math.radians(c.GK_AIM_ERR_MEDIAN_DEG) / 0.6745 * _gauss(state, p, "gkaim")
        ang = math.atan2(mate.y - p.y, mate.x - p.x) + err
        d = max(1.0, math.hypot(mate.x - p.x, mate.y - p.y))
        _launch_ball(state, p, p.x + math.cos(ang) * d, p.y + math.sin(ang) * d,
                     gk_release_speed(state, p, params.get("method")), vh=c.GK_KICK_VH)
        state.ball.target = state.players.index(mate)
    else:
        return False
    _clear_movement(p)
    if ctype != "SHOOT":
        flash_label(p, COACH_LABEL.get(ctype, ctype))
    return True
def _holder_rel(state: MatchState, p: Player) -> str:
    """Ball state relative to `p`: "free", "self", "mate" or "opp"."""
    h = state.ball.possessor
    if h is None or not (0 <= h < len(state.players)):
        return "free"
    q = state.players[h]
    if q is p:
        return "self"
    return "mate" if q.team_id == p.team_id else "opp"


def _do_press_ball(state: MatchState, p: Player, params: dict) -> None:
    if _holder_rel(state, p) not in c.PRESS_ACCEPT_HOLDERS:
        return                       # not applicable: default AI keeps the player
    intensity = _num(params, "intensity", 0.5)
    intensity = max(0.0, min(float(0.5 if intensity is None else intensity), 1.0))
    p.press_active = True            # physics._target_for re-targets the live ball and ends it (geometric)
    p.move_target = (state.ball.x, state.ball.y)
    p.move_arrive = False
    p.follow_target = None
    p.mark_target = None
    p.is_sprinting = intensity > 0.5  # >0.5 sprints
    p.coach_label = "CoachPressBall"
    p.current_action = "PRESS_BALL"


def _do_mark(state: MatchState, p: Player, params: dict) -> None:
    tpid = params.get("target_player_id")
    if not isinstance(tpid, int):
        return
    opp_team = c.AWAY_TEAM_ID if p.team_id == c.HOME_TEAM_ID else c.HOME_TEAM_ID
    target = state.player(opp_team, tpid)
    if target is None:
        return
    p.move_target = None
    p.follow_target = None
    p.mark_target = (opp_team, tpid)   # stand MARK_GOALSIDE goal-side, walking
    p.is_sprinting = False
    p.coach_label = "CoachMark"
    p.current_action = "MARK"
def _do_intercept(state: MatchState, p: Player, params: dict) -> None:
    if _holder_rel(state, p) not in c.INTERCEPT_ACCEPT_HOLDERS:
        return                       # not applicable: default AI keeps the player
    aggressive = bool(params.get("aggressive", False))
    b = state.ball
    # anticipate: aim a little ahead of the ball along its velocity
    lead = 0.4 if aggressive else 0.2
    p.move_target = (b.x + b.vx * lead, b.y + b.vy * lead)
    p.move_arrive = False
    p.follow_target = None
    p.mark_target = None
    p.is_sprinting = aggressive
    p.coach_label = "CoachIntercept"
    p.current_action = "INTERCEPT"
_HANDLERS = {
    "MOVE_TO": _do_move_to,
    "FOLLOW_PLAYER": _do_follow,
    "SHOOT": _do_shoot,
    "PASS": _do_pass,
    "GK_DISTRIBUTE": _do_gk_distribute,
    "PRESS_BALL": _do_press_ball,
    "MARK": _do_mark,
    "INTERCEPT": _do_intercept,
}


def apply_command(state: MatchState, team_id: int, cmd: Command) -> bool:
    """Apply one command for a team's player. Returns True if it did something.

    CLEAR_OVERRIDE / RESET are handled by CommandState (Task 3.2); here they just
    clear the player's live movement intent so the player reverts to default AI.
    Unknown/invalid commands are a no-op (never raises).
    """
    p = state.player(team_id, cmd.player_id)
    if p is None:
        return False
    if cmd.command_type in ("CLEAR_OVERRIDE", "RESET"):
        _clear_movement(p)
        p.pending = None
        p.current_action = "IDLE"
        return True
    handler = _HANDLERS.get(cmd.command_type)
    if handler is None:
        return False
    handler(state, p, cmd.parameters or {})
    return True
