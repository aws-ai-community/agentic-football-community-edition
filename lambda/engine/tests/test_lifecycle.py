"""Task 3.7a tests — pre-kickoff phase (gameTime=0 + countdown 30->0), go-live
one-shot, kickoff transition, then live open play; integrates with run_match.
Run: python3 engine/tests/test_lifecycle.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from engine import lifecycle as L  # noqa: E402
from engine import match as M  # noqa: E402
from engine import constants as c  # noqa: E402
from engine import formations as F  # noqa: E402
from engine.state import MatchState  # noqa: E402


def _match():
    s = MatchState()
    s.home_formation = "1-2-1"
    s.away_formation = "1-2-1"
    s.players = F.place_all("1-2-1", "1-2-1")
    return s


def test_pre_kickoff_holds_game_time_zero():
    s = _match()
    events = L.run_pre_kickoff(s)
    countdowns = [e for e in events if e["type"] == "countdown"]
    assert all(e["gameTime"] == 0.0 for e in countdowns)


def test_countdown_ticks_from_30_to_0():
    s = _match()
    events = L.run_pre_kickoff(s, countdown_s=30, countdown_hz=1)
    countdowns = [e["countdown"] for e in events if e["type"] == "countdown"]
    assert countdowns[0] == 30.0
    assert countdowns[-1] == 0.0
    assert countdowns == sorted(countdowns, reverse=True)   # strictly decreasing
    assert len(countdowns) == 31                             # 30..0 inclusive


def test_go_live_is_one_shot_after_countdown():
    s = _match()
    events = L.run_pre_kickoff(s)
    go_lives = [e for e in events if e["type"] == "go_live"]
    assert len(go_lives) == 1
    # go-live comes after all countdown events and before kickoff
    types = [e["type"] for e in events]
    assert types.index("go_live") > max(i for i, t in enumerate(types) if t == "countdown")
    assert types.index("kickoff") > types.index("go_live")


def test_kickoff_transitions_to_live_open_play():
    s = _match()
    L.run_pre_kickoff(s)
    assert s.phase == "live"
    assert s.play_mode == "OPEN_PLAY"
    assert s.game_time == 0.0
    assert s.tick == 0


def test_players_in_formation_during_pre_kickoff():
    s = MatchState()               # no players yet
    s.home_formation = "2-1-1"
    s.away_formation = "1-2-1"
    L.run_pre_kickoff(s)
    assert len(s.players) == 10
    gk = s.player(0, 0)
    assert gk.x == -5.5            # HOME GK in formation
    away_gk = s.player(1, 0)
    assert away_gk.x == 5.5        # AWAY GK mirrored


def test_ball_centred_and_at_rest_pre_kickoff():
    s = _match()
    s.ball.x, s.ball.y, s.ball.vx = 3.0, 2.0, 5.0
    L.run_pre_kickoff(s)
    # the kick-off taker holds the ball just off the centre spot, at rest
    assert abs(s.ball.x) < 0.1 and abs(s.ball.y) < 0.6
    assert s.ball.possessor is not None and s.kickoff_wait == (
        c.KICKOFF_WAIT_FRAMES_HOME if s.players[s.ball.possessor].team_id == c.HOME_TEAM_ID
        else c.KICKOFF_WAIT_FRAMES)
    assert (s.ball.vx, s.ball.vy) == (0.0, 0.0)


def test_higher_countdown_hz_more_frames():
    s = _match()
    ev1 = L.run_pre_kickoff(_match(), countdown_s=30, countdown_hz=1)
    ev2 = L.run_pre_kickoff(_match(), countdown_s=30, countdown_hz=2)
    c1 = [e for e in ev1 if e["type"] == "countdown"]
    c2 = [e for e in ev2 if e["type"] == "countdown"]
    assert len(c2) > len(c1)


def test_integrates_with_run_match():
    s = _match()
    events = L.run_pre_kickoff(s)
    rec = M.run_match(s, decide_fn=None, collect_snapshots=False)
    rec["lifecycle"] = events
    assert rec["status"] == "completed"
    # match starts at gameTime 0 (intro didn't consume match time) and ran full
    assert rec["ended_game_time"] >= c.MATCH_SECONDS - 0.05
    assert any(e["type"] == "go_live" for e in rec["lifecycle"])
    assert any(e["type"] == "kickoff" for e in rec["lifecycle"])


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
