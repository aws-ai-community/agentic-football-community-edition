"""Hub auto-shutdown: idle/startup timeouts (fake clock) + conditional endpoint delete."""
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from hub import server as S  # noqa: E402
from hub.lifecycle import HubLifecycle  # noqa: E402


class Clock:
    def __init__(self): self.t = 1000.0
    def __call__(self): return self.t


def _lc(idle=300, startup=600, grace=600, life=3600, match=1200):
    c = Clock()
    return c, HubLifecycle(idle, startup, grace_s=grace, max_life_s=life,
                           max_match_s=match, clock=c)


def test_startup_timeout_when_no_join():
    c, lc = _lc()
    c.t += 599
    assert lc.exit_reason() is None
    c.t += 1
    assert lc.exit_reason() == "startup"


def test_no_exit_while_match_runs():
    c, lc = _lc()
    lc.match_started("m1")
    c.t += 1000
    assert lc.exit_reason() is None


def test_exit_after_grace_when_match_finished_without_viewer():
    c, lc = _lc()
    lc.match_started("m1")
    c.t += 120
    lc.match_finished("m1")
    c.t += 599
    assert lc.exit_reason() is None
    c.t += 1
    assert lc.exit_reason() == "post_match_grace"


def test_open_viewer_on_finished_match_does_not_block_exit():
    c, lc = _lc()
    lc.match_started("m1"); lc.viewer_connected(in_play=True)
    c.t += 120
    lc.match_finished("m1")
    c.t += 300
    lc.viewer_connected(in_play=False)      # reconnecting viewer, finished match
    c.t += 300
    assert lc.exit_reason() == "post_match_grace"   # the open tab no longer holds it


def test_new_in_play_join_resets_grace():
    c, lc = _lc()
    lc.match_started("m1"); lc.match_finished("m1")
    c.t += 500
    lc.match_started("m2")                  # new match in play
    c.t += 100
    lc.match_finished("m2")
    c.t += 599
    assert lc.exit_reason() is None
    c.t += 1
    assert lc.exit_reason() == "post_match_grace"


def test_join_of_in_play_match_resets_grace_join_of_finished_does_not():
    c, lc = _lc()
    lc.match_started("m1"); lc.match_finished("m1")
    c.t += 400
    lc.viewer_connected(in_play=False)
    c.t += 200
    assert lc.exit_reason() == "post_match_grace"
    c2, lc2 = _lc()
    lc2.match_started("m1"); lc2.match_finished("m1")
    c2.t += 400
    lc2.viewer_connected(in_play=True)
    c2.t += 200
    assert lc2.exit_reason() is None


def test_viewer_drop_mid_match_does_not_exit():
    c, lc = _lc()
    lc.match_started("m1")
    lc.viewer_connected()
    c.t += 50
    lc.viewer_disconnected()
    c.t += 1000
    assert lc.exit_reason() is None
    assert lc.snapshot()["in_play"] == 1


def test_lifetime_cap_drains_but_never_ends_a_match_in_play():
    c, lc = _lc(life=3600, match=1200)
    c.t += 3000
    lc.match_started("m1")                  # started shortly before the cap
    c.t += 700                              # now past the cap, match 700s old
    assert lc.draining() is True
    assert lc.exit_reason() is None         # match in play keeps running
    lc.match_finished("m1")
    assert lc.exit_reason() == "max_lifetime"   # exits at once, no grace wait


def test_idle_hub_at_lifetime_cap_exits_without_grace():
    c, lc = _lc(life=3600, startup=10_000)
    c.t += 3599
    assert lc.draining() is False
    assert lc.exit_reason() is None
    c.t += 1
    assert lc.exit_reason() == "max_lifetime"


def test_stuck_match_beyond_max_duration_is_ended():
    c, lc = _lc(match=1200)
    lc.match_started("m1")
    c.t += 1199
    assert lc.exit_reason() is None
    c.t += 1
    assert lc.exit_reason() == "stuck_match"


def test_second_match_keeps_hub_alive():
    c, lc = _lc()
    lc.match_started("m1"); lc.match_finished("m1")
    c.t += 200
    lc.match_started("m2")
    c.t += 1000
    assert lc.exit_reason() is None


def test_registry_refuses_new_matches_when_draining_but_keeps_existing(monkeypatch):
    import threading
    c, lc = _lc(life=100)
    reg = S.MatchRegistry(object(), object(), lc)
    done = threading.Event()
    reg._matches["running"] = {"source": None, "home": {}, "away": {}, "done": done, "viewers": 0}
    c.t += 100
    assert lc.draining()
    assert reg.ensure_match("brand-new") is None        # refused: launcher starts a fresh hub
    assert reg.ensure_match("running") is reg._matches["running"]   # still served
    assert reg.in_play("running") is True


