"""Per-event-type conditional validators over the event table.

`extract_packet(table)` reduces one match to a small JSON-able packet of event statistics.
Packets merge by summing, so reference-vs-CE comparison, split-half tolerances and the
regression test all work on packets, never on the (large) tables.

Every metric has a kind (rate / ks / tv), a distance, and a tolerance. Tolerances are NOT
chosen by hand: `split_half_tolerances` repeatedly splits the reference matches into two halves
(deterministic RNG) and takes the 95th percentile of the reference-vs-reference distance. A CE
distance at or below that is within the reference matches' own match-to-match variability.

Window rules (all frames are 50 Hz table frames, live = phase 7 and play mode 1):
  release   : carrier -> free, ball speed >= 3 within 3 frames, no re-acquisition in 6
  steal     : the tackler holds the ball within SLIDE_WINDOW frames of the slide start
  slide     : start of a TackleBall run (tackle attempt) or the engine slide flag (events.py);
              the opposing carrier is the carrier at the frame BEFORE the start
  gk hold   : run of live frames with the GK carrying, default AI for the whole run
"""
from __future__ import annotations

import math
import random
from typing import Optional

from . import events as E
from .stats import ks_2samp, mean, quantile, tv_distance, two_prop_z

E_KICK_MIN, E_SHOT_MIN = 7.0, 11.0     # release speed classes (u/s): pass < 7 <= kick < 11 <= shot
RELEASE_SPEED = 3.0
RELEASE_WIN, REACQ_WIN = 3, 6
RECEIVER_WIN = 200
SLIDE_WINDOW = 30
DWELL_CAP = 150
MIN_N_RATE = 30
MIN_N_SAMPLES = 10
MIN_ROW_N = 30
MAX_SAMPLES = 5000

INF = float("inf")
# (name, lo, hi): lo <= v < hi
AGE_BUCKETS = (("1-4", 1, 5), ("5-24", 5, 25), ("25-49", 25, 50), ("50+", 50, INF))
DIST_BUCKETS = (("<0.6", 0.0, 0.6), ("0.6-1.2", 0.6, 1.2), (">1.2", 1.2, INF))
PASS_BUCKETS = (("0-2", 0.0, 2.0), ("2-4", 2.0, 4.0), ("4+", 4.0, INF))


def _bucket(v: float, buckets) -> Optional[str]:
    for name, lo, hi in buckets:
        if lo <= v < hi:
            return name
    return None


def _empty_packet(name: str, source: str) -> dict:
    return {
        "name": name, "source": source, "live_frames": 0, "default_player_live_frames": 0,
        "hazard": {b[0]: [0, 0] for b in AGE_BUCKETS},
        "steal": {b[0]: [0, 0] for b in DIST_BUCKETS},
        "slides": 0, "slides_vs_gk": 0, "slides_loose": 0,
        "gk_hold": [], "gk_frames": 0, "carrier_frames": 0,
        "pass_speed": {b[0]: [] for b in PASS_BUCKETS},
        "releases": {"pass": 0, "kick": 0, "shot": 0},
        "dwell_release": [], "dwell_slide": [],
        "trans": {}, "occ": {},
    }


def detect_releases(t: E.EventTable) -> list:
    """Release events (carrier -> free with non-zero speed), live frames only."""
    B = t.ball
    poss, live = B["poss"], B["live"]
    n = t.n_frames
    out = []
    for f in range(1, n):
        if not (live[f] and poss[f - 1] >= 0 and poss[f] < 0):
            continue
        hi = min(n, f + RELEASE_WIN + 1)
        sp = max(math.hypot(B["vx"][g], B["vy"][g]) for g in range(f, hi))
        if sp < RELEASE_SPEED:
            continue
        if any(poss[g] >= 0 for g in range(f, min(n, f + REACQ_WIN + 1))):
            continue
        p = poss[f - 1]
        recv, rg = -1, -1
        for g in range(f + 1, min(n, f + RECEIVER_WIN)):
            if poss[g] >= 0:
                recv, rg = poss[g], g
                break
        kind = "pass" if sp < E_KICK_MIN else ("kick" if sp < E_SHOT_MIN else "shot")
        out.append({"frame": f, "p": p, "speed": sp, "kind": kind, "recv": recv,
                    "recv_frame": rg, "age": B["ball_age"][f - 1]})
    return out


