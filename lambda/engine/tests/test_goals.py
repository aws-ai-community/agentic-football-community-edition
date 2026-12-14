"""Task 3.6 tests — goal detection, scoring, post-goal reset + full stamina
restore, and stamina drain/regen sanity (physics).
Run: python3 engine/tests/test_goals.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from engine import goals as G  # noqa: E402
from engine import lifecycle as L  # noqa: E402
from engine import physics as P  # noqa: E402
from engine import constants as c  # noqa: E402
from engine import formations as F  # noqa: E402
from engine.state import MatchState, Ball  # noqa: E402


def _match():
    s = MatchState()
    s.home_formation = "1-2-1"
    s.away_formation = "1-2-1"
    s.players = F.place_all("1-2-1", "1-2-1")
    return s


# --- detection ------------------------------------------------------------
def test_on_target_home_goal():
    assert G.is_goal(7.0, 0.0) == c.HOME_TEAM_ID
    assert G.is_goal(7.05, 0.5) == c.HOME_TEAM_ID     # slight overshoot, in mouth


def test_on_target_away_goal():
    assert G.is_goal(-7.0, -0.3) == c.AWAY_TEAM_ID


def test_wide_shot_no_goal():
    assert G.is_goal(7.0, 1.0) is None                # |y| > 0.64
    assert G.is_goal(6.5, 0.0) is None                # not past the line


def test_midfield_no_goal():
    assert G.is_goal(0.0, 0.0) is None


# --- scoring + reset ------------------------------------------------------
def test_home_goal_increments_and_resets():
    s = _match()
    # drain some stamina + scatter first
    for p in s.players:
        p.stamina = 0.3
        p.x = 1.0
    s.ball = Ball(x=7.0, y=0.2, vx=10.0, possessor=None)
    ev = G.check_and_apply_goal(s)
    assert ev is not None
    assert s.score_home == 1 and s.score_away == 0
    assert ev["team_code"] == "home"
    # nothing is reset synchronously: the restart state machine owns the dead
    # window (clock frozen, ball rests in the net, play stopped, conceding team kicks)
    assert s.restart_kind == "goal" and s.play_mode == "GOAL"
    assert s.ball.x == c.GOAL_NET_X and (s.ball.vx, s.ball.vy) == (0.0, 0.0)
    assert s.ball.possessor is None and s.ball.is_free
    assert s.mode_team_id == c.AWAY_TEAM_ID
    # drive the restart to completion: formation reset, stamina restored, kicker
    # holds the ball at (0, +0.5) (away), and play is live again
    L.run_restart(s)
    assert all(p.stamina == c.STAMINA_MAX for p in s.players)
    assert s.play_mode == "OPEN_PLAY" and s.restart_kind is None
    gk = s.player(0, 0)
    assert gk.x == -5.5
    kicker = s.player(c.AWAY_TEAM_ID, 4)
    assert (kicker.x, kicker.y) == (0.0, 0.5)
    assert s.players[s.ball.possessor] is kicker


def test_away_goal_increments_and_conceding_is_home():
    s = _match()
    s.ball = Ball(x=-7.0, y=0.0, possessor=None)
    ev = G.check_and_apply_goal(s)
    assert s.score_away == 1 and s.score_home == 0
    assert s.mode_team_id == c.HOME_TEAM_ID
    L.run_restart(s)
    kicker = s.player(c.HOME_TEAM_ID, 4)
    assert (kicker.x, kicker.y) == (0.0, -0.5)


def test_no_goal_returns_none_and_no_score():
    s = _match()
    s.ball = Ball(x=0.0, y=0.0)
    assert G.check_and_apply_goal(s) is None
    assert s.score_home == 0 and s.score_away == 0


def test_goal_event_recorded_in_order():
    s = _match()
    s.game_time = 12.0
    s.ball = Ball(x=7.0, y=0.0)
    G.check_and_apply_goal(s)
    s.game_time = 40.0
    s.ball = Ball(x=-7.0, y=0.0)
    G.check_and_apply_goal(s)
    assert len(s.goals) == 2
    assert s.goals[0]["team_code"] == "home"
    assert s.goals[1]["team_code"] == "away"
    assert s.goals[0]["game_time"] == 12.0
    assert s.goals[1]["score"] == {"home": 1, "away": 1}


def test_reset_clears_movement_intent():
    s = _match()
    for p in s.players:
        p.move_target = (3.0, 3.0)
        p.is_sprinting = True
    s.ball = Ball(x=7.0, y=0.0)
    G.check_and_apply_goal(s)
    assert all(p.move_target is None and not p.is_sprinting for p in s.players)


# --- stamina drain/regen (physics side of 3.6) ----------------------------
def test_stamina_drains_on_sprint_regens_on_idle():
    s = _match()
    sprinter = s.player(0, 4)
    sprinter.stamina = 1.0
    sprinter.is_sprinting = True
    sprinter.move_target = (6.0, 0.0)
    idler = s.player(0, 1)
    idler.stamina = 0.5                    # idle (no target)
    for _ in range(c.SUBSTEPS_PER_TICK):
        P.substep(s)
    assert sprinter.stamina < 1.0          # sprint drained
    assert idler.stamina > 0.5             # idle regenerated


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
