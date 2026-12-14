"""Reference-state seeding for the k-step fidelity metric.
`Frame` / `Capture` hold a flattened sequence of match states; `seed_state` builds a CE
`MatchState` from one frame and `ce_step` advances it by one substep (with the goal hook
that `match.run_match` applies). Used by `engine.fidelity.kstep`.
"""
from __future__ import annotations
import math
from dataclasses import dataclass, field
from . import constants as c
from . import goals as goals_mod
from . import lifecycle
from . import physics
from .behavior import DWELL as _DWELL
from .state import MatchState, Player, OPEN_PLAY
HZ = 50
@dataclass
class Frame:
    """One flattened state frame."""
    tick: int
    gt: float
    pm: int
    phase: int
    score: tuple
    bx: float
    by: float
    bh: float
    bvx: float
    bvy: float
    bvh: float
    free: bool
    poss: int          # possessor idx 0-4, -1 none
    owner: int         # owner team 0/1, -1 none
    # per player (home 0-4 then away 0-4): (x, y, vx, vy, ori, action, stamina)
    players: list = field(default_factory=list)

    @property
    def carrier(self) -> int:
        return self.owner * 5 + self.poss if self.poss >= 0 and self.owner >= 0 else -1


@dataclass
class Capture:
    name: str
    meta: list
    frames: list                 # [Frame]
    commands: list

    @property
    def formations(self) -> tuple:
        m = self.meta or []
        h = m[2] if len(m) > 3 and m[2] in c.SUPPORTED_FORMATIONS else c.DEFAULT_FORMATION
        a = m[3] if len(m) > 3 and m[3] in c.SUPPORTED_FORMATIONS else c.DEFAULT_FORMATION
        return h, a


_AI_ACTIONS = frozenset(_DWELL) | {"AdvanceToGoalWithBall"}
def seed_state(cap: Capture, fi: int, kickoff: bool = False) -> MatchState:
    """CE MatchState re-seeded from reference frame `fi` (live open play)."""
    fr = cap.frames[fi]
    st = MatchState()
    st.match_id = cap.name
    st.home_formation, st.away_formation = cap.formations
    st.phase = "live" if fr.gt < c.MATCH_SECONDS else "golden_goal"
    st.play_mode = OPEN_PLAY
    st.wire_phase = 7
    st.game_time = fr.gt
    st.clock_next = int(fr.gt) + 1
    st.score_home, st.score_away = fr.score
    st.substep = fi
    st.tick = int(fr.gt // c.DECISION_TICK_S)
    st.players = []
    for r, (x, y, vx, vy, ori, act, stam) in enumerate(fr.players):
        p = Player(idx=r % 5, team_id=r // 5, x=x, y=y, vx=vx, vy=vy, orientation=ori,
                   stamina=stam)
        p.speed = math.hypot(vx, vy)
        if act in _AI_ACTIONS:
            p.ai_action, p.ai_since = act, fi       # default-AI state already in flight
        st.players.append(p)
    b = st.ball
    b.x, b.y, b.h = fr.bx, fr.by, fr.bh
    b.vx, b.vy, b.vh = fr.bvx, fr.bvy, fr.bvh
    if fr.carrier >= 0:
        b.possessor, b.is_free, b.last_toucher = fr.carrier, False, fr.carrier
    else:
        b.possessor, b.is_free = None, True
    if kickoff:
        lifecycle.arm_kickoff(st)
    return st


def ce_step(st: MatchState) -> None:
    """One CE substep plus the goal hook match.run_match applies after each
    substep (physics.substep alone never scores). During a CE restart the
    state machine inside physics.substep runs."""
    physics.substep(st)
    if not lifecycle.restart_active(st):
        goals_mod.check_and_apply_goal(st)
