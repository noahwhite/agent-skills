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

The engineer brief carries the gate exchange: at `engineering-workflow` step 4 the engineer hands the
gated head back as `gate-ready` without opening the PR, and step 2's coordinator logic classifies that
handback before the step 0 read-back and the blocked stop, launches each pre-PR gate phase and the
arbiter on the named head, records the results, and resumes the engineer with the gate's report. The
coordinator is the sole writer of the gate and arbiter ledger rows; the engineer returns the ledger it
was given unchanged and adds no arbitration rows.

The seat-launch scan covers every role brief the skill ships - the step 2 and step 3 brief lists in
the skill, the step 4 hand-back additions, and every brief template in the skill's assets - and
rejects a brief that tells its role to launch or coordinate another workflow seat, past a leading
adverb or subordinate phrase. A reviewer a role launches inside its own skill's gates (the QA
evidence PR, the review of record) is not a workflow seat and stays allowed.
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


def _fence_marker(line: str) -> tuple[str, int] | None:
    """The fence this line opens or closes: ("`" or "~", count) for a fence line, else None.

    A fence line is a line that, after any leading whitespace, is either only a run of three or
    more backticks or tildes, or that run followed by an info string (SKL-499 gate report smaller
    item: count the run and require a fence-only or info-string line, so a 4-backtick fence is not
    closed by an inner triple-backtick line and a line that merely opens an inline ``` span at
    column 0 does not open a fence)."""
    stripped = line.lstrip()
    for ch in ("`", "~"):
        run = len(stripped) - len(stripped.lstrip(ch))
        if run >= 3:
            rest = stripped[run:]
            if rest == "" or (ch == "`" or not rest.startswith(ch)):
                return ch, run
    return None


def _outside_fences(text: str) -> str:
    """The text with fenced code lines blanked to spaces, joined with newlines: a `## ` line inside
    a fence is no longer a heading. Both fence styles count, ``` and ~~~; a fence closes only on a
    marker of the same character at least as long as the opening one, as Markdown requires, so a
    nested fence of the other style stays inside. Line endings are normalized to newlines, so
    character offsets are not preserved for CRLF input; no caller maps offsets back (SKL-499 gate
    report smaller item)."""
    out = []
    fence: tuple[str, int] | None = None
    for line in text.splitlines():
        marker = _fence_marker(line)
        if fence is not None:
            if marker and marker[0] == fence[0] and marker[1] >= fence[1]:
                fence = None
                out.append(line)
            else:
                out.append(" " * len(line))
            continue
        if marker:
            fence = marker
            out.append(line)
            continue
        out.append(line)
    return "\n".join(out)


def section(text: str, heading: str) -> str:
    """The section body, with fenced text blanked: the slice a scan reads carries no fenced prose,
    so a `## ` line or an instruction inside a fence is never scanned as brief text."""
    blanked = _outside_fences(text)
    match = re.search(rf"^## {re.escape(heading)}\s*$", blanked, re.MULTILINE)
    assert match, f"missing section: {heading}"
    rest = blanked[match.end():]
    following = re.search(r"^## ", rest, re.MULTILINE)
    return rest[: following.start()] if following else rest


