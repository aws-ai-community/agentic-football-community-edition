"""Hub auto-shutdown policy (pure logic, injectable clock).

The hub is a standalone ECS RunTask (no service), so exiting the process stops
the task and ECS does not restart it. The policy decides WHEN to exit:

* startup: the hub started but no match was ever joined within `startup_s`.
* post_match_grace: no match is in play and the last match activity (a match
  finishing, or a join that starts/resumes an in-play match) was at least
  `grace_s` ago. Viewers connected to a FINISHED match do not keep the hub
  alive (an idle browser tab used to hold it open forever).
* drain (max lifetime): once the hub is `max_life_s` old it is DRAINING. It
  refuses new matches (so the launcher starts a fresh hub) but never ends a
  match in play. When nothing is in play it exits at once, with no grace wait.
* stuck_match: the only way a match in play is ended. A match in play for
  `max_match_s` is clearly stuck; the hub exits.

A viewer dropping mid-match never stops a running match.
`idle_s` (IDLE_TIMEOUT_S) is kept for configuration compatibility; the exit
after the last match is governed by `grace_s`.
"""
from __future__ import annotations

import itertools
import threading
import time
from typing import Callable, Optional

class HubLifecycle:
    def __init__(self, idle_s: float, startup_s: float,
                 grace_s: float = 600.0, max_life_s: float = 3600.0,
                 max_match_s: float = 1200.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.idle_s = idle_s
        self.startup_s = startup_s
        self.grace_s = grace_s
        self.max_life_s = max_life_s
        self.max_match_s = max_match_s
        self._clock = clock
        self._lock = threading.Lock()
        self._started_at = clock()
        self._last_activity = self._started_at
        self._joined = False
        self._running: dict = {}      # match key -> start time (in play)
        self._anon = itertools.count()
        self._viewers = 0

    def _touch(self) -> None:
        self._last_activity = self._clock()

    def match_started(self, match_id: Optional[str] = None) -> None:
        with self._lock:
            key = match_id if match_id is not None else f"anon-{next(self._anon)}"
            self._joined = True
            self._running[key] = self._clock()
            self._touch()

    def match_finished(self, match_id: Optional[str] = None) -> None:
        with self._lock:
            if match_id is not None:
                self._running.pop(match_id, None)
            elif self._running:
                self._running.pop(next(iter(self._running)))
            self._touch()

    def viewer_connected(self, in_play: bool = True) -> None:
        """A viewer joined a match. Joining an in-play match is activity and
        resets the grace window; joining a finished match is not."""
        with self._lock:
            self._viewers += 1
            if in_play:
                self._touch()

    def viewer_disconnected(self) -> None:
        with self._lock:
            if self._viewers > 0:
                self._viewers -= 1

    def draining(self) -> bool:
        """True once the hub reached its max lifetime: no new matches."""
        with self._lock:
            return self._clock() - self._started_at >= self.max_life_s

    def snapshot(self) -> dict:
        """State for the status row the external reaper reads."""
        with self._lock:
            now = self._clock()
            return {
                "in_play": len(self._running),
                "viewers": self._viewers,
                "idle_for_s": 0.0 if self._running else now - self._last_activity,
                "oldest_in_play_s": (now - min(self._running.values())) if self._running else 0.0,
                "draining": now - self._started_at >= self.max_life_s,
            }

    def exit_reason(self) -> Optional[str]:
        """'stuck_match' / 'max_lifetime' / 'startup' / 'post_match_grace' when
        the hub should exit now, else None."""
        with self._lock:
            now = self._clock()
            if self._running:
                if now - min(self._running.values()) >= self.max_match_s:
                    return "stuck_match"
                return None
            if now - self._started_at >= self.max_life_s:
                return "max_lifetime"
            if not self._joined:
                return "startup" if now - self._started_at >= self.startup_s else None
            return "post_match_grace" if now - self._last_activity >= self.grace_s else None
