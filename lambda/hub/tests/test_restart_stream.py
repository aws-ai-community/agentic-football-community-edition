"""Wire-stream segmentation of a CE match:
pm0/ph7 = 555 frames and pm0/ph5 = 153 after each goal; goal U-frame, GO_LIVE
value, COUNTDOWN sequence, strictly +1 tick."""
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from engine import formations as F  # noqa: E402
from engine import match as M  # noqa: E402
from engine import constants as c  # noqa: E402
from engine.state import MatchState  # noqa: E402
from hub import frame_encoder as fe, protocol as p  # noqa: E402
from hub.frame_source import LiveFrameSource  # noqa: E402


def _stream():
    s = MatchState()
    s.home_formation = s.away_formation = "2-1-1"
    s.players = F.place_all("2-1-1", "2-1-1")
    s.autonomous_behavior = False
    s.phase = "live"

    def decide(state, tick):
        if tick in (3, 15) and state.restart_kind is None:
            state.ball.x = c.PITCH_X if tick == 3 else -c.PITCH_X
            state.ball.y, state.ball.possessor = 0.0, None
    rec = M.run_match(s, decide_fn=decide)
    return rec, fe.encode_match_stream([], rec["snapshots"])


def test_segmentation_matches_real_engine():
    rec, body = _stream()
    segs = []
    for f in body:
        if f[0] == p.STATE_HASH:
            key = (f[1][2], f[1][8])
            if not segs or segs[-1][0] != key:
                segs.append([key, 0])
            segs[-1][1] += 1
    seq = [(k, n) for k, n in segs]
    assert seq[1:3] == [((0, 7), 555), ((0, 5), 153)]
    assert seq[4:6] == [((0, 7), 555), ((0, 5), 153)]
    assert seq[-1] == ((0, 11), c.FULLTIME_FRAMES)
    ticks = [f[1][0] for f in body if f[0] == p.STATE_HASH]
    assert all(b - a == 1 for a, b in zip(ticks, ticks[1:]))


def test_goal_golive_countdown_frames():
    rec, body = _stream()
    goal = [f[1] for f in body if f[0] == p.GOAL_EVENT_HASH]
    assert goal == [[0, 1, 0], [1, 1, 1]]
    gl = [f[1] for f in body if f[0] == p.GO_LIVE_HASH]
    assert gl == [2, 1]           # away concedes first -> away kicks (value 2), then home
    cd = [tuple(f[1]) for f in body if f[0] == p.COUNTDOWN_HASH and f[1][0] != 9]
    assert cd[:2] == [(5, 3.0), (7, 0.0)]
    assert (10, 0.0) in cd and cd[-1] == (11, 10.0)
    assert any(f[0] == p.SUMMARY_HASH for f in body)
    assert any(f[0] == p.COUNTDOWN_HASH and f[1][0] == 9 for f in body)


def test_live_source_paces_dead_window_on_frame_clock():
    rec, _ = _stream()
    live = LiveFrameSource()
    for sn in rec["snapshots"][:800]:
        live.push_snapshot(sn)
    live.close()
    pts = [t for t, f in live.iter_paced() if f[0] == p.STATE_HASH]
    assert pts == sorted(pts) and len(set(pts)) == len(pts)     # frozen clock still advances
    assert abs((pts[-1] - pts[0]) - 799 * 0.02) < 1e-6
