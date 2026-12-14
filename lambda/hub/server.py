"""Task 8.2 / G2 — on-demand SHARED Game Hub container entrypoint ($0-idle).

ONE Fargate task serves ALL matches (a single
`wss://game.agentic-football.aws.dev` endpoint). It is launched on the first
match start and reused for subsequent matches; it self-terminates when idle so
nothing runs (or bills) between matches.

Why shared (not per-match): the Unity client connects to a fixed URL
`wss://<host>/ISoccerGameHub/Connect` and carries the match id ONLY in its
MagicOnion JOIN message (`[2, hash, [matchId, side]]`) — never in the URL. So
the edge can't route per-match by URL; instead there is one hub, registered
under a FIXED key, and it resolves each connection's match from the join.

Front door (trust-free `wss://`, no domain / no self-signed cert):
  Viewer → wss://<dist>.cloudfront.net/ISoccerGameHub/Connect
         → CloudFront (WS passthrough, free trusted cert)
         → Lambda@Edge origin-request: looks up THE active hub's public DNS in
           `af-hub-endpoints` (fixed key) and sets the origin
         → this task (plain ws:// on the container; CloudFront terminates TLS)
         → client JOIN names the match; the hub runs/streams THAT match.

On boot the task discovers its own public IP+DNS (ECS metadata → ENI) and writes
it under the fixed key so the edge can find it. Each match's simulation is
started LAZILY the first time a viewer joins that match (its spec is loaded from
DynamoDB by match id); several matches can run concurrently in-process.

Env:
  PORT             (default 8765)
  FRAME_BUCKET     S3 bucket for stored frames/raw-replies
  MATCHES_TABLE / SESSIONS_TABLE / TEAMS_TABLE / AGENTS_TABLE / BOT_TEAMS_TABLE /
  STANDINGS_TABLE  DynamoDB tables (spec load + persist)
  HUB_ENDPOINTS_TABLE  DynamoDB af-hub-endpoints (edge lookup; FIXED key)
  IDLE_TIMEOUT_S   kept for compatibility (default 300); the exit after the
                   last match is governed by POST_MATCH_GRACE_S.
  STARTUP_TIMEOUT_S  exit if no match join arrives within this long after start
                   (default 600)
  POST_MATCH_GRACE_S exit this long after the last match finished (or the last
                   join of an in-play match), once no match is in play (default
                   600). Viewers connected to a finished match do NOT keep the
                   hub alive; their sockets are closed cleanly on exit.
  MAX_TASK_LIFETIME_S  after this long the hub DRAINS: it refuses new matches
                   (the launcher then starts a fresh hub), lets matches in play
                   finish, then exits with no grace wait (default 3600)
  MAX_MATCH_DURATION_S  a match in play longer than this is stuck: the hub ends
                   it and exits, logging an error (default 1200)
  ENDPOINT_TTL_S   endpoint row TTL written to DynamoDB (default 900)
  HEARTBEAT_S      how often the endpoint row is refreshed (default 60); the
                   external reaper Lambda reads it
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import threading
import time
import urllib.request
import uuid
from typing import Optional
from urllib.parse import parse_qs, urlparse

from . import game_hub
from .lifecycle import HubLifecycle
from .frame_source import LiveFrameSource, ReplayFrameSource

PORT = int(os.environ.get("PORT", "8765"))
FRAME_BUCKET = os.environ.get("FRAME_BUCKET", "")
MATCHES_TABLE = os.environ.get("MATCHES_TABLE", "")
HUB_ENDPOINTS_TABLE = os.environ.get("HUB_ENDPOINTS_TABLE", "")
IDLE_TIMEOUT_S = float(os.environ.get("IDLE_TIMEOUT_S", "300"))
STARTUP_TIMEOUT_S = float(os.environ.get("STARTUP_TIMEOUT_S", "600"))
POST_MATCH_GRACE_S = float(os.environ.get("POST_MATCH_GRACE_S", "600"))
MAX_TASK_LIFETIME_S = float(os.environ.get("MAX_TASK_LIFETIME_S", "3600"))
MAX_MATCH_DURATION_S = float(os.environ.get("MAX_MATCH_DURATION_S", "1200"))
STATUS_KEY_PREFIX = "task:"   # per-task status rows (read by the reaper)
ENDPOINT_TTL_S = int(os.environ.get("ENDPOINT_TTL_S", "900"))
HEARTBEAT_S = float(os.environ.get("HEARTBEAT_S", "60"))

# Spec-source tables (each match's sim loads its spec from DynamoDB by match_id,
# learned from the client's JOIN message). Defaults match the CDK.
SESSIONS_TABLE = os.environ.get("SESSIONS_TABLE", "af-sessions")
TEAMS_TABLE = os.environ.get("TEAMS_TABLE", "af-teams")
AGENTS_TABLE = os.environ.get("AGENTS_TABLE", "af-agents")
BOT_TEAMS_TABLE = os.environ.get("BOT_TEAMS_TABLE", "af-bot-teams")
STANDINGS_TABLE = os.environ.get("STANDINGS_TABLE", "af-standings")

# The ONE shared hub registers itself in af-hub-endpoints under this FIXED key
# (not per-match) so the edge resolver always finds "the active hub" regardless
# of match — the match id isn't in the connection URL. Must match the edge
# resolver's inlined key.
ACTIVE_HUB_KEY = os.environ.get("ACTIVE_HUB_KEY", "__active_hub__")

# "replay" mode serves a single completed match from S3 (dev/manual); default
# "live" is the shared multi-match hub.
HUB_MODE = os.environ.get("HUB_MODE", "live").lower()
# Optional single-match replay target (dev only).
MATCH_ID = os.environ.get("MATCH_ID", "")


def _clients():
    import boto3
    return boto3.client("s3"), boto3.resource("dynamodb")


def _private_ipv4_from_metadata(meta: dict) -> Optional[str]:
    """Pull the task's private IPv4 (and, if ever present, public) from v4 metadata."""
    for container in meta.get("Containers", []):
        for ni in container.get("Networks", []):
            # If AWS ever surfaces a public IP here, prefer it (future-proof).
            for key in ("PublicIPv4Address", "publicIPv4Address"):
                if ni.get(key):
                    return str(ni[key])  # (handled by caller as already-public)
    return None


