"""Regression test — DynamoDB float marshalling in the Match Runner handler.

The runner once persisted the engine's match record straight to DynamoDB, which
raised `TypeError: Float types are not supported. Use Decimal types instead.`
*after* the frames were already written to S3 — so the match never got an
`af-matches` record and its session never left `in_progress`, leaving the match
viewer stuck on "Waiting for server".

`handler._to_ddb` sanitises every value (floats → Decimal, recursively) before a
`put_item`. These tests assert that contract on a record shaped like the real
one, so the float path can't regress unnoticed (the `match_runner` tests use
in-memory stubs that never marshal to DynamoDB, which is why this slipped by).
"""

import math
import os
import sys
from decimal import Decimal

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from runner.handler import _to_ddb  # noqa: E402


def _assert_no_floats(value):
    """Recursively assert the sanitised structure contains no `float`."""
    assert not isinstance(value, float), f"stray float: {value!r}"
    if isinstance(value, dict):
        for v in value.values():
            _assert_no_floats(v)
    elif isinstance(value, (list, tuple, set)):
        for v in value:
            _assert_no_floats(v)


def test_floats_become_decimal():
    assert _to_ddb(1.5) == Decimal("1.5")
    assert isinstance(_to_ddb(1.5), Decimal)
    # str()-based conversion avoids binary-float noise (not 0.1000000000000000055…)
    assert _to_ddb(0.1) == Decimal("0.1")


def test_ints_bools_strings_untouched():
    assert _to_ddb(3) == 3 and isinstance(_to_ddb(3), int)
    # bool must stay bool (bool is a subclass of int — don't coerce it)
    assert _to_ddb(True) is True
    assert _to_ddb(False) is False
    assert _to_ddb("ChaseBall") == "ChaseBall"
    assert _to_ddb(None) is None


def test_non_finite_floats_coerced_to_zero():
    # DynamoDB also rejects NaN/Inf; _to_ddb coerces them so a write never fails.
    assert _to_ddb(float("nan")) == Decimal(0)
    assert _to_ddb(float("inf")) == Decimal(0)
    assert _to_ddb(float("-inf")) == Decimal(0)


def test_nested_match_record_is_fully_sanitised():
    # A record shaped like build_match_record's output, with the float-bearing
    # fields that caused the original failure (ended_game_time, goal timestamps
    # and positions, nested stats).
    record = {
        "match_id": "m1",
        "status": "completed",
        "result": {"home_score": 2, "away_score": 1},   # ints
        "ended_game_time": 118.4,                         # float
        "match_duration_seconds": 120,
        "is_practice": True,
        "goals": [
            {"team": "home", "game_time": 37.25, "pos": [3.5, -1.0], "scorer": "agentId_4"},
            {"team": "away", "game_time": 95.0, "pos": [-6.0, 0.5], "scorer": "agentId_1"},
        ],
        "command_tallies": {"home": {"PRESS_BALL": 42}, "away": {"MOVE_TO": 37}},
        "winner": "home",
    }
    out = _to_ddb(record)
    _assert_no_floats(out)
    # structure + non-float values preserved
    assert out["result"] == {"home_score": 2, "away_score": 1}
    assert out["ended_game_time"] == Decimal("118.4")
    assert out["goals"][0]["game_time"] == Decimal("37.25")
    assert out["goals"][0]["pos"] == [Decimal("3.5"), Decimal("-1.0")]
    assert out["is_practice"] is True
    assert out["winner"] == "home"
