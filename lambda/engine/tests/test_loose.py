"""Touch-bump / contact dispossession, default PassToTeammate, GoalkeeperJump
(behavior_loose.py / behavior_pass.py / behavior_gk.jump)."""
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from engine import physics as P  # noqa: E402
from engine import behavior_loose as L  # noqa: E402
from engine import behavior_pass as BP  # noqa: E402
from engine import constants as c  # noqa: E402
from engine.state import MatchState, Player, Ball  # noqa: E402
def _scene(seed=0, carrier_idx=3, opp_dist=0.5, age=10):
    """Home outfield carrier at (0, 0) facing +x with an away outfield player opp_dist away."""
    players = [Player(idx=i, team_id=0, x=-4.0 + i * 0.1, y=-3.0 + i * 0.5) for i in range(5)]
    players += [Player(idx=i, team_id=1, x=5.0, y=-3.0 + i * 0.5) for i in range(5)]
    carrier = players[carrier_idx]
    carrier.x, carrier.y, carrier.orientation = 0.0, 0.0, 90.0
    carrier.ball_age = age
    players[6].x, players[6].y = opp_dist, 0.0
    s = MatchState()
    s.players = players
    s.ball = Ball(x=0.2, y=0.0, possessor=carrier_idx, is_free=False, last_toucher=carrier_idx)
    s.phase, s.play_mode, s.match_id = "live", "OPEN_PLAY", f"loose{seed}"
    s.autonomous_behavior = True
    s.kickoff_age = 10_000
    s.substep = 500 + seed * 7
    return s, carrier
def _losses(n, **kw):
    lost = 0
    for k in range(n):
        s, carrier = _scene(seed=k, **kw)
        P._resolve_contact(s)
        lost += s.ball.possessor is None
    return lost
def test_loss_permille_bands():
    assert L.loss_permille(1, 0.5) == c.BUMP_PERMILLE and L.loss_permille(3, 9.0) == c.BUMP_PERMILLE
    assert L.loss_permille(10, 0.5) == c.CONTACT_HAZARD_BANDS[0][1]
    assert L.loss_permille(10, 2.0) == c.CONTACT_HAZARD_BANDS[1][1]
    assert L.loss_permille(100, 5.0) == c.CONTACT_HAZARD_BANDS[2][1]
def test_contact_loss_rate_matches_hazard_and_ball_goes_loose():
    n = 6000
    lost = _losses(n, age=10, opp_dist=0.5)
    assert abs(lost / n - c.CONTACT_HAZARD_BANDS[0][1] / 1000) < 0.006
    for k in range(3000):
        s, carrier = _scene(seed=k, age=1)
        P._resolve_contact(s)
        if s.ball.possessor is None:
            sp = (s.ball.vx ** 2 + s.ball.vy ** 2) ** 0.5
            assert c.LOOSE_SPEED_MIN - 1e-9 <= sp <= c.LOOSE_SPEED_MAX + 1e-9
            assert carrier.kick_cooldown >= c.LOOSE_COOLDOWN_BASE and s.ball.is_free
            break
    else:
        raise AssertionError("no bump in 3000 draws")
def test_no_contact_loss_for_gk_kickoff_taker_or_fallen_carrier():
    for k in range(400):
        s, carrier = _scene(seed=k, age=1)
        carrier.idx = 0                                  # GK carrier
        P._resolve_contact(s)
        assert s.ball.possessor is not None
        s, carrier = _scene(seed=k, age=1)
        s.kickoff_wait, s.kickoff_kicker = 50, s.ball.possessor
        P._resolve_contact(s)
        assert s.ball.possessor is not None
        s, carrier = _scene(seed=k, age=1)
        carrier.post_frames, carrier.post_kind = 20, "fall"
        P._resolve_contact(s)
        assert s.ball.possessor is not None
        s, carrier = _scene(seed=k, age=1)
        s.kickoff_age = 10                               # inside the kick-off script window
        P._resolve_contact(s)
        assert s.ball.possessor is not None
def test_contact_is_deterministic():
    a = [_losses(200, age=2) for _ in range(2)]
    assert a[0] == a[1]
def _pass_scene(seed, goal_dist_x=-3.0):
    s, carrier = _scene(seed=seed, age=10, opp_dist=3.0)
    carrier.x, carrier.y, carrier.orientation = goal_dist_x, 0.0, 90.0
    s.ball.x, s.ball.y = carrier.x + 0.2, 0.0
    carrier.last_action = "AdvanceToGoalWithBall"
    return s, carrier
