"""Task 3.2 tests — command parsing + active-command state.

Run: python3 engine/tests/test_commands.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from engine import commands as cmd  # noqa: E402


# ---- parsing -------------------------------------------------------------

def test_parse_the_spec_example():
    raw = ('[{"commandType":"SHOOT","playerId":4,'
           '"parameters":{"aim_location":"BL","power":0.7},"duration":0}]')
    out = cmd.parse_commands(raw)
    assert len(out) == 1
    assert out[0].command_type == "SHOOT" and out[0].player_id == 4
    assert out[0].parameters == {"aim_location": "BL", "power": 0.7}
    assert out[0].duration == 0 and out[0].is_maintained is False


def test_parse_duration_is_accepted_but_ignored():
    out = cmd.parse_commands('[{"commandType":"MARK","playerId":1,'
                             '"parameters":{"target_player_id":3,"tightness":"TIGHT"},"duration":5}]')
    assert out[0].duration == 5 and out[0].is_maintained is False


def test_parse_malformed_returns_empty_never_raises():
    for bad in ("", "   ", "not json", "{oops", "[1,2,3]", None, "null", "[]"):
        assert cmd.parse_commands(bad) == []


def test_parse_drops_unknown_type_and_bad_player():
    out = cmd.parse_commands('[{"commandType":"TELEPORT","playerId":1,"parameters":{},"duration":0},'
                             '{"commandType":"MOVE_TO","playerId":9,"parameters":{},"duration":0}]')
    assert out == []  # unknown type dropped; playerId 9 out of range dropped


def test_parse_filters_to_controlled_player():
    raw = ('[{"commandType":"MOVE_TO","playerId":2,"parameters":{},"duration":0},'
           '{"commandType":"MOVE_TO","playerId":3,"parameters":{},"duration":0}]')
    out = cmd.parse_commands(raw, controlled_player_id=2)
    assert len(out) == 1 and out[0].player_id == 2


def test_parse_accepts_single_object_and_missing_params():
    out = cmd.parse_commands('{"commandType":"INTERCEPT","playerId":1,"duration":3}')
    assert len(out) == 1 and out[0].parameters == {} and out[0].duration == 3


# ---- active-command duration lifecycle -----------------------------------

def test_one_shot_expires_after_its_tick():
    st = cmd.CommandState()
    st.apply_new(0, cmd.Command("SHOOT", 4, {"power": 0.8}, duration=0))
    assert st.get_active(0, 4) is not None            # active during this tick
    st.end_of_tick_decay()
    assert st.get_active(0, 4) is None                # gone next tick


def test_duration_is_ignored_command_lasts_one_tick():
    st = cmd.CommandState()
    st.apply_new(0, cmd.Command("MARK", 1, {"tightness": "TIGHT"}, duration=5))
    assert st.get_active(0, 1).command_type == "MARK"   # the tick it arrives
    st.end_of_tick_decay()
    assert st.get_active(0, 1) is None


def test_new_command_supersedes_active():
    st = cmd.CommandState()
    st.apply_new(0, cmd.Command("MARK", 1, {}, duration=10))
    st.apply_new(0, cmd.Command("PRESS_BALL", 1, {"intensity": 0.9}, duration=4))
    assert st.get_active(0, 1).command_type == "PRESS_BALL"


def test_clear_override_removes_active():
    st = cmd.CommandState()
    st.apply_new(0, cmd.Command("MARK", 1, {}, duration=10))
    st.apply_new(0, cmd.Command("CLEAR_OVERRIDE", 1, {}, duration=0))
    assert st.get_active(0, 1) is None


def test_reset_clears_whole_team_only():
    st = cmd.CommandState()
    st.apply_new(0, cmd.Command("MARK", 1, {}, duration=10))
    st.apply_new(0, cmd.Command("INTERCEPT", 2, {}, duration=10))
    st.apply_new(1, cmd.Command("MARK", 1, {}, duration=10))   # other team
    st.apply_new(0, cmd.Command("RESET", 3, {}, duration=0))   # RESET team 0
    assert st.get_active(0, 1) is None and st.get_active(0, 2) is None
    assert st.get_active(1, 1) is not None                     # team 1 untouched


def test_reissued_command_stays_active_each_tick():
    st = cmd.CommandState()
    for _ in range(5):
        st.apply_new(0, cmd.Command("PRESS_BALL", 1, {"intensity": 0.8}, duration=3))
        assert st.get_active(0, 1) is not None
        st.end_of_tick_decay()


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
def _replies_fixture():
    import json as _json, os as _os
    p = _os.path.join(_os.path.dirname(__file__), "fixtures", "agent_replies_sample.json")
    with open(p) as f:
        return _json.load(f)
def test_playerid_less_accepted_with_controlled_id():
    txt = '{"commandType": "SHOOT", "parameters": {"aim_location": "CENTER", "power": 0.7}, "duration": 0}'
    cmds = cmd.parse_commands(txt, controlled_player_id=1)
    assert len(cmds) == 1
    assert cmds[0].command_type == "SHOOT" and cmds[0].player_id == 1
def test_playerid_less_ignored_without_controlled_id():
    txt = '{"commandType": "SHOOT", "parameters": {}, "duration": 0}'
    assert cmd.parse_commands(txt) == []
def test_explicit_mismatching_or_bad_id_still_dropped():
    assert cmd.parse_commands('{"commandType": "SHOOT", "playerId": 2}', controlled_player_id=1) == []
    assert cmd.parse_commands('{"commandType": "SHOOT", "playerId": "1"}', controlled_player_id=1) == []
    assert cmd.parse_commands('{"commandType": "SHOOT", "playerId": 9}', controlled_player_id=1) == []
def test_replies_fixture_literal_texts_yield_commands():
    import json as _json
    fx = _replies_fixture()
    assert fx["texts"]
    for t in fx["texts"]:
        cmds = cmd.parse_commands(t["text"], controlled_player_id=t["player_id"])
        assert len(cmds) == 1 and cmds[0].player_id == t["player_id"]
def test_plain_shape_without_player_id():
    import json as _json
    for item in _replies_fixture()["plain_shape"]:
        cmds = cmd.parse_commands(_json.dumps(item), controlled_player_id=3)
        assert len(cmds) == 1 and cmds[0].player_id == 3
