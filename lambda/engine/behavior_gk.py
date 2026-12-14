"""Goalkeeper hold timer and distribution.

  * The GK holds a caught ball for a fixed-ish timer and then kicks, whatever the agent
    did (hold length: constants.py GK_HOLD_*).
  * Every GK kick leaves at GK_KICK_SPEED along the ground plane (commanded or default).
  * Default (command-free) kick target: nearest teammate most often, then 2nd, 3rd and
    4th nearest (GK_TARGET_RANK_PCT), with a small aim error (GK_AIM_ERR_MEDIAN_DEG).
Pure functions on (state, player); randomness is the engine's deterministic hash RNG.
"""
from __future__ import annotations
import math
from typing import Optional
from . import constants as c
from .state import MatchState, Player


def hold_frames(state: MatchState, p: Player) -> int:
    """Frames the GK carries a caught ball before the kick (drawn once per catch)."""
    from . import actions
    base = c.GK_HOLD_BASE_HOME if p.team_id == c.HOME_TEAM_ID else c.GK_HOLD_BASE_AWAY
    z = actions._gauss(state, p, "gkhold")
    off = max(-c.GK_HOLD_CLIP, min(c.GK_HOLD_CLIP, int(round(c.GK_HOLD_SD * z))))
    return base + off


def choose_target(state: MatchState, p: Player) -> Optional[Player]:
    """Default kick target: teammate chosen by distance rank (GK_TARGET_RANK_PCT)."""
    from . import actions
    mates = sorted((q for q in state.team_players(p.team_id) if q is not p),
                   key=lambda q: (math.hypot(q.x - p.x, q.y - p.y), q.idx))
    if not mates:
        return None
    r = actions._hash(state, p, "gktarget") % 100
    acc = 0
    for i, pct in enumerate(c.GK_TARGET_RANK_PCT):
        acc += pct
        if r < acc:
            return mates[min(i, len(mates) - 1)]
    return mates[-1]


def kick(state: MatchState, p: Player, mate: Player, method=None) -> None:
    """Release the GK kick toward `mate` (GK_KICK_SPEED, small angular error; a THROW command
    may release slowly, actions.gk_release_speed)."""
    from . import actions
    err = math.radians(c.GK_AIM_ERR_MEDIAN_DEG) / 0.6745 * actions._gauss(state, p, "gkaim")
    ang = math.atan2(mate.y - p.y, mate.x - p.x) + err
    d = max(1.0, math.hypot(mate.x - p.x, mate.y - p.y))
    actions._launch_ball(state, p, p.x + math.cos(ang) * d, p.y + math.sin(ang) * d,
                         actions.gk_release_speed(state, p, method), vh=c.GK_KICK_VH)
    state.ball.target = state.players.index(mate)


def service(state: MatchState, p: Player) -> bool:
    """GK holding the ball: count the hold, then kick (commanded target if a
    GK_DISTRIBUTE/PASS is pending, else the default choice). Returns True when the
    GK handled this frame (caller skips the generic strike logic). A pending SHOOT keeps
    the generic path."""
    from . import actions
    if p.pending is not None and p.pending[0] == "SHOOT":
        return False
    if p.gk_release_at == 0:
        p.gk_release_at = hold_frames(state, p)
    if p.ball_age < p.gk_release_at:
        return True
    cmd, p.pending = p.pending, None
    mate = None
    method = None
    label = "PassToTeammate"
    if cmd is not None:
        method = cmd[1].get("method")
        mate = state.player(p.team_id, cmd[1].get("target_player_id"))
        if mate is p:
            mate = None
        label = actions.COACH_LABEL.get(cmd[0], label)
    if mate is None:
        mate, label, method = choose_target(state, p), "PassToTeammate", None
    if mate is None:
        return True
    kick(state, p, mate, method)
    actions.flash_label(p, label)
    actions._clear_movement(p)
    p.gk_release_at = 0
    return True
def jump(state: MatchState, p: Player) -> None:
    """GoalkeeperJump: label (pose 'dive') for GK_JUMP_FRAMES frames once a FREE ball
    closes to within GK_JUMP_DIST; start chance per frame by ball speed (GK_JUMP_BANDS). Label / pose only: the save roll and the chase of a free ball are unchanged."""
    from . import actions
    if p.dive_frames > 0:
        p.dive_frames -= 1
        p.last_action = "GoalkeeperJump"
        return
    b = state.ball
    if b.possessor is not None:
        return
    dx, dy = b.x - p.x, b.y - p.y
    d = math.hypot(dx, dy)
    if d >= c.GK_JUMP_DIST or d < 1e-9 or dx * (b.vx - p.vx) + dy * (b.vy - p.vy) >= 0.0:
        return                              # beyond reach, or the ball is not closing
    sp = math.hypot(b.vx, b.vy)
    for edge, pm in c.GK_JUMP_BANDS:
        if sp < edge:
            if actions._hash(state, p, "gkjump") % 1000 < pm:
                p.dive_frames = c.GK_JUMP_FRAMES - 1
                p.last_action = "GoalkeeperJump"
            break
