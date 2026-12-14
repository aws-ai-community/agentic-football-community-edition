"""Event table.
Every source is normalised to a `RawMatch` (per-frame primitive values: players, ball, score,
commands). `build_table` then derives label age, ball age, the command windows and the
default-AI mask in one place, so the derivations cannot drift between sources. The built-in
source is a CE run (`run_ce_match`, no commands: pure default AI); other sources can build a
`RawMatch` directly or via `raw_from_json`.
Conventions
  * frame index == state message index, ~50 Hz.
  * player index p = team * 5 + idx (team 0 = META home, idx 0 = GK).
  * pitch frame +/-7 / +/-3.5 (x, y), the same frame the engine uses.
  * `poss` = global player index of the carrier or -1.
  * default-AI mask: label lacks the `Coach` prefix and no command is active for the player
    in [f-3, f+3]. A command is active from its frame until the end of the Coach label span
    that starts within COMMAND_LATENCY frames (else for COMMAND_LATENCY frames).
  * `sliding` (tackle attempt): label TackleBall (any run length), or the
    engine's own slide flag on CE snapshots (CE labels slides PressureBallCarrier, so the
    flag is the only truthful source there).
  * f6 / f11 (kick/pose state fields) are -1 when the source does not have them (CE).
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Optional

from .. import constants as c

HZ = 50
COMMAND_LATENCY = 8          # frames after a command in which its Coach label may start
MASK_MARGIN = 3              # +/- frames around any coach/command activity
LIVE_PHASE = 7
OPEN_PM = 1

PLAYER_COLUMNS = ("frame", "player", "team", "idx", "x", "y", "vx", "vy", "ori", "stamina",
                  "label", "label_age", "f6", "f11", "coach", "cmd_active", "default_ai",
                  "sliding")
BALL_COLUMNS = ("frame", "game_time", "play_mode", "phase", "live", "x", "y", "h", "vx", "vy",
                "vh", "free", "poss", "ball_age", "score_h", "score_a")


@dataclass
class RawFrame:
    gt: float
    pm: int
    phase: int
    score: tuple                     # (home, away)
    ball: tuple                      # (x, y, h, vx, vy, vh)
    free: bool
    poss: int                        # global player index or -1
    # 10 tuples: (x, y, vx, vy, ori, stamina, label, f6, f11, sliding)
    players: list = field(default_factory=list)


@dataclass
class RawMatch:
    name: str
    source: str                      # free-form source tag, e.g. "ce"
    frames: list
    commands: list = field(default_factory=list)       # [(frame, team, idx)]
    formations: tuple = ("", "")


@dataclass
class EventTable:
    meta: dict
    players: dict                    # column -> list, frame-major (index = frame * 10 + player)
    ball: dict                       # column -> list, one per frame
    n_frames: int = 0

    @property
    def columns(self) -> tuple:
        return tuple(self.players), tuple(self.ball)

    def player_col(self, name: str, p: int) -> list:
        """Column `name` for player p across frames."""
        return self.players[name][p::10]


# ---------------------------------------------------------------------------
# Table construction (shared)
# ---------------------------------------------------------------------------

def _nearest_team(players: list, slot: int, bx: float, by: float) -> int:
    best, bt = float("inf"), 0
    for t in (0, 1):
        q = players[t * 5 + slot]
        d = math.hypot(q[0] - bx, q[1] - by)
        if d == d and d < best - 1e-12:
            best, bt = d, t
    return bt


def build_table(raw: RawMatch) -> EventTable:
    n = len(raw.frames)
    P = {k: [] for k in PLAYER_COLUMNS}
    B = {k: [] for k in BALL_COLUMNS}
    label_age = [0] * 10
    prev_label = [None] * 10
    coach = [[False] * n for _ in range(10)]
    labels = [[""] * n for _ in range(10)]
    prev_poss, ball_age = -1, 0
    for f, fr in enumerate(raw.frames):
        for p in range(10):
            lab = fr.players[p][6]
            if lab == prev_label[p]:
                label_age[p] += 1
            else:
                label_age[p], prev_label[p] = 0, lab
            labels[p][f] = lab
            coach[p][f] = lab.startswith("Coach")
            x, y, vx, vy, ori, stam, _, f6, f11, _sl = fr.players[p]
            P["frame"].append(f); P["player"].append(p); P["team"].append(p // 5)
            P["idx"].append(p % 5)
            P["x"].append(x); P["y"].append(y); P["vx"].append(vx); P["vy"].append(vy)
            P["ori"].append(ori); P["stamina"].append(stam); P["label"].append(lab)
            P["label_age"].append(label_age[p]); P["f6"].append(f6); P["f11"].append(f11)
        if fr.poss >= 0 and fr.poss == prev_poss:
            ball_age += 1
        else:
            ball_age = 0 if fr.poss < 0 else 1
        prev_poss = fr.poss
        bx, by, bh, bvx, bvy, bvh = fr.ball
        B["frame"].append(f); B["game_time"].append(fr.gt); B["play_mode"].append(fr.pm)
        B["phase"].append(fr.phase); B["live"].append(fr.phase == LIVE_PHASE and fr.pm == OPEN_PM)
        B["x"].append(bx); B["y"].append(by); B["h"].append(bh)
        B["vx"].append(bvx); B["vy"].append(bvy); B["vh"].append(bvh)
        B["free"].append(fr.free); B["poss"].append(fr.poss); B["ball_age"].append(ball_age)
        B["score_h"].append(fr.score[0]); B["score_a"].append(fr.score[1])

    # command windows
    cmd_active = [[False] * n for _ in range(10)]
    for (cf, team, idx) in raw.commands:
        p = team * 5 + idx
        if not (0 <= p < 10) or n == 0:
            continue
        cf = max(0, min(cf, n - 1))
        start = next((g for g in range(cf, min(cf + COMMAND_LATENCY, n - 1) + 1)
                      if coach[p][g]), None)
        if start is None:
            end = min(cf + COMMAND_LATENCY, n - 1)
        else:
            end = start
            while end + 1 < n and coach[p][end + 1]:
                end += 1
        for g in range(cf, end + 1):
            cmd_active[p][g] = True

    # sliding (label run rule OR source flag) and default-AI mask
    sliding = [[False] * n for _ in range(10)]
    default = [[False] * n for _ in range(10)]
    for p in range(10):
        labs = labels[p]
        for f in range(n):
            if labs[f] == "TackleBall" or raw.frames[f].players[p][9]:
                sliding[p][f] = True
        busy = [1 if (coach[p][f] or cmd_active[p][f]) else 0 for f in range(n)]
        pre = [0]
        for v in busy:
            pre.append(pre[-1] + v)
        for f in range(n):
            lo, hi = max(0, f - MASK_MARGIN), min(n, f + MASK_MARGIN + 1)
            default[p][f] = (pre[hi] - pre[lo]) == 0
    for f in range(n):
        for p in range(10):
            P["coach"].append(coach[p][f]); P["cmd_active"].append(cmd_active[p][f])
            P["default_ai"].append(default[p][f]); P["sliding"].append(sliding[p][f])
    meta = {"name": raw.name, "source": raw.source, "n_frames": n,
            "formations": list(raw.formations), "n_commands": len(raw.commands)}
    return EventTable(meta=meta, players=P, ball=B, n_frames=n)


# ---------------------------------------------------------------------------
# Source: CE run
# ---------------------------------------------------------------------------

def raw_from_ce_snapshots(snaps: list, name: str = "ce", formations: tuple = ("", "")) -> RawMatch:
    frames = []
    for s in snaps:
        b = s["ball"]
        pl = [(p["x"], p["y"], p["vx"], p["vy"], p["orientation"], p["stamina"], p["action"],
               -1, -1, bool(p.get("sliding"))) for p in s["players"]]
        poss = -1 if b["possessor"] is None else int(b["possessor"])
        frames.append(RawFrame(
            gt=s["t"], pm=OPEN_PM if s["playMode"] == "OPEN_PLAY" else 0,
            phase=int(s.get("wire_phase", -1)),
            score=(s["score"]["home"], s["score"]["away"]),
            ball=(b["x"], b["y"], b["h"], b["vx"], b["vy"], b["vh"]),
            free=b["possessor"] is None, poss=poss, players=pl))
    return RawMatch(name=name, source="ce", frames=frames, formations=formations)


def run_ce_match(seed: int, formations: Optional[tuple] = None) -> RawMatch:
    """Deterministic default-AI-only CE match (no agents, no AWS). `seed` -> match_id."""
    from .. import lifecycle, match
    from ..state import MatchState
    forms = c.SUPPORTED_FORMATIONS
    hf, af = formations or (forms[seed % len(forms)], forms[(seed // len(forms) + seed) % len(forms)])
    st = MatchState()
    st.match_id = f"fidelity-ce-{seed}"
    st.home_formation, st.away_formation = hf, af
    lifecycle.run_pre_kickoff(st)

    def decide(state, tick):
        for p in state.players:
            p.move_target = None

    rec = match.run_match(st, decide_fn=decide, collect_snapshots=True)
    return raw_from_ce_snapshots(rec["snapshots"], name=st.match_id, formations=(hf, af))


# ---------------------------------------------------------------------------
# Compact (de)serialisation for checked-in fixtures
# ---------------------------------------------------------------------------

def raw_to_json(raw: RawMatch, nd: int = 4) -> dict:
    def r(v):
        return round(v, nd) if isinstance(v, float) and v == v else (None if v != v else v)
    return {"name": raw.name, "source": raw.source, "formations": list(raw.formations),
            "commands": [list(x) for x in raw.commands],
            "frames": [[r(f.gt), f.pm, f.phase, list(f.score), [r(v) for v in f.ball],
                        int(f.free), f.poss,
                        [[r(v) if isinstance(v, float) else v for v in p] for p in f.players]]
                       for f in raw.frames]}


def raw_from_json(d: dict) -> RawMatch:
    frames = []
    for gt, pm, ph, sc, ball, free, poss, pls in d["frames"]:
        pl = [tuple(float("nan") if v is None else v for v in p) for p in pls]
        pl = [p[:9] + (bool(p[9]),) for p in pl]
        frames.append(RawFrame(gt=gt, pm=pm, phase=ph, score=tuple(sc), ball=tuple(ball),
                               free=bool(free), poss=poss, players=pl))
    return RawMatch(name=d["name"], source=d["source"], frames=frames,
                    commands=[tuple(x) for x in d["commands"]],
                    formations=tuple(d.get("formations", ("", ""))))
