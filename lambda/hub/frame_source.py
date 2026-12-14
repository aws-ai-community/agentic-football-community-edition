"""Task 8.2 — frame sources for the Game Hub: live buffer + S3 replay.

The hub streams a match's protocol body from one of two sources:

  * LiveFrameSource — an in-memory ordered buffer the Match Runner appends to
    while a match is running; the hub tails it (blocking for new frames until the
    match ends). Used for watching a live match.
  * ReplayFrameSource — the stored ~50 Hz snapshots + lifecycle for a completed
    match (loaded from S3 `matches/{id}/frames.json`); the hub replays them.

Both expose the same `iter_body()` → an iterable of protocol messages (built via
frame_encoder), so the hub handler doesn't care which it is. Pure/offline —
the S3 fetch is injected.
"""

from __future__ import annotations

import threading
import time
from typing import Callable, Iterable, Iterator, Optional

from . import frame_encoder as fe


SUBSTEP_DT_S = 0.02    # 50 Hz engine frame


class ReplayFrameSource:
    """Replay a completed match from its stored snapshots + lifecycle events."""

    def __init__(self, lifecycle_events: list, snapshots: list):
        self._body = fe.encode_match_stream(lifecycle_events, snapshots)

    @classmethod
    def from_stored(cls, stored: dict) -> "ReplayFrameSource":
        """Build from the stored frames doc {lifecycle:[...], snapshots:[...]}."""
        return cls(stored.get("lifecycle", []), stored.get("snapshots", []))

    def iter_body(self) -> Iterable[list]:
        return list(self._body)

    def iter_paced(self) -> Iterable[tuple]:
        """Yield (pace_t, frame). Replay has no wall-clock pacing → pace_t=None,
        so the hub falls back to its fixed per-frame fps delay."""
        return [(None, m) for m in self._body]

    def __len__(self) -> int:
        return len(self._body)