def _private_addrs_from_metadata(meta: dict) -> list[str]:
    out: list[str] = []
    for container in meta.get("Containers", []):
        for ni in container.get("Networks", []):
            for addr in ni.get("IPv4Addresses", []) or []:
                if addr:
                    out.append(str(addr))
    return out


def discover_public_endpoint(fetch=urllib.request.urlopen, ec2_client=None) -> tuple[Optional[str], Optional[str]]:
    """Discover the task's own PUBLIC IPv4 **and public DNS name**.

    Returns `(public_ip, public_dns_name)` — either may be None.

    IMPORTANT: the ECS task metadata endpoint (v4) on Fargate exposes only the
    task's **private** IP in its `Networks` block — the public IP is assigned to
    the ENI by EC2 and is NOT in the metadata response. (The old code looked for
    a `PublicIPv4Address` key that is never present, so it always returned None
    → the endpoint was never registered → the edge had no origin → the Unity
    client sat on "Waiting for server".)

    So: read the task's private IPv4 from metadata, then resolve the matching
    ENI's public IP **and public DNS name** via `ec2:DescribeNetworkInterfaces`
    (filter `addresses.private-ip-address`).

    The DNS name matters: a CloudFront custom origin resolves its `domainName`
    via DNS, so it must be a hostname — a bare IP yields a 502 "couldn't resolve
    the origin domain name". The ENI's public DNS name (e.g.
    `ec2-<ip>.compute-1.amazonaws.com`) resolves to the public IP and is what the
    edge resolver should use as the origin.
    """
    base = os.environ.get("ECS_CONTAINER_METADATA_URI_V4") or os.environ.get("ECS_CONTAINER_METADATA_URI")
    if not base:
        return None, None
    try:
        with fetch(f"{base}/task", timeout=2) as r:
            meta = json.loads(r.read().decode("utf-8"))
    except Exception:  # noqa: BLE001
        return None, None

    # 1) If a public IP is ever present directly in metadata, use it (no DNS name).
    direct = _private_ipv4_from_metadata(meta)
    if direct:
        return direct, None

    # 2) Resolve the public IP + DNS name from the ENI via EC2, keyed by private IP.
    private_ips = _private_addrs_from_metadata(meta)
    if not private_ips:
        return None, None
    try:
        if ec2_client is None:
            import boto3
            ec2_client = boto3.client("ec2")
        resp = ec2_client.describe_network_interfaces(
            Filters=[{"Name": "addresses.private-ip-address", "Values": private_ips}],
        )
        for eni in resp.get("NetworkInterfaces", []):
            assoc = eni.get("Association") or {}
            pub = assoc.get("PublicIp")
            dns = assoc.get("PublicDnsName")
            if pub:
                return str(pub), (str(dns) if dns else None)
    except Exception as e:  # noqa: BLE001
        print(f"[hub] public-endpoint lookup via EC2 failed: {type(e).__name__}: {e}", flush=True)
    return None, None


def discover_public_ip(fetch=urllib.request.urlopen, ec2_client=None) -> Optional[str]:
    """Back-compat shim: just the public IP (see discover_public_endpoint)."""
    ip, _dns = discover_public_endpoint(fetch=fetch, ec2_client=ec2_client)
    return ip


