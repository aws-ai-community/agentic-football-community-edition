"""Task 3.8 tests — tick loop wired to invoke_players: 10 concurrent calls,
5s timeout, malformed/empty->hold last command, raw replies recorded, per-team
command tallies. Integration: a slow/broken agent doesn't abort the match.
Run: python3 engine/tests/test_tick.py
"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from engine import tick as T  # noqa: E402
from engine import match as M  # noqa: E402
from engine import lifecycle as L  # noqa: E402
from engine import constants as c  # noqa: E402
from engine import formations as F  # noqa: E402
from engine.state import MatchState  # noqa: E402


def _match():
    s = MatchState()
    s.home_formation = "1-2-1"
    s.away_formation = "1-2-1"
    s.players = F.place_all("1-2-1", "1-2-1")
    return s


def _arns():
    # map every (team, idx) to a placeholder ARN
    return {(t, i): f"arn:stub:{t}:{i}" for t in (0, 1) for i in range(5)}


def _move_reply(pid, x=1.0, y=0.0):
    return json.dumps([{"commandType": "MOVE_TO", "playerId": pid,
                        "parameters": {"target_x": x, "target_y": y}, "duration": 0}])


# --- single tick ----------------------------------------------------------
def test_tick_applies_valid_commands_and_tallies():
    s = _match()
    def invoke(arn, payload, session):
        pid = payload["myPlayers"][0]
        return _move_reply(pid, x=2.0), {}
    ctx = T.TickContext()
    diag = T.run_tick(s, ctx, _arns(), invoke_fn=invoke)
    assert diag["invoked"] == 10
    assert diag["held"] == 0
    # every player got a MOVE_TO -> tallies 5 each side
    assert ctx.tallies[0]["MOVE_TO"] == 5
    assert ctx.tallies[1]["MOVE_TO"] == 5
    # movement intent applied
    assert s.player(0, 3).move_target == (2.0, 0.0)


def test_empty_reply_is_held_but_duration_gives_no_extension():
    s = _match()
    def maintained(arn, payload, session):
        pid = payload["myPlayers"][0]
        return json.dumps([{"commandType": "MOVE_TO", "playerId": pid,
                            "parameters": {"target_x": 4.0, "target_y": 0.0},
                            "duration": 3}]), {}
    ctx = T.TickContext()
    T.run_tick(s, ctx, _arns(), invoke_fn=maintained)
    assert s.player(0, 2).move_target == (4.0, 0.0)
    def empty(arn, payload, session):
        return "", {}
    diag = T.run_tick(s, ctx, _arns(), invoke_fn=empty)
    assert diag["held"] == 10
    assert s.player(0, 2).move_target is None


def test_slide_tackle_and_set_stance_tallied_without_error_or_effect():
    s = _match()
    def invoke(arn, payload, session):
        pid = payload["myPlayers"][0]
        ct = "SLIDE_TACKLE" if pid % 2 else "SET_STANCE"
        return json.dumps([{"commandType": ct, "playerId": pid,
                            "parameters": {"stance": 2}, "duration": 0}]), {}
    ctx = T.TickContext()
    diag = T.run_tick(s, ctx, _arns(), invoke_fn=invoke)
    assert diag["errors"] == 0
    assert ctx.tallies[0]["SLIDE_TACKLE"] == 2 and ctx.tallies[0]["SET_STANCE"] == 3
    assert all(p.stance == "Balanced" and p.move_target is None for p in s.players)


def test_malformed_reply_holds():
    s = _match()
    def junk(arn, payload, session):
        return "not json at all {{{", {}
    ctx = T.TickContext()
    diag = T.run_tick(s, ctx, _arns(), invoke_fn=junk)
    assert diag["held"] == 10               # unparseable -> hold
    assert all(not ctx.tallies[t] for t in (0, 1))  # nothing applied/tallied


def test_raw_replies_recorded():
    s = _match()
    def invoke(arn, payload, session):
        return _move_reply(payload["myPlayers"][0]), {}
    ctx = T.TickContext()
    T.run_tick(s, ctx, _arns(), invoke_fn=invoke)
    assert len(ctx.raw_replies) == 1
    entry = ctx.raw_replies[0]
    assert len(entry["players"]) == 10
    assert all("text" in pr and "outcome" in pr for pr in entry["players"])


# --- resilience: slow + broken agents -------------------------------------
def test_slow_agent_times_out_but_others_ok():
    s = _match()
    def invoke(arn, payload, session):
        pid = payload["myPlayers"][0]
        team = payload["teamId"]
        if team == 1 and pid == 4:
            time.sleep(0.5)                 # slower than the tick timeout below
        return _move_reply(pid), {}
    ctx = T.TickContext()
    diag = T.run_tick(s, ctx, _arns(), invoke_fn=invoke, timeout=0.1)
    assert diag["timeouts"] >= 1
    assert diag["invoked"] == 10            # all accounted for, no abort


def test_broken_agent_errors_but_no_crash():
    s = _match()
    def invoke(arn, payload, session):
        pid = payload["myPlayers"][0]
        if pid == 0:
            raise RuntimeError("agent blew up")
        return _move_reply(pid), {}
    ctx = T.TickContext()
    diag = T.run_tick(s, ctx, _arns(), invoke_fn=invoke)
    assert diag["errors"] >= 2              # both GKs error
    assert diag["invoked"] == 10


def test_unmapped_player_holds():
    s = _match()
    arns = _arns()
    del arns[(0, 0)]                        # HOME GK has no agent
    def invoke(arn, payload, session):
        return _move_reply(payload["myPlayers"][0]), {}
    ctx = T.TickContext()
    diag = T.run_tick(s, ctx, arns, invoke_fn=invoke)
    assert diag["invoked"] == 9             # only 9 mapped


# --- full-match integration -----------------------------------------------
def test_full_match_with_stub_agents_completes():
    s = _match()
    L.run_pre_kickoff(s)
    calls_made = {"n": 0}
    def invoke(arn, payload, session):
        calls_made["n"] += 1
        pid = payload["myPlayers"][0]
        # broken GK + slow AWAY fwd + everyone else presses/moves
        if pid == 0:
            raise RuntimeError("boom")
        return json.dumps([{"commandType": "PRESS_BALL", "playerId": pid,
                            "parameters": {"intensity": 0.6}, "duration": 0}]), {}
    decide, ctx = T.make_decide_fn(_arns(), invoke_fn=invoke, timeout=1.0)
    rec = M.run_match(s, decide_fn=decide, collect_snapshots=False)
    rec["command_tallies"] = ctx.tallies
    assert rec["status"] == "completed"     # broken/slow agents didn't abort
    assert calls_made["n"] > 0
    # PRESS_BALL tallied for the 8 non-GK players over many ticks
    assert rec["command_tallies"][0].get("PRESS_BALL", 0) > 0
    assert rec["command_tallies"][1].get("PRESS_BALL", 0) > 0
    assert ctx.errors > 0                   # the GK errors were recorded


def test_tallies_match_issued_commands():
    s = _match()
    def invoke(arn, payload, session):
        pid = payload["myPlayers"][0]
        team = payload["teamId"]
        # HOME shoots, AWAY passes (one-shot each)
        if team == 0:
            return json.dumps([{"commandType": "SHOOT", "playerId": pid,
                                "parameters": {"aim_location": "CENTER", "power": 0.5},
                                "duration": 0}]), {}
        return json.dumps([{"commandType": "MARK", "playerId": pid,
                            "parameters": {"target_player_id": 1, "tightness": "TIGHT"},
                            "duration": 0}]), {}
    ctx = T.TickContext()
    T.run_tick(s, ctx, _arns(), invoke_fn=invoke)
    assert ctx.tallies[0].get("SHOOT", 0) == 5
    assert ctx.tallies[1].get("MARK", 0) == 5


def test_noop_command_reverts_to_autonomous_behavior():
    """Regression: a stale positional command must NOT persist and block Layer 2.

    Tick 1: MOVE_TO sets a movement target. Tick 2: SHOOT with no ball is a
    no-op — it must CLEAR the stale target so the deterministic Layer-2 AI drives
    the player again (the command is a momentary override,
    re-evaluated each 2s tick). Before the fix the MOVE_TO target persisted and
    the player walked to it forever."""
    s = _match()
    p2 = s.player(0, 2)
    # tick 1: MOVE_TO (3.0, 0.0)
    def move(arn, payload, session):
        pid = payload["myPlayers"][0]
        return json.dumps([{"commandType": "MOVE_TO", "playerId": pid,
                            "parameters": {"target_x": 3.0, "target_y": 0.0},
                            "duration": 0}]), {}
    T.run_tick(s, ctx := T.TickContext(), _arns(), invoke_fn=move)
    assert p2.move_target == (3.0, 0.0)          # positional command set intent
    # tick 2: SHOOT (player 2 has no ball -> no-op). Stale target must be gone.
    def shoot(arn, payload, session):
        pid = payload["myPlayers"][0]
        return json.dumps([{"commandType": "SHOOT", "playerId": pid,
                            "parameters": {"aim_location": "CENTER", "power": 0.8},
                            "duration": 0}]), {}
    T.run_tick(s, ctx, _arns(), invoke_fn=shoot)
    assert p2.move_target is None                # reverted — Layer 2 now drives
    assert p2.follow_target is None


def _fast_ctx(tick_s=0.2, margin=0.02):
    ctx = T.TickContext()
    ctx.tick_s = tick_s
    ctx.landing_margin_s = margin
    return ctx
def _slow_gk_invoke(delay, calls):
    """Home GK (team 0, idx 0) takes `delay` s; everyone else answers at once."""
    def invoke(arn, payload, session):
        pid = payload["myPlayers"][0]
        team = payload["teamId"]
        calls.append((team, pid, time.monotonic()))
        if team == 0 and pid == 0:
            time.sleep(delay)
        return _move_reply(pid, x=float(len(calls))), {}
    return invoke
def test_next_tick_after_follows_busy_rule():
    ctx = T.TickContext()
    assert ctx.next_tick_after(10, 0.1) == 11
    assert ctx.next_tick_after(10, 1.85) == 11
    assert ctx.next_tick_after(10, 2.2) == 12
    assert ctx.next_tick_after(10, 3.85) == 12
    assert ctx.next_tick_after(10, 4.5) == 13
    assert ctx.next_tick_after(10, 9.9) == 15
def test_busy_agent_skips_ticks_and_others_are_not_delayed():
    s = _match()
    ctx = _fast_ctx()
    calls = []
    invoke = _slow_gk_invoke(0.3, calls)
    t0 = time.monotonic()
    d1 = T.run_tick(s, ctx, _arns(), invoke_fn=invoke, timeout=0.18)
    waited = time.monotonic() - t0
    assert waited < 0.28                     # tick waited its window, not the 0.3 s reply
    assert d1["invoked"] == 10 and d1["timeouts"] == 1
    assert s.player(1, 2).move_target is not None    # others applied at once
    # tick 2: GK still outstanding -> busy, skipped; the other nine are called again
    d2 = T.run_tick(s, ctx, _arns(), invoke_fn=invoke, timeout=0.18)
    assert d2["invoked"] == 9 and d2["busy"] == 1
    gk_calls = [x for x in calls if x[0] == 0 and x[1] == 0]
    assert len(gk_calls) == 1                # not re-invoked while busy
    assert ctx.busy_skips == 1
def test_late_reply_is_still_applied_and_agent_returns_on_grid():
    s = _match()
    ctx = _fast_ctx()
    calls = []
    invoke = _slow_gk_invoke(0.3, calls)
    T.run_tick(s, ctx, _arns(), invoke_fn=invoke, timeout=0.18)      # grid 0: GK in flight
    time.sleep(0.2)                                                  # its reply lands
    d2 = T.run_tick(s, ctx, _arns(), invoke_fn=invoke, timeout=0.18) # grid 1
    assert d2["late_applied"] == 1
    assert s.player(0, 0).move_target is not None   # ... and drives the GK now
    assert ctx.ready_at[(0, 0)] == 2
    assert d2["busy"] == 1                    # GK was not re-called on grid 1
    d3 = T.run_tick(s, ctx, _arns(), invoke_fn=invoke, timeout=0.18) # grid 2
    assert d3["busy"] == 0 and d3["invoked"] == 10
def test_fast_reply_keeps_every_tick():
    s = _match()
    ctx = _fast_ctx()
    calls = []
    invoke = _slow_gk_invoke(0.0, calls)
    for _ in range(4):
        d = T.run_tick(s, ctx, _arns(), invoke_fn=invoke, timeout=0.18)
        assert d["invoked"] == 10 and d["busy"] == 0
    assert len(calls) == 40
def test_busy_agent_falls_back_to_default_ai_only_for_that_player():
    s = _match()
    ctx = _fast_ctx()
    invoke = _slow_gk_invoke(0.5, [])
    T.run_tick(s, ctx, _arns(), invoke_fn=invoke, timeout=0.1)
    gk = s.player(0, 0)
    assert gk.move_target is None             # no fresh command: default AI drives it
    assert s.player(0, 3).move_target is not None   # teammate's command applied
def test_abandon_after_reply_cap():
    s = _match()
    ctx = _fast_ctx()
    ctx.reply_cap_s = 0.05
    invoke = _slow_gk_invoke(0.4, [])
    T.run_tick(s, ctx, _arns(), invoke_fn=invoke, timeout=0.1)
    time.sleep(0.08)
    d = T.run_tick(s, ctx, _arns(), invoke_fn=invoke, timeout=0.1)
    assert (0, 0) not in ctx.outstanding or ctx.outstanding[(0, 0)].launch_index == 1
    assert ctx.timeouts >= 2                  # window timeout + cap abandonment
def test_live_timeout_is_the_cutoff():
    assert c.LIVE_DECISION_TIMEOUT_S == 1.9
    assert c.LANDING_MARGIN_S == 0.1 and c.DECISION_TICK_S - c.LANDING_MARGIN_S == c.LIVE_DECISION_TIMEOUT_S
# --- pre-kickoff session warm-up ------------------------------------------
def test_session_id_for_matches_per_tick_id():
    """The warm-up must hit the exact session id a player's ticks use, else
    the match's first tick is still cold. session_id_for mirrors _calls_for_tick."""
    s = _match()
    calls = T._calls_for_tick(s, _arns(), "m-abc12345")
    for call in calls:
        expected = T.session_id_for("m-abc12345", call["team_id"], call["player_id"])
        assert call["session_id"] == expected


