"""Models of the slide-tackle LUNGE (constants.py SLIDE_* holds the numbers).
  * steal probability: logistic in the facing cosine (tackler orientation v direction to the
    carrier) and the tackler's speed. Slides against a GK carrier never steal.
  * steal frame: sampled offset after the start.
  * after a failed lunge the tackler stands (pose 0,14) or falls (0,6); a successful
    tackler resumes. The carrier sometimes falls.
All draws are deterministic: the caller passes a uniform u in [0, 1) built from physics._hash.
"""
from __future__ import annotations
import math
from . import constants as c
from .state import Player
def facing(p: Player, carrier: Player) -> float:
    """Cosine between the tackler's orientation (0 = +y) and the direction to the carrier."""
    dx, dy = carrier.x - p.x, carrier.y - p.y
    d = math.hypot(dx, dy)
    if d < 1e-9:
        return 1.0
    o = math.radians(p.orientation)
    return (math.sin(o) * dx + math.cos(o) * dy) / d
def _bin(v: float, edges: tuple) -> int:
    for i, e in enumerate(edges):
        if v < e:
            return i
    return len(edges)
def steal_probability(p: Player, carrier: Player) -> float:
    """P(the lunge wins the ball) from the pre-lunge facing and the tackler's speed."""
    z = (c.SLIDE_STEAL_LOGIT_BASE
         + c.SLIDE_STEAL_FACE_LOGIT[_bin(facing(p, carrier), c.SLIDE_STEAL_FACE_EDGES)]
         + c.SLIDE_STEAL_SPEED_LOGIT[_bin(math.hypot(p.vx, p.vy), c.SLIDE_STEAL_SPEED_EDGES)])
    return 1.0 / (1.0 + math.exp(-z))
def sample_bins(bins: tuple, u: float) -> int:
    """Integer from ((lo, hi, weight), ...): pick the bin by weight, uniform inside it."""
    total = sum(b[2] for b in bins)
    t = u * total
    acc = 0.0
    for lo, hi, w in bins:
        if t < acc + w:
            return lo + min(hi - lo, int((t - acc) / w * (hi - lo + 1)))
        acc += w
    return bins[-1][1]
def steal_frame(u: float) -> int:
    return sample_bins(c.SLIDE_STEAL_FRAME_BINS, u)
def stand_frames(u: float) -> int:
    return sample_bins(c.SLIDE_STAND_FRAMES, u)
def fall_frames(u: float) -> int:
    return sample_bins(c.SLIDE_FALL_FRAMES, u)
def start_permille(d: float, tackler_speed: float, carrier_speed: float) -> int:
    """Per-frame lunge start chance (per mille) by distance band; 0 beyond the last band."""
    if (c.SLIDE_PURSUIT_DIST_MIN <= d < c.SLIDE_PURSUIT_DIST_MAX
            and tackler_speed >= c.SLIDE_PURSUIT_TACKLER_SPEED
            and carrier_speed >= c.SLIDE_PURSUIT_CARRIER_SPEED):
        return c.SLIDE_PURSUIT_PERMILLE
    for edge, pm in c.SLIDE_HAZARD_BANDS:
        if d < edge:
            return pm
    return 0
