"""GK hold timer + default distribution, post-strike lock-out, release-frame
label, 3-frame flash, post-release dwell, shot start pose (see behavior_gk.py)."""
import collections
import math
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from engine import physics as P  # noqa: E402
from engine import actions as A  # noqa: E402
from engine import constants as c  # noqa: E402
from engine import behavior_gk as G  # noqa: E402
from engine.commands import Command  # noqa: E402
from engine.state import MatchState, Player, Ball  # noqa: E402


def _gk_scene(team=0, seed=0, mates=((3.0, 1.0), (4.0, -1.0), (2.0, 2.5), (5.0, 0.0))):
    gx = -6.0 if team == 0 else 6.0
    sgn = 1.0 if team == 0 else -1.0
    players = [Player(idx=0, team_id=team, x=gx, y=0.0)]
    for i, (mx, my) in enumerate(mates, 1):
        players.append(Player(idx=i, team_id=team, x=gx + sgn * mx, y=my))
    opp = 1 - team
    players.append(Player(idx=1, team_id=opp, x=0.0, y=3.0))       # far opponent
    s = MatchState()
    s.players = players
    s.ball = Ball(x=gx, y=0.0, possessor=0, is_free=False)
    s.ball.last_toucher = 0
    s.phase, s.play_mode, s.match_id = "live", "OPEN_PLAY", f"m{seed}"
    s.autonomous_behavior = False
    s.substep = 1000 + seed * 13
    return s


def _frames_to_release(s):
    for f in range(1, 140):
        P.substep(s)
        if s.ball.possessor is None:
            return f
    return None


def test_gk_hold_is_bimodal_by_team_and_in_range():
    home = [_frames_to_release(_gk_scene(0, k)) for k in range(80)]
    away = [_frames_to_release(_gk_scene(1, k)) for k in range(80)]
    assert all(h is not None for h in home + away)
    assert all(44 <= h <= 56 for h in home)
    assert all(54 <= a <= 66 for a in away)
    assert 47 <= sorted(home)[40] <= 51 and 57 <= sorted(away)[40] <= 61


def test_gk_default_kick_speed_target_rank_and_label_flash():
    ranks = collections.Counter()
    for k in range(200):
        s = _gk_scene(0, k)
        gk = s.players[0]
        f = _frames_to_release(s)
        assert math.hypot(s.ball.vx, s.ball.vy) == c.GK_KICK_SPEED or abs(
            math.hypot(s.ball.vx, s.ball.vy) - c.GK_KICK_SPEED) < 1e-9
        mates = sorted(s.players[1:5], key=lambda q: math.hypot(q.x - gk.x, q.y - gk.y))
        ranks[mates.index(s.players[s.ball.target])] += 1
        if k == 0:
            labels = []
            for _ in range(5):
                P.substep(s)
                labels.append(gk.last_action)
            assert labels[:2] == ["PassToTeammate"] * 2 and f is not None   # flash after the release
    assert 0.55 <= ranks[0] / 200 <= 0.75
    assert ranks[1] / 200 > 0.1 and ranks[0] > ranks[1] > 0


def test_gk_kick_aim_error_is_small_post_update():
    errs = []
    for k in range(120):
        s = _gk_scene(0, k)
        gk = s.players[0]
        _frames_to_release(s)
        tgt = s.players[s.ball.target]
        a = math.atan2(s.ball.vy, s.ball.vx)
        b = math.atan2(tgt.y - gk.y, tgt.x - gk.x)
        errs.append(abs(math.degrees((a - b + math.pi) % (2 * math.pi) - math.pi)))
    errs.sort()
    assert 0.5 <= errs[60] <= 3.0


def test_gk_distribute_command_fires_at_the_hold_timer_not_on_pickup():
    s = _gk_scene(0, 3)
    A.apply_command(s, 0, Command(player_id=0, command_type="GK_DISTRIBUTE",
                                  parameters={"target_player_id": 4, "method": "KICK"}))
    f = _frames_to_release(s)
    assert 44 <= f <= 56
    assert s.players[s.ball.target].idx == 4
    P.substep(s)
    assert s.players[0].last_action == "CoachGKDistribute"


def test_no_relabel_on_release_frame_and_pass_label_is_3_frames():
    p = Player(idx=1, team_id=0, x=0.0, y=0.0)
    mate = Player(idx=2, team_id=0, x=3.0, y=0.0)
    s = MatchState()
    s.players = [p, mate]
    s.ball = Ball(x=0.0, y=0.0, possessor=0, is_free=False)
    s.phase, s.play_mode, s.autonomous_behavior = "live", "OPEN_PLAY", False
    p.last_action = "AdvanceToGoalWithBall"
    A.apply_command(s, 0, Command(player_id=1, command_type="PASS",
                                  parameters={"target_player_id": 2, "type": "GROUND"}))
    rows = []
    for _ in range(c.PASS_WINDUP_FRAMES + 6):
        P.substep(s)
        rows.append((p.last_action, s.ball.possessor is None, p.flash_frames))
        if s.ball.possessor is not None:
            s.ball.possessor = 0
    labels = [r[0] for r in rows]
    first = labels.index("CoachPass")
    assert labels[:first] == ["AdvanceToGoalWithBall"] * first    # no label during the wind-up
    assert rows[first][1] and rows[first - 1][1]                  # ball already gone on the label's 1st frame
    assert [r[2] for r in rows[first:first + 3]] == [2, 1, 0]     # 3 flash frames in total


def test_teammates_cannot_recapture_straight_after_a_strike():
    shooter = Player(idx=1, team_id=0, x=0.0, y=0.0)
    mate = Player(idx=2, team_id=0, x=0.3, y=0.0)
    gk = Player(idx=0, team_id=0, x=0.4, y=0.0)
    s = MatchState()
    s.players = [gk, shooter, mate]
    s.phase, s.play_mode, s.autonomous_behavior = "live", "OPEN_PLAY", False
    s.ball = Ball(x=0.2, y=0.0, vx=0.0, vy=0.0, possessor=None, is_free=True, last_toucher=1)
    s.ball.release_age = 0
    shooter.kick_cooldown = c.KICK_COOLDOWN_FRAMES
    P._resolve_possession(s)
    assert s.ball.possessor is None                  # inside the lock-out window
    s.ball.release_age = c.TEAMMATE_LOCKOUT_FRAMES
    P._resolve_possession(s)
    assert s.ball.possessor is not None


def test_gk_does_not_catch_own_teams_fast_shot():
    shooter = Player(idx=1, team_id=0, x=-1.0, y=0.0)
    gk = Player(idx=0, team_id=0, x=-0.4, y=0.0)
    s = MatchState()
    s.players = [gk, shooter]
    s.ball = Ball(x=-0.5, y=0.0, vx=14.0, vy=0.0, possessor=None, is_free=True, last_toucher=1)
    s.ball.release_age = 30
    P._resolve_possession(s)
    assert s.ball.possessor is None


def test_label_persists_after_release_post_release_dwell():
    from engine import behavior
    s = _gk_scene(0, 1)
    p = s.players[1]
    p.ai_action, p.ai_since = "AdvanceToGoalWithBall", s.substep
    p.label_hold_until = s.substep + 10
    assert behavior._hysteresis(s, p, "ChaseBall") == "AdvanceToGoalWithBall"
    s.substep += 11
    assert behavior._hysteresis(s, p, "ChaseBall") == "ChaseBall"
