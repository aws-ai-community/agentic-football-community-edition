"""Engine constants for Agentic Football Community Edition.

Single source of truth for the engine's fixed parameters: pitch geometry, timing,
movement and ball physics, and the tuned tables used by the default AI and the
command handlers. Pitch units are on the +/-7 / +/-3.5 frame; values documented as
ASSUMPTION are placeholders that can be tuned.
"""

from __future__ import annotations

# Pitch geometry
PITCH_X: float = 7.0          # goal lines at x = ±7.0
PITCH_Y: float = 3.5          # touchlines at y = ±3.5
HALF_LINE_X: float = 0.0      # halfway line
GOAL_MOUTH_Y: float = 0.917
GOAL_MAX_H: float = 0.82

# HOME (teamId 0) attacks toward +x; AWAY (teamId 1) attacks toward -x.
HOME_TEAM_ID: int = 0
AWAY_TEAM_ID: int = 1

# Timing
DECISION_TICK_S: float = 2.0        # agents are invoked ~once every 2 seconds
DECISION_TIMEOUT_S: float = 5.0     # per-agent decision timeout; on timeout, hold last command
LIVE_DECISION_TIMEOUT_S: float = 1.9
LANDING_MARGIN_S: float = 0.1
AGENT_REPLY_CAP_S: float = 60.0
LIVE_PRODUCER_LEAD_S: float = 2.5
META_FIELD_36: int = 60
SUBSTEP_HZ: int = 50                # physics + render-snapshot rate between decisions
MATCH_SECONDS: int = 120            # regulation match length
GOLDEN_GOAL_SECONDS: int = 30       # sudden-death extension; ends on next goal, else draw at 150
LAST_30_START_S: float = 90.0
LAST_30_COUNTDOWN: float = 30.0
WIRE_PHASE_LAST_30: int = 9
MATCH_MAX_SECONDS: int = MATCH_SECONDS + GOLDEN_GOAL_SECONDS  # 150 absolute cap
PRE_MATCH_COUNTDOWN_S: int = 30

# Derived
SUBSTEP_DT_S: float = 1.0 / SUBSTEP_HZ          # 0.02s per physics sub-step
SUBSTEPS_PER_TICK: int = int(round(DECISION_TICK_S * SUBSTEP_HZ))  # 100 sub-steps per decision tick

# Stamina (0..1 internally; fully restored for all players after any goal)
STAMINA_MAX: float = 1.0
STAMINA_MIN: float = 0.0
STAMINA_START: float = 1.0          # players start fully rested
STAMINA_DRAIN_PER_S_SPRINT: float = 0.165
STAMINA_REGEN_PER_S: float = 0.15
STAMINA_TACKLE_COST: float = 0.3             # a tackle attempt drops stamina ~0.3