def resolve_task_id(fetch=urllib.request.urlopen) -> str:
    """Identity of THIS hub task: the ECS TaskARN, else a random id (local runs)."""
    base = os.environ.get("ECS_CONTAINER_METADATA_URI_V4") or os.environ.get("ECS_CONTAINER_METADATA_URI")
    if base:
        try:
            with fetch(f"{base}/task", timeout=2) as r:
                arn = json.loads(r.read().decode("utf-8")).get("TaskARN")
            if arn:
                return str(arn)
        except Exception:  # noqa: BLE001
            pass
    return f"local-{uuid.uuid4()}"


def register_endpoint(ddb, match_id: str, ip: str, port: int,
                      now: Optional[float] = None, dns_name: Optional[str] = None,
                      task_id: Optional[str] = None) -> None:
    """Publish this task's endpoint so the Lambda@Edge origin resolver finds it.

    Stores both `ip` and (when known) `dns_name`. The edge resolver prefers the
    DNS name as the CloudFront origin domain (a bare IP fails DNS resolution at
    the edge → 502); the IP is kept for diagnostics / fallback.
    """
    if not (HUB_ENDPOINTS_TABLE and match_id and ip):
        return
    ts = int(now if now is not None else time.time())
    item = {
        "match_id": match_id,
        "ip": ip,
        "port": port,
        "registered_at": ts,
        "expires_at": ts + ENDPOINT_TTL_S,   # DynamoDB TTL cleans up stale rows
    }
    if dns_name:
        item["dns_name"] = dns_name
    if task_id:
        item["task_id"] = task_id
    ddb.Table(HUB_ENDPOINTS_TABLE).put_item(Item=item)


def heartbeat_endpoint(ddb, match_id: str, task_id: Optional[str], state: dict,
                       now: Optional[float] = None, started_at: Optional[float] = None,
                       refresh_route: bool = True) -> bool:
    """Publish liveness for the external reaper and keep the edge route alive.

    Writes the per-task status row `task:<task_id>` (heartbeat, matches in play,
    oldest in-play age, last activity, draining). While not draining it also
    extends the TTL of the routing row (`match_id`), conditional on the row still
    naming this task, so the edge keeps routing to a long-running hub."""
    if not (HUB_ENDPOINTS_TABLE and match_id and task_id):
        return False
    ts = int(now if now is not None else time.time())
    in_play = int(state.get("in_play", 0))
    table = ddb.Table(HUB_ENDPOINTS_TABLE)
    try:
        table.put_item(Item={
            "match_id": STATUS_KEY_PREFIX + task_id,
            "task_id": task_id,
            "heartbeat_at": ts,
            "started_at": int(started_at if started_at is not None else ts),
            "in_play": in_play,
            "oldest_in_play_since": (ts - int(state.get("oldest_in_play_s", 0))) if in_play else 0,
            "last_activity_at": ts if in_play else ts - int(state.get("idle_for_s", 0)),
            "draining": bool(state.get("draining", False)),
            "expires_at": ts + 6 * 3600,
        })
    except Exception as e:  # noqa: BLE001
        print(f"[hub] heartbeat failed: {type(e).__name__}: {e}", flush=True)
        return False
    if refresh_route and not state.get("draining"):
        try:
            table.update_item(
                Key={"match_id": match_id},
                UpdateExpression="SET expires_at = :exp",
                ConditionExpression="task_id = :me",
                ExpressionAttributeValues={":exp": ts + ENDPOINT_TTL_S, ":me": task_id},
            )
        except Exception as e:  # noqa: BLE001
            code = getattr(e, "response", {}).get("Error", {}).get("Code")
            if code != "ConditionalCheckFailedException":
                print(f"[hub] route refresh failed: {type(e).__name__}: {e}", flush=True)
    return True


def deregister_endpoint(ddb, match_id: str, task_id: Optional[str]) -> bool:
    """Delete the endpoint row ONLY if it still names this task (conditional
    delete), so a newer hub's row is never removed. True if deleted."""
    if not (HUB_ENDPOINTS_TABLE and match_id and task_id):
        return False
    try:
        ddb.Table(HUB_ENDPOINTS_TABLE).delete_item(
            Key={"match_id": match_id},
            ConditionExpression="task_id = :me",
            ExpressionAttributeValues={":me": task_id},
        )
        return True
    except Exception as e:  # noqa: BLE001
        code = getattr(e, "response", {}).get("Error", {}).get("Code")
        if code == "ConditionalCheckFailedException":
            return False   # row is gone or belongs to a newer hub: leave it
        print(f"[hub] endpoint deregister failed: {type(e).__name__}: {e}", flush=True)
        return False
