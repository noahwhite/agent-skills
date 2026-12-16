"""SKL-27: engineers never change acceptance criteria or ship skips keyed on another story; two exits only."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHARED = ROOT / "shared"
SKILLS = ROOT / "skills"

AC1_RULE = (
    "Only the product owner or the refinement process adds, moves, or rewords acceptance criteria on any story.",
    'An implementing engineer never adds an AC to any story, never moves its own unmet AC onto another story, '
    'never rewords an AC, never records its own "accepted deviation", and never accepts an AC as met by any means '
    'other than the completion tick in "Completion (AC and DoD checkboxes)".',
)
AC1_CARVE_OUT = (
    'Ticking an AC box after observing the behaviour in the deployed environment, per "Completion (AC and DoD checkboxes)", '
    "is the verification record and not an AC change.",
    "The two edits this section already directs remain permitted and are not engineer-added scope: amending one criterion "
    "with a dated note when a deployment-review finding reopens that same story, and deleting the later-environment lines "
    "the user has decided not to promote.",
    "Neither licence extends to another story, and neither lets an engineer reword a criterion it cannot meet "
    "or use a dated note to make an unmet criterion pass.",
)
AC2_RULE = (
    "Code never carries skips, pending lists, or exemptions keyed on another story landing later "
    '(for example "skip if directory X is absent" or an exemption entry naming another tracker story\'s key).'
)
AC2_SEQUENCING = (
    "A story that needs another story's artifact is blocked by that story; "
    "a guard spanning several stories' files belongs in a story blocked by all of them.",
    "The only exceptions allowed are permanent exemptions that depend on no other story and carry a comment stating why; "
    'that allowance covers test, lint, and build exemptions and does not relax "Do not hide failures".',
)
EXITS = (
    "An engineer who meets a scope limit has only two permitted responses, the two exits below.",
    "Exit one, a refinement proposal: a downstream requirement the engineer discovers is posted as a comment on the target "
    'story headed "Refinement proposal (not an AC)" and listed in its handback (the completion summary, in `engineering-workflow`).',
    "Exit two, blocked: when an AC cannot be met or the work needs another story's artifact, the engineer stops and reports "
    "itself blocked, naming the story that supplies the precondition or, where no story does, the criterion and why it cannot "
    "be met so the product owner can re-refine it, and the story moves to `profile.tracker.states.blocked`.",
    "The engineer makes that move where it has tracker write access, and otherwise states in its handback that the move is required.",
    "A proposal never substitutes for blocking when a current AC cannot be met.",
)
AC7_RULE = (
    "An AC that requires another story's output (an artifact, credential, stack, or behaviour that story delivers) "
    "requires a formal blocked-by relation to that story.",
    'The template DoR box "No blocking stories, no unresolved external dependencies, and no other story already owns this scope" '
    "stays unticked until that relation exists and the blocker is in `profile.tracker.states.done`.",
    "This refines, and does not replace, the relation-graph rules above, including the dated downgrade of a blocker that does "
    "not gate the criteria from `blocks` to `related`.",
    "Before adding the relation, triage checks it creates no cycle; where it would (the other story consumes this one), "
    "the product owner or the refinement process sets the delivery order, the cross-story check moves to whichever story "
    "that order lands last, and that story gets the blocked-by relations instead.",
    "An implementing engineer never moves an acceptance criterion between stories to resolve a cycle.",
)

EXIT_POINTER = 'the only two exits are a "Refinement proposal (not an AC)" or reporting the story blocked'
LINEAR_LINK = '[references/linear.md](references/linear.md) "Acceptance criteria and scope"'
PRACTICE_LINK = '[references/engineering-practice.md](references/engineering-practice.md) "Make minimal, durable changes"'
POINTER_SKILLS = ("engineering-workflow", "story-to-done", "persona-staff-engineer", "persona-staff-devops")
BRIEF_SKILLS = ("story-to-done", "persona-staff-engineer", "persona-staff-devops")
BRIEF_PREFIX = "- The scope rule: "


def spaced(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def section(text: str, heading: str) -> str:
    assert f"\n## {heading}\n" in text, f"missing section: {heading}"
    return text.split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]


def linear_files() -> list[Path]:
    return [SHARED / "linear.md", *sorted(SKILLS.glob("*/references/linear.md"))]


def practice_files() -> list[Path]:
    return [SHARED / "engineering-practice.md", *sorted(SKILLS.glob("*/references/engineering-practice.md"))]


def skill_file(name: str) -> Path:
    return SKILLS / name / "SKILL.md"


def pointer_phrases(name: str) -> tuple[str, ...]:
    links = (LINEAR_LINK,) if name == "story-to-done" else (LINEAR_LINK, PRACTICE_LINK)
    return (EXIT_POINTER, *links)


def required_phrases() -> dict[Path, tuple[str, ...]]:
    """Every file in the guarded set and the phrases it must carry."""
    required: dict[Path, tuple[str, ...]] = {}
    for path in linear_files():
        required[path] = (*AC1_RULE, *EXITS)
    for path in practice_files():
        required[path] = (AC2_RULE, *EXITS)
    for name in POINTER_SKILLS:
        required[skill_file(name)] = pointer_phrases(name)
    required[skill_file("story-to-done")] += (AC2_RULE,)
    return required


def missing(text: str, phrases: tuple[str, ...]) -> list[str]:
    flat = spaced(text)
    return [phrase for phrase in phrases if phrase not in flat]


# ---- positive assertions -----------------------------------------------------------------------


def test_guarded_set_covers_every_source_copy_and_skill() -> None:
    required = required_phrases()
    assert len(linear_files()) >= 2, "shared/linear.md plus at least one vendored copy"
    assert len(practice_files()) >= 2
    assert all(path.is_file() for path in required)


def test_every_guarded_file_carries_its_phrases() -> None:
    gaps = {str(path.relative_to(ROOT)): gap for path, phrases in required_phrases().items() if (gap := missing(path.read_text(), phrases))}
    assert not gaps, gaps


def test_rules_sit_in_the_named_sections() -> None:
    linear = (SHARED / "linear.md").read_text()
    scope = spaced(section(linear, "Acceptance criteria and scope"))
    assert not missing(scope, (*AC1_RULE, *AC1_CARVE_OUT, *EXITS))
    assert not missing(spaced(section(linear, "Triage and Definition of Ready")), AC7_RULE)
    practice = spaced(section((SHARED / "engineering-practice.md").read_text(), "Make minimal, durable changes"))
    assert not missing(practice, (AC2_RULE, *AC2_SEQUENCING, *EXITS))


def test_triage_rule_reaches_the_product_owner_and_refinement() -> None:
    for name in ("persona-product-owner", "story-refinement"):
        assert not missing((SKILLS / name / "references" / "linear.md").read_text(), AC7_RULE), name


def test_story_to_done_vendors_linear_but_not_practice() -> None:
    refs = SKILLS / "story-to-done" / "references"
    assert (refs / "linear.md").is_file() and not (refs / "engineering-practice.md").exists()
    for name in ("persona-staff-engineer", "persona-staff-devops"):
        assert (SKILLS / name / "references" / "engineering-practice.md").is_file(), name


def brief_list(name: str) -> list[str]:
    lines = skill_file(name).read_text().splitlines()
    start = lines.index("It must include:") + 2
    end = start
    while end < len(lines) and lines[end].strip():
        end += 1
    return lines[start:end]


def test_each_brief_carries_one_scope_item_with_pointer_and_links() -> None:
    for name in BRIEF_SKILLS:
        items = [line for line in brief_list(name) if line.startswith(BRIEF_PREFIX)]
        assert len(items) == 1, name
        assert not missing(items[0], pointer_phrases(name)), name
    story_item = next(line for line in brief_list("story-to-done") if line.startswith(BRIEF_PREFIX))
    assert not missing(story_item, (AC2_RULE, AC2_SEQUENCING[0], "permanent exemptions that depend on no other story", "test, lint, and build exemptions", '"Do not hide failures"'))


def engineering_workflow_step(number: int, title: str) -> str:
    text = skill_file("engineering-workflow").read_text()
    return section(text, f"{number}. {title}")


def test_engineering_workflow_meets_the_rule_at_triage_and_self_review() -> None:
    triage = [line for line in engineering_workflow_step(1, "Triage the story").splitlines() if "scope rules" in line]
    assert len(triage) == 1 and triage[0].startswith("5. Apply the scope rules")
    assert EXIT_POINTER in triage[0] and LINEAR_LINK in triage[0] and PRACTICE_LINK in triage[0]
    assert '"Prepare the PR"' in triage[0] and '"Self-review against the acceptance criteria"' in triage[0]
    prepare = engineering_workflow_step(5, "Prepare the PR").splitlines()
    review = [line for line in prepare if line.startswith("4. Self-review against the acceptance criteria")]
    assert len(review) == 1
    assert '"Triage the story"' in review[0] and "Apply the scope rules" in review[0] and "two exits" in review[0]
    assert LINEAR_LINK in review[0] and PRACTICE_LINK in review[0]