class LiveFrameSource:
    """A growing, thread-safe buffer of protocol frames for a running match.

    The Match Runner calls `push_snapshot` / `push_lifecycle` as the match
    advances and `close()` at the whistle. A hub connection calls `iter_body()`
    to tail the stream: it yields buffered frames, then blocks for new ones until
    the source is closed.
    """

    INTRO_SECONDS: float = 30.0

    def __init__(self) -> None:
        # each entry is (pace_t: float|None, frame: list)
        self._frames: list = []
        self._closed = False
        self._cond = threading.Condition()
        # Wall-clock offset (seconds) at which in-play (phase-7) snapshots begin —
        # i.e. the end of the intro on the pacing timeline. Set by push_intro.
        self._play_epoch: float = self.INTRO_SECONDS
        # wire tick counter: +1 per STATE frame only (events don't consume ticks)
        self._seq: int = 0
        self._spin = fe.BallSpin()   # per-match ball orientation integrator
        self._viewer_done = threading.Event()
        self._closed_at: Optional[float] = None
        # monotonic time of the first buffered frame = pace_t 0 on the wall clock
        self._t0: Optional[float] = None

    def push_intro(self, players: list, ball: Optional[dict] = None,
                   kickoff_team: Optional[int] = None) -> float:
        """Buffer the full scripted pre-kickoff choreography (lineup →
        presentations → coin toss → 3-2-1), paced in real time. `players` is the
        formation list held fixed for the intro. Returns the intro end time, and
        records it as the epoch for subsequent in-play snapshots so phase-7 play
        begins exactly when the intro ends."""
        last_t = 0.0
        for pace_t, frame in fe.intro_frames(players, ball, kickoff_team):
            self._append(pace_t, frame)
            if frame[0] == fe.p.STATE_HASH:
                self._seq += 1
            last_t = pace_t
        self._play_epoch = last_t
        return last_t

    def push_lifecycle(self, event: dict) -> None:
        """Legacy single-countdown intro path (used by tests / replay). Encodes a
        lifecycle event paced on the simple INTRO_SECONDS timeline."""
        frame = fe.encode_lifecycle_event(event)
        if frame is None:
            return
        etype = event.get("type")
        if etype == "countdown":
            remaining = float(event.get("countdown", 0.0))
            pace_t = max(0.0, self.INTRO_SECONDS - remaining)
        elif etype == "go_live":
            pace_t = self.INTRO_SECONDS
        else:
            pace_t = None
        self._append(pace_t, frame)

    def push_snapshot(self, snapshot: dict) -> None:
        """Encode + buffer an in-play world-state frame, paced at
        play_epoch + game_time so live play begins right when the intro ends and
        advances in real time (50 Hz) without fast-forwarding."""
        # Pace on the 50 Hz frame clock (`substep`), NOT game_time: game_time is
        # frozen through the goal dead window / restart countdown, which must
        # still play out in real time (falls back to t for legacy snapshots).
        if "substep" in snapshot:
            pace_t = self._play_epoch + int(snapshot["substep"]) * SUBSTEP_DT_S
        else:
            pace_t = self._play_epoch + float(snapshot.get("t", 0.0))
        for frame in fe.encode_snapshot_frames(snapshot, self._seq, self._spin):
            self._append(pace_t, frame)
        self._seq += 1

    def _append(self, pace_t: Optional[float], frame: list) -> None:
        with self._cond:
            if self._t0 is None:
                self._t0 = time.monotonic()
            self._frames.append((pace_t, frame))
            self._cond.notify_all()

    def close(self) -> None:
        with self._cond:
            if not self._closed:
                self._closed_at = time.monotonic()
            self._closed = True
            self._cond.notify_all()

    @property
    def closed(self) -> bool:
        return self._closed

    # A closed source is "finished" for rejoin purposes once a viewer drained it,
    # or once the playback timeline has certainly run out (the producer is paced
    # to the playback timeline, so the stream ends within ~2 s of close()).
    FINISHED_GRACE_S: float = 5.0

    def mark_viewer_done(self) -> None:
        """A viewer has been sent the final buffered frame."""
        self._viewer_done.set()

    def wait_viewer_done(self, timeout: Optional[float] = None) -> bool:
        """Block until a viewer drained the stream (True) or the timeout passed."""
        return self._viewer_done.wait(timeout)

    def is_finished(self) -> bool:
        if not self._closed:
            return False
        if self._viewer_done.is_set():
            return True
        return (self._closed_at is not None
                and time.monotonic() - self._closed_at >= self.FINISHED_GRACE_S)

    def final_frames(self) -> list:
        """The full-time screen for a rejoin of a finished match: the summary
        frame (if any) and the last STATE frame, in stream order."""
        with self._cond:
            frames = [f for _t, f in self._frames]
        last_state = next((i for i in range(len(frames) - 1, -1, -1)
                           if frames[i][0] == fe.p.STATE_HASH), None)
        summary = next((i for i in range(len(frames) - 1, -1, -1)
                        if frames[i][0] == fe.p.SUMMARY_HASH), None)
        keep = sorted(i for i in (summary, last_state) if i is not None)
        return [frames[i] for i in keep]

    def live_edge(self) -> Optional[float]:
        """The current 'live' position on the pace_t timeline, or None if
        nothing is buffered yet. A connecting viewer fast-forwards the backlog up
        to this, then paces forward in real time (join-at-live). It is the newest
        buffered pace_t, capped at the wall-clock time since the first frame: the
        whole intro is buffered at once (pace_t up to ~59 s), so without the cap a
        viewer joining during the intro had the entire intro flushed unpaced,
        then saw no STATE for seconds, stalled and reconnected."""
        with self._cond:
            newest = None
            for pace_t, _frame in reversed(self._frames):
                if pace_t is not None:
                    newest = pace_t
                    break
            if newest is None or self._t0 is None:
                return newest
            return min(newest, time.monotonic() - self._t0)
    def iter_body(self, timeout: Optional[float] = None) -> Iterator[list]:
        """Yield frames (unpaced) as they arrive; stop when closed + drained.

        Back-compat: yields just the frame. Use `iter_paced` for the (pace_t,
        frame) pairs the hub needs for wall-clock pacing."""
        for _pace_t, frame in self.iter_paced(timeout=timeout):
            yield frame

    def iter_paced(self, timeout: Optional[float] = None) -> Iterator[tuple]:
        """Yield (pace_t, frame) as they arrive; stop when closed + drained."""
        i = 0
        while True:
            with self._cond:
                while i >= len(self._frames) and not self._closed:
                    if not self._cond.wait(timeout=timeout):
                        break   # timeout waiting for a new frame
                if i >= len(self._frames):
                    if self._closed:
                        return
                    continue
                entry = self._frames[i]
                i += 1
            yield entry


def load_replay_from_s3(
    match_id: str,
    fetch: Callable[[str], dict],
) -> ReplayFrameSource:
    """Load a completed match's frames via an injected fetch(key)->dict."""
    stored = fetch(f"matches/{match_id}/frames.json")
    return ReplayFrameSource.from_stored(stored)