def parse_path(path: str) -> tuple[str, str]:
    """Resolve (mode, match_id) from the WS connection path/query.

    Accepts `/replay/<id>`, `/live/<id>`, `/<id>`, `?matchId=<id>&mode=<m>`, and
    the Unity form `/<id>/ISoccerGameHub/Connect` (Unity appends that suffix to
    the --server URL). The MagicOnion suffix is stripped before taking the id,
    else the id would wrongly resolve to "Connect". Defaults to replay.
    """
    parsed = urlparse(path or "")
    qs = parse_qs(parsed.query)
    if "matchId" in qs:
        mode = (qs.get("mode", ["replay"])[0] or "replay").lower()
        return mode, qs["matchId"][0]
    parts = [seg for seg in parsed.path.split("/") if seg]
    # Drop a trailing ISoccerGameHub/... (the Unity MagicOnion hub path).
    for i, seg in enumerate(parts):
        if seg.lower() == "isoccergamehub":
            parts = parts[:i]
            break
    if len(parts) >= 2 and parts[0] in ("live", "replay"):
        return parts[0], parts[1]
    if parts:
        return "replay", parts[-1]
    return "replay", ""


def load_match(s3, ddb, match_id: str) -> tuple[Optional[ReplayFrameSource], dict, dict]:
    """Load a match's frames (S3) + record (DynamoDB) → (source, home, away)."""
    source: Optional[ReplayFrameSource] = None
    if FRAME_BUCKET and match_id:
        try:
            obj = s3.get_object(Bucket=FRAME_BUCKET, Key=f"matches/{match_id}/frames.json")
            stored = json.loads(obj["Body"].read().decode("utf-8"))
            # frames.json is the raw snapshots list; wrap into the stored-doc shape.
            if isinstance(stored, list):
                stored = {"lifecycle": [], "snapshots": stored}
            source = ReplayFrameSource.from_stored(stored)
        except Exception as e:  # noqa: BLE001
            print(f"[hub] no frames for {match_id}: {type(e).__name__}: {e}", flush=True)

    home, away = {"name": "Home"}, {"name": "Away"}
    if MATCHES_TABLE and match_id:
        try:
            item = ddb.Table(MATCHES_TABLE).get_item(Key={"match_id": match_id}).get("Item") or {}
            home = {"name": item.get("home_team_name", "Home"),
                    "formation": item.get("home_formation", "1-2-1"),
                    "players": item.get("home_players", []),
                    "coach_name": item.get("home_coach_name", ""),
                    "coach_appearance": item.get("home_coach_appearance", "")}
            away = {"name": item.get("away_team_name", "Away"),
                    "formation": item.get("away_formation", "1-2-1"),
                    "players": item.get("away_players", []),
                    "coach_name": item.get("away_coach_name", ""),
                    "coach_appearance": item.get("away_coach_appearance", "")}
        except Exception as e:  # noqa: BLE001
            print(f"[hub] no record for {match_id}: {type(e).__name__}: {e}", flush=True)
    return source, home, away


def _run_paced_pre_kickoff(L, state, live: LiveFrameSource, pace: dict) -> list:
    """Run the pre-kickoff intro and buffer the scripted choreography.

    `run_pre_kickoff` places both teams in their formation and emits the
    lifecycle events (used for persistence). We then push the FULL intro
    choreography — the phased COUNTDOWN + matching-phase STATE stream that plays
    lineup → presentations → coin toss → 3-2-1 — via `live.push_intro`, holding players at formation.

    The intro is buffered all at once with pre-computed pace_t values; the STREAM
    layer paces it to real time (and lets late joiners fast-forward to the live
    edge), so we must NOT also sleep here (that double-pacing caused the clock
    stutter). The in-play snapshots that follow are paced to play_epoch (= intro
    end) by the caller's _paced_snapshot. Sets pace['epoch'] so in-play game_time
    aligns to the moment the intro ends."""
    import time as _t

    events: list = []
    L.run_pre_kickoff(state, on_event=events.append)   # places formation + events

    # Formation snapshot: players held fixed for the whole intro.
    players = [
        {"team": p.team_id, "idx": p.idx, "x": p.x, "y": p.y}
        for p in state.players
    ]
    ball = {"x": state.ball.x, "y": state.ball.y}
    intro_end = live.push_intro(
        players, ball, kickoff_team=getattr(state, "mode_team_id", None))
    pace["epoch"] = _t.monotonic() + float(intro_end)
    return events


# Max wait for the viewer to drain the stream before the session is completed.
DRAIN_WAIT_S = float(os.environ.get("HUB_DRAIN_WAIT_S", "30"))


