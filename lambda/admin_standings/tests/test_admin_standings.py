"""A4 — admin standings management (list/void/correct + recompute).

Uses a tiny in-memory fake for the two DynamoDB tables so the handler logic
(incl. the recompute via runner.standings) is exercised without AWS.
Run: python3 -m pytest lambda/admin_standings/tests -q
"""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from admin_standings import index as A  # noqa: E402


# ---- in-memory DynamoDB fakes -------------------------------------------
class FakeTable:
    def __init__(self, items, key_names):
        self.items = items              # list[dict]
        self.key_names = key_names      # e.g. ["match_id"] or ["tournament_id","team_id"]

    def _key_of(self, item):
        return tuple(item[k] for k in self.key_names)

    def query(self, IndexName=None, KeyConditionExpression=None):
        # KeyConditionExpression is a boto3 Key(...).eq(v); we stashed value on it.
        val = KeyConditionExpression._value
        attr = KeyConditionExpression._attr
        return {"Items": [i for i in self.items if i.get(attr) == val]}

    def get_item(self, Key):
        for i in self.items:
            if all(i.get(k) == v for k, v in Key.items()):
                return {"Item": i}
        return {}

    def update_item(self, Key, UpdateExpression, ExpressionAttributeValues,
                    ExpressionAttributeNames=None):
        names = ExpressionAttributeNames or {}
        target = None
        for i in self.items:
            if all(i.get(k) == v for k, v in Key.items()):
                target = i
                break
        if target is None:
            target = dict(Key); self.items.append(target)
        # Parse "SET a = :x, b = :y" honouring #name aliases.
        assignments = UpdateExpression[len("SET "):].split(",")
        for a in assignments:
            lhs, rhs = [s.strip() for s in a.split("=")]
            field = names.get(lhs, lhs)
            target[field] = ExpressionAttributeValues[rhs]

    class _BW:
        def __init__(self, table): self.table = table
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def put_item(self, Item): self.table.items.append(Item)
        def delete_item(self, Key):
            self.table.items = [
                i for i in self.table.items
                if not all(i.get(k) == v for k, v in Key.items())
            ]

    def batch_writer(self):
        return FakeTable._BW(self)


# Minimal boto3 Key stand-in captured by FakeTable.query.
class _Key:
    def __init__(self, attr): self._attr = attr
    def eq(self, value):
        self._value = value
        return self


class FakeDDB:
    def __init__(self, matches, standings):
        self._m = FakeTable(matches, ["match_id"])
        self._s = FakeTable(standings, ["tournament_id", "team_id"])

    def Table(self, name):
        return self._m if name == A.MATCHES_TABLE else self._s


def _patch(monkeypatch, ddb):
    monkeypatch.setattr(A, "_ddb", lambda: ddb)
    # Patch the boto3 Key used inside the module's query helpers.
    monkeypatch.setattr(A, "Key", _Key)


ADMIN_EVT = {"requestContext": {"authorizer": {"claims": {"cognito:groups": ["admin"]}}}}


def _matches():
    return [
        {"match_id": "m1", "tournament_id": "t1", "status": "completed",
         "home_team_id": "A", "away_team_id": "B", "home_team_name": "Aces", "away_team_name": "Bees",
         "result": {"home_score": 2, "away_score": 1}, "winner": "home", "created_at": "2026-01-02"},
        {"match_id": "m2", "tournament_id": "t1", "status": "completed",
         "home_team_id": "A", "away_team_id": "B", "home_team_name": "Aces", "away_team_name": "Bees",
         "result": {"home_score": 0, "away_score": 0}, "winner": "draw", "created_at": "2026-01-01"},
    ]


def test_list_matches(monkeypatch):
    ddb = FakeDDB(_matches(), [])
    _patch(monkeypatch, ddb)
    r = A.handler({**ADMIN_EVT, "httpMethod": "GET",
                   "resource": "/v1/admin/tournaments/{tournamentId}/matches",
                   "pathParameters": {"tournamentId": "t1"}})
    assert r["statusCode"] == 200
    body = json.loads(r["body"])
    assert len(body["items"]) == 2
    # sorted newest-first
    assert body["items"][0]["match_id"] == "m1"


def test_void_recomputes_without_the_match(monkeypatch):
    ddb = FakeDDB(_matches(), [])
    _patch(monkeypatch, ddb)
    r = A.handler({**ADMIN_EVT, "httpMethod": "POST",
                   "resource": "/v1/admin/matches/{matchId}/void",
                   "pathParameters": {"matchId": "m1"}})
    assert r["statusCode"] == 200
    body = json.loads(r["body"])
    assert body["status"] == "voided"
    # m1 is now voided → standings should only reflect m2 (a 0-0 draw): both teams 1pt.
    pts = {row["team_name"]: row["points"] for row in body["standings"]}
    assert pts.get("Aces") == 1 and pts.get("Bees") == 1


def test_correct_updates_result_and_recomputes(monkeypatch):
    ddb = FakeDDB(_matches(), [])
    _patch(monkeypatch, ddb)
    # Correct m2 from 0-0 to 3-0 to Aces.
    r = A.handler({**ADMIN_EVT, "httpMethod": "POST",
                   "resource": "/v1/admin/matches/{matchId}/result",
                   "pathParameters": {"matchId": "m2"},
                   "body": json.dumps({"home_score": 3, "away_score": 0})})
    assert r["statusCode"] == 200
    body = json.loads(r["body"])
    assert body["result"] == {"home_score": 3, "away_score": 0}
    # Aces now win both (2*3=6pts); Bees 0.
    pts = {row["team_name"]: row["points"] for row in body["standings"]}
    assert pts.get("Aces") == 6 and pts.get("Bees") == 0


def test_correct_rejects_bad_scores(monkeypatch):
    ddb = FakeDDB(_matches(), [])
    _patch(monkeypatch, ddb)
    r = A.handler({**ADMIN_EVT, "httpMethod": "POST",
                   "resource": "/v1/admin/matches/{matchId}/result",
                   "pathParameters": {"matchId": "m2"},
                   "body": json.dumps({"home_score": -1, "away_score": 0})})
    assert r["statusCode"] == 400


def test_non_admin_forbidden(monkeypatch):
    ddb = FakeDDB(_matches(), [])
    _patch(monkeypatch, ddb)
    r = A.handler({"requestContext": {"authorizer": {"claims": {"cognito:groups": ["players"]}}},
                   "httpMethod": "GET",
                   "resource": "/v1/admin/tournaments/{tournamentId}/matches",
                   "pathParameters": {"tournamentId": "t1"}})
    assert r["statusCode"] == 403
