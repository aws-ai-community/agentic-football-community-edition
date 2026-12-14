"""Task 3.8 - wire the engine tick loop to per-agent AgentCore calls.

The coach tick runs on a fixed 2.0 s grid with NO round barrier.
Each grid tick (`run_tick`) the engine:
  1. harvests replies that landed since the last tick,
  2. calls every agent that is NOT busy (its previous reply has landed and the
     tick it earned has come round). A busy agent skips the tick; only its own
     player falls back to the default AI, nobody else is delayed,
  3. waits up to `timeout` (LIVE_DECISION_TIMEOUT_S when live) for the calls
     made this tick, then harvests what has landed. Calls still outstanding stay
     in flight (they are NOT cancelled) and are harvested on a later tick,
  4. parses each landed reply (Task 3.2). A fresh valid command supersedes the
     player's active command; an ERROR / empty / unparseable reply means **hold
     the last command** (Req 4.4, 5.5),
  5. applies each player's currently-active command to the world (Task 3.5),
  6. records the raw replies and accumulates **per-team command tallies**
     (counts by commandType) for the match record / narration (Task 7.2 / 10.3),
  7. decays the active-command state (one-shots expire; maintained decrement).

An agent is busy until its reply has landed; see `next_tick_after`.

`make_decide_fn(...)` returns a `decide_fn(state, tick)` suitable for
`match.run_match`, plus the shared `TickContext` holding the CommandState, the
running tallies, the in-flight calls and the per-tick raw-reply log. A slow or
broken agent never aborts the match: its player simply holds and play continues.
The AgentCore transport is injectable (`invoke_fn`) so a full match can be
integration-tested with stub agents and no network / boto3.
"""
from __future__ import annotations

import logging
import math
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait as futures_wait
from dataclasses import dataclass, field
from typing import Callable, Optional

from . import constants as c
from . import agent_payload
from . import actions
from .commands import parse_commands, CommandState, Command
from .agentcore_client import invoke_players, invoke_one, PlayerResult, OK, TIMEOUT, ERROR
from .state import MatchState


log = logging.getLogger(__name__)
# Warn once per team when this many ok non-empty replies all parsed to zero commands.
ZERO_CMD_WARN_MIN_OK = 10
# runtime_arns maps (team_id, player_idx) -> AgentCore runtime ARN.
RuntimeArnMap = dict


@dataclass
class TickContext:
    """Mutable per-match state shared across decision ticks."""
    cmd_state: CommandState = field(default_factory=CommandState)
    # per-team commandType -> count
    tallies: dict = field(default_factory=lambda: {c.HOME_TEAM_ID: {}, c.AWAY_TEAM_ID: {}})
    # per-tick raw agent replies (for the match record / debugging)
    raw_replies: list = field(default_factory=list)
    # rolling counters
    invocations: int = 0
    timeouts: int = 0
    errors: int = 0
    holds: int = 0
    late_applied: int = 0            # replies applied on a later tick than they were requested
    busy_skips: int = 0              # agent-ticks skipped because the agent was still busy
    # per-team ok non-empty replies, and how many of those parsed to zero commands
    ok_replies: dict = field(default_factory=lambda: {c.HOME_TEAM_ID: 0, c.AWAY_TEAM_ID: 0})
    zero_cmd_replies: dict = field(default_factory=lambda: {c.HOME_TEAM_ID: 0, c.AWAY_TEAM_ID: 0})
    zero_cmd_warned: set = field(default_factory=set)
    # --- independent per-agent scheduling ---
    tick_s: float = c.DECISION_TICK_S            # grid step (injectable for fast tests)
    landing_margin_s: float = c.LANDING_MARGIN_S
    reply_cap_s: float = c.AGENT_REPLY_CAP_S
    grid_index: int = 0                          # number of run_tick calls so far
    # (team_id, player_idx) -> in-flight call
    outstanding: dict = field(default_factory=dict)
    # (team_id, player_idx) -> first grid index at which the agent may be called again
    ready_at: dict = field(default_factory=dict)
    _pool: Optional[ThreadPoolExecutor] = field(default=None, repr=False)

    def pool(self) -> ThreadPoolExecutor:
        if self._pool is None:
            self._pool = ThreadPoolExecutor(max_workers=4 * c.PLAYERS_PER_TEAM,
                                            thread_name_prefix="agent-call")
        return self._pool

    def close(self) -> None:
        """Release the worker pool without waiting for in-flight calls."""
        if self._pool is not None:
            self._pool.shutdown(wait=False)
            self._pool = None

    def next_tick_after(self, launch_index: int, latency_s: float) -> int:
        """First grid index an agent may be called again after a reply of
        `latency_s` for a call made at `launch_index`."""
        n = max(1, math.ceil((latency_s + self.landing_margin_s) / self.tick_s - 1e-9))
        return launch_index + n

    def tally(self, team_id: int, command_type: str) -> None:
        t = self.tallies.setdefault(team_id, {})
        t[command_type] = t.get(command_type, 0) + 1