def run_live_simulation(ddb, s3, match_id: str, live: LiveFrameSource) -> None:
    """Drive the engine for `match_id` and feed `live` as frames are computed.

    Runs in a background thread. Loads the spec from DynamoDB, plays the
    pre-kickoff intro (countdown/go-live) then the match, pushing every lifecycle
    event + ~50 Hz snapshot into the LiveFrameSource so connected viewers see it
    in near-realtime. Closes the source at the whistle and persists the completed
    match (frames + record + session status) so replay/history keep working.
    """
    from engine import constants as c
    from engine import formations as F
    from engine import lifecycle as L
    from engine import match as M
    from engine.state import MatchState
    from engine import tick as T
    from . import match_loader
    from . import persist as P

    log = lambda m: print(f"[sim:{match_id}] {m}", flush=True)   # noqa: E731

    try:
        spec = match_loader.load_match_spec(
            ddb, match_id,
            sessions_table=SESSIONS_TABLE, teams_table=TEAMS_TABLE,
            agents_table=AGENTS_TABLE, bot_teams_table=BOT_TEAMS_TABLE,
        )
    except Exception as e:  # noqa: BLE001
        log(f"spec load failed: {type(e).__name__}: {e}")
        live.close()
        return

    log(f"home={spec.home.get('name')!r} vs away={spec.away.get('name')!r} "
        f"({len(spec.runtime_arns)} agents)")

    # Mark the session in_progress now that the sim is actually starting.
    try:
        P.mark_session(ddb, SESSIONS_TABLE, spec.session_id, match_id, "in_progress")
    except Exception as e:  # noqa: BLE001
        log(f"session in_progress write failed: {type(e).__name__}: {e}")

    state = MatchState()
    state.match_id = match_id        # seeds the first-kickoff coin toss
    state.home_formation = spec.home.get("formation", c.DEFAULT_FORMATION)
    state.away_formation = spec.away.get("formation", c.DEFAULT_FORMATION)

    live_timeout = float(os.environ.get("LIVE_DECISION_TIMEOUT_S", c.LIVE_DECISION_TIMEOUT_S))
    session_prefix = f"m-{match_id[:8]}"
    raw_decide, ctx = T.make_decide_fn(
        spec.runtime_arns, timeout=live_timeout, session_prefix=session_prefix,
    )
    def decide(*args, **kwargs):
        if pace["epoch"] is not None:
            wait = pace["epoch"] - lead - time.monotonic()
            if wait > 0:
                time.sleep(wait)
        return raw_decide(*args, **kwargs)

    # Pre-warm each player's AgentCore session DURING the ~30s intro so the first
    # in-play tick answers in ~0.8s rather than paying a ~4s cold start (which the
    # decision timeout would clip → a held command → frozen player). We fire one
    # invoke per player on the SAME session id the match uses, with players placed
    # in their kickoff formation so the payload is realistic. Runs on a daemon
    # thread so it never delays the intro; best-effort (failures are harmless).
    def _prewarm() -> None:
        try:
            warm_state = MatchState()
            warm_state.home_formation = state.home_formation
            warm_state.away_formation = state.away_formation
            warm_state.players = F.place_all(warm_state.home_formation,
                                             warm_state.away_formation)
            # Generous per-wave timeout (cold start ~4-6s) + small waves so every
            # session warms during the ~30s intro — NOT the 2s in-match budget.
            T.prewarm_sessions(warm_state, spec.runtime_arns, session_prefix,
                               timeout=15.0, wave_size=5, log=log)
        except Exception as e:  # noqa: BLE001 — warm-up must never break a match
            log(f"prewarm failed: {type(e).__name__}: {e}")

    threading.Thread(target=_prewarm, name=f"warm-{match_id[:8]}", daemon=True).start()

    # --- PRODUCER-SIDE real-time pacing -------------------------------------
    # The engine computes a whole decision tick's 100 physics sub-steps in
    # microseconds, so without throttling the sim would finish the entire match
    # in ~2 min (bounded only by agent latency) and dump all 7500 frames into the
    # buffer at once — a viewer connecting after Unity's ~15s load would then join
    # at the final whistle. So we pace the PRODUCER to game time: before pushing a
    # frame we wait until wall-clock has caught up to that frame's game_time
    # (relative to a kickoff epoch). This makes the match advance at ~50 Hz real
    # time, keeps the buffer lead small, and is the single source of truth for
    # pacing (the stream layer then just tails it / lets late joiners catch up).
    # Agent-think time is naturally absorbed: a tick that takes 1.8s to decide
    # covers 2s of game time, so the sim stays marginally ahead of real time.
    pace = {"epoch": None}   # wall-clock time corresponding to game_time 0 (kickoff)
    INTRO_S = float(getattr(LiveFrameSource, "INTRO_SECONDS", 30.0))
    c_dt = c.SUBSTEP_DT_S
    lead = float(c.LIVE_PRODUCER_LEAD_S)

    def _paced_snapshot(snap: dict) -> None:
        # Establish the kickoff epoch on the first in-play frame (if the intro
        # didn't already set it at go-live).
        if pace["epoch"] is None:
            pace["epoch"] = time.monotonic()
        target = pace["epoch"] - lead + int(snap.get("substep", 0)) * c_dt
        delay = target - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        live.push_snapshot(snap)

    try:
        # Pre-kickoff intro → feed the countdown/go-live lifecycle to viewers,
        # paced so the countdown ticks down in real time (one tick/sec).
        lifecycle_events = _run_paced_pre_kickoff(L, state, live, pace)
        # The match itself → feed every ~50 Hz snapshot as it's computed, paced
        # to game time (producer-side real-time).
        engine_record = M.run_match(
            state, decide_fn=decide, collect_snapshots=True,
            on_snapshot=_paced_snapshot,
        )
        engine_record["match_duration_seconds"] = c.MATCH_SECONDS
        log(f"match complete: {engine_record.get('result')} "
            f"({engine_record.get('snapshot_count')} frames)")
    except Exception as e:  # noqa: BLE001
        log(f"simulation error: {type(e).__name__}: {e}")
        live.close()
        try:
            P.mark_session(ddb, SESSIONS_TABLE, spec.session_id, match_id,
                           "failed", error=str(e)[:400])
        except Exception:  # noqa: BLE001
            pass
        return
    finally:
        # Stop the live stream regardless; viewers drain the buffered tail.
        live.close()
        ctx.close()      # release agent-call workers (in-flight calls are abandoned)

    # Persist the completed match (frames + record + session) for replay/history.
    try:
        P.persist_completed_match(
            ddb, s3, spec, engine_record, lifecycle_events, ctx,
            frame_bucket=FRAME_BUCKET, matches_table=MATCHES_TABLE,
            sessions_table=SESSIONS_TABLE, standings_table=STANDINGS_TABLE,
            log=log,
            # Session -> completed only after the viewer drained the stream
            # (the page flips to "Match complete" off that status). Bounded so a
            # disconnected viewer cannot hold the status forever.
            before_complete=lambda: live.wait_viewer_done(DRAIN_WAIT_S),
        )
    except Exception as e:  # noqa: BLE001
        log(f"persist failed: {type(e).__name__}: {e}")