# Movement and ball physics (pitch units per second)
PLAYER_WALK_SPEED: float = 1.0        # u/s
PLAYER_SPRINT_SPEED: float = 1.5      # u/s
PLAYER_ACCEL_PER_FRAME: float = 0.2   # max speed change per 20 ms frame (10 u/s^2)
PLAYER_TURN_MAX_DEG: float = 14.4     # max heading change per frame (720 deg/s)
TURN_FIRST_DIST: float = 1.0         # within this of the target ...
TURN_FIRST_DEG: float = 20.0          # ... no speed while heading is this far off (stops orbiting)
PLAYER_BOUND_X: float = 6.4           # players clamp to |x| <= 6.4, |y| <= 3.6
PLAYER_BOUND_Y: float = 3.6
PLAYER_SPEED_MAX: float = 6.0
BALL_SPEED_MAX: float = 15.0
# Ball physics
BALL_ROLL_FLOOR: float = 2.93
BALL_ROLL_DECEL: float = 3.75         # u/s^2 (0.075 u/s per frame), only on the ground below ROLL_MAX_SPEED
BALL_ROLL_MAX_SPEED: float = 6.5
BALL_ROLL_MAX_H: float = 0.25
BALL_GRAVITY: float = 9.8
BALL_FLOOR_H: float = 0.143
BALL_RESTITUTION: float = 0.25
BALL_WALL_Y: float = 3.6              # side wall
BALL_WALL_X: float = 6.6              # end wall outside the posts
BALL_BACKSTOP_X: float = 7.2          # behind the goal mouth (over-the-bar balls)
# Possession and tackles
POSSESSION_RADIUS: float = 1.5
POSSESSION_RADIUS_OPP: float = 1.0
POSSESSION_RADIUS_BLIP: float = 2.0
BLIP_FREEZE_FRAMES: int = 6             # the toucher stops for this many frames
POSSESSION_RADIUS_SLOW: float = 1.5
SLOW_BALL_SPEED: float = 1.0
OUTFIELD_MAX_ACQ_SPEED: float = 10.0
GK_CATCH_RADIUS: float = 1.3
SHOT_MIN_SPEED: float = 10.0          # shot speed threshold for GK handling
GK_SAVE_PCT: int = 45
POSSESSION_MAX_H: float = 0.82        # lofted balls above this pass over players
OPP_LOCKOUT_FRAMES: int = 12
TEAMMATE_LOCKOUT_FRAMES: int = 8
TEAMMATE_LOCKOUT_GK_FRAMES: int = 4
KICK_COOLDOWN_FRAMES: int = 28        # frames before the kicker can re-acquire
CARRY_OFFSET: float = 0.2             # carried ball sits 0.2 ahead along orientation
CARRY_EASE: float = 0.5               # fraction of the gap to the foot closed per frame
# Slide tackle (lunge model)
SLIDE_FRAMES: int = 21
SLIDE_SPEED0: float = 6.3
SLIDE_DECEL: float = 0.3              # u/s lost per frame
SLIDE_HAZARD_BANDS: tuple = ((0.4, 8), (0.8, 25), (1.2, 70), (1.6, 120), (2.0, 140), (2.5, 140), (3.0, 60), (4.0, 20))
SLIDE_PURSUIT_DIST_MIN: float = 2.0
SLIDE_PURSUIT_DIST_MAX: float = 2.5
SLIDE_PURSUIT_TACKLER_SPEED: float = 1.4
SLIDE_PURSUIT_CARRIER_SPEED: float = 1.2
SLIDE_PURSUIT_PERMILLE: int = 183
SLIDE_COOLDOWN_FRAMES: int = 150
SLIDE_STEAL_LOGIT_BASE: float = -3.40
SLIDE_STEAL_FACE_EDGES: tuple = (0.5, 0.8, 0.95)
SLIDE_STEAL_FACE_LOGIT: tuple = (0.0, 1.02, 2.28, 2.45)
SLIDE_STEAL_SPEED_EDGES: tuple = (0.05, 0.8, 1.25)
SLIDE_STEAL_SPEED_LOGIT: tuple = (-1.46, 0.63, 0.0, -0.73)
SLIDE_STEAL_FRAME_BINS: tuple = ((1, 12, 0.205), (13, 16, 0.249), (17, 17, 0.145),
                                 (18, 20, 0.303), (21, 32, 0.098))
SLIDE_STAND_PCT: int = 75
SLIDE_STAND_FRAMES: tuple = ((16, 16, 0.30), (17, 17, 0.35), (18, 18, 0.20), (19, 24, 0.15))
SLIDE_FALL_FRAMES: tuple = ((36, 36, 0.55), (52, 52, 0.45))
SLIDE_CARRIER_FALL_STEAL_PCT: int = 54
SLIDE_CARRIER_FALL_FAIL_PCT: int = 9
# Standing tackle attempt and contact steals
TACKLE_ATTEMPT_BANDS: dict = {
    "PressureBallCarrier": ((0.2, 50), (0.4, 110), (0.6, 364), (0.8, 65)),
    "CoachPressBall": ((0.2, 150), (0.4, 250), (0.6, 405), (0.8, 470), (1.0, 338), (1.5, 856)),
}
TACKLE_ATTEMPT_SCALE_PCT: int = 125
TACKLE_ATTEMPT_COOLDOWN: int = 31
TACKLE_LEN_BINS: tuple = ((8, 12, 0.055), (13, 19, 0.031), (20, 25, 0.146), (26, 28, 0.435),
                          (29, 48, 0.058), (49, 55, 0.240), (56, 70, 0.035))
