"""Task 8.2 — engine snapshot → Game Hub wire frames (the coordinate boundary).

The Match Runner (Task 7.1) emits ~50 Hz snapshots on the canonical ±7/±3.5
engine frame (Task 3.7 `match.snapshot`):

  { "t", "substep", "tick", "playMode", "phase", "score": {home, away},
    "ball": {"x", "y", "possessor"},
    "players": [ {"team", "idx", "x", "y", "stamina"}, ... 10 ... ] }

The Unity renderer (Track B) expects `[x, height, y]` triples where the MIDDLE
value is vertical height/z, NOT pitch-y (design coordinate contract). This module
converts engine `(x, y)` → protocol `(x, height≈0, y)` at the boundary and builds
the protocol world-state frame via `hub/protocol.py`. It also maps the engine
play-mode string → the protocol int, and lifts pre-kickoff `countdown` /
`go_live` lifecycle events (Task 3.7a) to their protocol frames.

Pure — no AWS/transport. Reused by the live hub and by S3 replay (Task 8.2/8.3),
and round-trip-tested against the protocol shape.
"""

from __future__ import annotations

import math
import os
from typing import Optional

from . import protocol as p

def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default

INTRO_Y_OFFSET: float = _env_float("INTRO_Y_OFFSET", 0.0)
INGAME_Y_OFFSET: float = _env_float("INGAME_Y_OFFSET", 0.0)

_PLAY_MODE = {
    "OPEN_PLAY": p.PLAY_MODE_OPEN,
    "KICK_OFF": p.PLAY_MODE_STOPPED,
    "FREE_KICK": p.PLAY_MODE_STOPPED,
    "GOAL": p.PLAY_MODE_STOPPED,
    "RESETTING": p.PLAY_MODE_STOPPED,
}

BALL_H_LOOSE = 0.157
BALL_H_CARRIED = 0.143
BALL_H_PLACED = 0.182
INTRO_BALL_Y = -1.0

PHASE_OPEN_PLAY = 7


def play_mode_int(play_mode: str) -> int:
    return _PLAY_MODE.get(str(play_mode).upper(), p.PLAY_MODE_OPEN)


def _protocol_xyz(x: float, y: float, height: float = 0.0) -> list:
    """Engine (x, y) → protocol [x, height, y] (middle = vertical, per contract)."""
    return [float(x), float(height), float(y)]


def _wire_ball_height(h: float, carried: bool) -> float:
    if carried:
        return BALL_H_CARRIED
    return max(float(h), BALL_H_LOOSE)


# The renderer's 22-string action vocabulary.
RENDERER_ACTIONS = frozenset({
    "CoachMoveTo", "CoachPressBall", "CoachIntercept", "CoachMark", "CoachShoot",
    "CoachPass", "CoachGKDistribute",
    "AdvanceToGoalWithBall", "ShootAtGoal", "PassToTeammate",
    "StayNearGoal", "GuardGoal", "ChaseBall", "CoverZone", "MoveToTarget",
    "FindOpenSpace", "InterceptBallCarrier", "MarkNearestOpponent",
    "PressureBallCarrier", "MoveToPredictedBall", "TackleBall", "GoalkeeperJump",
})


def _wire_action(action, idx: int) -> str:
    """Engine action string → a renderer action. Placeholders and anything outside
    the renderer vocabulary (e.g. raw 'SHOOT'/'PASS' command names) fall back to
    the normal kickoff strings."""
    if not action or str(action) not in RENDERER_ACTIONS:
        return "StayNearGoal" if idx == 0 else "MoveToTarget"
    return str(action)


CARRIER_PICKUP_FRAMES = 7


def _carrier_pose(pdict: dict, speed: float, sprint: bool) -> tuple:
    if int(pdict.get("ball_age", CARRIER_PICKUP_FRAMES)) < CARRIER_PICKUP_FRAMES:
        return 0, 15
    if speed <= 0.05:
        return 0, 0
    return (5, 2) if sprint else (5, 1)


GK_HOLD_POSE_FRAMES = 29