class MatchRegistry:
    """Tracks the matches this shared hub is running.

    One entry per match_id: its LiveFrameSource, metadata (home/away), a flag for
    whether the sim finished, and a viewer count. A match's simulation is started
    lazily the first time a viewer joins it; several matches can run at once.
    Thread-safe (the WS handlers run on the event loop; sim threads mark done).
    """

    def __init__(self, ddb, s3, lifecycle: Optional[HubLifecycle] = None):
        self._ddb = ddb
        self._s3 = s3
        self._lifecycle = lifecycle
        self._lock = threading.Lock()
        self._matches: dict = {}   # match_id -> dict(source, home, away, done, viewers)

    def ensure_match(self, match_id: str):
        """Return the match entry, starting its sim on first request. None if the
        match spec can't be loaded (unknown/stale match)."""
        if not match_id:
            return None
        with self._lock:
            entry = self._matches.get(match_id)
            if entry is not None:
                return entry
            if self._lifecycle and self._lifecycle.draining():
                print(f"[hub] draining (max lifetime): refusing new match {match_id}", flush=True)
                return None
            # Load spec first so a bad match id returns None (don't register it).
            from . import match_loader
            try:
                spec = match_loader.load_match_spec(
                    self._ddb, match_id,
                    sessions_table=SESSIONS_TABLE, teams_table=TEAMS_TABLE,
                    agents_table=AGENTS_TABLE, bot_teams_table=BOT_TEAMS_TABLE,
                )
            except Exception as e:  # noqa: BLE001
                print(f"[hub] cannot start match {match_id}: {type(e).__name__}: {e}", flush=True)
                return None
            source = LiveFrameSource()
            entry = {
                "source": source, "home": spec.home, "away": spec.away,
                "done": threading.Event(), "viewers": 0,
                "session_id": getattr(spec, "session_id", None),
            }
            self._matches[match_id] = entry
            if self._lifecycle:
                self._lifecycle.match_started(match_id)

            def _sim():
                try:
                    run_live_simulation(self._ddb, self._s3, match_id, source)
                finally:
                    entry["done"].set()
                    if self._lifecycle:
                        self._lifecycle.match_finished(match_id)

            threading.Thread(target=_sim, name=f"sim-{match_id[:8]}", daemon=True).start()
            print(f"[hub] started simulation for match {match_id}", flush=True)
            return entry

    def fail_in_play(self, error: str) -> None:
        """Mark every match still in play as failed in the sessions table (used
        when a stuck match is ended), so it is not left in_progress."""
        from . import persist as P
        with self._lock:
            stuck = [(mid, e.get("session_id")) for mid, e in self._matches.items()
                     if not e["done"].is_set()]
        for mid, sid in stuck:
            try:
                P.mark_session(self._ddb, SESSIONS_TABLE, sid, mid, "failed", error=error)
            except Exception as ex:  # noqa: BLE001
                print(f"[hub] could not mark stuck match {mid} failed: {type(ex).__name__}: {ex}", flush=True)

    def add_viewer(self, match_id: str) -> None:
        with self._lock:
            e = self._matches.get(match_id)
            if e:
                e["viewers"] += 1

    def remove_viewer(self, match_id: str) -> None:
        with self._lock:
            e = self._matches.get(match_id)
            if e and e["viewers"] > 0:
                e["viewers"] -= 1

    def in_play(self, match_id: str) -> bool:
        with self._lock:
            e = self._matches.get(match_id)
            return bool(e) and not e["done"].is_set()

    def active(self) -> bool:
        """True if any match is still simulating OR has a connected viewer."""
        with self._lock:
            for e in self._matches.values():
                if not e["done"].is_set() or e["viewers"] > 0:
                    return True
            return False


