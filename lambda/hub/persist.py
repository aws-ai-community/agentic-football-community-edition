"""Persist a completed match from the co-located hub task.

When the simulation finishes, the hub writes the same artefacts the old Match
Runner Lambda used to, so replay viewing + match history keep working:

  * S3 matches/{id}/frames.json      — {lifecycle, snapshots} for ReplayFrameSource
  * S3 matches/{id}/raw-replies.json — per-tick raw agent replies (Req 10.1)
  * af-matches record                — the match-record shape (Task 7.2)
  * af-sessions status               — starting → in_progress → completed/failed
  * af-standings (tournament only)   — recomputed from the tournament's matches

All DynamoDB writes go through the shared float→Decimal sanitiser
(engine.ddb_util.to_ddb). Mirrors runner/match_runner.py + runner/handler.py.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Callable, Optional

from engine.ddb_util import to_ddb
from runner.match_record import TeamSide, build_match_record


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def mark_session(ddb, sessions_table: str, session_id: str, match_id: str,
                 status: str, *, result: Optional[dict] = None,
                 error: Optional[str] = None) -> None:
    """Update the session status (starting/in_progress/completed/failed).

    IMPORTANT: this must UPDATE, not overwrite. startMatch wrote the session with
    the match spec (team_id, away_bot_key, owner_id) that the hub + a rejoining
    viewer load by match_id; a put_item here would clobber those fields and break
    browser-refresh rejoin (the reloaded spec would have no team_id). So we use
    update_item to set only status/updated_at/result/error."""
    if not (sessions_table and session_id):
        return
    names = {"#s": "status"}
    values = {":s": status, ":u": _now_iso()}
    set_parts = ["#s = :s", "updated_at = :u", "match_id = if_not_exists(match_id, :m)"]
    values[":m"] = match_id
    if result is not None:
        set_parts.append("#r = :r")
        names["#r"] = "result"
        values[":r"] = result
    if error is not None:
        set_parts.append("#e = :e")
        names["#e"] = "error"
        values[":e"] = error[:500]
    ddb.Table(sessions_table).update_item(
        Key={"session_id": session_id},
        UpdateExpression="SET " + ", ".join(set_parts),
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=to_ddb(values),
    )


def _team_side(meta: dict, *, is_ai: bool) -> TeamSide:
    """Build a runner.match_record.TeamSide from a loader metadata dict."""
    return TeamSide(
        team_id=meta.get("team_id") or meta.get("team_key") or "",
        name=meta.get("name", "Team"),
        formation=meta.get("formation", "1-2-1"),
        is_ai_team=is_ai,
        players=meta.get("players", []) or [],
        coach_name=meta.get("coach_name", "") or "",
        coach_appearance=meta.get("coach_appearance", "") or "",
    )


def persist_completed_match(
    ddb, s3, spec, engine_record: dict, lifecycle_events: list, ctx,
    *, frame_bucket: str, matches_table: str, sessions_table: str,
    standings_table: str = "", log: Callable[[str], None] = lambda _m: None,
    before_complete: Optional[Callable[[], object]] = None,
) -> dict:
    """Write frames (S3) + match record (DDB) + session=completed. Returns record."""
    match_id = spec.match_id

    # 1) Frame stream → S3 as {lifecycle, snapshots} (ReplayFrameSource shape).
    snapshots = engine_record.get("snapshots", []) or []
    frames_ref = ""
    if frame_bucket:
        key = f"matches/{match_id}/frames.json"
        s3.put_object(
            Bucket=frame_bucket, Key=key,
            Body=json.dumps({"lifecycle": lifecycle_events, "snapshots": snapshots}).encode("utf-8"),
            ContentType="application/json",
        )
        frames_ref = f"s3://{frame_bucket}/{key}"
        log(f"frames -> {frames_ref} ({len(snapshots)} snapshots)")

    # 2) Raw per-tick agent replies → S3 (ground truth, Req 10.1).
    raw_replies_ref = ""
    raw_replies = getattr(ctx, "raw_replies", None) or []
    if frame_bucket and raw_replies:
        key = f"matches/{match_id}/raw-replies.json"
        s3.put_object(
            Bucket=frame_bucket, Key=key,
            Body=json.dumps(raw_replies).encode("utf-8"),
            ContentType="application/json",
        )
        raw_replies_ref = f"s3://{frame_bucket}/{key}"

    # 3) af-matches record — build via the shared builder.
    home = _team_side(spec.home, is_ai=False)
    away = _team_side(spec.away, is_ai=True)
    created_at = _now_iso()
    record = build_match_record(
        match_id, home, away, engine_record, getattr(ctx, "tallies", {}) or {},
        tournament_id=spec.tournament_id, owner_id=spec.owner_id,
        is_practice=True, frames_ref=frames_ref,
        created_at=created_at, completed_at=created_at,
    )
    record["agent_invocations"] = getattr(ctx, "invocations", 0)
    record["agent_timeouts"] = getattr(ctx, "timeouts", 0)
    record["agent_errors"] = getattr(ctx, "errors", 0)
    record["lifecycle_event_count"] = len(lifecycle_events)
    if raw_replies_ref:
        record["raw_replies_ref"] = raw_replies_ref
    if matches_table:
        ddb.Table(matches_table).put_item(Item=to_ddb(record))
        log(f"match record -> {matches_table} ({record.get('winner')})")

    # 4) Standings (tournament matches only).
    if standings_table and spec.tournament_id:
        try:
            _recompute_standings(ddb, matches_table, standings_table, spec.tournament_id)
        except Exception as e:  # noqa: BLE001 — standings must never fail the match
            log(f"standings recompute skipped: {type(e).__name__}: {e}")

    # 5) Session → completed (after `before_complete`, e.g. the stream drained).
    if before_complete is not None:
        try:
            before_complete()
        except Exception as e:  # noqa: BLE001 — never block completion on this
            log(f"before_complete failed: {type(e).__name__}: {e}")
    mark_session(ddb, sessions_table, spec.session_id, match_id, "completed",
                 result=record.get("result"))
    log("session -> completed")
    return record


def _recompute_standings(ddb, matches_table: str, standings_table: str,
                         tournament_id: str) -> None:
    """Reproduce standings from the tournament's matches (reuses runner.standings)."""
    from boto3.dynamodb.conditions import Key
    from runner import standings as st

    matches = ddb.Table(matches_table)
    standings = ddb.Table(standings_table)

    def load_matches(tid: str) -> list:
        resp = matches.query(
            IndexName="tournament_id-index",
            KeyConditionExpression=Key("tournament_id").eq(tid),
        )
        return resp.get("Items", [])

    def put_standings(tid: str, rows: list) -> None:
        with standings.batch_writer() as bw:
            for row in rows:
                bw.put_item(Item=to_ddb({"tournament_id": tid, **row}))

    st.recompute_for_tournament(tournament_id, load_matches, put_standings)
