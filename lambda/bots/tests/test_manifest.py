"""Task 4.1 tests — bot-team import manifest → 15 runtime build specs.
Run: python3 bots/tests/test_manifest.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from bots import manifest as B  # noqa: E402
from engine import constants as c  # noqa: E402


def test_produces_15_build_specs():
    specs = B.generate_build_specs()
    assert len(specs) == 15                      # 3 teams x 5 players


def test_otel_off_in_every_spec():
    for s in B.generate_build_specs():
        assert s["observability_enabled"] is False


def test_each_team_has_5_players_ids_0_to_4():
    specs = B.generate_build_specs()
    by_team: dict = {}
    for s in specs:
        by_team.setdefault(s["team_key"], []).append(s["player_idx"])
    assert set(by_team) == {"balanced", "aggressive", "defensive"}
    for team, idxs in by_team.items():
        assert sorted(idxs) == [0, 1, 2, 3, 4]


def test_runtime_names_unique_and_prefixed():
    names = [s["runtime_name"] for s in B.generate_build_specs()]
    assert len(names) == len(set(names))         # unique
    assert all(n.startswith("af_bot_") for n in names)
    assert "af_bot_balanced_gk" in names


def test_formations_supported_and_style_matched():
    for team in B.BOT_TEAMS:
        assert team.formation in c.SUPPORTED_FORMATIONS
    fmap = {t.style: t.formation for t in B.BOT_TEAMS}
    # aggressive commits forward (2 FWD), defensive sits deep (2 DEF)
    assert fmap["aggressive"] == "1-1-2"
    assert fmap["defensive"] == "2-1-1"
    assert fmap["balanced"] == c.DEFAULT_FORMATION


def test_model_tiers_match_positions():
    specs = {(s["team_key"], s["player_idx"]): s for s in B.generate_build_specs()}
    gk = specs[("balanced", 0)]
    mid = specs[("balanced", 2)]
    assert "micro" in gk["model_id"]
    assert "pro" in mid["model_id"]


def test_source_dirs_exist():
    # the sample agents repo is a sibling; each source dir must have src/main.py
    for s in B.generate_build_specs():
        main_py = os.path.join(s["source_dir"], "src", "main.py")
        assert os.path.isfile(main_py), f"missing {main_py}"
        assert os.path.isdir(s["lib_dir"]), f"missing lib {s['lib_dir']}"


def test_custom_root_override():
    specs = B.generate_build_specs(sample_agents_root="/tmp/fake-root")
    assert specs[0]["source_dir"].startswith("/tmp/fake-root")


def test_team_registrations_three_ai_teams():
    regs = B.team_registrations()
    assert len(regs) == 3
    for r in regs:
        assert r["is_ai_team"] is True
        assert len(r["players"]) == 5
        assert all(p is not None for p in r["players"])
        assert r["formation"] in c.SUPPORTED_FORMATIONS
    # stable order
    assert [r["team_key"] for r in regs] == ["balanced", "aggressive", "defensive"]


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