async def _serve_forever():
    import websockets

    s3, ddb = _clients()

    # --- REPLAY mode (dev/manual): serve a single completed match from S3. -----
    if HUB_MODE == "replay" and MATCH_ID:
        await _serve_replay(ddb, s3)
        return

    # --- SHARED LIVE hub -------------------------------------------------------
    # Register THIS task under the fixed key so the edge always finds the one
    # active hub (the match id is not in the connection URL).
    task_id = resolve_task_id()
    ip, dns_name = discover_public_endpoint()
    if ip:
        try:
            register_endpoint(ddb, ACTIVE_HUB_KEY, ip, PORT, dns_name=dns_name, task_id=task_id)
            print(f"[hub] registered active hub -> {dns_name or ip}:{PORT} (ip={ip})", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"[hub] endpoint register failed: {type(e).__name__}: {e}", flush=True)
    else:
        print("[hub] no public IP from metadata (dev?) — skipping registration", flush=True)

    lifecycle = HubLifecycle(IDLE_TIMEOUT_S, STARTUP_TIMEOUT_S,
                             grace_s=POST_MATCH_GRACE_S, max_life_s=MAX_TASK_LIFETIME_S,
                             max_match_s=MAX_MATCH_DURATION_S)
    registry = MatchRegistry(ddb, s3, lifecycle)
    def _resolve(match_id: str):
        """JOIN-time resolver: start/attach the match and return its stream bits."""
        entry = registry.ensure_match(match_id)
        if entry is None:
            return None
        src = entry["source"]
        metadata = game_hub.build_metadata_frame(entry["home"], entry["away"])
        extras = {"on_drained": src.mark_viewer_done}
        if src.is_finished():
            extras["final_frames"] = src.final_frames()
        return (metadata, src.iter_paced, src.live_edge, extras)

    def _on_connect(match_id: str):
        registry.add_viewer(match_id)
        # Only a join of an in-play match counts as activity (resets the grace).
        lifecycle.viewer_connected(in_play=registry.in_play(match_id))

    def _on_disconnect(match_id: str):
        registry.remove_viewer(match_id)
        lifecycle.viewer_disconnected()

    # Send the gRPC-Web header block on connect — the Unity client waits for it
    # before issuing its MagicOnion handshake (see protocol.header_block). A
    # silent hub leaves the client on "Waiting for server" (gameClient=False)
    # even though the socket + subprotocol opened fine.
    from . import protocol as _p
    handler = game_hub.make_match_resolving_handler(
        _resolve, header_block=_p.header_block(), fps=50,
        on_connect=_on_connect, on_disconnect=_on_disconnect,
        log=lambda m: print(f"[hub] {m}", flush=True),
    )

    started_wall = time.time()
    open_sockets: set = set()
    inner_handler = handler

    async def handler(ws):   # noqa: F811 — tracks sockets so exit can close them cleanly
        open_sockets.add(ws)
        try:
            await inner_handler(ws)
        finally:
            open_sockets.discard(ws)

    stop = asyncio.Event()
    stop_reason = {"r": ""}
    try:   # ECS stop / Ctrl-C: still clear our endpoint row on the way out
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, lambda: (stop_reason.update(r="signal"), stop.set()))
    except (NotImplementedError, RuntimeError):
        pass

    async def _lifecycle_watchdog():
        # Exit when the lifecycle policy says so (startup timeout, post-match
        # grace, or the max-lifetime backstop); also refresh the endpoint row.
        poll = max(0.2, min(10.0, POST_MATCH_GRACE_S / 4, STARTUP_TIMEOUT_S / 4))
        loop = asyncio.get_running_loop()
        last_hb = -HEARTBEAT_S
        route_cleared = False
        while not stop.is_set():
            if stop.is_set():
                return
            draining = lifecycle.draining()
            just_drained = draining and not route_cleared
            if just_drained:
                route_cleared = True
                print(f"[hub] max lifetime {MAX_TASK_LIFETIME_S}s reached: draining "
                      "(no new matches; matches in play will finish)", flush=True)
                if ip:   # stop routing new joins here so the launcher starts a fresh hub
                    await loop.run_in_executor(
                        None, deregister_endpoint, ddb, ACTIVE_HUB_KEY, task_id)
            if task_id and (just_drained or time.monotonic() - last_hb >= HEARTBEAT_S):
                last_hb = time.monotonic()
                await loop.run_in_executor(
                    None, lambda: heartbeat_endpoint(
                        ddb, ACTIVE_HUB_KEY, task_id, lifecycle.snapshot(),
                        started_at=started_wall, refresh_route=bool(ip)))
            reason = lifecycle.exit_reason()
            if reason:
                stop_reason["r"] = reason
                if reason == "stuck_match":
                    print(f"[hub] ERROR: a match has been in play longer than "
                          f"{MAX_MATCH_DURATION_S}s; treating it as stuck and exiting", flush=True)
                    await loop.run_in_executor(
                        None, registry.fail_in_play,
                        f"stuck: in play longer than {int(MAX_MATCH_DURATION_S)}s; ended by hub")
                return
            try:
                await asyncio.wait_for(stop.wait(), timeout=poll)
            except asyncio.TimeoutError:
                pass

    def _select_subprotocol(_conn, subprotocols):
        return subprotocols[0] if subprotocols else None   # echo cs-grpc-bridge-v1

    server = await websockets.serve(
        handler, "0.0.0.0", PORT, max_size=None,
        select_subprotocol=_select_subprotocol,
    )
    print(f"[hub] shared Game Hub listening on ws://0.0.0.0:{PORT}", flush=True)
    async with server:
        await _lifecycle_watchdog()
        print(f"[hub] shutting down ({stop_reason['r']}): grace={POST_MATCH_GRACE_S}s "
              f"startup={STARTUP_TIMEOUT_S}s max_life={MAX_TASK_LIFETIME_S}s", flush=True)
        # Clear the edge row first (only if it is still ours) so a new match launches
        # a fresh hub instead of being routed to this exiting one.
        if ip:
            await asyncio.get_running_loop().run_in_executor(
                None, deregister_endpoint, ddb, ACTIVE_HUB_KEY, task_id)
        if task_id and HUB_ENDPOINTS_TABLE:
            try:
                await asyncio.get_running_loop().run_in_executor(
                    None, lambda: ddb.Table(HUB_ENDPOINTS_TABLE).delete_item(
                        Key={"match_id": STATUS_KEY_PREFIX + task_id}))
            except Exception as e:  # noqa: BLE001
                print(f"[hub] status row delete failed: {type(e).__name__}: {e}", flush=True)
        # Close viewer sockets with a NORMAL close (1000) BEFORE the server shuts
        # down (which would send 1001), so the client does not treat it as an
        # abnormal drop and loop on reconnects.
        await close_sockets(open_sockets)
    print("[hub] exited", flush=True)
