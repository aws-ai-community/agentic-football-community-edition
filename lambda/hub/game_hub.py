"""Task 8.2 — production Game Hub: serve engine frames over the Track-B
choreography (MagicOnion StreamingHub, gRPC-Web MessagePack over WebSocket).

Instead of replaying a recording, it streams a `FrameSource` (live buffer or S3 replay)
encoded via `frame_encoder`. The connect choreography is unchanged (it is what
makes the Unity client render), namely:

  send gRPC-Web header block on connect
  on client [1,H,None]  -> NEGOTIATE + [1,H,["1.0.0","1.0.0"]]   (echo H)
  on client [2,H,[matchId,side]] -> metadata + join-ack (echo H) + go-live,
                                     then stream the FrameSource body

The header block + metadata frame are supplied by the caller (built once from
the match's teams). The transport (on-demand Fargate task per match) is chosen
in TRANSPORT.md; `serve()` is the async entrypoint that task runs.

`build_metadata_frame` assembles the one-time metadata from the two teams.
"""

from __future__ import annotations

import asyncio
import json
from typing import Callable, Iterable, Optional

from . import protocol as p


def _players_field(players) -> str:
    """Serialise the per-slot roster for the metadata `players` field.

    `players` may already be a string (legacy/manual) or a list of slot dicts
    {position, name, character, skin_color}. Lists are encoded as JSON (a
    self-describing, order-independent form) so the renderer can read each
    player's name + appearance; anything else is passed through as-is.
    """
    if isinstance(players, str):
        return players
    if not players:
        return ""
    try:
        norm = sorted(
            (
                {
                    "position": int(pl.get("position", i)),
                    "name": pl.get("name", ""),
                    "character": pl.get("character") or "",
                    "skin_color": pl.get("skin_color") or "",
                }
                for i, pl in enumerate(players)
            ),
            key=lambda p_: p_["position"],
        )
        return json.dumps(norm, separators=(",", ":"))
    except Exception:  # noqa: BLE001 — never let cosmetics break a match
        return ""


# The REAL character ids shipped as Unity Addressable bundles (see afApi
# CHARACTER_OPTIONS + the fetched StreamingAssets/aa/WebGL/character_*.bundle).
# `M_Standard` is NOT bundled, so any player whose character is missing/invalid
# MUST fall back to one of these — otherwise the renderer requests a non-existent
# bundle, gets CloudFront's HTML 404 (200 text/html), fails to decompress it, and
# never shows the players.
_REAL_CHARACTERS = {
    "M_AsiaHair", "M_BlondHair", "M_BaldHair",
    "F_AfricaHair", "F_BrownHair", "F_RedHair",
}
_DEFAULT_CHARACTERS = ["M_AsiaHair", "M_BlondHair", "M_BaldHair", "F_BrownHair", "F_RedHair"]
_DEFAULT_SKIN = "#DEA894"
# Position labels the renderer expects, by slot index (GK + the standard outfield
# shape). Used when a roster slot carries no explicit position.
_DEFAULT_POSITIONS = ["GK", "DF", "MF", "FW", "FW"]


def _norm_character(ch, idx: int) -> str:
    """Map a stored character id to a REAL bundled one, defaulting by slot."""
    if ch and ch in _REAL_CHARACTERS:
        return ch
    return _DEFAULT_CHARACTERS[idx % len(_DEFAULT_CHARACTERS)]


def _slot_csvs(players, prefix: str) -> tuple[str, str, str, str, str]:
    """From a roster (list of slot dicts), build the comma-joined per-slot fields
    the metadata frame needs: (names, positions, characters, skins, agent_ids),
    each ordered by slot 0..4 and length-5 padded. Accepts both HOME-style slots
    ({position,name,character,skin_color}) and AWAY/bot-style ({player_idx,
    position, runtime_name}). Any missing/invalid character maps to a real one."""
    # Index slots 0..4 by position index.
    by_idx: dict = {}
    for i, pl in enumerate(players or []):
        if not isinstance(pl, dict):
            continue
        idx = pl.get("position") if isinstance(pl.get("position"), int) else pl.get("player_idx", i)
        try:
            idx = int(idx)
        except Exception:  # noqa: BLE001
            idx = i
        by_idx[idx] = pl

    names, positions, characters, skins, agent_ids = [], [], [], [], []
    for i in range(5):
        pl = by_idx.get(i, {})
        names.append(str(pl.get("name") or f"{prefix}{i+1}"))
        # position may be an int (home roster) or a label (bot); prefer a label.
        pos = pl.get("position")
        positions.append(pos if isinstance(pos, str) and pos else _DEFAULT_POSITIONS[i])
        characters.append(_norm_character(pl.get("character"), i))
        skins.append(str(pl.get("skin_color") or _DEFAULT_SKIN))
        agent_ids.append(f"agentId_{i}")
    return (",".join(names), ",".join(positions), ",".join(characters),
            ",".join(skins), ",".join(agent_ids))


