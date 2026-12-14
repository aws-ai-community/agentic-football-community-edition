"""Layer 2 — deterministic positional behaviour (the "autonomous AI").

A 50 Hz deterministic positional AI steers every player each frame; the agent only
issues a high-level command every ~2s (Layer 3). A player's on-screen action
(`ChaseBall`, `CoverZone`, `FindOpenSpace`, `AdvanceToGoalWithBall`, ...) is chosen
from possession, ball distance and role.

This module supplies a movement target EVERY sub-step from live state, so players
chase/cover/support continuously. It is pure and deterministic: same world in -> same
target out.

Distance bands and speeds are tuned values: walk ~1.0 / sprint ~1.5; opponent-ball
bands chase<1.5, intercept<3.5, else cover. HOME (team 0) attacks +x; AWAY (team 1)
attacks -x.

Output per player: a `BehaviorIntent(action, target, sprint)` where
  action  = the renderer action string (field 8 of the state frame),
  target  = (x, y) to steer toward on the ±7/±3.5 pitch,
  sprint  = whether to use the sprint speed ceiling.
The physics layer (physics.py) moves the player toward `target`; the action is
forwarded to the renderer (frame_encoder) for the animation.
"""

from __future__ import annotations

import math
import zlib
from dataclasses import dataclass
from typing import Optional

from . import constants as c
from .state import MatchState, Player
from .free_ball_table import BUCKETS as FREE_BUCKETS, FREE_TABLE
from .kickoff_table import BUCKET as KT_BUCKET, KICKOFF_TABLE


NEAR_BALL = 1.0        # GK comes for a loose ball inside 1.5x this
TEAMMATE_CARRIES_DB = -1.38   # ball attack-x above this: support run, else go home
OPP_MARK_DB = 0.65            # opp carries, rank>=2: ball attack-x <= this -> mark
OPP_COVER_DIST = 5.74         # opp carries, rank>=2: ball within this -> cover zone
PRESS_INNER_DIST = 0.65       # closer than this: PressureBallCarrier
CHASE_BAND_DIST = 1.5         # up to this: ChaseBall
MIX_BAND_DIST = 3.5           # up to this: deterministic Pressure/Chase mix, beyond: Pressure
MIX_PRESS_PCT = 53
MIX_BLOCK = 14
FREE_NEAR_DIST = 5.75         # ball free: near/far split
FREE_STAY_DB = -0.45          # ball free & near: ball attack-x <= this -> StayNearGoal
FREE_STAY_DB_FAR = -0.48
HOME_ARRIVE = 0.3             # MoveToTarget holds within this of the anchor
MARK_DEF_AHEAD = 0.25
HOME_ARRIVE_DEF = 0.05
MARK_GOALSIDE = 1.64          # MarkNearestOpponent stands this far goal-side
GK_RADIUS = 1.1               # GK shadows the ball on a circle around the goal centre
GK_MAX_Y = 1.8
GK_ARRIVE = 0.02             # GK holds within this of its shadow target
GK_RESTART = 0.05            # ... and only restarts once the target is further than this
DWELL = {"StayNearGoal": 11, "ChaseBall": 14, "CoverZone": 18,
         "InterceptBallCarrier": 23, "FindOpenSpace": 25, "MarkNearestOpponent": 30,
         "MoveToTarget": 47, "PressureBallCarrier": 14, "MoveToPredictedBall": 14}
DWELL_SCALE = 1.0
# Sprint: stamina-gated (latch on above SPRINT_ON, off below SPRINT_OFF).
SPRINT_ON = 0.3
SPRINT_OFF = 0.2
SPRINT_ACTIONS = frozenset({"ChaseBall", "PressureBallCarrier", "InterceptBallCarrier",
                            "FindOpenSpace"})

SPRINT_MIN_DIST = {"ChaseBall": 2.0, "InterceptBallCarrier": 2.0, "PressureBallCarrier": 1.0}

CARRIER_SPRINT_OPP_DIST = 1.0
CARRIER_SPRINT_MIN_AGE = 15

# Support offset: when a teammate carries, supporters find space this far ahead
SUPPORT_AHEAD = 2.0


@dataclass
class BehaviorIntent:
    action: str
    target: Optional[tuple[float, float]]
    sprint: bool = False


def _attack_dir(team_id: int) -> int:
    """+1 if the team attacks +x (HOME), -1 if it attacks -x (AWAY)."""
    return 1 if team_id == c.HOME_TEAM_ID else -1


