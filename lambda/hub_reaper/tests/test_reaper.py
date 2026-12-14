"""Reaper with mocked ECS + DynamoDB and a fixed clock.
Run: PYTHONPATH=lambda python -m pytest lambda/hub_reaper/tests -q
"""
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from hub_reaper import index as R  # noqa: E402

NOW = 100_000.0


class FakeEcs:
    def __init__(self, tasks):
        self.tasks = tasks            # arn -> startedAt
        self.stopped = []

    def list_tasks(self, **kw):
        return {"taskArns": list(self.tasks)}

    def describe_tasks(self, cluster, tasks):
        return {"tasks": [{"taskArn": a, "startedAt": self.tasks[a]} for a in tasks]}

    def stop_task(self, cluster, task, reason):
        self.stopped.append((task, reason))


class FakeDdb:
    def __init__(self, rows):
        self.rows = {r["match_id"]: r for r in rows}
        self.deleted = []

    def Table(self, _n):
        outer = self

        class _T:
            def scan(self, **kw):
                return {"Items": list(outer.rows.values())}

            def delete_item(self, Key, ConditionExpression, ExpressionAttributeValues):
                row = outer.rows.get(Key["match_id"])
                if not row or row.get("task_id") != ExpressionAttributeValues[":t"]:
                    e = Exception("cond")
                    e.response = {"Error": {"Code": "ConditionalCheckFailedException"}}
                    raise e
                del outer.rows[Key["match_id"]]
                outer.deleted.append(Key["match_id"])
        return _T()


def status(arn, **kw):
    row = {"match_id": "task:" + arn, "task_id": arn, "heartbeat_at": NOW - 30,
           "in_play": 0, "oldest_in_play_since": 0, "last_activity_at": NOW - 10}
    row.update(kw)
    return row


def test_stops_task_over_lifetime_with_no_match_in_play():
    ecs = FakeEcs({"t1": NOW - (R.MAX_LIFE_S + R.MARGIN_S + 10)})
    out = R.reap(ecs, FakeDdb([status("t1")]), now=NOW)
    assert out["stopped"] == ["t1"] and "max lifetime" in ecs.stopped[0][1]


def test_stops_task_idle_past_grace():
    ecs = FakeEcs({"t1": NOW - 2000})
    ddb = FakeDdb([status("t1", last_activity_at=NOW - (R.GRACE_S + R.MARGIN_S + 5))])
    assert R.reap(ecs, ddb, now=NOW)["stopped"] == ["t1"]
    assert "idle" in ecs.stopped[0][1]


def test_leaves_task_with_match_in_play_alone_even_over_lifetime():
    ecs = FakeEcs({"t1": NOW - (R.MAX_LIFE_S * 2)})
    ddb = FakeDdb([status("t1", in_play=1, oldest_in_play_since=NOW - 300,
                          last_activity_at=NOW - 99999)])
    assert R.reap(ecs, ddb, now=NOW)["stopped"] == []


def test_stops_stuck_match_past_max_duration_plus_margin():
    ecs = FakeEcs({"t1": NOW - 5000})
    ddb = FakeDdb([status("t1", in_play=1, oldest_in_play_since=NOW - (R.MAX_MATCH_S + R.MARGIN_S + 1))])
    assert R.reap(ecs, ddb, now=NOW)["stopped"] == ["t1"]
    assert "stuck" in ecs.stopped[0][1]


def test_recent_idle_task_is_left_alone():
    ecs = FakeEcs({"t1": NOW - 1000})
    assert R.reap(ecs, FakeDdb([status("t1", last_activity_at=NOW - 400)]), now=NOW)["stopped"] == []


def test_no_status_row_only_stopped_after_startup_window():
    young = FakeEcs({"t1": NOW - 100})
    assert R.reap(young, FakeDdb([]), now=NOW)["stopped"] == []
    old = FakeEcs({"t1": NOW - (R.STARTUP_S + R.MARGIN_S + 1)})
    assert R.reap(old, FakeDdb([]), now=NOW)["stopped"] == ["t1"]


def test_cleans_stale_rows_but_not_live_or_fresh_ones():
    ecs = FakeEcs({"live": NOW - 100})
    rows = [
        {"match_id": "__active_hub__", "task_id": "dead", "registered_at": NOW - 5000},
        status("dead", heartbeat_at=NOW - 5000),
        status("live"),
        {"match_id": "__other__", "task_id": "booting", "registered_at": NOW - 10},
    ]
    ddb = FakeDdb(rows)
    out = R.reap(ecs, ddb, now=NOW)
    assert sorted(out["removed_rows"]) == ["__active_hub__", "task:dead"]
    assert "task:live" in ddb.rows and "__other__" in ddb.rows
    assert out["stopped"] == []
