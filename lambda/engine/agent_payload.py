"""Task 3.1 — per-tick agent input payload builder.

Produces the contract each agent receives (Req 4.10):

  {
    "gameState": {
      "tick", "gameTime", "playMode", "modeTeamId", "score": {home, away},
      "ball": {position:{x,y}, velocity:{x,y}, isFree, possessionAgentId},
      "players": [ {teamCode, agentId, position, velocity, orientation,
                    stamina, speed, isSprinting, currentAction, lastAction}, ... ],
      "teamChat": [ ...latest coach lines for THIS agent's team... ]
    },
    "teamId": 0|1,
    "myPlayers": [id]
  }

Positions are on the canonical ±7 / ±3.5 pitch (we do NOT emit
a ±55 frame). Stamina is exposed on the 0..1 scale.

`teamChat` carries only the controlled player's TEAM's coach-chat lines
(Req 5.7 / 8.3) — one team cannot read the other's coaching.
"""

from __future__ import annotations

from typing import Optional

from .state import MatchState, Player


def _player_dict(p: Player) -> dict:
    return {
        "teamCode": p.team_code,
        "agentId": p.agent_id,
        "position": {"x": p.x, "y": p.y},
        "velocity": {"x": p.vx, "y": p.vy},
        "orientation": p.orientation,
        "stamina": p.stamina,
        "speed": p.speed,
        "isSprinting": p.is_sprinting,
        "currentAction": p.current_action,
        "lastAction": p.last_action,
    }


def build_game_state(ms: MatchState, team_id: int) -> dict:
    """Build the `gameState` block as seen by an agent on `team_id`.

    All 10 players are always included (both teams).
    `teamChat` is scoped to `team_id`.
    """
    b = ms.ball
    return {
        "tick": ms.tick,
        "gameTime": ms.game_time,
        "playMode": ms.play_mode,
        "modeTeamId": ms.mode_team_id,
        "score": {"home": ms.score_home, "away": ms.score_away},
        "ball": {
            "position": {"x": b.x, "y": b.y},
            "velocity": {"x": b.vx, "y": b.vy},
            "isFree": b.is_free,
            "possessionAgentId": b.possessor_agent_id(ms.players),
        },
        "players": [_player_dict(p) for p in ms.players],
        "teamChat": list(ms.team_chat.get(team_id, [])),
    }


def build_payload(ms: MatchState, team_id: int, player_idx: int) -> dict:
    """Full per-agent payload: {gameState, teamId, myPlayers:[idx]}."""
    return {
        "gameState": build_game_state(ms, team_id),
        "teamId": team_id,
        "myPlayers": [player_idx],
    }


def add_coach_chat(ms: MatchState, team_id: int, line: dict) -> None:
    """Append a coach-chat line for a team (delivered via teamChat next tick)."""
    ms.team_chat.setdefault(team_id, []).append(line)