def _calls_for_tick(state: MatchState, runtime_arns: RuntimeArnMap,
                    session_prefix: str) -> list[dict]:
    """Build the 10 invoke calls (one per player) for this tick."""
    calls = []
    for p in state.players:
        arn = runtime_arns.get((p.team_id, p.idx))
        if arn is None:
            continue                       # unmapped player: no agent -> will hold
        calls.append({
            "player_id": p.idx,
            "team_id": p.team_id,
            "runtime_arn": arn,
            "payload": agent_payload.build_payload(state, p.team_id, p.idx),
            "session_id": f"{session_prefix}-{p.team_id}-{p.idx}",
        })
    return calls


def _result_key(calls: list[dict], result: PlayerResult, order_idx: int) -> tuple[int, int]:
    """Map a PlayerResult back to (team_id, player_idx) using call order."""
    call = calls[order_idx]
    return (int(call["team_id"]), int(call["player_id"]))


@dataclass
class _InFlight:
    future: Future
    launch_index: int
    t0: float                        # time.monotonic() at launch
    window_timed_out: bool = False   # already counted as a tick-window timeout
def run_tick(state: MatchState, ctx: TickContext, runtime_arns: RuntimeArnMap,
             invoke_fn=None, timeout: float = c.DECISION_TIMEOUT_S,
             session_prefix: str = "match") -> dict:
    """Run one fixed-grid coach tick: harvest, call idle agents, wait, apply.

    `timeout` is how long this tick waits for the calls it just made (live: LIVE_DECISION_TIMEOUT_S). A call that has not landed by then is NOT cancelled:
    the agent is busy until it lands.
    Returns a per-tick diagnostic dict (also appended to ctx.raw_replies).
    Applies each player's active command to `state`; physics/goal advance is
    done by the caller (match.run_match) after this returns.
    """
    grid = ctx.grid_index
    ctx.grid_index += 1
    tick_raw = {"tick": state.tick, "grid_index": grid, "players": []}
    counts = {"launched": 0, "busy": 0, "late": 0}
    keys_in_order = [(p.team_id, p.idx) for p in state.players]

    def _harvest(key: tuple, fl: _InFlight, res: PlayerResult) -> None:
        """Apply one landed reply. `fl.launch_index < grid` means it is late."""
        team_id, pid = key
        late = fl.launch_index < grid
        ctx.ready_at[key] = ctx.next_tick_after(fl.launch_index, res.latency_ms / 1000.0)
        held = False
        parsed: list[Command] = []
        if res.outcome == OK and res.text.strip():
            parsed = parse_commands(res.text, controlled_player_id=pid)
        if res.outcome == OK and res.text.strip():
            ctx.ok_replies[team_id] = ctx.ok_replies.get(team_id, 0) + 1
            if not parsed:
                ctx.zero_cmd_replies[team_id] = ctx.zero_cmd_replies.get(team_id, 0) + 1
            n_ok, n_zero = ctx.ok_replies[team_id], ctx.zero_cmd_replies[team_id]
            if (n_ok >= ZERO_CMD_WARN_MIN_OK and n_zero == n_ok
                    and team_id not in ctx.zero_cmd_warned):
                ctx.zero_cmd_warned.add(team_id)
                log.warning("team %s: %d ok replies with text, all parsed to zero commands "
                            "(wrong shape? last reply: %.120r)", team_id, n_ok, res.text)
        if res.outcome != OK:
            if res.outcome == TIMEOUT:
                ctx.timeouts += 1
            else:
                ctx.errors += 1
        if parsed:
            # a fresh valid command supersedes; apply each (RESET/CLEAR handled inside)
            for cmd in parsed:
                ctx.cmd_state.apply_new(team_id, cmd)
        else:
            held = True                    # error/empty/unparseable -> hold
            ctx.holds += 1
        if late:
            ctx.late_applied += 1
            counts["late"] += 1
        tick_raw["players"].append({
            "team_id": team_id, "player_id": pid,
            "outcome": res.outcome, "held": held, "late": late,
            "launch_grid_index": fl.launch_index,
            "text": res.text, "latency_ms": res.latency_ms,
            "error": res.error, "n_commands": len(parsed),
        })

    def _harvest_landed() -> None:
        for key in keys_in_order:
            fl = ctx.outstanding.get(key)
            if fl is not None and fl.future.done():
                del ctx.outstanding[key]
                _harvest(key, fl, fl.future.result())

    # 1. replies that landed since the last tick
    _harvest_landed()
    # abandon calls past the hard cap (never normal)
    now = time.monotonic()
    for key in keys_in_order:
        fl = ctx.outstanding.get(key)
        if fl is not None and now - fl.t0 > ctx.reply_cap_s:
            del ctx.outstanding[key]
            res = PlayerResult(player_id=key[1], outcome=TIMEOUT,
                               latency_ms=int(ctx.reply_cap_s * 1000),
                               error=f"agent did not respond within {ctx.reply_cap_s}s")
            _harvest(key, fl, res)
    # 2. call every agent that is free and whose earned tick has come round
    all_calls = {(cl["team_id"], cl["player_id"]): cl
                 for cl in _calls_for_tick(state, runtime_arns, session_prefix)}
    launched: set = set()
    for key in keys_in_order:
        call = all_calls.get(key)
        if call is None:
            continue                       # unmapped player: no agent -> will hold
        if key in ctx.outstanding or ctx.ready_at.get(key, 0) > grid:
            ctx.busy_skips += 1
            counts["busy"] += 1
            tick_raw["players"].append({
                "team_id": key[0], "player_id": key[1], "outcome": "busy",
                "held": True, "late": False, "text": "", "latency_ms": 0,
                "error": None, "n_commands": 0,
            })
            ctx.holds += 1
            continue
        fut = ctx.pool().submit(invoke_one, call, invoke_fn)
        ctx.outstanding[key] = _InFlight(future=fut, launch_index=grid, t0=time.monotonic())
        launched.add(key)
        ctx.invocations += 1
    counts["launched"] = len(launched)
    # 3. wait (at most `timeout`) for this tick's calls, then harvest whatever landed.
    if launched:
        futures_wait([ctx.outstanding[k].future for k in launched], timeout=timeout)
    _harvest_landed()
    for key in keys_in_order:
        fl = ctx.outstanding.get(key)
        if fl is not None and key in launched and not fl.window_timed_out:
            # still in flight past this tick's window: busy; its reply lands later
            fl.window_timed_out = True
            ctx.timeouts += 1
            ctx.holds += 1
            tick_raw["players"].append({
                "team_id": key[0], "player_id": key[1], "outcome": TIMEOUT,
                "held": True, "late": False, "text": "",
                "latency_ms": int(timeout * 1000),
                "error": f"no reply within {timeout}s (still in flight)", "n_commands": 0,
            })
    # Apply whatever command is active for each player (fresh or held) + tally it.
    #
    # The LLM command is a MOMENTARY override re-evaluated each 2s decision tick
    # : a positional command (MOVE_TO/PRESS/MARK/...)
    # sets movement intent for this tick; a no-op (SHOOT without the ball) or a
    # one-shot ball-launch (SHOOT/PASS that fired) leaves no standing movement
    # intent, so the deterministic Layer-2 positional AI drives the player again.
    #
    # So we CLEAR each player's movement intent at the tick boundary BEFORE
    # applying the active command. Without this, a stale target from a previous
    # tick's MOVE_TO would persist and silently block Layer 2 when a later SHOOT
    # is a no-op, making a mixed-command player walk to an old target forever
    # instead of reverting to autonomous behaviour. A busy agent's player is
    # handled the same way: with no fresh command its intent stays cleared and
    # only that player runs the default AI.
    for p in state.players:
        active = ctx.cmd_state.get_active(p.team_id, p.idx)
        p.move_target = None
        p.follow_target = None
        p.mark_target = None
        p.follow_distance = None
        p.press_active = False
        p.move_arrive = False
        p.pending = None             # an unfired SHOOT/PASS dies with its coach window
        p.is_sprinting = False
        if active is not None:
            actions.apply_command(state, p.team_id, active)
            ctx.tally(p.team_id, active.command_type)
    ctx.cmd_state.end_of_tick_decay()
    ctx.raw_replies.append(tick_raw)
    return {
        "tick": state.tick,
        "invoked": counts["launched"],
        "busy": counts["busy"],
        "late_applied": counts["late"],
        "held": sum(1 for pr in tick_raw["players"] if pr["held"]),
        "timeouts": sum(1 for pr in tick_raw["players"] if pr["outcome"] == TIMEOUT),
        "errors": sum(1 for pr in tick_raw["players"] if pr["outcome"] == ERROR),
    }
