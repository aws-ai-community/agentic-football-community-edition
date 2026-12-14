"""Task 3.1 tests — agent input payload matches the contract, and
teamChat coach lines are delivered only to the owning team.

Run: python3 engine/tests/test_agent_payload.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from engine import agent_payload as ap  # noqa: E402
from engine.state import MatchState, Player, Ball, OPEN_PLAY  # noqa: E402


def _sample_state():
    players = (
        [Player(idx=i, team_id=0, x=-3.0 + i, y=0.5 * i, stamina=0.8) for i in range(5)]
        + [Player(idx=i, team_id=1, x=3.0 - i, y=-0.5 * i, stamina=0.9) for i in range(5)]
    )
    ms = MatchState(tick=42, game_time=84.0, play_mode=OPEN_PLAY,
                    score_home=1, score_away=0, players=players)
    ms.ball = Ball(x=1.2, y=-0.3, vx=0.5, vy=0.0, is_free=False, possessor=2)  # home MID
    return ms


def test_payload_top_level_shape():
    ms = _sample_state()
    pl = ap.build_payload(ms, team_id=0, player_idx=2)
    assert set(pl.keys()) == {"gameState", "teamId", "myPlayers"}
    assert pl["teamId"] == 0
    assert pl["myPlayers"] == [2]


def test_gamestate_fields_match_contract():
    ms = _sample_state()
    gs = ap.build_payload(ms, 0, 2)["gameState"]
    assert set(gs.keys()) == {"tick", "gameTime", "playMode", "modeTeamId",
                              "score", "ball", "players", "teamChat"}
    assert gs["tick"] == 42 and gs["gameTime"] == 84.0 and gs["playMode"] == OPEN_PLAY
    assert gs["score"] == {"home": 1, "away": 0}
    assert len(gs["players"]) == 10  # both teams always


def test_ball_and_possession_shape():
    ms = _sample_state()
    b = ap.build_payload(ms, 0, 2)["gameState"]["ball"]
    assert set(b.keys()) == {"position", "velocity", "isFree", "possessionAgentId"}
    assert b["position"] == {"x": 1.2, "y": -0.3}
    assert b["isFree"] is False
    assert b["possessionAgentId"] == "agentId_2"   # home player idx 2 holds it


def test_player_fields_match_contract():
    ms = _sample_state()
    p0 = ap.build_payload(ms, 0, 2)["gameState"]["players"][0]
    assert set(p0.keys()) == {"teamCode", "agentId", "position", "velocity",
                              "orientation", "stamina", "speed", "isSprinting",
                              "currentAction", "lastAction"}
    assert p0["teamCode"] == "home" and p0["agentId"] == "agentId_0"
    # away players carry teamCode away
    away = [p for p in ap.build_payload(ms, 0, 2)["gameState"]["players"]
            if p["teamCode"] == "away"]
    assert len(away) == 5


def test_positions_on_canonical_pitch_not_wrong_frame():
    ms = _sample_state()
    gs = ap.build_payload(ms, 0, 2)["gameState"]
    xs = [p["position"]["x"] for p in gs["players"]]
    assert all(abs(x) <= 7.0 for x in xs)      # canonical ±7, never ±55
    assert all(abs(x) < 55 for x in xs)


def test_teamchat_is_scoped_to_owning_team():
    ms = _sample_state()
    ap.add_coach_chat(ms, team_id=0, line={"text": "press high", "seq": 1})
    home_chat = ap.build_payload(ms, 0, 2)["gameState"]["teamChat"]
    away_chat = ap.build_payload(ms, 1, 2)["gameState"]["teamChat"]
    assert any(l.get("text") == "press high" for l in home_chat)
    assert away_chat == []          # away must NOT see home's coaching


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn(); print(f"PASS {name}")
            except AssertionError as e:
                failures += 1; print(f"FAIL {name}: {e}")
            except Exception as e:  # noqa: BLE001
                failures += 1; print(f"ERROR {name}: {type(e).__name__}: {e}")
    print(f"\n{'ALL PASSED' if not failures else str(failures)+' FAILED'}")
    sys.exit(1 if failures else 0)
