"""AgentCore client for the match engine.

Invokes a Bedrock AgentCore Runtime and parses the streaming SSE response to
extract the model's text.

Two entry points:
  - `invoke_agent_runtime(...)`  — single call, hard timeout via SIGALRM (main
    thread only). Used for the one-off fitness test (Task 5.3).
  - `invoke_players(...)`        — parallel fan-out of the 10 per-tick calls with
    a per-call wall-clock timeout enforced via a thread pool (SIGALRM does NOT
    work in worker threads, so the fan-out must not rely on it). Returns a
    structured PlayerResult per player so the tick loop can decide
    "hold last command" on timeout / malformed / error (Req 4.4, 5.5).

The engine sends each agent the RAW tick payload (Req 3.5);
this module returns the model's reply text VERBATIM and does not parse it —
command parsing lives in the engine (Task 3.2).
"""

from __future__ import annotations

import json
import logging
import signal
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import dataclass, field
from typing import Optional

from .constants import DECISION_TIMEOUT_S, PLAYERS_PER_TEAM

# boto3/botocore are imported lazily inside _agentcore_client() so this module
# (and its pure SSE-parse + fan-out logic) can be imported and unit-tested in
# environments without boto3 installed (it is provided by the Lambda runtime).

logger = logging.getLogger(__name__)


class AgentCoreTimeoutError(Exception):
    """Raised when an AgentCore Runtime invocation exceeds its timeout."""


# ---------------------------------------------------------------------------
# Structured per-player result
# ---------------------------------------------------------------------------

# outcome values
OK = "ok"
TIMEOUT = "timeout"
ERROR = "error"


@dataclass
class PlayerResult:
    """Result of invoking one player's agent for one tick.

    `text` is the raw model reply (may be empty). `outcome` tells the tick loop
    how to treat it. On TIMEOUT/ERROR — or OK with empty/unparseable text — the
    engine holds the player's last command (Req 4.4, 5.5). Parsing/"malformed"
    classification is the engine's job; this layer only reports transport-level
    outcome + the raw text.
    """

    player_id: int
    outcome: str                      # OK | TIMEOUT | ERROR
    text: str = ""
    latency_ms: int = 0
    usage: dict = field(default_factory=dict)
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.outcome == OK


# ---------------------------------------------------------------------------
# SSE parsing (shared)
# ---------------------------------------------------------------------------

def _parse_sse_response(response) -> tuple[str, dict]:
    """Extract (text, usage) from an AgentCore invoke response stream."""
    agent_response = ""
    usage_info: dict = {}
    response_stream = response.get("response") or response.get("body")
    if not response_stream:
        return agent_response, usage_info

    if hasattr(response_stream, "read"):
        raw = response_stream.read().decode("utf-8")
    else:
        raw = str(response_stream)

    got_complete = False
    for line in raw.split("\n"):
        line = line.strip()
        if not line.startswith("data: "):
            continue
        data_str = line[6:]
        try:
            parsed = json.loads(data_str)
            if isinstance(parsed, dict):
                # Structured SSE event: {usage_summary}, {complete_message}, or
                # a streamed {data: "..."} chunk.
                if "usage_summary" in parsed:
                    usage_info = parsed["usage_summary"]
                    if got_complete:
                        break
                if "complete_message" in parsed:
                    agent_response = parsed["complete_message"]
                    got_complete = True
                    if usage_info:
                        break
                elif not got_complete and isinstance(parsed.get("data"), str):
                    agent_response += parsed["data"]
            elif isinstance(parsed, str):
                # Bare JSON-string data line: `data: "<text>"` decodes to a str.
                # This is the shape the match agents actually emit (the whole
                # command list as one quoted JSON string). Treat it as the reply
                # text — NOT a dict (parsed.get(...) would crash, which is the
                # bug that made every agent reply error out → players froze).
                if not got_complete:
                    agent_response += parsed
            # any other JSON scalar (number/bool/null) is ignored
        except json.JSONDecodeError:
            if not got_complete:
                if data_str.startswith('"') and data_str.endswith('"'):
                    try:
                        agent_response += json.loads(data_str)
                    except json.JSONDecodeError:
                        agent_response += data_str[1:-1]
                else:
                    agent_response += data_str
    return agent_response, usage_info


def _agentcore_client():
    import boto3  # lazy — provided by the Lambda runtime
    from botocore.config import Config

    return boto3.client(
        "bedrock-agentcore",
        config=Config(read_timeout=90, connect_timeout=10, retries={"max_attempts": 0}),
    )


