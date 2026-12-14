"""Task 7.2 — build the persisted match record (HOME/AWAY + is_ai_team).

Shapes the engine's run_match output (Task 3.7) + per-team command tallies
(Task 3.8) + both teams' formations into the record persisted to `af-matches`,
with this shape:

  match_id, tournament_id, game_id,
  home_team_id, away_team_id, home_team_name, away_team_name,
  status, result:{home_score, away_score}, match_duration_seconds,
  auto_start_delay_seconds, is_practice,
  home_team:{team_id, name, is_ai_team}, away_team:{...},
  home_formation, away_formation,      # Req 5.1.6 (both sides' formations)
  command_tallies:{home:{...}, away:{...}},   # Req 6.4 / summary command mix
  went_to_golden_goal, winner, goals, frames_ref, mvp_team_id,
  created_at, completed_at, updated_at

Frame streams are large, so they go to S3 (Task 7.1) and only a `frames_ref`
pointer lives on the record. This module is pure — no AWS.
"""

from __future__ import annotations

from typing import Optional

from engine import constants as c


class TeamSide:
    """One participant in a match.

    `players` is the optional per-slot roster used by the renderer: a list of
    {position, name, character, skin_color} (positions 0..4). `coach_name` and
    `coach_appearance` are optional team fields. All optional so
    existing callers (and AI-bot sides that have no cosmetics) keep working.
    """
    def __init__(
        self,
        team_id: str,
        name: str,
        formation: str,
        is_ai_team: bool,
        players: Optional[list] = None,
        coach_name: str = "",
        coach_appearance: str = "",
    ):
        self.team_id = team_id
        self.name = name
        self.formation = formation
        self.is_ai_team = is_ai_team
        self.players = players or []
        self.coach_name = coach_name
        self.coach_appearance = coach_appearance


def build_match_record(
    match_id: str,
    home: TeamSide,
    away: TeamSide,
    engine_record: dict,
    command_tallies: dict,
    *,
    tournament_id: str = "",
    owner_id: str = "",
    is_practice: bool = True,
    frames_ref: Optional[str] = None,
    created_at: str = "",
    completed_at: str = "",
) -> dict:
    """Assemble the af-matches item from the engine output.

    `engine_record` is what `match.run_match` returns (result, winner, goals,
    went_to_golden_goal, home_formation, away_formation, ...). `command_tallies`
    is `TickContext.tallies` keyed by team id 0/1 → {commandType: count}.
    """
    result = engine_record.get("result", {"home_score": 0, "away_score": 0})
    winner = engine_record.get("winner", "draw")

    # map engine's 0/1 team-id tallies onto home/away
    tallies_home = command_tallies.get(c.HOME_TEAM_ID, {}) or {}
    tallies_away = command_tallies.get(c.AWAY_TEAM_ID, {}) or {}

    mvp_team_id = None
    if winner == "home":
        mvp_team_id = home.team_id
    elif winner == "away":
        mvp_team_id = away.team_id

    return {
        "match_id": match_id,
        "tournament_id": tournament_id,
        "owner_id": owner_id,          # for the player's match-history GSI (Task 10A.3)
        "game_id": "soccer",
        "home_team_id": home.team_id,
        "away_team_id": away.team_id,
        "home_team_name": home.name,
        "away_team_name": away.name,
        "status": "completed",
        "result": {"home_score": result["home_score"], "away_score": result["away_score"]},
        "match_duration_seconds": engine_record.get("match_duration_seconds", c.MATCH_SECONDS),
        "auto_start_delay_seconds": c.PRE_MATCH_COUNTDOWN_S,
        "is_practice": is_practice,
        # HOME/AWAY objects carry is_ai_team (Req 12.1) — same shape for any match.
        "home_team": {"team_id": home.team_id, "name": home.name, "is_ai_team": home.is_ai_team},
        "away_team": {"team_id": away.team_id, "name": away.name, "is_ai_team": away.is_ai_team},
        # Roster + coach cosmetics for the renderer (player names/appearances).
        "home_players": home.players,
        "away_players": away.players,
        "home_coach_name": home.coach_name,
        "away_coach_name": away.coach_name,
        "home_coach_appearance": home.coach_appearance,
        "away_coach_appearance": away.coach_appearance,
        # Each team's formation on the record (Req 5.1.6).
        "home_formation": home.formation,
        "away_formation": away.formation,
        # Per-team command tallies (Req 6.4) — drives the summary command mix.
        "command_tallies": {"home": tallies_home, "away": tallies_away},
        "went_to_golden_goal": engine_record.get("went_to_golden_goal", False),
        "winner": winner,
        "goals": engine_record.get("goals", []),
        "ended_game_time": engine_record.get("ended_game_time"),
        "frames_ref": frames_ref,
        "mvp_team_id": mvp_team_id,
        "created_at": created_at,
        "completed_at": completed_at,
        "updated_at": completed_at,
    }