def test_default_pass_label_3_frames_then_ball_leaves_toward_a_teammate():
    started = released = 0
    delays, receivers = [], []
    for k in range(40000):
        s, carrier = _pass_scene(k)
        P._default_pass(s, carrier, "AdvanceToGoalWithBall")
        if carrier.pass_windup == 0:
            continue
        started += 1
        assert carrier.last_action == "PassToTeammate"
        carrier.ball_age = 10
        restarted = False
        labels = [carrier.last_action]
        for f in range(1, 40):
            carrier.last_action = "AdvanceToGoalWithBall"
            s.substep += 1
            P._default_pass(s, carrier, "AdvanceToGoalWithBall")
            labels.append(carrier.last_action)
            if f >= 3 and carrier.last_action == "PassToTeammate":
                restarted = True
                break
            if s.ball.possessor is None:
                delays.append(f + 1)
                receivers.append(s.ball.target)
                break
        if restarted:
            started -= 1
            continue
        assert labels[:3] == ["PassToTeammate"] * 3
        if s.ball.possessor is None:        # a released pass keeps no label past the 3 frames
            assert labels[3:-1] == ["AdvanceToGoalWithBall"] * (len(labels) - 4)
        released += s.ball.possessor is None
        if started >= 120:
            break
    assert started >= 60
    assert 0.6 <= released / started <= 0.88
    assert all(20 <= d <= 35 for d in delays)
    assert all(r is not None and s.players[r].team_id == 0 and r != 3 for r in receivers)
def test_default_pass_not_inside_35_of_goal_or_with_pending_command_or_gk():
    for k in range(3000):
        s, carrier = _pass_scene(k, goal_dist_x=5.0)        # 2.0 from the goal at x = 7
        P._default_pass(s, carrier, "AdvanceToGoalWithBall")
        assert carrier.pass_windup == 0
        s, carrier = _pass_scene(k)
        carrier.pending = ("PASS", {"target_player_id": 1})
        P._default_pass(s, carrier, "AdvanceToGoalWithBall")
        assert carrier.pass_windup == 0
        s, carrier = _pass_scene(k)
        carrier.idx = 0
        P._default_pass(s, carrier, "AdvanceToGoalWithBall")
        assert carrier.pass_windup == 0
def test_default_pass_start_rate_by_distance():
    n, hits = 20000, 0
    for k in range(n):
        s, carrier = _pass_scene(k, goal_dist_x=-3.0)       # 10 from the goal: 30 per 10k, scaled
        P._default_pass(s, carrier, "AdvanceToGoalWithBall")
        hits += carrier.pass_windup > 0
    assert abs(hits / n - 0.0066) < 0.0024               # 30 per 10k x DEFAULT_PASS_SCALE_PCT 220 %
    k = c.DEFAULT_PASS_SCALE_PCT
    assert BP.start_per10k(2.0) == 0 and BP.start_per10k(4.0) == 7 * k // 100 and BP.start_per10k(6.0) == 20 * k // 100
def _gk_jump_scene(ball_x, vx, seed=0, possessor=None):
    gk = Player(idx=0, team_id=0, x=-6.0, y=0.0)
    s = MatchState()
    s.players = [gk, Player(idx=1, team_id=0, x=0.0, y=0.0), Player(idx=1, team_id=1, x=3.0, y=3.0)]
    s.ball = Ball(x=ball_x, y=0.0, vx=vx, possessor=possessor)
    s.phase, s.play_mode, s.match_id = "live", "OPEN_PLAY", f"jump{seed}"
    s.autonomous_behavior = False
    s.substep = 300 + seed * 11
    return s, gk
def test_goalkeeper_jump_label_10_frames_only_with_a_free_closing_ball_within_24():
    from engine import behavior_gk
    s, gk = _gk_jump_scene(-4.0, -12.0)                     # fast shot, 2.0 away, closing
    behavior_gk.jump(s, gk)
    assert gk.last_action == "GoalkeeperJump" and gk.dive_frames == c.GK_JUMP_FRAMES - 1
    n = 1
    s.ball.vx = 0.0
    while gk.dive_frames > 0:
        behavior_gk.jump(s, gk)
        assert gk.last_action == "GoalkeeperJump"
        n += 1
    assert n == c.GK_JUMP_FRAMES
    for ball_x, vx, poss in ((-3.0, -12.0, None),           # 3.0 away: out of range
                             (-4.0, 12.0, None),            # moving away
                             (-4.0, -12.0, 1)):             # held by someone
        s, gk = _gk_jump_scene(ball_x, vx, possessor=poss)
        behavior_gk.jump(s, gk)
        assert gk.dive_frames == 0 and gk.last_action != "GoalkeeperJump"
def test_goalkeeper_jump_snapshot_pose_and_restart_clear():
    from engine import behavior_gk, match
    s, gk = _gk_jump_scene(-4.0, -12.0)
    behavior_gk.jump(s, gk)
    assert match.snapshot(s)["players"][0]["pose"] == "dive"
    P._clear_slide(gk)
    assert gk.dive_frames == 0
