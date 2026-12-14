"""k-step-ahead replay metric.

Seed CE with the reference state at frame t (engine.replay.seed_state), run the CE default AI
only (no commands) for k = 5/25/50/100 frames, and compare with what the reference run did
over the same frames, per behaviour (the reference label at t), and only for players that were
default-AI (event-table mask, which has a +/-3 frame margin) for the whole window [t, t+k].

Per behaviour and k: position error at t+k (and the freeze baseline = reference position at t),
label match over the window, label-change (transition) event F1 within +/-3 frames, and
release (kick/pass/shot) event F1 within +/-3 frames for the releasing player.
Seeds are every SEED_STRIDE frames where the reference window [t, t+max k] is live open play.
"""
from __future__ import annotations

import math
from types import SimpleNamespace

from .. import replay as R
from . import events as E
from . import validators as V
from .stats import f1_within, f1_score, mean, quantile

KS = (5, 25, 50, 100)
SEED_STRIDE = 100
EVENT_TOL = 3


def to_replay_capture(raw: E.RawMatch) -> R.Capture:
    fr = []
    for i, f in enumerate(raw.frames):
        owner = f.poss // 5 if f.poss >= 0 else -1
        slot = f.poss % 5 if f.poss >= 0 else -1
        pl = [(q[0], q[1], q[2], q[3], q[4], q[6], q[5]) for q in f.players]
        fr.append(R.Frame(tick=i, gt=f.gt, pm=f.pm, phase=f.phase, score=f.score,
                          bx=f.ball[0], by=f.ball[1], bh=f.ball[2], bvx=f.ball[3],
                          bvy=f.ball[4], bvh=f.ball[5], free=f.free, poss=slot, owner=owner,
                          players=pl))
    meta = ["", "", raw.formations[0], raw.formations[1]]
    return R.Capture(name=raw.name, meta=meta, frames=fr, commands=[])


def _new_cell() -> dict:
    return {"n": 0, "err": [], "freeze": [], "lab": [0, 0], "tr": [0, 0, 0], "rel": [0, 0, 0]}


def _bkey(p: int, label: str) -> str:
    return ("GK/" if p % 5 == 0 else "") + label


def seeds(t: E.EventTable, stride: int = SEED_STRIDE, kmax: int = max(KS)) -> list:
    live = t.ball["live"]
    n = t.n_frames
    out, f = [], 0
    while f + kmax < n:
        if all(live[f:f + kmax + 1]):
            out.append(f)
            f += stride
        else:
            f += 1
    return out


def _release_events(ball: dict, n: int) -> list:
    """Releases in a window using the same detector as the validators."""
    tab = SimpleNamespace(ball=ball, n_frames=n)
    return V.detect_releases(tab)


def run_kstep(raw: E.RawMatch, table: E.EventTable = None, stride: int = SEED_STRIDE) -> dict:
    t = table or E.build_table(raw)
    cap = to_replay_capture(raw)
    kmax = max(KS)
    da = [t.player_col("default_ai", p) for p in range(10)]
    lab = [t.player_col("label", p) for p in range(10)]
    out = {k: {} for k in KS}
    real_rel_all = V.detect_releases(t)
    for s in seeds(t, stride):
        st = R.seed_state(cap, s)
        clab = [[] for _ in range(10)]
        cpos = []
        cball = {"poss": [], "live": [], "vx": [], "vy": [], "ball_age": []}
        age, prev = 0, -1
        for _ in range(kmax):
            R.ce_step(st)
            for p, q in enumerate(st.players):
                clab[p].append(q.last_action)
            cpos.append([(q.x, q.y) for q in st.players])
            cp = -1 if st.ball.possessor is None else int(st.ball.possessor)
            age = age + 1 if cp >= 0 and cp == prev else (1 if cp >= 0 else 0)
            prev = cp
            cball["poss"].append(cp); cball["live"].append(True)
            cball["vx"].append(st.ball.vx); cball["vy"].append(st.ball.vy)
            cball["ball_age"].append(age)
        # CE releases within the window (frame offset k = index + 1)
        ce_rel = _release_events(cball, kmax)
        for k in KS:
            for p in range(10):
                if not all(da[p][s + j] for j in range(0, k + 1)):
                    continue
                key = _bkey(p, lab[p][s])
                for cell in (out[k].setdefault(key, _new_cell()),
                             out[k].setdefault("ALL", _new_cell())):
                    rx, ry = t.players["x"][(s + k) * 10 + p], t.players["y"][(s + k) * 10 + p]
                    cx, cy = cpos[k - 1][p]
                    cell["n"] += 1
                    cell["err"].append(math.hypot(rx - cx, ry - cy))
                    cell["freeze"].append(math.hypot(rx - t.players["x"][s * 10 + p],
                                                     ry - t.players["y"][s * 10 + p]))
                    cell["lab"][0] += sum(1 for j in range(1, k + 1)
                                          if clab[p][j - 1] == lab[p][s + j])
                    cell["lab"][1] += k
                    # transitions from offset 2: CE has no label before its first step
                    rt = [j for j in range(2, k + 1) if lab[p][s + j] != lab[p][s + j - 1]]
                    ct = [j for j in range(2, k + 1) if clab[p][j - 1] != clab[p][j - 2]]
                    tp, fp, fn = f1_within(rt, ct, EVENT_TOL)
                    cell["tr"][0] += tp; cell["tr"][1] += fp; cell["tr"][2] += fn
                    rr = [r["frame"] - s for r in real_rel_all
                          if r["p"] == p and s < r["frame"] <= s + k]
                    cr = [r["frame"] + 1 for r in ce_rel if r["p"] == p and r["frame"] + 1 <= k]
                    tp, fp, fn = f1_within(rr, cr, EVENT_TOL)
                    cell["rel"][0] += tp; cell["rel"][1] += fp; cell["rel"][2] += fn
    return out


def merge_kstep(parts: list) -> dict:
    out = {k: {} for k in KS}
    for part in parts:
        for k in KS:
            for key, c in part.get(k, part.get(str(k), {})).items():
                o = out[k].setdefault(key, _new_cell())
                o["n"] += c["n"]
                o["err"].extend(c["err"]); o["freeze"].extend(c["freeze"])
                for i in range(2):
                    o["lab"][i] += c["lab"][i]
                for i in range(3):
                    o["tr"][i] += c["tr"][i]; o["rel"][i] += c["rel"][i]
    return out


def summarize_kstep(m: dict) -> dict:
    """{k: {behaviour: {n, pos_err_mean, pos_err_median, freeze_err_mean, label_match,
    transition_f1, release_f1, release_events}}}"""
    out = {}
    for k in KS:
        out[k] = {}
        for key, c in m.get(k, {}).items():
            out[k][key] = {
                "n": c["n"],
                "pos_err_mean": mean(c["err"]), "pos_err_median": quantile(c["err"], .5),
                "freeze_err_mean": mean(c["freeze"]),
                "label_match": c["lab"][0] / c["lab"][1] if c["lab"][1] else float("nan"),
                "transition_f1": f1_score(*c["tr"]) if sum(c["tr"]) else float("nan"),
                "release_f1": f1_score(*c["rel"]) if sum(c["rel"]) else float("nan"),
                "release_events": c["rel"][0] + c["rel"][2]}
    return out
