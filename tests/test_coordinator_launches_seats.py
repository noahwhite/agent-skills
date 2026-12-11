"""SKL-499: the loading session is the coordinator and launches each workflow seat on its resolved runtime.

The coordination statements live in a `## Coordination` section of `skills/story-to-done/SKILL.md`:
in a top-level run the session that loaded the skill coordinates the workflow by launching each
workflow seat on that seat's resolved runtime; the coordinator launches each pre-PR gate phase and
the arbiter, each on its own seat; no role the coordinator launches acts as coordinator; and the
coordinator records each gate phase and arbiter result in the arbitration ledger against the head
under review, returning valid gate findings to the engineer as fixes through the existing hand-back
brief. The senior engineer brief tells the engineer to run no pre-PR gate phase and no arbiter, and
`skills/engineering-workflow/SKILL.md` step 4 states that when the caller supplies the gate's report
for the head under review, that report is the gate's output and the engineer runs no gate phase.

The seat-launch scan covers every role brief the skill ships - the step 2 and step 3 brief lists in
the skill and every brief template in the skill's assets - and rejects a brief that tells its role to
launch or coordinate another workflow seat. A reviewer a role launches inside its own skill's gates
(the QA evidence PR, the review of record) is not a workflow seat and stays allowed.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "story-to-done" / "SKILL.md"
ASSETS = ROOT / "skills" / "story-to-done" / "assets"
WORKFLOW = ROOT / "skills" / "engineering-workflow" / "SKILL.md"

STEP_2 = "2. Senior engineer: implement to deployment review"
STEP_3 = "3. QA agent: verify the deployed story"
COORDINATION = "Coordination"


def section(text: str, heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\s*$", text, re.MULTILINE)
    assert match, f"missing section: {heading}"
    rest = text[match.end():]
    following = re.search(r"^## ", rest, re.MULTILINE)
    return rest[: following.start()] if following else rest


def bullets_after(body: str, intro: str) -> str:
    """The contiguous bullet list that follows the intro line: the brief itself."""
    lines = body.splitlines()
    start = lines.index(intro) + 1
    while lines[start] == "":
        start += 1
    brief = []
    for line in lines[start:]:
        if not (line.startswith("- ") or line.startswith("  ")):
            break
        brief.append(line)
    assert brief, f"no brief follows {intro!r}"
    return "\n".join(brief)


# AC1: the top-level run's coordination statement.
TOP_LEVEL_COORDINATION = (
    "In a top-level run, the session that loaded this skill is the coordinator: it coordinates the "
    "workflow by launching each workflow seat on that seat's resolved runtime, and moves the workflow "
    "between the roles."
)
# The workflow seats, and the gate phase seats the coordinator launches them from.
WORKFLOW_SEAT_DEFINITION = (
    "A workflow seat is a role this workflow launches: the senior engineer, the QA agent, each "
    "pre-PR gate phase runner, and the arbiter."
)
GATE_SEATS = (
    "The gate phase seats are the existing `profile.review.pre_pr` entries (sweeper, hunter, "
    "arbiter); this skill adds no seat and no profile key."
)
# AC3: the coordinator launches each gate phase and the arbiter, each on its own seat.
COORDINATOR_LAUNCHES_GATE = (
    "The coordinator launches each pre-PR gate phase and the arbiter, each on its own seat, using "
    "capabilities available today"
)
# AC2's skill side: the engineer runs no gate phase and no arbiter; the coordinator supplies the report.
ENGINEER_RUNS_NO_GATE = (
    "The senior engineer runs no pre-PR gate phase and no arbiter; the coordinator supplies the "
    "engineer with the gate's report for the head under review, as `engineering-workflow` step 4 states."
)
# The ledger recording and the return of valid findings, both on the coordinator.
COORDINATOR_RECORDS = (
    "The coordinator records each pre-PR gate phase and arbiter result in the `## Arbitration ledger` "
    "against the head under review"
)
FINDINGS_RETURN = (
    "returns valid gate findings to the senior engineer as fixes through the existing hand-back brief"
)
# AC5: no launched role coordinates.
NO_ROLE_COORDINATES = "No role the coordinator launches acts as coordinator"
ROLE_INTERNAL_REVIEWERS = "are not workflow seats and stay allowed"

# AC2's brief side: the engineer brief bullet, as one line in the step 2 brief list and in the asset.
ENGINEER_BRIEF_GATE_RULE = (
    "You run no pre-PR gate phase and no arbiter: the coordinator launches each pre-PR gate phase "
    "and the arbiter on its own seat. The review of record that `engineering-workflow` defines stays "
    "allowed."
)

# The engineering-workflow statement that resolves the narrowed brief against that skill.
CALLER_SUPPLIED_REPORT = (
    "When the caller supplies the gate's report for the head under review, that report is the gate's "
    "output and the engineer runs no gate phase."
)


def coordination() -> str:
    return section(SKILL.read_text(), COORDINATION)


def test_the_coordination_section_states_the_top_level_coordinator() -> None:
    text = SKILL.read_text()
    assert text.count(TOP_LEVEL_COORDINATION) == 1
    assert TOP_LEVEL_COORDINATION in coordination()


def test_the_section_defines_the_workflow_seats_and_the_gate_seats() -> None:
    text = coordination()
    assert WORKFLOW_SEAT_DEFINITION in text
    assert GATE_SEATS in text


def test_the_section_states_the_coordinator_launches_each_gate_phase_and_the_arbiter() -> None:
    assert COORDINATOR_LAUNCHES_GATE in coordination()


def test_the_section_states_the_engineer_runs_no_gate_phase_and_no_arbiter() -> None:
    assert ENGINEER_RUNS_NO_GATE in coordination()


def test_the_section_states_the_coordinator_records_gate_results_and_returns_findings() -> None:
    text = coordination()
    assert COORDINATOR_RECORDS in text
    assert FINDINGS_RETURN in text


def test_the_section_states_no_launched_role_actas_coordinator_and_scopes_role_internal_reviewers() -> None:
    text = coordination()
    assert NO_ROLE_COORDINATES in text
    assert ROLE_INTERNAL_REVIEWERS in text


def test_the_engineer_brief_list_tells_the_engineer_to_run_no_gate_phase_and_no_arbiter() -> None:
    brief = bullets_after(section(SKILL.read_text(), STEP_2), "It must include:")
    line = f"- Don't start review or hardening rounds, or launch reviewer subagents, beyond the review gates this brief and the skills it tells you to load define. {ENGINEER_BRIEF_GATE_RULE}"
    assert brief.splitlines().count(line) == 1


def test_the_engineer_asset_brief_carries_the_same_rule() -> None:
    brief = (ASSETS / "brief-engineer.md").read_text()
    assert ENGINEER_BRIEF_GATE_RULE in brief


def test_engineering_workflow_states_the_caller_supplied_gate_report() -> None:
    text = WORKFLOW.read_text()
    assert text.count(CALLER_SUPPLIED_REPORT) == 1
    assert CALLER_SUPPLIED_REPORT in section(text, "4. Pre-PR adversarial gate (required)")


# AC4: a brief that tells its role to launch or coordinate another workflow seat fails.
#
# The workflow's own seats, never a reviewer a role launches inside its own skill's gates: the seat
# list names the senior engineer, the QA agent, each gate phase runner and the arbiter, and the gate
# phases by name. An instruction is imperative (its clause starts with the verb) or second person
# ("you" plus the verb, past any negating auxiliary); a negation between the verb and the seat names
# what the role must not do, and a seat named after another subject (the coordinator, the script,
# the launch) describes who launches it, never an order to the role.
SEAT = re.compile(
    r"\b(arbiter|sweeper|hunter|pre-PR[- ]gate[- ]phase|pre-PR[- ]gate|gate[- ]phase|"
    r"arbitrate[- ]phase|sweep[- ]phase|hunt[- ]phase|senior[- ]engineer|QA[- ]agent)\b",
    re.IGNORECASE,
)
LAUNCH_VERB = re.compile(
    r"\b(launch(?:es|ed|ing)?|spawn(?:s|ed|ing)?|start(?:s|ed|ing)?|run(?:s|ning)?|"
    r"coordinate(?:s|d)?|drive(?:s|n)?|drives)\b",
    re.IGNORECASE,
)
NEGATION = re.compile(r"\b(no|not|never|nor|don't|doesn't|cannot|can't)\b", re.IGNORECASE)
NEGATING_AUX = re.compile(r"\b(not|never|don't|doesn't|cannot|can't)\b", re.IGNORECASE)
CLAUSE_BREAK = re.compile(r"[.;:]")
SECOND_PERSON = re.compile(
    r"\byou\b\s+((?:(?:also|still|must|will|shall|can|could|should|may|do|does|did)\s+)*)",
    re.IGNORECASE,
)


def _flagged_clause(clause: str) -> bool:
    """Whether one clause tells its addressee to launch or coordinate a workflow seat."""
    words = clause.split()
    if words and LAUNCH_VERB.fullmatch(words[0]):
        body = clause.lstrip()
    else:
        match = SECOND_PERSON.search(clause)
        if not match or NEGATING_AUX.search(match.group(1)):
            return False
        after = clause[match.end():].lstrip()
        if not LAUNCH_VERB.match(after):
            return False
        body = after
    verb = LAUNCH_VERB.match(body)
    assert verb, "the body starts at a launch verb"
    tail = body[verb.end():]
    return any(not NEGATION.search(tail[: seat.start()]) for seat in SEAT.finditer(tail))


def seat_launch_instructions(brief: str) -> list[str]:
    """The lines of a brief that tell its role to launch or coordinate another workflow seat."""
    hits = []
    for line in brief.splitlines():
        body = re.sub(r"^\s*(?:[-*]\s+|\d+\.\s+)", "", line)
        for clause in CLAUSE_BREAK.split(body):
            if _flagged_clause(clause):
                hits.append(line.strip())
                break
    return hits


def shipped_briefs() -> dict[str, str]:
    """Every role brief the skill ships: the two brief lists in the skill and every brief template."""
    story = SKILL.read_text()
    briefs = {
        "SKILL.md step 2 brief": bullets_after(section(story, STEP_2), "It must include:"),
        "SKILL.md step 3 brief": bullets_after(section(story, STEP_3), "Brief it as a QA agent, with only:"),
    }
    for path in sorted(ASSETS.glob("brief-*.md")):
        briefs[path.name] = path.read_text()
    return briefs


@pytest.mark.parametrize("name", sorted(shipped_briefs()))
def test_no_shipped_role_brief_tells_its_role_to_launch_or_coordinate_another_workflow_seat(name: str) -> None:
    hits = seat_launch_instructions(shipped_briefs()[name])
    assert not hits, f"{name} tells its role to launch or coordinate another workflow seat: {hits}"


BAD_BRIEFS = {
    "launch-the-arbiter": "- Launch the arbiter on `profile.review.pre_pr.arbiter` at every head.",
    "you-run-the-gate": "You run the pre-PR gate phases yourself and record the results.",
    "spawn-the-qa-agent": "- Spawn the QA agent for the next round.",
    "coordinate-the-phases": "- Coordinate the gate phases: launch the sweeper first.",
    "you-start-the-engineer": "You start the senior engineer for the fix round.",
    "run-the-hunt-phase": "- Run the hunt phase on the diff.",
}


@pytest.mark.parametrize("name", sorted(BAD_BRIEFS))
def test_the_scan_rejects_a_brief_that_launches_or_coordinates_another_seat(name: str) -> None:
    assert seat_launch_instructions(BAD_BRIEFS[name]), f"the scan missed: {BAD_BRIEFS[name]}"


CLEAN_BRIEFS = {
    "role-internal-reviewers": (
        "- Don't start review or hardening rounds, or launch reviewer subagents, beyond the review gates "
        "this brief and the skills it tells you to load define."
    ),
    "negated-gate-rule": (
        "- Don't start review or hardening rounds, or launch reviewer subagents, beyond the review gates "
        "this brief and the skills it tells you to load define. " + ENGINEER_BRIEF_GATE_RULE
    ),
    "descriptive-arbitrate-launch": (
        "- The launch that runs the arbitrate phase passes `profile.review.pre_pr.arbiter.model` verbatim "
        "to `--model`, and the entry's name to `--agent`."
    ),
    "no-arbiter-can-launch": (
        "- What to hand back: the story state, each PR link, and the merged commit; or, if it stops, "
        "that it is blocked and why, including when no arbiter can launch; a missing arbitration is "
        "never clean or converged."
    ),
    "coordinator-as-subject": "- The coordinator launches each pre-PR gate phase and the arbiter on its own seat.",
    "prohibition-auxiliary": "- You must not launch the arbiter or run any gate phase yourself.",
}


@pytest.mark.parametrize("name", sorted(CLEAN_BRIEFS))
def test_the_scan_tolerates_negations_descriptions_and_role_internal_reviewers(name: str) -> None:
    assert not seat_launch_instructions(CLEAN_BRIEFS[name]), name