def _anim_fields(pdict: dict, carrier: bool) -> tuple:
    """(f6, f11, f12, f13) from velocity / sprint / pose / ball-carry state.

    Engine `pose` ('stand' / 'fall' after a lunge or a fallen carrier, 'dive' for a
    GK jump) comes from match.snapshot. (f6, f11): lunge (4,4), standing tackle (4,3)
    for the whole engine attempt (`tackle_phase`), failed-lunge
    stand (0,14), fall (0,6), GoalkeeperJump (0,8) from its 3rd frame on. A
    TackleBall player shows the normal walk/run pose."""
    speed = math.hypot(float(pdict.get("vx", 0.0)), float(pdict.get("vy", 0.0)))
    moving = speed > 0.05
    sprint = bool(pdict.get("sprinting", False)) and moving
    pose = pdict.get("pose")
    if pdict.get("sliding"):
        return 4, 4, speed, False
    if pdict.get("strike_phase") and pose != "dive":
        # strike clip: wind-up -> release -> follow-through in one piece
        # (a tackle attempt or stand/fall pose after the release no longer splits it into a tail run)
        return 3, 5, speed, False
    if pdict.get("tackle_phase") is not None:
        return 4, 3, speed, False
    if pose == "stand":
        return 0, 14, speed, False
    if pose == "fall":
        return 0, 6, speed, False
    if pose == "dive":
        return 0, 8, speed, False
    if carrier and pdict.get("idx") == 0 and 0 < int(pdict.get("ball_age", 0)) <= GK_HOLD_POSE_FRAMES:
        return 5, 11, speed, False      # GK holding a caught ball
    if carrier:
        f6, f11 = _carrier_pose(pdict, speed, sprint)
        return f6, f11, speed, False
    if sprint:
        return 1, 2, speed, True
    if moving:
        return 1, 1, speed, False
    return 0, 0, speed, False


def _player_row(pdict: dict, y_offset: float = 0.0, carrier: bool = False) -> list:
    """One engine player snapshot → a protocol player row.

    Engine players are `home 0-4 then away 0-4`; the protocol player row's
    position field is `[x, y]` (2D) per build_player — we keep the ±7/±3.5 values
    straight through and carry stamina. `y_offset` nudges the
    on-screen vertical position (see INTRO_Y_OFFSET / INGAME_Y_OFFSET).
    """
    return p.build_player(
        idx=int(pdict["idx"]),
        team_id=int(pdict["team"]),
        x=float(pdict["x"]),
        y=float(pdict["y"]) + y_offset,
        # Forward velocity + orientation (Phase 1) so the renderer animates the
        # run cycle + facing instead of snapping. Default 0 if a snapshot (e.g. a
        # legacy/replay source) doesn't carry them.
        vx=float(pdict.get("vx", 0.0)),
        vy=float(pdict.get("vy", 0.0)),
        orientation=float(pdict.get("orientation", 0.0)) % 360.0,
        # action = Layer-2 behaviour string → the renderer's animation gesture.
        action=_wire_action(pdict.get("action"), int(pdict["idx"])),
        stamina=float(pdict.get("stamina", 1.0)),
        **dict(zip(("f6", "f11", "f12", "f13"), _anim_fields(pdict, carrier))),
    )


def _ordered_players(snapshot: dict, y_offset: float = 0.0,
                     carrier: Optional[tuple] = None) -> list:
    """Return the 10 protocol player rows in home 0-4 then away 0-4 order.
    `carrier` = (team, idx) of the ball carrier, if any."""
    players = sorted(snapshot["players"], key=lambda pl: (pl["team"], pl["idx"]))
    t = snapshot.get("t", 0.0)
    return [_player_row(dict(pl, t=t), y_offset=y_offset,
                        carrier=carrier == (pl["team"], pl["idx"]))
            for pl in players]


def _split_possessor(possessor) -> tuple:
    """Engine 0-9 list index → (possessorIdx 0-4, ownerTeam 0/1); free → (None, -1)."""
    if possessor is None:
        return None, -1
    possessor = int(possessor)
    return possessor % 5, possessor // 5


SPIN_DT_S = 0.02
BALL_ROLL_GAIN = 8.0
BALL_CARRY_OMEGA = 18.3
BALL_CARRY_SLEW = 0.65          # rad/s per frame
BALL_AIRBORNE_H = 0.2
BALL_CARRY_MIN_SPEED = 0.05
BALL_TELEPORT_DIST = 0.5        # one-frame jump (placement) resets orientation


def _qmul(a, b):
    w1, x1, y1, z1 = a
    w2, x2, y2, z2 = b
    return (w1*w2 - x1*x2 - y1*y2 - z1*z2, w1*x2 + x1*w2 + y1*z2 - z1*y2,
            w1*y2 - x1*z2 + y1*w2 + z1*x2, w1*z2 + x1*y2 - y1*x2 + z1*w2)