def build_metadata_frame(home: dict, away: dict, match_seconds: int = 120) -> list:
    """Build the one-time metadata frame in the EXACT 37-field shape the Unity build reads
    (see engine constants META_FIELD_36).

    The renderer reads per-player appearance from FLAT, comma-joined fields at
    fixed indices — NOT from a JSON blob. Specifically it needs characters at
    [17]/[18], names at [6]/[7], positions at [15]/[16], skins at [32]/[33].
    Emitting the old 16-field JSON shape made the client default every player to
    `M_Standard` (an unbundled id) → asset decompress failure → no players shown.
    """
    hn, hpos, hchar, hskin, hagents = _slot_csvs(home.get("players"), "Home")
    an, apos, achar, askin, aagents = _slot_csvs(away.get("players"), "Away")
    hc = (home.get("colors") or {})
    ac = (away.get("colors") or {})
    home_color = home.get("color") or hc.get("primary") or "#3366CC"
    away_color = away.get("color") or ac.get("primary") or "#CC3333"
    import datetime as _dt
    ts = _dt.datetime.now(_dt.timezone.utc).isoformat()
    return [p.META_HASH, [
        home.get("name", "Home"),                       # [0]
        away.get("name", "Away"),                        # [1]
        home.get("formation", "1-2-1"),                  # [2]
        away.get("formation", "1-2-1"),                  # [3]
        home.get("coach_name", "") or "",                # [4]
        away.get("coach_name", "") or "",                # [5]
        hn,                                               # [6] home player names
        an,                                               # [7] away player names
        int(match_seconds),                               # [8]
        home_color,                                       # [9]
        away_color,                                       # [10]
        home.get("icon_url", "") or "",                  # [11] home logo
        away.get("icon_url", "") or "",                  # [12] away logo
        hagents,                                          # [13] home agent ids
        aagents,                                          # [14] away agent ids
        hpos,                                             # [15] home positions
        apos,                                             # [16] away positions
        hchar,                                            # [17] home characters
        achar,                                            # [18] away characters
        "",                                               # [19] home arns (cosmetic; omitted)
        "",                                               # [20] away arns
        None,                                             # [21]
        None,                                             # [22]
        home_color,                                       # [23] home color2
        away_color,                                       # [24] away color2
        False,                                            # [25]
        home.get("coach_appearance", "") or "",          # [26]
        away.get("coach_appearance", "") or "",          # [27]
        ts,                                               # [28] timestamp
        30,                                               # [29] intro seconds
        home_color,                                       # [30] home color3
        away_color,                                       # [31] away color3
        hskin,                                            # [32] home skins
        askin,                                            # [33] away skins
        home_color,                                       # [34] home color4
        away_color,                                       # [35] away color4
        p.META_TRAILER_VALUE,
    ]]


_BACKLOG_KEEP = (p.COUNTDOWN_HASH, p.GO_LIVE_HASH, p.SUMMARY_HASH, p.STATE_HASH)
def collapse_backlog(frames: list) -> list:
    """Newest COUNTDOWN / GO_LIVE / SUMMARY / STATE of `frames`, in stream order."""
    last = {}
    for i, frame in enumerate(frames):
        if frame and frame[0] in _BACKLOG_KEEP:
            last[frame[0]] = i
    return [frames[i] for i in sorted(last.values())]
