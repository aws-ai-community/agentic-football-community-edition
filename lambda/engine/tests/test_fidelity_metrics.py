"""Validators, tolerances and the k-step metric, exercised on a synthetic CE-generated match."""
import functools
import math

from engine.fidelity import events as E, kstep as K, stats as S, validators as V


@functools.lru_cache(maxsize=1)


def _cached():
    full = E.run_ce_match(0)
    return E.RawMatch("synthetic", "ce", full.frames[:600], [], full.formations)


def _raw():
    return _cached()


def _slice(raw, a, b):
    return E.RawMatch(f"s{a}", "capture", raw.frames[a:b],
                      [(f - a, t, i) for f, t, i in raw.commands if a <= f < b], raw.formations)


def test_stats_primitives():
    assert S.ks_2samp([1, 2, 3], [1, 2, 3]) == (0.0, 1.0)
    d, p = S.ks_2samp(list(range(100)), [x + 50 for x in range(100)])
    assert abs(d - 0.5) < 1e-9 and p < 1e-6
    assert math.isnan(S.ks_2samp([], [1])[0])
    assert S.f1_within([10, 50], [12, 80], 3) == (1, 1, 1)
    assert S.f1_score(1, 1, 1) == 0.5 and S.f1_score(0, 0, 0) == 1.0
    assert abs(S.tv_distance({"a": 1, "b": 1}, {"a": 1}) - 0.5) < 1e-12
    assert S.two_prop_z(5, 100, 5, 100)[1] == 1.0
    assert S.quantile([1, 2, 3, 4], 0.5) == 2.5


def test_packet_is_consistent():
    t = E.build_table(_raw())
    pk = V.extract_packet(t)
    assert pk["live_frames"] == sum(t.ball["live"]) > 0
    assert pk["live_frames"] <= 600
    assert pk["gk_frames"] >= 0 and pk["carrier_frames"] >= 0
    assert pk == V.extract_packet(E.build_table(_raw()))      # deterministic


def test_release_detector_rules():
    def fr(poss, vx):
        f = E.RawFrame(0.0, 1, 7, (0, 0), (0, 0, 0.157, vx, 0.0, 0.0), poss < 0, poss,
                       [(0.0, 0.0, 0, 0, 0, 1, "X", -1, -1, False)] * 10)
        return f
    ok = [fr(2, 0)] * 3 + [fr(-1, 5)] * 10
    assert [r["frame"] for r in V.detect_releases(E.build_table(E.RawMatch("m", "ce", ok)))] == [3]
    slow = [fr(2, 0)] * 3 + [fr(-1, 1)] * 10
    assert V.detect_releases(E.build_table(E.RawMatch("m", "ce", slow))) == []
    reacq = [fr(2, 0)] * 3 + [fr(-1, 5)] * 2 + [fr(4, 0)] * 8
    assert V.detect_releases(E.build_table(E.RawMatch("m", "ce", reacq))) == []


def test_compare_self_is_zero_and_verdicts_use_tolerance():
    raw = _raw()
    pks = [V.extract_packet(E.build_table(_slice(raw, a, a + 125))) for a in (0, 125, 250, 375)]
    m = V.merge_packets(pks)
    cmp = V.compare(m, m)
    assert all(v["distance"] == 0 for v in cmp.values() if v["enough"])
    tol = V.split_half_tolerances(pks, n_splits=10)
    assert tol == V.split_half_tolerances(pks, n_splits=10)            # deterministic
    assert all(v["tol"] >= 0 for v in tol.values())
    ver = V.verdicts(cmp, tol)
    assert all(v["status"] in ("pass", "insufficient") for v in ver.values())
    assert V.merge_packets(pks)["slides"] == sum(p["slides"] for p in pks)


def test_kstep_on_fixture():
    raw = _raw()
    t = E.build_table(raw)
    sd = K.seeds(t)
    assert sd and all(b - a_ == K.SEED_STRIDE for a_, b in zip(sd, sd[1:]))
    res = K.summarize_kstep(K.run_kstep(raw, t))
    a5, a25 = res[5]["ALL"], res[25]["ALL"]
    assert a5["n"] > 0 and a25["n"] > 0
    # seeding CE with its own state must stay near the seeded positions
    assert a5["pos_err_mean"] < 0.5 and a25["pos_err_mean"] < 1.0
    assert 0.0 <= a5["label_match"] <= 1.0
    merged = K.merge_kstep([K.run_kstep(raw, t), K.run_kstep(raw, t)])
    assert merged[5]["ALL"]["n"] == 2 * a5["n"]


def test_to_replay_capture_carrier_roundtrip():
    raw = _raw()
    cap = K.to_replay_capture(raw)
    for f, rf in zip(raw.frames, cap.frames):
        assert rf.carrier == f.poss
        assert (rf.bx, rf.by) == (f.ball[0], f.ball[1])