TACKLE_WIN_PCT: int = 24            # tuned value
TACKLE_WIN_BINS: tuple = ((1, 5, 0.066), (6, 10, 0.298), (11, 15, 0.165), (16, 20, 0.323),
                          (21, 25, 0.053), (26, 30, 0.012), (31, 60, 0.083))
TACKLE_WIN_TAIL: int = 5
TACKLE_MIN_FRAMES: int = 8
TACKLE_KNOCK_PCT: int = 38            # tuned value
TACKLE_KNOCK_BINS: tuple = ((1, 6, 0.25), (7, 15, 0.25), (16, 31, 0.25), (32, 55, 0.25))
TACKLE_KNOCK_TACKLER_PCT: int = 60
TACKLE_MOVE_SPEED: float = 0.4
TACKLE_LABEL_FRAMES: int = 4
CONTACT_STEAL_DIST_EDGES: tuple = (0.3, 0.5, 0.7, 1.0, 1.5, 2.0, 3.0)
CONTACT_STEAL_AGE_EDGES: tuple = (7, 30, 90)
CONTACT_STEAL_PER10K: tuple = (
    (266, 215, 132, 144, 159, 69, 10),
    (104, 44, 26, 36, 5, 1, 0),
    (32, 22, 3, 1, 0, 0, 0),
    (53, 16, 1, 0, 0, 0, 0),
)
CONTACT_STEAL_SCALE_PCT: int = 130
# Loose-ball dynamics
BUMP_AGE_FRAMES: int = 4
BUMP_PERMILLE: int = 85
CONTACT_HAZARD_BANDS: tuple = ((1.0, 8), (2.5, 6), (99.0, 4))      # (nearest opp dist <, per mille)
LOOSE_SPEED_MEAN: float = 2.8
LOOSE_SPEED_SD: float = 0.8
LOOSE_SPEED_MIN: float = 1.0
LOOSE_SPEED_MAX: float = 3.95
LOOSE_ANGLE_SD_DEG: float = 40.0
LOOSE_COOLDOWN_BASE: int = 10           # carrier cannot re-take for this many frames plus a hash-derived span (LOOSE_COOLDOWN_SPAN)
LOOSE_COOLDOWN_SPAN: int = 20
LOOSE_TAIL_PCT: int = 20               # share of bumps nobody reacts to for a further delay
LOOSE_TAIL_BASE: int = 30
LOOSE_TAIL_SPAN: int = 70
# Default-AI outfield pass
DEFAULT_PASS_BANDS: tuple = ((3.5, 0), (5.55, 7), (8.0, 20), (99.0, 30))
DEFAULT_PASS_SCALE_PCT: int = 220
DEFAULT_PASS_LABEL_FRAMES: int = 3
DEFAULT_PASS_DELAY_BINS: tuple = ((20, 26, 1.0), (27, 31, 3.0), (32, 33, 2.0))
DEFAULT_PASS_RELEASE_PCT: int = 74
DEFAULT_PASS_SPEED: float = 4.65
DEFAULT_PASS_SPEED_SD: float = 0.5
DEFAULT_PASS_RANK_PCT: tuple = (65, 25, 10)
DEFAULT_PASS_GK_PCT: int = 2
# Goalkeeper jump
GK_JUMP_DIST: float = 2.4
GK_JUMP_FRAMES: int = 10
GK_JUMP_BANDS: tuple = ((3.0, 50), (10.0, 600), (999.0, 600))     # (ball speed <, per mille)
TACKLE_VICTIM_LOCKOUT_FRAMES: int = 50
TACKLE_VICTIM_SUCCESS_PCT: int = 3
BALL_PLAYER_CONTACT_RADIUS: float = 0.4
BALL_PLAYER_RESTITUTION: float = 0.25
BALL_PLAYER_MIN_APPROACH: float = 0.5   # min approaching normal speed to count as a bounce
# Default-AI shot
DEFAULT_SHOOT_RANGE: float = 5.55
DEFAULT_SHOOT_PERMILLE: int = 36
DEFAULT_SHOOT_WINDUP_FRAMES: int = 24
DEFAULT_SHOOT_SPEED: float = 5.1
DEFAULT_SHOOT_VH: float = 0.38
DEFAULT_SHOOT_AIM_MEAN: float = 0.3
DEFAULT_SHOOT_AIM_SD: float = 1.4
# Command-driven strikes
SHOT_SPEED_BASE: float = 5.9            # shot speed = BASE + PER_POWER * power
SHOT_SPEED_PER_POWER: float = 9.4
SHOT_VH_FLAT: float = 3.56              # vertical speed for CENTER / bottom aims
SHOT_VH_LOFT: float = 5.15              # vertical speed for top aims
SHOT_CENTER_AIM_SD: float = 0.44        # CENTER aim spread on the goal line
SHOT_CORNER_Y: float = 2.8              # corner aim target y (+/-)
SHOT_WINDUP_FRAMES: int = 23
SHOT_HELD_FRAMES: int = 5
SHOT_NEAR_DIST: float = 10.0
SHOT_COMMIT_HELD_PCT: int = 93
SHOT_COMMIT_NEAR_PCT: int = 68
SHOT_COMMIT_FAR_PCT: int = 25
SHOT_LABEL_FRAMES: int = 3              # frames the shoot label is shown before release
PASS_GROUND_BASE: float = 3.47          # ground pass speed = BASE + PER_DIST * dist
PASS_GROUND_PER_DIST: float = 0.17
PASS_THROUGH_BASE: float = 2.99         # through pass speed = BASE + PER_DIST * dist
PASS_THROUGH_PER_DIST: float = 0.26
PASS_GROUND_VH: float = 0.22
PASS_THROUGH_VH: float = 0.25
PASS_WINDUP_FRAMES: int = 28
GK_KICK_SPEED: float = 9.51             # GK_DISTRIBUTE KICK speed
GK_KICK_VH: float = 3.09
GK_WINDUP_FRAMES: int = 5
# Strike pose clock
STRIKE_POSE_DELAY: int = 3
STRIKE_CLIP_SHORT: int = 52
STRIKE_CLIP_LONG: int = 81
STRIKE_CLIP_LONG_PCT: int = 48
GK_STRIKE_START_AGE: int = 32           # GK ball_age at which its strike pose starts
GK_HOLD_POSE_FRAMES: int = 29           # GK carrier shows the hold pose while ball_age <= this
GK_CLIP_HOME: int = 52
GK_CLIP_AWAY: int = 73
GK_AIM_ERR_MEDIAN_DEG: float = 1.4
# Goalkeeper hold timer and distribution
GK_HOLD_BASE_HOME: int = 49
GK_HOLD_BASE_AWAY: int = 59
GK_HOLD_SD: float = 1.7
GK_HOLD_CLIP: int = 5
GK_TARGET_RANK_PCT: tuple = (65, 23, 6, 6)   # default kick: nearest, 2nd, 3rd, 4th nearest teammate
FLASH_LABEL_FRAMES: int = 3
POST_RELEASE_DWELL_MIN: int = 6
POST_RELEASE_DWELL_SPAN: int = 13
POST_SLIDE_DWELL_MIN: int = 3
POST_SLIDE_DWELL_SPAN: int = 13
# Kick-off and command semantics
KICKOFF_WAIT_FRAMES: int = 31           # kick-off taker waits this many frames after go-live (default)
KICKOFF_WAIT_FRAMES_HOME: int = 22
FOLLOW_DISTANCE_SLACK: float = 0.2
KICKOFF_TABLE_FRAMES: int = 200       # kick-off follow-through action table (kickoff_table.py)
KICKOFF_SCRIPT_FRAMES: int = 75        # kick-off movement script (waypoints) runs this long after go-live
RECEIVE_FREEZE_FRAMES: int = 14        # a pass receiver stands still this many frames after taking it
KICKOFF_PASS_SPEED: float = 4.13        # then passes backward at this speed (u/s)
KICKOFF_PASS_BACK: float = 3.65         # (attack-relative) backward component
MOVE_TO_ARRIVE: float = 0.88            # MOVE_TO run ends within this of the target
MARK_GOALSIDE: float = 2.5
PRESS_ACCEPT_HOLDERS: tuple[str, ...] = ("opp",)
PRESS_END_HAZARD: float = 0.019
INTERCEPT_ACCEPT_HOLDERS: tuple[str, ...] = ("free", "opp")
GK_THROW_SLOW_SPEED: float = 5.0        # planar u/s of the slow throw
GK_THROW_SLOW_P: float = 0.36           # tuned value
TACKLE_RADIUS: float = 0.6
INTERCEPT_RADIUS: float = 0.8

