"""Task 10.2 — league standings (pure, reproducible from match records).

Standings are DERIVED: `compute_standings(matches)` folds a tournament's
completed match records into per-team rows and ranks them. Because it is a pure
function of the stored match records (Req 9.4), standings can always be
recomputed from scratch — the Match Runner calls `recompute_for_tournament` on
match completion, and a season reset (Req 9.5) just deletes the standings +
match-history rows without touching team configs.

Per-team row fields:
  rank, team_id, team_name, icon_url, matches_played, wins, draws, losses,
  goals_scored, goals_conceded, goal_difference, points

Points model defaults to 3/1/0 (Req 9.2) and is configurable. Ranking handles an
arbitrary number of teams (Req 12.3), not just two, so a multi-user league needs
no rework. No AWS here — persistence is injected by the caller.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class PointsModel:
    win: int = 3
    draw: int = 1
    loss: int = 0


DEFAULT_POINTS = PointsModel()


@dataclass
class TeamRow:
    team_id: str
    team_name: str = ""
    icon_url: str = ""
    matches_played: int = 0
    wins: int = 0
    draws: int = 0
    losses: int = 0
    goals_scored: int = 0
    goals_conceded: int = 0

    @property
    def goal_difference(self) -> int:
        return self.goals_scored - self.goals_conceded

    def points(self, model: PointsModel) -> int:
        return self.wins * model.win + self.draws * model.draw + self.losses * model.loss

    def as_dict(self, model: PointsModel) -> dict:
        return {
            "team_id": self.team_id,
            "team_name": self.team_name,
            "icon_url": self.icon_url,
            "matches_played": self.matches_played,
            "wins": self.wins,
            "draws": self.draws,
            "losses": self.losses,
            "goals_scored": self.goals_scored,
            "goals_conceded": self.goals_conceded,
            "goal_difference": self.goal_difference,
            "points": self.points(model),
        }


def _ensure(rows: dict, team_id: str, name: str, icon: str) -> TeamRow:
    row = rows.get(team_id)
    if row is None:
        row = TeamRow(team_id=team_id, team_name=name, icon_url=icon)
        rows[team_id] = row
    else:
        if name and not row.team_name:
            row.team_name = name
        if icon and not row.icon_url:
            row.icon_url = icon
    return row


def compute_standings(matches: list, model: PointsModel = DEFAULT_POINTS) -> list:
    """Fold completed match records into ranked standings rows.

    Only `status == "completed"` matches count. Each match contributes to both
    the home and away teams. Ranking: points desc, then goal difference desc,
    then goals scored desc, then team name asc (stable, deterministic).
    """
    rows: dict = {}
    for m in matches:
        if m.get("status") != "completed":
            continue
        result = m.get("result") or {}
        hs = int(result.get("home_score", 0))
        as_ = int(result.get("away_score", 0))
        home = _ensure(rows, m["home_team_id"], m.get("home_team_name", ""),
                       (m.get("home_team") or {}).get("icon_url", ""))
        away = _ensure(rows, m["away_team_id"], m.get("away_team_name", ""),
                       (m.get("away_team") or {}).get("icon_url", ""))
        home.matches_played += 1
        away.matches_played += 1
        home.goals_scored += hs
        home.goals_conceded += as_
        away.goals_scored += as_
        away.goals_conceded += hs
        if hs > as_:
            home.wins += 1
            away.losses += 1
        elif as_ > hs:
            away.wins += 1
            home.losses += 1
        else:
            home.draws += 1
            away.draws += 1

    ranked = sorted(
        rows.values(),
        key=lambda r: (-r.points(model), -r.goal_difference, -r.goals_scored, r.team_name),
    )
    out = []
    for i, r in enumerate(ranked, start=1):
        d = r.as_dict(model)
        d["rank"] = i
        out.append(d)
    return out


def recompute_for_tournament(
    tournament_id: str,
    load_matches: "callable",
    put_standings: "callable",
    model: PointsModel = DEFAULT_POINTS,
) -> list:
    """Recompute + persist standings for a tournament (called on match complete).

    `load_matches(tournament_id) -> list[match_record]` (injected DDB query on the
    tournament_id GSI); `put_standings(tournament_id, rows)` persists the ranked
    rows to af-standings. Returns the ranked rows.
    """
    matches = load_matches(tournament_id)
    rows = compute_standings(matches, model)
    put_standings(tournament_id, rows)
    return rows


def season_reset(
    tournament_id: str,
    delete_standings: "callable",
    delete_matches: "callable",
) -> None:
    """Clear a tournament's standings + match history WITHOUT touching team
    configs (Req 9.5). Deletion is injected.
    """
    delete_standings(tournament_id)
    delete_matches(tournament_id)
