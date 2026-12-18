"""Vendoring checks for the delegated merge-approval handshake."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = json.loads((ROOT / "skills.json").read_text())
SKILLS = ROOT / "skills"


def test_both_skills_compose_the_handshake() -> None:
    for skill in ("engineering-workflow", "persona-staff-engineer"):
        assert "merge-approval" in MANIFEST["skills"][skill], skill


def test_every_skill_that_carries_a_normative_carve_out_ships_the_handshake() -> None:
    # shared/github.md and shared/code-review.md point at the handshake, so a skill vendoring
    # either one without it carries a dangling reference.
    missing = []
    for refs in sorted(SKILLS.glob("*/references")):
        carries_carve_out = (refs / "github.md").is_file() or (refs / "code-review.md").is_file()
        if carries_carve_out and not (refs / "merge-approval.md").is_file():
            missing.append(refs.parent.name)
    assert not missing, missing