def _slide_starts(t: E.EventTable, p: int) -> list:
    sl = t.player_col("sliding", p)
    return [f for f in range(len(sl)) if sl[f] and (f == 0 or not sl[f - 1])]


def extract_packet(t: E.EventTable) -> dict:
    pk = _empty_packet(t.meta["name"], t.meta["source"])
    B, P = t.ball, t.players
    n = t.n_frames
    poss, live = B["poss"], B["live"]
    pk["live_frames"] = sum(1 for v in live if v)
    cols = {k: [P[k][p::10] for p in range(10)]
            for k in ("x", "y", "label", "default_ai", "sliding")}
    pk["default_player_live_frames"] = sum(
        1 for p in range(10) for f in range(n) if live[f] and cols["default_ai"][p][f])

    # GK carrier share + hold durations
    f = 0
    while f < n:
        if live[f] and poss[f] >= 0:
            pk["carrier_frames"] += 1
            if poss[f] % 5 == 0:
                pk["gk_frames"] += 1
        f += 1
    f = 0
    while f < n:
        p = poss[f]
        if live[f] and p >= 0 and p % 5 == 0 and (f == 0 or poss[f - 1] != p):
            e = f
            while e + 1 < n and poss[e + 1] == p and live[e + 1]:
                e += 1
            da = cols["default_ai"][p]
            if all(da[g] for g in range(max(0, f - 1), e + 1)):
                pk["gk_hold"].append(e - f + 1)
            f = e + 1
        else:
            f += 1

    # releases: hazard by ball age, pass speed vs distance, kick dwell
    rels = detect_releases(t)
    rel_at = {r["frame"]: r for r in rels}
    for f in range(n - 1):
        p = poss[f]
        if live[f] and p >= 0 and p % 5 != 0 and cols["default_ai"][p][f]:
            b = _bucket(B["ball_age"][f], AGE_BUCKETS)
            if b is not None:
                pk["hazard"][b][1] += 1
                if f + 1 in rel_at and rel_at[f + 1]["p"] == p:
                    pk["hazard"][b][0] += 1
    for r in rels:
        p, f = r["p"], r["frame"]
        pk["releases"][r["kind"]] += 1
        if not (cols["default_ai"][p][f] and cols["default_ai"][p][f - 1]):
            continue
        if r["kind"] == "pass" and r["recv"] >= 0 and r["recv"] // 5 == p // 5 and r["recv"] != p:
            q = r["recv"]
            d = math.hypot(cols["x"][p][f - 1] - cols["x"][q][f - 1],
                           cols["y"][p][f - 1] - cols["y"][q][f - 1])
            b = _bucket(d, PASS_BUCKETS)
            if b is not None:
                pk["pass_speed"][b].append(r["speed"])
        d = _dwell(cols, p, f, n)
        if d is not None:
            pk["dwell_release"].append(d)

    # slides: steal rate by start distance, post-slide dwell
    for p in range(10):
        for f in _slide_starts(t, p):
            if not (live[f] and cols["default_ai"][p][f]):
                continue
            pk["slides"] += 1
            c = poss[f - 1] if f > 0 else -1
            if c >= 0 and c // 5 != p // 5:
                d = math.hypot(cols["x"][p][f] - cols["x"][c][f], cols["y"][p][f] - cols["y"][c][f])  # at start
                b = _bucket(d, DIST_BUCKETS)
                won = any(poss[g] == p for g in range(f, min(n, f + SLIDE_WINDOW + 1)))
                pk["steal"][b][1] += 1
                pk["steal"][b][0] += int(won)
                if c % 5 == 0:
                    pk["slides_vs_gk"] += 1
            else:
                pk["slides_loose"] += 1
            e = f
            sl = cols["sliding"][p]
            while e + 1 < n and sl[e + 1]:
                e += 1
            d2 = _dwell(cols, p, e + 1, n)
            if d2 is not None:
                pk["dwell_slide"].append(d2)

    # label transitions + occupancy over default-AI live frames
    lab, da = cols["label"], cols["default_ai"]
    for p in range(10):
        for f in range(1, n):
            if live[f] and live[f - 1] and da[p][f] and da[p][f - 1]:
                a, b = lab[p][f - 1], lab[p][f]
                pk["occ"][b] = pk["occ"].get(b, 0) + 1
                if a != b:
                    k = f"{a}>{b}"
                    pk["trans"][k] = pk["trans"].get(k, 0) + 1
                pk["trans"][f"{a}>="] = pk["trans"].get(f"{a}>=", 0) + 1     # row total
    return pk