# Team / player structure
PLAYERS_PER_TEAM: int = 5
GK_PLAYER_ID: int = 0               # player id 0 is always the goalkeeper

# Supported formations (4 outfield players; sum to 4). Default = 1-2-1.
SUPPORTED_FORMATIONS: tuple[str, ...] = (
    "1-0-3", "1-1-2", "1-2-1", "2-0-2", "2-1-1", "3-0-1", "1-1-1-1", "4-0-0",
)
DEFAULT_FORMATION: str = "1-2-1"

COMMAND_TYPES: tuple[str, ...] = (
    "MOVE_TO", "FOLLOW_PLAYER", "SHOOT", "PASS", "GK_DISTRIBUTE",
    "PRESS_BALL", "MARK", "INTERCEPT", "SLIDE_TACKLE",
    "SET_STANCE", "CLEAR_OVERRIDE", "RESET",
)
SHOT_AIM_LOCATIONS: tuple[str, ...] = ("TL", "TR", "BL", "BR", "CENTER")
STANCES: tuple[str, ...] = ("Balanced", "Attacking", "Defensive")  # SET_STANCE 0/1/2

# Scoring (3/1/0). Configurable default.
POINTS_WIN: int = 3
POINTS_DRAW: int = 1
POINTS_LOSS: int = 0

_FORBIDDEN_PITCH_VALUES = (55.0, 35.0)  # not valid pitch values — never use these

# Restart choreography
RESTART_RESET_FRAME: int = 104
RESTART_PREKICK_FRAME: int = 555
RESTART_PREKICK_FRAMES: int = 153     # phase 5 length (COUNTDOWN [5,3]..[5,1]) then [7,0]
RESTART_CD_2_FRAME: int = 52          # COUNTDOWN [5,2] offset inside phase 5
RESTART_CD_1_FRAME: int = 105         # COUNTDOWN [5,1] offset inside phase 5
RESTART_DECEL_PER_FRAME: float = 0.2  # u/s shed per frame while players stop
HOME_KICKOFF_BALL = (-0.8, 0.0)
KICKER_IDX: int = 4
KICKER_SPOT_Y: float = 0.5            # kicker at (0, -0.5) home / (0, +0.5) away
KICKER_BALL_DX: float = 0.053
KICKER_BALL_DY: float = 0.472
GOLDEN_INTRO_FRAMES: int = 195        # phase 10
FULLTIME_FRAMES: int = 393            # phase 11
FULLTIME_COUNTDOWN_S: float = 10.0
GOAL_NET_X: float = 7.05              # ball rests in the net after a goal
