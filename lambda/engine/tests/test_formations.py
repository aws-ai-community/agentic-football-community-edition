"""Task 3.3 tests — formation kickoff positioning from the bundled data, mirrored
for AWAY. Run: python3 engine/tests/test_formations.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from engine import formations as F  # noqa: E402
from engine import constants as c  # noqa: E402


def test_211_reproduces_home_positions():
    pos = F.home_kickoff_positions("2-1-1")
    assert pos[0] == (-5.5, 0.0)          # GK
    assert pos[1] == (-3.8, 1.5)          # DEF
    assert pos[2] == (-3.8, -1.5)         # DEF
    assert pos[3] == (-2.4, 0.0)          # MID
    assert pos[4] == (-1.0, 0.0)          # FWD


def test_away_mirrors_x():
    home = F.positions_for("2-1-1", 0)
    away = F.positions_for("2-1-1", 1)
    for idx in home:
        hx, hy = home[idx]; ax, ay = away[idx]
        assert ax == -hx and ay == hy     # x negated, y kept


def test_all_supported_formations_load_and_are_on_pitch():
    for f in c.SUPPORTED_FORMATIONS:
        pos = F.home_kickoff_positions(f)
        assert len(pos) == 5              # GK + 4 outfield
        for idx, (x, y) in pos.items():
            assert abs(x) <= 7.0 and abs(y) <= 3.5
        assert pos[0][0] == -5.5          # GK always at x=-5.5


def test_gk_on_home_half():
    for f in c.SUPPORTED_FORMATIONS:
        pos = F.home_kickoff_positions(f)
        assert pos[0][0] < 0              # HOME GK defends -x


def test_place_all_makes_ten_players():
    players = F.place_all("1-2-1", "2-1-1")
    assert len(players) == 10
    home = [p for p in players if p.team_id == 0]
    away = [p for p in players if p.team_id == 1]
    assert len(home) == 5 and len(away) == 5
    # away GK mirrored to +5.5
    away_gk = next(p for p in away if p.idx == 0)
    assert away_gk.x == 5.5


def test_reset_to_formation_restores_positions():
    players = F.place_all("1-2-1", "1-2-1")
    # scramble
    for p in players:
        p.x, p.y, p.vx, p.speed = 0.0, 0.0, 3.0, 3.0
    F.reset_to_formation(players, "1-2-1", "1-2-1")
    home_gk = next(p for p in players if p.team_id == 0 and p.idx == 0)
    assert home_gk.x == -5.5 and home_gk.vx == 0.0 and home_gk.speed == 0.0


def test_unsupported_formation_raises():
    try:
        F.home_kickoff_positions("9-9-9")
        assert False, "should have raised"
    except ValueError:
        pass


def test_formations_json_is_bundled_in_the_lambda_tree():
    bundled = os.path.join(os.path.dirname(F.__file__), "data", "formations.json")
    assert os.path.exists(bundled), f"expected bundled formations at {bundled}"
    # The bundled candidate must be the FIRST one tried.
    assert F._FORMATIONS_CANDIDATES[0].endswith(os.path.join("data", "formations.json"))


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