def _dwell(cols: dict, p: int, f: int, n: int) -> Optional[int]:
    """Frames the label held at frame f persists (cap DWELL_CAP); None if censored by a command."""
    if f >= n:
        return None
    lab, da = cols["label"][p], cols["default_ai"][p]
    g = f
    while g < n and g - f < DWELL_CAP:
        if not da[g]:
            return None
        if lab[g] != lab[f]:
            return g - f
        g += 1
    return DWELL_CAP if g - f >= DWELL_CAP else None


# ---------------------------------------------------------------------------
# Merge + metrics
# ---------------------------------------------------------------------------

def merge_packets(pks: list) -> dict:
    out = _empty_packet("merged", "+".join(sorted({p["source"] for p in pks})) if pks else "")
    out["n_matches"] = len(pks)
    for pk in pks:
        for k in ("live_frames", "default_player_live_frames", "slides", "slides_vs_gk",
                  "slides_loose", "gk_frames", "carrier_frames"):
            out[k] += pk[k]
        for g in ("hazard", "steal"):
            for b, (k, n) in pk[g].items():
                out[g][b][0] += k
                out[g][b][1] += n
        for k in ("gk_hold", "dwell_release", "dwell_slide"):
            out[k].extend(pk[k])
        for b, v in pk["pass_speed"].items():
            out["pass_speed"][b].extend(v)
        for k, v in pk["releases"].items():
            out["releases"][k] += v
        for g in ("trans", "occ"):
            for k, v in pk[g].items():
                out[g][k] = out[g].get(k, 0) + v
    return out


def _rate(k: int, n: int) -> float:
    return k / n if n else float("nan")


def metric_defs() -> list:
    """[(key, kind, extractor)] kind in rate|ks|tv. rate extractor -> (k, n); ks -> list;
    tv -> (dict_a_builder handled in compare)."""
    defs = []
    for b, _, _ in AGE_BUCKETS:
        defs.append((f"release_rate_age_{b}", "rate", lambda m, b=b: tuple(m["hazard"][b])))
    for b, _, _ in DIST_BUCKETS:
        defs.append((f"steal_rate_dist_{b}", "rate", lambda m, b=b: tuple(m["steal"][b])))
    defs.append(("slide_per_player_min", "rate",
                 lambda m: (m["slides"], m["default_player_live_frames"] / 3000.0)))
    defs.append(("gk_carrier_time_share", "rate", lambda m: (m["gk_frames"], m["carrier_frames"])))
    defs.append(("gk_hold_frames", "ks", lambda m: m["gk_hold"]))
    for b, _, _ in PASS_BUCKETS:
        defs.append((f"pass_speed_dist_{b}", "ks", lambda m, b=b: m["pass_speed"][b]))
    defs.append(("post_release_dwell", "ks", lambda m: m["dwell_release"]))
    defs.append(("post_slide_dwell", "ks", lambda m: m["dwell_slide"]))
    defs.append(("label_transition_matrix", "tv", None))
    defs.append(("label_occupancy", "tv", None))
    return defs


def _trans_rows(m: dict) -> dict:
    rows: dict = {}
    for k, v in m["trans"].items():
        a, b = k.split(">", 1)
        if b == "=":
            rows.setdefault(a, {})["__total__"] = v
        else:
            rows.setdefault(a, {})[b] = v
    return rows