def _own_goal_x(team_id: int) -> float:
    return -c.PITCH_X if team_id == c.HOME_TEAM_ID else c.PITCH_X


def _opp_goal(team_id: int) -> tuple[float, float]:
    return (c.PITCH_X * _attack_dir(team_id), 0.0)


def _dist(ax: float, ay: float, bx: float, by: float) -> float:
    return math.hypot(ax - bx, ay - by)


def _nearest(players: list[Player], x: float, y: float) -> Optional[Player]:
    best = None
    bestd = 1e18
    for p in players:
        d = _dist(p.x, p.y, x, y)
        if d < bestd:
            bestd = d
            best = p
    return best


def _possession_side(state: MatchState) -> str:
    """'us'/'opp' relative to nothing yet — returns the team_id that possesses,
    or None if the ball is free."""
    b = state.ball
    if b.possessor is None or not (0 <= b.possessor < len(state.players)):
        return None
    return state.players[b.possessor].team_id


def _predicted_ball(state: MatchState, lead: float = 0.4) -> tuple[float, float]:
    """Where the (loose) ball will be ~`lead` seconds ahead at current velocity."""
    b = state.ball
    return (b.x + b.vx * lead, b.y + b.vy * lead)


def _attack_x(team: int, x: float) -> float:
    return x * _attack_dir(team)
def _anchor(state: MatchState, player: Player) -> tuple[float, float]:
    """Formation anchor the default AI returns to (MoveToTarget)."""
    from . import formations
    form = state.home_formation if player.team_id == c.HOME_TEAM_ID else state.away_formation
    try:
        pos = formations.positions_for(form, player.team_id)
    except ValueError:
        pos = formations.positions_for(c.DEFAULT_FORMATION, player.team_id)
    return pos.get(player.idx, (0.0, 0.0))
def _chaser_label(state: MatchState, player: Player, dball: float) -> str:
    """Rank-0 label vs an opposing carrier by distance. The 1.5-3.5 band
    is a crc32 draw held for MIX_BLOCK frames, so it is deterministic and does not flicker."""
    if dball < PRESS_INNER_DIST:
        return "PressureBallCarrier"
    if dball < CHASE_BAND_DIST:
        return "ChaseBall"
    if dball < MIX_BAND_DIST:
        h = zlib.crc32(f"{state.match_id}:chaser:{state.substep // MIX_BLOCK}:"
                       f"{player.team_id}:{player.idx}".encode("utf-8"))
        return "PressureBallCarrier" if h % 100 < MIX_PRESS_PCT else "ChaseBall"
    return "PressureBallCarrier"
def _choose_action(state: MatchState, player: Player) -> str:
    """Raw decision table for an outfield player (no hysteresis)."""
    b = state.ball
    team = player.team_id
    dball = _dist(player.x, player.y, b.x, b.y)
    db = _attack_x(team, b.x)
    if state.kickoff_wait > 0 and state.kickoff_kicker is not None:
        return _kickoff_action(state, player)
    poss_team = _possession_side(state)
    if poss_team == team:
        if state.players[b.possessor] is player:
            return "AdvanceToGoalWithBall"
        return "FindOpenSpace" if db > TEAMMATE_CARRIES_DB else "MoveToTarget"
    out = sorted((p for p in state.team_players(team) if not p.is_gk),
                 key=lambda p: (_dist(p.x, p.y, b.x, b.y), p.idx))
    rank = out.index(player) if player in out else 0
    if poss_team is not None:                       # opponent carries
        if rank == 0:
            return _chaser_label(state, player, dball)
        if rank == 1:
            return "InterceptBallCarrier"
        if db <= OPP_MARK_DB:
            return "MarkNearestOpponent"
        return "CoverZone" if dball <= OPP_COVER_DIST else "MoveToTarget"
    fitted = _free_ball_action(state, player, rank, db)
    if fitted is not None:
        return fitted
    if dball <= FREE_NEAR_DIST:                     # ball free
        if rank <= 1:
            return "ChaseBall"
        if db <= FREE_STAY_DB:
            return "StayNearGoal"
        return "CoverZone" if player.idx >= 3 else "StayNearGoal"
    if db <= FREE_STAY_DB_FAR:
        return "StayNearGoal"
    return "MoveToTarget" if player.idx <= 2 else "CoverZone"
