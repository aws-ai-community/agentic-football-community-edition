"""Tests for the AgentCore fan-out client (Task 1.3).

Uses a stubbed invoke_fn — no AWS calls. Runnable via pytest or directly:
`python3 engine/tests/test_agentcore_client.py`.

Covers: OK path, per-call TIMEOUT (→ engine holds last command), ERROR path,
empty-text OK (engine treats as hold), and result ordering under concurrency.
"""

import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from engine import agentcore_client as ac  # noqa: E402


def _make_calls(n):
    return [
        {"player_id": i, "runtime_arn": f"arn:...:runtime/p{i}", "payload": {"i": i}}
        for i in range(n)
    ]


def test_all_ok_returns_text_in_order():
    def stub(arn, payload, session_id):
        return (f'[{{"commandType":"MOVE_TO","playerId":{payload["i"]},'
                f'"parameters":{{}},"duration":0}}]', {"outputTokens": 5})

    res = ac.invoke_players(_make_calls(10), timeout=2.0, invoke_fn=stub)
    assert len(res) == 10
    assert [r.player_id for r in res] == list(range(10))  # order preserved
    assert all(r.ok for r in res)
    assert all(str(r.player_id) in r.text for r in res)


def test_timeout_marks_player_not_the_whole_batch():
    def stub(arn, payload, session_id):
        if payload["i"] == 3:
            time.sleep(5)  # overruns the 1s timeout
        return ("[]", {})

    res = ac.invoke_players(_make_calls(5), timeout=1.0, invoke_fn=stub)
    by_id = {r.player_id: r for r in res}
    assert by_id[3].outcome == ac.TIMEOUT       # only player 3 timed out
    assert not by_id[3].ok
    assert all(by_id[i].ok for i in (0, 1, 2, 4))  # others fine → match continues


def test_slow_agent_does_not_stall_the_batch_beyond_timeout():
    """Near-realtime invariant: a slow agent must NOT make the tick take longer
    than `timeout`. invoke_players enforces a single collective deadline and does
    not block on straggler threads, so the whole call returns ~timeout even when
    one agent runs far past it (which would otherwise starve the live viewer)."""
    def stub(arn, payload, session_id):
        if payload["i"] == 0:
            time.sleep(10)       # a very slow agent (far beyond the tick budget)
        return ("[]", {})

    t0 = time.monotonic()
    res = ac.invoke_players(_make_calls(5), timeout=1.0, invoke_fn=stub)
    elapsed = time.monotonic() - t0

    # Must return close to the 1s deadline, NOT ~10s waiting on the slow thread.
    assert elapsed < 3.0, f"invoke_players blocked {elapsed:.1f}s — stalls live sim"
    by_id = {r.player_id: r for r in res}
    assert by_id[0].outcome == ac.TIMEOUT            # slow agent forfeits its tick
    assert all(by_id[i].ok for i in (1, 2, 3, 4))    # the rest decided normally
    assert len(res) == 5                             # all players accounted for


def test_error_is_isolated():
    def stub(arn, payload, session_id):
        if payload["i"] == 2:
            raise RuntimeError("runtime unreachable")
        return ("[]", {})

    res = ac.invoke_players(_make_calls(4), timeout=2.0, invoke_fn=stub)
    by_id = {r.player_id: r for r in res}
    assert by_id[2].outcome == ac.ERROR
    assert "unreachable" in (by_id[2].error or "")
    assert all(by_id[i].ok for i in (0, 1, 3))


def test_empty_text_is_ok_but_engine_will_hold():
    # Empty/whitespace reply is a transport OK; the engine decides to hold.
    def stub(arn, payload, session_id):
        return ("", {})

    res = ac.invoke_players(_make_calls(2), timeout=2.0, invoke_fn=stub)
    assert all(r.ok and r.text == "" for r in res)


def test_empty_calls_returns_empty():
    assert ac.invoke_players([], timeout=1.0, invoke_fn=lambda *a: ("", {})) == []


def test_parse_sse_extracts_complete_message():
    class _Stream:
        def __init__(self, s): self._s = s.encode()
        def read(self): return self._s
    raw = 'data: {"complete_message":"[{\\"commandType\\":\\"SHOOT\\"}]"}\n' \
          'data: {"usage_summary":{"outputTokens":7}}\n'
    text, usage = ac._parse_sse_response({"response": _Stream(raw)})
    assert "SHOOT" in text
    assert usage.get("outputTokens") == 7


def test_parse_sse_bare_json_string_line():
    """The match agents emit the command list as a single quoted JSON string:
    `data: "[{...}]"`. json.loads() of that yields a Python str, NOT a dict —
    the old parser did parsed.get("data") and crashed with 'str'.get, turning
    EVERY agent reply into an error so players never moved. The parser must treat
    a bare string as the reply text."""
    class _Stream:
        def __init__(self, s): self._s = s.encode()
        def read(self): return self._s
    raw = 'data: "[{\\"commandType\\":\\"MOVE_TO\\",\\"playerId\\":0}]"\n\n'
    text, _usage = ac._parse_sse_response({"response": _Stream(raw)})
    assert "MOVE_TO" in text
    # and it must round-trip to a usable command
    import json as _json
    assert _json.loads(text)[0]["commandType"] == "MOVE_TO"


def test_normalise_session_id_is_deterministic_and_padded():
    """A short logical session id must pad to >= 33 chars DETERMINISTICALLY so
    the same id reused each tick maps to the same AgentCore session (preserving
    per-session warmth). Padding with a fresh UUID per call (the old bug) made
    every tick a cold ~4s start that the decision timeout clipped → frozen
    match."""
    sid = "m-f7172bf3-0-0"
    a = ac._normalise_session_id(sid)
    b = ac._normalise_session_id(sid)
    assert a == b                      # stable across calls (warmth preserved)
    assert len(a) >= 33                # satisfies AgentCore minimum
    # distinct logical ids stay distinct (sessions don't collide across players)
    assert ac._normalise_session_id("m-f7172bf3-0-1") != a


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except AssertionError as e:
                failures += 1
                print(f"FAIL {name}: {e}")
            except Exception as e:  # noqa: BLE001
                failures += 1
                print(f"ERROR {name}: {type(e).__name__}: {e}")
    print(f"\n{'ALL PASSED' if not failures else str(failures) + ' FAILED'}")
    sys.exit(1 if failures else 0)