def _tv_matrix(a: dict, b: dict) -> tuple:
    """Row-weighted TV between conditional next-label distributions (rows with >= MIN_ROW_N
    transitions in both). Returns (distance, n_transitions_a, n_transitions_b)."""
    ra, rb = _trans_rows(a), _trans_rows(b)
    num = den = 0.0
    for lab, row in ra.items():
        if lab not in rb:
            continue
        ta = sum(v for k, v in row.items() if k != "__total__")
        tb = sum(v for k, v in rb[lab].items() if k != "__total__")
        if ta < MIN_ROW_N or tb < MIN_ROW_N:
            continue
        w = row.get("__total__", ta)
        num += w * tv_distance({k: v for k, v in row.items() if k != "__total__"},
                               {k: v for k, v in rb[lab].items() if k != "__total__"})
        den += w
    na = sum(v for k, v in a["trans"].items() if not k.endswith(">="))
    nb = sum(v for k, v in b["trans"].items() if not k.endswith(">="))
    return (num / den if den else float("nan")), na, nb


def compare(a: dict, b: dict, defs: Optional[list] = None) -> dict:
    """Per-metric comparison of two merged packets (a = reference, b = CE)."""
    res = {}
    for key, kind, fn in (defs or metric_defs()):
        if kind == "rate":
            ka, na = fn(a)
            kb, nb = fn(b)
            pa, pb = _rate(ka, na), _rate(kb, nb)
            ok = na >= (MIN_N_RATE if key != "slide_per_player_min" else 1) and \
                nb >= (MIN_N_RATE if key != "slide_per_player_min" else 1)
            if key == "slide_per_player_min":
                z, pv = float("nan"), float("nan")      # exposure-based rate: no z test
            else:
                z, pv = two_prop_z(int(ka), int(na), int(kb), int(nb))
            dist = abs(pa - pb) if ok else float("nan")
            res[key] = {"kind": kind, "real": pa, "ce": pb, "n_real": na, "n_ce": nb,
                        "distance": dist, "p": pv, "enough": ok}
        elif kind == "ks":
            sa, sb = fn(a)[:MAX_SAMPLES], fn(b)[:MAX_SAMPLES]
            ok = len(sa) >= MIN_N_SAMPLES and len(sb) >= MIN_N_SAMPLES
            d, pv = ks_2samp(sa, sb) if ok else (float("nan"), float("nan"))
            res[key] = {"kind": kind, "real": mean(sa), "ce": mean(sb), "real_median": quantile(sa, .5),
                        "ce_median": quantile(sb, .5), "n_real": len(sa), "n_ce": len(sb),
                        "distance": d, "p": pv, "enough": ok}
        else:
            if key == "label_transition_matrix":
                d, na, nb = _tv_matrix(a, b)
            else:
                d = tv_distance(a["occ"], b["occ"])
                na, nb = sum(a["occ"].values()), sum(b["occ"].values())
            res[key] = {"kind": kind, "real": None, "ce": None, "n_real": na, "n_ce": nb,
                        "distance": d, "p": float("nan"), "enough": d == d}
    return res


def split_half_tolerances(packets: list, n_splits: int = 60, seed: int = 20261203,
                          q: float = 0.95) -> dict:
    """Per-metric tolerance = q-quantile of the reference-vs-reference distance over random half splits
    of the matches (deterministic RNG)."""
    rng = random.Random(seed)
    dists: dict = {}
    idx = list(range(len(packets)))
    half = len(packets) // 2
    for _ in range(n_splits):
        rng.shuffle(idx)
        A = merge_packets([packets[i] for i in idx[:half]])
        Bm = merge_packets([packets[i] for i in idx[half:2 * half]])
        for k, v in compare(A, Bm).items():
            if v["distance"] == v["distance"]:
                dists.setdefault(k, []).append(v["distance"])
    return {k: {"tol": quantile(v, q), "median": quantile(v, 0.5), "n_valid_splits": len(v)}
            for k, v in dists.items()}


def verdicts(cmp: dict, tol: dict) -> dict:
    """Add tolerance + status to a compare() result. status: pass | fail | insufficient."""
    out = {}
    for k, v in cmp.items():
        t = tol.get(k, {}).get("tol")
        if not v["enough"] or v["distance"] != v["distance"] or t is None or t != t:
            st = "insufficient"
        else:
            st = "pass" if v["distance"] <= t else "fail"
        out[k] = dict(v, tol=t, status=st)
    return out