async def close_sockets(sockets, timeout: float = 5.0) -> int:
    """Close every open viewer socket with a normal close (code 1000)."""
    socks = list(sockets)
    if not socks:
        return 0
    async def _c(ws):
        try:
            await ws.close(code=1000, reason="hub shutting down")
        except Exception:  # noqa: BLE001
            pass
    try:
        await asyncio.wait_for(asyncio.gather(*[_c(w) for w in socks]), timeout=timeout)
    except asyncio.TimeoutError:
        pass
    print(f"[hub] closed {len(socks)} viewer socket(s)", flush=True)
    return len(socks)


async def _serve_replay(ddb, s3):
    """Dev/manual: serve one completed match's stored frames from S3."""
    import websockets

    ip, dns_name = discover_public_endpoint()
    if ip:
        try:
            register_endpoint(ddb, ACTIVE_HUB_KEY, ip, PORT, dns_name=dns_name)
        except Exception:  # noqa: BLE001
            pass
    source, home, away = load_match(s3, ddb, MATCH_ID)
    metadata = game_hub.build_metadata_frame(home, away)

    async def handler(ws):
        if source is None:
            await ws.close(); return
        from . import protocol as _p
        conn = game_hub.make_handler(
            metadata, lambda: source.iter_body(), header_block=_p.header_block(), fps=50,
            log=lambda m: print(f"[replay:{MATCH_ID}] {m}", flush=True),
        )
        await conn(ws)

    def _sel(_c, sp):
        return sp[0] if sp else None

    server = await websockets.serve(handler, "0.0.0.0", PORT, max_size=None,
                                    select_subprotocol=_sel)
    print(f"[hub] replay hub listening (match={MATCH_ID})", flush=True)
    async with server:
        await asyncio.Future()


def main() -> None:
    asyncio.run(_serve_forever())


if __name__ == "__main__":
    main()
