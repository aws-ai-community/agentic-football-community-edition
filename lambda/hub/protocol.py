"""Game Hub wire protocol — encoder/decoder for the Unity renderer feed (Track B).

The Unity client speaks
a SignalR-style MessagePack hub protocol, length-prefixed gRPC-Web-fashion over
a WebSocket at `.../ISoccerGameHub/Connect`.

Frame on the wire = [1 byte flag=0x00][4-byte big-endian length][MessagePack payload].

Client → server messages:
  text  : "grpc-accept-encoding: identity,gzip\r\n"   (negotiate)
  [1, <hash>, None]                                    (handshake/ping)
  [2, <hash>, [matchId, "home"|"away"]]                (JOIN as spectator of a side)
  [3, <hash>, 25] [4, <hash>, 15] [5, <hash>, 15]      (client config/viewport params)

Server → client messages (what we must emit, in order):
  [-1, 0, 12]                                          (negotiate ack)
  [1, <hash>, ["1.0.0", "1.0.0"]]                      (handshake/version ack)
  [<metaHash>, [meta fields...]]                       (match metadata, once)
  [2, <hash>, [<id>, "Spectator", 0, [0,0,0]]]         (join ack)
  [<stateHash>, [tick, gameTime, playMode, null, [h,a], ball, players[10], null, phase, countdown]]
                                                       (~50 Hz world-state stream)

This module has NO AWS/transport deps — pure framing + (de)serialisation — so it
unit-tests offline and can be reused by either an API GW WebSocket handler or an
on-demand Fargate hub .
"""

from __future__ import annotations

import struct
from typing import Any, Iterator

import msgpack

# ---------------------------------------------------------------------------
# gRPC-Web-style length-prefixed framing
# ---------------------------------------------------------------------------

def frame(payload: bytes, flag: int = 0) -> bytes:
    """Wrap a payload in the [flag][len32-be][payload] frame."""
    return bytes([flag]) + struct.pack(">I", len(payload)) + payload


def deframe(raw: bytes) -> Iterator[bytes]:
    """Yield payloads from one or more concatenated frames."""
    i, n = 0, len(raw)
    while i + 5 <= n:
        ln = struct.unpack(">I", raw[i + 1:i + 5])[0]
        body = raw[i + 5:i + 5 + ln]
        if len(body) < ln:
            return
        yield body
        i += 5 + ln


def pack(obj: Any) -> bytes:
    """MessagePack-encode a hub message, then frame it."""
    return frame(msgpack.packb(obj, use_bin_type=True))


def unpack(raw: bytes) -> list[Any]:
    """Deframe + MessagePack-decode all messages in a WS binary frame."""
    out = []
    for body in deframe(raw):
        try:
            out.append(msgpack.unpackb(body, raw=False, strict_map_key=False))
        except Exception:
            out.append({"_undecodable": body[:32].hex()})
    return out


# ---------------------------------------------------------------------------
# Server-side message builders
# ---------------------------------------------------------------------------

NEGOTIATE = [-1, 0, 12]


def header_block() -> bytes:
    """Build the gRPC-Web/MagicOnion header block the server sends IMMEDIATELY on
    connect, before receiving anything from the client.

    REQUIREMENT: the
    game server (ASP.NET Core/Kestrel + MagicOnion) emits this header frame
    the instant the WebSocket upgrades. The Unity client's MagicOnion WebSocket
    bridge WAITS for it — specifically for `content-type: application/grpc` and
    `x-magiconion-streaminghub-version: 2` — before it will issue its handshake
    (`[1, <hash>, None]`). A hub that stays silent until the client speaks leaves
    Unity hanging with `gameClient=False` ("Waiting for server"), even though the
    socket (and subprotocol) opened fine.

    Framing: gRPC-Web trailer frame = [flag=0x80][len32-be][ASCII header lines].
    The connection-specific lines a server includes (date,
    sec-websocket-accept) are irrelevant to the client's check and are omitted;
    the two MagicOnion-significant headers are what matter.
    """
    headers = (
        "content-type: application/grpc\r\n"
        "x-magiconion-streaminghub-version: 2\r\n"
    ).encode("ascii")
    # flag 0x80 marks a gRPC-Web header/trailer frame (not a length-prefixed msg).
    return bytes([0x80]) + struct.pack(">I", len(headers)) + headers

