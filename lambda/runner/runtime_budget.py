"""Task 7.3 — match runtime budget assessment (Lambda vs Fargate).

A full match is 60 decision ticks (120s / 2s). The engine's own compute is
negligible (≈ 0.3s total incl. 6000 snapshots). Wall-
clock is dominated by agent latency, and the 10 per-tick agents are invoked
**concurrently** (Task 3.8 fan-out), so total ≈ ticks × per-tick latency, NOT
ticks × 10 × latency. Each tick is bounded by the 5s decision timeout (Req 6.7).

Worst case (every tick hits the 5s timeout ceiling):
  60 ticks × 5s + golden goal (≤15 more ticks) ≈ 6.25 min
Typical (agents answer in ~0.5–2s):
  0.5–2 min.

Both are comfortably under the **Lambda 15-minute limit** with margin, so the
Match Runner runs as a Lambda (no always-on compute; scale-to-zero). Fargate is
NOT required for MVP; if future changes push a match past the Lambda ceiling
(e.g. much longer matches or slower models), move the runner behind the same
`RunnerDeps` interface onto an on-demand Fargate task (RunTask per match). This
module just encodes the bound so a test can assert we stay within budget.
"""

from __future__ import annotations

from engine import constants as c

LAMBDA_LIMIT_SECONDS = 15 * 60          # 900s hard Lambda limit
LAMBDA_BUDGET_SECONDS = 14 * 60         # our usable budget (leave setup margin)

# Engine-only overhead for a full match incl. 50 Hz snapshot capture.
ENGINE_OVERHEAD_SECONDS = 0.5           # conservative (≈ 0.3s)


def max_decision_ticks() -> int:
    """Regulation + full golden goal, as decision ticks."""
    return int(round(c.MATCH_MAX_SECONDS / c.DECISION_TICK_S))


def worst_case_wall_clock_seconds(per_tick_latency_s: float = c.DECISION_TIMEOUT_S) -> float:
    """Upper bound on a match's wall-clock at a given per-tick agent latency.

    Agents fan out concurrently, so a tick costs ~one agent latency, not ten.
    """
    return max_decision_ticks() * per_tick_latency_s + ENGINE_OVERHEAD_SECONDS


def fits_in_lambda(per_tick_latency_s: float = c.DECISION_TIMEOUT_S) -> bool:
    """True if the worst case stays within the usable Lambda budget."""
    return worst_case_wall_clock_seconds(per_tick_latency_s) <= LAMBDA_BUDGET_SECONDS


def recommended_compute(per_tick_latency_s: float = c.DECISION_TIMEOUT_S) -> str:
    """'lambda' when the match fits the Lambda budget, else 'fargate'."""
    return "lambda" if fits_in_lambda(per_tick_latency_s) else "fargate"
