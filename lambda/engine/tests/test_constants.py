"""Constants tests (Req 11.4): assert the engine's fixed parameters have their intended
values, and NOT the invalid ±55/±35 figures.

Runnable with pytest OR directly: `python3 engine/tests/test_constants.py`.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from engine import constants as c  # noqa: E402


def test_pitch_bounds_are_authoritative():
    assert c.PITCH_X == 7.0
    assert c.PITCH_Y == 3.5
    assert c.HALF_LINE_X == 0.0
    assert c.GOAL_MOUTH_Y == 0.917
    assert c.GOAL_MAX_H == 0.82


def test_pitch_bounds_are_not_the_erroneous_doc_values():
    assert c.PITCH_X not in c._FORBIDDEN_PITCH_VALUES
    assert c.PITCH_Y not in c._FORBIDDEN_PITCH_VALUES
    assert 55.0 not in (c.PITCH_X, c.PITCH_Y)
    assert 35.0 not in (c.PITCH_X, c.PITCH_Y)


def test_timing():
    assert c.DECISION_TICK_S == 2.0
    assert c.DECISION_TIMEOUT_S == 5.0
    assert c.SUBSTEP_HZ == 50
    assert c.MATCH_SECONDS == 120
    assert c.GOLDEN_GOAL_SECONDS == 30
    assert c.MATCH_MAX_SECONDS == 150
    assert c.PRE_MATCH_COUNTDOWN_S == 30  # start delay, NOT golden goal
    assert c.SUBSTEPS_PER_TICK == 100
    assert abs(c.SUBSTEP_DT_S - 0.02) < 1e-9


def test_live_producer_lead_hides_the_tick_wait():
    """The live producer must lead playback by more than the per-tick
    wait, else the stream freezes then bursts every 2 s tick."""
    assert c.LIVE_PRODUCER_LEAD_S > c.LIVE_DECISION_TIMEOUT_S + c.LANDING_MARGIN_S
    assert c.LIVE_PRODUCER_LEAD_S < c.DECISION_TICK_S * 2
def test_stamina_bounds():
    assert c.STAMINA_MAX == 1.0
    assert c.STAMINA_MIN == 0.0
    assert c.STAMINA_START == 1.0


def test_stamina_rates():
    assert abs(c.STAMINA_DRAIN_PER_S_SPRINT - 0.165) < 1e-6
    assert abs(c.STAMINA_REGEN_PER_S - 0.15) < 1e-6
    assert not hasattr(c, "STAMINA_SPEED_FLOOR")
    assert c.STAMINA_DRAIN_PER_S_SPRINT > 0 and c.STAMINA_REGEN_PER_S > 0

def test_team_and_formation_structure():
    assert c.PLAYERS_PER_TEAM == 5
    assert c.GK_PLAYER_ID == 0
    assert c.DEFAULT_FORMATION == "1-2-1"
    assert c.DEFAULT_FORMATION in c.SUPPORTED_FORMATIONS
    assert len(c.SUPPORTED_FORMATIONS) == 8
    assert "4-0-0" in c.SUPPORTED_FORMATIONS
    # every formation describes 4 outfield players
    for f in c.SUPPORTED_FORMATIONS:
        assert sum(int(n) for n in f.split("-")) == 4, f


def test_command_set_includes_slide_tackle():
    assert "SLIDE_TACKLE" in c.COMMAND_TYPES
    for required in ("MOVE_TO", "SHOOT", "PASS", "GK_DISTRIBUTE", "CLEAR_OVERRIDE", "RESET"):
        assert required in c.COMMAND_TYPES
    assert set(c.SHOT_AIM_LOCATIONS) == {"TL", "TR", "BL", "BR", "CENTER"}


def test_points_model_is_3_1_0():
    assert (c.POINTS_WIN, c.POINTS_DRAW, c.POINTS_LOSS) == (3, 1, 0)


def test_physics_ranges_are_sane():
    assert (c.PLAYER_WALK_SPEED, c.PLAYER_SPRINT_SPEED) == (1.0, 1.5)
    assert c.PLAYER_ACCEL_PER_FRAME == 0.2
    assert c.PLAYER_TURN_MAX_DEG == 14.4
    assert (c.PLAYER_BOUND_X, c.PLAYER_BOUND_Y) == (6.4, 3.6)
    assert not hasattr(c, "BALL_DRAG_PER_S")
    assert 5.0 <= c.PLAYER_SPEED_MAX <= 7.0
    assert 10.0 <= c.BALL_SPEED_MAX <= 20.0


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except AssertionError as e:
                failures += 1
                print(f"FAIL {name}: {e}")
    print(f"\n{'ALL PASSED' if not failures else str(failures) + ' FAILED'}")
    sys.exit(1 if failures else 0)
