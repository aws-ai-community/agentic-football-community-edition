# Game Hub transport decision (Task 8.2)

**Decision: on-demand AWS Fargate task per live match (scale-to-zero). NOT API
Gateway WebSocket.**

## Why not API Gateway WebSocket
The Track B work established the Unity client's hard requirements:

- **Raw binary WebSocket** carrying gRPC-Web length-framed MessagePack.
- A **custom subprotocol** `cs-grpc-bridge-v1` that the server must echo in the
  upgrade (Unity closes immediately otherwise).
- A **stateful, per-connection MagicOnion handshake** where the server echoes the
  client's live invocation hashes (`[1,H1,None]` → `[1,H1,...]`, `[2,H2,...]` →
  join-ack echoing H2), then streams `~50 Hz` state frames.

API Gateway WebSocket terminates the socket and delivers **discrete JSON-ish
messages to a Lambda per frame**; it does not pass a custom `Sec-WebSocket-
Protocol` through, and it has no place for the persistent per-connection RPC
state MagicOnion needs. So it cannot carry this protocol cleanly.

## Chosen transport
A **Fargate task started per live match** hosts the WebSocket hub
(`game_hub.py`), speaking the connect choreography
but sourcing frames from the engine:

- **Live match:** the Match Runner publishes frames to a `LiveFrameSource`
  (in-process for a co-located runner, or via a shared buffer); the hub tails it.
- **Replay:** the hub loads the completed match's stored frames from S3
  (`matches/{id}/frames.json`) into a `ReplayFrameSource`.

Both go through `frame_encoder.py`, which applies the coordinate contract
(engine `(x,y)` → protocol `[x, height≈0, y]`).

## Scale-to-zero (no always-on cost, Req 6 / 10.4)
- The task is launched **on match start** by the practice-match Lambda as a
  standalone `ecs RunTask` (no ECS service, so nothing restarts it). One shared
  hub serves all matches; the process **exits by itself** and the task stops:
  - **Idle timeout** (`IDLE_TIMEOUT_S`, default 300 s; CDK `idleTimeoutSeconds`):
    after at least one match was joined, every match has finished and no viewer
    has been connected for this long. A match still in play keeps the hub alive,
    so a viewer dropping mid-match never stops it.
  - **Startup timeout** (`STARTUP_TIMEOUT_S`, default 600 s; CDK
    `startupTimeoutSeconds`): the hub started but no match join ever arrived.
  - SIGTERM (ECS stop) takes the same exit path.
  Policy lives in `lifecycle.py` (`HubLifecycle`, injectable clock).
- **Endpoint row cleanup:** the hub registers `af-hub-endpoints` row
  `match_id='__active_hub__'` with a `task_id` (its ECS TaskARN). On exit it
  deletes that row first, with `ConditionExpression task_id = :me`, so a newer
  hub's row is never removed (a failed condition is ignored). The row TTL still
  cleans up after a crash.
- **Next match:** with the row gone and no running task, the practice-match
  Lambda's `launchHubTask` starts a fresh hub; the edge resolver returns 503 until
  that hub registers, and the viewer keeps polling `ready`. While an old hub is
  still shutting down (a few seconds) the Lambda reports `ready:false`.
- Idle cost ≈ $0: no task runs between matches. This mirrors the Match Runner's
  scale-to-zero Lambda (Task 7.3) — no persistent renderer infrastructure.

## What is built here (offline-proven)
- `protocol.py` — framing + message builders (+ the method-tag hashes).
- `frame_encoder.py` — engine snapshot → protocol frames (coordinate contract).
- `frame_source.py` — `LiveFrameSource` (tail) + `ReplayFrameSource` (S3).
- `game_hub.py` — the handshake/stream choreography, fed by a `FrameSource`.

The actual Fargate task definition + `RunTask` wiring is infra that requires a
deploy (Docker image of this hub) and is a thin wrapper over `game_hub.serve`;
the protocol/encoder/source layers it depends on are fully unit-tested here.