def make_decide_fn(runtime_arns: RuntimeArnMap, invoke_fn=None,
                   timeout: float = c.DECISION_TIMEOUT_S,
                   session_prefix: str = "match") -> tuple[Callable, TickContext]:
    """Build a decide_fn(state, tick) for match.run_match + its TickContext.

    Usage:
        decide, ctx = make_decide_fn(runtime_arns, invoke_fn=...)
        rec = match.run_match(state, decide_fn=decide)
        rec["command_tallies"] = ctx.tallies
    """
    ctx = TickContext()

    def decide(state: MatchState, tick: int) -> dict:
        return run_tick(state, ctx, runtime_arns, invoke_fn=invoke_fn,
                        timeout=timeout, session_prefix=session_prefix)

    return decide, ctx


def session_id_for(session_prefix: str, team_id: int, player_idx: int) -> str:
    """The per-player AgentCore session id used every tick (see _calls_for_tick).

    Exposed so the pre-kickoff warm-up can hit the SAME session a player's real
    ticks will use — AgentCore keeps per-session warmth, so warming this exact id
    during the intro means the first in-play tick answers in ~0.8s instead of the
    ~4s cold start that otherwise gets clipped by the decision timeout."""
    return f"{session_prefix}-{team_id}-{player_idx}"


def prewarm_sessions(state: MatchState, runtime_arns: RuntimeArnMap,
                     session_prefix: str, invoke_fn=None,
                     timeout: float = 20.0, wave_size: int = 5,
                     log=lambda _m: None) -> int:
    """Fire ONE invoke per mapped player to warm its AgentCore session before
    kickoff. Uses the per-tick session id + a tick payload so the warm
    session is reused by the match.

    Runs in WAVES (default 5 at a time) rather than all at once: a cold-start
    invoke takes ~4-6s, and firing all 10 (or 20 across two matches) together
    saturates the task so the collective deadline drops half of them. Smaller waves keep
    each batch's concurrency low enough that
    every call gets its full `timeout`, so all sessions warm during the ~30s
    intro. Best-effort: errors/timeouts are swallowed (a cold agent just pays its
    first-tick cost). Returns the count warmed OK. Safe on a background thread.
    """
    calls = _calls_for_tick(state, runtime_arns, session_prefix)
    if not calls:
        return 0
    ok = tmo = err = 0
    for start in range(0, len(calls), max(1, wave_size)):
        wave = calls[start:start + max(1, wave_size)]
        results = invoke_players(wave, timeout=timeout, invoke_fn=invoke_fn)
        ok += sum(1 for r in results if r.outcome == OK)
        tmo += sum(1 for r in results if r.outcome == TIMEOUT)
        err += sum(1 for r in results if r.outcome == ERROR)
    log(f"prewarm: {ok}/{len(calls)} agent sessions warm ({tmo} timeout, {err} error)")
    return ok
