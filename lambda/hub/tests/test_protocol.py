"""Protocol round-trip conformance test (Task 8.2 / 2.5 enabler).

Encodes server messages with hub/protocol.py, then decodes them back and
asserts the structure matches the Unity client expects.
Also verifies our frames decode with gRPC deframe + msgpack.

Run: python3 hub/tests/test_protocol.py  (or via pytest)
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from hub import protocol as p  # noqa: E402


def test_frame_roundtrip():
    payload = b"hello-msgpack"
    framed = p.frame(payload)
    assert framed[0] == 0
    assert list(p.deframe(framed)) == [payload]


def test_multiple_frames_in_one_blob():
    blob = p.frame(b"aa") + p.frame(b"bbb") + p.frame(b"c")
    assert list(p.deframe(blob)) == [b"aa", b"bbb", b"c"]


def test_negotiate_and_handshake_shape():
    assert p.NEGOTIATE == [-1, 0, 12]
    hs = p.handshake_ack(-515847164)
    assert hs == [1, -515847164, ["1.0.0", "1.0.0"]]


def test_join_ack_shape():
    ja = p.join_ack(-1867720047, viewer_id=0)
    assert ja[0] == 2 and ja[1] == -1867720047
    assert ja[2][1] == "Spectator"


def test_state_frame_matches_layout():
    ball = [[0.0, 0.157, -1.0], [0.0, 0.0, 0.0], True, None, [0, 0, 0], [0, 0, 0], -1]
    players = [p.build_player(i, 0, -5.5 + i, 0.0) for i in range(5)] + \
              [p.build_player(i, 1, 5.5 - i, 0.0) for i in range(5)]
    msg = p.state_frame(709330733, tick=262, game_time=0.0, play_mode=1,
                        score_home=0, score_away=0, ball=ball, players=players,
                        phase=1, countdown=30.0)
    # encode → decode round trip
    decoded = p.unpack(p.pack(msg))[0]
    assert decoded[0] == 709330733
    st = decoded[1]
    assert st[0] == 262            # tick
    assert st[2] == 1              # playMode
    assert st[3] is None
    assert st[4] == [0, 0]         # score
    assert len(st[6]) == 10        # players
    assert st[8] == 1              # phase
    assert st[9] == 30.0           # countdown
    # player layout: 15 fields, position at idx2
    pl = st[6][0]
    assert len(pl) == 15
    assert pl[0] == 0 and pl[1] == 0
    assert pl[2] == [-5.5, 0.0]


def test_metadata_frame_field_order():
    meta = p.metadata_frame(
        -1682503924, "Team Alpha", "Total Attack United",
        "1-2-1", "", "Coach A", "", "a,b,c,d,e", "f,g,h,i,j", 120,
        "#ECECEC", "#F3AFC4", "logo1", "", "agentId_0", "agentId_0", "GK,D,M,F,F",
    )
    fields = p.unpack(p.pack(meta))[0][1]
    assert fields[0] == "Team Alpha"
    assert fields[2] == "1-2-1"     # home formation
    assert fields[8] == 120         # match seconds


def test_meta_has_37_fields_with_trailer_60():
    """META has 37 fields; field 36 is the integer 60."""
    from hub import game_hub as gh
    meta = p.unpack(p.pack(gh.build_metadata_frame({"name": "H"}, {"name": "A"})))[0]
    assert meta[0] == p.META_HASH
    assert len(meta[1]) == p.META_FIELD_COUNT == 37
    assert meta[1][36] == p.META_TRAILER_VALUE == 60


def test_client_join_message_decodes():
    # Simulate the client's JOIN and confirm we can read matchId + side.
    join = p.pack([2, -1867720047, ["ee534146-6946-4be4-a451-d5b783774514", "home"]])
    msg = p.unpack(join)[0]
    assert msg[0] == 2
    assert msg[2] == ["ee534146-6946-4be4-a451-d5b783774514", "home"]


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
