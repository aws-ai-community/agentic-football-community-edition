"""Shared DynamoDB marshalling helper.

boto3's DynamoDB resource rejects Python ``float`` ("Float types are not
supported. Use Decimal types instead."). The engine produces floats throughout
a match record (``ended_game_time``, goal timestamps/positions, nested stats),
so every item written to DynamoDB must be sanitised first. This lives in the
engine package so both the Match-record writers (the old runner Lambda and the
co-located hub task) share one implementation.
"""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any


def to_ddb(value: Any) -> Any:
    """Recursively convert a value into DynamoDB-safe types.

    Floats → ``Decimal`` (via ``str`` to avoid binary-float noise); recurses
    through dicts/lists/tuples/sets. Non-finite floats (NaN/Inf) — which Decimal
    would carry through but DynamoDB also rejects — are coerced to 0. ``bool`` is
    preserved (it's a subclass of ``int`` but must stay a boolean).
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            return Decimal(0)
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: to_ddb(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_ddb(v) for v in value]
    if isinstance(value, set):
        return {to_ddb(v) for v in value}
    return value
