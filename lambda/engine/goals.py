"""Task 3.6 — goal detection, scoring, and the post-goal reset (incl. stamina).

A goal is scored when the ball crosses a goal line (x = ±PITCH_X) within the
goal mouth (|y| ≤ GOAL_MOUTH_Y and h ≤ GOAL_MAX_H):

  * ball at x ≥ +PITCH_X, |y| ≤ mouth  -> HOME scores (HOME attacks +x)
  * ball at x ≤ -PITCH_X, |y| ≤ mouth  -> AWAY scores (AWAY attacks -x)

On a goal (Req 4.6):
  1. increment the scoring team's score
  2. record the goal event (time, scorer team, current possessor if any)
  3. **fully restore stamina for all 10 players** to STAMINA_MAX 
  4. start the restart state machine (lifecycle.begin_restart): ~104 dead frames
     (players decelerate, clock frozen), teleport to formation, +555 phase-5
     countdown with the ball at the CONCEDING team's kicker, then back to
     OPEN_PLAY. Nothing is reset synchronously.

`check_and_apply_goal` is safe to call every physics sub-step: it returns the
goal event dict when a goal just happened, else None. It is idempotent w.r.t. a
single crossing because the reset moves the ball back to centre.
"""

from __future__ import annotations

from typing import Optional

from . import constants as c
from . import formations as F
from . import lifecycle
from .state import MatchState, KICK_OFF, GOAL


def is_goal(x: float, y: float, h: float = 0.0) -> Optional[int]:
    """Return the scoring team id if (x, y, h) is a goal, else None."""
    if abs(y) > c.GOAL_MOUTH_Y or h > c.GOAL_MAX_H:
        return None
    if x >= c.PITCH_X:
        return c.HOME_TEAM_ID       # crossed the +x line -> HOME scored
    if x <= -c.PITCH_X:
        return c.AWAY_TEAM_ID       # crossed the -x line -> AWAY scored
    return None


def restore_all_stamina(state: MatchState) -> None:
    """Fully restore every player's stamina (called on a goal)."""
    for p in state.players:
        p.stamina = c.STAMINA_MAX


def reset_after_goal(state: MatchState, conceding_team: int) -> None:
    """The +104 frame reset: players to formation, stamina restored, ball to the
    home p4 foot (the default kickoff spot). Does NOT touch
    play_mode: the restart state machine owns the mode."""
    F.reset_to_formation(state.players, state.home_formation, state.away_formation)
    restore_all_stamina(state)
    b = state.ball
    b.x, b.y = c.HOME_KICKOFF_BALL
    b.vx = b.vy = 0.0
    b.h, b.vh = c.BALL_FLOOR_H, 0.0
    b.possessor = None
    b.is_free = True


def check_and_apply_goal(state: MatchState) -> Optional[dict]:
    """If the ball is currently in a goal, score it, start the restart, and return the event."""
    scorer = is_goal(state.ball.x, state.ball.y, state.ball.h)
    if scorer is None:
        return None

    if scorer == c.HOME_TEAM_ID:
        state.score_home += 1
        conceding = c.AWAY_TEAM_ID
    else:
        state.score_away += 1
        conceding = c.HOME_TEAM_ID

    event = {
        "team_id": scorer,
        "team_code": "home" if scorer == c.HOME_TEAM_ID else "away",
        "game_time": round(state.game_time, 3),
        "tick": state.tick,
        "score": {"home": state.score_home, "away": state.score_away},
    }
    state.goals.append(event)

    lt = state.ball.possessor if state.ball.possessor is not None else state.ball.last_toucher
    if lt is not None and 0 <= lt < len(state.players) and state.players[lt].team_id == scorer:
        event["agent_id"] = state.players[lt].agent_id
    lifecycle.begin_restart(state, conceding_team=conceding,
                            final=(state.phase == "golden_goal"))
    return event