def test_heartbeat_writes_status_row_and_refreshes_route():
    S.HUB_ENDPOINTS_TABLE = "af-hub-endpoints"
    puts, upds = [], []
    class _T:
        def put_item(self, Item): puts.append(Item)
        def update_item(self, **kw): upds.append(kw)
    class _D:
        def Table(self, _n): return _T()
    st = {"in_play": 1, "oldest_in_play_s": 30, "idle_for_s": 0, "draining": False}
    assert S.heartbeat_endpoint(_D(), "__active_hub__", "arn:t/1", st, now=1000, started_at=900)
    row = puts[0]
    assert row["match_id"] == "task:arn:t/1" and row["in_play"] == 1
    assert row["oldest_in_play_since"] == 970 and row["last_activity_at"] == 1000
    assert upds[0]["ConditionExpression"] == "task_id = :me"
    upds.clear()
    st["draining"] = True
    S.heartbeat_endpoint(_D(), "__active_hub__", "arn:t/1", st, now=1000)
    assert upds == []                                   # draining: route not refreshed


def test_close_sockets_uses_normal_close():
    import asyncio
    codes = []
    class _W:
        async def close(self, code=1005, reason=""): codes.append(code)
    assert asyncio.run(S.close_sockets({_W(), _W()})) == 2
    assert codes == [1000, 1000]


class _CondFail(Exception):
    response = {"Error": {"Code": "ConditionalCheckFailedException"}}


def _ddb(table, raises=None):
    class _T:
        def delete_item(self, **kw):
            table.append(kw)
            if raises:
                raise raises
    class _D:
        def Table(self, name):
            assert name == "af-hub-endpoints"
            return _T()
    return _D()


def test_deregister_uses_conditional_delete_on_this_task():
    S.HUB_ENDPOINTS_TABLE = "af-hub-endpoints"
    calls = []
    assert S.deregister_endpoint(_ddb(calls), "__active_hub__", "arn:task/1") is True
    kw = calls[0]
    assert kw["Key"] == {"match_id": "__active_hub__"}
    assert kw["ConditionExpression"] == "task_id = :me"
    assert kw["ExpressionAttributeValues"] == {":me": "arn:task/1"}


def test_deregister_leaves_newer_hub_row():
    S.HUB_ENDPOINTS_TABLE = "af-hub-endpoints"
    assert S.deregister_endpoint(_ddb([], _CondFail()), "__active_hub__", "arn:task/old") is False


def test_deregister_swallows_other_errors_and_noops_without_task_id():
    S.HUB_ENDPOINTS_TABLE = "af-hub-endpoints"
    assert S.deregister_endpoint(_ddb([], RuntimeError("boom")), "__active_hub__", "t") is False
    calls = []
    assert S.deregister_endpoint(_ddb(calls), "__active_hub__", None) is False
    assert calls == []


def test_register_endpoint_records_task_id():
    S.HUB_ENDPOINTS_TABLE = "af-hub-endpoints"
    puts = []
    class _T:
        def put_item(self, Item): puts.append(Item)
    class _D:
        def Table(self, _n): return _T()
    S.register_endpoint(_D(), "__active_hub__", "1.2.3.4", 8765, now=1, task_id="arn:task/1")
    assert puts[0]["task_id"] == "arn:task/1"


def test_resolve_task_id_from_metadata_and_fallback(monkeypatch):
    import json
    class _R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps({"TaskARN": "arn:aws:ecs:x:task/abc"}).encode()
    monkeypatch.setenv("ECS_CONTAINER_METADATA_URI_V4", "http://md")
    assert S.resolve_task_id(fetch=lambda u, timeout=2: _R()) == "arn:aws:ecs:x:task/abc"
    monkeypatch.delenv("ECS_CONTAINER_METADATA_URI_V4", raising=False)
    monkeypatch.delenv("ECS_CONTAINER_METADATA_URI", raising=False)
    assert S.resolve_task_id().startswith("local-")


def test_fail_in_play_marks_unfinished_sessions_failed(monkeypatch):
    import threading
    from hub import persist as P
    calls = []
    monkeypatch.setattr(P, "mark_session", lambda ddb, t, sid, mid, st, **kw: calls.append((sid, mid, st, kw)))
    c, lc = _lc()
    reg = S.MatchRegistry(object(), object(), lc)
    fin = threading.Event(); fin.set()
    reg._matches["stuck"] = {"done": threading.Event(), "session_id": "s1"}
    reg._matches["ok"] = {"done": fin, "session_id": "s2"}
    reg.fail_in_play("stuck")
    assert calls == [("s1", "stuck", "failed", {"error": "stuck"})]