def bullets_after(body: str, intro: str) -> str:
    """The contiguous bullet list that follows the intro line: the brief itself.

    SKL-499 gate finding 5: a blank line inside the list is skipped, not treated as the end; the
    list ends only at a non-blank line that is neither a bullet nor indented, so a loose
    (blank-line-separated) list is read whole and a bullet after a blank is never hidden."""
    lines = body.splitlines()
    assert intro in lines, f"no intro line {intro!r} in the body"
    start = lines.index(intro) + 1
    while start < len(lines) and lines[start] == "":
        start += 1
    brief = []
    for line in lines[start:]:
        if line == "":
            continue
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
# The ledger recording and the return of valid findings, both on the coordinator. SKL-499 gate
# finding 2: each gate records one `arbitration` entry per accepted arbitrate phase; the sweep and
# hunt results are that round's inputs and get no rows of their own.
COORDINATOR_RECORDS = (
    "The coordinator records each gate's result in the `## Arbitration ledger` against the head under "
    "review: one `arbitration` entry per accepted arbitrate phase"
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


# The gate exchange (SKL-499 gate finding 1): the engineer stops at `engineering-workflow` step 4 and
# hands the gated head back as `gate-ready` without opening the PR; the coordinator classifies that
# handback before the step 0 read-back and the blocked stop, launches each pre-PR gate phase and the
# arbiter on the head the handback names, records the results in the ledger, and resumes the engineer
# with the gate's report. The re-gate loop is the pipeline's own bound: one bounded re-verify, then
# the `engineering-workflow` two-lens loop, capped at 2 rounds, when a condition in the pipeline's
# "Escalation" section holds; a gate seat that cannot launch stops the run as blocked.
GATE_HANDBACK_ITEM = (
    "- The gate handback: when you reach `engineering-workflow` step 4, stop there and hand back "
    "`gate-ready` with the full head SHA, the worktree path and the base ref `origin/<integration branch>`; "
    "open no PR. When you are "
    "resumed with the gate's report for the head under review, that report is the gate's output "
    "(`engineering-workflow` step 4), and you continue with the PR, the review of record, the merge and "
    "the move to `profile.tracker.states.in_deployment_review`."
)
GATE_READY_CLASS = "A `gate-ready` handback is its own handback class, neither final nor blocked"
GATE_READY_GATE = (
    "Launch each pre-PR gate phase and the arbiter on its `profile.review.pre_pr` seat against the head "
    "the handback names, record each result in the `## Arbitration ledger` against that head, and launch "
    "the senior engineer again with the gate's report and the `## Arbitration ledger` you hold for the "
    "story branch, even before a PR exists"
)
# SKL-499 gate report smaller item: the pipeline gates the worktree's actual HEAD (no --head flag),
# so before launching the gate the coordinator checks that the worktree HEAD equals the handback SHA.
GATE_READY_HEAD_CHECK = (
    "Before launching the gate, check that `git -C <worktree> rev-parse HEAD` equals the full head SHA "
    "the handback names, where `<worktree>` is that handback's worktree path, since the pipeline gates "
    "the worktree HEAD, and stop and report if they differ"
)
# The bounded re-gate loop (SKL-499 gate finding 1): one bounded re-verify, then the capped two-lens
# escalation loop when a pipeline escalation condition holds, recorded as escalation-verification rows.
GATE_READY_REVERIFY = (
    "Valid findings in the report go back to the senior engineer as fixes, and each new head is gated "
    "again, as a `--delta` re-gate. The pipeline allows one bounded re-verify round after the fixes, and "
    '"More than one is the escalation below, not more rounds of this gate" '
    "(`skills/adversarial-review-pipeline/SKILL.md:355`)."
)
GATE_READY_ESCALATION = (
    'When a condition in the pipeline\'s "Escalation: the two-lens loop" section holds - "the re-verify '
    'round finds a new Critical or High" (`skills/adversarial-review-pipeline/SKILL.md:361`), "the diff '
    'is security-, migration-, concurrency- or deploy-path-shaped" '
    "(`skills/adversarial-review-pipeline/SKILL.md:362`), or \"this gate hit its bound with unresolved "
    'Critical or High findings\" (`skills/adversarial-review-pipeline/SKILL.md:363`) - the coordinator '
    "runs the `engineering-workflow` two-lens loop itself"
)
GATE_READY_LOOP_SEATS = (
    'the loop is capped at 2 rounds ("Cap the loop at 2 rounds." at '
    "`skills/engineering-workflow/SKILL.md:133`), and each of its roles runs on its own "
    "`profile.review.pre_pr` seat (`skills/engineering-workflow/SKILL.md:139-142`): the correctness "
    "lens on `profile.review.pre_pr.hunter`, the simplicity lens on "
    "`profile.review.pre_pr.simplicity_reviewer`, the verifier on `profile.review.pre_pr.arbiter`, and "
    "the fix stage either launched on `profile.review.pre_pr.fixer` or handed to the senior engineer as "
    "fixes"
)
GATE_READY_ESCALATION_ROW = (
    "the coordinator records each verifier pass as an `escalation-verification` entry in the "
    "`## Arbitration ledger` against that head, its report cell the verifier's report"
)
GATE_READY_LOOP_CAP_STOP = (
    "A loop that hits its cap with unresolved Critical or High findings ends in a blocked stop, reported "
    "to the owner."
)
GATE_READY_SEAT_STOP = (
    "When a gate seat cannot launch, stop and report blocked, and treat the missing arbitration as never "
    "clean."
)
GATE_READY_NO_GATE = "the senior engineer runs no gate phase and no arbiter at any point"
# SKL-499 gate finding 4: the relaunch brief for a command or codex seat is named, consistent with
# the seat resolution rule that a such a seat is a new launch with the same brief as its prompt file.
GATE_READY_RELAUNCH = (
    "a `command` or `codex` seat is a new launch with a new brief, the step 2 brief plus the gate's "
    "report and the held ledger for the named head, and a subagent seat is resumed"
)
STEP_2_READ_BACK = "When it hands back, do the step 0 checklist read-back first"
STEP_2_BLOCKED_STOP = "If it handed back blocked or the story is not in deployment review, stop and report why."


def test_the_step_2_brief_list_carries_the_gate_handback_item() -> None:
    brief = bullets_after(section(SKILL.read_text(), STEP_2), "It must include:")
    assert GATE_HANDBACK_ITEM in brief


def test_the_engineer_asset_brief_carries_the_same_gate_handback_item() -> None:
    assert GATE_HANDBACK_ITEM in (ASSETS / "brief-engineer.md").read_text()


def test_the_gate_ready_handback_is_classified_before_the_read_back_and_the_blocked_stop() -> None:
    body = section(SKILL.read_text(), STEP_2)
    assert GATE_READY_CLASS in body
    assert body.index(GATE_READY_CLASS) < body.index(STEP_2_READ_BACK)
    assert body.index(GATE_READY_CLASS) < body.index(STEP_2_BLOCKED_STOP)


def test_the_gate_ready_handback_launches_the_gate_on_the_named_head_and_runs_the_bounded_loop() -> None:
    body = section(SKILL.read_text(), STEP_2)
    assert GATE_READY_HEAD_CHECK in body
    assert body.index(GATE_READY_HEAD_CHECK) < body.index(GATE_READY_GATE), (
        "the HEAD check must run before the gate is launched"
    )
    assert GATE_READY_GATE in body
    assert GATE_READY_RELAUNCH in body
    assert GATE_READY_SEAT_STOP in body
    assert GATE_READY_REVERIFY in body
    assert GATE_READY_ESCALATION in body
    assert GATE_READY_LOOP_SEATS in body
    assert GATE_READY_ESCALATION_ROW in body
    assert GATE_READY_LOOP_CAP_STOP in body
    assert GATE_READY_NO_GATE in body
    # The unbounded loop is gone: the pipeline's bound replaces "until the arbiter reports converged".
    assert "until the arbiter reports converged" not in body


# The gate-ready text quotes the two skills' escalation wording with path:line; each citation must
# resolve to the quoted text on that line, so a move in either skill fails here.
CITED_LINES = [
    ("skills/adversarial-review-pipeline/SKILL.md", 355,
     "More than one is the escalation below, not more rounds of this gate"),
    ("skills/adversarial-review-pipeline/SKILL.md", 361, "the re-verify round finds a new Critical or High"),
    ("skills/adversarial-review-pipeline/SKILL.md", 362,
     "the diff is security-, migration-, concurrency- or deploy-path-shaped"),
    ("skills/adversarial-review-pipeline/SKILL.md", 363,
     "this gate hit its bound with unresolved Critical or High findings"),
    ("skills/adversarial-review-pipeline/SKILL.md", 365, "Never run the loop and this gate over the same head"),
    ("skills/engineering-workflow/SKILL.md", 133, "Cap the loop at 2 rounds."),
    ("skills/engineering-workflow/SKILL.md", 135, "The loop converges on zero **verified blocking** findings"),
    ("skills/engineering-workflow/SKILL.md", 139, "profile.review.pre_pr.hunter"),
    ("skills/engineering-workflow/SKILL.md", 140, "profile.review.pre_pr.simplicity_reviewer"),
    ("skills/engineering-workflow/SKILL.md", 141, "profile.review.pre_pr.arbiter"),
    ("skills/engineering-workflow/SKILL.md", 142, "profile.review.pre_pr.fixer"),
]


@pytest.mark.parametrize("path,line_no,quote", CITED_LINES)
def test_the_gate_ready_citations_resolve_to_their_lines(path: str, line_no: int, quote: str) -> None:
    lines = (ROOT / path).read_text().splitlines()
    assert quote in lines[line_no - 1], f"{path}:{line_no} does not carry {quote!r}"


# AC4: a brief that tells its role to launch or coordinate another workflow seat fails.
#
# The workflow's own seats, never a reviewer a role launches inside its own skill's gates: the seat
# list names the senior engineer, the QA agent, each gate phase runner and the arbiter, the gate
# phases by name, and another workflow seat by either word. An instruction is imperative (its clause
# heads with the verb, past any leading adverb or subordinate phrase, past an optional leading
# article - "The launch that runs the arbitrate phase ..." is an instruction about the launch - or
# behind "an instruction to", "instruct(s) <subject> to" or "tell(s) <subject> to") or second person
# ("you" plus the verb, past any negating auxiliary, need-to or have-to); a negation between the
# verb and the seat names what the role must not do, and a seat named after another subject (the
# coordinator, the script) describes who launches it, never an order to the role.
SEAT = re.compile(
    r"\b(arbiter|sweeper|hunter|pre-PR[- ]gate[- ]phase|pre-PR[- ]gate|gate[- ]phase|"
    r"arbitrate[- ]phase|sweep[- ]phase|hunt[- ]phase|senior[- ]engineer|QA[- ]agent|"
    r"(?:workflow[- ])?seats?)\b",
    re.IGNORECASE,
)
LAUNCH_VERB = re.compile(
    r"\b(launch(?:es|ed|ing)?|spawn(?:s|ed|ing)?|start(?:s|ed|ing)?|run(?:s|ning)?|"
    r"coordinate(?:s|d)?|drive(?:s|n)?|drives)\b",
    re.IGNORECASE,
)
NEGATION = re.compile(r"\b(no|not|never|nor|don't|doesn't|cannot|can't)\b", re.IGNORECASE)
NEGATING_AUX = re.compile(r"\b(not|never|don't|doesn't|cannot|can't)\b", re.IGNORECASE)
# SKL-499 gate finding 3: a seat-launch order hides behind a compound clause too. "Either way, add
# to the hand-back brief the findings, and instruct the engineer to run the pre-PR gate again." and
# "Fix the failing tests and launch the arbiter on every head." never head a clause on [. ; :] alone,
# so a clause also breaks after a comma before "and"/"then" and around a bare "and".
CLAUSE_BREAK = re.compile(r"[.;:]|,\s*(?:and|then)\s+|\s+and\s+")
SECOND_PERSON = re.compile(
    r"\byou\b\s+((?:(?:also|still|must|will|shall|can|could|should|may|need to|have to|do|does|did)\s+)*)",
    re.IGNORECASE,
)
LEADING_ADVERB = re.compile(r"\b(?:then|also|next|now|first|finally)\b[\s,]*", re.IGNORECASE)
SUBORDINATE_PHRASE = re.compile(
    r"\b(?:once|after|when|whenever|while|before|until|till|unless|if|even if|as|since|though|although|"
    r"whereas|upon|given|assuming|provided|suppose|in case|by the time|the moment|each time|every time|"
    r"should|were)\b[^,]*,\s*",
    re.IGNORECASE,
)
# SKL-499 gate finding 3: the coordinator-voice heads. A brief list or hand-back addition written
# as "An instruction to <verb>", "instruct(s) <subject> to <verb>" or "tell(s) <subject> to <verb>"
# is an order to the role like a bare imperative. SKL-499 gate finding 4 (L4): `instructs?` so the
# head matches both "instruct" and the third-person "instructs", not the non-word "instructes".
ARTICLE_HEAD = re.compile(r"\b(?:the|a|an)\b[\s]+", re.IGNORECASE)
INSTRUCTION_HEAD = re.compile(
    r"\b(?:an?\s+instruction\s+to|instructs?\s+(?:\S+\s+)*?\bto|tell(?:s)?\s+(?:\S+\s+)*?\bto)\b",
    re.IGNORECASE,
)


def _strip_leading(clause: str) -> str:
    """Drop a leading adverb or a leading subordinate phrase up to its comma: neither hides the verb."""
    while True:
        adverb = LEADING_ADVERB.match(clause)
        phrase = SUBORDINATE_PHRASE.match(clause)
        lead = adverb or phrase
        if not lead:
            return clause
        clause = clause[lead.end():].lstrip()


def _launch_body(clause: str) -> str | None:
    """The clause text from its head launch verb, or None when no head launches a seat.

    The heads, in order: a bare verb; an optional leading article past a verb ("The launch that
    runs the arbitrate phase ..." heads on the launch itself); "an instruction to <verb>";
    "instruct(s) <subject> to <verb>" and "tell(s) <subject> to <verb>"; and second person
    ("you" plus the verb, past any negating auxiliary, need-to or have-to).
    """
    words = clause.split()
    if words and LAUNCH_VERB.fullmatch(words[0]):
        return clause
    article = ARTICLE_HEAD.match(clause)
    if article:
        rest = clause[article.end():]
        rest_words = rest.split()
        if rest_words and LAUNCH_VERB.fullmatch(rest_words[0]):
            return rest
    instruction = INSTRUCTION_HEAD.match(clause)
    if instruction:
        after = clause[instruction.end():].lstrip()
        if LAUNCH_VERB.match(after):
            return after
    match = SECOND_PERSON.search(clause)
    if not match or NEGATING_AUX.search(match.group(1)):
        return None
    after = clause[match.end():].lstrip()
    if not LAUNCH_VERB.match(after):
        return None
    return after


def _flagged_clause(clause: str) -> bool:
    """Whether one clause tells its addressee to launch or coordinate a workflow seat."""
    clause = _strip_leading(clause.lstrip())
    body = _launch_body(clause)
    if body is None:
        return False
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


def step_4_handback_additions() -> str:
    """The step 4 lines that tell the coordinator what to put into the engineer hand-back brief:
    prose added to the step 2 brief, not a template, so the scan covers them here too
    (SKL-499 gate finding 4)."""
    body = section(SKILL.read_text(), "4. Act on the QA outcome")
    lines = [line for line in body.splitlines() if "hand-back brief" in line]
    assert len(lines) >= 1, "step 4 carries no hand-back brief additions"
    return "\n".join(lines)


def shipped_briefs() -> dict[str, str]:
    """Every role brief the skill ships: the two brief lists in the skill, the step 4 hand-back
    additions, and every brief template."""
    story = SKILL.read_text()
    briefs = {
        "SKILL.md step 2 brief": bullets_after(section(story, STEP_2), "It must include:"),
        "SKILL.md step 3 brief": bullets_after(section(story, STEP_3), "Brief it as a QA agent, with only:"),
        "SKILL.md step 4 hand-back additions": step_4_handback_additions(),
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
    # SKL-499 gate finding 3: a leading adverb or subordinate phrase, and the criterion's own wording,
    # no longer hide a seat-launch instruction.
    "then-run-the-gate": "- Then run the pre-PR gate on the new head.",
    "also-run-the-hunt-phase": "- Also run the hunt phase.",
    "once-green-launch-the-arbiter": "- Once CI is green, launch the arbiter.",
    "coordinate-another-workflow-seat": "- Coordinate another workflow seat.",
    # SKL-499 gate finding 3: the coordinator-voice phrasings the step 2 brief list and the step 4
    # hand-back additions are written in, and the declarative arbitrate-launch line this story moved
    # out of the briefs into the Coordination section, are all seat-launch instructions too.
    "an-instruction-to-run-the-gate": "- An instruction to run the pre-PR gate and launch the arbiter.",
    "an-instruction-to-launch-the-arbiter": "- An instruction to launch the arbiter on every head.",
    "instruct-the-engineer-to-launch": "instruct the engineer to launch the arbiter and run the pre-PR gate.",
    # SKL-499 gate finding 4 (L4): the third-person head "Instructs" is an order too; `instructs?`
    # matches it where `instruct(?:es)?` did not.
    "instructs-the-engineer-to-launch": "- Instructs the engineer to launch the arbiter.",
    "arbitrate-launch-declarative": (
        "- The launch that runs the arbitrate phase passes `profile.review.pre_pr.arbiter.model` verbatim "
        "to `--model`, and the entry's name to `--agent`."
    ),
    # SKL-499 gate finding 3: a seat-launch order hidden in a compound clause. The first is the step 4
    # hand-back sentence shape, the second a bare compound imperative; neither heads a clause on
    # [. ; :] alone, so the clause scan must break after ", and"/", then" and around a bare "and".
    "step4-either-way-instruct": (
        "Either way, add to the hand-back brief the findings, and instruct the engineer to run the "
        "pre-PR gate again."
    ),
    "fix-and-launch-the-arbiter": "- Fix the failing tests and launch the arbiter on every head.",
}


@pytest.mark.parametrize("name", sorted(BAD_BRIEFS))
def test_the_scan_rejects_a_brief_that_launches_or_coordinates_another_seat(name: str) -> None:
    assert seat_launch_instructions(BAD_BRIEFS[name]), f"the scan missed: {BAD_BRIEFS[name]}"


# SKL-499 gate finding 4: the scan helpers never read fenced text. ~~~ is a fence style alongside
# ```, so a fenced `## ` heading is not a heading and fenced brief text is blanked in the section
# slice the scan reads: an instruction inside a fence is an example, never an order to the role.
def test_a_fenced_heading_in_either_fence_style_is_not_a_heading() -> None:
    text = (
        "## Before\n"
        "~~~\n"
        "## Fenced\n"
        "```\n"
        "## Also fenced\n"
        "```\n"
        "~~~\n"
        "## Fenced\n"
        "real body\n"
    )
    assert section(text, "Fenced") == "\nreal body"


def test_the_section_slice_blanks_fenced_text_so_the_scan_never_reads_it() -> None:
    text = (
        "## Target\n"
        "~~~\n"
        "- Launch the arbiter on every head.\n"
        "~~~\n"
        "```\n"
        "- Launch the arbiter on every head.\n"
        "```\n"
        "```\n"
        "- An instruction to run the pre-PR gate and launch the arbiter.\n"
        "```\n"
        "- Keep working until the brief is done.\n"
    )
    body = section(text, "Target")
    assert "Launch the arbiter" not in body
    assert not seat_launch_instructions(body)


def test_a_longer_fence_is_not_closed_by_a_shorter_inner_fence() -> None:
    # SKL-499 gate report smaller item (C11): _fence_marker counts the fence run length, so an inner
    # triple-backtick line does not close a 4-backtick fence, and text after the real closing fence
    # is still scanned.
    text = (
        "## Target\n"
        "````\n"
        "- Launch the arbiter on every head.\n"
        "```\n"
        "````\n"
        "- Launch the QA seat for the next round.\n"
    )
    body = section(text, "Target")
    assert "Launch the arbiter on every head." not in body, "the 4-fence content must stay blanked"
    assert seat_launch_instructions(body) == ["- Launch the QA seat for the next round."]


def test_a_line_opening_an_inline_code_span_does_not_open_a_fence() -> None:
    # SKL-499 gate report smaller item (C12): a fence line must be fence-only or carry an info
    # string, so a line at column 0 that opens an inline triple-backtick span does not open a fence
    # and blank the rest of the text to EOF.
    text = (
        "## Target\n"
        "A `code` span at the start: ```\n"
        "- Launch the arbiter on every head.\n"
    )
    body = section(text, "Target")
    assert seat_launch_instructions(body) == ["- Launch the arbiter on every head."]


CLEAN_BRIEFS = {
    "role-internal-reviewers": (
        "- Don't start review or hardening rounds, or launch reviewer subagents, beyond the review gates "
        "this brief and the skills it tells you to load define."
    ),
    "negated-gate-rule": (
        "- Don't start review or hardening rounds, or launch reviewer subagents, beyond the review gates "
        "this brief and the skills it tells you to load define. " + ENGINEER_BRIEF_GATE_RULE
    ),
    # SKL-499 gate finding 2 removed the `descriptive-arbitrate-launch` whitelist entry: the
    # arbitrate-launch instruction moved out of the briefs into the Coordination section, so the scan
    # no longer has to tolerate it inside a brief. Finding 4 removed the stale `no-arbiter-can-launch`
    # entry: it pinned "including when no arbiter can launch" wording no shipped brief carries.
    "coordinator-as-subject": "- The coordinator launches each pre-PR gate phase and the arbiter on its own seat.",
    "prohibition-auxiliary": "- You must not launch the arbiter or run any gate phase yourself.",
}


@pytest.mark.parametrize("name", sorted(CLEAN_BRIEFS))
def test_the_scan_tolerates_negations_descriptions_and_role_internal_reviewers(name: str) -> None:
    assert not seat_launch_instructions(CLEAN_BRIEFS[name]), name


def test_a_blank_line_inside_the_list_does_not_hide_a_forbidden_bullet() -> None:
    # SKL-499 gate finding 5: a loose (blank-line-separated) brief list is read whole, so a forbidden
    # bullet after a blank line is still extracted and scanned, not hidden by the blank.
    body = (
        "It must include:\n"
        "\n"
        "- The story identifier.\n"
        "\n"
        "- Launch the arbiter on every head.\n"
        "\n"
        "On `deployed` the brief is the list above.\n"
    )
    brief = bullets_after(body, "It must include:")
    assert "Launch the arbiter on every head." in brief
    assert seat_launch_instructions(brief), "the blank line still hides the forbidden bullet"
