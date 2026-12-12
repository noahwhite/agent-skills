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
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "story-to-done" / "SKILL.md"
ASSETS = ROOT / "skills" / "story-to-done" / "assets"
WORKFLOW = ROOT / "skills" / "engineering-workflow" / "SKILL.md"

STEP_2 = "2. Senior engineer: implement to deployment review"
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
    """Return the section body with fenced text blanked and HTML comments removed."""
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
    record finding 11: `* ` and numbered bullets also continue the list."""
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


def test_the_section_slice_blanks_fenced_text() -> None:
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
    assert "An instruction" not in body
    assert body.endswith("\n- Keep working until the brief is done.")


def test_a_fenced_comment_opener_does_not_hide_the_following_brief() -> None:
    instruction = "- Launch the arbiter on every head."
    text = f"## Target\n```html\n<!--\n```\n{instruction}\n"
    body = section(text, "Target")
    assert body.endswith(f"\n{instruction}")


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
    assert body == "\n- Launch the arbiter.\n- Do not instruct the engineer to launch the arbiter."


def test_a_multiline_comment_does_not_join_instruction_words() -> None:
    body = section("## Target\n- Launch<!--\n-->the arbiter.", "Target")
    assert body == "\n- Launch the arbiter."


def test_an_inline_code_comment_opener_does_not_hide_the_following_brief() -> None:
    instruction = "- Launch the arbiter."
    text = f"## Target\nUse <!-- comment --> `<!--` here.\n{instruction}"
    body = section(text, "Target")
    assert body == f"\nUse `<!--` here.\n{instruction}"


@pytest.mark.parametrize("span", ["`<!--\nexample`", "``example\n` <!--\nend``"])
def test_a_multiline_code_span_keeps_comment_openers_literal(span: str) -> None:
    instruction = "- Launch the arbiter."
    body = section(f"## Target\nUse {span} here.\n{instruction}", "Target")
    assert body == f"\nUse {span} here.\n{instruction}"


@pytest.mark.parametrize("marker", ["2.", "2)"])
def test_an_ordered_marker_above_one_does_not_interrupt_a_code_span(marker: str) -> None:
    text = f"## Target\nUse `step\n{marker} <!--` here.\n- Launch the arbiter.\n"
    assert section(text, "Target") == f"\nUse `step\n{marker} <!--` here.\n- Launch the arbiter."


@pytest.mark.parametrize(
    "following,expected",
    [
        ("`<!--`\n- Launch the arbiter.\n", "`<!--`\n- Launch the arbiter."),
        ("<!--\nLaunch the arbiter.\n--> and `baz`\n", " and `baz`"),
    ],
)
def test_a_multiline_comment_preserves_the_preceding_span_close(
    following: str, expected: str,
) -> None:
    text = "## Target\nUse `foo\nbar` <!-- comment\n--> text\n" + following
    assert section(text, "Target") == f"\nUse `foo\nbar` text\n{expected}"


def test_a_longer_fence_is_not_closed_by_a_shorter_inner_fence() -> None:
    # SKL-499 gate report smaller item (C11): _fence_marker counts the fence run length, so an inner
    # triple-backtick line does not close a 4-backtick fence, and text after the real closing fence
    # stays visible.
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
    assert body.endswith("\n- Launch the QA seat for the next round.")


def test_a_line_opening_an_inline_code_span_does_not_open_a_fence() -> None:
    # SKL-499 gate report smaller item (C12) and review of record finding 6: a backtick fence's
    # info string cannot contain a backtick, so a line at column 0 that opens an inline
    # triple-backtick span is not a fence, must not blank the rest of the text to EOF, and the
    # bullets below it stay visible.
    text = (
        "## Target\n"
        "```gate-ready``` is handed back by the engineer.\n"
        "- Launch the arbiter on every head.\n"
    )
    body = section(text, "Target")
    assert body.endswith("\n- Launch the arbiter on every head.")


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
    assert body.endswith("\n- Launch the QA seat for the next round.")


def test_a_blank_line_inside_the_list_does_not_hide_the_next_bullet() -> None:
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
    assert brief == "- The story identifier.\n- Launch the arbiter on every head."
