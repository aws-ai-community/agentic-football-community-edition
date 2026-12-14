"""Task 3.2 — agent command parsing + active-command state.

Each agent returns a JSON array of commands, each:
  {"commandType": str, "playerId": int 0-4, "parameters": {...}, "duration": int}

`duration` is accepted without error. See tick.py for how commands are applied.

Malformed / empty / unparseable agent output -> no valid command; the caller
holds the player's last command (Req 5.5). We never raise on bad input.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Optional

from . import constants as c


@dataclass
class Command:
    command_type: str
    player_id: int
    parameters: dict
    duration: int = 0

    @property
    def is_maintained(self) -> bool:
        return False


@dataclass
class ActiveCommand:
    """A maintained command with its remaining ticks."""
    command: Command
    remaining: float        # seconds left (starts = duration)


def parse_commands(raw: Any, controlled_player_id: Optional[int] = None) -> list[Command]:
    """Parse an agent's raw reply into a list of valid Command objects.

    Accepts a JSON string or an already-decoded list/dict. Filters to
    well-formed commands. Unknown command types are dropped. If
    `controlled_player_id` is given, commands for other players are dropped
    (an agent only controls its own player). A command with no `playerId`
    (the agent already knows which player it is) is attributed to `controlled_player_id`; without one it is dropped, as is
    any non-int or out-of-range explicit id. Never raises.
    """
    if raw is None:
        return []
    data = raw
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return []
        try:
            data = json.loads(s)
        except (ValueError, TypeError):
            return []
    # allow a single command object or a list
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return []

    out: list[Command] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        ct = item.get("commandType")
        if ct not in c.COMMAND_TYPES:
            continue
        pid = item.get("playerId")
        if pid is None and controlled_player_id is not None:
            pid = controlled_player_id
        if not isinstance(pid, int) or not (0 <= pid <= 4):
            continue
        if controlled_player_id is not None and pid != controlled_player_id:
            continue
        params = item.get("parameters")
        if not isinstance(params, dict):
            params = {}
        dur = item.get("duration", 0)
        if not isinstance(dur, int) or dur < 0:
            dur = 0
        out.append(Command(command_type=ct, player_id=pid,
                           parameters=params, duration=dur))
    return out


class CommandState:
    """Per-player active-command tracking across decision ticks.

    Key = (team_id, player_id). Holds the currently-active command (one-shot for
    this tick, or a maintained command with remaining ticks).
    """

    def __init__(self) -> None:
        self._active: dict[tuple[int, int], ActiveCommand] = {}

    def get_active(self, team_id: int, player_id: int) -> Optional[Command]:
        ac = self._active.get((team_id, player_id))
        return ac.command if ac else None

    def apply_new(self, team_id: int, cmd: Command) -> None:
        """A fresh command from the agent this tick supersedes any active one."""
        key = (team_id, cmd.player_id)
        if cmd.command_type == "RESET":
            # clears the WHOLE team's overrides
            for k in [k for k in self._active if k[0] == team_id]:
                del self._active[k]
            return
        if cmd.command_type == "CLEAR_OVERRIDE":
            self._active.pop(key, None)
            return
        if cmd.is_maintained:
            self._active[key] = ActiveCommand(command=cmd, remaining=float(cmd.duration))
        else:
            # one-shot: active for this tick only; not retained
            self._active[key] = ActiveCommand(command=cmd, remaining=0.0)

    def end_of_tick_decay(self) -> None:
        """Call once per decision tick AFTER applying/using commands.

        One-shots (remaining 0) expire; maintained commands lose one decision tick of seconds and expire
        when they hit 0 (return to default AI).
        """
        expired = []
        for key, ac in self._active.items():
            if ac.remaining <= 0:
                expired.append(key)          # one-shot consumed this tick
            else:
                ac.remaining -= c.DECISION_TICK_S
                if ac.remaining <= 0:
                    expired.append(key)      # maintained command just expired
        for key in expired:
            self._active.pop(key, None)

    def active_count(self) -> int:
        return len(self._active)
