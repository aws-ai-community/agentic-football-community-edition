"""Task 3.7a — match lifecycle the renderer requires.

The Unity client
will NOT render a match that is only a stream of world-state frames — it hangs on
"Waiting for server" until it receives the full intro lifecycle:

  1. PRE-KICKOFF (~30s): players stand in their kickoff formation, `gameTime` is
     held at 0, and a countdown ticks from PRE_MATCH_COUNTDOWN_S down to 0. The
     renderer plays its intro (lineups → coin toss → countdown) off this phase.
  2. GO-LIVE: a one-shot signal that flips the client out of "Waiting for server".
  3. KICKOFF → OPEN PLAY: the whistle; play begins and world-state streams.

This module emits **engine-level lifecycle events** (transport-agnostic). The
hub (lambda/hub/protocol.py) maps them to the wire message types:
  countdown  -> 408395376   ([1, seconds])
  go_live    -> 799816827   (one-shot)
  world-state-> 709330733   (the normal ~50 Hz stream, once live)

`run_pre_kickoff` mutates `state` into a kickoff-ready live state and returns the
ordered lifecycle events, so a caller can do:

    events = run_pre_kickoff(state)
    record = match.run_match(state, decide_fn=...)
    record["lifecycle"] = events

Nothing here advances match time — pre-kickoff is wall-clock seconds of *intro*, not
match seconds. `gameTime` stays 0 throughout.
"""

from __future__ import annotations

import math
import zlib
from typing import Callable, Optional

from . import constants as c
from . import formations as F
from .state import MatchState, KICK_OFF, OPEN_PLAY, GOAL


LifecycleEvent = dict
OnEvent = Callable[[LifecycleEvent], None]


def _emit(events: list, on_event: Optional[OnEvent], ev: LifecycleEvent) -> None:
    events.append(ev)
    if on_event is not None:
        on_event(ev)


def pre_kickoff_frame(state: MatchState, countdown: float) -> dict:
    """A render frame during the pre-kickoff hold: gameTime pinned at 0."""
    return {
        "type": "countdown",
        "phase": "pre_kickoff",
        "gameTime": 0.0,
        "countdown": round(float(countdown), 3),
        "playMode": KICK_OFF,
        "score": {"home": 0, "away": 0},
        "players": [
            {"team": p.team_id, "idx": p.idx, "x": round(p.x, 4), "y": round(p.y, 4)}
            for p in state.players
        ],
        "ball": {"x": round(state.ball.x, 4), "y": round(state.ball.y, 4)},
    }


def run_pre_kickoff(state: MatchState,
                    countdown_s: int = c.PRE_MATCH_COUNTDOWN_S,
                    countdown_hz: int = 1,
                    on_event: Optional[OnEvent] = None) -> list:
    """Run the pre-kickoff intro; leave `state` ready for kickoff.

    * places both teams in their kickoff formation (if not already placed),
    * pins gameTime at 0, ball at centre,
    * emits one `countdown` event per 1/`countdown_hz` s from `countdown_s`→0,
    * emits a one-shot `go_live`,
    * emits a `kickoff` transition and sets play_mode OPEN_PLAY / phase 'live'.

    Returns the ordered list of lifecycle events.
    """
    events: list = []

    # ensure players are in formation and the ball is centred / gameTime held.
    if not state.players:
        state.players = F.place_all(state.home_formation, state.away_formation)
    else:
        F.reset_to_formation(state.players, state.home_formation, state.away_formation)
    state.ball.x = state.ball.y = 0.0
    state.ball.vx = state.ball.vy = 0.0
    state.ball.h, state.ball.vh = c.BALL_FLOOR_H, 0.0
    state.ball.possessor = None
    state.ball.is_free = True
    state.game_time = 0.0
    state.tick = 0
    state.substep = 0
    state.phase = "pre_kickoff"
    state.play_mode = KICK_OFF

    steps = int(round(countdown_s * countdown_hz))
    for i in range(steps, -1, -1):
        remaining = i / countdown_hz
        state.countdown = remaining
        _emit(events, on_event, pre_kickoff_frame(state, remaining))

    # go-live: one-shot flip out of "Waiting for server".
    state.countdown = 0.0
    _emit(events, on_event, {"type": "go_live", "phase": "pre_kickoff", "gameTime": 0.0})

    # kickoff → open play.
    state.phase = "live"
    state.play_mode = OPEN_PLAY
    state.mode_team_id = coin_toss(state.match_id)   # first kickoff: coin toss
    place_kicker(state, state.mode_team_id)          # kicker holds the ball, waits, passes back
    arm_kickoff(state)
    _emit(events, on_event, {
        "type": "kickoff",
        "phase": "live",
        "gameTime": 0.0,
        "playMode": OPEN_PLAY,
        "kickoff_team": state.mode_team_id,
    })
    return events


