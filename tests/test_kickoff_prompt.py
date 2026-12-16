"""Exact-line and count pins for the story-to-done kickoff prompt asset (SKL-389)."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = ROOT / "skills" / "story-to-done"
ASSET = SKILL_DIR / "assets" / "kickoff-prompt.md"
SKILL = SKILL_DIR / "SKILL.md"

CADENCE_MINUTES = 12

CALLER_LINE = "Start the session in Lite mode where the session offers one, then paste the block below."
POINTER = "assets/kickoff-prompt.md"

RUN_SENTENCE = "Run story-to-done for <story-id>."
CADENCE_SENTENCE = (
    f"Batch your waits; make one progress check per {CADENCE_MINUTES}-minute window, not several."
)
DEFAULT_SENTENCE = "This is the default cadence for such a story."
ROLE_REQUIREMENT = "a senior engineer and at least one QA agent"
SCOPE_SENTENCE = (
    f"An orchestration-heavy story is a run of this skill that spawns {ROLE_REQUIREMENT}; the poll "
    "covers routine checks where a role runs in the background, so handle a handback without "
    "waiting for the next routine poll."
)
DEADLINE_SENTENCE = "The wait bounds and deadlines in references/interim-handbacks.md are unchanged."
EXPECTED_BLOCK = "\n".join(
    (RUN_SENTENCE, CADENCE_SENTENCE, DEFAULT_SENTENCE, SCOPE_SENTENCE, DEADLINE_SENTENCE)
)
EXPECTED_ASSET = f"{CALLER_LINE}\n\n```\n{EXPECTED_BLOCK}\n```\n"

POINTER_SENTENCE = (
    f"For an orchestration-heavy run - one that spawns {ROLE_REQUIREMENT} - Lite mode plus the "
    f"{CADENCE_MINUTES}-minute batched-poll cadence is the default, and "
    f"[{POINTER}]({POINTER}) holds the caller prompt that starts it."
)


def section(text: str, heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\s*$", text, re.MULTILINE)
    assert match, f"missing section: {heading}"
    rest = text[match.end():]
    following = re.search(r"^## ", rest, re.MULTILINE)
    return rest[: following.start()] if following else rest


def test_caller_line_is_the_first_line_and_sits_outside_the_block() -> None:
    text = ASSET.read_text(encoding="utf-8")
    assert text.splitlines()[0] == CALLER_LINE
    assert text.count(CALLER_LINE) == 1


def test_the_asset_is_the_caller_line_and_exactly_one_block() -> None:
    assert ASSET.read_text(encoding="utf-8") == EXPECTED_ASSET


def test_the_block_respects_the_line_and_word_ceilings() -> None:
    assert len(EXPECTED_BLOCK.splitlines()) <= 5
    assert len(EXPECTED_BLOCK.split()) <= 80
    assert EXPECTED_BLOCK in ASSET.read_text(encoding="utf-8")


def test_the_block_is_exactly_the_required_instructions_in_order() -> None:
    lines = ASSET.read_text(encoding="utf-8").splitlines()
    assert lines[3:-1] == EXPECTED_BLOCK.splitlines()


def test_the_cadence_figure_is_pinned_both_ways() -> None:
    text = ASSET.read_text(encoding="utf-8")
    assert CADENCE_MINUTES == 12
    assert f"{CADENCE_MINUTES}-minute" in text
    assert "12-minute" in text


def test_the_skill_points_at_the_asset_and_states_the_default_outside_the_steps() -> None:
    text = SKILL.read_text(encoding="utf-8")
    kickoff_lines = [line for line in section(text, "Kickoff prompt").splitlines() if line.strip()]
    assert kickoff_lines == [POINTER_SENTENCE]
    assert text.count(POINTER) == 2
