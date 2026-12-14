"""Task 8.2 tests — frame sources (live tail + S3 replay) and hub metadata.
Run: python3 hub/tests/test_game_hub.py
"""

import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from hub import protocol as p  # noqa: E402
from hub import frame_source as fs  # noqa: E402
from hub import game_hub as gh  # noqa: E402


def _snap(t):
    players = [{"team": tm, "idx": i, "x": 0.0, "y": 0.0, "stamina": 1.0}
               for tm in (0, 1) for i in range(5)]
    return {"t": t, "playMode": "OPEN_PLAY", "score": {"home": 0, "away": 0},
            "ball": {"x": 0.0, "y": 0.0, "possessor": None}, "players": players}


# --- replay source --------------------------------------------------------
def test_replay_source_from_stored():
    stored = {
        "lifecycle": [{"type": "countdown", "countdown": 3.0}, {"type": "go_live"}],
        "snapshots": [_snap(0.02), _snap(0.04), _snap(0.06)],
    }
    src = fs.ReplayFrameSource.from_stored(stored)
    body = list(src.iter_body())
    types = [m[0] for m in body]
    assert types.count(p.COUNTDOWN_HASH) == 1
    assert types.count(p.GO_LIVE_HASH) == 1
    assert types.count(p.STATE_HASH) == 3
    assert len(src) == 5


def test_load_replay_from_s3_injected_fetch():
    stored = {"lifecycle": [], "snapshots": [_snap(0.02)]}
    fetched = {}
    def fetch(key):
        fetched["key"] = key
        return stored
    src = fs.load_replay_from_s3("m-1", fetch)
    assert fetched["key"] == "matches/m-1/frames.json"
    assert len(list(src.iter_body())) == 1


# --- live source (tail) ---------------------------------------------------
def test_live_source_tails_until_closed():
    src = fs.LiveFrameSource()
    got = []

    def consume():
        for frame in src.iter_body(timeout=2.0):
            got.append(frame)

    reader = threading.Thread(target=consume)
    reader.start()

    src.push_lifecycle({"type": "go_live"})
    src.push_snapshot(_snap(0.02))
    time.sleep(0.05)
    src.push_snapshot(_snap(0.04))
    src.close()
    reader.join(timeout=3.0)

    types = [m[0] for m in got]
    assert p.GO_LIVE_HASH in types
    assert types.count(p.STATE_HASH) == 2


def test_live_source_drains_buffered_before_close():
    src = fs.LiveFrameSource()
    src.push_snapshot(_snap(0.02))
    src.push_snapshot(_snap(0.04))
    src.close()
    frames = list(src.iter_body(timeout=0.5))
    assert len(frames) == 2       # buffered frames drained after close


# --- pacing timeline (near-realtime streaming) ----------------------------
def test_live_source_paces_countdown_on_intro_timeline():
    """Countdown frames pace on [0, INTRO_SECONDS): 'N seconds remaining' is sent
    at intro-elapsed = INTRO - N, so the countdown ticks down in real time."""
    src = fs.LiveFrameSource()
    src.push_lifecycle({"type": "countdown", "countdown": 30.0})  # start of intro
    src.push_lifecycle({"type": "countdown", "countdown": 1.0})   # near the whistle
    src.push_lifecycle({"type": "go_live"})
    src.close()
    paced = list(src.iter_paced(timeout=0.5))
    intro = fs.LiveFrameSource.INTRO_SECONDS
    assert paced[0][0] == 0.0                 # 30s remaining -> pace_t 0
    assert paced[1][0] == intro - 1.0         # 1s remaining -> pace_t 29
    assert paced[2][0] == intro               # go_live at end of intro


def test_live_source_paces_state_at_intro_plus_gametime():
    """World-state frames pace at INTRO_SECONDS + game_time, so play begins right
    after the countdown and advances in real time (never fast-forwards)."""
    src = fs.LiveFrameSource()
    src.push_snapshot(_snap(0.0))     # kickoff
    src.push_snapshot(_snap(2.0))     # 2 game-seconds in
    src.close()
    paced = list(src.iter_paced(timeout=0.5))
    intro = fs.LiveFrameSource.INTRO_SECONDS
    assert paced[0][0] == intro + 0.0
    assert paced[1][0] == intro + 2.0
    # strictly increasing timeline → playback can only move forward in real time
    assert paced[1][0] > paced[0][0]


