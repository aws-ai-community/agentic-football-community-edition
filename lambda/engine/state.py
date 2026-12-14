"""Engine domain state model (canonical internal representation).

Everything works on the canonical ±7 / ±3.5 pitch (see constants.py). Boundary
conversions to the agent payload (Task 3.1) and the Unity render protocol
(hub/protocol.py) happen at the edges, never in the core.

Play modes:
KICK_OFF / OPEN_PLAY / FREE_KICK / GOAL / RESETTING.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from . import constants as c


# Play-mode strings the agent payload uses (agents read this string).
KICK_OFF = "KICK_OFF"
OPEN_PLAY = "OPEN_PLAY"
FREE_KICK = "FREE_KICK"
GOAL = "GOAL"
RESETTING = "RESETTING"


@dataclass
class Player:
    """One player. Positions/velocities are on the ±7 / ±3.5 pitch."""
    idx: int                       # 0..4 (0 = GK)
    team_id: int                   # 0 = HOME, 1 = AWAY
    x: float
    y: float
    vx: float = 0.0
    vy: float = 0.0
    orientation: float = 0.0
    stamina: float = c.STAMINA_START   # 0..1
    is_sprinting: bool = False
    speed: float = 0.0
    current_action: str = "IDLE"
    last_action: str = "Stay"
    # Movement intent resolved from commands (Task 3.5) and read by physics
    # (Task 3.4). move_target = (x, y) on the ±7/±3.5 frame; follow_target =
    # (team_id, idx) to track live. Only one is honoured (move_target wins).
    move_target: Optional[tuple[float, float]] = None
    follow_target: Optional[tuple[int, int]] = None
    stance: str = "Balanced"
    # frames left before this player may re-acquire the ball after kicking it
    # (or losing it to a tackle), and before it may attempt another tackle.
    kick_cooldown: int = 0
    tackle_cooldown: int = 0
    slide_frames: int = 0          # frames left in a slide tackle (0 = not sliding)
    slide_dir: tuple = (0.0, 0.0)  # unit vector of the lunge
    slide_target: int = -1         # index (in state.players) of the carrier being slid at
    slide_win: bool = False        # steal outcome, rolled at the slide start
    slide_clock: int = 0           # frames since the lunge start (counts while a steal is pending)
    slide_steal_at: int = 0        # lunge offset (frames) at which a winning slide takes the ball
    slide_fall_at: int = 0         # lunge offset at which the carrier of a FAILED slide falls
    tackle_frames: int = 0
    tackle_age: int = 0            # frames since the attempt started (0 = no attempt)
    tackle_target: int = -1        # index (in state.players) of the carrier he tackles
    tackle_win_at: int = 0         # attempt offset at which a winning attempt takes the ball (0 = none)
    tackle_knock_at: int = 0       # attempt offset at which the carrier is knocked off the ball (0 = none)
    tackle_wait: int = 0           # frames until the next attempt may start
    post_frames: int = 0           # frames left standing still / on the ground after a lunge
    post_kind: str = ""            # "stand" | "fall" while post_frames > 0 (snapshot "pose")
    tackle_lockout: int = 0        # just lost the ball to a tackle: his tackles rarely succeed
    ball_age: int = 0              # consecutive frames carrying the ball
    shot_windup: int = 0           # default-AI ShootAtGoal wind-up frames left
    pass_windup: int = 0           # default-AI PassToTeammate frames left before the ball leaves
    pass_label: int = 0            # PassToTeammate label frames still to show
    pass_release: bool = False
    strike_kind: str = ""
    strike_age: int = 0            # frames since the clip started (wind-up start)
    strike_rel: int = -1           # strike_age at the release (-1 = not released yet)
    strike_total: int = 0
    dive_frames: int = 0           # GoalkeeperJump label frames left (snapshot pose 'dive')
    # Layer-2 hysteresis (behavior.py): current default-AI action, the substep it
    # began, and the stamina-gated sprint latch.
    ai_action: str = ""
    ai_since: int = 0
    sprint_ok: bool = True
    pending: Optional[tuple] = None
    gk_release_at: int = 0
    flash_label: str = ""          # label shown for flash_frames frames after a strike
    flash_frames: int = 0
    start_pose: bool = False       # shot label began on a pick-up (ball held < SHOT_HELD_FRAMES): wire pose (0,15)
    label_hold_until: int = 0      # substep until which the pre-release default label persists (post-release dwell)
    gk_hold: bool = False          # GK arrived at its shadow target and holds (hysteresis)
    blip_freeze: int = 0           # frames a toucher of a rolling pass stands still
    recv_freeze: int = 0           # frames a pass receiver stands still after taking the ball
    windup: int = 0                # frames left before a pending strike releases
    windup_cmd: Optional[tuple] = None
    coach_label: str = ""          # renderer label while a Coach* command steers the player
    move_arrive: bool = False      # MOVE_TO ends on arrival (within MOVE_TO_ARRIVE)
    mark_target: Optional[tuple[int, int]] = None   # MARK: (team_id, idx) of the marked player
    follow_distance: Optional[float] = None         # FOLLOW_PLAYER: stand this far from the target (None = on top of it)
    press_active: bool = False     # PRESS_BALL running: chases the live ball until the geometric end (physics._target_for)

    @property
    def agent_id(self) -> str:
        return f"agentId_{self.idx}"

    @property
    def team_code(self) -> str:
        return "home" if self.team_id == c.HOME_TEAM_ID else "away"

    @property
    def is_gk(self) -> bool:
        return self.idx == c.GK_PLAYER_ID


@dataclass
class Ball:
    x: float = 0.0
    y: float = 0.0
    vx: float = 0.0
    vy: float = 0.0
    # vertical axis (wire "h"): rests at BALL_FLOOR_H, gravity applies in flight
    h: float = c.BALL_FLOOR_H
    vh: float = 0.0
    is_free: bool = True
    # index into MatchState.players of the possessor, or None when loose
    possessor: Optional[int] = None
    # per-shot GK outcome (None = not set yet); reset on every launch/pickup
    gk_save: Optional[bool] = None
    blip_by: int = -1              # player whose 1.5-2.0 touch already stopped him for this ball
    # index of the last player who held the ball (goal attribution / summary)
    last_toucher: Optional[int] = None
    target: Optional[int] = None
    release_age: int = 10_000      # frames since the last strike left a foot

    def possessor_agent_id(self, players: list["Player"]) -> Optional[str]:
        if self.possessor is None or not (0 <= self.possessor < len(players)):
            return None
        return players[self.possessor].agent_id


@dataclass
class MatchState:
    """Full mutable match state at a moment in time."""
    tick: int = 0                  # decision tick (increments each ~2s)
    substep: int = 0               # 50 Hz sub-step within the match
    game_time: float = 0.0         # seconds of match time elapsed (0 during pre-kickoff)
    play_mode: str = KICK_OFF
    mode_team_id: Optional[int] = None
    score_home: int = 0
    score_away: int = 0
    ball: Ball = field(default_factory=Ball)
    players: list[Player] = field(default_factory=list)   # 10 players: home 0-4, then away 0-4
    # coach-chat lines per team: {team_id: [ {..line..}, ... ]}
    team_chat: dict[int, list] = field(default_factory=lambda: {0: [], 1: []})
    countdown: float = 0.0         # pre-kickoff / restart countdown seconds
    phase: str = "pre_kickoff"     # pre_kickoff | live | golden_goal | ended
    home_formation: str = c.DEFAULT_FORMATION   # used to reset after a goal
    away_formation: str = c.DEFAULT_FORMATION
    goals: list = field(default_factory=list)   # ordered goal events (Task 3.6/3.7)
    autonomous_behavior: bool = True
    # --- restart / interlude state machine (lifecycle.py) -------------------
    # restart_kind: None (live) | "goal" | "golden_intro" | "fulltime". While set,
    # physics.substep runs lifecycle.advance_restart instead of normal play and
    # the match clock (game_time) is frozen. restart_frame counts sub-steps since
    # the interlude began (the goal frame itself is frame 0).
    restart_kind: Optional[str] = None
    restart_frame: int = 0
    restart_team: int = 0          # team that kicks off after the restart
    restart_final: bool = False    # golden goal: restart window leads to full time
    wire_phase: int = 7            # wire `phase` field (5 pre-kickoff, 7 play, 10, 11)
    match_over: bool = False
    kickoff_wait: int = 0          # frames until the kicker's backward kick-off pass
    kickoff_kicker: Optional[int] = None   # index into players of the kick-off taker
    kickoff_team: int = -1         # team taking the current kick-off (-1 none)
    kickoff_recv: int = -1         # index into players of the kick-off pass receiver (-1 none)
    kickoff_age: int = 10_000      # frames since go-live of that kick-off (script window)
    halt_tick: bool = False        # ask run_decision_tick to stop at this sub-step
    match_id: str = ""             # seeds the first-kickoff coin toss
    last30_entered: bool = False   # wire phase 9 (final 30 s) already entered this match
    clock_next: int = 1            # next whole game-second for the 1 Hz clock event
    # wire events raised this sub-step ({"type": goal|go_live|countdown|summary});
    # drained into the snapshot by match.snapshot.
    events: list = field(default_factory=list)

    def team_players(self, team_id: int) -> list[Player]:
        return [p for p in self.players if p.team_id == team_id]

    def player(self, team_id: int, idx: int) -> Optional[Player]:
        for p in self.players:
            if p.team_id == team_id and p.idx == idx:
                return p
        return None

    @property
    def score(self) -> dict:
        return {"home": self.score_home, "away": self.score_away}
