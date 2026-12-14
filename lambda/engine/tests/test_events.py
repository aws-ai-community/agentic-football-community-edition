"""Event table: derivations and schema."""
from engine.fidelity import events as E


def _frame(gt=1.0, labels=None, poss=-1, phase=7, pm=1, x0=0.0):
    labels = labels or {}
    pl = [(x0 + p * 0.1, 0.0, 0.0, 0.0, 0.0, 1.0, labels.get(p, "ChaseBall"), -1, -1, False)
          for p in range(10)]
    return E.RawFrame(gt=gt, pm=pm, phase=phase, score=(0, 0),
                      ball=(0.0, 0.0, 0.157, 0.0, 0.0, 0.0), free=poss < 0, poss=poss, players=pl)


def test_ce_table_schema_and_sizes():
    t = E.build_table(E.run_ce_match(0))
    assert tuple(t.players) == E.PLAYER_COLUMNS and tuple(t.ball) == E.BALL_COLUMNS
    assert all(len(v) == 10 * t.n_frames for v in t.players.values())
    assert all(len(v) == t.n_frames for v in t.ball.values())
    assert t.meta["source"] == "ce"
    assert sum(t.ball["live"]) > 3000      # a whole match at 50 Hz (dead-ball frames excluded)


def test_json_roundtrip():
    raw = E.run_ce_match(1)
    raw.frames = raw.frames[:50]
    back = E.raw_from_json(E.raw_to_json(raw))
    assert E.build_table(back).columns == E.build_table(raw).columns
    assert back.formations == raw.formations and len(back.frames) == 50


def test_default_ai_mask_margin_and_commands():
    n = 60
    frames = []
    for f in range(n):
        lab = {0: "CoachMoveTo"} if 10 <= f <= 12 else {}
        frames.append(_frame(gt=f / 50, labels=lab))
    # command for player 1 (team 0 idx 1) at frame 30 that never produces a Coach label
    t = E.build_table(E.RawMatch("m", "capture", frames, commands=[(30, 0, 1)]))
    d0 = t.player_col("default_ai", 0)
    assert [f for f in range(n) if not d0[f]] == list(range(7, 16))      # span +/-3
    d1 = t.player_col("default_ai", 1)
    busy = [f for f in range(n) if not d1[f]]
    assert busy == list(range(27, 30 + E.COMMAND_LATENCY + 1 + 3))
    assert all(t.player_col("cmd_active", 1)[f] for f in range(30, 39))
    assert not any(t.player_col("coach", 1))


def test_command_window_follows_coach_label_span():
    frames = [_frame(gt=f / 50, labels={2: "CoachPressBall"} if 33 <= f <= 55 else {})
              for f in range(80)]
    t = E.build_table(E.RawMatch("m", "capture", frames, commands=[(30, 0, 2)]))
    ca = t.player_col("cmd_active", 2)
    assert [f for f in range(80) if ca[f]] == list(range(30, 56))


def test_label_age_and_ball_age():
    frames = [_frame(poss=3 if 2 <= f <= 6 else -1, labels={3: "A" if f < 4 else "B"})
              for f in range(10)]
    t = E.build_table(E.RawMatch("m", "capture", frames))
    assert t.player_col("label_age", 3) == [0, 1, 2, 3, 0, 1, 2, 3, 4, 5]
    assert t.ball["ball_age"] == [0, 0, 1, 2, 3, 4, 5, 0, 0, 0]


def test_sliding_from_tackleball_label_or_flag():
    frames = [_frame(labels={4: "TackleBall"} if f in (3, 4) else {}) for f in range(8)]
    pl = list(frames[6].players)
    pl[5] = pl[5][:9] + (True,)
    frames[6].players = pl
    t = E.build_table(E.RawMatch("m", "ce", frames))
    assert [f for f in range(8) if t.player_col("sliding", 4)[f]] == [3, 4]
    assert [f for f in range(8) if t.player_col("sliding", 5)[f]] == [6]
