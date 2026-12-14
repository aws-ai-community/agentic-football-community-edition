"""Standing-tackle attempt (pose (4,3)) and contact steals
(physics._start_attempt / _resolve_tackles / _resolve_contact_steal; numbers in constants.py)."""
import os
import statistics
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from engine import physics as P  # noqa: E402
from engine import constants as c  # noqa: E402
from engine.state import MatchState, Player, Ball  # noqa: E402
def _scene(seed=0, dist=0.5, label="PressureBallCarrier", age=10, live=True):
    """Home outfield carrier (index 0) at the origin, away tackler (index 1) `dist` away."""
    carrier = Player(idx=1, team_id=0, x=0.0, y=0.0, ball_age=age)
    tackler = Player(idx=1, team_id=1, x=dist, y=0.0)
    tackler.last_action = label
    s = MatchState()
    s.players = [carrier, tackler]
    s.ball = Ball(x=0.0, y=0.0, possessor=0, is_free=False, last_toucher=0)
    s.match_id = f"tk{seed}"
    s.substep = 500 + seed * 7
    if live:
        s.phase, s.play_mode, s.autonomous_behavior, s.kickoff_age = "live", "OPEN_PLAY", True, 10_000
    return s, carrier, tackler
def _attempt(seed):
    s, carrier, tackler = _scene(seed, live=False)
    P._start_attempt(s, tackler, 0)
    return s, carrier, tackler
def test_attempt_start_rate_follows_the_band_and_flashes_tackleball():
    n, starts = 6000, 0
    for k in range(n):
        s, _, tackler = _scene(k, dist=0.5, live=False)
        tackler.tackle_cooldown = 1000                  # isolate the attempt from the lunge
        P.substep(s)
        if tackler.tackle_frames > 0:
            starts += 1
            assert tackler.flash_label == "TackleBall" and tackler.tackle_wait > 0
    expect = 364 * c.TACKLE_ATTEMPT_SCALE_PCT / 100 / 10000
    assert abs(starts / n - expect) < 0.35 * expect
def test_attempt_needs_a_press_label_and_never_for_gk_or_during_cooldown():
    for label in ("ChaseBall", "MoveToTarget", "TackleBall"):
        for k in range(300):
            s, _, tackler = _scene(k, dist=0.5, label=label, live=False)
            tackler.tackle_cooldown = 1000
            P.substep(s)
            assert tackler.tackle_frames == 0
    for k in range(1500):
        s, _, tackler = _scene(k, dist=0.5, live=False)
        tackler.idx = 0                                 # GK
        tackler.tackle_cooldown = 1000
        P.substep(s)
        assert tackler.tackle_frames == 0
        s, _, tackler = _scene(k, dist=0.5, live=False)
        tackler.tackle_cooldown, tackler.tackle_wait = 1000, 5
        P.substep(s)
        assert tackler.tackle_frames == 0
def test_attempt_length_is_at_least_5_with_a_median_near_27_and_plays_out():
    lens, wins = [], 0
    for k in range(500):
        s, carrier, tackler = _attempt(k)
        lens.append(tackler.tackle_frames)
        wins += tackler.tackle_win_at > 0
    assert min(lens) >= 5 and min(lens) >= c.TACKLE_MIN_FRAMES
    assert 20 <= statistics.median(lens) <= 32
    assert 0.18 <= wins / 500 <= 0.31                   # TACKLE_WIN_PCT 24
    s, carrier, tackler = _attempt(3)                   # ball lost on the first frame: the clip still runs
    total = tackler.tackle_frames
    s.ball.possessor, s.ball.is_free = None, True
    run = 0
    for _ in range(total + 5):
        P.substep(s)
        run += tackler.tackle_frames > 0
    assert run == total - 1                             # `total` frames shown, the start frame included
def test_winning_attempt_takes_the_ball_without_a_fall_and_is_deterministic():
    seen = 0
    for k in range(200):
        s, carrier, tackler = _attempt(k)
        if not tackler.tackle_win_at:
            continue
        seen += 1
        at = tackler.tackle_win_at
        for _ in range(at):
            P.substep(s)
            if s.ball.possessor == 1:
                break
        assert s.ball.possessor == 1 and tackler.tackle_age == at
        assert carrier.post_frames == 0 and carrier.kick_cooldown == c.KICK_COOLDOWN_FRAMES
        s2, _, t2 = _attempt(k)
        assert (t2.tackle_win_at, t2.tackle_frames) == (at, tackler.tackle_frames + at)
        if seen >= 20:
            break
    assert seen >= 5