META_HASH = -1682503924       # match metadata (once, after join)
STATE_HASH = 709330733        # ~50 Hz world-state frame
COUNTDOWN_HASH = 408395376    # countdown / clock ([1, seconds])
GO_LIVE_HASH = 799816827      # one-shot go-live (flips out of "Waiting for server")
COMMAND_EVENT_HASH = 1068093405   # agent command event feed
GOAL_EVENT_HASH = 261259009        # goal scored: [scoringTeam, home, away]
SUMMARY_HASH = -1630356353        # final match summary frame (full time)

PLAY_MODE_OPEN = 1
PLAY_MODE_STOPPED = 0


META_FIELD_COUNT = 37
META_TRAILER_VALUE = 60


def handshake_ack(client_hash: int, version: str = "1.0.0") -> list:
    return [1, client_hash, [version, version]]


def join_ack(join_hash: int, viewer_id: int = 0) -> list:
    return [2, join_hash, [viewer_id, "Spectator", 0, [0.0, 0.0, 0.0]]]


def metadata_frame(
    meta_hash: int,
    home_name: str, away_name: str,
    home_formation: str, away_formation: str,
    home_coach: str, away_coach: str,
    home_players: str, away_players: str,
    match_seconds: int,
    home_color: str, away_color: str,
    home_logo: str, away_logo: str,
    home_agent_ids: str, away_agent_ids: str,
    positions: str,
) -> list:
    """Build the one-time metadata payload in the wire field order."""
    return [meta_hash, [
        home_name, away_name, home_formation, away_formation,
        home_coach, away_coach, home_players, away_players,
        match_seconds, home_color, away_color, home_logo, away_logo,
        home_agent_ids, away_agent_ids, positions,
    ]]


def state_frame(
    state_hash: int,
    tick: int, game_time: float, play_mode: int,
    score_home: int, score_away: int,
    ball: list, players: list,
    phase: int = 1, countdown: float = 0.0,
) -> list:
    """Build a world-state payload.

    ball    = [[x, height, y], [vx, vh, vy], isFree(bool), possessorId|None, [..], [..], ownerIdx]
    players = list of 15-field arrays ; the renderer needs
              idx0..4 (id, teamId, [x,y], [vx,vy], orientation) + 5..14 which may
              be plausible constants for unconfirmed fields (Req 0.3).
    """
    return [state_hash, [
        tick, float(game_time), int(play_mode), None,
        [int(score_home), int(score_away)],
        ball, players, None, int(phase), float(countdown),
    ]]


PLAYER_CONST_14 = 0.332


def build_player(
    idx: int, team_id: int, x: float, y: float,
    vx: float = 0.0, vy: float = 0.0, orientation: float = 0.0,
    action: str = "Idle", stance: str = "Balanced", agent_id: str | None = None,
    stamina: float = 1.0, f6: int = 0, f11: int = 0, f12: float = 0.0,
    f13: bool = False,
) -> list:
    """Build one player row (wire layout):
    idx5 = stamina 0..1, idx6 = state enum, idx7 isSprinting (always False), idx11 = animation enum, idx12 = |v|, idx13 = sprint flag,
    idx14 = constant 0.332 (NOT stamina)."""
    return [
        idx, team_id, [float(x), float(y)], [float(vx), float(vy)], float(orientation),
        float(stamina), # idx5 stamina
        int(f6),        # idx6 state enum
        False,
        action,         # idx8 action state
        stance,         # idx9 stance
        agent_id or f"agentId_{idx}",  # idx10
        int(f11),       # idx11 animation enum
        float(f12),     # idx12 speed magnitude |v|
        bool(f13),      # idx13 sprint flag
        PLAYER_CONST_14,
    ]