def _quat_to_euler_zxy_deg(q) -> list:
    """Quaternion -> Unity Euler degrees (q = Ry(y)*Rx(x)*Rz(z)), each in [0, 360)."""
    w, x, y, z = q
    n = math.sqrt(w*w + x*x + y*y + z*z) or 1.0
    w, x, y, z = w/n, x/n, y/n, z/n
    m12 = 2*(y*z - w*x)
    m02 = 2*(x*z + w*y)
    m22 = 1 - 2*(x*x + y*y)
    m10 = 2*(x*y + w*z)
    m11 = 1 - 2*(x*x + z*z)
    ex = math.asin(max(-1.0, min(1.0, -m12)))
    if abs(m12) > 0.9999:   # gimbal lock
        ey = math.atan2(-(2*(x*z - w*y)), 1 - 2*(y*y + z*z))
        ez = 0.0
    else:
        ey = math.atan2(m02, m22)
        ez = math.atan2(m10, m11)
    return [math.degrees(a) % 360.0 for a in (ex, ey, ez)]


class BallSpin:
    """Per-match ball-orientation integrator (stateful; one per match stream).

    `update(snapshot_ball, carried, reset)` -> (rot_euler_deg, angvel) for the
    wire. World-frame quaternion, dt = 0.02 s (one engine snapshot)."""

    def __init__(self):
        self._q = (1.0, 0.0, 0.0, 0.0)
        self._omega = [0.0, 0.0, 0.0]
        self._pos = None

    def reset(self) -> None:
        self._q = (1.0, 0.0, 0.0, 0.0)
        self._omega = [0.0, 0.0, 0.0]
        self._pos = None

    def update(self, ball: dict, carried: bool, reset: bool = False) -> tuple:
        x, y = float(ball.get("x", 0.0)), float(ball.get("y", 0.0))
        if reset or (self._pos is not None and
                     math.hypot(x - self._pos[0], y - self._pos[1]) > BALL_TELEPORT_DIST):
            self.reset()
        self._pos = (x, y)
        if reset:
            return _quat_to_euler_zxy_deg(self._q), [0.0, 0.0, 0.0]
        vx, vy = float(ball.get("vx", 0.0)), float(ball.get("vy", 0.0))
        roll = (vy, 0.0, -vx)                       # up x v direction (wire axes)
        if float(ball.get("h", 0.0)) > BALL_AIRBORNE_H and not carried:
            target = [0.0, 0.0, 0.0]
        elif carried:
            spd = math.hypot(vx, vy)
            k = BALL_CARRY_OMEGA / spd if spd > BALL_CARRY_MIN_SPEED else 0.0
            target = [roll[0]*k, 0.0, roll[2]*k]
        else:
            target = [BALL_ROLL_GAIN*roll[0], 0.0, BALL_ROLL_GAIN*roll[2]]
        if carried:                                 # slew-limited ramp
            d = [t - o for t, o in zip(target, self._omega)]
            dm = math.sqrt(sum(c*c for c in d))
            if dm > BALL_CARRY_SLEW:
                d = [c * BALL_CARRY_SLEW / dm for c in d]
            self._omega = [o + c for o, c in zip(self._omega, d)]
        else:
            self._omega = target
        mag = math.sqrt(sum(c*c for c in self._omega))
        if mag > 1e-9:
            ang = mag * SPIN_DT_S
            s = math.sin(ang / 2) / mag
            dq = (math.cos(ang / 2), self._omega[0]*s, self._omega[1]*s, self._omega[2]*s)
            self._q = _qmul(dq, self._q)
        return _quat_to_euler_zxy_deg(self._q), list(self._omega)