def make_handler(
    metadata_frame: list,
    body_iter_factory: Callable[[], Iterable[list]],
    *,
    header_block: Optional[bytes] = None,
    fps: int = 50,
    paced_iter_factory: Optional[Callable[[], Iterable[tuple]]] = None,
    live_edge_fn: Optional[Callable[[], Optional[float]]] = None,
    log: Callable[[str], None] = lambda _m: None,
):
    """Build the WebSocket handler that runs the choreography for one connection.

    `body_iter_factory()` returns a fresh iterable of protocol messages (from a
    FrameSource) each time a client joins, so a live tail or a replay both work.

    `paced_iter_factory()` (optional) returns a fresh iterable of (pace_t, frame)
    pairs. When a frame carries a `pace_t` (seconds on the match's wall-clock
    timeline), the hub paces playback to real time: a frame for pace_t=T is sent
    at wall-clock T after the connection's live epoch, so 50 Hz play streams in
    real time and NEVER fast-forwards past the simulation. On connect we align
    the epoch to the newest buffered frame (the "live edge") and flush the
    backlog immediately, so a late joiner (e.g. a browser refresh) joins AT the
    live point rather than replaying from kickoff. Frames with pace_t=None (a
    replay source) fall back to the fixed per-frame `fps` delay.
    """
    delay = 1.0 / max(1, fps)

    async def handler(ws):
        log("client connected — Game Hub handshake")
        stream_task = None
        streaming = False

        async def _stream():
            sent = 0
            try:
                if paced_iter_factory is not None:
                    await _stream_paced()
                    return
                for msg in body_iter_factory():
                    await ws.send(p.pack(msg))
                    sent += 1
                    await asyncio.sleep(delay)
                log(f"  streamed {sent} frames; match complete")
            except Exception as e:  # noqa: BLE001
                log(f"  stream stopped after {sent}: {type(e).__name__}: {e}")

        async def _stream_paced():
            """Wall-clock-paced streaming with join-at-live catch-up.

            On connect we snapshot the source's LIVE EDGE (the newest buffered
            frame's pace_t). Every buffered frame up to the edge is sent as fast
            as the socket allows (fast-forward catch-up — the intro + any state
            backlog); frames beyond the edge are paced in real time. So a late
            joiner (or a browser refresh) catches up to NOW, then watches live —
            instead of re-watching the whole match from kickoff.

            The source is a BLOCKING generator fed by the sim thread, so each
            next item is fetched via run_in_executor to avoid stalling the loop."""
            sent = 0
            epoch = None          # wall-clock time corresponding to pace_t = live_edge
            # Live edge at connect: everything <= this is backlog to fast-forward.
            live_edge = live_edge_fn() if live_edge_fn is not None else None
            loop = asyncio.get_event_loop()
            it = iter(paced_iter_factory())
            backlog: Optional[list] = []   # frames <= live edge, collapsed on flush
            _SENTINEL = object()

            def _next():
                try:
                    return next(it)
                except StopIteration:
                    return _SENTINEL

            try:
                while True:
                    entry = await loop.run_in_executor(None, _next)
                    if entry is _SENTINEL:
                        break
                    pace_t, msg = entry
                    if pace_t is None:
                        # unpaced frame (replay source): fixed fps cadence.
                        await ws.send(p.pack(msg))
                        sent += 1
                        await asyncio.sleep(delay)
                        continue
                    if live_edge is None:
                        # No backlog at connect — this is (near) the first frame;
                        # treat it as the edge so we pace from here in real time.
                        live_edge = pace_t
                    if pace_t <= live_edge and backlog is not None:
                        backlog.append(msg)
                        continue
                    if backlog is not None:
                        for b in collapse_backlog(backlog):
                            await ws.send(p.pack(b))
                            sent += 1
                        backlog = None
                    # Live frames (beyond the edge): pace to real time off an epoch
                    # anchored at the edge, so playback never races ahead.
                    now = loop.time()
                    if epoch is None:
                        epoch = now - live_edge
                    target = epoch + pace_t
                    lag = target - now
                    if lag > 0:
                        await asyncio.sleep(lag)
                    await ws.send(p.pack(msg))
                    sent += 1
                if backlog:
                    for b in collapse_backlog(backlog):
                        await ws.send(p.pack(b))
                        sent += 1
                log(f"  streamed {sent} paced frames; match complete")
            except Exception as e:  # noqa: BLE001
                log(f"  paced stream stopped after {sent}: {type(e).__name__}: {e}")

        try:
            if header_block is not None:
                await ws.send(header_block)
                log(f"  -> header block ({len(header_block)}B)")

            async for raw in ws:
                if isinstance(raw, str):
                    raw = raw.encode()
                msgs = p.unpack(raw)
                msg = msgs[0] if msgs else None
                if not (isinstance(msg, list) and msg):
                    continue
                mtype, h = msg[0], (msg[1] if len(msg) >= 2 else 0)
                if mtype == 1:
                    await ws.send(p.pack(p.NEGOTIATE))
                    await ws.send(p.pack(p.handshake_ack(h)))
                    log(f"  <- [1,{h}] -> negotiate + handshake-ack")
                elif mtype == 2:
                    await ws.send(p.pack(metadata_frame))
                    await ws.send(p.pack(p.join_ack(h)))
                    await ws.send(p.pack([p.GO_LIVE_HASH, 1]))
                    log(f"  <- join {msg} -> metadata + join-ack + go-live")
                    if not streaming:
                        streaming = True
                        stream_task = asyncio.ensure_future(_stream())
                else:
                    log(f"  <- client msg type={mtype} (ignored)")
        except Exception as e:  # noqa: BLE001
            log(f"  handler error: {type(e).__name__}: {e}")
        finally:
            if stream_task:
                stream_task.cancel()

    return handler


