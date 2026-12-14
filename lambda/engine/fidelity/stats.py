"""Small pure-Python statistics used by the fidelity validators (no numpy/scipy)."""
from __future__ import annotations
import math
from typing import Sequence


def quantile(xs: Sequence[float], q: float) -> float:
    """Linear-interpolated quantile; nan for an empty sample."""
    if not xs:
        return float("nan")
    s = sorted(xs)
    pos = q * (len(s) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs) if xs else float("nan")


def ks_2samp(a: Sequence[float], b: Sequence[float]) -> tuple:
    """Two-sample Kolmogorov-Smirnov: (D, asymptotic p-value). (nan, nan) if a side is empty."""
    if not a or not b:
        return float("nan"), float("nan")
    xa, xb = sorted(a), sorted(b)
    na, nb = len(xa), len(xb)
    i = j = 0
    d = 0.0
    while i < na and j < nb:
        v = xa[i] if xa[i] <= xb[j] else xb[j]
        while i < na and xa[i] <= v:
            i += 1
        while j < nb and xb[j] <= v:
            j += 1
        d = max(d, abs(i / na - j / nb))
    en = math.sqrt(na * nb / (na + nb))
    lam = (en + 0.12 + 0.11 / en) * d
    if lam < 1e-9:
        return d, 1.0
    p = 0.0
    for k in range(1, 101):
        t = 2 * (-1) ** (k - 1) * math.exp(-2 * k * k * lam * lam)
        p += t
        if abs(t) < 1e-10:
            break
    return d, max(0.0, min(1.0, p))


def two_prop_z(k1: int, n1: int, k2: int, n2: int) -> tuple:
    """Two-proportion z test: (z, two-sided p). (nan, nan) when a side has n == 0."""
    if n1 == 0 or n2 == 0:
        return float("nan"), float("nan")
    p = (k1 + k2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    if se == 0:
        return 0.0, 1.0
    z = (k1 / n1 - k2 / n2) / se
    return z, math.erfc(abs(z) / math.sqrt(2))


def tv_distance(p: dict, q: dict) -> float:
    """Total-variation distance between two non-negative count/probability dicts."""
    sp, sq = sum(p.values()), sum(q.values())
    if sp <= 0 or sq <= 0:
        return float("nan")
    keys = set(p) | set(q)
    return 0.5 * sum(abs(p.get(k, 0) / sp - q.get(k, 0) / sq) for k in keys)


def f1_within(real: Sequence[int], pred: Sequence[int], tol: int = 3) -> tuple:
    """Greedy one-to-one matching of event frames within +/-tol. Returns (tp, fp, fn)."""
    used = [False] * len(pred)
    tp = 0
    for r in sorted(real):
        best, bd = -1, tol + 1
        for k, q in enumerate(pred):
            if not used[k] and abs(q - r) < bd:
                best, bd = k, abs(q - r)
        if best >= 0:
            used[best] = True
            tp += 1
    return tp, len(pred) - tp, len(real) - tp


def f1_score(tp: int, fp: int, fn: int) -> float:
    d = 2 * tp + fp + fn
    return 1.0 if d == 0 else 2 * tp / d
