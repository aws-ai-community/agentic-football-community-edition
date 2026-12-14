"""Task 8.2 tests — engine snapshot → protocol frame conformance + coordinate
contract, round-tripping through the same framing a client uses.
Run: python3 hub/tests/test_frame_encoder.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from hub import protocol as p  # noqa: E402
from hub import frame_encoder as fe  # noqa: E402


def _snapshot(t=1.0, mode="OPEN_PLAY", possessor=2):
    players = []
    for team in (0, 1):
        for idx in range(5):
            players.append({"team": team, "idx": idx,
                            "x": (idx - 2) + team, "y": (idx - 2) * 0.5,
                            "stamina": 0.9})
    return {
        "t": t, "substep": 50, "tick": 1, "playMode": mode, "phase": "live",
        "score": {"home": 1, "away": 0},
        "ball": {"x": 1.5, "y": -0.5, "possessor": possessor},
        "players": players,
    }


def _decode_first(msg: list):
    """pack -> deframe -> unpack, mirroring a client decode path."""
    framed = p.pack(msg)
    payloads = list(p.deframe(framed))
    assert len(payloads) == 1
    decoded = p.unpack(framed)
    assert len(decoded) == 1
    return decoded[0]


# --- coordinate contract --------------------------------------------------
def test_ball_position_is_x_height_y():
    msg = fe.encode_state(_snapshot(), seq=5)
    # [state_hash, [tick, gameTime, playMode, null, [h,a], ball, players, ...]]
    body = msg[1]
    ball = body[5]
    pos = ball[0]
    assert pos == [1.5, 0.143, -0.5]        # [x, h(carried)=0.143, y] per contract
    assert ball[2] is False                  # possessor set -> not free
    assert ball[3] == 2 and ball[6] == 0     # possessorIdx 0-4, ownerTeam


def test_loose_ball_is_free():
    msg = fe.encode_state(_snapshot(possessor=None), seq=0)
    ball = msg[1][5]
    assert ball[2] is True                   # isFree
    assert ball[3] is None


# --- state frame shape ----------------------------------------------------
def test_state_frame_shape_and_hash():
    msg = fe.encode_state(_snapshot(t=42.0), seq=7)
    assert msg[0] == p.STATE_HASH
    body = msg[1]
    assert body[0] == 7                       # tick/seq
    assert body[1] == 42.0                     # gameTime
    assert body[2] == p.PLAY_MODE_OPEN         # OPEN_PLAY -> 1
    assert body[3] is None
    assert body[4] == [1, 0]                   # score [home, away]
    assert len(body[6]) == 10                  # 10 players
    assert body[7] is None
    assert body[8] == fe.PHASE_OPEN_PLAY == 7


def test_players_ordered_home_then_away():
    msg = fe.encode_state(_snapshot(), seq=0)
    players = msg[1][6]
    teams = [row[1] for row in players]        # field 1 = team_id
    assert teams == [0, 0, 0, 0, 0, 1, 1, 1, 1, 1]
    idxs = [row[0] for row in players]
    assert idxs == [0, 1, 2, 3, 4, 0, 1, 2, 3, 4]


def test_play_mode_mapping():
    assert fe.play_mode_int("OPEN_PLAY") == 1
    assert fe.play_mode_int("KICK_OFF") == 0
    assert fe.play_mode_int("GOAL") == 0


# --- lifecycle frames -----------------------------------------------------
def test_countdown_and_go_live_frames():
    cd = fe.encode_countdown(30.0)
    assert cd[0] == p.COUNTDOWN_HASH
    assert cd[1] == [1, 30.0]
    gl = fe.encode_go_live()
    assert gl[0] == p.GO_LIVE_HASH


def test_encode_match_stream_intro_then_state():
    events = [
        {"type": "countdown", "countdown": 30.0},
        {"type": "countdown", "countdown": 0.0},
        {"type": "go_live"},
        {"type": "kickoff"},   # no wire frame
    ]
    snaps = [_snapshot(t=0.02), _snapshot(t=0.04)]
    body = fe.encode_match_stream(events, snaps)
    types = [m[0] for m in body]
    # 2 countdowns + 1 go-live + 2 state frames; kickoff produced nothing
    assert types.count(p.COUNTDOWN_HASH) == 2
    assert types.count(p.GO_LIVE_HASH) == 1
    assert types.count(p.STATE_HASH) == 2
    # go-live comes before the state frames
    assert types.index(p.GO_LIVE_HASH) < types.index(p.STATE_HASH)


# --- round trip through the framing ---------------------------------------
def test_roundtrip_through_grpc_framing():
    msg = fe.encode_state(_snapshot(t=3.0), seq=9)
    decoded = _decode_first(msg)
    assert decoded[0] == p.STATE_HASH
    assert decoded[1][0] == 9
    assert decoded[1][6][0][1] == 0           # first player is team 0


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


def test_ball_height_loose_carried_airborne():
    loose = fe.encode_state(_snapshot(possessor=None), seq=0)[1][5]
    assert loose[0][1] == 0.157
    assert loose[3] is None and loose[6] == -1
    snap = _snapshot(possessor=None)
    snap["ball"].update(h=0.6, vh=2.0)
    air = fe.encode_state(snap, seq=0)[1][5]
    assert air[0][1] == 0.6 and air[1][1] == 2.0


def test_possessor_is_player_idx_and_owner_team():
    ball = fe.encode_state(_snapshot(possessor=8), seq=0)[1][5]   # away idx 3
    assert ball[3] == 3 and ball[6] == 1 and ball[2] is False
    assert fe.encode_state(_snapshot(possessor=2), seq=0)[1][5][6] == 0


def test_player_row_wire_fields():
    snap = _snapshot(possessor=7)                                  # away idx 2 carries
    for pl in snap["players"]:
        pl.update(vx=0.0, vy=0.0, stamina=0.8)
    snap["players"][1].update(vx=1.5, vy=0.0, sprinting=True)      # home idx 1
    snap["players"][2].update(vx=0.0, vy=1.0, orientation=0.0)     # home idx 2 walks
    rows = fe.encode_state(snap, seq=0)[1][6]
    r_gk, r_sp, r_walk = rows[0], rows[1], rows[2]
    assert r_gk[5] == 0.8 and r_gk[14] == 0.332 and r_gk[7] is False
    assert r_gk[8] == "StayNearGoal" and rows[3][8] == "MoveToTarget"
    assert (r_gk[6], r_gk[11], r_gk[12], r_gk[13]) == (0, 0, 0.0, False)
    assert (r_sp[11], r_sp[12], r_sp[13], r_sp[7]) == (2, 1.5, True, False)
    assert (r_walk[11], r_walk[12], r_walk[13]) == (1, 1.0, False)
    assert rows[7][11] == 0                                        # standing carrier


def test_orientation_passthrough_is_engine_atan2_vx_vy():
    snap = _snapshot()
    snap["players"][0].update(vx=1.0, vy=0.0, orientation=90.0)
    assert fe.encode_state(snap, seq=0)[1][6][0][4] == 90.0


def test_intro_ball_and_kicker_placement():
    players = _snapshot()["players"]
    frames = [f for _, f in fe.intro_frames(players, None, kickoff_team=1)
              if f[0] == p.STATE_HASH]
    by_phase = {}
    for f in frames:
        by_phase.setdefault(f[1][8], f[1])
    b1 = by_phase[1][5]
    assert b1[0] == [0.0, 0.157, -1.0] and b1[2] is True and b1[3] is None
    assert by_phase[6][5][0] == [0.0, 0.157, -1.0]
    b5 = by_phase[5][5]
    assert b5[0][1] == 0.182 and b5[2] is False and b5[3] == 4 and b5[6] == 1
    assert abs(b5[0][2] - 0.472) < 1e-9

# --- final-30-s wire hygiene (feedback round 2) ---------------------------
def test_summary_goal_list_uses_home_away_strings():
    frame = fe.encode_event({"type": "summary", "match_id": "m", "home": 1, "away": 1,
                             "goals": [[0, "agentId_3", 16.86], [1, "agentId_1", 20.0]]})
    assert frame[1][5] == [["home", "agentId_3", 16.86], ["away", "agentId_1", 20.0]]
    _decode_first(frame)       # msgpack round-trips
def test_orientation_wrapped_below_360():
    snap = _snapshot()
    snap["players"][0]["orientation"] = 360.0
    snap["players"][1]["orientation"] = -90.0
    rows = fe.encode_state(snap, seq=1)[1][6]
    assert rows[0][4] == 0.0 and rows[1][4] == 270.0
def test_non_renderer_actions_fall_back():
    for raw in ("SHOOT", "PASS", "Stay", "Idle", "", None, "SLIDE_TACKLE"):
        assert fe._wire_action(raw, 0) == "StayNearGoal"
        assert fe._wire_action(raw, 3) == "MoveToTarget"
    for ok in sorted(fe.RENDERER_ACTIONS):
        assert fe._wire_action(ok, 2) == ok
    assert len(fe.RENDERER_ACTIONS) == 22
def test_sliding_player_sends_tackle_state_with_pressure_label():
    pd = {"vx": 3.0, "vy": 0.0, "action": "PressureBallCarrier", "sliding": True}
    assert fe._anim_fields(pd, False)[:2] == (4, 4)
    pd["sliding"] = False
    assert fe._anim_fields(pd, False)[:2] != (4, 4)
def test_wire_phase_9_passes_through_state_frame():
    snap = _snapshot()
    snap["wire_phase"], snap["countdown"] = 9, 30.0
    body = fe.encode_state(snap, seq=3)[1]
    assert body[8] == 9 and body[9] == 30.0
def test_strike_phase_shows_3_5_for_the_striker_even_after_the_ball_left():
    sp = {"kind": "out", "age": 10, "released": False}
    pd = {"action": "CoachShoot", "vx": 1.0, "vy": 0.0, "strike_phase": sp}
    assert fe._anim_fields(pd, True)[:2] == (3, 5)
    assert fe._anim_fields(dict(pd, strike_phase={"kind": "out", "age": 30, "released": True}), False)[:2] == (3, 5)
    assert fe._anim_fields({"action": "CoachShoot", "vx": 1.0, "vy": 0.0}, True)[:2] == (5, 1)
    assert fe._anim_fields({"action": "ShootAtGoal", "vx": 0.0, "vy": 0.0, "strike_phase": None}, False)[:2] == (0, 0)
    # the clip runs in one piece over a stand / fall pose or a tackle attempt; a slide / dive wins
    assert fe._anim_fields(dict(pd, pose="fall"), False)[:2] == (3, 5)
    assert fe._anim_fields(dict(pd, tackle_phase=4), False)[:2] == (3, 5)
    assert fe._anim_fields(dict(pd, pose="dive"), False)[:2] == (0, 8)
    assert fe._anim_fields(dict(pd, sliding=True), False)[:2] == (4, 4)


def test_gk_hold_5_11_then_strike_3_5():
    gk = {"idx": 0, "action": "StayNearGoal", "vx": 0.0, "vy": 0.0}
    assert fe._anim_fields(dict(gk, ball_age=1), True)[:2] == (5, 11)
    assert fe._anim_fields(dict(gk, ball_age=fe.GK_HOLD_POSE_FRAMES), True)[:2] == (5, 11)
    assert fe._anim_fields(dict(gk, ball_age=fe.GK_HOLD_POSE_FRAMES + 1), True)[:2] == (0, 0)
    assert fe._anim_fields(dict(gk, ball_age=40, strike_phase={"kind": "gk", "age": 8, "released": False}),
                           True)[:2] == (3, 5)
    assert fe._anim_fields(dict(gk, ball_age=5), False)[:2] == (0, 0)       # not carrying: no hold pose


def test_engine_pose_states_map_to_real_pose_tuples():
    base = {"vx": 1.0, "vy": 0.0, "action": "ChaseBall"}
    assert fe._anim_fields(dict(base, sliding=True), False)[:2] == (4, 4)
    assert fe._anim_fields(dict(base, pose="stand"), False)[:2] == (0, 14)
    assert fe._anim_fields(dict(base, pose="fall"), True)[:2] == (0, 6)
    assert fe._anim_fields(dict(base, pose="dive"), False)[:2] == (0, 8)


def test_tackleball_player_uses_normal_walk_run_pose():
    pd = {"action": "TackleBall", "vx": 1.5, "vy": 0.0}
    assert fe._anim_fields(pd, False)[:2] == (1, 1)
    assert fe._anim_fields(dict(pd, sprinting=True), False)[:2] == (1, 2)
    assert fe._anim_fields(dict(pd, vx=0.0), False)[:2] == (0, 0)


def test_standing_tackle_pose_only_during_an_attempt():
    pd = {"action": "CoachPressBall", "vx": 0.8, "vy": 0.0, "team": 0, "idx": 2}
    for label in ("CoachPressBall", "PressureBallCarrier", "TackleBall", "ChaseBall"):
        assert all(fe._anim_fields(dict(pd, action=label, t=k * 0.52), False)[:2] == (1, 1)
                   for k in range(60))                      # labels alone never give (4,3)
    for age in (0, 1, 13, 40):
        assert fe._anim_fields(dict(pd, tackle_phase=age), False)[:2] == (4, 3)
    assert fe._anim_fields(dict(pd, tackle_phase=None), False)[:2] == (1, 1)
    assert fe._anim_fields(dict(pd, tackle_phase=3, vx=0.0), False)[:2] == (4, 3)
    assert fe._anim_fields(dict(pd, tackle_phase=3, sliding=True), False)[:2] == (4, 4)
def test_carrier_pickup_then_sprint_state_poses():
    run = {"action": "AdvanceToGoalWithBall", "vx": 1.5, "vy": 0.0, "team": 0, "idx": 2}
    for age in (0, 3, 6):
        assert fe._anim_fields(dict(run, ball_age=age), True)[:2] == (0, 15)
    for age in range(7, 600, 30):
        assert fe._anim_fields(dict(run, ball_age=age, sprinting=True), True)[:2] == (5, 2)
        assert fe._anim_fields(dict(run, ball_age=age), True)[:2] == (5, 1)
        assert fe._anim_fields(dict(run, vx=0.0, ball_age=age, sprinting=True), True)[:2] == (0, 0)


def test_non_carrier_poses_unchanged():
    assert fe._anim_fields({"vx": 1.5, "sprinting": True}, False)[:2] == (1, 2)
    assert fe._anim_fields({"vx": 1.0}, False)[:2] == (1, 1)
    assert fe._anim_fields({}, False)[:2] == (0, 0)


def test_ce_run_lunge_and_failed_lunge_frames():
    from engine import lifecycle, match
    from engine.state import MatchState
    found = set()
    for seed in range(4):
        st = MatchState()
        st.match_id = "fe-anim-%d" % seed
        lifecycle.run_pre_kickoff(st)

        def decide(state, tick):
            for q in state.players:
                q.move_target = None
        rec = match.run_match(st, decide_fn=decide, collect_snapshots=True)
        for snap in rec["snapshots"]:
            poss = snap["ball"]["possessor"]
            for i, pd in enumerate(snap["players"]):
                found.add(fe._anim_fields(pd, poss is not None and int(poss) == i)[:2])
        if {(4, 4), (0, 14)} <= found:
            break
    assert (4, 4) in found and (0, 14) in found


# --- ball spin (rot / angvel) ----------------------------------------------

def _spin_snap(vx, vy, h=0.0, possessor=None, mode="OPEN_PLAY", x=0.0, y=0.0):
    s = _snapshot(mode=mode, possessor=possessor)
    s["ball"] = {"x": x, "y": y, "vx": vx, "vy": vy, "h": h, "possessor": possessor}
    return s


def _zxy_quat(e):
    import math
    def ax(a, d):
        r = math.radians(d) / 2
        return (math.cos(r),) + tuple(c * math.sin(r) for c in a)
    return fe._qmul(fe._qmul(ax((0, 1, 0), e[1]), ax((1, 0, 0), e[0])), ax((0, 0, 1), e[2]))


def test_euler_zxy_roundtrip():
    for e in ([10, 20, 30], [351.1, 143.7, 52.9], [0, 0, 0], [80, 200, 300]):
        q = _zxy_quat(e)
        q2 = _zxy_quat(fe._quat_to_euler_zxy_deg(q))
        assert abs(sum(a * b for a, b in zip(q, q2))) > 1 - 1e-9


def test_free_ground_ball_angvel_and_rot_advance():
    spin = fe.BallSpin()
    vx, vy = 2.5975, -1.367
    prev = None
    for i in range(5):
        st = fe.encode_state(_spin_snap(vx, vy, x=i * 0.05, y=0.0), i, spin)
        ball = _ball(st)
        assert abs(ball[5][0] - 8 * vy) < 1e-3 and abs(ball[5][2] + 8 * vx) < 1e-3
        assert ball[5][1] == 0.0
        assert ball[4] != prev
        prev = ball[4]


def test_airborne_angvel_zero():
    st = fe.encode_state(_spin_snap(3.0, 1.0, h=0.8), 0, fe.BallSpin())
    assert _ball(st)[5] == [0.0, 0.0, 0.0]


def test_carried_angvel_ramps_to_18_3():
    spin = fe.BallSpin()
    mags = []
    for i in range(40):
        st = fe.encode_state(_spin_snap(0.0, -1.0, possessor=2, y=-i * 0.02), i, spin)
        w = _ball(st)[5]
        mags.append((w[0] ** 2 + w[2] ** 2) ** 0.5)
    assert 0.6 < mags[0] < 0.7 and mags[1] > mags[0]
    assert abs(mags[-1] - 18.3) < 1e-6


def test_dead_ball_resets_orientation():
    spin = fe.BallSpin()
    for i in range(5):
        fe.encode_state(_spin_snap(2.0, 0.0, x=i * 0.04), i, spin)
    st = fe.encode_state(_spin_snap(0.0, 0.0, mode="KICK_OFF"), 5, spin)
    assert _ball(st)[4] == [0.0, 0.0, 0.0] and _ball(st)[5] == [0.0, 0.0, 0.0]


def test_no_spin_object_sends_zeros_and_match_stream_spins():
    st = fe.encode_state(_spin_snap(2.0, 0.0), 0)
    assert _ball(st)[4] == [0.0, 0.0, 0.0]
    snaps = [_spin_snap(2.0, 0.0, x=i * 0.04) for i in range(3)]
    body = fe.encode_match_stream([], snaps)
    rots = [_ball(f)[4] for f in body]
    assert rots[0] != rots[1] != rots[2]


def _ball(state_frame):
    return state_frame[1][5]
