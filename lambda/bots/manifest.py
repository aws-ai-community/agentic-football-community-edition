"""Task 4.1 — bot-team import manifest → 15 AgentCore runtime build specs.

The 3 bundled bot teams live in the sample-agents repo:
  <parent of this repo>/sample-ai-possibilities/agentic-football-sample-agents/
    ai-team-strands-balanced/
    ai-team-strands-extremely-aggressive/
    ai-team-strands-extremely-defensive/

Each team is 5 per-position agents (GK + DEF + MID + FWD1 + FWD2 = player ids
0..4), each its own AgentCore runtime. So 3 teams × 5 = **15 runtimes**.

This module produces the deploy **build specs** the CDK pipeline (Task 4.2)
loops over. Each spec is a plain dict (JSON-serialisable) with everything the
CodeBuild→ECR→AgentCore step needs for one runtime:

  {
    "team_key", "team_name", "style", "formation",   # team-level
    "player_idx", "position", "model_id",            # player-level
    "runtime_name",                                  # unique AgentCore name
    "source_dir",                                    # agent source (contains src/main.py)
    "lib_dir",                                        # shared lib to inject
    "entrypoint",                                    # src/main.py
    "observability_enabled": False,                  # OTEL OFF by default (Req 10.2)
  }

Each bot team's formation is set to match its style (Req 5.1.5): a defensive team
lines up with two defenders, an aggressive team with two forwards, and the
balanced team plays the neutral default. All chosen formations are in the
engine's SUPPORTED_FORMATIONS.

Nothing here touches AWS — it only describes what to build, so it is fully
unit-testable offline. `generate_build_specs()` is the entry point.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, asdict, field
from typing import Optional


# ---------------------------------------------------------------------------
# Where the sample agents live (repo-relative; overridable for tests/CI).
# lambda/bots/manifest.py -> repo root is two levels up; the sample agents repo is its sibling.
# ---------------------------------------------------------------------------
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_CE_REPO_ROOT = os.path.abspath(os.path.join(_THIS_DIR, "..", ".."))          # .../agentic-football-community-edition
_AWS_AI_COMMUNITY = os.path.abspath(os.path.join(_CE_REPO_ROOT, ".."))         # .../aws-ai-community

DEFAULT_SAMPLE_AGENTS_ROOT = os.path.join(
    _AWS_AI_COMMUNITY, "sample-ai-possibilities", "agentic-football-sample-agents"
)

# The 5 per-position agent sub-directories, in player-id order (0 = GK).
PLAYER_DIRS: tuple[tuple[int, str, str], ...] = (
    # (player_idx, position label, agent sub-directory)
    (0, "GK", "ai-gk"),
    (1, "DEF", "ai-def"),
    (2, "MID", "ai-mid"),
    (3, "FWD1", "ai-fwd1"),
    (4, "FWD2", "ai-fwd2"),
)

# Model tier per position (matches the sample agents' main.py).
POSITION_MODEL: dict[int, str] = {
    0: "us.amazon.nova-micro-v1:0",   # GK
    1: "us.amazon.nova-lite-v1:0",    # DEF
    2: "us.amazon.nova-pro-v1:0",     # MID
    3: "us.amazon.nova-micro-v1:0",   # FWD1
    4: "us.amazon.nova-lite-v1:0",    # FWD2
}


@dataclass(frozen=True)
class BotTeam:
    """One bundled bot team + its style-driven formation."""
    key: str            # short id used in runtime names (e.g. "balanced")
    name: str           # display name shown as an opponent
    style: str          # balanced | aggressive | defensive
    formation: str      # must be in engine SUPPORTED_FORMATIONS
    source_subdir: str  # team directory under the sample-agents root


# Formation is chosen to reflect each team's style (Req 5.1.5):
#   balanced   -> 1-2-1 (neutral default: 1 GK, 2 DEF, 1 MID, 1 FWD... 4 outfield)
#   aggressive -> 1-1-2 (two forwards; commit forward)
#   defensive  -> 2-1-1 (two defenders; sit deep)
BOT_TEAMS: tuple[BotTeam, ...] = (
    BotTeam(
        key="balanced",
        name="Strands Balanced FC",
        style="balanced",
        formation="1-2-1",
        source_subdir="ai-team-strands-balanced",
    ),
    BotTeam(
        key="aggressive",
        name="Strands Attackers",
        style="aggressive",
        formation="1-1-2",
        source_subdir="ai-team-strands-extremely-aggressive",
    ),
    BotTeam(
        key="defensive",
        name="Strands Defenders",
        style="defensive",
        formation="2-1-1",
        source_subdir="ai-team-strands-extremely-defensive",
    ),
)


def runtime_name(team_key: str, position: str) -> str:
    """Unique, DNS/AgentCore-safe runtime name, e.g. af_bot_balanced_gk."""
    return f"af_bot_{team_key}_{position.lower()}"


def generate_build_specs(sample_agents_root: Optional[str] = None) -> list[dict]:
    """Produce the 15 runtime build specs (3 teams × 5 players).

    `sample_agents_root` defaults to the sibling sample-agents repo; override it
    for tests or a vendored copy. Paths are returned as-is (absolute when the
    default root is used) so the pipeline can locate the agent source.
    """
    root = sample_agents_root or DEFAULT_SAMPLE_AGENTS_ROOT
    lib_dir = os.path.join(root, "lib")
    specs: list[dict] = []
    for team in BOT_TEAMS:
        team_dir = os.path.join(root, team.source_subdir)
        for player_idx, position, agent_subdir in PLAYER_DIRS:
            source_dir = os.path.join(team_dir, agent_subdir)
            specs.append({
                "team_key": team.key,
                "team_name": team.name,
                "style": team.style,
                "formation": team.formation,
                "player_idx": player_idx,
                "position": position,
                "model_id": POSITION_MODEL[player_idx],
                "runtime_name": runtime_name(team.key, position),
                "source_dir": source_dir,
                "lib_dir": lib_dir,
                "entrypoint": "src/main.py",
                # OTEL/observability OFF by default (Req 10.2 / design cost section).
                "observability_enabled": False,
            })
    return specs


def team_registrations(build_specs: Optional[list[dict]] = None) -> list[dict]:
    """Collapse the build specs into the 3 opponent-team registration records.

    Each record is what the data layer (Task 5.1/5.2) stores so a bot team shows
    up as a selectable AI opponent: name, style, formation, is_ai_team, and the
    5 runtime names (ARNs are filled in post-deploy by the pipeline, Task 4.2).
    """
    specs = build_specs if build_specs is not None else generate_build_specs()
    by_team: dict[str, dict] = {}
    for s in specs:
        reg = by_team.setdefault(s["team_key"], {
            "team_key": s["team_key"],
            "name": s["team_name"],
            "style": s["style"],
            "formation": s["formation"],
            "is_ai_team": True,
            "players": [None] * 5,          # slot per player idx 0..4
        })
        reg["players"][s["player_idx"]] = {
            "player_idx": s["player_idx"],
            "position": s["position"],
            "runtime_name": s["runtime_name"],
            "model_id": s["model_id"],
        }
    # stable order: balanced, aggressive, defensive (definition order)
    order = {t.key: i for i, t in enumerate(BOT_TEAMS)}
    return sorted(by_team.values(), key=lambda r: order.get(r["team_key"], 99))