def _kickoff_action(state: MatchState, player: Player) -> str:
    """While the kick-off taker holds the ball: the
    defending side is scripted (idx 1 Mark, 2 Cover, 3 Intercept, 4 Chase); the
    kicking side's idx 3 finds space, the pass receiver (defender on the side opposite
    the taker, see physics._kickoff_pass) predicts the ball, and his same-side partner
    finds space (home) / holds his target (away)."""
    kicker = state.players[state.kickoff_kicker]
    if player.team_id != kicker.team_id:
        return _KICKOFF_DEFENCE.get(player.idx, "MoveToTarget")
    if player is kicker:
        return "AdvanceToGoalWithBall"
    if player.idx == 3:
        return "FindOpenSpace"
    side = 1.0 if kicker.y <= 0.0 else -1.0
    mates = [q for q in state.team_players(kicker.team_id) if q.idx in (1, 2)]
    recv = max(mates, key=lambda q: q.y * side, default=None)
    if player is recv:
        return "MoveToPredictedBall"
    return "FindOpenSpace" if player.team_id == c.HOME_TEAM_ID else "MoveToTarget"
_KICKOFF_WAYPOINT = {
    (False, 1, 0): (-3.37, 1.20), (False, 1, 1): (-2.98, 1.03),     # defence, by kicking team
    (False, 2, 0): (-4.61, -1.97), (False, 2, 1): (-4.62, -2.00),
    (True, 1, 0): (-4.05, 1.40), (True, 1, 1): (-4.03, 1.25),       # kicking side
    (True, 2, 0): (-3.20, -1.55), (True, 2, 1): (-3.50, -1.45),
    (True, 3, 0): (-1.90, 0.32), (True, 3, 1): (-1.40, -0.50),
}
KICKOFF_WP_FROM = 0
def _kickoff_waypoint(state: MatchState, player: Player) -> Optional[tuple[float, float]]:
    if state.kickoff_age >= c.KICKOFF_SCRIPT_FRAMES or state.kickoff_age < KICKOFF_WP_FROM \
            or player.is_gk or state.ball.possessor is None and state.kickoff_team < 0:
        return None
    wp = _KICKOFF_WAYPOINT.get((player.team_id == state.kickoff_team, player.idx, state.kickoff_team))
    if wp is None:
        return None
    adir = _attack_dir(player.team_id)
    return (wp[0] * adir, wp[1])
_KICKOFF_DEFENCE = {1: "MarkNearestOpponent", 2: "CoverZone", 3: "InterceptBallCarrier",
                    4: "ChaseBall"}
def _free_ball_action(state: MatchState, player: Player, rank: int, db: float) -> Optional[str]:
    """Loose ball: the table keyed on who struck it last, how long ago and how
    fast it travels (the AI reads the pass in flight, not just distances)."""
    b = state.ball
    if b.last_toucher is None or not (0 <= b.last_toucher < len(state.players)):
        return None
    age = b.release_age
    bucket = 0
    for lim in FREE_BUCKETS:
        if age >= lim:
            bucket += 1
    key = (state.players[b.last_toucher].team_id == player.team_id, rank <= 1,
           math.hypot(b.vx, b.vy) > 3.0, bucket, player.idx >= 3, db > -0.45)
    return FREE_TABLE.get(key)