def test_live_source_live_edge_is_newest_pace_t():
    """live_edge() returns the NEWEST buffered frame's pace_t — the join-at-live
    anchor. (The bug was aligning to the OLDEST frame, which replayed the whole
    match from kickoff instead of jumping to live.)"""
    src = fs.LiveFrameSource()
    assert src.live_edge() is None            # nothing buffered yet
    src.push_lifecycle({"type": "go_live"})   # pace_t = INTRO
    src.push_snapshot(_snap(0.0))             # pace_t = INTRO + 0
    src.push_snapshot(_snap(10.0))            # pace_t = INTRO + 10  (newest)
    intro = fs.LiveFrameSource.INTRO_SECONDS
    src._t0 -= 1000.0                         # wall clock is long past the newest frame
    assert src.live_edge() == intro + 10.0
def test_live_source_live_edge_capped_at_wall_clock():
    """The intro is buffered at once (pace_t up to ~59 s). A viewer joining N s
    after the first frame must be fast-forwarded to N s only, not to the intro end."""
    src = fs.LiveFrameSource()
    src.push_lifecycle({"type": "go_live"})
    src.push_snapshot(_snap(10.0))
    src._t0 -= 5.0
    edge = src.live_edge()
    assert 5.0 <= edge < 6.0


def test_replay_source_iter_paced_is_unpaced():
    """Replay yields pace_t=None so the hub uses its fixed fps delay (not
    wall-clock pacing — a completed match replays at a steady 50 Hz)."""
    stored = {"lifecycle": [{"type": "go_live"}], "snapshots": [_snap(0.02)]}
    src = fs.ReplayFrameSource.from_stored(stored)
    paced = list(src.iter_paced())
    assert all(pt is None for pt, _ in paced)
    assert len(paced) == 2


# --- metadata -------------------------------------------------------------
def test_paced_handler_fast_forwards_backlog_then_paces_live():
    """A late joiner must fast-forward the buffered backlog (intro + state up to
    the live edge) quickly, then pace new frames in real time — not replay the
    whole match from kickoff (the bug: live_edge was taken from the OLDEST
    frame, so everything paced from kickoff and the viewer never reached live).

    Drives the real make_handler with a fake ws that sends the join then yields
    control, and a source pre-filled to ~6s of game time + closed."""
    import asyncio

    src = fs.LiveFrameSource()
    src.push_lifecycle({"type": "go_live"})
    for i in range(300):
        src.push_snapshot(_snap(round(i * 0.02, 2)))   # t = 0.00 .. 5.98 (backlog)
    src.close()                                        # no further live frames
    src._t0 -= 1000.0   # backlog was buffered long ago

    sent = []

    class _WS:
        def __init__(self):
            self._msgs = [p.pack([2, 99, ["m", "home"]])]   # one JOIN then EOF
        async def send(self, data):
            sent.append(data)
        def __aiter__(self):
            return self
        async def __anext__(self):
            if self._msgs:
                return self._msgs.pop(0)
            # client input done; wait a beat so the streaming task can run to
            # completion (the source is closed, so it drains then stops).
            await asyncio.sleep(0.5)
            raise StopAsyncIteration

    handler = gh.make_handler(
        gh.build_metadata_frame({"name": "H"}, {"name": "A"}),
        lambda: src.iter_body(),
        paced_iter_factory=lambda: src.iter_paced(),
        live_edge_fn=src.live_edge,
        fps=50,
    )

    async def run():
        t0 = asyncio.get_event_loop().time()
        await handler(_WS())
        # give the stream task a moment to finish draining the (closed) backlog
        await asyncio.sleep(0.3)
        return asyncio.get_event_loop().time() - t0

    elapsed = asyncio.run(asyncio.wait_for(run(), timeout=10))
    # 300 backlog state frames spanning ~6s of game time: real-time pacing would
    # take ~6s; fast-forward drains them in well under that.
    assert elapsed < 3.0, f"backlog took {elapsed:.2f}s — not fast-forwarding"
    state_sent = sum(1 for d in sent if p.unpack(d)[0][0] == p.STATE_HASH)
    assert state_sent == 1, f"{state_sent} backlog state frames sent"
