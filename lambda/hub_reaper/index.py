"""Game Hub reaper: scheduled safety net behind the hub's own shutdown rules.

The hub exits by itself shortly after the last match (see hub/lifecycle.py). This
Lambda, run on a schedule, stops a hub task that failed to (hung, crashed before
clearing its row, or has a bug), and removes stale af-hub-endpoints rows.

Signal: each hub task writes a status row `task:<taskArn>` to af-hub-endpoints
every minute (heartbeat_at, in_play, oldest_in_play_since, last_activity_at).
It is the simplest reliable source: it carries exactly the facts the rule needs,
needs no extra tables or IAM, and survives the hub's death for the reaper to read.

A running task is stopped when:
  * a match is in play for longer than MAX_MATCH_DURATION_S + margin (stuck); or
  * no match is in play and it is older than MAX_TASK_LIFETIME_S + margin; or
  * no match is in play and its last activity was over POST_MATCH_GRACE_S + margin
    ago; or
  * it has no status row and is older than STARTUP_TIMEOUT_S + margin.
A task with a match in play is NEVER stopped unless that match is stuck.
"""
from __future__ import annotations

import os
import time
from typing import Optional

CLUSTER = os.environ.get("HUB_CLUSTER_ARN", "af-game-hub")
TABLE = os.environ.get("HUB_ENDPOINTS_TABLE", "af-hub-endpoints")
GRACE_S = float(os.environ.get("POST_MATCH_GRACE_S", "600"))
MAX_LIFE_S = float(os.environ.get("MAX_TASK_LIFETIME_S", "3600"))
MAX_MATCH_S = float(os.environ.get("MAX_MATCH_DURATION_S", "1200"))
STARTUP_S = float(os.environ.get("STARTUP_TIMEOUT_S", "600"))
MARGIN_S = float(os.environ.get("REAPER_MARGIN_S", "300"))
STATUS_PREFIX = "task:"
FRESH_ROW_S = 120   # never delete a row written this recently (hub may be booting)


def _log(msg: str) -> None:
    print(f"[reaper] {msg}", flush=True)


def _ts(v) -> float:
    if v is None:
        return 0.0
    if hasattr(v, "timestamp"):
        return float(v.timestamp())
    return float(v)


def decide(task_age_s: float, status: Optional[dict], now: float) -> Optional[str]:
    """Reason to stop the task, or None to leave it alone."""
    if status is None:
        if task_age_s > STARTUP_S + MARGIN_S:
            return f"no status row after {int(task_age_s)}s (hub never registered or crashed)"
        return None
    if int(status.get("in_play", 0)) > 0:
        since = _ts(status.get("oldest_in_play_since"))
        if since and now - since > MAX_MATCH_S + MARGIN_S:
            return f"stuck match: in play for {int(now - since)}s (> {int(MAX_MATCH_S + MARGIN_S)}s)"
        return None   # a match in play is never stopped
    if task_age_s > MAX_LIFE_S + MARGIN_S:
        return f"over max lifetime: {int(task_age_s)}s (> {int(MAX_LIFE_S + MARGIN_S)}s), no match in play"
    idle = now - _ts(status.get("last_activity_at"))
    if idle > GRACE_S + MARGIN_S:
        return f"idle {int(idle)}s past last activity (> {int(GRACE_S + MARGIN_S)}s), no match in play"
    return None


def _list_running(ecs) -> list:
    arns, token = [], None
    while True:
        kw = {"cluster": CLUSTER, "desiredStatus": "RUNNING"}
        if token:
            kw["nextToken"] = token
        r = ecs.list_tasks(**kw)
        arns += r.get("taskArns", [])
        token = r.get("nextToken")
        if not token:
            return arns


def _describe(ecs, arns: list) -> list:
    out = []
    for i in range(0, len(arns), 100):
        out += ecs.describe_tasks(cluster=CLUSTER, tasks=arns[i:i + 100]).get("tasks", [])
    return out


def _scan(ddb) -> list:
    table = ddb.Table(TABLE)
    items, kw = [], {}
    while True:
        r = table.scan(**kw)
        items += r.get("Items", [])
        if not r.get("LastEvaluatedKey"):
            return items
        kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]


def reap(ecs, ddb, now: Optional[float] = None) -> dict:
    now = now if now is not None else time.time()
    arns = _list_running(ecs)
    tasks = _describe(ecs, arns) if arns else []
    rows = _scan(ddb)
    status = {r["match_id"][len(STATUS_PREFIX):]: r for r in rows
              if str(r.get("match_id", "")).startswith(STATUS_PREFIX)}
    stopped, removed = [], []
    live = {t["taskArn"] for t in tasks}
    for t in tasks:
        arn = t["taskArn"]
        started = _ts(t.get("startedAt") or t.get("createdAt"))
        age = (now - started) if started else 0.0
        reason = decide(age, status.get(arn), now)
        if reason:
            _log(f"STOP {arn}: {reason}")
            ecs.stop_task(cluster=CLUSTER, task=arn, reason=f"hub-reaper: {reason}"[:250])
            stopped.append(arn)
            live.discard(arn)
        else:
            _log(f"keep {arn}: age={int(age)}s status={'none' if arn not in status else 'ok'}")
    table = ddb.Table(TABLE)
    for r in rows:
        tid = r.get("task_id")
        stamp = _ts(r.get("heartbeat_at") or r.get("registered_at"))
        if not tid or tid in live or now - stamp < FRESH_ROW_S:
            continue
        try:
            table.delete_item(
                Key={"match_id": r["match_id"]},
                ConditionExpression="task_id = :t",
                ExpressionAttributeValues={":t": tid},
            )
            removed.append(r["match_id"])
            _log(f"removed stale row {r['match_id']} (task {tid} not running)")
        except Exception as e:  # noqa: BLE001
            code = getattr(e, "response", {}).get("Error", {}).get("Code")
            if code != "ConditionalCheckFailedException":
                _log(f"delete {r['match_id']} failed: {type(e).__name__}: {e}")
    return {"stopped": stopped, "removed_rows": removed, "running": len(tasks)}


def handler(event=None, context=None):
    import boto3
    return reap(boto3.client("ecs"), boto3.resource("dynamodb"))