def _kickoff_follow_action(state: MatchState, player: Player) -> Optional[str]:
    """Frames 0..199 after go-live (taker already passed): the time-indexed table."""
    if state.kickoff_wait > 0 or state.kickoff_age >= c.KICKOFF_TABLE_FRAMES \
            or state.kickoff_team < 0 or player.is_gk:
        return None
    b = state.ball
    if b.possessor is not None and state.players[b.possessor] is player:
        return None
    if b.possessor is None:
        cls = 0
    else:
        cls = 1 if state.players[b.possessor].team_id == player.team_id else 2
    recv = state.kickoff_recv >= 0 and state.players[state.kickoff_recv] is player
    key = (player.team_id == state.kickoff_team, player.idx, recv,
           state.kickoff_age // KT_BUCKET, cls)
    return KICKOFF_TABLE.get(key)
_CHASER_LABELS = frozenset({"PressureBallCarrier", "ChaseBall", "InterceptBallCarrier"})
def _chaser_switch(state: MatchState, player: Player, cur: str, raw: str) -> bool:
    """The rank-0 player inside CHASE_BAND_DIST of an opposing carrier takes the distance-band
    label at once; the chaser dwell
    would otherwise carry Chase / Intercept into the Pressure band."""
    return (raw in ("PressureBallCarrier", "ChaseBall") and cur in _CHASER_LABELS
            and _possession_side(state) == 1 - player.team_id
            and _dist(player.x, player.y, state.ball.x, state.ball.y) < CHASE_BAND_DIST)
def _hysteresis(state: MatchState, player: Player, raw: str) -> str:
    cur = player.ai_action
    if cur and raw != cur and state.substep < player.label_hold_until:
        return cur
    if cur and raw != cur and cur != "AdvanceToGoalWithBall" \
            and raw != "AdvanceToGoalWithBall" and not _chaser_switch(state, player, cur, raw):
        if state.substep - player.ai_since < DWELL.get(cur, 10) * DWELL_SCALE:
            return cur
    if raw != cur:
        player.ai_action = raw
        player.ai_since = state.substep
    return raw
_ROLE_ACTIONS = frozenset({"FindOpenSpace", "MoveToTarget", "CoverZone", "StayNearGoal",
                           "MoveToPredictedBall"})
# (idx, action) -> (x0, kx, y0, ky): Tx = x0 + kx*ball_x_rel, Ty = y0 + ky*ball_y
_ROLE_FIT = {
    (1, "CoverZone"): (-3.85, 1.17, 1.10, 0.30),
    (1, "FindOpenSpace"): (-3.17, 0.23, 1.38, 0.01),
    (1, "MoveToPredictedBall"): (-3.97, -0.06, 1.30, 0.34),
    (1, "MoveToTarget"): (-3.59, 0.05, 1.22, 0.10),
    (1, "StayNearGoal"): (-3.74, -0.16, 1.07, 0.18),
    (2, "CoverZone"): (-4.14, 0.85, -1.64, 0.13),
    (2, "FindOpenSpace"): (-3.42, 0.35, -1.62, 0.16),
    (2, "MoveToPredictedBall"): (-3.52, 0.07, -1.54, 0.47),
    (2, "MoveToTarget"): (-3.74, 0.01, -1.42, 0.11),
    (2, "StayNearGoal"): (-3.59, -0.14, -1.29, 0.17),
    (3, "CoverZone"): (-2.25, 0.21, 0.02, 0.03),
    (3, "FindOpenSpace"): (-1.6, 0.87, 0.0, 0.10),
    (4, "FindOpenSpace"): (0.11, 0.68, 0.25, 0.17),
}
_MARK_DEF_FIT = {1: (-3.50, 0.26, 1.10, 0.28), 2: (-3.65, 0.16, -1.28, 0.29)}
def _role_target(state: MatchState, player: Player, action: str) -> Optional[tuple[float, float]]:
    fit = _ROLE_FIT.get((player.idx, action))
    if fit is None:
        tx, ty = _anchor(state, player)
    else:
        b = state.ball
        adir = _attack_dir(player.team_id)
        x0, kx, y0, ky = fit
        tx = max(-c.PITCH_X, min(c.PITCH_X, (x0 + kx * b.x * adir) * adir))
        ty = max(-c.PITCH_Y, min(c.PITCH_Y, y0 + ky * b.y))
    arrive = HOME_ARRIVE_DEF if player.idx in (1, 2) else HOME_ARRIVE
    if _dist(player.x, player.y, tx, ty) <= arrive:
        return None
    return (tx, ty)
def _defender_mark(state: MatchState, player: Player) -> Optional[tuple[float, float]]:
    """Defender MarkNearestOpponent: goal-side of the nearest opponent (as idx 3 / 4), but
    never further up than the Mark spot + MARK_DEF_AHEAD, and in the lane y
    (defenders under Mark track the ball z loosely; following a forward upfield or into the
    middle clumps them)."""
    team = player.team_id
    adir = _attack_dir(team)
    opps = [p for p in state.team_players(1 - team) if not p.is_gk]
    o = _nearest(opps, player.x, player.y)
    if o is None:
        return None
    x0, kx, y0, ky = _MARK_DEF_FIT[player.idx]
    bx = state.ball.x * adir
    tx = min(o.x * adir - MARK_GOALSIDE, x0 + kx * bx + MARK_DEF_AHEAD)
    ty = y0 + ky * state.ball.y
    tx = max(-c.PITCH_X, min(c.PITCH_X, tx * adir))
    ty = max(-c.PITCH_Y, min(c.PITCH_Y, ty))
    if _dist(player.x, player.y, tx, ty) <= HOME_ARRIVE_DEF:
        return None
    return (tx, ty)
def _target(state: MatchState, player: Player, action: str) -> Optional[tuple[float, float]]:
    b = state.ball
    team = player.team_id
    adir = _attack_dir(team)
    if action == "AdvanceToGoalWithBall":
        return _opp_goal(team)
    wp = _kickoff_waypoint(state, player)
    if wp is not None:
        if _dist(player.x, player.y, wp[0], wp[1]) <= 0.05:
            return None
        return wp
    if action in _ROLE_ACTIONS:
        return _role_target(state, player, action)
    if action in ("PressureBallCarrier", "InterceptBallCarrier"):
        if b.possessor is not None:
            car = state.players[b.possessor]
            return (car.x, car.y)
        return (b.x, b.y)
    if action in ("ChaseBall", "MoveToPredictedBall"):
        return _predicted_ball(state) if (abs(b.vx) + abs(b.vy)) > 0.3 and b.possessor is None \
            else (b.x, b.y)
    if action == "MarkNearestOpponent":
        if player.idx in (1, 2):
            return _defender_mark(state, player)
        opps = [p for p in state.team_players(1 - team) if not p.is_gk]
        o = _nearest(opps, player.x, player.y)
        if o is None:
            return None
        return (o.x - adir * MARK_GOALSIDE, o.y)
    if action == "CoverZone":
        return ((b.x + _own_goal_x(team)) * 0.5, b.y * 0.5)
    return None                                     # StayNearGoal (outfield): hold


def _gk_intent(state: MatchState, player: Player) -> BehaviorIntent:
    b = state.ball
    team = player.team_id
    gx = _own_goal_x(team)
    if b.possessor is None and _dist(player.x, player.y, b.x, b.y) < NEAR_BALL * 1.5:
        player.gk_hold = False
        return BehaviorIntent("ChaseBall", (b.x, b.y), sprint=True)
    # shadow the ball on a circle of radius GK_RADIUS around the goal centre
    dx, dy = b.x - gx, b.y
    d = math.hypot(dx, dy)
    if d < 1e-9:
        return BehaviorIntent("StayNearGoal", (gx - _attack_dir(team) * -GK_RADIUS, 0.0))
    ty = max(-GK_MAX_Y, min(GK_MAX_Y, dy / d * GK_RADIUS))
    tx = gx + _attack_dir(team) * max(0.0, dx * _attack_dir(team) / d * GK_RADIUS)
    # arrive/hold hysteresis: hop to the new target, hold, restart only when it drifts away
    away = _dist(player.x, player.y, tx, ty)
    if player.gk_hold and away > GK_RESTART:
        player.gk_hold = False
    elif not player.gk_hold and away <= GK_ARRIVE:
        player.gk_hold = True
    if player.gk_hold:
        return BehaviorIntent("StayNearGoal", None, sprint=False)
    return BehaviorIntent("StayNearGoal", (tx, ty), sprint=False)
def _carrier_sprints(state: MatchState, player: Player) -> bool:
    """Default carrier runs (>= 1.25 u/s) once settled on the ball with no opposing outfield
    player within CARRIER_SPRINT_OPP_DIST."""
    if player.ball_age < CARRIER_SPRINT_MIN_AGE:
        return False
    opps = [p for p in state.team_players(1 - player.team_id) if not p.is_gk]
    return all(_dist(player.x, player.y, p.x, p.y) >= CARRIER_SPRINT_OPP_DIST for p in opps)
def decide_behavior(state: MatchState, player: Player) -> BehaviorIntent:
    """Deterministic Layer-2 intent for one player given the live world.
    Outfield: the decision table + per-action dwell
    hysteresis; GK: shadow the ball on a circle in front of the goal."""
    if player.is_gk:
        return _gk_intent(state, player)
    # stamina latch gates sprinting (stamina never scales speed)
    if player.stamina >= SPRINT_ON:
        player.sprint_ok = True
    elif player.stamina <= SPRINT_OFF:
        player.sprint_ok = False
    raw = _choose_action(state, player)
    kt = _kickoff_follow_action(state, player)
    if kt is not None:
        player.ai_action, player.ai_since = kt, state.substep    # the table already encodes dwell
        action = kt
    else:
        action = _hysteresis(state, player, raw)
    sprint = action in SPRINT_ACTIONS and player.sprint_ok
    if action == "AdvanceToGoalWithBall":
        sprint = player.sprint_ok and _carrier_sprints(state, player)
    near = SPRINT_MIN_DIST.get(action)
    if near is not None and sprint and _dist(player.x, player.y, state.ball.x, state.ball.y) < near:
        sprint = False
    if state.kickoff_wait > 0 and state.kickoff_kicker is not None and player.idx != 3:
        sprint = False
    return BehaviorIntent(action, _target(state, player, action), sprint=sprint)
