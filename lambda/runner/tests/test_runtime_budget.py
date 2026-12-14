"""Task 7.3 tests — a full 10-agent match fits the Lambda 15-min budget with
margin at the worst-case per-tick latency; the runner stays on Lambda (no
always-on compute). Run: python3 runner/tests/test_runtime_budget.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from runner import runtime_budget as B  # noqa: E402
from engine import constants as c  # noqa: E402


def test_max_ticks_covers_regulation_plus_golden_goal():
    assert B.max_decision_ticks() == int(round(c.MATCH_MAX_SECONDS / c.DECISION_TICK_S))
    assert B.max_decision_ticks() == 75          # (120+30)/2


def test_worst_case_fits_lambda_with_margin():
    # every tick hitting the 5s decision-timeout ceiling
    worst = B.worst_case_wall_clock_seconds(c.DECISION_TIMEOUT_S)
    assert worst < B.LAMBDA_BUDGET_SECONDS       # under our usable budget
    # comfortable margin: worst case is well under half the hard limit
    assert worst < B.LAMBDA_LIMIT_SECONDS * 0.5


def test_typical_latency_is_minutes():
    assert B.worst_case_wall_clock_seconds(1.0) < 120     # ~1–2 min typical
    assert B.worst_case_wall_clock_seconds(2.0) < 180


def test_recommended_compute_is_lambda_for_mvp():
    assert B.recommended_compute(c.DECISION_TIMEOUT_S) == "lambda"
    assert B.fits_in_lambda(c.DECISION_TIMEOUT_S) is True


def test_would_recommend_fargate_only_if_over_budget():
    # a hypothetical 12s/tick latency would blow the budget -> fargate
    assert B.recommended_compute(12.0) == "fargate"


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