# ---------------------------------------------------------------------------

def coin_toss(match_id: str = "") -> int:
    """Deterministic first-kickoff coin toss (pure: seeded by the match id)."""
    return zlib.crc32(str(match_id).encode("utf-8")) & 1


def restart_active(state: MatchState) -> bool:
    return state.restart_kind is not None


def _evt(state: MatchState, **ev) -> None:
    state.events.append(ev)


def _countdown(state: MatchState, mode: int, value: float) -> None:
    _evt(state, type="countdown", mode=int(mode), value=float(value))


def _stop_players(state: MatchState) -> None:
    for p in state.players:
        p.vx = p.vy = p.speed = 0.0
        p.is_sprinting = False
        p.move_target = None
        p.follow_target = None


def _decelerate(state: MatchState, dt: float) -> None:
    """Players shed RESTART_DECEL_PER_FRAME u/s per frame to a stop (nobody is
    teleported); direction is kept."""
    for p in state.players:
        sp = math.hypot(p.vx, p.vy)
        if sp <= 0.0:
            continue
        new = max(0.0, sp - c.RESTART_DECEL_PER_FRAME)
        k = new / sp
        p.vx *= k
        p.vy *= k
        p.speed = new
        p.x += p.vx * dt
        p.y += p.vy * dt
        p.is_sprinting = False
        p.move_target = None
        p.follow_target = None


def place_kicker(state: MatchState, team: int) -> None:
    """Put the ball at `team`'s idx-4 kicker: (0, -0.5) home / (0, +0.5) away."""
    home = team == c.HOME_TEAM_ID
    sign = -1.0 if home else 1.0
    for i, p in enumerate(state.players):
        if p.team_id == team and p.idx == c.KICKER_IDX:
            p.x, p.y = 0.0, sign * c.KICKER_SPOT_Y
            p.vx = p.vy = p.speed = 0.0
            b = state.ball
            b.x = -sign * c.KICKER_BALL_DX
            b.y = sign * c.KICKER_BALL_DY
            b.vx = b.vy = 0.0
            b.h, b.vh = c.BALL_FLOOR_H, 0.0
            b.possessor = i
            b.last_toucher = i
            b.is_free = False
            return


def begin_restart(state: MatchState, conceding_team: int, final: bool = False) -> None:
    """Start the post-goal sequence. The goal frame is frame 0."""
    state.restart_kind = "goal"
    state.restart_frame = 0
    state.restart_team = conceding_team
    state.restart_final = final
    state.play_mode = GOAL
    state.mode_team_id = conceding_team
    in_last30 = state.wire_phase == c.WIRE_PHASE_LAST_30
    state.wire_phase = c.WIRE_PHASE_LAST_30 if in_last30 else 7
    state.countdown = c.LAST_30_COUNTDOWN if in_last30 else 0.0
    for p in state.players:        # intents end with the goal; velocity decays
        p.move_target = p.follow_target = None
        p.is_sprinting = False
    b = state.ball
    b.possessor = None
    b.is_free = True
    b.vx = b.vy = 0.0
    b.h, b.vh = c.BALL_FLOOR_H, 0.0
    b.x = math.copysign(c.GOAL_NET_X, b.x if b.x else 1.0)   # rests in the net
    _evt(state, type="goal", team=state.goals[-1]["team_id"] if state.goals else 0,
         home=state.score_home, away=state.score_away)


