"""Task 3.7 — match timing, ~50 Hz snapshots, and the decision-tick match record.

Timeline (Req 4.5 / 4.9):
  * REGULATION: game_time 0 → MATCH_SECONDS (120s), one agent decision every
    DECISION_TICK_S (2s) → 60 decision ticks of 100 physics sub-steps each.
  * GOLDEN GOAL: if the score is level at 120s, play continues into sudden death
    up to MATCH_MAX_SECONDS (150s). The match ends **the instant** the next goal
    is scored (that team wins); if none is scored by 150s it's a DRAW.
  * A non-level score at 120s ends the match immediately at full time.

This module owns the clock and the record; it does NOT talk to agents. The
per-tick decision logic is injected as `decide_fn(state, tick)` so Task 3.8 can
wire in `invoke_players`; tests pass a stub. Goals are detected every sub-step
(goals.check_and_apply_goal) so a shot mid-tick is caught immediately and, in
golden goal, ends the match at the right moment.

Outputs:
  * ~50 Hz **snapshots** (one per physics sub-step): a compact render frame.
  * a **decision-tick match record**: metadata + final result + status + the
    ordered goal events + a per-decision-tick summary. Command tallies and the
    frame stream are attached by Task 3.8 / 7.2.
"""

from __future__ import annotations

from typing import Callable, Optional

from . import constants as c
from . import physics
from . import goals
from . import lifecycle
from .state import MatchState, OPEN_PLAY


# A decision function applies this tick's commands to the state. Returns
# anything (ignored here); Task 3.8 returns per-tick agent diagnostics.
DecideFn = Callable[[MatchState, int], object]


def snapshot(state: MatchState) -> dict:
    """One ~50 Hz render frame (compact; positions on the ±7/±3.5 frame)."""
    snap = {
        "t": round(state.game_time, 3),
        "substep": state.substep,
        "tick": state.tick,
        "playMode": state.play_mode,
        "phase": state.phase,
        "score": {"home": state.score_home, "away": state.score_away},
        "ball": {"x": round(state.ball.x, 4), "y": round(state.ball.y, 4),
                 "vx": round(state.ball.vx, 4), "vy": round(state.ball.vy, 4),
                 "h": round(state.ball.h, 4), "vh": round(state.ball.vh, 4),
                 "possessor": state.ball.possessor},
        "players": [
            {"team": p.team_id, "idx": p.idx,
             "x": round(p.x, 4), "y": round(p.y, 4),
             "vx": round(p.vx, 4), "vy": round(p.vy, 4),
             "orientation": round(p.orientation, 2),
             # action = the renderer's behaviour/animation string (Layer-2
             # output, e.g. ChaseBall/CoverZone/AdvanceToGoalWithBall). Picks the
             # right gesture in the Unity build.
             "action": p.last_action,
             "stamina": round(p.stamina, 4),
             "sprinting": bool(p.is_sprinting),
             "sliding": p.slide_frames > 0,
             "pose": p.post_kind if p.post_frames > 0 else ("dive" if p.dive_frames > 0 else None),
             "tackle_phase": p.tackle_age if p.tackle_frames > 0 else None,
             "start_pose": p.start_pose,
             "strike_phase": ({"kind": p.strike_kind, "age": p.strike_age,
                               "released": p.strike_rel >= 0}
                              if p.strike_kind and (p.strike_kind == "gk"
                                                    or p.strike_age >= c.STRIKE_POSE_DELAY) else None),
             "ball_age": p.ball_age}
            for p in state.players
        ],
        # Wire choreography (restart / intro / full time): the wire `phase` and
        # `countdown` fields. `substep` (above) is the 50 Hz pacing clock since
        # game_time freezes during the dead window.
        "wire_phase": state.wire_phase,
        "countdown": round(state.countdown, 3),
    }
    if state.events:
        snap["events"] = list(state.events)
        state.events.clear()
    return snap


def _regulation_over(state: MatchState) -> bool:
    return state.game_time >= c.MATCH_SECONDS - 1e-9


def _absolute_over(state: MatchState) -> bool:
    return state.game_time >= c.MATCH_MAX_SECONDS - 1e-9


def _level(state: MatchState) -> bool:
    return state.score_home == state.score_away


