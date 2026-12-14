"""Load a match's full simulation spec from DynamoDB for the co-located hub.

In the near-realtime model the hub Fargate task runs the simulation itself, so
it must assemble the same spec the old Match Runner Lambda built — but from the
match_id alone (the task is launched with only MATCH_ID). The chain:

  af-sessions  (by match_id, via the match_id GSI)  -> owner_id, team_id, away_bot_key
  af-teams     (by team_id)                          -> HOME name/formation/coach
  af-agents    (query team_id)                       -> HOME 5 slots: ARN + roster
  af-bot-teams (by away_bot_key)                     -> AWAY bot: name/formation + 5 ARNs

It returns everything run_match + the renderer + the persisted record need:
  * runtime_arns: {(team_id, player_idx): runtime_arn} for ALL 10 players
    (HOME = the user's agents, AWAY = the chosen bot team's agents — the bot
    side is invoked every tick exactly like the user's side),
  * home / away metadata dicts (names, formations, roster, coach cosmetics),
  * owner_id / tournament_id / session_id for persistence.

Pure-ish: the DynamoDB resource is injected so this is unit-testable offline.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from engine import constants as c


@dataclass
class LoadedMatch:
    match_id: str
    session_id: str
    owner_id: str
    tournament_id: str
    away_bot_key: str
    home: dict                      # {team_id,name,formation,players[],coach_*}
    away: dict                      # {team_key,name,formation,players[]}
    runtime_arns: dict = field(default_factory=dict)   # (team_id, idx) -> ARN


class MatchNotFound(Exception):
    pass


def _find_session(ddb, sessions_table: str, match_id: str,
                  match_index: str = "match_id-index") -> dict:
    """Find the session row for a match_id.

    Prefers a GSI query (match_id-index); falls back to a scan if the index
    isn't present (keeps dev/test resilient — matches are low-volume)."""
    table = ddb.Table(sessions_table)
    try:
        from boto3.dynamodb.conditions import Key
        resp = table.query(
            IndexName=match_index,
            KeyConditionExpression=Key("match_id").eq(match_id),
            Limit=1,
        )
        items = resp.get("Items", [])
        if items:
            return items[0]
    except Exception:  # noqa: BLE001 — no GSI / local stub: fall back to scan
        pass
    from boto3.dynamodb.conditions import Attr
    resp = table.scan(FilterExpression=Attr("match_id").eq(match_id), Limit=1)
    items = resp.get("Items", [])
    if not items:
        raise MatchNotFound(f"no session for match {match_id!r}")
    return items[0]


def load_match_spec(
    ddb,
    match_id: str,
    *,
    sessions_table: str,
    teams_table: str,
    agents_table: str,
    bot_teams_table: str,
) -> LoadedMatch:
    """Assemble the LoadedMatch spec for `match_id` from DynamoDB."""
    session = _find_session(ddb, sessions_table, match_id)
    team_id = session.get("team_id")
    away_bot_key = session.get("away_bot_key") or "balanced"
    owner_id = session.get("owner_id", "")
    if not team_id:
        raise MatchNotFound(f"session for {match_id!r} has no team_id")

    team = ddb.Table(teams_table).get_item(Key={"team_id": team_id}).get("Item") or {}

    from boto3.dynamodb.conditions import Key
    agents_res = ddb.Table(agents_table).query(
        KeyConditionExpression=Key("team_id").eq(team_id),
    )
    agents = agents_res.get("Items", []) or []
    agents = sorted(agents, key=lambda a: int(a.get("position", 0)))

    bot = ddb.Table(bot_teams_table).get_item(Key={"team_key": away_bot_key}).get("Item") or {}

    # HOME metadata + roster for the renderer (names/appearance per slot).
    home = {
        "team_id": team_id,
        "name": team.get("name", "Home"),
        "formation": team.get("formation", c.DEFAULT_FORMATION),
        "coach_name": team.get("coach_name", "") or "",
        "coach_appearance": team.get("coach_appearance", "") or "",
        "players": [
            {
                "position": int(a.get("position", i)),
                "name": a.get("name", ""),
                "character": a.get("character") or None,
                "skin_color": a.get("skin_color") or None,
            }
            for i, a in enumerate(agents)
        ],
    }
    away = {
        "team_key": away_bot_key,
        "name": bot.get("name", "Bot"),
        "formation": bot.get("formation", c.DEFAULT_FORMATION),
        "players": bot.get("players", []),
    }

    # runtime_arns for BOTH teams. HOME = user agents (af-agents.agentArn),
    # AWAY = bot agents (af-bot-teams.players[].runtime_arn). Every mapped player
    # is invoked each tick, so the bot side gets its LLM calls too.
    runtime_arns: dict = {}
    for a in agents:
        pos = a.get("position")
        arn = a.get("agentArn")
        if arn is not None and pos is not None:
            runtime_arns[(c.HOME_TEAM_ID, int(pos))] = arn
    for pl in bot.get("players", []) or []:
        idx = pl.get("player_idx")
        arn = pl.get("runtime_arn")
        if arn is not None and idx is not None:
            runtime_arns[(c.AWAY_TEAM_ID, int(idx))] = arn

    return LoadedMatch(
        match_id=match_id,
        session_id=session.get("session_id", ""),
        owner_id=owner_id,
        tournament_id=team.get("tournament_id", "") or "",
        away_bot_key=away_bot_key,
        home=home,
        away=away,
        runtime_arns=runtime_arns,
    )