def make_match_resolving_handler(
    resolve_fn: Callable[[str], "tuple"],
    *,
    header_block: Optional[bytes] = None,
    fps: int = 50,
    on_connect: Optional[Callable[[str], None]] = None,
    on_disconnect: Optional[Callable[[str], None]] = None,
    log: Callable[[str], None] = lambda _m: None,
):
    """Handler for the SHARED hub: the match id is only known from the client's
    JOIN message (`[2, hash, [matchId, side]]`), not the connection URL — exactly
    how the Unity client connects (`wss://<host>/ISoccerGameHub/Connect`,
    match id in the join). On join we call
    `resolve_fn(match_id) -> (metadata_frame, paced_iter_factory, live_edge_fn
    [, extras])` (starting the match's sim lazily if needed) and stream it.
    `extras` (optional dict): `on_drained` is called once the last paced frame
    was sent; `final_frames` (a list) marks the match as finished, so a rejoin
    gets only those frames (full-time screen) and the socket stays open and
    silent instead of replaying the whole match unpaced.

    `on_connect(match_id)` / `on_disconnect(match_id)` let the caller track
    viewers per match (for idle/shutdown accounting).
    """
    delay = 1.0 / max(1, fps)

    async def handler(ws):
        log("client connected — Game Hub handshake (shared hub)")
        stream_task = None
        streaming = False
        joined_match = None

        async def _stream_paced(paced_iter_factory, live_edge_fn, on_drained=None):
            sent = 0
            epoch = None
            live_edge = live_edge_fn() if live_edge_fn is not None else None
            loop = asyncio.get_event_loop()
            it = iter(paced_iter_factory())
            backlog: Optional[list] = []   # frames <= live edge, collapsed on flush
            _SENTINEL = object()

            def _next():
                try:
                    return next(it)
                except StopIteration:
                    return _SENTINEL

            try:
                while True:
                    entry = await loop.run_in_executor(None, _next)
                    if entry is _SENTINEL:
                        break
                    pace_t, msg = entry
                    if pace_t is None:
                        await ws.send(p.pack(msg))
                        sent += 1
                        await asyncio.sleep(delay)
                        continue
                    if live_edge is None:
                        live_edge = pace_t
                    if pace_t <= live_edge and backlog is not None:
                        backlog.append(msg)
                        continue
                    if backlog is not None:
                        for b in collapse_backlog(backlog):
                            await ws.send(p.pack(b))
                            sent += 1
                        backlog = None
                    now = loop.time()
                    if epoch is None:
                        epoch = now - live_edge
                    lag = (epoch + pace_t) - now
                    if lag > 0:
                        await asyncio.sleep(lag)
                    await ws.send(p.pack(msg))
                    sent += 1
                if backlog:
                    for b in collapse_backlog(backlog):
                        await ws.send(p.pack(b))
                        sent += 1
                log(f"  streamed {sent} paced frames; match complete")
                if on_drained is not None:
                    on_drained()
            except Exception as e:  # noqa: BLE001
                log(f"  paced stream stopped after {sent}: {type(e).__name__}: {e}")

        try:
            if header_block is not None:
                await ws.send(header_block)

            async for raw in ws:
                if isinstance(raw, str):
                    raw = raw.encode()
                msgs = p.unpack(raw)
                msg = msgs[0] if msgs else None
                if not (isinstance(msg, list) and msg):
                    continue
                mtype, h = msg[0], (msg[1] if len(msg) >= 2 else 0)
                if mtype == 1:
                    await ws.send(p.pack(p.NEGOTIATE))
                    await ws.send(p.pack(p.handshake_ack(h)))
                    log(f"  <- [1,{h}] -> negotiate + handshake-ack")
                elif mtype == 2:
                    # join: [2, hash, [matchId, side]] — the match id is HERE.
                    args = msg[2] if len(msg) >= 3 and isinstance(msg[2], list) else []
                    match_id = str(args[0]) if args else ""
                    log(f"  <- join match={match_id!r}")
                    resolved = resolve_fn(match_id)
                    if resolved is None:
                        log(f"  no such match {match_id!r} — closing")
                        await ws.close()
                        return
                    metadata_frame, paced_iter_factory, live_edge_fn = resolved[:3]
                    extras = resolved[3] if len(resolved) > 3 else {}
                    joined_match = match_id
                    if on_connect is not None:
                        on_connect(match_id)
                    await ws.send(p.pack(metadata_frame))
                    await ws.send(p.pack(p.join_ack(h)))
                    await ws.send(p.pack([p.GO_LIVE_HASH, 1]))
                    log(f"  -> metadata + join-ack + go-live for {match_id}")
                    if not streaming:
                        streaming = True
                        final = extras.get("final_frames")
                        if final is not None:
                            # Finished match: full-time screen only, then stay
                            # open and silent (no unpaced replay of the match).
                            for frame in final:
                                await ws.send(p.pack(frame))
                            log(f"  finished match: sent {len(final)} final frame(s), holding open")
                        else:
                            stream_task = asyncio.ensure_future(
                                _stream_paced(paced_iter_factory, live_edge_fn,
                                              extras.get("on_drained")))
                elif mtype == 6:
                    await ws.send(p.pack([6]))   # answer client ping with a ping
                else:
                    log(f"  <- client msg type={mtype} (ignored)")
        except Exception as e:  # noqa: BLE001
            log(f"  handler error: {type(e).__name__}: {e}")
        finally:
            if stream_task:
                stream_task.cancel()
            if joined_match is not None and on_disconnect is not None:
                on_disconnect(joined_match)

    return handler


async def serve(
    host: str, port: int,
    metadata_frame: list,
    body_iter_factory: Callable[[], Iterable[list]],
    *,
    header_block: Optional[bytes] = None,
    fps: int = 50,
    paced_iter_factory: Optional[Callable[[], Iterable[tuple]]] = None,
    live_edge_fn: Optional[Callable[[], Optional[float]]] = None,
    ssl_ctx=None,
    log: Callable[[str], None] = print,
):
    """Async entrypoint the Fargate hub task runs (TRANSPORT.md)."""
    import websockets

    handler = make_handler(metadata_frame, body_iter_factory,
                           header_block=header_block, fps=fps,
                           paced_iter_factory=paced_iter_factory,
                           live_edge_fn=live_edge_fn, log=log)

    def _select_subprotocol(_conn, subprotocols):
        return subprotocols[0] if subprotocols else None   # echo cs-grpc-bridge-v1

    server = await websockets.serve(
        handler, host, port, max_size=None,
        select_subprotocol=_select_subprotocol, ssl=ssl_ctx,
    )
    scheme = "wss" if ssl_ctx else "ws"
    log(f"Game Hub on {scheme}://{host}:{port}")
    async with server:
        await asyncio.Future()
