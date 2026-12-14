"""Task 10.2 tests — standings: 3/1/0 math, N>2 ranking + tie-breaks,
reproducible from match records, recompute + season-reset hooks.
Run: python3 runner/tests/test_standings.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from runner import standings as S  # noqa: E402


def _match(home, away, hs, as_, status="completed"):
    return {
        "status": status,
        "home_team_id": home, "away_team_id": away,
        "home_team_name": home.upper(), "away_team_name": away.upper(),
        "result": {"home_score": hs, "away_score": as_},
    }


def test_win_draw_loss_points_3_1_0():
    # a beats b 2-0; a draws c 1-1
    matches = [_match("a", "b", 2, 0), _match("a", "c", 1, 1)]
    rows = S.compute_standings(matches)
    by = {r["team_id"]: r for r in rows}
    assert by["a"]["wins"] == 1 and by["a"]["draws"] == 1 and by["a"]["losses"] == 0
    assert by["a"]["points"] == 4          # 3 + 1
    assert by["b"]["points"] == 0
    assert by["c"]["points"] == 1
    assert by["a"]["goals_scored"] == 3 and by["a"]["goals_conceded"] == 1
    assert by["a"]["goal_difference"] == 2


def test_configurable_points_model():
    matches = [_match("a", "b", 1, 0)]
    rows = S.compute_standings(matches, S.PointsModel(win=2, draw=1, loss=0))
    by = {r["team_id"]: r for r in rows}
    assert by["a"]["points"] == 2          # win worth 2 in this model


def test_ranks_arbitrary_n_teams():
    # 4-team round-robin-ish; distinct point totals
    matches = [
        _match("a", "b", 3, 0),   # a win
        _match("a", "c", 2, 1),   # a win
        _match("b", "c", 1, 1),   # draw
        _match("d", "a", 0, 0),   # draw
        _match("d", "b", 2, 0),   # d win
    ]
    rows = S.compute_standings(matches)
    assert len(rows) == 4
    # ranks are 1..4 contiguous
    assert [r["rank"] for r in rows] == [1, 2, 3, 4]
    top = rows[0]
    assert top["team_id"] == "a"           # a: 2W+1D = 7 pts
    assert top["rank"] == 1


def test_tiebreak_goal_difference_then_scored_then_name():
    # two teams level on points; GD breaks the tie
    matches = [
        _match("x", "z", 5, 0),   # x: +5
        _match("y", "z", 2, 0),   # y: +2, same points as x (both 1 win)
    ]
    rows = S.compute_standings(matches)
    # x and y both have 3 pts; x has better GD -> ranks first
    ids = [r["team_id"] for r in rows if r["team_id"] in ("x", "y")]
    assert ids[0] == "x"


def test_ignores_non_completed_matches():
    matches = [_match("a", "b", 9, 0, status="in_progress")]
    rows = S.compute_standings(matches)
    assert rows == []                       # nothing counted


def test_reproducible_from_records():
    matches = [_match("a", "b", 2, 1), _match("b", "a", 0, 0)]
    first = S.compute_standings(matches)
    again = S.compute_standings(list(matches))
    assert first == again                   # pure function of the records


def test_row_shape_matches_ground_truth():
    rows = S.compute_standings([_match("a", "b", 1, 0)])
    keys = set(rows[0])
    assert keys >= {
        "rank", "team_id", "team_name", "icon_url", "matches_played",
        "wins", "draws", "losses", "goals_scored", "goals_conceded",
        "goal_difference", "points",
    }


def test_recompute_for_tournament_hook():
    matches = [_match("a", "b", 1, 0)]
    persisted = {}
    S.recompute_for_tournament(
        "tour-1",
        load_matches=lambda tid: matches,
        put_standings=lambda tid, rows: persisted.update({tid: rows}),
    )
    assert "tour-1" in persisted
    assert persisted["tour-1"][0]["team_id"] == "a"


def test_season_reset_clears_standings_and_matches_only():
    deleted = {"standings": None, "matches": None}
    S.season_reset(
        "tour-1",
        delete_standings=lambda tid: deleted.__setitem__("standings", tid),
        delete_matches=lambda tid: deleted.__setitem__("matches", tid),
    )
    assert deleted["standings"] == "tour-1"
    assert deleted["matches"] == "tour-1"
    # (team configs are in af-teams/af-agents — untouched by this helper)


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
