"""Shared-hub model: one task serves all matches; the match id comes from the
client's JOIN message, not the URL. Tests the join-resolving handler routes to
the right match and lazily resolves it.
"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from hub import game_hub as gh  # noqa: E402
from hub import protocol as p  # noqa: E402
from hub import frame_source as fs  # noqa: E402


def _snap(t):
    players = [{"team": tm, "idx": i, "x": 0.0, "y": 0.0, "stamina": 1.0}
               for tm in (0, 1) for i in range(5)]
    return {"t": t, "playMode": "OPEN_PLAY", "score": {"home": 0, "away": 0},
            "ball": {"x": 0.0, "y": 0.0, "possessor": None}, "players": players}


class _WS:
    """Fake server-side ws: feeds the handshake+join, captures sent frames."""
    def __init__(self, join_match):
        self.sent = []
        self._in = [
            p.pack([1, 11, None]),                      # handshake
            p.pack([2, 22, [join_match, "home"]]),      # JOIN names the match
        ]

    async def send(self, data):
        self.sent.append(data)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._in:
            return self._in.pop(0)
        await asyncio.sleep(0.3)   # let the stream task run a little
        raise StopAsyncIteration

    async def close(self):
        pass


def test_resolver_handler_routes_to_the_joined_match():
    """The handler must resolve the match from the JOIN message and stream THAT
    match's frames (not rely on any URL)."""
    # Two matches, each with its own prebuilt source + distinct team name.
    srcA = fs.LiveFrameSource(); srcA.push_lifecycle({"type": "go_live"})
    srcA.push_snapshot(_snap(0.0)); srcA.close()
    srcB = fs.LiveFrameSource(); srcB.push_lifecycle({"type": "go_live"})
    srcB.push_snapshot(_snap(0.0)); srcB.close()

    resolved_calls = []

    def resolve(match_id):
        resolved_calls.append(match_id)
        if match_id == "match-A":
            meta = gh.build_metadata_frame({"name": "Alpha"}, {"name": "Bots"})
            return (meta, srcA.iter_paced, srcA.live_edge)
        if match_id == "match-B":
            meta = gh.build_metadata_frame({"name": "Bravo"}, {"name": "Bots"})
            return (meta, srcB.iter_paced, srcB.live_edge)
        return None

    handler = gh.make_match_resolving_handler(resolve, fps=50)

    async def run(match):
        ws = _WS(match)
        await asyncio.wait_for(handler(ws), timeout=5)
        return ws.sent

    sent = asyncio.run(run("match-B"))
    # resolve() was called with the JOINED match id
    assert resolved_calls == ["match-B"]
    # metadata frame for match B (team 'Bravo') was sent
    metas = [p.unpack(d)[0] for d in sent if p.unpack(d)[0][0] == p.META_HASH]
    assert metas and metas[0][1][0] == "Bravo"
    # go-live was sent (unblocks "Waiting for server")
    assert any(p.unpack(d)[0][0] == p.GO_LIVE_HASH for d in sent)


def test_resolver_handler_sends_header_block_first_on_connect():
    """The hub must emit the gRPC-Web header block IMMEDIATELY on connect (before
    the client's handshake). The Unity client waits for it — containing
    `content-type: application/grpc` + `x-magiconion-streaminghub-version: 2` —
    before issuing [1,hash,None]. Without it the client hangs on "Waiting for
    server" (gameClient=False) even though the socket + subprotocol opened."""
    src = fs.LiveFrameSource(); src.push_lifecycle({"type": "go_live"})
    src.push_snapshot(_snap(0.0)); src.close()

    def resolve(match_id):
        meta = gh.build_metadata_frame({"name": "Alpha"}, {"name": "Bots"})
        return (meta, src.iter_paced, src.live_edge)

    handler = gh.make_match_resolving_handler(
        resolve, header_block=p.header_block(), fps=50)

    async def run():
        ws = _WS("match-A")
        await asyncio.wait_for(handler(ws), timeout=5)
        return ws.sent

    sent = asyncio.run(run())
    assert sent, "handler sent nothing"
    # The VERY FIRST frame must be the header block (flag 0x80), before any
    # negotiate/handshake/metadata message.
    first = sent[0]
    assert first[:1] == b"\x80", f"first frame is not the header block: {first[:8].hex()}"
    assert b"content-type: application/grpc" in first
    assert b"x-magiconion-streaminghub-version: 2" in first


