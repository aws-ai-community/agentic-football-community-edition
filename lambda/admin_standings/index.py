"""Issue A4 — admin standings management (list / void / correct results).

Admins can correct or void a match result and have the leaderboard recomputed.
Standings stay DERIVED from match records (single source of truth): a voided
match flips `status` to 'voided' so compute_standings ignores it; a correction
rewrites the match `result` scores. After either, we recompute + persist the
tournament's standings using the SAME ranking as the runner (lambda/runner/
standings.compute_standings) — no second ranking implementation.

Routes (all admin-gated at the API Gateway Cognito authorizer, admin group):
  GET  /admin/tournaments/{tournamentId}/matches        list matches
  POST /admin/matches/{matchId}/void                    void a result
  POST /admin/matches/{matchId}/result  {home,away}     correct a result

Auth: the Cognito authorizer attaches claims; we additionally require the
`admin` group (defence in depth) before any mutation.
"""

from __future__ import annotations

import json
import os
from typing import Optional

import boto3
from boto3.dynamodb.conditions import Key

# Reuse the runner's ranking — the single source of truth for standings.
from runner import standings as st

MATCHES_TABLE = os.environ.get("MATCHES_TABLE", "af-matches")
STANDINGS_TABLE = os.environ.get("STANDINGS_TABLE", "af-standings")
TOURNAMENT_INDEX = os.environ.get("MATCHES_TOURNAMENT_INDEX", "tournament_id-index")
ADMIN_GROUP = "admin"

_HEADERS = {
    "Content-Type": "application/json",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type,Authorization",
}


def _resp(status: int, body: dict) -> dict:
    return {"statusCode": status, "headers": _HEADERS, "body": json.dumps(body, default=str)}


def _is_admin(event: dict) -> bool:
    """Require the Cognito `admin` group (defence in depth over the authorizer)."""
    auth = (event.get("requestContext") or {}).get("authorizer") or {}
    claims = auth.get("claims") or {}
    groups = claims.get("cognito:groups", "")
    if isinstance(groups, list):
        groups = ",".join(groups)
    # Custom (flat) authorizer context fallback.
    flat = auth.get("groups", "") or ""
    return ADMIN_GROUP in str(groups).split(",") or ADMIN_GROUP in str(flat).split(",") \
        or auth.get("is_admin") == "true"


def _ddb():
    return boto3.resource("dynamodb")


def _load_matches(matches_table, tid: str) -> list:
    resp = matches_table.query(
        IndexName=TOURNAMENT_INDEX,
        KeyConditionExpression=Key("tournament_id").eq(tid),
    )
    return resp.get("Items", [])


def _recompute(ddb, tid: str) -> list:
    matches_table = ddb.Table(MATCHES_TABLE)
    standings_table = ddb.Table(STANDINGS_TABLE)

    def put_standings(_tid: str, rows: list) -> None:
        # Clear + rewrite the tournament's rows.
        existing = standings_table.query(
            KeyConditionExpression=Key("tournament_id").eq(_tid),
        ).get("Items", [])
        with standings_table.batch_writer() as bw:
            for row in existing:
                # Delete by the table's key schema (tournament_id + team_id).
                bw.delete_item(Key={"tournament_id": _tid, "team_id": row["team_id"]})
            for row in rows:
                bw.put_item(Item={"tournament_id": _tid, **row})

    return st.recompute_for_tournament(
        tid, lambda t: _load_matches(matches_table, t), put_standings,
    )


def _match_tournament(ddb, match_id: str) -> Optional[dict]:
    item = ddb.Table(MATCHES_TABLE).get_item(Key={"match_id": match_id}).get("Item")
    return item


def handle_list_matches(ddb, tid: str) -> dict:
    items = _load_matches(ddb.Table(MATCHES_TABLE), tid)
    out = [
        {
            "match_id": m.get("match_id"),
            "home_team_name": m.get("home_team_name"),
            "away_team_name": m.get("away_team_name"),
            "status": m.get("status"),
            "result": m.get("result"),
            "is_practice": m.get("is_practice", False),
            "created_at": m.get("created_at"),
        }
        for m in items
    ]
    out.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return _resp(200, {"tournament_id": tid, "items": out})


def handle_void(ddb, match_id: str) -> dict:
    m = _match_tournament(ddb, match_id)
    if not m:
        return _resp(404, {"error": "match not found"})
    ddb.Table(MATCHES_TABLE).update_item(
        Key={"match_id": match_id},
        UpdateExpression="SET #s = :v, voided = :t",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":v": "voided", ":t": True},
    )
    tid = m.get("tournament_id") or ""
    rows = _recompute(ddb, tid) if tid else []
    return _resp(200, {"match_id": match_id, "status": "voided", "tournament_id": tid, "standings": rows})


def handle_correct(ddb, match_id: str, body: dict) -> dict:
    m = _match_tournament(ddb, match_id)
    if not m:
        return _resp(404, {"error": "match not found"})
    try:
        home = int(body["home_score"])
        away = int(body["away_score"])
    except (KeyError, TypeError, ValueError):
        return _resp(400, {"error": "home_score and away_score (integers) are required"})
    if home < 0 or away < 0:
        return _resp(400, {"error": "scores must be non-negative"})

    winner = "home" if home > away else "away" if away > home else "draw"
    ddb.Table(MATCHES_TABLE).update_item(
        Key={"match_id": match_id},
        UpdateExpression="SET #s = :c, #r = :res, winner = :w, corrected = :t",
        ExpressionAttributeNames={"#s": "status", "#r": "result"},
        ExpressionAttributeValues={
            ":c": "completed",
            ":res": {"home_score": home, "away_score": away},
            ":w": winner,
            ":t": True,
        },
    )
    tid = m.get("tournament_id") or ""
    rows = _recompute(ddb, tid) if tid else []
    return _resp(200, {
        "match_id": match_id, "status": "completed",
        "result": {"home_score": home, "away_score": away},
        "tournament_id": tid, "standings": rows,
    })


def handler(event: dict, _context=None) -> dict:
    if not _is_admin(event):
        return _resp(403, {"error": "admin privileges required"})

    method = event.get("httpMethod", "")
    resource = event.get("resource") or event.get("path") or ""
    params = event.get("pathParameters") or {}
    ddb = _ddb()

    try:
        if method == "GET" and resource.endswith("/admin/tournaments/{tournamentId}/matches"):
            return handle_list_matches(ddb, params.get("tournamentId"))
        if method == "POST" and resource.endswith("/admin/matches/{matchId}/void"):
            return handle_void(ddb, params.get("matchId"))
        if method == "POST" and resource.endswith("/admin/matches/{matchId}/result"):
            body = {}
            try:
                body = json.loads(event.get("body") or "{}")
            except json.JSONDecodeError:
                return _resp(400, {"error": "invalid JSON"})
            return handle_correct(ddb, params.get("matchId"), body)
        return _resp(404, {"error": "not found"})
    except Exception as e:  # noqa: BLE001
        return _resp(500, {"error": "internal error", "detail": str(e)[:200]})