def _normalise_session_id(session_id: Optional[str]) -> str:
    """Return an AgentCore runtimeSessionId (>= 33 chars) that is STABLE for a
    given input.

    AgentCore keeps per-session warmth: the first call on a new session pays a
    ~4s cold start, subsequent calls on the SAME session answer in ~0.8s. The
    match invokes the same player every ~2s tick with a stable logical id
    (`m-<match8>-<team>-<idx>`), so warmth should carry across ticks — but a
    short id must be padded to 33 chars. Padding with a FRESH random UUID per
    call (the old behaviour) produced a brand-new session every tick, so every
    invoke was a cold ~4s start and got clipped by the decision timeout → the
    match froze. We therefore pad DETERMINISTICALLY: the same input always maps
    to the same session id, preserving warmth across ticks."""
    if session_id:
        if len(session_id) < 33:
            # deterministic pad: repeat the id's chars (never random) up to 33.
            pad = ("-" + session_id) * ((33 - len(session_id)) // (len(session_id) + 1) + 1)
            session_id = (session_id + pad)[:max(33, len(session_id))]
        return session_id
    return str(uuid.uuid4()) + "-" + str(uuid.uuid4())


def _do_invoke(runtime_arn: str, payload: dict, session_id: Optional[str]) -> tuple[str, dict]:
    """The raw invoke (no timeout mechanism) — shared by both entry points."""
    client = _agentcore_client()
    response = client.invoke_agent_runtime(
        agentRuntimeArn=runtime_arn,
        runtimeSessionId=_normalise_session_id(session_id),
        payload=json.dumps(payload).encode("utf-8"),
        contentType="application/json",
        accept="application/json",
    )
    return _parse_sse_response(response)


# ---------------------------------------------------------------------------
# Single call with SIGALRM hard timeout (main thread only) — fitness test
# ---------------------------------------------------------------------------

def invoke_agent_runtime(
    runtime_arn: str,
    payload: dict,
    timeout: int = 90,
    session_id: Optional[str] = None,
) -> tuple[str, dict]:
    """Invoke a single runtime with a hard SIGALRM timeout.

    NOTE: SIGALRM only works on the main thread. Use this for one-off calls
    (e.g. the fitness test). For the per-tick fan-out of 10 players, use
    `invoke_players`, which enforces timeouts via a thread pool instead.

    Raises AgentCoreTimeoutError on timeout.
    """

    def _handler(signum, frame):
        raise AgentCoreTimeoutError(f"AgentCore invocation timed out after {timeout}s")

    old = signal.signal(signal.SIGALRM, _handler)
    signal.alarm(int(timeout))
    try:
        return _do_invoke(runtime_arn, payload, session_id)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


# ---------------------------------------------------------------------------
# Parallel fan-out for the per-tick 10-agent invocation
# ---------------------------------------------------------------------------

def invoke_one(call: dict, invoke_fn=None, idx: int = 0) -> PlayerResult:
    """Invoke ONE player's agent (no timeout here) and wrap the outcome.

    Shared by `invoke_players` (collective-deadline fan-out) and the per-agent
    independent tick scheduler in `tick.py`, which keeps each call's
    future alive across decision ticks so a slow agent's late reply is still
    applied. `call` has the same shape as for `invoke_players`.
    """
    import time
    if invoke_fn is None:
        invoke_fn = _do_invoke
    pid = int(call.get("player_id", idx))
    t0 = time.time()
    try:
        text, usage = invoke_fn(call["runtime_arn"], call["payload"], call.get("session_id"))
        return PlayerResult(
            player_id=pid,
            outcome=OK,
            text=text or "",
            latency_ms=int((time.time() - t0) * 1000),
            usage=usage or {},
        )
    except Exception as e:  # noqa: BLE001 — transport errors become ERROR outcome
        return PlayerResult(
            player_id=pid,
            outcome=ERROR,
            latency_ms=int((time.time() - t0) * 1000),
            error=str(e)[:300],
        )


def invoke_players(
    calls: list[dict],
    timeout: float = DECISION_TIMEOUT_S,
    invoke_fn=None,
) -> list[PlayerResult]:
    """Invoke up to 2 teams' worth of agents concurrently for one tick.

    `calls` is a list of dicts, one per player being invoked, each with:
        {"player_id": int, "runtime_arn": str, "payload": dict,
         "session_id": Optional[str]}

    Each call is run in a worker thread; the per-call wall-clock `timeout`
    (default 5s, Req 4.4) is enforced via `future.result(timeout=...)`. A call
    that overruns yields outcome=TIMEOUT; an exception yields outcome=ERROR;
    otherwise OK with the raw reply text (which may be empty — the engine treats
    empty/unparseable as "hold last command").

    `invoke_fn` is injectable for testing (defaults to the real `_do_invoke`);
    it must have signature (runtime_arn, payload, session_id) -> (text, usage).

    Results are returned in the same order as `calls`.
    """
    if invoke_fn is None:
        invoke_fn = _do_invoke

    n = len(calls)
    results: list[Optional[PlayerResult]] = [None] * n
    if n == 0:
        return []

    import time

    def _one(idx: int, call: dict) -> PlayerResult:
        return invoke_one(call, invoke_fn, idx)

    max_workers = max(1, min(n, 2 * PLAYERS_PER_TEAM))
    # IMPORTANT: enforce a single COLLECTIVE deadline across all futures and do
    # NOT block on pool shutdown. The calls run concurrently, so the whole tick
    # should return ~`timeout` after submission — not `timeout × n`. We also must
    # not wait for slow worker threads to finish (an AgentCore call can run
    # up to botocore's read timeout). In the near-realtime hub a tick's wall
    # clock must stay under the tick duration, so we collect whatever is ready by
    # the shared deadline, mark the rest TIMEOUT, and let orphaned threads die on
    # their own (shutdown(wait=False)). A timed-out player holds its last command.
    pool = ThreadPoolExecutor(max_workers=max_workers)
    try:
        futures = {pool.submit(_one, i, call): i for i, call in enumerate(calls)}
        deadline = time.monotonic() + timeout
        for i in range(n):
            pid = int(calls[i].get("player_id", i))
            # find the future for call i
            fut = next(f for f, idx in futures.items() if idx == i)
            remaining = max(0.0, deadline - time.monotonic())
            try:
                results[i] = fut.result(timeout=remaining)
            except FutureTimeoutError:
                results[i] = PlayerResult(
                    player_id=pid, outcome=TIMEOUT, latency_ms=int(timeout * 1000),
                    error=f"agent did not respond within {timeout}s",
                )
            except Exception as e:  # noqa: BLE001
                results[i] = PlayerResult(player_id=pid, outcome=ERROR, error=str(e)[:300])
    finally:
        # Don't block the tick waiting for straggler threads; they finish/abort
        # on their own. (Python <3.9 has no cancel_futures; wait=False suffices.)
        pool.shutdown(wait=False)

    return [r for r in results if r is not None]