def test_knock_turns_the_ball_free_and_team_holds_it_about_60pct():
    knocked, tackler_wins = 0, 0
    for k in range(300):
        s, carrier, tackler = _attempt(k)
        if not tackler.tackle_knock_at:
            continue
        carrier.vx = 1.0
        for _ in range(tackler.tackle_knock_at):
            P.substep(s)
        assert s.ball.possessor is None and s.ball.is_free
        knocked += 1
        tackler_wins += carrier.kick_cooldown > 0
    assert knocked > 50 and 0.45 <= tackler_wins / knocked <= 0.75
def test_tackler_slows_during_the_clip():
    s, _, tackler = _attempt(1)
    tackler.move_target = (6.0, 0.0)
    tackler.vx, tackler.speed = 1.4, 1.4
    for _ in range(8):
        P.substep(s)
    assert tackler.tackle_frames > 0 and tackler.speed <= c.TACKLE_MOVE_SPEED + 1e-9
def test_snapshot_tackle_phase():
    from engine import match
    s, _, tackler = _attempt(2)
    total = tackler.tackle_frames
    shown = []
    for _ in range(total + 2):
        shown.append(match.snapshot(s)["players"][1]["tackle_phase"])
        P.substep(s)
    assert shown[:3] == [0, 1, 2] and shown[total - 1] == total - 1 and shown[total] is None
# --- contact steal ----------------------------------------------------------
def _steals(n, **kw):
    got = 0
    for k in range(n):
        s, carrier, tackler = _scene(k, **kw)
        P._resolve_contact_steal(s)
        got += s.ball.possessor == 1
    return got
def test_contact_steal_rate_matches_the_table():
    n = 30000
    got = _steals(n, dist=0.4, age=3)                   # age row 0, distance column 1
    expect = n * c.CONTACT_STEAL_PER10K[0][1] * c.CONTACT_STEAL_SCALE_PCT / 100 / 10000
    assert 0.8 * expect <= got <= 1.2 * expect
    assert _steals(3000, dist=0.4, age=200) < 0.2 * got * 3000 / n * 10 + 5     # old ball: far rarer
    assert _steals(3000, dist=4.0, age=3) == 0                                  # beyond the last band
def test_contact_steal_is_deterministic_and_takes_the_ball_directly():
    for k in range(4000):
        s, carrier, tackler = _scene(k, dist=0.4, age=3)
        P._resolve_contact_steal(s)
        if s.ball.possessor == 1:
            assert not s.ball.is_free and s.ball.last_toucher == 1
            assert carrier.post_frames == 0 and carrier.kick_cooldown == c.KICK_COOLDOWN_FRAMES
            s2, _, _ = _scene(k, dist=0.4, age=3)
            P._resolve_contact_steal(s2)
            assert s2.ball.possessor == 1
            return
    raise AssertionError("no steal in 4000 frames")
def test_contact_steal_skips_gk_kickoff_windup_fallen_and_clips():
    def stolen(mutate):
        for k in range(1500):
            s, carrier, tackler = _scene(k, dist=0.4, age=3)
            mutate(s, carrier, tackler)
            P._resolve_contact_steal(s)
            if s.ball.possessor != 0:
                return True
        return False
    assert stolen(lambda s, c_, t: None)
    assert not stolen(lambda s, c_, t: setattr(c_, "idx", 0))               # GK carrier
    assert not stolen(lambda s, c_, t: setattr(t, "idx", 0))                # GK taker
    assert not stolen(lambda s, c_, t: setattr(s, "kickoff_wait", 5))       # kick-off taker window
    assert not stolen(lambda s, c_, t: setattr(s, "kickoff_age", 10))
    assert not stolen(lambda s, c_, t: setattr(c_, "shot_windup", 5))
    assert not stolen(lambda s, c_, t: setattr(c_, "post_frames", 5))       # fallen carrier
    assert not stolen(lambda s, c_, t: setattr(t, "post_frames", 5))
    assert not stolen(lambda s, c_, t: setattr(t, "tackle_frames", 5))      # taker in a (4,3) clip
    assert not stolen(lambda s, c_, t: setattr(t, "slide_frames", 5))       # taker in a lunge
    assert not stolen(lambda s, c_, t: setattr(s, "play_mode", "KICK_OFF"))