def test_prewarm_invokes_every_mapped_player_once():
    s = _match()
    seen = []
    def invoke(arn, payload, session):
        seen.append(session)
        return _move_reply(payload["myPlayers"][0]), {}
    ok = T.prewarm_sessions(s, _arns(), "m-abc12345", invoke_fn=invoke, timeout=1.0)
    assert ok == 10                                   # all 10 warmed
    assert len(seen) == 10
    expected = {T.session_id_for("m-abc12345", t, i) for t in (0, 1) for i in range(5)}
    assert set(seen) == expected


def test_prewarm_is_best_effort_on_failure():
    s = _match()
    def boom(arn, payload, session):
        raise RuntimeError("cold runtime")
    # must not raise; returns 0 warmed
    assert T.prewarm_sessions(s, _arns(), "m-x", invoke_fn=boom, timeout=0.5) == 0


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
def _shoot_reply_no_id():
    return json.dumps({"commandType": "SHOOT", "parameters": {"aim_location": "CENTER", "power": 0.8},
                       "duration": 0})
def test_playerid_less_reply_is_applied():
    s = _match()
    ctx = T.TickContext()
    def invoke(arn, payload, session):
        return _shoot_reply_no_id(), {}
    diag = T.run_tick(s, ctx, _arns(), invoke_fn=invoke)
    assert diag["held"] == 0
    assert ctx.tallies[0]["SHOOT"] == 5 and ctx.tallies[1]["SHOOT"] == 5
    assert all(pr["n_commands"] == 1 for pr in ctx.raw_replies[0]["players"])
def test_zero_command_warning(caplog):
    import logging
    s = _match()
    ctx = T.TickContext()
    def invoke(arn, payload, session):
        pid = payload["myPlayers"][0]
        if payload["teamId"] == 0:   # home: valid text, but a shape that parses to nothing
            return json.dumps({"action": "shoot"}), {}
        return _move_reply(pid), {}
    with caplog.at_level(logging.WARNING, logger=T.log.name):
        T.run_tick(s, ctx, _arns(), invoke_fn=invoke)
        T.run_tick(s, ctx, _arns(), invoke_fn=invoke)
        T.run_tick(s, ctx, _arns(), invoke_fn=invoke)
    msgs = [r.getMessage() for r in caplog.records]
    assert len([m for m in msgs if m.startswith("team 0:")]) == 1
    assert not [m for m in msgs if m.startswith("team 1:")]
    assert ctx.zero_cmd_replies[0] >= 10 and ctx.zero_cmd_replies[1] == 0