def result_status(state: MatchState) -> dict:
    """Final result block + winner code."""
    if state.score_home > state.score_away:
        winner = "home"
    elif state.score_away > state.score_home:
        winner = "away"
    else:
        winner = "draw"
    return {
        "result": {"home_score": state.score_home, "away_score": state.score_away},
        "winner": winner,
    }


def run_match(state: MatchState,
              decide_fn: Optional[DecideFn] = None,
              collect_snapshots: bool = True,
              on_snapshot: Optional[Callable[[dict], None]] = None) -> dict:
    """Run a full match from kickoff to the final whistle; return the record.

    Assumes `state` is already at kickoff (players placed, game_time=0). Task
    3.7a handles the pre-kickoff/countdown/go-live phase before this is called.

    `decide_fn(state, tick)` is invoked once at the start of each decision tick
    to apply commands. If None, players simply act on whatever intent they hold
    (useful for physics-only timing tests).
    """
    snapshots: list[dict] = []
    tick_summaries: list[dict] = []
    if state.phase == "pre_kickoff":
        state.phase = "live"
    if state.play_mode not in (OPEN_PLAY,):
        # kickoff resolves to open play once the match is live
        state.play_mode = OPEN_PLAY
    if state.substep == 0 and state.restart_kind is None:
        # opening kickoff: the coin-toss winner's idx-4 kicker holds the ball
        if state.mode_team_id is None:
            state.mode_team_id = lifecycle.coin_toss(state.match_id)
        lifecycle.place_kicker(state, state.mode_team_id)

    def _limit() -> float:
        return c.MATCH_MAX_SECONDS if state.phase == "golden_goal" else c.MATCH_SECONDS

    def _after_substep(st: MatchState, i: int) -> None:
        if not lifecycle.restart_active(st):
            goals.check_and_apply_goal(st)
            if (not lifecycle.restart_active(st)
                    and st.game_time >= _limit() - 1e-9):
                st.halt_tick = True      # stop the tick exactly at the clock limit
        if collect_snapshots:
            snap = snapshot(st)
            snapshots.append(snap)
            if on_snapshot is not None:
                on_snapshot(snap)
        elif on_snapshot is not None:
            on_snapshot(snapshot(st))

    # Decision-tick loop. Guard on the absolute cap so golden goal can't overrun;
    # a restart already in progress always finishes first. A golden goal runs its
    # dead window then the full-time sequence (match_over) inside the tick loop.
    while ((not _absolute_over(state) or lifecycle.restart_active(state))
           and not state.match_over):
        state.halt_tick = False
        # Enter golden goal when regulation ends level.
        if (_regulation_over(state) and not lifecycle.restart_active(state)
                and state.phase != "golden_goal"):
            if _level(state):
                state.phase = "golden_goal"
                lifecycle.begin_golden_intro(state)
            else:
                break  # decisive at full time
        diag = decide_fn(state, state.tick) if decide_fn is not None else None
        # advance one decision tick (100 sub-steps), checking goals + snapshots
        physics.run_decision_tick(state, on_substep=_after_substep)
        tick_summaries.append({
            "tick": state.tick,
            "game_time": round(state.game_time, 3),
            "score": {"home": state.score_home, "away": state.score_away},
            "phase": state.phase,
            "diag": diag,
        })
        state.tick += 1
    if not state.match_over:
        # full time (decisive result, or golden-goal cap reached: a draw)
        lifecycle.begin_fulltime(state)
        while not state.match_over:
            physics.substep(state)
            _after_substep(state, 0)
    state.phase = "ended"
    record = {
        "status": "completed",
        "match_duration_seconds": c.MATCH_SECONDS,
        "golden_goal_seconds": c.GOLDEN_GOAL_SECONDS,
        "ended_game_time": round(state.game_time, 3),
        "went_to_golden_goal": any(t["phase"] == "golden_goal" for t in tick_summaries),
        **result_status(state),
        "goals": list(state.goals),
        "home_formation": state.home_formation,
        "away_formation": state.away_formation,
        "decision_ticks": tick_summaries,
        "snapshot_count": len(snapshots),
    }
    if collect_snapshots:
        record["snapshots"] = snapshots
    return record
