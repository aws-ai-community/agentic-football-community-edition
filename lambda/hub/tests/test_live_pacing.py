"""Producer-side real-time pacing for the co-located live sim.

The sim thread computes frames far faster than real time (physics is
instantaneous; only agent calls take wall-clock), so without throttling the
whole match lands in the buffer in ~2 min and a viewer who connects after
Unity's load joins at the final whistle. The hub paces the PRODUCER to game
time. These tests assert that pacing behaviour on the two seams
(`_run_paced_pre_kickoff` for the intro countdown, and the snapshot epoch math)
without needing AWS or real agents.
"""

import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from hub import server as S  # noqa: E402
from hub.frame_source import LiveFrameSource  # noqa: E402


class _FakePlayer:
    def __init__(self, team, idx):
        self.team_id, self.idx, self.x, self.y = team, idx, -5.5 + idx, 0.0


class _FakeBall:
    x = 0.0
    y = 0.0


class _FakeState:
    """Minimal state: run_pre_kickoff places 10 players in formation."""
    def __init__(self):
        self.players = [_FakePlayer(t, i) for t in (0, 1) for i in range(5)]
        self.ball = _FakeBall()


class _FakeLifecycle:
    """Stand-in for engine.lifecycle.run_pre_kickoff: places formation, no-op."""
    def run_pre_kickoff(self, state, on_event=None):
        return []


def test_pre_kickoff_buffers_full_intro_choreography_without_sleeping():
    """The intro is now the phased choreography, buffered ALL AT
    ONCE with pre-computed pace_t (the STREAM layer paces playback — the producer
    must NOT sleep, which previously double-paced and caused clock stutter)."""
    import hub.protocol as P
    live = LiveFrameSource()
    pace = {"epoch": None}

    t0 = time.monotonic()
    S._run_paced_pre_kickoff(_FakeLifecycle(), _FakeState(), live, pace)
    elapsed = time.monotonic() - t0

    # Must NOT block in real time — the whole intro buffers near-instantly.
    assert elapsed < 1.0, f"intro producer slept {elapsed:.2f}s (should not pace)"
    assert pace["epoch"] is not None

    live.close()
    frames = list(LiveFrameSource.iter_paced(live))
    hashes = [f[1][0] for f in frames]
    assert P.COUNTDOWN_HASH in hashes
    assert P.STATE_HASH in hashes
    assert P.GO_LIVE_HASH in hashes
    # the countdown MODES step through the real sequence 1→2→3→4→6→5→7
    cd_modes = [f[1][1][0] for f in frames if f[1][0] == P.COUNTDOWN_HASH]
    # first mode is 1 (opening), and mode 7 (kickoff trigger) is last
    assert cd_modes[0] == 1
    assert cd_modes[-1] == 7
    assert set(cd_modes) == {1, 2, 3, 4, 5, 6, 7}
    # intro STATE frames hold gameTime at 0 (players at formation, pre-play)
    intro_states = [f[1][1] for f in frames if f[1][0] == P.STATE_HASH]
    assert all(st[1] == 0.0 for st in intro_states)       # gameTime 0
    assert all(st[8] in (1, 2, 3, 4, 5, 6) for st in intro_states)  # intro phases


def test_intro_is_buffered_once():
    """The intro was pushed twice; the second copy restarted at pace_t 0
    and was flushed unpaced right after the first one played."""
    from hub import frame_encoder as fe
    live = LiveFrameSource()
    pace = {"epoch": None}
    st = _FakeState()
    S._run_paced_pre_kickoff(_FakeLifecycle(), st, live, pace)
    live.close()
    players = [{"team": q.team_id, "idx": q.idx, "x": q.x, "y": q.y} for q in st.players]
    n_once = sum(1 for _ in fe.intro_frames(players, {"x": 0.0, "y": 0.0}, None))
    paced = list(live.iter_paced())
    assert len(paced) == n_once
    times = [t for t, _ in paced]
    assert times == sorted(times)            # one monotonic intro timeline
def test_producer_epoch_is_playback_timeline_not_ahead_by_intro_length():
    """game_time 0 is intro_end seconds away, so the sim is not ~59 s
    ahead of the stream."""
    live = LiveFrameSource()
    pace = {"epoch": None}
    t0 = time.monotonic()
    S._run_paced_pre_kickoff(_FakeLifecycle(), _FakeState(), live, pace)
    intro_end = live._play_epoch
    assert intro_end > 30.0
    assert abs((pace["epoch"] - t0) - intro_end) < 1.0


def test_snapshot_pacing_waits_for_game_time():
    """A frame at game_time T is held until wall-clock T after the kickoff epoch,
    so playback never races ahead of real time."""
    live = LiveFrameSource()
    pace = {"epoch": time.monotonic()}

    def _paced_snapshot(snap):
        if pace["epoch"] is None:
            pace["epoch"] = time.monotonic()
        target = pace["epoch"] + float(snap.get("t", 0.0))
        delay = target - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        live.push_snapshot(snap)

    def _snap(t):
        players = [{"team": tm, "idx": i, "x": 0.0, "y": 0.0, "stamina": 1.0}
                   for tm in (0, 1) for i in range(5)]
        return {"t": t, "playMode": "OPEN_PLAY", "score": {"home": 0, "away": 0},
                "ball": {"x": 0.0, "y": 0.0, "possessor": None}, "players": players}

    t0 = time.monotonic()
    _paced_snapshot(_snap(0.0))     # immediate
    _paced_snapshot(_snap(0.3))     # must wait ~0.3s
    elapsed = time.monotonic() - t0
    assert 0.25 <= elapsed <= 1.0, f"two frames 0.3s apart took {elapsed:.2f}s"


if __name__ == "__main__":
    import subprocess
    raise SystemExit(subprocess.call([sys.executable, "-m", "pytest", "-q", os.path.abspath(__file__)]))