def test_collapse_backlog_keeps_newest_screen_frames_in_order():
    """Newest COUNTDOWN / GO_LIVE / SUMMARY / STATE only; goals are dropped (score is in STATE)."""
    frames = [[p.COUNTDOWN_HASH, [1, 30.0]], [p.STATE_HASH, "s1"], [p.GOAL_EVENT_HASH, [0, 1, 0]],
              [p.GO_LIVE_HASH, 1], [p.STATE_HASH, "s2"], [p.COUNTDOWN_HASH, [7, 0.0]],
              [p.STATE_HASH, "s3"]]
    out = gh.collapse_backlog(frames)
    assert out == [[p.GO_LIVE_HASH, 1], [p.COUNTDOWN_HASH, [7, 0.0]], [p.STATE_HASH, "s3"]]
    assert gh.collapse_backlog([]) == []


def test_build_metadata_frame():
    home = {"name": "My FC", "formation": "1-2-1"}
    away = {"name": "Strands Attackers", "formation": "1-1-2"}
    meta = gh.build_metadata_frame(home, away, match_seconds=120)
    assert meta[0] == p.META_HASH
    fields = meta[1]
    assert fields[0] == "My FC"
    assert fields[1] == "Strands Attackers"
    assert fields[2] == "1-2-1"
    assert fields[3] == "1-1-2"
    assert 120 in fields          # match_seconds present


def test_metadata_includes_player_roster_and_coach():
    """Metadata must be the flat 36-field frame the Unity build reads: per-slot
    names/positions/characters/skins as comma-joined strings at fixed indices
    (NOT a JSON blob), ordered by slot 0..4. Missing/invalid characters must map
    to a REAL bundled id — never the unbundled `M_Standard` (which 404s)."""
    home = {
        "name": "My FC", "formation": "1-2-1",
        "coach_name": "Coach A", "coach_appearance": "Male_Yellow",
        "players": [
            {"position": 1, "name": "Duckworth", "character": "F_AfricaHair", "skin_color": "#6C381B"},
            {"position": 0, "name": "Dbro", "character": None, "skin_color": None},
        ],
    }
    away = {"name": "Bots", "formation": "1-1-2"}   # AI side: no roster
    meta = gh.build_metadata_frame(home, away)
    fields = meta[1]

    assert len(fields) == 37
    assert fields[36] == 60
    assert fields[0] == "My FC" and fields[1] == "Bots"
    assert fields[4] == "Coach A"                  # home coach
    assert fields[26] == "Male_Yellow"              # home coach appearance

    # Names at [6], ordered by slot: Dbro (slot 0) then Duckworth (slot 1), then pads.
    home_names = fields[6].split(",")
    assert home_names[0] == "Dbro" and home_names[1] == "Duckworth"
    assert len(home_names) == 5                     # padded to 5 slots

    # Characters at [17]: slot-1 keeps its explicit F_AfricaHair; slot-0 had
    # None → must default to a REAL bundled character (not M_Standard).
    home_chars = fields[17].split(",")
    assert home_chars[1] == "F_AfricaHair"
    real = {"M_AsiaHair", "M_BlondHair", "M_BaldHair", "F_AfricaHair", "F_BrownHair", "F_RedHair"}
    assert all(c in real for c in home_chars), home_chars
    assert "M_Standard" not in fields[17] and "M_Standard" not in fields[18]

    # Skins at [32]: slot-1 keeps its explicit tone.
    assert fields[32].split(",")[1] == "#6C381B"

    # Away (AI, no roster) still produces 5 valid bundled characters.
    away_chars = fields[18].split(",")
    assert len(away_chars) == 5 and all(c in real for c in away_chars)


def test_players_field_passthrough_and_empty():
    assert gh._players_field("") == ""
    assert gh._players_field([]) == ""
    assert gh._players_field("legacy-string") == "legacy-string"


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn(); print(f"PASS {name}")
            except AssertionError as e:
                failures += 1; print(f"FAIL {name}: {e}")
            except Exception as e:  # noqa: BLE001
                failures += 1; print(f"ERROR {name}: {type(e).__name__}: {e}")
    print(f"\n{'ALL PASSED' if not failures else str(failures)+' FAILED'}")
    sys.exit(1 if failures else 0)