def encode_state(snapshot: dict, seq: int, spin: Optional[BallSpin] = None) -> list:
    """Build the world-state protocol message for one engine snapshot.

    `seq` is the wire tick counter (monotonic; the renderer uses it for ordering).
    `spin` is the per-match BallSpin integrator (None -> zero rot/angvel).
    """
    ball = snapshot["ball"]
    possessor = ball.get("possessor")
    p_idx, owner_team = _split_possessor(possessor)
    if spin is not None:
        rot, angvel = spin.update(
            ball, possessor is not None,
            reset=str(snapshot.get("playMode", "OPEN_PLAY")).upper() != "OPEN_PLAY")
    else:
        rot, angvel = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
    ball_arr = [
        _protocol_xyz(ball["x"], ball["y"],                 # position [x, h, y]
                      _wire_ball_height(ball.get("h", 0.0), possessor is not None)),
        # ball velocity [vx, h, vy] — forwarded (Phase 1) so the renderer shows
        # the ball travelling/rolling; the middle (height) velocity stays 0 (2D).
        _protocol_xyz(ball.get("vx", 0.0), ball.get("vy", 0.0), ball.get("vh", 0.0)),
        possessor is None,                                  # isFree
        p_idx,                                              # possessorIdx 0-4 or None
        rot, angvel, owner_team,                            # rot (Euler deg) / angvel, ownerTeam
    ]
    score = snapshot.get("score", {"home": 0, "away": 0})
    return p.state_frame(
        p.STATE_HASH,
        tick=int(seq),
        game_time=float(snapshot.get("t", 0.0)),
        play_mode=play_mode_int(snapshot.get("playMode", "OPEN_PLAY")),
        score_home=int(score["home"]),
        score_away=int(score["away"]),
        ball=ball_arr,
        players=_ordered_players(
            snapshot, y_offset=INGAME_Y_OFFSET,
            carrier=None if possessor is None else (int(possessor) // 5, int(possessor) % 5)),
        phase=int(snapshot.get("wire_phase", PHASE_OPEN_PLAY)),
        countdown=float(snapshot.get("countdown", 0.0)),
    )


def encode_countdown(seconds: float, mode: int = 1) -> list:
    """Pre-kickoff / restart countdown frame ([hash, [mode, seconds]]).

    `mode` is the renderer's intro PHASE selector (NOT always 1). The server
    steps the intro through modes 1→2→3→4→6→5→7, each paired
    with a matching-phase STATE stream, to play lineup → presentations → coin
    toss → 3-2-1 → kickoff. `value` is the seconds shown for that segment."""
    return [p.COUNTDOWN_HASH, [int(mode), float(seconds)]]


def encode_go_live(value: int = 1) -> list:
    """One-shot go-live signal (flips the client out of 'Waiting for server').
    After a goal `value` = kickingTeam + 1 (1 = home kicks, 2 = away kicks)."""
    return [p.GO_LIVE_HASH, int(value)]


def _team_name(team) -> str:
    """Summary goal-list team: 'home'/'away' strings."""
    if team in ("home", "away"):
        return team
    return "home" if int(team) == 0 else "away"
def encode_event(ev: dict) -> Optional[list]:
    """Map an engine wire event (snapshot["events"]) to its protocol frame:
    goal -> U[261259009,[team,home,away]], go_live -> GO_LIVE(kickTeam+1),
    countdown -> COUNTDOWN [mode, value], summary -> final summary frame."""
    t = ev.get("type")
    if t == "goal":
        return [p.GOAL_EVENT_HASH, [int(ev["team"]), int(ev["home"]), int(ev["away"])]]
    if t == "go_live":
        return encode_go_live(int(ev.get("value", 1)))
    if t == "countdown":
        return encode_countdown(float(ev.get("value", 0.0)), mode=int(ev.get("mode", 1)))
    if t == "summary":
        return [p.SUMMARY_HASH, [
            str(ev.get("match_id", "")), [int(ev["home"]), int(ev["away"])],
            [0, 0, 0, 0, 0, 50.0], [0, 0, 0, 0, 0, 50.0], None,
            [[_team_name(tm), a, float(gt)] for tm, a, gt in ev.get("goals", [])],
        ]]
    return None


def encode_snapshot_frames(snapshot: dict, seq: int,
                           spin: Optional[BallSpin] = None) -> list:
    """All wire frames for one engine snapshot: its events (goal / go-live /
    countdown / summary) first, then the STATE frame."""
    out = []
    for ev in snapshot.get("events") or []:
        f = encode_event(ev)
        if f is not None:
            out.append(f)
    out.append(encode_state(snapshot, seq, spin))
    return out


def _intro_state(players: list, phase: int, countdown: float, seq: int,
                 ball: Optional[dict] = None) -> list:
    """A pre-kickoff STATE frame: players held at formation, gameTime 0, carrying
    the given intro `phase` and `countdown`. Team identity (names/characters) is
    NOT here — the renderer joins [team,idx] to the one-time META frame — so this
    is team-agnostic. INTRO_Y_OFFSET nudges the locker-room vertical position."""
    placed = bool(ball and ball.get("placed"))
    if placed:                       # phase 5: ball at the kicker's feet
        possessor = ball.get("possessor")
        bx, by, bh = ball["x"], ball["y"], BALL_H_PLACED
    else:                            # phases 1-4, 6: ball (0, 0.157, -1.0)
        possessor = None
        bx, by, bh = 0.0, INTRO_BALL_Y, BALL_H_LOOSE
    p_idx, owner_team = _split_possessor(possessor)
    ball_arr = [
        _protocol_xyz(bx, by + INTRO_Y_OFFSET, bh),
        _protocol_xyz(0.0, 0.0, 0.0),
        possessor is None, p_idx,
        [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], owner_team,
    ]
    return p.state_frame(
        p.STATE_HASH,
        tick=int(seq),
        game_time=0.0,
        play_mode=p.PLAY_MODE_OPEN,
        score_home=0, score_away=0,
        ball=ball_arr,
        players=_ordered_players(
            {"players": players}, y_offset=INTRO_Y_OFFSET,
            carrier=None if possessor is None else (possessor // 5, possessor % 5)),
        phase=int(phase),
        countdown=float(countdown),
    )


_INTRO_SEGMENTS = [
    # (mode, phase, countdown_values, go_live_before, hold_seconds_after_last)
    (1, 1, [float(s) for s in range(30, 0, -1)], False, 1.0),
    (2, 2, [0.0], False, 2.6),
    (3, 3, [4.0], False, 3.9),
    (4, 4, [9.0], False, 9.2),
    (6, 6, [0.0], True, 10.7),   # GO_LIVE fires at the mode-6 transition
    (5, 5, [3.0, 2.0, 1.0], False, 1.0),
]


def _kicker_placed(players: list, ball: Optional[dict], kickoff_team: int):
    """Phase-5 view of the intro: the kickoff team's idx-4 kicker is moved to
    (0, -0.5) home / (0, +0.5) away with the ball at its feet (possessor 4)."""
    sign = -1.0 if kickoff_team == 0 else 1.0
    out = []
    for pl in players:
        if pl["team"] == kickoff_team and pl["idx"] == 4:
            pl = {**pl, "x": 0.0, "y": sign * 0.5}
        out.append(pl)
    b = {"x": -sign * 0.053, "y": sign * 0.472,
         "possessor": kickoff_team * 5 + 4, "placed": True}
    return out, b


def intro_frames(players: list, ball: Optional[dict] = None,
                 kickoff_team: Optional[int] = None):
    """Yield the full (pace_t_seconds, frame) intro sequence: the phased COUNTDOWN + matching-phase STATE stream that plays
    lineup → presentations → coin toss → 3-2-1, ending just before live play.

    `players` is the formation player list (home 0-4 then away 0-4); it is held
    fixed for the whole intro (positions stay constant until phase
    7). Caller appends the live match STATE stream (phase 7) after this.

    pace_t is seconds from intro start, so the hub paces it to real time. The
    final `[7,0]` kickoff trigger is emitted by the caller when live play begins,
    aligning the phase-7 handoff with the first real snapshot."""
    seq = 0
    t = 0.0
    STATE_HZ = 50.0

    k_players, k_ball = (_kicker_placed(players, ball, kickoff_team)
                         if kickoff_team is not None else (players, ball))

    def _emit_states(phase: int, cd: float, duration: float):
        """Stream phase STATE frames at 50 Hz for `duration` seconds."""
        nonlocal seq, t
        for _ in range(max(1, int(STATE_HZ * duration))):
            if phase == 5:
                yield (t, _intro_state(k_players, phase, cd, seq, k_ball))
            else:
                yield (t, _intro_state(players, phase, cd, seq, ball))
            seq += 1
            t += 1.0 / STATE_HZ

    for mode, phase, cd_values, go_live_before, hold in _INTRO_SEGMENTS:
        if go_live_before:
            yield (t, encode_go_live())
        if len(cd_values) > 1:
            # multi-value segment (mode-1 30→1, mode-5 3→1): 1 value per second.
            for cd in cd_values:
                yield (t, encode_countdown(cd, mode=mode))
                yield from _emit_states(phase, cd, 1.0)
        else:
            cd = cd_values[0]
            yield (t, encode_countdown(cd, mode=mode))
            yield from _emit_states(phase, cd, hold)
    yield (t, encode_countdown(0.0, mode=7))


def encode_lifecycle_event(event: dict, seq: int = 0) -> Optional[list]:
    """Map a Task-3.7a lifecycle event → its protocol frame (or None to skip)."""
    t = event.get("type")
    if t == "countdown":
        return encode_countdown(event.get("countdown", 0.0))
    if t == "go_live":
        return encode_go_live()
    return None   # 'kickoff' has no distinct wire frame; open-play state carries it


def encode_match_stream(lifecycle_events: list, snapshots: list) -> list:
    """Build the full ordered protocol body for a match: countdown/go-live intro
    (from lifecycle events, Task 3.7a) then ~50 Hz world-state frames.

    Returns a list of protocol messages (each a list ready for `protocol.pack`).
    """
    body: list = []
    spin = BallSpin()
    for ev in lifecycle_events:
        frame = encode_lifecycle_event(ev)
        if frame is not None:
            body.append(frame)
    for seq, snap in enumerate(snapshots):
        body.extend(encode_snapshot_frames(snap, seq, spin))
    return body
