"""SKL-499: the loading session is the coordinator and launches each workflow seat on its resolved runtime.

The coordination statements live in a `## Coordination` section of `skills/story-to-done/SKILL.md`:
in a top-level run the session that loaded the skill coordinates the workflow by launching each
workflow seat on that seat's resolved runtime; the coordinator launches each pre-PR gate phase and
the arbiter, each on its own seat; no role the coordinator launches acts as coordinator; and the
coordinator records each gate phase and arbiter result in the arbitration ledger against the head
under review, returning valid gate findings to the engineer as fixes through the step 2 gate-ready
channel. The senior engineer brief tells the engineer to run no pre-PR gate phase and no arbiter, and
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


def _fence_marker(line: str) -> tuple[str, int, bool] | None:
    """The fence this line is: ("`" or "~", run length, whether an info string follows), else None.

    A fence line is a line that, after any leading whitespace, is a run of three or more backticks
    or tildes, fence-only or followed by an info string (SKL-499 gate report smaller item: count the
    run and require a fence-only or info-string line, so a 4-backtick fence is not closed by an
    inner triple-backtick line). CommonMark 4.5: a backtick fence's info string cannot contain a
    backtick, so a backtick run whose remainder carries one opens an inline code span, never a fence
    (review of record finding 6); a tilde fence's info string may carry tildes, so the check applies
    to the backtick style only."""
    stripped = line.lstrip()
    for ch in ("`", "~"):
        run = len(stripped) - len(stripped.lstrip(ch))
        if run >= 3:
            rest = stripped[run:]
            if ch == "`" and "`" in rest:
                continue
            return ch, run, rest.strip() != ""
    return None


# Consume a whole code span with matching backtick runs before looking for a comment opener.
INLINE_CODE_OR_COMMENT = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)|<!--", re.DOTALL)
HEADING = re.compile(r"^\s*#{1,6}(?:\s|$)")
# Only an ordered list starting at 1 can interrupt a paragraph.
LIST_INTERRUPT = re.compile(r"^\s*(?:[-*+]|1[.)])\s+")


def _join_around_comment(prefix: str, rest: str, *, multiline: bool) -> str:
    """Keep token boundaries and list indentation on the lines touching the comment."""
    before, start, left = prefix.rpartition("\n")
    right, end, after = rest.partition("\n")
    if not left.strip() or not (multiline or left[-1].isspace() or right[:1].isspace()):
        return prefix + rest
    joined = (left.rstrip() + " " + right.lstrip()).rstrip()
    return before + start + joined + end + after


def _outside_fences(text: str) -> str:
    """Remove HTML comments outside fences and blank fenced code lines to spaces: a `## ` line inside
    a fence is no longer a heading. Both fence styles count, ``` and ~~~; a fence closes only on a
    marker of the same character at least as long as the opening one and carrying no info string, as
    Markdown requires, so a nested fence of the other style stays inside and an inner ```text line
    never closes the outer fence (review of record finding 6). Line endings are normalized to
    newlines, so character offsets are not preserved for CRLF input; no caller maps offsets back
    (SKL-499 gate report smaller item)."""
    out = []
    fence: tuple[str, int] | None = None
    open_comment: tuple[str, int] | None = None  # visible prefix and inline scan position
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        cursor = 0
        # A fence inside a comment and a comment opener inside a fence are both literal.
        if open_comment is not None:
            _, end, rest = line.partition("-->")
            if not end:
                continue
            prefix, cursor = open_comment
            line = _join_around_comment(prefix, rest, multiline=True)
            open_comment = None
        marker = _fence_marker(line) if cursor == 0 else None
        if fence is not None:
            if marker and marker[0] == fence[0] and marker[1] >= fence[1] and not marker[2]:
                fence = None
                out.append(line)
            else:
                out.append(" " * len(line))
            continue
        if marker:
            fence = (marker[0], marker[1])
            out.append(line)
            continue
        # Inline spans can cross soft breaks, but end at the next Markdown block.
        block = [line]
        if "`" in line[cursor:] and not HEADING.match(line):
            while i < len(lines) and lines[i].strip():
                if _fence_marker(lines[i]) or HEADING.match(lines[i]) or LIST_INTERRUPT.match(lines[i]):
                    break
                block.append(lines[i])
                i += 1
        prose = "\n".join(block)
        if prose.find("<!--", cursor) == -1:
            out.append(prose)
            continue
        while match := INLINE_CODE_OR_COMMENT.search(prose, cursor):
            if match.group(1):
                cursor = match.end()
                continue
            prefix = prose[:match.start()]
            comment, end, rest = prose[match.end():].partition("-->")
            if not end or "\n" in comment:
                # A real comment is outside any span. Resume past the scanned text on
                # the last line, even if its backticks closed a span from an earlier line.
                *complete, last = prefix.split("\n")
                out.extend(complete)
                open_comment = (last, len(last.rstrip()))
                # Return the paragraph lookahead to the comment and fence scanner.
                i -= prose.count("\n", match.end())
                break
            # The cursor can move back over whitespace, but every removal shortens the prose.
            prose = _join_around_comment(prefix, rest, multiline=False)
            cursor = len(prefix.rstrip(" \t"))
        else:
            out.append(prose)
    if open_comment is not None:
        out.append(open_comment[0])
    return "\n".join(out)


def section(text: str, heading: str) -> str:
    """The section body, with fenced text blanked and HTML comments removed (review of record
    finding 13): the slice a scan reads carries no fenced prose and no commented-out prose, so a
    `## ` line, an instruction inside a fence, or a statement hidden in `<!-- ... -->` is never
    scanned as brief text."""
    blanked = _outside_fences(text)
    match = re.search(rf"^## {re.escape(heading)}\s*$", blanked, re.MULTILINE)
    assert match, f"missing section: {heading}"
    rest = blanked[match.end():]
    following = re.search(r"^## ", rest, re.MULTILINE)
    return rest[: following.start()] if following else rest


def bullets_after(body: str, intro: str) -> str:
    """The contiguous bullet list that follows the intro line: the brief itself.

    A local copy, not an import: this module loads no other test module, so its collection never
    rides on another module's import-time evaluation, and every pytest import mode collects it
    (review of record finding 13; the repository keeps test modules self-contained for this
    reason). SKL-499 gate finding 5: a blank line inside the list is skipped, not treated as the
    end; the list ends only at a non-blank line that is neither a bullet nor indented. Review of
    record finding 11: `* ` and numbered bullets count as bullets here, matching the bullet
    normalization `seat_launch_instructions` applies, so a `* ` bullet never truncates the list
    the scan reads."""
    lines = body.splitlines()
    assert intro in lines, f"no intro line {intro!r} in the body"
    start = lines.index(intro) + 1
    while start < len(lines) and lines[start] == "":
        start += 1
    brief = []
    for line in lines[start:]:
        if line == "":
            continue
        if not (line.startswith("- ") or line.startswith("* ")
                or re.match(r"\d+\.\s+", line) or line.startswith("  ")):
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
    "returns valid gate findings to the senior engineer as fixes through the step 2 gate-ready channel"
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
    "open no PR. The coordinator resumes you, or relaunches you on your seat, with the gate's report for "
    "the head under review; that report is the gate's output (`engineering-workflow` step 4). If the "
    "report carries findings the arbiter ruled valid, fix them, prove the fixes with the real-check "
    "rule, commit the new head in your worktree, and hand back `gate-ready` for that head again; open no "
    "PR and run no gate phase yourself. When the report you were resumed or relaunched with carries "
    "nothing to fix, you continue with the PR, the review of record, the merge, the deploy, and the move "
    "to `profile.tracker.states.in_deployment_review`. Any commit you make after the gate converged and "
    "before you open the PR, a rebase or a lint fix included, is handed back as `gate-ready` for that "
    "head the same way, so no changed head reaches the PR without a converged gate."
)
GATE_READY_CLASS = "A `gate-ready` handback is its own handback class, neither final nor blocked"
# Review of record finding 3: the handback's worktree is bound to the story worktree the coordinator
# created, and the gate runs against it with --repo and a stable --spec. Review of record round 2
# finding 4: step 4 can create a fresh worktree or reuse an existing one and name it in the step 4
# brief or resume message, so the binding covers the brief or message that launched the engineer for
# the head, not only the step 2 brief. Review of record round 3 finding 3: the worktree can also be
# one the coordinator reused (SKILL.md names an existing unmerged story worktree and creates nothing),
# so the binding accepts a created or reused worktree.
GATE_READY_WORKTREE_BINDING = (
    "The worktree a `gate-ready` handback names is the story worktree only when it is the one you "
    "created or reused for this story and named in the `worktree:` line of the brief or resume message "
    "that launched the engineer for this head, the step 2 brief or a step 4 brief or message alike; "
    "stop and report if the handback names any other path"
)
# SKL-499 gate report smaller item: the pipeline gates the worktree's actual HEAD (no --head flag),
# so before launching the gate the coordinator checks that the handback's base ref and the worktree
# HEAD both match the handback. Review of record finding 3: the base ref is checked against the
# integration branch and the worktree is bound to the story worktree.
GATE_READY_HEAD_CHECK = (
    "Fetch the base with the explicit refspec, then check that the handback's base ref is "
    "`origin/<integration branch>` and that `git -C <worktree> rev-parse HEAD` equals the full head "
    "SHA the handback names, where `<worktree>` is that story worktree, since the pipeline gates "
    "that worktree's HEAD, and stop and report if either check fails"
)
# Review of record finding 3: one stable --spec file for the story and the pipeline's Phase 0
# preflight run before any phase.
GATE_READY_SPEC_PREFLIGHT = (
    "Write one `--spec` file for the story branch before the first gate and pass the same file to "
    "every gate of the story, run the pipeline's Phase 0 `preflight` against the worktree before "
    "any phase"
)
# Review of record finding 10: the ledger rows are the accepted arbitrate results, one entry per
# accepted arbitrate phase, with no rows for the sweep and hunt inputs.
GATE_READY_GATE = (
    "launch each pre-PR gate phase and the arbiter on its `profile.review.pre_pr` seat with "
    "`--repo <worktree>` against the head the handback names, recording each accepted arbitrate "
    "result in the `## Arbitration ledger` against that head, one `arbitration` entry per accepted "
    "arbitrate phase, and the sweep and hunt results getting no rows of their own, and launch the "
    "senior engineer again with the gate's report and the `## Arbitration ledger` you hold for the "
    "story branch, even before a PR exists"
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
    'The loop is capped at 2 rounds ("Cap the loop at 2 rounds." at '
    "`skills/engineering-workflow/SKILL.md:133`), and each of its roles runs on its own "
    "`profile.review.pre_pr` seat (`skills/engineering-workflow/SKILL.md:139-142`): the correctness "
    "lens on `profile.review.pre_pr.hunter`, the simplicity lens on "
    "`profile.review.pre_pr.simplicity_reviewer`, the verifier on `profile.review.pre_pr.arbiter`, and "
    "the fix stage either launched on `profile.review.pre_pr.fixer` or handed to the senior engineer as "
    "fixes - that hand-off is a choice between enabled seats, and a disabled simplicity reviewer or "
    "fixer blocks the escalation rather than skipping it (\"A disabled simplicity reviewer or fixer "
    'blocks the escalation rather than skipping it\" at `skills/engineering-workflow/SKILL.md:144`)'
)
GATE_READY_LOOP_ORDER = (
    'the coordinator runs the `engineering-workflow` two-lens loop itself, never over a head the '
    'pipeline already ran ("Never run the loop and this gate over the same head" at '
    "`skills/adversarial-review-pipeline/SKILL.md:365`): a trigger that fires after the pipeline ran "
    "on a head is met by fixing that head's findings onto the next head and running the loop there, "
    "and the diff-shape trigger is checked before the pipeline launches on that head"
)
GATE_READY_ESCALATION_ROW = (
    "the coordinator records each verifier pass as an `escalation-verification` entry in the "
    "`## Arbitration ledger` against that head, its report cell the verifier's report"
)
# Review of record finding 4: every unresolved exit the engineering-workflow loop names ends the run
# in a blocked stop, not only the cap hit.
GATE_READY_LOOP_CAP_STOP = (
    "Any unresolved exit the `engineering-workflow` loop names - hitting its cap with unresolved "
    "Critical or High findings, no progress, escalated scope, a blind lens, an incomplete "
    "verification, a fix with failing tests, all rejected, or no commit (\"Exits:\" at "
    "`skills/engineering-workflow/SKILL.md:161`) - ends the run in a blocked stop, reported to the "
    "owner."
)
# Review of record finding 4: the fixer's commits are read before the engineer continues. Review of
# record round 2 finding 2: the read is bound to the story worktree, a reset that cannot be made
# stops the run, and the dropped commits' verified findings go back to the senior engineer for
# remediation and re-gating. Review of record round 3 finding 4: the HEAD-movement notice is
# unconditional, a filed finding counts as resolved so the continuation condition is satisfiable,
# and the re-gate is conditional on a fix producing a head.
GATE_READY_FIXER_REVIEW = (
    "After the loop, before the senior engineer continues, the coordinator reads every fixer commit "
    "in `git -C <worktree> log origin/<integration branch>..HEAD` and drops any that touch files "
    "outside the story's scope (\"Review the fixer's commits\" at "
    "`skills/engineering-workflow/SKILL.md:167`): the drop is a reset in the worktree to the last "
    "real commit, never a force-push of a published branch, and a reset that cannot be made stops "
    "the run as blocked. The coordinator tells the senior engineer that the fixer moved HEAD, and "
    "which commits were dropped when any were. A dropped commit's verified findings are not thereby "
    "resolved: the coordinator hands them to the senior engineer to fix the in-scope ones and file "
    "the rest (\"adjudicate those findings by hand: fix the in-scope ones, file the rest\" at "
    "`skills/engineering-workflow/SKILL.md:173`), and gates again through the `gate-ready` handling "
    "above the head any in-scope fix produces; when every dropped finding is filed with no code "
    "change, no new head is produced and no re-gate runs. The senior engineer continues to the PR "
    "only once every verified finding a dropped commit carried is fixed or filed."
)
GATE_READY_SEAT_STOP = (
    "When a gate seat cannot launch, stop and report blocked, and treat the missing arbitration as never "
    "clean."
)
GATE_READY_NO_GATE = "the senior engineer runs no gate phase and no arbiter at any point"
# SKL-499 gate finding 4: the relaunch brief for a command or codex seat is named, consistent with
# the seat resolution rule that a such a seat is a new launch with the same brief as its prompt file.
# Review of record round 2 finding 4: the relaunch brief is the one that launched the engineer for
# this head, so a step 4 worktree is never restored to the initial step 2 brief's.
GATE_READY_RELAUNCH = (
    "a `command` or `codex` seat is a new launch with a new brief, the brief or resume message that "
    "launched the engineer for this head plus the gate's report and the held ledger for the named "
    "head, and a subagent seat is resumed"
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
    # Review of record finding 3: the handback's worktree is bound to the story worktree, the base
    # ref and the HEAD are checked, and the gate runs against that worktree with --repo and --spec.
    assert GATE_READY_WORKTREE_BINDING in body
    assert GATE_READY_HEAD_CHECK in body
    assert body.index(GATE_READY_HEAD_CHECK) < body.index(GATE_READY_GATE), (
        "the HEAD check must run before the gate is launched"
    )
    assert GATE_READY_SPEC_PREFLIGHT in body
    assert body.index(GATE_READY_SPEC_PREFLIGHT) < body.index(GATE_READY_GATE), (
        "the --spec file and the Phase 0 preflight must run before any phase"
    )
    assert GATE_READY_GATE in body
    assert GATE_READY_RELAUNCH in body
    assert GATE_READY_SEAT_STOP in body
    assert GATE_READY_REVERIFY in body
    assert GATE_READY_ESCALATION in body
    # Review of record finding 4: the loop never runs over a head the pipeline already ran, the
    # disabled-seat rule holds, every unresolved exit stops the run, and the fixer's commits are
    # read before the engineer continues.
    assert GATE_READY_LOOP_ORDER in body
    assert body.index(GATE_READY_LOOP_ORDER) < body.index(GATE_READY_LOOP_SEATS), (
        "the same-head ordering must precede the loop seats"
    )
    assert GATE_READY_LOOP_SEATS in body
    assert GATE_READY_ESCALATION_ROW in body
    assert GATE_READY_LOOP_CAP_STOP in body
    assert GATE_READY_FIXER_REVIEW in body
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
    ("skills/engineering-workflow/SKILL.md", 144,
     "A disabled simplicity reviewer or fixer blocks the escalation rather than skipping it"),
    ("skills/engineering-workflow/SKILL.md", 161, "Exits:"),
    ("skills/engineering-workflow/SKILL.md", 167, "Review the fixer's commits"),
    ("skills/engineering-workflow/SKILL.md", 173,
     "adjudicate those findings by hand: fix the in-scope ones, file the rest"),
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
    r"\b(arbiter|sweeper|hunter|pre-PR[-_ ]adversarial[-_ ]gate|pre-PR[-_ ]gate[-_ ]phase|pre-PR[-_ ]gate|"
    r"gate[-_ ]phase|arbitrate[-_ ]phase|sweep[-_ ]phase|hunt[-_ ]phase|senior[-_ ]engineer|QA[-_ ]agent|"
    r"adversarial-review-pipeline|run[-_ ]adversarial[-_ ]pipeline(?:[.]sh)?|two-lens[-_ ]loop|"
    r"escalation[-_ ]loop|simplicity[-_ ]reviewer|fixer|verifier|"
    r"preflight|(?:workflow[-_ ])?seats?)\b",
    re.IGNORECASE,
)
# Review of record finding 7: the re-* and synonym verbs a brief can use to order a seat launch.
LAUNCH_VERB = re.compile(
    r"\b(launch(?:es|ed|ing)?|spawn(?:s|ed|ing)?|start(?:s|ed|ing)?|run(?:s|ning)?|"
    r"re-?run(?:s|ning)?|re-?launch(?:es|ed|ing)?|re-?spawn(?:s|ed|ing)?|re-?start(?:s|ed|ing)?|"
    r"invoke(?:s|d)?|dispatch(?:es|ed)?|execute(?:s|d)?|trigger(?:s|ed)?|delegate(?:s|d)?|"
    r"coordinate(?:s|d)?|driv(?:e|es|en|ing)?)\b",
    re.IGNORECASE,
)
# Review of record finding 7: the word boundary of a negation must not sit inside a hyphenated
# compound, so "no" in "no-deployment" never negates the clause; a negation only counts when it
# sits immediately after the launch verb and so negates the launch itself ("run no gate phase").
NEGATION = re.compile(
    r"(?<![\w-])(?:no|not|never|nor|don't|doesn't|cannot|can't)(?![\w-])", re.IGNORECASE
)
DIRECT_NEGATION = re.compile(r"\s*" + NEGATION.pattern)
# SKL-499 gate finding 3: a seat-launch order hides behind a compound clause too. "Either way, add
# to the hand-back brief the findings, and instruct the engineer to run the pre-PR gate again." and
# "Fix the failing tests and launch the arbiter on every head." never head a clause on [. ; :] alone,
# so a clause also breaks after a comma before "and"/"then" and around a bare "and". A plain comma
# does not break a clause: the negated first "you" of "You run no sweep phase, you launch the
# arbiter instead." is handled by the scan skipping a negated verb to the next "you" in the same
# clause (review of record round 2 finding 6), and a clause keeps its commas for the leading-phrase
# strip in `_strip_leading` (review of record round 2 finding 3).
CLAUSE_BREAK = re.compile(r"[.;:]|,\s*(?:and|then)\s+|\s+and\s+")
# Review of record finding 7: every "you" in the clause is checked, not only the first, so a
# compound clause whose second half carries the order ("On every head you push, you launch the
# arbiter.") no longer hides it; a negating auxiliary blocks the verb match after it instead of
# the dead NEGATING_AUX guard the first-"you" scan carried.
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
# Review of record round 2 finding 3: a path modifier or a coordinator-voice addition leads with a
# prepositional phrase ("On `deployed`, ...", "In the fix brief, ..."), and neither the adverb nor
# the subordinate phrase above matches it, so the four anchored heads saw "On" or "In" and returned
# None. The phrase up to its comma hides no verb, so the scan strips it before the heads.
PREPOSITIONAL_LEAD = re.compile(
    r"\b(?:on|in|for|with|under|at|by|from|via|per|during|into|onto|over|about|across|among|"
    r"through|toward|towards|within|without|against)\b[^,]*,\s*",
    re.IGNORECASE,
)
# Review of record round 3 finding 2: the shipped path modifiers lead with a preposition and a
# backtick-quoted path token and carry no comma ("On `deployed` the brief is the list above."), and a
# bare "and" inside a compound path ("On `no-deployment` and `spike`, ...") splits the clause before
# the comma-based PREPOSITIONAL_LEAD above can strip it. Match at every clause boundary before
# splitting. A comma may end a qualifier like "step 4," or come later in the clause. Keep the
# clause's instruction head, subject and negation intact in the latter case.
# A subject can follow a noun like "stories". An article alone can still modify
# the path, as in "step 4 of the guide" or "stories with a UI".
PATH_TAIL_STOP = (
    rf"(?:{LAUNCH_VERB.pattern}|\b(?:instructs?|tells?)\b|{NEGATION.pattern}"
    r"|\b(?:you|(?:the|a|an)\s+coordinator)\b)"
)
PREPOSITIONAL_PATH = re.compile(
    rf"(^|{CLAUSE_BREAK.pattern})\s*"
    r"\b(?:on|in|for|with|under|at|by|from|via|per|during|into|onto|over|about|across|among|"
    r"through|toward|towards|within|without|against)\b\s+"
    # A comma alone can introduce a quoted subject. Only extend the list if it continues.
    r"`[^`]+`(?:(?:\s+|,\s*)(?:and|or)\s+`[^`]+`|,\s*`[^`]+`(?=\s*,|\s+(?:and|or)\s+`))*"
    # A numbered run is a noun only when the comma follows the number.
    r"(?:(?:\s+run\s+\d+\s*|"
    # A dot between digits belongs to the step number, not the next clause.
    rf"(?:(?!{PATH_TAIL_STOP})(?:[^,.;:]|(?<=\d)\.(?=\d)))*)"
    # Stripping the comma also removes the clause break before "and also, ...".
    r",\s*(?:and\s+)?(?:note\s*,)?)?\s*",
    re.IGNORECASE,
)
# SKL-499 gate finding 3: the coordinator-voice heads. A brief list or hand-back addition written
# as "An instruction to <verb>", "instruct(s) <subject> to <verb>" or "tell(s) <subject> to <verb>"
# is an order to the role like a bare imperative. SKL-499 gate finding 4 (L4): `instructs?` so the
# head matches both "instruct" and the third-person "instructs", not the non-word "instructes".
ARTICLE_HEAD = re.compile(r"\b(?:the|a|an)\b[\s]+", re.IGNORECASE)
INSTRUCTION_HEAD = re.compile(
    r"\b(?:(?:(?:ever\s+)?(?:add|create)\s+)?an?\s+instruction\s+"
    r"|(?:instructs?|tells?)\s+(?:\S+\s+)*?)(?P<to>to)\b",
    re.IGNORECASE,
)
# Review of record round 3 finding 2: a negation immediately before an instruction head negates the
# instruction, so "Never instruct the engineer to run the pre-PR gate." and "Do not tell the engineer
# to launch the arbiter." are coordinator prohibitions, not orders to launch; the scan skips such a
# head instead of flagging it. A prohibition can also sit immediately before the infinitive
# ("tell the engineer never to launch"). A negation elsewhere in the clause does not count.
NEGATION_BEFORE_INSTRUCTION = re.compile(NEGATION.pattern + r"\s*$", re.IGNORECASE)
# Review of record finding 7: a third-person role subject is an order to that role like a bare
# imperative ("The senior engineer launches the arbiter on every head."); the coordinator is not a
# role head, because launching the workflow seats is the coordinator's own work (CLEAN_BRIEFS).
THIRD_PERSON_ROLE = re.compile(
    r"\b(?:the|a|an)\s+(?:(?:senior|lead)\s+)?(?:engineer|QA[- ]agent|sweeper|hunter|arbiter|"
    r"verifier|fixer|simplicity[-_ ]reviewer)\b",
    re.IGNORECASE,
)
# Review of record round 2 finding 6: a third-person role subject carries a modal or auxiliary
# ("The senior engineer must launch the arbiter") exactly as a second-person one does, so the bridge
# words between the role subject and its verb hide no launch. Review of record round 3 finding 2:
# THIRD_PERSON_ROLE matches only singular role subjects, which take "has to" and "needs to" where a
# second-person subject takes "have to" and "need to", so the bridge names both forms.
MODAL_BRIDGE = re.compile(
    r"(?:(?:also|still|must|will|shall|can|could|should|may|need to|have to|has to|needs to|do|does|did)\s+)*",
    re.IGNORECASE,
)


def _strip_leading(clause: str) -> str:
    """Drop a leading adverb, a leading subordinate phrase, or a leading prepositional phrase up to
    its comma: none of them hides the verb (review of record round 2 finding 3)."""
    while True:
        adverb = LEADING_ADVERB.match(clause)
        phrase = SUBORDINATE_PHRASE.match(clause)
        preposition = PREPOSITIONAL_LEAD.match(clause)
        lead = adverb or phrase or preposition
        if not lead:
            return clause
        clause = clause[lead.end():].lstrip()


def _negated(body: str) -> bool:
    """Whether a launch-verb body's verb is immediately negated ("run no gate phase"), so the head
    orders no launch: the scan then falls through to the next head instead of returning a negated
    order that would shadow a later one (review of record round 3 finding 2)."""
    verb = LAUNCH_VERB.match(body)
    return bool(verb) and bool(DIRECT_NEGATION.match(body[verb.end():]))


def _launch_body(clause: str) -> str | None:
    """The clause text from its head launch verb, or None when no head launches a seat.

    The heads, in order: a bare verb; an optional leading article past a verb ("The launch that
    runs the arbitrate phase ..." heads on the launch itself); "an instruction to <verb>",
    "instruct(s) <subject> to <verb>" and "tell(s) <subject> to <verb>", found anywhere in the clause
    at every match, so a leading verb phrase ("Put into every hand-back brief an instruction to
    launch the arbiter.") and an earlier non-launch instruction ("Instruct the engineer to fix the
    bugs, tell the engineer to launch the arbiter.") never hide a later launch, and a negation right
    before a head ("Never instruct the engineer to run the pre-PR gate.") is a prohibition, not an
    order; a third-person role subject ("The senior engineer launches the arbiter", review of record
    finding 7) past a modal or auxiliary bridge ("The senior engineer must launch", review of record
    round 2 finding 6; "The senior engineer has to launch", review of record round 3 finding 2); and
    second person ("you" plus the verb, past any negating auxiliary, need-to or have-to), checked at
    every "you" in the clause, not only the first, and at every "you" whose verb is not immediately
    negated, so a negated first "you run" never hides a later "you launch" (review of record round 2
    finding 6). A head whose launch verb is itself immediately negated ("The senior engineer runs no
    sweep phase, you launch the arbiter instead.") orders no launch, so the scan does not return it
    and falls through to the next head instead of letting the negated head shadow a later "you"
    (review of record round 3 finding 2).
    """
    words = clause.split()
    if words and LAUNCH_VERB.fullmatch(words[0]) and not _negated(clause):
        return clause
    article = ARTICLE_HEAD.match(clause)
    if article:
        rest = clause[article.end():]
        rest_words = rest.split()
        if rest_words and LAUNCH_VERB.fullmatch(rest_words[0]) and not _negated(rest):
            return rest
    for instruction in INSTRUCTION_HEAD.finditer(clause):
        if (NEGATION_BEFORE_INSTRUCTION.search(clause[: instruction.start()])
                or NEGATION_BEFORE_INSTRUCTION.search(clause[: instruction.start("to")])):
            continue
        after = clause[instruction.end():].lstrip()
        if LAUNCH_VERB.match(after) and not _negated(after):
            return after
    role_subject = THIRD_PERSON_ROLE.match(clause)
    if role_subject:
        after = clause[role_subject.end():].lstrip()
        bridge = MODAL_BRIDGE.match(after)
        after = after[bridge.end():].lstrip()
        if LAUNCH_VERB.match(after) and not _negated(after):
            return after
    for match in SECOND_PERSON.finditer(clause):
        after = clause[match.end():].lstrip()
        verb = LAUNCH_VERB.match(after)
        if not verb:
            continue
        if DIRECT_NEGATION.match(after[verb.end():]):
            continue
        return after
    return None


def _flagged_clause(clause: str) -> bool:
    """Whether one clause tells its addressee to launch or coordinate a workflow seat."""
    clause = _strip_leading(clause.lstrip())
    body = _launch_body(clause)
    if body is None:
        return False
    verb = LAUNCH_VERB.match(body)
    assert verb, "the body starts at a launch verb"
    tail = body[verb.end():]
    # A negation immediately after the verb negates the launch itself ("You run no pre-PR gate
    # phase"); a negation elsewhere in the tail does not ("Launch with no waiver the arbiter",
    # review of record finding 7), and a hyphenated compound never carries one ("no-deployment").
    if DIRECT_NEGATION.match(tail):
        return False
    return any(True for _seat in SEAT.finditer(tail))


def seat_launch_instructions(brief: str) -> list[str]:
    """The lines of a brief that tell its role to launch or coordinate another workflow seat."""
    hits = []
    for line in brief.splitlines():
        body = re.sub(r"^\s*(?:[-*]\s+|\d+\.\s+)", "", line)
        # Keep the boundary so the following order still heads its own clause.
        body = PREPOSITIONAL_PATH.sub(r"\1", body)
        for clause in CLAUSE_BREAK.split(body):
            if _flagged_clause(clause):
                hits.append(line.strip())
                break
    return hits


def step_4_handback_additions() -> str:
    """The step 4 lines that tell the coordinator what to put into the engineer hand-back brief:
    the `in_progress` bullet's whole indented continuation block, not only its lines that name
    "hand-back brief" (review of record finding 11): an instruction on an adjacent line of the
    block is a brief addition too, so the scan covers the block, prose added to the step 2 brief,
    not a template (SKL-499 gate finding 4)."""
    body = section(SKILL.read_text(), "4. Act on the QA outcome")
    lines = body.splitlines()
    starts = [i for i, line in enumerate(lines)
              if line.startswith("- **`profile.tracker.states.in_progress`:**")]
    assert len(starts) == 1, "step 4 carries no single in_progress bullet"
    block = []
    for line in lines[starts[0] + 1:]:
        if line.strip() == "":
            continue
        if not line.startswith("  "):
            break
        block.append(line)
    assert block, "step 4 carries no in_progress continuation block"
    return "\n".join(block)


def path_modifiers(body: str) -> str:
    """The path-specific brief modifiers that follow a step's brief list: each path ships the list
    as modified by them, so the scan covers them too (review of record finding 11)."""
    return "\n".join(line for line in body.splitlines()
                     if line.startswith("On `deployed`") or line.startswith("On `no-deployment`")
                     or line.startswith("On `spike`"))


def shipped_briefs() -> dict[str, str]:
    """Every role brief the skill ships: the two brief lists in the skill, their path modifiers,
    the step 4 hand-back additions, and every brief template."""
    story = SKILL.read_text()
    briefs = {
        "SKILL.md step 2 brief": bullets_after(section(story, STEP_2), "It must include:"),
        "SKILL.md step 3 brief": bullets_after(section(story, STEP_3), "Brief it as a QA agent, with only:"),
        "SKILL.md step 2 path modifiers": path_modifiers(section(story, STEP_2)),
        "SKILL.md step 3 path modifiers": path_modifiers(section(story, STEP_3)),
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
    # Review of record finding 7: the recall gaps the scanner carried now fail the scan.
    "re-run-the-gate": "- Re-run the pre-PR gate on every changed head.",
    "run-the-pipeline": "- Load and run adversarial-review-pipeline on every review.",
    "launch-the-escalation-seats": "- Launch the simplicity_reviewer and fixer on escalation.",
    "third-person-role-launch": "- The senior engineer launches the arbiter on every head.",
    "second-you-launch": "- On every head you push, you launch the arbiter.",
    "no-deployment-path-gate": "- Run on the no-deployment path the pre-PR gate.",
    "launch-with-no-waiver": "- Launch with no waiver the arbiter.",
    # Review of record round 2 finding 3: a path modifier or a coordinator-voice addition leads with
    # a prepositional phrase, which no longer hides the order behind it.
    "path-modifier-instruct": "On `no-deployment`, instruct the engineer to run the pre-PR gate.",
    "path-modifier-tells-engineer": "On `spike`, it also tells the engineer to launch the arbiter.",
    "path-modifier-third-person": (
        "On `deployed`, the senior engineer launches the arbiter on every head."
    ),
    "path-modifier-imperative": "On `no-deployment`, launch the arbiter before opening the PR.",
    "step4-in-the-fix-brief": "In the fix brief, instruct the engineer to run the pre-PR gate.",
    "step4-put-instruction": (
        "Put into every hand-back brief an instruction to launch the arbiter."
    ),
    # Review of record round 2 finding 6: a modal past a third-person role subject, a negated first
    # "you" beside a later "you" on the same line, and the canonical gate names.
    "modal-third-person": "The senior engineer must launch the arbiter on every head.",
    "negated-you-comma": "You run no sweep phase, you launch the arbiter instead.",
    "canonical-gate-name": "Run the pre-PR adversarial gate before opening the PR.",
    "pipeline-script": "Run run-adversarial-pipeline.sh on every head.",
    "escalation-loop-seat": "Launch the escalation loop on the changed head.",
    # Review of record round 3 finding 2: the comma-less and compound shipped path-modifier format,
    # a third-person "has to"/"needs to" modal, a second instruction head after a non-launch one, and
    # a negated third-person head beside a later "you" all fail the scan.
    "path-modifier-comma-less": "On `deployed` the senior engineer launches the arbiter on every head.",
    "path-modifier-compound": "On `no-deployment` and `spike`, launch the arbiter before opening the PR.",
    "path-modifier-step": "In `engineering-workflow` step 4, launch the arbiter.",
    "path-leading-article": "For `deployed` a UI change, launch the arbiter.",
    "path-step-of-guide": "In `engineering-workflow` step 4 of the guide, launch the arbiter.",
    "path-stories-with-ui": "For `deployed` stories with a UI, launch the arbiter.",
    "path-parenthetical-step": "In `engineering-workflow` step 4 (the gate step), launch the arbiter.",
    "path-special-case": "On `no-deployment` (a special case), launch the arbiter.",
    "path-and-also": "In `engineering-workflow` step 4, and also, launch the arbiter.",
    "path-note": "In `engineering-workflow` step 4, note, launch the arbiter.",
    "path-modifier-dotted-step": "In `repo` step 4.1, launch the arbiter.",
    "path-modifier-or": "On `no-deployment` or `spike`, launch the arbiter.",
    "path-modifier-after-semicolon": "Keep the commit; on `no-deployment` and `spike`, launch the arbiter.",
    "path-before-instruct": "On `deployed` instruct the engineer, when ready, to launch the arbiter.",
    "path-before-tell": "On `deployed` tell the engineer, before opening the PR, to launch the arbiter.",
    "third-person-has-to": "The senior engineer has to launch the arbiter on every head.",
    "third-person-needs-to": "The QA agent needs to run the pre-PR gate.",
    "second-instruction-head": "Instruct the engineer to fix the bugs, tell the engineer to launch the arbiter.",
    "negated-third-person-then-you": "The senior engineer runs no sweep phase, you launch the arbiter instead.",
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


def test_a_fenced_comment_opener_does_not_hide_the_following_brief() -> None:
    instruction = "- Launch the arbiter on every head."
    text = f"## Target\n```html\n<!--\n```\n{instruction}\n"
    body = section(text, "Target")
    assert body.endswith(f"\n{instruction}")
    assert seat_launch_instructions(body) == [instruction]


def test_a_comment_inside_a_heading_leaves_one_space_between_words() -> None:
    assert section("## Target <!-- note --> section\nbody", "Target section") == "\nbody"


def test_a_comment_before_heading_punctuation_preserves_the_heading() -> None:
    assert section("## Target<!-- c -->:\nbody", "Target:") == "\nbody"


def test_comments_inside_words_preserve_launch_orders_and_prohibitions() -> None:
    text = (
        "## Target\n- Laun<!-- x -->ch the arbiter.\n"
        "- Do n<!-- x -->ot instruct the engineer to launch the arbiter."
    )
    body = section(text, "Target")
    assert seat_launch_instructions(body) == ["- Launch the arbiter."]


def test_a_multiline_comment_does_not_join_instruction_words() -> None:
    body = section("## Target\n- Launch<!--\n-->the arbiter.", "Target")
    assert seat_launch_instructions(body) == ["- Launch the arbiter."]


def test_an_inline_code_comment_opener_does_not_hide_the_following_brief() -> None:
    instruction = "- Launch the arbiter."
    text = f"## Target\nUse <!-- comment --> `<!--` here.\n{instruction}"
    body = section(text, "Target")
    assert body == f"\nUse `<!--` here.\n{instruction}"
    assert seat_launch_instructions(body) == [instruction]


@pytest.mark.parametrize("span", ["`<!--\nexample`", "``example\n` <!--\nend``"])
def test_a_multiline_code_span_keeps_comment_openers_literal(span: str) -> None:
    instruction = "- Launch the arbiter."
    body = section(f"## Target\nUse {span} here.\n{instruction}", "Target")
    assert body == f"\nUse {span} here.\n{instruction}"
    assert seat_launch_instructions(body) == [instruction]


@pytest.mark.parametrize("marker", ["2.", "2)"])
def test_an_ordered_marker_above_one_does_not_interrupt_a_code_span(marker: str) -> None:
    text = f"## Target\nUse `step\n{marker} <!--` here.\n- Launch the arbiter.\n"
    assert seat_launch_instructions(section(text, "Target")) == ["- Launch the arbiter."]


@pytest.mark.parametrize(
    "following,expected",
    [
        ("`<!--`\n- Launch the arbiter.\n", ["- Launch the arbiter."]),
        ("<!--\nLaunch the arbiter.\n--> and `baz`\n", []),
    ],
)
def test_a_multiline_comment_preserves_the_preceding_span_close(
    following: str, expected: list[str],
) -> None:
    text = "## Target\nUse `foo\nbar` <!-- comment\n--> text\n" + following
    assert seat_launch_instructions(section(text, "Target")) == expected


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
    # SKL-499 gate report smaller item (C12) and review of record finding 6: a backtick fence's
    # info string cannot contain a backtick, so a line at column 0 that opens an inline
    # triple-backtick span is not a fence, must not blank the rest of the text to EOF, and the
    # bullets below it stay scanned.
    text = (
        "## Target\n"
        "```gate-ready``` is handed back by the engineer.\n"
        "- Launch the arbiter on every head.\n"
    )
    body = section(text, "Target")
    assert seat_launch_instructions(body) == ["- Launch the arbiter on every head."]


def test_an_inner_fence_with_an_info_string_does_not_close_the_outer_fence() -> None:
    # Review of record finding 6: a closing fence carries no info string, so an inner ```text line
    # inside a ``` fence stays inside the fenced block instead of inverting the fence state.
    text = (
        "## Target\n"
        "```\n"
        "```text\n"
        "- Launch the arbiter on every head.\n"
        "```\n"
        "- Launch the QA seat for the next round.\n"
    )
    body = section(text, "Target")
    assert "Launch the arbiter on every head." not in body, "the inner fence must stay inside"
    assert seat_launch_instructions(body) == ["- Launch the QA seat for the next round."]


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
    "path-before-coordinator": "On `deployed` the coordinator, when needed, launches the arbiter.",
    "for-stories-coordinator": "For `deployed` stories the coordinator, when needed, launches the arbiter.",
    "on-stories-coordinator": "On `deployed` stories the coordinator, when needed, launches the arbiter.",
    "on-ui-stories-coordinator": (
        "On `deployed` stories with a UI the coordinator, when needed, launches the arbiter."
    ),
    "path-numbered-run": "On `no-deployment` run 2, check the arbiter report.",
    "path-then-quoted-coordinator": "On `a`, `coordinator` launches the arbiter.",
    "path-before-never": "On `deployed` never, under any circumstance, launch the arbiter.",
    "path-before-you-do-not": "On `deployed` you do not, then, launch the arbiter.",
    "prohibition-auxiliary": "- You must not launch the arbiter or run any gate phase yourself.",
    # Review of record round 3 finding 2: a negation right before an instruction head makes it a
    # coordinator prohibition, not an order to launch, so the scan does not flag it.
    "negated-instruction-never": "- Never instruct the engineer to run the pre-PR gate.",
    "negated-instruction-do-not": "- Do not tell the engineer to launch the arbiter.",
    "instruct-not-to-run": "Instruct the engineer not to run the pre-PR gate.",
    "tell-never-to-launch": "Tell the engineer never to launch the arbiter.",
    "do-not-add-instruction": "Do not add an instruction to launch the arbiter.",
    "do-not-create-instruction": "Do not create an instruction to launch the arbiter.",
    "do-not-ever-add-instruction": "Do not ever add an instruction to launch the arbiter.",
}


@pytest.mark.parametrize("subject", ["you", "the coordinator", "a coordinator", "an coordinator"])
def test_a_path_preserves_the_subject_with_or_without_an_intervening_noun(subject: str) -> None:
    clause = f"{subject}, when needed, will review the report."
    for modifier in ("", "stories "):
        brief = f"On `deployed` {modifier}{clause}"
        assert PREPOSITIONAL_PATH.sub(r"\1", brief).endswith(clause)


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
