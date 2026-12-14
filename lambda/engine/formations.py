"""Task 3.3 — formation → kickoff/reset positioning.

Loads the kickoff coordinates (lambda/engine/data/formations.json) for the HOME side and mirrors
them for AWAY (negate x — AWAY attacks −x). Used to place players at kickoff and
after a goal/reset (Req 5.1.2/5.1.3/5.1.4).

The data file maps formation -> {playerIdx(str): [x, y]} for HOME on the
±7/±3.5 pitch (GK always at x=-5.5).
"""

from __future__ import annotations

import json
import os
from functools import lru_cache

from . import constants as c
from .state import Player

_HERE = os.path.dirname(__file__)
_FORMATIONS_CANDIDATES = (
    os.path.join(_HERE, "data", "formations.json"),
)


@lru_cache(maxsize=1)
def _load_formations() -> dict:
    last_err: Exception | None = None
    for candidate in _FORMATIONS_CANDIDATES:
        path = os.path.abspath(candidate)
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)["formations"]
        except FileNotFoundError as e:  # try the next candidate
            last_err = e
    raise FileNotFoundError(
        f"formations.json not found in any known location: {_FORMATIONS_CANDIDATES}"
    ) from last_err


def home_kickoff_positions(formation: str) -> dict[int, tuple[float, float]]:
    """{idx: (x, y)} for the HOME side for a formation."""
    if formation not in c.SUPPORTED_FORMATIONS:
        raise ValueError(f"unsupported formation {formation!r}")
    fmap = _load_formations()[formation]
    return {int(k): (float(v[0]), float(v[1])) for k, v in fmap.items()}


def positions_for(formation: str, team_id: int) -> dict[int, tuple[float, float]]:
    """{idx: (x, y)} for a team. AWAY (team 1) mirrors HOME across x=0."""
    home = home_kickoff_positions(formation)
    if team_id == c.HOME_TEAM_ID:
        return home
    # AWAY: mirror x (attacks −x); y unchanged
    return {idx: (-x, y) for idx, (x, y) in home.items()}


def build_team_players(formation: str, team_id: int) -> list[Player]:
    """Create the 5 Player objects for a team placed at kickoff positions."""
    pos = positions_for(formation, team_id)
    players = []
    for idx in range(c.PLAYERS_PER_TEAM):
        x, y = pos.get(idx, (0.0, 0.0))
        players.append(Player(idx=idx, team_id=team_id, x=x, y=y,
                              stamina=c.STAMINA_START, current_action="IDLE",
                              last_action="Stay"))
    return players


def place_all(home_formation: str, away_formation: str) -> list[Player]:
    """Full 10-player list at kickoff: home 0-4 then away 0-4."""
    return (build_team_players(home_formation, c.HOME_TEAM_ID)
            + build_team_players(away_formation, c.AWAY_TEAM_ID))


def reset_to_formation(players: list[Player], home_formation: str,
                       away_formation: str) -> None:
    """Reset existing players' positions/velocities to kickoff (after a goal)."""
    home = positions_for(home_formation, c.HOME_TEAM_ID)
    away = positions_for(away_formation, c.AWAY_TEAM_ID)
    for p in players:
        x, y = (home if p.team_id == c.HOME_TEAM_ID else away).get(p.idx, (0.0, 0.0))
        p.x, p.y, p.vx, p.vy, p.speed, p.is_sprinting = x, y, 0.0, 0.0, 0.0, False
        p.move_target, p.follow_target = None, None
        p.current_action, p.last_action = "IDLE", "Stay"
