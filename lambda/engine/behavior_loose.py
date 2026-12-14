"""Loose-ball dynamics: the carrier losing the ball to a touch bump / contact.
Tuned in constants.py (BUMP_* / CONTACT_* / LOOSE_*): the carrier loses the ball to free
at a higher per-frame rate in the first few frames of possession, independent of
opponents (a pick-up bump), then at a low rate whatever the distance to the nearest
opposing outfield player. The ball leaves at a low speed and is free for a short spell.
Pure functions: the normal draws come from physics._gauss via the caller.
"""
from __future__ import annotations
import math
from . import constants as c
from .state import Player
def loss_permille(ball_age: int, opp_dist: float) -> int:
    """Per-frame chance (per mille) that the carrier loses the ball to free."""
    if ball_age < c.BUMP_AGE_FRAMES:
        return c.BUMP_PERMILLE
    for edge, pm in c.CONTACT_HAZARD_BANDS:
        if opp_dist < edge:
            return pm
    return 0
def loose_velocity(p: Player, z_speed: float, z_angle: float) -> tuple:
    """(vx, vy) of the released ball: released slowly, roughly along the carrier's heading."""
    sp = max(c.LOOSE_SPEED_MIN, min(c.LOOSE_SPEED_MAX, c.LOOSE_SPEED_MEAN + c.LOOSE_SPEED_SD * z_speed))
    ang = math.radians(p.orientation + c.LOOSE_ANGLE_SD_DEG * z_angle)
    return sp * math.sin(ang), sp * math.cos(ang)
