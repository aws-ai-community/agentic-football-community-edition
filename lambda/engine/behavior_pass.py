"""Default-AI outfield PassToTeammate.
Applies to an outfield carrier whose label is AdvanceToGoalWithBall; constants.py
DEFAULT_PASS_* holds the numbers:
  * start: a per-frame hazard that depends on the distance to the attacked goal, none
    close in (there ShootAtGoal takes over).
  * the PassToTeammate label shows a few frames; the ball leaves after a sampled delay
    in most starts (otherwise he dribbles on).
  * the receiver is usually one of the nearest outfield mates, rarely the GK.
Pure functions; draws are uniforms / ranks built from physics._hash by the caller.
"""
from __future__ import annotations
import math
from typing import Optional
from . import constants as c
from .behavior_slide import sample_bins
from .state import MatchState, Player
def start_per10k(goal_dist: float) -> int:
    """Per-frame start chance (per 10,000) by distance to the attacked goal centre."""
    for edge, v in c.DEFAULT_PASS_BANDS:
        if goal_dist < edge:
            return v * c.DEFAULT_PASS_SCALE_PCT // 100
    return 0
def delay_frames(u: float) -> int:
    """Frames between the label start and the release."""
    return sample_bins(c.DEFAULT_PASS_DELAY_BINS, u)
def choose_receiver(state: MatchState, p: Player, r: int, gk_roll: int) -> Optional[Player]:
    """GK with probability DEFAULT_PASS_GK_PCT, else a nearby outfield teammate by rank (DEFAULT_PASS_RANK_PCT)."""
    mates = [q for q in state.team_players(p.team_id) if q is not p]
    if gk_roll < c.DEFAULT_PASS_GK_PCT:
        gk = [q for q in mates if q.is_gk]
        if gk:
            return gk[0]
    out = sorted((q for q in mates if not q.is_gk),
                 key=lambda q: (math.hypot(q.x - p.x, q.y - p.y), q.idx))
    if not out:
        return None
    acc = 0
    for i, pct in enumerate(c.DEFAULT_PASS_RANK_PCT):
        acc += pct
        if r < acc:
            return out[min(i, len(out) - 1)]
    return out[-1]