def begin_golden_intro(state: MatchState) -> None:
    """Regulation ended level: phase 10 for ~3.9 s, then golden-goal play."""
    state.restart_kind = "golden_intro"
    state.restart_frame = 0
    state.wire_phase = 10
    state.countdown = 0.0
    state.play_mode = OPEN_PLAY
    _stop_players(state)
    _countdown(state, 10, 0.0)


def begin_fulltime(state: MatchState, frame: int = 0) -> None:
    """Full time: final clock, summary frame, COUNTDOWN [11,10.0], phase 11."""
    state.restart_kind = "fulltime"
    state.restart_frame = frame
    state.wire_phase = 11
    state.countdown = c.FULLTIME_COUNTDOWN_S
    state.play_mode = GOAL
    _stop_players(state)
    _evt(state, type="summary", match_id=state.match_id,
         home=state.score_home, away=state.score_away,
         goals=[[g["team_id"], g.get("agent_id", ""), g["game_time"]] for g in state.goals])
    _countdown(state, 11, c.FULLTIME_COUNTDOWN_S)


def arm_kickoff(state: MatchState) -> None:
    """The player holding the ball at go-live takes the kick-off: he waits
    KICKOFF_WAIT_FRAMES then passes backward (physics._kickoff_pass)."""
    b = state.ball
    if b.possessor is not None and 0 <= b.possessor < len(state.players):
        state.kickoff_kicker = b.possessor
        state.kickoff_team = state.players[b.possessor].team_id
        state.kickoff_age = 0
        k = state.players[b.possessor]
        side = 1.0 if k.y <= 0.0 else -1.0
        mates = [q for q in state.team_players(k.team_id) if q.idx in (1, 2) and q is not k]
        recv = max(mates, key=lambda q: q.y * side, default=None)
        state.kickoff_recv = state.players.index(recv) if recv is not None else -1
        state.kickoff_wait = (c.KICKOFF_WAIT_FRAMES_HOME
                              if state.players[b.possessor].team_id == c.HOME_TEAM_ID
                              else c.KICKOFF_WAIT_FRAMES)
    else:
        state.kickoff_kicker, state.kickoff_wait = None, 0
def _go_live(state: MatchState) -> None:
    arm_kickoff(state)
    state.restart_kind = None
    state.restart_frame = 0
    state.wire_phase = 7
    state.countdown = 0.0
    state.play_mode = OPEN_PLAY
    _countdown(state, 7, 0.0)


def advance_restart(state: MatchState, dt: float = c.SUBSTEP_DT_S) -> None:
    """One 50 Hz frame of the restart / interlude machine. The match clock is
    NOT advanced. Called by physics.substep while `restart_active`."""
    from . import goals
    state.restart_frame += 1
    f = state.restart_frame
    kind = state.restart_kind
    if kind == "goal":
        if f < c.RESTART_PREKICK_FRAME:
            if f < c.RESTART_RESET_FRAME:
                _decelerate(state, dt)
            elif f == c.RESTART_RESET_FRAME:
                goals.reset_after_goal(state, state.restart_team)
            return
        if f == c.RESTART_PREKICK_FRAME:
            if state.restart_final:
                begin_fulltime(state, frame=1)
                return
            place_kicker(state, state.restart_team)
            state.wire_phase = 5
            state.countdown = 3.0
            state.play_mode = KICK_OFF
            _evt(state, type="go_live", value=state.restart_team + 1)
            _countdown(state, 5, 3.0)
            return
        g = f - c.RESTART_PREKICK_FRAME
        if g >= c.RESTART_PREKICK_FRAMES:
            _go_live(state)
    elif kind == "golden_intro":
        if f >= c.GOLDEN_INTRO_FRAMES + 1:
            _go_live(state)
            state.events.pop()          # phase 10 -> 7 carries no [7,0] marker
    elif kind == "fulltime":
        if f >= c.FULLTIME_FRAMES:
            state.restart_kind = None
            state.match_over = True


def run_restart(state: MatchState, on_frame=None, max_frames: int = 5000) -> int:
    """Drive the active restart/interlude to completion (reusable helper for
    tests and offline tools). Returns the number of frames run."""
    from . import physics
    n = 0
    while restart_active(state) and n < max_frames:
        physics.substep(state)
        n += 1
        if on_frame is not None:
            on_frame(state)
    return n
