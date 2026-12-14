"""Emit the bot-team build specs + registrations as a JSON artifact the CDK
stack reads at synth time (Task 4.1 → 4.2 hand-off).

Writes `infrastructure/bot-teams.generated.json`:
  { "build_specs": [...15...], "registrations": [...3...] }

Source paths are emitted **relative to the infrastructure/ dir** so the CDK
asset bundling resolves them regardless of the machine. Run:
  python3 lambda/bots/generate.py
"""

from __future__ import annotations

import json
import os

from . import manifest as B

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_CE_REPO_ROOT = os.path.abspath(os.path.join(_THIS_DIR, "..", ".."))
_INFRA_DIR = os.path.join(_CE_REPO_ROOT, "infrastructure")
OUTPUT_PATH = os.path.join(_INFRA_DIR, "bot-teams.generated.json")


def _relativise(specs: list[dict]) -> list[dict]:
    """Replace absolute source/lib dirs with paths relative to infrastructure/."""
    out = []
    for s in specs:
        s = dict(s)
        s["source_dir_rel"] = os.path.relpath(s["source_dir"], _INFRA_DIR)
        s["lib_dir_rel"] = os.path.relpath(s["lib_dir"], _INFRA_DIR)
        del s["source_dir"], s["lib_dir"]      # absolute paths are machine-specific
        out.append(s)
    return out


def build_artifact() -> dict:
    specs = B.generate_build_specs()
    return {
        "build_specs": _relativise(specs),
        "registrations": B.team_registrations(specs),
        "count": len(specs),
    }


def main() -> None:
    artifact = build_artifact()
    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        json.dump(artifact, f, indent=2)
        f.write("\n")
    print(f"wrote {artifact['count']} build specs -> {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