def test_resolver_handler_closes_on_unknown_match():
    def resolve(match_id):
        return None   # unknown/stale match

    handler = gh.make_match_resolving_handler(resolve, fps=50)

    async def run():
        ws = _WS("ghost")
        await asyncio.wait_for(handler(ws), timeout=5)
        return ws.sent

    sent = asyncio.run(run())
    # No metadata/go-live streamed for an unresolvable match.
    assert not any(p.unpack(d)[0][0] in (p.META_HASH, p.GO_LIVE_HASH) for d in sent)


if __name__ == "__main__":
    import subprocess
    raise SystemExit(subprocess.call([sys.executable, "-m", "pytest", "-q", os.path.abspath(__file__)]))


def _closed_source():
    src = fs.LiveFrameSource()
    src.push_lifecycle({"type": "go_live"})
    for t in (0.0, 0.02, 0.04):
        src.push_snapshot(_snap(t))
    src.push_snapshot({**_snap(0.06), "events": [
        {"type": "summary", "match_id": "m", "home": 1, "away": 0}]})
    src.close()
    return src


class _OpenWS(_WS):
    """Like _WS but also sends a client ping and then idles open (no stream end)."""
    def __init__(self, join_match):
        super().__init__(join_match)
        self._in.append(p.pack([6, 33]))


def test_rejoin_of_finished_match_sends_only_final_frames_and_stays_open():
    """No unpaced replay of the whole match on rejoin."""
    src = _closed_source()
    src.mark_viewer_done()
    assert src.is_finished()
    total_state = sum(1 for _t, f in src.iter_paced() if f[0] == p.STATE_HASH)
    meta = gh.build_metadata_frame({"name": "A"}, {"name": "B"})
    def resolve(match_id):
        return (meta, src.iter_paced, src.live_edge, {"final_frames": src.final_frames()})
    handler = gh.make_match_resolving_handler(resolve, fps=50)
    ws = _OpenWS("m")
    asyncio.run(asyncio.wait_for(handler(ws), timeout=5))
    msgs = [p.unpack(d)[0] for d in ws.sent]
    states = [m for m in msgs if m[0] == p.STATE_HASH]
    assert total_state == 4 and len(states) == 1          # last STATE only
    assert sum(1 for m in msgs if m[0] == p.META_HASH) == 1
    assert any(m[0] == p.GO_LIVE_HASH for m in msgs)
    # ping answered with a ping
    assert [6] in msgs
    # nothing but handshake/meta/ack/go-live/final frames (+ negotiate/ping) was sent
    assert len(msgs) <= 9


def test_stream_drain_marks_viewer_done_and_unfinished_match_is_not_finished():
    src = fs.LiveFrameSource()
    src.push_lifecycle({"type": "go_live"})
    assert not src.is_finished()            # still running
    src._t0 -= 1000.0                       # frame was buffered long ago
    src.close()
    assert not src.is_finished()            # closed but tail not drained yet
    meta = gh.build_metadata_frame({"name": "A"}, {"name": "B"})
    def resolve(match_id):
        return (meta, src.iter_paced, src.live_edge, {"on_drained": src.mark_viewer_done})
    handler = gh.make_match_resolving_handler(resolve, fps=50)
    asyncio.run(asyncio.wait_for(handler(_WS("m")), timeout=5))
    assert src.wait_viewer_done(0)
    assert src.is_finished()
