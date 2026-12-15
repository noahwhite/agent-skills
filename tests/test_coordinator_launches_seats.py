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

SKL-516 narrows the last rule to every launch: only the root session launches agents and
orchestrates them - the workflow seats, each pre-PR gate phase, the arbiter, the review of record's
reviewer and adjudicator, and the QA evidence PR's reviewers - no launched role launches, resumes or
orchestrates any agent, model or reviewer process, and no "stays allowed" carve-out remains. Each
role brief tells the role to launch none and to hand back `review-ready` with the full head SHA
whenever a step needs a review the coordinator runs; the coordinator steps launch the review of
record's reviewer and adjudicator on their `profile.review` seats, record their reports and return
them to the role that posts the review of record. Each skill a role loads
(`engineering-workflow`, `qa-verification`, `adversarial-review-pipeline`) states that under
story-to-done the caller supplies every reviewer, adjudicator and phase report and the role launches
none.

The engineer brief carries the gate exchange: at `engineering-workflow` step 4 the engineer hands the
gated head back as `gate-ready` without opening the PR, and step 2's coordinator logic classifies that
handback before the step 0 read-back and the blocked stop, launches each pre-PR gate phase and the
arbiter on the named head, records the results, and resumes the engineer with the gate's report. The
coordinator is the sole writer of the gate and arbiter ledger rows; the engineer returns the ledger it
was given unchanged and adds no arbitration rows.
"""

import re
from collections import Counter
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


def _outside_fences(text: str) -> str:
    """Blank fenced examples so their headings and comment openers stay literal."""
    lines = text.splitlines()
    fence: tuple[str, int] | None = None
    in_comment = False
    for i, line in enumerate(lines):
        marker = None if in_comment else _fence_marker(line)
        if fence is None:
            if not marker:
                # Only prose can start a comment, and fences inside it are literal.
                for token in re.findall(r"<!--|-->", line):
                    in_comment = token == "<!--"
                continue
            fence = marker[:2]
        elif marker and marker[0] == fence[0] and marker[1] >= fence[1] and not marker[2]:
            fence = None
        lines[i] = ""
    return "\n".join(lines)


def _prose(text: str) -> str:
    """Return text with fenced code blocks blanked and HTML comments removed."""
    # Keep a word break across spaces or multiline comments, but join split words.
    return re.sub(
        r" ?<!--.*?(?:-->|\Z) ?",
        lambda m: " " if "\n" in m[0] or m[0] != m[0].strip() else "",
        _outside_fences(text),
        flags=re.DOTALL,
    )


def section(text: str, heading: str) -> str:
    """Return the section body with fenced text blanked and HTML comments removed."""
    blanked = _prose(text)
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
    record finding 11: `* `, `+ ` and numbered bullets also continue the list."""
    lines = body.splitlines()
    assert intro in lines, f"no intro line {intro!r} in the body"
    start = lines.index(intro) + 1
    brief = []
    for line in lines[start:]:
        if not line.strip():
            continue
        if not (line.startswith(("- ", "* ", "+ "))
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
# AC5 (SKL-499): no launched role coordinates. SKL-516: only the root session launches agents and
# orchestrates them, and no launched role launches, resumes or orchestrates any agent.
NO_ROLE_COORDINATES = "No role the coordinator launches acts as coordinator"
ROOT_SESSION_ONLY = (
    "Only the root session launches agents and orchestrates them, and passes each report to the role "
    "that needs it: the workflow seats, each pre-PR gate phase, the arbiter, the review of record's "
    "reviewer and adjudicator, and the QA evidence PR's reviewers are all launches of the root session"
)
NO_ROLE_LAUNCHES = "No launched role launches, resumes or orchestrates any agent, model or reviewer process"

# AC2's brief side: the engineer brief bullet, as one line in the step 2 brief list and in the asset.
# SKL-516: the role launches no agent, model or reviewer process and orchestrates none, and hands
# back `review-ready` with the full head SHA whenever a step needs a review the coordinator runs.
ENGINEER_BRIEF_GATE_RULE = (
    "You run no pre-PR gate phase and no arbiter, and you launch no agent, model or reviewer "
    "process and orchestrate none: the coordinator launches each pre-PR gate phase and the arbiter "
    "on its own seat, and the review of record's reviewer and adjudicator on their `profile.review` "
    "seats. When a step needs a review the coordinator runs, hand back `review-ready` with the full "
    "head SHA; the coordinator supplies the report."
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


def test_the_section_states_only_the_root_session_launches_and_no_launched_role_launches() -> None:
    text = coordination()
    assert NO_ROLE_COORDINATES in text
    assert ROOT_SESSION_ONLY in text
    assert NO_ROLE_LAUNCHES in text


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


# SKL-516 AC3: each skill a story-to-done role is told to load states that under story-to-done the
# caller supplies every reviewer, adjudicator and phase report and the role launches none.
QA_SKILL = ROOT / "skills" / "qa-verification" / "SKILL.md"
PIPELINE = ROOT / "skills" / "adversarial-review-pipeline" / "SKILL.md"
CALLER_SUPPLIES_EVERY_REPORT = (
    "Under story-to-done the caller supplies every reviewer, adjudicator and phase report, and the "
    "role launches none"
)
WORKFLOW_OPTIONAL_REVIEWERS_OVERRIDE = (
    "Under story-to-done the caller launches each enabled `profile.review.optional_reviewers` "
    "entry and returns the report, and the role launches none."
)
WORKFLOW_SHADOW_ADJUDICATORS_OVERRIDE = (
    "Under story-to-done the caller launches each enabled `profile.review.shadow_adjudicators` "
    "entry and returns the report, and the role launches none."
)


def test_each_skill_a_role_loads_states_the_caller_supplies_every_report() -> None:
    for path in (WORKFLOW, QA_SKILL, PIPELINE):
        text = path.read_text()
        assert text.count(CALLER_SUPPLIES_EVERY_REPORT) == 1, path


def test_engineering_workflow_overrides_optional_reviewers_and_shadow_adjudicators_under_story_to_done() -> None:
    text = WORKFLOW.read_text()
    assert WORKFLOW_OPTIONAL_REVIEWERS_OVERRIDE in section(text, "6. Optional reviewers (never blocking)")
    assert WORKFLOW_SHADOW_ADJUDICATORS_OVERRIDE in section(text, "7. Review of record (required)")


# SKL-516 AC5: no role brief or role-facing skill text under story-to-done tells a role to launch,
# resume, coordinate, orchestrate, invoke, dispatch, delegate, run or start another agent, reviewers
# included. The guard scans every role-facing text (Coordination, both step brief lists, every
# `assets/brief-*.md` fragment `render-brief.py` assembles, and the full prose of
# `engineering-workflow`, `qa-verification` and `adversarial-review-pipeline`, with no
# `story-to-done` token keying) against a pinned section-keyed `Counter` of
# `(source, enclosing h2 heading, sentence)`: any added, duplicated or moved sentence carrying a
# launch verb fails until it is reviewed and allowlisted as coordinator-only, outside-only,
# non-agent, or covered by a story-to-done override in its section.
# This guard is lexical: a launch phrased without one of the listed verbs is caught by review and
# not by this test. `coordinator` and `coordination` are the noun forms the skill's own rules are
# written in, so only the verb forms match; `run` and `start` match only their verb word forms so
# nouns such as "runtime" and "startup" do not churn the inventory.
LAUNCH_VERB = re.compile(
    r"\b(?:launch\w*|spawn\w*|resum\w*|coordinat(?:e|es|ed|ing)|orchestrat\w*"
    r"|invok\w*|dispatch\w*|delegat\w*|run(?:s|ning)?|start(?:s|ed|ing)?)\b",
    re.IGNORECASE,
)
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])[*_`\"'\u201d)\]]*\s+")
BLOCK_SPLIT = re.compile(
    r"\n\s*\n+|\n(?=\s*(?:[-*+]|\d+\.)\s)|\n(?=\s*#{1,6}\s)|\n(?=\s*\|)|\n(?=\s*>)"
)
SCANNED_SKILLS: dict[str, Path] = {
    "engineering-workflow": WORKFLOW,
    "qa-verification": QA_SKILL,
    "adversarial-review-pipeline": PIPELINE,
}
SKILL_NAME_IN_BACKTICKS = re.compile(r"`([a-z0-9][a-z0-9-]*)`")
LOAD_SENTENCE = re.compile(r"\bload(?:s|ed|ing)?\b", re.IGNORECASE)


def _prose_sentences_by_h2(text: str) -> list[tuple[str, str]]:
    """Split prose into (enclosing h2 heading, sentence) pairs across paragraphs, headings, bullets, tables and punctuation."""
    result: list[tuple[str, str]] = []
    h2 = ""
    for block in BLOCK_SPLIT.split(_prose(text)):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        if re.match(r"^#{1,6}\s", lines[0]):
            if re.match(r"^##\s", lines[0]):
                h2 = lines[0][2:].strip()
            elif re.match(r"^#\s", lines[0]):
                h2 = ""
            result.append((h2, lines[0]))
            lines = lines[1:]
        joined = " ".join(lines)
        if not joined:
            continue
        for sent in SENTENCE_SPLIT.split(joined):
            cleaned = sent.strip()
            if cleaned:
                result.append((h2, cleaned))
    return result


def launch_entries(text: str) -> list[tuple[str, str]]:
    """Every (enclosing h2 heading, sentence) pair of `text` that carries a launch verb."""
    return [(h2, s) for h2, s in _prose_sentences_by_h2(text) if LAUNCH_VERB.search(s)]


def launch_sentences(text: str) -> list[str]:
    """Every prose sentence of `text` that carries a launch verb."""
    return [s for _, s in launch_entries(text)]


def role_facing() -> dict[str, str]:
    story = SKILL.read_text()
    brief_assets = sorted(ASSETS.glob("brief-*.md"))
    assert brief_assets, f"no brief-*.md assets found under {ASSETS}"
    sources: dict[str, str] = {
        "coordination": coordination(),
        "step 2 brief": bullets_after(section(story, STEP_2), "It must include:"),
        "step 3 brief": bullets_after(
            section(story, "3. QA agent: verify the deployed story"),
            "Brief it as a QA agent, with only:",
        ),
    }
    for path in brief_assets:
        sources[path.name] = path.read_text()
    for name, path in SCANNED_SKILLS.items():
        sources[name] = path.read_text()
    return sources


# Pinned section-keyed Counter inventory of every role-facing sentence that carries a launch verb.
# Each `(source, enclosing h2 heading, sentence)` entry is reviewed as coordinator-only,
# outside-story-to-done, a non-agent command/check, a role prohibition, or covered by a
# story-to-done caller-supplies override in its section. Keying by source and enclosing h2 heading
# and pinning exact counts ensures a sentence cannot pass if copied to another place, moved to a
# different section, or added to any brief asset fragment.
LAUNCH_INVENTORY: Counter[tuple[str, str, str]] = Counter({
    ('coordination', '', "In a top-level run, the session that loaded this skill is the coordinator: it coordinates the workflow by launching each workflow seat on that seat's resolved runtime, and moves the workflow between the roles."): 1,
    ('coordination', '', 'A workflow seat is a role this workflow launches: the senior engineer, the QA agent, each pre-PR gate phase runner, and the arbiter.'): 1,
    ('coordination', '', 'The senior engineer and the QA agent run as a subagent or as a shell-launched process on their resolved runtime, under the seat resolution rules above.'): 1,
    ('coordination', '', "Each gate phase runner and the arbiter launches under the rules the skill owning its phase sets, on the entry's own runtime, model and command; the trust confirmation, the codex sandbox flag and the placeholder set of the seat resolution rules above govern the two role seats only, and a gate seat's launch never takes its sandbox, trust or placeholder rules from them."): 1,
    ('coordination', '', "The coordinator launches each pre-PR gate phase and the arbiter, each on its own seat, using capabilities available today; the pipeline script's existing single-phase invocation is one option."): 1,
    ('coordination', '', "The senior engineer runs no pre-PR gate phase and no arbiter; the coordinator supplies the engineer with the gate's report for the head under review, as `engineering-workflow` step 4 states."): 1,
    ('coordination', '', 'The coordinator runs the gate\'s re-gate base: the first gate of the story passes `--base origin/<integration branch> --story-base origin/<integration branch>`, a re-gate after a fix must pass `--delta --story-base origin/<integration branch>`, and when `--delta` exits 12 because no accepted run is an ancestor of HEAD (usually after a rebase onto a moved base) the re-gate must pass `--base origin/<integration branch> --story-base origin/<integration branch>`, a full review the script never falls back to by itself (`adversarial-review-pipeline`, "Delta re-gate and reuse").'): 1,
    ('coordination', '', "The launch that runs the arbitrate phase passes `profile.review.pre_pr.arbiter.model` verbatim to `--model`, and the entry's name to `--agent`."): 1,
    ('coordination', '', 'No role the coordinator launches acts as coordinator: each role does only its own work under the brief this skill gives it.'): 1,
    ('coordination', '', "Only the root session launches agents and orchestrates them, and passes each report to the role that needs it: the workflow seats, each pre-PR gate phase, the arbiter, the review of record's reviewer and adjudicator, and the QA evidence PR's reviewers are all launches of the root session."): 1,
    ('coordination', '', 'No launched role launches, resumes or orchestrates any agent, model or reviewer process.'): 1,
    ('step 2 brief', '', "The coordinator resumes you, or relaunches you on your seat, with the gate's report for the head under review; that report is the gate's output (`engineering-workflow` step 4)."): 1,
    ('step 2 brief', '', 'If the report carries findings the arbiter ruled valid, fix them, prove the fixes with the real-check rule, commit the new head in your worktree, and hand back `gate-ready` for that head again; open no PR and run no gate phase yourself.'): 1,
    ('step 2 brief', '', 'When the report you were resumed or relaunched with carries nothing to fix, you continue with the PR, the review of record, the merge, the deploy, and the move to `profile.tracker.states.in_deployment_review`.'): 1,
    ('step 2 brief', '', '- A round is one arbitration (the `adversarial-review-pipeline` arbitrate phase accepted by the script) or one escalation verification (the verifier pass of the gated two-lens loop in the Escalation section of `engineering-workflow`, run on `profile.review.pre_pr.arbiter`) of one head; a re-run at an unchanged head is a new round, and any changed head, whether from a step 4 fix, a rebase, a merge or a force-push, starts a new round.'): 1,
    ('step 2 brief', '', 'The ledger has one entry for every round run on that PR, including every QA-triggered fix round, with a `kind` of `arbitration` or `escalation-verification`, and its rounds are numbered contiguously from 1 per PR.'): 1,
    ('step 2 brief', '', '- The real-check rule: report a change done only with the output of a real check that exercises it (tests, type-checker, build, the changed command, or for infrastructure a plan or dry run against the target); a syntax-only check, or a check that failed to start, does not count.'): 1,
    ('step 2 brief', '', 'If no real check can run, the report names the check not run and why.'): 1,
    ('step 2 brief', '', "- Don't start review or hardening rounds, or launch reviewer subagents, beyond the review gates this brief and the skills it tells you to load define."): 1,
    ('step 2 brief', '', "You run no pre-PR gate phase and no arbiter, and you launch no agent, model or reviewer process and orchestrate none: the coordinator launches each pre-PR gate phase and the arbiter on its own seat, and the review of record's reviewer and adjudicator on their `profile.review` seats."): 1,
    ('step 2 brief', '', 'When a step needs a review the coordinator runs, hand back `review-ready` with the full head SHA; the coordinator supplies the report.'): 1,
    ('step 2 brief', '', '- The merge rules: a review of record binds only to the exact head it reviewed, so any change to the head, including an update-branch, needs a delta review posted before merging; every merge must run the merge guard in `references/code-review.md` and carry the reviewed full head SHA as the expected-head condition (on GitHub, `gh pr merge <n> --match-head-commit <full reviewed SHA>`).'): 1,
    ('step 2 brief', '', '- The git rule: run every commit-creating git command with the git identity already configured and, when `profile.git.signed_commits` is true, the signing already configured; never pass `-c user.name`, `-c user.email`, `--author`, `GIT_AUTHOR_*` or `GIT_COMMITTER_*`, never write `user.name` or `user.email` with `git config`, and when signing is on never pass `-c user.signingkey`, `-c gpg.'): 1,
    ('step 2 brief', '', '- The shell rule: run each shell step as one simple command with literal values; never assign a variable and use it in the same command (`W=<path>; git -C $W ...'): 1,
    ('step 2 brief', '', 'result into a later argument of the same command - run the inner command as its own call and use its literal output in the next call; and never prefix a command with an inline `VAR="$SECRET"` assignment - rely on the credential the session environment or the tool\'s own credential configuration already provides (for `gh`, its stored auth), and never set a credential per command.'): 1,
    ('step 2 brief', '', '- A "Track your work" paragraph: before starting, write a fine-grained checklist file at the full path you give it in that subdirectory (`<scratch>/senior-engineer/senior-engineer-todo.md`, `- [ ]` and `- [x]` items, one per slice step, test, gate round, review round, remediation, deploy, verification, and wait, the current step marked `(in progress)`) and update it at every step.'): 1,
    ('step 3 brief', '', 'When step 2 did not run in this engagement, use the environment the user named; if they named none, leave it out so `qa-verification` picks its default.'): 1,
    ('step 3 brief', '', "- Don't start review or hardening rounds, or launch reviewer subagents, beyond the review gates this brief and the skills it tells you to load define."): 1,
    ('step 3 brief', '', "You run no pre-PR gate phase and no arbiter, and you launch no agent, model or reviewer process and orchestrate none: the coordinator launches each pre-PR gate phase and the arbiter on its own seat, and the evidence PR's review of record's reviewer and adjudicator on their `profile.review` seats."): 1,
    ('step 3 brief', '', 'When a step needs a review the coordinator runs, hand back `review-ready` with the full head SHA; the coordinator supplies the report.'): 1,
    ('step 3 brief', '', '- The merge rules: a review of record binds only to the exact head it reviewed, so any change to the head, including an update-branch, needs a delta review posted before merging; every merge must run the merge guard in `references/code-review.md` and carry the reviewed full head SHA as the expected-head condition (on GitHub, `gh pr merge <n> --match-head-commit <full reviewed SHA>`).'): 1,
    ('step 3 brief', '', '- The git rule: run every commit-creating git command with the git identity already configured and, when `profile.git.signed_commits` is true, the signing already configured; never pass `-c user.name`, `-c user.email`, `--author`, `GIT_AUTHOR_*` or `GIT_COMMITTER_*`, never write `user.name` or `user.email` with `git config`, and when signing is on never pass `-c user.signingkey`, `-c gpg.'): 1,
    ('step 3 brief', '', '- The shell rule: run each shell step as one simple command with literal values; never assign a variable and use it in the same command (`W=<path>; git -C $W ...'): 1,
    ('step 3 brief', '', 'result into a later argument of the same command - run the inner command as its own call and use its literal output in the next call; and never prefix a command with an inline `VAR="$SECRET"` assignment - rely on the credential the session environment or the tool\'s own credential configuration already provides (for `gh`, its stored auth), and never set a credential per command.'): 1,
    ('brief-engineer-deployed.md', '', '- A round is one arbitration (the `adversarial-review-pipeline` arbitrate phase accepted by the script) or one escalation verification (the verifier pass of the gated two-lens loop in the Escalation section of `engineering-workflow`, run on `profile.review.pre_pr.arbiter`) of one head; a re-run at an unchanged head is a new round, and any changed head, whether from a step 4 fix, a rebase, a merge or a force-push, starts a new round.'): 1,
    ('brief-engineer-deployed.md', '', 'The ledger has one entry for every round run on that PR, including every QA-triggered fix round, with a `kind` of `arbitration` or `escalation-verification`, and its rounds are numbered contiguously from 1 per PR.'): 1,
    ('brief-engineer-no-deployment.md', '', '- A round is one arbitration (the `adversarial-review-pipeline` arbitrate phase accepted by the script) or one escalation verification (the verifier pass of the gated two-lens loop in the Escalation section of `engineering-workflow`, run on `profile.review.pre_pr.arbiter`) of one head; a re-run at an unchanged head is a new round, and any changed head, whether from a step 4 fix, a rebase, a merge or a force-push, starts a new round.'): 1,
    ('brief-engineer-no-deployment.md', '', 'The ledger has one entry for every round run on that PR, including every QA-triggered fix round, with a `kind` of `arbitration` or `escalation-verification`, and its rounds are numbered contiguously from 1 per PR.'): 1,
    ('brief-engineer-spike.md', '', '- The steps from the PR through the merge run only when the spike changes a tracked file.'): 1,
    ('brief-engineer-spike.md', '', '- A round is one arbitration (the `adversarial-review-pipeline` arbitrate phase accepted by the script) or one escalation verification (the verifier pass of the gated two-lens loop in the Escalation section of `engineering-workflow`, run on `profile.review.pre_pr.arbiter`) of one head; a re-run at an unchanged head is a new round, and any changed head, whether from a step 4 fix, a rebase, a merge or a force-push, starts a new round.'): 1,
    ('brief-engineer-spike.md', '', 'The ledger has one entry for every round run on that PR, including every QA-triggered fix round, with a `kind` of `arbitration` or `escalation-verification`, and its rounds are numbered contiguously from 1 per PR.'): 1,
    ('brief-engineer.md', '', "The coordinator resumes you, or relaunches you on your seat, with the gate's report for the head under review; that report is the gate's output (`engineering-workflow` step 4)."): 1,
    ('brief-engineer.md', '', 'If the report carries findings the arbiter ruled valid, fix them, prove the fixes with the real-check rule, commit the new head in your worktree, and hand back `gate-ready` for that head again; open no PR and run no gate phase yourself.'): 1,
    ('brief-engineer.md', '', 'When the report you were resumed or relaunched with carries nothing to fix, you continue with the PR, the review of record, the merge, the deploy, and the move to `profile.tracker.states.in_deployment_review`.'): 1,
    ('brief-engineer.md', '', '- The real-check rule: report a change done only with the output of a real check that exercises it (tests, type-checker, build, the changed command, or for infrastructure a plan or dry run against the target); a syntax-only check, or a check that failed to start, does not count.'): 1,
    ('brief-engineer.md', '', 'If no real check can run, the report names the check not run and why.'): 1,
    ('brief-engineer.md', '', "- Don't start review or hardening rounds, or launch reviewer subagents, beyond the review gates this brief and the skills it tells you to load define."): 1,
    ('brief-engineer.md', '', "You run no pre-PR gate phase and no arbiter, and you launch no agent, model or reviewer process and orchestrate none: the coordinator launches each pre-PR gate phase and the arbiter on its own seat, and the review of record's reviewer and adjudicator on their `profile.review` seats."): 1,
    ('brief-engineer.md', '', 'When a step needs a review the coordinator runs, hand back `review-ready` with the full head SHA; the coordinator supplies the report.'): 1,
    ('brief-engineer.md', '', '- Track your work: before starting, write a fine-grained checklist file at the full path `{{scratch}}/senior-engineer/senior-engineer-todo.md` (`- [ ]` and `- [x]` items, one per slice step, test, gate round, review round, remediation, deploy, verification, and wait, the current step marked `(in progress)`) and update it at every step.'): 1,
    ('brief-qa.md', '', "- Don't start review or hardening rounds, or launch reviewer subagents, beyond the review gates this brief and the skills it tells you to load define."): 1,
    ('brief-qa.md', '', "You run no pre-PR gate phase and no arbiter, and you launch no agent, model or reviewer process and orchestrate none: the coordinator launches each pre-PR gate phase and the arbiter on its own seat, and the evidence PR's review of record's reviewer and adjudicator on their `profile.review` seats."): 1,
    ('brief-qa.md', '', 'When a step needs a review the coordinator runs, hand back `review-ready` with the full head SHA; the coordinator supplies the report.'): 1,
    ('brief-qa.md', '', '- Track your work: before starting, write a fine-grained checklist file at the full path `{{scratch}}/qa-agent-round-{{round}}/qa-agent-round-{{round}}-todo.md` (`- [ ]` and `- [x]` items, the current step marked `(in progress)`) and update it at every step.'): 1,
    ('brief-rules.md', '', '- The merge rules: a review of record binds only to the exact head it reviewed, so any change to the head, including an update-branch, needs a delta review posted before merging; every merge must run the merge guard in `references/code-review.md` and carry the reviewed full head SHA as the expected-head condition (on GitHub, `gh pr merge <n> --match-head-commit <full reviewed SHA>`).'): 1,
    ('brief-rules.md', '', '- The git rule: run every commit-creating git command with the git identity already configured and, when `profile.git.signed_commits` is true, the signing already configured; never pass `-c user.name`, `-c user.email`, `--author`, `GIT_AUTHOR_*` or `GIT_COMMITTER_*`, never write `user.name` or `user.email` with `git config`, and when signing is on never pass `-c user.signingkey`, `-c gpg.'): 1,
    ('brief-rules.md', '', '- The shell rule: run each shell step as one simple command with literal values; never assign a variable and use it in the same command (`W=<path>; git -C $W ...'): 1,
    ('brief-rules.md', '', 'result into a later argument of the same command - run the inner command as its own call and use its literal output in the next call; and never prefix a command with an inline `VAR="$SECRET"` assignment - rely on the credential the session environment or the tool\'s own credential configuration already provides (for `gh`, its stored auth), and never set a credential per command.'): 1,
    ('engineering-workflow', 'Before step 1', '- [references/merge-approval.md](references/merge-approval.md): the delegated merge-approval handshake: request, wake, wait, approve or bounce, and re-request when the head changes (step 10).'): 1,
    ('engineering-workflow', 'Before step 1', 'Run every script in `scripts/` by its installed absolute path (`<skill dir>/scripts/<name>`, where `<skill dir>` is the absolute directory your runtime loaded this skill from) with the current directory in the consumer repository; the consumer repository does not contain them.'): 1,
    ('engineering-workflow', 'Before step 1', 'Each script except `select-path.py` targets the repository of the current directory, or the one `--repo <dir>` names, never its own location, and refuses to run in the skills repository itself unless `--repo` names it.'): 1,
    ('engineering-workflow', 'Before step 1', '`select-path.py` takes no `--repo`: it reads the profile of the repository holding the current directory, so run it from inside the target repository, as "Select the path" below states.'): 1,
    ('engineering-workflow', '1. Triage the story', 'If the story is not refined and pointed, run `story-refinement` first; a Bug, an Investigation or a Spike is never pointed, so for one of those types refined is enough.'): 1,
    ('engineering-workflow', '1. Triage the story', 'It runs the independent refinement, the accept round, the secret pointing, the consensus check, and, where the check calls for them, the high/low discussion and consensus; for a Bug, an Investigation or a Spike it runs the refinement and the accept round only.'): 1,
    ('engineering-workflow', '1. Triage the story', 'Select the run\'s path as "Select the path" below states, before any later step runs.'): 1,
    ('engineering-workflow', '1. Triage the story', 'A run follows exactly one path: `spike`, `no-deployment` or `deployed`.'): 1,
    ('engineering-workflow', '1. Triage the story', 'Select the path before any later step runs.'): 1,
    ('engineering-workflow', '1. Triage the story', "From inside the target repository, run `python3 <skill dir>/scripts/select-path.py --title='<story title>'`, where `<skill dir>` is the absolute directory your runtime loaded this skill from."): 1,
    ('engineering-workflow', '1. Triage the story', 'On an `ask:` line, when the user invoked this skill directly, ask the user and accept only `spike`, `no-deployment` or `deployed` as the answer, which is the path; when this skill runs as a story-to-done role, stop and quote the `ask:` line in the handback.'): 1,
    ('engineering-workflow', '1. Triage the story', 'The selected path governs the whole run.'): 1,
    ('engineering-workflow', '2. Plan slices', 'When the brief, or a later message resuming you, names a `worktree:` path, work in that worktree from then on and leave any earlier one, run every repository command (git, tests, builds, scripts and `gh`) with that worktree as the working directory or the repository argument, and cut no other story worktree, after confirming that its branch is based on the base the branch rule in `references/github.md` selects (`origin/<profile.git.integration_branch>` by default) and recutting it per the worktree rule in `references/github.md` if it is not; without a `worktree:` line, cut the branch and worktree as the sentence above states.'): 1,
    ('engineering-workflow', '3. TDD per slice', 'Run the focused tests.'): 1,
    ('engineering-workflow', '3. TDD per slice', 'Run broader validation periodically and before the PR.'): 1,
    ('engineering-workflow', '3. TDD per slice', 'Full-suite evidence is satisfied once per PR head, by the local `uv run --locked pytest -q` run or by that head\'s passing CI "Repository tests" step, never both.'): 1,
    ('engineering-workflow', '3. TDD per slice', 'Credit the CI step only when it ran on the current PR head or on a verified identical tree: record the head and either the local result or the CI run link with the tested SHA, and run the local suite when equivalence cannot be verified.'): 1,
    ('engineering-workflow', '3. TDD per slice', 'Any PR a spike produces runs every gate steps 4 to 10 define: the `spike` path changes no gate, waiver, admin override or expected-head condition.'): 1,
    ('engineering-workflow', '4. Pre-PR adversarial gate (required)', "Load the `adversarial-review-pipeline` skill and run it to completion on every review; its arbitration report is this gate's output."): 1,
    ('engineering-workflow', '4. Pre-PR adversarial gate (required)', 'The re-gate base follows that skill\'s "Delta re-gate and reuse" section: the first gate of a story passes `--base origin/<integration branch> --story-base origin/<integration branch>`, a re-gate after a fix must pass `--delta --story-base origin/<integration branch>`, and when `--delta` exits 12 because no accepted run is an ancestor of HEAD (usually after a rebase onto a moved base) the re-gate must pass `--base origin/<integration branch> --story-base origin/<integration branch>`, a full review the script never falls back to by itself.'): 1,
    ('engineering-workflow', '4. Pre-PR adversarial gate (required)', "When the caller supplies the gate's report for the head under review, that report is the gate's output and the engineer runs no gate phase."): 1,
    ('engineering-workflow', '4. Pre-PR adversarial gate (required)', 'Never run the loop and the pipeline over the same head.'): 1,
    ('engineering-workflow', '4. Pre-PR adversarial gate (required)', 'The optional accelerator below writes neither line and saves no report, so a round whose report must be cited runs this stage by hand.'): 1,
    ('engineering-workflow', '4. Pre-PR adversarial gate (required)', 'The fixer fixes the verified findings it agrees with, rejects the rest with a reason, runs the focused tests and commits.'): 1,
    ('engineering-workflow', '4. Pre-PR adversarial gate (required)', 'Put the rule that an agent runs each shell step as one simple command with literal values (`references/github.md`, Tooling) in the prompt you give the fixer, including a prompt file when the fixer runs as a shell command.'): 1,
    ('engineering-workflow', '4. Pre-PR adversarial gate (required)', 'Everywhere else, drive the rounds by hand as above: spawn the two reviewers in parallel, then a clean, neutral verifier subagent, then fix (or spawn the fixer) and repeat only while new verified blocking findings appear.'): 1,
    ('engineering-workflow', '4. Pre-PR adversarial gate (required)', 'Brief the fixer with the git rule: run every commit-creating git command with the git identity already configured and, when `profile.git.signed_commits` is true, the signing already configured; never pass `-c user.name`, `-c user.email`, `--author`, `GIT_AUTHOR_*` or `GIT_COMMITTER_*`, never write `user.name` or `user.email` with `git config`, and when signing is on never pass `-c user.signingkey`, `-c gpg.'): 1,
    ('engineering-workflow', '5. Prepare the PR', "Run the complete applicable test suite, plus the repository's formatters, linters, type checks, static analysis and build."): 1,
    ('engineering-workflow', '5. Prepare the PR', 'Full-suite evidence is satisfied once per PR head, by the local `uv run --locked pytest -q` run or by that head\'s passing CI "Repository tests" step, never both.'): 1,
    ('engineering-workflow', '5. Prepare the PR', 'Credit the CI step only when it ran on the current PR head or on a verified identical tree: record the head and either the local result or the CI run link with the tested SHA, and run the local suite when equivalence cannot be verified.'): 1,
    ('engineering-workflow', '6. Optional reviewers (never blocking)', 'For each entry in `profile.review.optional_reviewers`, run one review right after the PR opens, skipping any entry whose `enabled` is `false`.'): 1,
    ('engineering-workflow', '6. Optional reviewers (never blocking)', 'Under story-to-done the caller launches each enabled `profile.review.optional_reviewers` entry and returns the report, and the role launches none.'): 1,
    ('engineering-workflow', '6. Optional reviewers (never blocking)', 'A disabled entry launches nothing: no process, no subagent, no report file, and the evidence records "<name>: disabled".'): 1,
    ('engineering-workflow', '6. Optional reviewers (never blocking)', "Pass the entry's value to the launcher as `--enabled true` or `--enabled false`, the lowercase literal its `enabled` key renders to, with an entry that omits the key passing `--enabled true`."): 1,
    ('engineering-workflow', '6. Optional reviewers (never blocking)', 'The launcher refuses to launch and writes no report for the false value, so the skip is enforced rather than trusted to the caller.'): 1,
    ('engineering-workflow', '6. Optional reviewers (never blocking)', '[scripts/batched-diff-review.sh](scripts/batched-diff-review.sh) is a generic launcher: build `--agent-cmd` from the entry and pass `--base origin/<integration branch>`.'): 1,
    ('engineering-workflow', '6. Optional reviewers (never blocking)', 'It batches the diff by a line budget with a cross-file blueprint, runs the reviewer in an empty directory with no repository access, and writes a report ending in PASS, FAIL or INCOMPLETE.'): 1,
    ('engineering-workflow', '6. Optional reviewers (never blocking)', '- After code changes, re-run the relevant tests and the optional reviewer at the new head, over its enabled entries only.'): 1,
    ('engineering-workflow', '7. Review of record (required)', 'Run the gate in `references/code-review.md` once the PR is open: `profile.review.reviewer` reviews the head in a throwaway worktree, then `profile.review.adjudicator`, a clean, neutral agent, verifies each finding against the code.'): 1,
    ('engineering-workflow', '7. Review of record (required)', "Under story-to-done the caller supplies every reviewer, adjudicator and phase report, and the role launches none: the caller launches the review of record's reviewer and adjudicator on their `profile.review` seats and returns both reports to the role, which posts the review of record."): 1,
    ('engineering-workflow', '7. Review of record (required)', 'If `profile.review.shadow_adjudicators` is set, run each one as `references/code-review.md` describes; it records agreement only and never gates the merge.'): 1,
    ('engineering-workflow', '7. Review of record (required)', 'Under story-to-done the caller launches each enabled `profile.review.shadow_adjudicators` entry and returns the report, and the role launches none.'): 1,
    ('engineering-workflow', '8. Remediate', 'Run focused, then broader, validation.'): 1,
    ('engineering-workflow', '9. Merge readiness', 'Full-suite evidence is satisfied once per PR head, by the local `uv run --locked pytest -q` run or by that head\'s passing CI "Repository tests" step, never both.'): 1,
    ('engineering-workflow', '9. Merge readiness', 'Credit the CI step only when it ran on the current PR head or on a verified identical tree: record the head and either the local result or the CI run link with the tested SHA, and run the local suite when equivalence cannot be verified.'): 1,
    ('engineering-workflow', '10. Merge', 'Re-read the live PR, run the merge guard in `references/code-review.md`, and confirm the head SHA still matches the approval, the required checks are green, and the PR is mergeable; merge with the approved full head SHA as an expected-head condition, and if the merge command cannot carry one, stop and report the merge blocked instead of merging unguarded.'): 1,
    ('engineering-workflow', '10. Merge', '- If `profile.review.merge_owner` is `agent`: run the merge guard in `references/code-review.md`, then merge with `profile.git.merge_method` and the reviewed full head SHA as the expected-head condition (on GitHub, `gh pr merge <n> --match-head-commit <full reviewed SHA>` plus the merge-method flag), per `references/github.md`, and confirm the PR is actually merged.'): 1,
    ('engineering-workflow', '10. Merge', '- If it is `human`: tell the user the PR is merge-ready (link, head SHA, review-of-record `--comment` PR review link, its `html_url`) and wait; resume at step 11 once it is merged.'): 1,
    ('engineering-workflow', '11. Deploy and verify', 'This step runs on the `deployed` path only.'): 1,
    ('engineering-workflow', '11. Deploy and verify', 'Every step up to and including the merge runs on those two paths as on the `deployed` path, except steps 4 to 10 when the "Spike with no tracked-file change" subsection lets a spike skip them.'): 1,
    ('engineering-workflow', '11. Deploy and verify', 'Confirm the deployed build is the merged commit using its `verify` value, then run any smoke or health checks the overlay names.'): 1,
    ('engineering-workflow', '12. Deployment review', 'Run this step once a fetch of `origin` shows the merged commit on `origin/<profile.git.integration_branch>` (`git merge-base --is-ancestor <merged commit> origin/<profile.git.integration_branch>` exits 0).'): 1,
    ('engineering-workflow', '12. Deployment review', 'For a spike with no tracked-file change, run it instead once the checks repeated immediately before this step still show no tracked-file change and each deliverable is linked on the story as a comment or an attachment.'): 1,
    ('engineering-workflow', 'Operational rules', '- The pre-PR gate and the review of record are separate stages; never count a pre-PR review run as the PR review.'): 1,
    ('engineering-workflow', 'Operational rules', '- Never use AI review output as proof that tests pass; run the tests.'): 1,
    ('engineering-workflow', 'Completion summary', '- tests and checks run;'): 1,
    ('engineering-workflow', 'Completion summary', '- pre-PR gate result (phases run, escalation rounds if any, findings resolved or justified);'): 1,
    ('qa-verification', '', 'Use when asked to QA, verify, validate, acceptance-test, deployment-review, post-deploy check, or run QA against a story that is in deployment review, or to check whether a story\'s acceptance criteria hold in a deployed environment (for example "does ABC-123 pass on dev?").'): 1,
    ('qa-verification', '', "This workflow starts there: it validates a deployed story's acceptance criteria (AC) and Definition of Done (DoD) against the live environment, with reproducible evidence, then decides the story's next state."): 1,
    ('qa-verification', '', "When this workflow runs as a delegated QA agent, that agent is clean and neutral as `references/code-review.md` defines: briefed with the story identifier, the environment, and the AC and DoD only, never the implementer's view or expected verdicts."): 1,
    ('qa-verification', '', 'The deployed story, live environment and deployed behavior above belong to the `deployed` path, one of the three paths "The run\'s path" below defines.'): 1,
    ('qa-verification', '', "A delegated QA agent's brief may also state the run's path, and on the `no-deployment` and `spike` paths it names that path's target in place of the environment."): 1,
    ('qa-verification', "The run's path", "## The run's path"): 1,
    ('qa-verification', "The run's path", 'A run follows exactly one path: `spike`, `no-deployment` or `deployed`.'): 1,
    ('qa-verification', "The run's path", 'Select the path before any verification runs.'): 1,
    ('qa-verification', "The run's path", "From inside the target repository, run `python3 <skill dir>/scripts/select-path.py --title='<story title>'`, where `<skill dir>` is the absolute directory your runtime loaded this skill from."): 1,
    ('qa-verification', "The run's path", 'On an `ask:` line, when the user invoked this skill directly, ask the user and accept only `spike`, `no-deployment` or `deployed` as the answer, which is the path; when this skill runs as a story-to-done role, stop and quote the `ask:` line in the handback.'): 1,
    ('qa-verification', "The run's path", 'The selected path governs the whole run.'): 1,
    ('qa-verification', 'The environment under test', 'Never run QA mutations against an environment with `profile.environments[].production` set.'): 1,
    ('qa-verification', 'The environment under test', '- QA credentials are read-only where the lane allows it, come from the secrets manager at run time, and are never written to disk, argv, logs, or evidence.'): 1,
    ('qa-verification', 'The environment under test', '- If the overlay provides a smoke check across all lanes, run it first and confirm every lane is green before per-story work.'): 1,
    ('qa-verification', '2. Map each AC to a lane and pick fixtures', '- If no fixture has the required shape, say so, and prefer seeding a named, reusable fixture over synthesizing per-run state.'): 1,
    ('qa-verification', '3. Drive the surface and capture evidence', 'Write a probe (browser automation or a lane CLI) and run it under the QA identity on the QA runner or workstation the overlay names.'): 1,
    ('qa-verification', '4. Adjudicate and record', "This is a diff read, not a rebuild: rerunning or mutating the suite is `engineering-workflow`'s job, and a green local run says nothing about what runs in the environment under test."): 1,
    ('qa-verification', '5. Check the evidence into the repository', 'Outside story-to-done, launch the reviewer and the adjudicator in the foreground where the runtime supports it, so each stays awaitable until it exits.'): 1,
    ('qa-verification', '5. Check the evidence into the repository', "Under story-to-done the caller supplies every reviewer, adjudicator and phase report, and the role launches none: the caller launches the evidence PR's reviewer and adjudicator on their `profile.review` seats and returns both reports to the role, which posts the review of record."): 1,
    ('qa-verification', '5. Check the evidence into the repository', 'Outside story-to-done, these two launches are the gate commands.'): 1,
    ('qa-verification', '5. Check the evidence into the repository', 'A gate command the runtime moves to the background is still running: wait for it to exit and read its report before the run continues.'): 1,
    ('qa-verification', '5. Check the evidence into the repository', "Outside story-to-done, launch each gate command with its report going to a named scratch file, and wait by short foreground checks that each return at once, of the command's exit status and that file (or of the runtime's completion notification for a background subagent), repeated until the command exits; a command killed after its timeout has exited and takes the incomplete stop below."): 1,
    ('qa-verification', '5. Check the evidence into the repository', 'Outside story-to-done, a run never ends while a gate step it launched is still outstanding, and no stop is lawful while a gate command it launched is still running, so a closing message that the review or the adjudication is still running never ends a run.'): 1,
    ('qa-verification', '5. Check the evidence into the repository', 'Once every gate command has exited, the run reads each report and carries on to the bullets below - acting on what the adjudicator rules valid, posting the review of record, the merge guard and the merge - and then to the closing decision in step 6.'): 1,
    ('qa-verification', '5. Check the evidence into the repository', "When a gate command has exited or could not be launched, and the gate still cannot finish - the command exited unsuccessfully, was killed after exceeding a timeout, or left a missing or empty report, or the gate needs an owner action or an access grant the run cannot supply itself - the run stops and reports itself incomplete with the completion summary's incomplete line: it names the unfinished gate step, the reason, and who owns the next action, and never claims successful completion."): 1,
    ('qa-verification', '5. Check the evidence into the repository', '- Merge only on the exact final head with CI finished, never by an admin override over pending checks, and per `profile.review.merge_owner` (hand the merge to the user when it is `human`): run the merge guard in `references/code-review.md` and merge with the reviewed full head SHA as the expected-head condition (on GitHub, `gh pr merge <n> --match-head-commit <full reviewed SHA>`); if the merge command cannot carry it, stop and report the merge blocked.'): 1,
    ('qa-verification', '6. Decide status', 'A pending owner action, a live trigger still to run, or missing access means QA is in flight, not that the story failed.'): 1,
    ('qa-verification', 'Completion summary', 'A run that stops with a gate step still unfinished (the incomplete stop or a blocked merge in step 5) opens its report with the incomplete line `QA incomplete: <unfinished gate step> - <reason> - next action: <owner>`, so it never reads as a finished round.'): 1,
    ('adversarial-review-pipeline', '', '--- name: adversarial-review-pipeline description: >- Run the pre-PR adversarial code-review gate: a deterministic preflight (clean tree, and suite green in a detached worktree at HEAD when the full-suite option is on), a cheap sweep over the diff, an empirical verify-and-hunt pass that mutates and runs code in a throwaway worktree, one bounded arbitration by a strong reviewer, then fix and one bounded re-verify.'): 1,
    ('adversarial-review-pipeline', '', 'Use on every pre-PR review, and when asked to run the adversarial gate, the pre-PR pipeline, or the sweep, hunt and arbitrate review.'): 1,
    ('adversarial-review-pipeline', '', 'The gate every change runs before a PR exists.'): 1,
    ('adversarial-review-pipeline', '', 'It breaks single-model self-validation bias by tiering the work by cost, and it front-loads the two cheapest things that catch the most: a deterministic check that needs no model, and an adversary that mutates and runs code.'): 1,
    ('adversarial-review-pipeline', '', '[references/runtimes.md](references/runtimes.md) maps "spawn a subagent", "scratch directory" and shell-launched agents to your runtime.'): 1,
    ('adversarial-review-pipeline', 'Roles and models', 'If a configured agent cannot run on this runtime, stop and say so (see `references/runtimes.md`, Models).'): 1,
    ('adversarial-review-pipeline', 'Roles and models', "| 2 Verify and hunt | `profile.review.pre_pr.hunter` | For each candidate: mutate, run, report VERIFIED or REFUTED with the command and result, and report NOT-REACHED (budget spent) for any it did not check; hunt only defects those candidates directly point at, inside the dossier's exploration budget; and probe each acceptance rule as its dossier asks | The only phase that proves rather than asserts |"): 1,
    ('adversarial-review-pipeline', 'Roles and models', '| 4 Fix and re-verify | the implementing agent | Fix in-scope findings, re-run each proving mutant (it must now fail), one bounded re-verify | Closes the loop without unbounded ping-pong |'): 1,
    ('adversarial-review-pipeline', 'Roles and models', 'The sweep is configurable: if `profile.review.pre_pr.sweeper` is unset, record "sweep: not configured" and run Phase 2 as hunt only.'): 1,
    ('adversarial-review-pipeline', 'Roles and models', 'A mandatory seat with `enabled: false` is the same blocked gate: `profile/schema.json` refuses such a profile, and a session that finds one stops before any phase starts, so a report can never stand for a seat that never ran.'): 1,
    ('adversarial-review-pipeline', 'Ordering rule (do not violate)', '**Phase 2 runs before any fix.'): 1,
    ('adversarial-review-pipeline', 'Ordering rule (do not violate)', 'Once you start fixing, Phase 2 reviews a moved head: its REFUTED verdicts become artifacts of your own edits rather than an assessment of the diff, and the evidence is wasted.'): 1,
    ('adversarial-review-pipeline', 'The helper script', '[scripts/run-adversarial-pipeline.sh](scripts/run-adversarial-pipeline.sh) runs the preflight and launches each model phase generically.'): 1,
    ('adversarial-review-pipeline', 'The helper script', 'Under story-to-done the caller supplies every reviewer, adjudicator and phase report, and the role launches none: the caller launches each phase on its seat and supplies the role with its report.'): 1,
    ('adversarial-review-pipeline', 'The helper script', 'Invoke it by its installed absolute path, with the current directory in the repository under review.'): 1,
    ('adversarial-review-pipeline', 'The helper script', '`$PIPELINE` in the examples below stands for `<skill dir>/scripts/run-adversarial-pipeline.sh`, where `<skill dir>` is the absolute directory your runtime loaded this skill from; the consumer repository does not contain the script.'): 1,
    ('adversarial-review-pipeline', 'The helper script', 'The script reviews the repository of the current directory, or the one `--repo <dir>` names; it never uses its own location, and it refuses to run in the skills repository itself unless `--repo` names that repository.'): 1,
    ('adversarial-review-pipeline', 'The helper script', 'Every phase belongs to one run, keyed by the base and head commit SHAs, under `git rev-parse --git-path adversarial-pipeline` (worktree-safe); `paths --base "$BASE"` prints the run\'s artifact paths.'): 1,
    ('adversarial-review-pipeline', 'The helper script', '- Each phase deletes its previous artifact before it launches, and accepts only a non-empty report written after that launch whose first line is `REVIEW-RAN: yes`.'): 1,
    ('adversarial-review-pipeline', 'The helper script', '- Each phase refuses to start (exit 13) unless its predecessors are accepted for the same run and the same spec: the sweep needs a PASS preflight, the hunt needs the sweep, and arbitration needs the sweep and the hunt.'): 1,
    ('adversarial-review-pipeline', 'The helper script', '- Re-running a phase, or the preflight, discards every later phase, including a report still in flight (its `record` then exits 15), so arbitration never pairs a new sweep with an old hunt.'): 1,
    ('adversarial-review-pipeline', 'The helper script', '- A new commit is a new run: every phase starts again from the preflight.'): 1,
    ('adversarial-review-pipeline', 'The helper script', '- Every model phase runs in its own throwaway detached worktree at HEAD; no agent runs in the primary checkout.'): 1,
    ('adversarial-review-pipeline', 'The helper script', 'The dossier names no per-run path, so its bytes are the same on any machine: its `CHECKOUT:` line and its scratch sentence refer to `ADVERSARIAL_CHECKOUT` and `ADVERSARIAL_SESSION_SCRATCH`, which `run` exports to the agent.'): 1,
    ('adversarial-review-pipeline', 'The helper script', "Under `run` that worktree is also the agent command's working directory; under `dossier` the subagent is told to work there."): 1,
    ('adversarial-review-pipeline', 'The helper script', "Any part git cannot read (a config it cannot parse, an unreadable index) fails the phase too, before the agent starts when it is unreadable at launch; git's own error text is never forwarded, because it can quote a config value."): 1,
    ('adversarial-review-pipeline', 'The helper script', "for every branch other than the one checked out in the primary checkout when the phase starts (nothing on a detached HEAD), because every worktree shares one config and a sibling session's `git push -u`, `git checkout -b x origin/x`, `gh pr checkout` and branch cleanup write those keys."): 1,
    ('adversarial-review-pipeline', 'The helper script', '- `--test-cmd`: `profile.project.test_command`; `--test-dir` when the suite must run from a subdirectory; the preflight runs it only when `--full-suite` is `on`.'): 1,
    ('adversarial-review-pipeline', 'The helper script', '- `--scratch <dir>`: the absolute path of the scratch directory for this gate pass, passed to every command so the dossiers and throwaway checkouts stay in it; the script gives each run its own directory inside it and hands the directory to the phase agent as `ADVERSARIAL_SESSION_SCRATCH`.'): 1,
    ('adversarial-review-pipeline', 'The helper script', "The script keeps its own run state (accepted phases, logs, stamps) under the repository's git dir (`git rev-parse --git-path adversarial-pipeline`), keyed by base and head: that is the script's state, not a session scratch artifact."): 1,
    ('adversarial-review-pipeline', 'The helper script', "Launching a phase depends on the profile agent's `runtime`:"): 1,
    ('adversarial-review-pipeline', 'The helper script', '- `command`, `codex` or `opencode`: build a command template from the agent definition and pass it as `--agent-cmd` to `run <phase>`.'): 1,
    ('adversarial-review-pipeline', 'The helper script', 'The script fills them as the shell-launched agents rule in [references/runtimes.md](references/runtimes.md) sets, from `ADVERSARIAL_PROMPT_FILE`, `ADVERSARIAL_OUTPUT_FILE` and `ADVERSARIAL_CHECKOUT`, so a placeholder may stand unquoted or inside double quotes; like any shell variable it does not expand inside single quotes, so never put one there.'): 1,
    ('adversarial-review-pipeline', 'The helper script', "For `runtime: opencode`, run it non-interactively with the agent's model and a short instruction to read `{prompt_file}` with its file tools and output only the report."): 1,
    ('adversarial-review-pipeline', 'The helper script', '- A subagent runtime (`claude-code`, or the runtime you are in): run `dossier <phase> --scratch "$scratch"` for every phase.'): 1,
    ('adversarial-review-pipeline', 'The helper script', "Spawn a clean, neutral subagent (its whole brief is the dossier) with the agent's model, tell it to read the dossier and work only in that checkout, give it the checkout's path and the `SESSION-SCRATCH:` path the dossier printed, and save its final report to the phase's artifact path (`paths` prints them)."): 1,
    ('adversarial-review-pipeline', 'The helper script', 'Then run `record <phase>` with the same `--base`, `--spec` and `--no-sweep` as the dossier (for a hunt, also the same `--shard`, or no `--shard` with `ADVERSARIAL_SHARD` unset when the dossier recorded `shard=none`; for arbitration, also the arbiter\'s `--model` and `--agent`, see "Arbiter identity and retained rounds"); it reads the script\'s own run state, not a scratch directory.'): 1,
    ('adversarial-review-pipeline', 'The helper script', "It accepts the report only if it is non-empty, newer than the dossier, starts with `REVIEW-RAN: yes`, its inputs still match the dossier's, and the tripwire saw no change to the primary checkout since the dossier was written."): 1,
    ('adversarial-review-pipeline', 'The helper script', 'Every dossier asks for a first line of `REVIEW-RAN: yes`, or `REVIEW-RAN: no - <reason>` when the agent could not read or run what it needed; keep that instruction in any prompt you write yourself.'): 1,
    ('adversarial-review-pipeline', 'Availability, timeout, progress and diagnosis', 'A phase whose model cannot run is failed with its exit code and reason, never skipped and never substituted.'): 1,
    ('adversarial-review-pipeline', 'Availability, timeout, progress and diagnosis', '`run` performs it; `dossier` and `record` say they do not, and never pretend to have probed.'): 1,
    ('adversarial-review-pipeline', 'Availability, timeout, progress and diagnosis', 'Its only placeholder is `{model}`, filled like the `--agent-cmd` placeholders from `ADVERSARIAL_PROBE_MODEL` (the model id exported to the probe), so `{model}` and `"{model}"` both arrive as one word whatever the id holds; a `run` template that names the model through neither `{model}` nor `ADVERSARIAL_PROBE_MODEL` where the shell expands it is refused with exit 2, and a `{model}` inside single quotes stays literal text, so never put one there.'): 1,
    ('adversarial-review-pipeline', 'Availability, timeout, progress and diagnosis', "It runs with stdin from `/dev/null` in a fresh empty directory under the run's scratch directory, never in the checkout under review, under its own `--probe-timeout` (`ADVERSARIAL_PROBE_TIMEOUT`, default 30 seconds)."): 1,
    ('adversarial-review-pipeline', 'Availability, timeout, progress and diagnosis', 'A probe that exits non-zero, prints a provider error (rate limit, authentication, quota exhaustion, unavailable or unknown model), or outlives its own `--probe-timeout` fails the phase with exit 20 before the dossier is built and before any agent command runs; when the phase deadline is what expired first the phase exits 19 instead, as a timeout kill.'): 1,
    ('adversarial-review-pipeline', 'Availability, timeout, progress and diagnosis', 'A passing probe is not proof that the real call will run: the observed cause is account state on a listed model, so a phase can still fail after a clean check.'): 1,
    ('adversarial-review-pipeline', 'Availability, timeout, progress and diagnosis', 'The agent command runs in its own process group under one SIGKILL deadline of that whole group, and the group is killed when the command returns too, so a child the CLI leaves retrying after the main call failed neither keeps the phase alive nor keeps running past it.'): 1,
    ('adversarial-review-pipeline', 'Availability, timeout, progress and diagnosis', "While the agent runs, `run` writes an elapsed-time line to its own stderr, the first after one second and then at least every 30 seconds (a `run`-only feature: a `dossier` plus `record` subagent flow has no heartbeat), carrying the phase, the elapsed seconds, the configured timeout and the availability-check state, plus one completion line with the elapsed time and the phase's exit status on every exit of the phase attempt, success or failure."): 1,
    ('adversarial-review-pipeline', 'Availability, timeout, progress and diagnosis', 'The phase attempt starts once `run` accepts its agent command, so a `run` refused before that (usage, not a Git repository, a bad base) prints no completion line, because no phase ran.'): 1,
    ('adversarial-review-pipeline', 'Availability, timeout, progress and diagnosis', 'On a non-zero agent exit, a timeout, or a report `accept_phase` rejects, `run` prints the phase, the exit code, the model id when supplied, and the last 40 lines of `${phase}-agent.err` and `${phase}-agent.log`, plus every provider-error line it detects in the full stderr log, so one is never lost past the tail window; `record` prints the phase, the model id when supplied, the reason and the report tail.'): 1,
    ('adversarial-review-pipeline', 'Availability, timeout, progress and diagnosis', "It removes its own launch and binding, so a later `record` of the leftover report fails instead of stamping a report the run declared failed, an interrupt does the same, and a re-run that fails before the agent starts still discards this phase's previous acceptance and every later phase."): 1,
    ('adversarial-review-pipeline', 'Phase 0: preflight (deterministic)', 'Pass the value your brief names; otherwise, from inside the consumer repository, run `python3 <skill dir>/scripts/resolve-full-suite.py --story-key <story key>` and pass the one line it prints.'): 1,
    ('adversarial-review-pipeline', 'Phase 0: preflight (deterministic)', 'With `on` it creates a detached worktree at `HEAD` and runs the suite there.'): 1,
    ('adversarial-review-pipeline', 'Phase 0: preflight (deterministic)', 'With `off` it runs no test command and logs `full-suite: off` in place of the suite log.'): 1,
    ('adversarial-review-pipeline', 'Phase 0: preflight (deterministic)', 'It also fails when `python3` cannot run, because the sweep and hunt dossiers need it to cap the embedded diff.'): 1,
    ('adversarial-review-pipeline', 'Phase 1: sweep', "Each explicitly stated behavioural rule in the story's acceptance criteria - every command, flag, argument, sequence, exit code, file name and state change a criterion names - is enumerated and exercised against the reviewed head by running the command or sequence the rule names, and reported PASSED or FAILED with the command and the observation; a rule is never passed from the diff or the documentation alone, and the report states separately any rule that could not be exercised at all."): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', '`run hunt`, `dossier hunt` and `record hunt` accept `--shard K/N`, a decimal `1 <= K <= N` with no leading zero; `N = 1` is accepted only as `--shard 1/1`, and any other value is a usage error (exit 2).'): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', '`--shard` on sweep or arbitrate, or on any command other than run, dossier or record, is a usage error too.'): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', 'Pass `record hunt` the same `--shard` as `dossier hunt`, exactly as for `--spec` and `--no-sweep`: an omitted flag and `--shard 1/1` both select the unsharded plan, but they must still be repeated exactly at record time, because the launch records which one wrote the dossier (`shard=<k>/<n>`, or `shard=none` for an omitted flag; `ADVERSARIAL_SHARD` supplies the same selection, so unset it for an unsharded record).'): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', 'A record reaches exit 13 when it finds a usable launch and either the `--shard` selection differs from the one the launch recorded or another bound input changed since the dossier was written (spec, `--no-sweep`, a predecessor artifact, or for the hunt the identity of its emitted prompt); a plan-count conflict exits 2 first, and a record for a shard index with no launch of its own exits 15.'): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', 'A differing selection is refused at exit 13 without stamping the report, and a missing, empty, unreadable or malformed launch is refused at exit 15.'): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', 'One `run` invocation is one shard.'): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', "With `N >= 2` the shard's artifact is `<run dir>/phase2-hunt.<k>.md` (never `phase2-hunt.md` for that run), and its run-state files are `hunt.<k>.launch`, `hunt.<k>.binding`, `hunt.<k>.primary`, `hunt.<k>.dossier`, `hunt.<k>-agent.err` and `hunt.<k>-agent.log`."): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', "The first sharded invocation records the run's plan in `<run dir>/hunt.shards`: `n=<n>` then each shard's artifact path, one per line."): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', "`--shard 1/1` and an unsharded run are identical to today's names and dossier."): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', 'A hunt dossier written by an earlier version of this script left `hunt.launch` (or `hunt.<k>.launch`) empty, so it has no recorded selection and its hunt phase must be written again before it can be recorded.'): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', 'Run shards sequentially, one `run` per shard, in shard order.'): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', "The driver stops at the first non-zero exit and launches no later shard and no `arbitrate` phase; a failed shard leaves its own stamp absent and every other shard's acceptance standing, and a later `run arbitrate` then refuses at exit 13 naming the unaccepted shard."): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', 'Re-running the preflight, or the sweep when the run uses one, removes the plan and every shard artifact and state file.'): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', "**Verify**: for each candidate the dossier hands it - the sweep report's candidates, or the list it derives from the diff when the run is hunt-only - write and run a minimal adversarial check (mutate, run the suite, revert) and report VERIFIED with the exact command and observed result, or REFUTED with the observation that disproves it."): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', 'The budget is part of the dossier: verify only the listed candidates plus the defects they directly point at, never run a repository-wide `grep`, `find` or `rg` (path-scoped searches only), run at most 40 shell commands in total, read only paths named in the diffstat unless a candidate names another, and stop once the candidate list is exhausted rather than continuing to explore.'): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', "The mode, set by `--no-sweep` and nothing else, decides the candidate source: a sweep run verifies the sweep report's candidates, and a hunt-only run derives the list from the diff itself."): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', '- A hunter whose sandbox could not start reads nothing yet may exit 0.'): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', 'A marker counts only at the start of a line or right after a carriage return (a progress line rewritten in place), after optional whitespace and terminal escape sequences (CSI, colour included, and OSC), optionally followed by one `<word>: ` tool prefix such as `codex: ` (the word starts with a letter or digit, so a `-` or `+` diff line is never read as a prefix) and more whitespace or escape sequences; the same marker quoted mid-line does not fail the phase.'): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', "- If the reviewer's own sandbox cannot start on this host (for Codex, its bwrap sandbox), that reviewer is unavailable: stop and say so."): 1,
    ('adversarial-review-pipeline', 'Phase 2: verify and hunt', 'The one exception is an operator who confirms an outer sandbox, such as a disposable container or VM; only then may it run with `-s danger-full-access`.'): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', 'A re-gate after a fix must pass `--delta --story-base origin/<integration branch>`: `--delta` resolves the head of the last accepted run from the run store and reviews only the delta since it.'): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', 'HEAD is its own ancestor, so an accepted run at HEAD itself makes HEAD the delta base.'): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', '`--delta` considers only runs accepted for the same spec, so a re-gate passes the same `--spec "$SPEC"` on every command, the preflight included.'): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', 'When `--delta` exits 12 because no accepted run for the spec is an ancestor of HEAD, it changes no run state, and the re-gate must then pass `--base origin/<integration branch> --story-base origin/<integration branch>`, which reviews the whole diff.'): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', '`--delta` requires `--story-base`; without it, or with a story base that does not resolve or shares no history with HEAD, every command exits 12 before any run state.'): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', "`BASE:` is the run's base and `REVIEWED RANGE:` is always `<base SHA>...<HEAD SHA>`, the three-dot range the diff is taken over."): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', '`STORY-BASE:` names the story base ref and its merge base with HEAD, so a wrong or advanced `--story-base` is visible; on a run without `--story-base` it says no story base was supplied and the reviewed range is relative to `BASE:` only.'): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', "`DELTA-BASE:` names the run's base on every run, equal to `BASE:` on a non-delta run, so the header has one fixed shape."): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', 'A pipeline update that changes a phase prompt lapses the acceptances stamped under the old prompt and the arbitrations built on them, so such a run is neither a delta base (exit 12) nor a reuse producer (exit 13) until its head is gated afresh.'): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', 'When an accepted run for the same spec has the same tree identity (`<mergeBaseTree>-<headTree>-<specSha>`), `run sweep` and `run hunt` accept its artifact without launching a model, and the stamp records `reused=<identity>` and `reused_run=<producing run>`.'): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', 'Every phase prints exactly one `reuse:` line on stderr - `reuse: hit <identity> from run <dir>` or `reuse: miss reason=<no accepted run|spec mismatch|identity mismatch|acceptance lapsed>` - and `paths` prints `reuse_hits <n>`, `reuse_misses <n>` and one `reused <phase> <identity> <producing run>` line per reused phase.'): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', 'Preflight always runs fresh and arbitration is never reused, so a stale trace cannot stand in for either.'): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', "A sharded hunt is a shard set rather than one artifact, so a sharded `run hunt --shard K/N` always launches and prints its one `reuse:` line as a miss, while the run's ordinary sweep still donates and a sharded run is still a valid delta base and reuse producer."): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', 'When it accepts an arbitrate phase, whether from `run arbitrate` or from `record arbitrate` after a subagent wrote the report, it writes three lines directly after the unchanged first line `REVIEW-RAN: yes` and before it stamps the artifact:'): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', 'Pass both on `run arbitrate` and on `record arbitrate`.'): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', '- An absent `--agent` or `--model` value is written as `not-supplied`, and so is an empty one where the command accepts it (`run` still refuses an empty `--model` with exit 2); a reader treats `not-supplied` in either field as a missing field.'): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', '- `ARBITER-HEAD` is the HEAD when the script runs, so `record arbitrate` must run at the reviewed head: never record a report after moving the branch.'): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', "That directory belongs to the clone, not to the run directory, `--scratch` or the worktree, so every worktree of the clone resolves the same directory and removing a worktree loses nothing; a linked worktree's own `git rev-parse --git-path adversarial-pipeline` is under that worktree's git directory, which is why the run state is not used."): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', 'A signal before publishing starts restores it the same way; once publishing starts, the copy and the stamp land together and the phase stays accepted.'): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', 'One dossier accepts one arbitration: recording an accepted arbitration again fails (exit 15), and a new round needs a new `dossier arbitrate` or `run arbitrate`.'): 1,
    ('adversarial-review-pipeline', 'Phase 3: arbitration', 'No re-run, discard or `cleanup` removes a retained copy: a re-run of arbitration at an unchanged head discards `phase3-arbitration.md`, and the retained copy keeps the earlier round countable.'): 1,
    ('adversarial-review-pipeline', 'Phase 4: fix, prove the mutants, one bounded re-verify', '**Prove each fix**: re-run the exact mutation Phase 2 used to prove the finding.'): 1,
    ('adversarial-review-pipeline', 'Phase 4: fix, prove the mutants, one bounded re-verify', 'A fix without a re-run mutant is an assertion, not evidence.'): 1,
    ('adversarial-review-pipeline', 'Phase 4: fix, prove the mutants, one bounded re-verify', 'Run Phase 0 again on the new head.'): 1,
    ('adversarial-review-pipeline', 'Escalation: the two-lens loop', 'Never run the loop and this gate over the same head; that is duplicate spend.'): 1,
    ('adversarial-review-pipeline', 'Metrics', '- **Recorder:** The session driving the gate records every row; the helper script receives no runtime, effort or usage figures and cannot see a subagent launch.'): 1,
    ('adversarial-review-pipeline', 'Metrics', "- **Location:** The record lives in one metrics file per gate pass at the root of the session's scratch directory (`references/runtimes.md`, Scratch files), never in a gate pass's per-pass `--scratch` subdirectory, so a second gate pass in the same session starts a clean record."): 1,
    ('adversarial-review-pipeline', 'Metrics', '- **Rows:** Each phase launch in a gate pass adds one row, in launch order, with the fields `references/metrics.md` defines: role, runtime, model, effort, duration, start, end, tokens and tool calls.'): 1,
    ('adversarial-review-pipeline', 'Metrics', 'A phase launch records the configured runtime, model and effort of the seat it launches.'): 1,
    ('adversarial-review-pipeline', 'Metrics', 'Each hunt shard, re-run, re-verify and re-gate launch has its own row, and a failed launch keeps its row.'): 1,
    ('adversarial-review-pipeline', 'Metrics', 'Preflight is a command launch: runtime `command`, model and effort `not set`.'): 1,
    ('adversarial-review-pipeline', 'Metrics', 'A phase that is unset, disabled, not run, refused before launch or satisfied by artifact reuse launches nothing and has no row.'): 1,
    ('adversarial-review-pipeline', 'Metrics', 'The fix step done by the implementing agent itself is not a launch and has no row.'): 1,
    ('adversarial-review-pipeline', 'Metrics', "- **Timing:** Each row's duration is the wall-clock time taken immediately before and after its launch, for command and subagent launches alike."): 1,
    ('adversarial-review-pipeline', 'Metrics', "Take the start timestamp with a command immediately before the launch and the end timestamp when the launch completes, and record both in the metrics file with the row's label."): 1,
    ('adversarial-review-pipeline', 'Metrics', "Those two instants are the row's `Start` and `End`: the summary shows each as a whole-second UTC timestamp (`YYYY-MM-DDTHH:MM:SSZ`), in the field order `references/metrics.md` defines."): 1,
    ('adversarial-review-pipeline', 'Metrics', "The end timestamp is taken by the session's first command on the launch's completion signal; the end stamp is itself a command, so there is always a command at the signal."): 1,
    ('adversarial-review-pipeline', 'Metrics', 'A command launch completes when the command returns.'): 1,
    ('adversarial-review-pipeline', 'Metrics', 'A subagent launch completes at its completion signal - the terminal completion or failure notification, or the written report artifact - because a subagent launch returns at dispatch on the runtimes that launch subagents in the background (`references/runtimes.md`): a launch that returns "Async agent launched" has not completed, the end timestamp is not taken at dispatch, and the row stays open until the completion signal arrives.'): 1,
    ('adversarial-review-pipeline', 'Metrics', 'The launch completes at the first terminal completion or failure notification to arrive; the report artifact is the completion signal only on a runtime that delivers no notification to the spawner, and the report counts as written when its `REVIEW-RAN:` first line is there.'): 1,
    ('adversarial-review-pipeline', 'Metrics', "- **Stopped passes with an in-flight launch:** A pass that stops while a subagent launch is in flight records that row's end timestamp when the in-flight launch's completion signal arrives, before it composes the summary; the stop does not cancel the in-flight launch."): 1,
    ('adversarial-review-pipeline', 'Metrics', "The wait is bounded: the pass waits for the completion signal no longer than the seat's phase deadline - the `--timeout` the launch was given, 900 seconds by default - measured from the row's start timestamp, and if no completion signal arrives by the deadline it records the row's end timestamp at the deadline expiry and the heading's stop reason names it with a fixed class word, as in `stopped: hunt no completion signal (timeout)`."): 1,
    ('adversarial-review-pipeline', 'Metrics', 'No row reaches the summary open: the summary is composed only after every opened row has its end timestamp, so a stopped pass with an in-flight launch reports a defined duration for that row.'): 1,
    ('adversarial-review-pipeline', 'Metrics', '- **Recording a row:** A row is two commands, neither of which is a launch and neither of which gets a row of its own.'): 1,
    ('adversarial-review-pipeline', 'Metrics', 'Immediately before the launch: `printf \'start %s %s\\t%s\\t%s\\t%s\\n\' "$(python3 -c \'import time; n=time.time_ns(); print(f"{n//10**9}.{n%10**9:09d}")\')" \'<row label>\' \'<runtime>\' \'<model>\' \'<effort>\' >> \'<metrics file>\'`.'): 1,
    ('adversarial-review-pipeline', 'Metrics', 'The end timestamp is taken when the launch completes, failed or not, before the launch is classified: before the `reuse:` line is read and before the freshness check runs, so no classification helper counts as launch time.'): 1,
    ('adversarial-review-pipeline', 'Metrics', 'A `run <phase>` launch takes the stamp in the same shell command as the launch itself and holds it in the metrics file as a provisional completion record keyed by the row\'s label: `<launch command>; rc=$?; printf \'pending %s %s\\n\' "$(python3 -c \'import time; n=time.time_ns(); print(f"{n//10**9}.{n%10**9:09d}")\')" \'<row label>\' >> \'<metrics file>\'; (exit "$rc")`.'): 1,
    ('adversarial-review-pipeline', 'Metrics', "The wrapper's exit status is the launch's own: the Non-launch classification, the shard driver's stop at the first non-zero exit and the stop reason's exit code all read it."): 1,
    ('adversarial-review-pipeline', 'Metrics', "The provisional record is keyed by the row's unique label, so no earlier launch's stamp can be misread, and if this launch is killed before the provisional record is written the guard below recovers to a fresh stamp; the record only appends, so the provisional line stays in the file after the end or drop line carries its stamp, and a provisional line is not a row."): 1,
    ('adversarial-review-pipeline', 'Metrics', 'Its `end` line then writes the held stamp read back from the provisional record with the recovery folded into the command, `stamp=$(ROW_LABEL=\'<row label>\' awk \'$1 == "pending" && substr($0, length($1) + length($2) + 3) == ENVIRON["ROW_LABEL"] { print $2; exit }\' \'<metrics file>\' 2>/dev/null); [ -n "$stamp" ] || stamp=$(python3 -c \'import time; n=time.time_ns(); print(f"{n//10**9}.{n%10**9:09d}")\'); printf \'end %s %s\\t%s\\t%s\\n\' "$stamp" \'<row label>\' \'<tokens>\' \'<tool calls>\' >> \'<metrics file>\'`, and a drop writes the same held stamp with the same guard (Non-launch below).'): 1,
    ('adversarial-review-pipeline', 'Metrics', 'A subagent launch, and a command launch with no classification step, keep the single-command form, its stamp taken when the launch ends - when the command returns, or when the subagent\'s completion signal arrives: `printf \'end %s %s\\t%s\\t%s\\n\' "$(python3 -c \'import time; n=time.time_ns(); print(f"{n//10**9}.{n%10**9:09d}")\')" \'<row label>\' \'<tokens>\' \'<tool calls>\' >> \'<metrics file>\'`, where `<tokens>` and `<tool calls>` are written exactly as the summary\'s cells read: the number, or `not reported`.'): 1,
    ('adversarial-review-pipeline', 'Metrics', 'If the held stamp is missing or empty when the `end` or `drop` line is written - the wrapper was killed before the provisional record was written - the launch is over by the time the session reads the missing record, so the guard above takes the stamp immediately with the standard stamp command and writes that stamp; the documented commands never append a missing or empty stamp, because the record only appends and a poisoned line cannot be removed by following the skill.'): 1,
    ('adversarial-review-pipeline', 'Metrics', "This is the recovery for a killed `run` wrapper, the same bounded recovery a stopped pass gets for an in-flight launch's deadline."): 1,
    ('adversarial-review-pipeline', 'Metrics', "An `end` or `drop` line is written only when the stamp it carries is this row's: a stamp that is missing, empty, or older than the row's start stamp is a record error the summary refuses."): 1,
    ('adversarial-review-pipeline', 'Metrics', 'A row label is unique within the gate pass and is neither `start` nor `end`, the reserved labels of the two gate pass timestamps below.'): 1,
    ('adversarial-review-pipeline', 'Metrics', 'A row label names the seat or step the launch filled, such as `preflight`, `sweep`, `hunt 1/2` or `preflight (re-gate)`, and holds no quote.'): 1,
    ('adversarial-review-pipeline', 'Metrics', "The session validates each resolved value as data before the record command runs, checking the value itself and not trusting its shell quoting, because shell quoting protects the command's words but not the tab-delimited record."): 1,
    ('adversarial-review-pipeline', 'Metrics', "A value that breaks a constraint is rejected without echoing it: the record is left untouched, the seat is not launched, the gate stops with a fixed reason, and the value is corrected in the seat's configuration."): 1,
    ('adversarial-review-pipeline', 'Metrics', '- **Non-launch:** A launch that launched nothing records a drop in place of the end line, `printf \'drop %s %s\\n\' "$(python3 -c \'import time; n=time.time_ns(); print(f"{n//10**9}.{n%10**9:09d}")\')" \'<row label>\' >> \'<metrics file>\'`; a dropped label is not a row and is never reused.'): 1,
    ('adversarial-review-pipeline', 'Metrics', 'A `run <phase>` launch\'s drop writes the held stamp read back from the provisional record the wrapper held at the launch\'s completion, before the classification below, with the same missing-or-empty guard: `stamp=$(ROW_LABEL=\'<row label>\' awk \'$1 == "pending" && substr($0, length($1) + length($2) + 3) == ENVIRON["ROW_LABEL"] { print $2; exit }\' \'<metrics file>\' 2>/dev/null); [ -n "$stamp" ] || stamp=$(python3 -c \'import time; n=time.time_ns(); print(f"{n//10**9}.{n%10**9:09d}")\'); printf \'drop %s %s\\n\' "$stamp" \'<row label>\' >> \'<metrics file>\'`.'): 1,
    ('adversarial-review-pipeline', 'Metrics', "A `run <phase>` launch launched nothing when it exits 0 on the phase's own `reuse:` line (the first `reuse:` line the script writes on stderr, also kept in the run's `<phase>.reuse-line`) reading `reuse: hit <identity> from run <dir>`, or when it exits non-zero and the phase's agent log is absent or stale."): 1,
    ('adversarial-review-pipeline', 'Metrics', "The agent log is the run directory's `<phase>-agent.err`: `hunt.<k>-agent.err` for shard k of a sharded run, `N >= 2`, and `hunt-agent.err` for an unsharded hunt, `--shard 1/1` included, which the script's shard plan treats as unsharded."): 1,
    ('adversarial-review-pipeline', 'Metrics', "The script creates it when the agent command starts and keeps it through any failure, but a refusal before the launch can leave an earlier attempt's log standing, so freshness - not presence - is the signal: the log is fresh when its modification time is at or after the row's start timestamp, and a launch whose log is absent or stale launched nothing."): 1,
    ('adversarial-review-pipeline', 'Metrics', 'Judge freshness at the nanosecond resolution the stamps carry, never at whole seconds: `python3 -c \'import os,sys; p,s=sys.argv[1],sys.argv[2]; a,b=s.split("."); print("fresh" if os.path.exists(p) and os.stat(p).st_mtime_ns >= int(a)*10**9+int(b) else "stale")\' \'<agent log>\' \'<row start stamp>\'`, which prints `fresh` or `stale`, where `<row start stamp>` is the timestamp of the row\'s `start` line in the metrics file.'): 1,
    ('adversarial-review-pipeline', 'Metrics', 'Neither signal is an exit code: the script reuses exit codes for post-launch failures too, a changed predecessor input, a primary-checkout tripwire and a status-file failure among them.'): 1,
    ('adversarial-review-pipeline', 'Metrics', 'The reuse signal applies only to the launches the script treats as unsharded: `run sweep`, and `run hunt` without `--shard` or with `--shard 1/1`; a sharded run, `N >= 2`, always prints its `reuse:` line as a miss and never reuses.'): 1,
    ('adversarial-review-pipeline', 'Metrics', 'Every other launch keeps its row, failed or not: a `run` launch whose agent was killed by its timeout, changed the primary checkout, or saw a predecessor input change while it ran, and every launch that is not a `run` launch, a command launch such as preflight and a subagent launch alike.'): 1,
    ('adversarial-review-pipeline', 'Metrics', '- **Gate pass timestamps:** At the start of the gate pass, before any launch, record invocation_start with `printf \'start %s start\\n\' "$(python3 -c \'import time; n=time.time_ns(); print(f"{n//10**9}.{n%10**9:09d}")\')" >> \'<metrics file>\'`; immediately before the closing summary is composed, record invocation_end with `printf \'end %s end\\n\' "$(python3 -c \'import time; n=time.time_ns(); print(f"{n//10**9}.{n%10**9:09d}")\')" >> \'<metrics file>\'`.'): 1,
    ('adversarial-review-pipeline', 'Metrics', '- **Not reported:** Tokens and Tool calls read `not reported` unless a runtime usage read returns them for the launch; a figure is never estimated.'): 1,
    ('adversarial-review-pipeline', 'Metrics', "- **Totals:** The summary's totals follow `references/metrics.md`: elapsed wall-clock from invocation_start to invocation_end, and per figure the sum of the launch-scoped figures that were reported, `not reported` when none was."): 1,
    ('adversarial-review-pipeline', 'Metrics', '- **Summary:** Every gate pass, a stopped one included, ends its closing report with the summary of rows and totals in the template `references/metrics.md` defines, with every field filled or labelled as that reference defines (`not reported`, `cumulative`, `partial`, or, when the gate pass performed no launch, `no launches` with `not applicable` totals), and the end state or stop reason.'): 1,
    ('adversarial-review-pipeline', 'Metrics', "The heading's end state or stop reason is a public label, never free text or a raw diagnostic: it is composed from the gate's public identifiers - the phase label, the step and the exit code - and a fixed failure-class word, as in `stopped: sweep failed (exit 17)` or `invalid scratch directory`; a raw diagnostic can carry a path or a secret, so it stays in the run's log and never enters the summary."): 1,
    ('adversarial-review-pipeline', 'Guardrails', "- Do not trust a finding's label: Phase 2 disproves Phase 1's guesses, Phase 3 disproves Phase 2's false alarms, and the re-run mutants disprove your own fixes."): 1,
    ('adversarial-review-pipeline', 'Guardrails', '- Never use review output as proof that tests pass; run the tests.'): 1,
    ('adversarial-review-pipeline', 'Guardrails', 'Never merge on this report: the PR still needs CI and the reviewer and adjudicator gate in `references/code-review.md`, and the pre-PR hunter run never counts as the PR review.'): 1,
})


def _inventory_diff(
    observed: Counter[tuple[str, str, str]],
    expected: Counter[tuple[str, str, str]],
) -> str:
    extra = observed - expected
    missing = expected - observed
    parts = []
    if extra:
        parts.append(f"unallowlisted or over-counted launch entries: {sorted(extra.items())!r}")
    if missing:
        parts.append(f"stale or under-counted LAUNCH_INVENTORY entries: {sorted(missing.items())!r}")
    return "\n".join(parts)


def test_no_role_facing_text_tells_a_role_to_launch_resume_or_coordinate_agents() -> None:
    sources = role_facing()
    observed = Counter(
        (name, h2, sentence)
        for name, text in sources.items()
        for h2, sentence in launch_entries(text)
    )
    assert observed == LAUNCH_INVENTORY, _inventory_diff(observed, LAUNCH_INVENTORY)


def _brief_referenced_skills(text: str, repo_skills: set[str]) -> set[str]:
    """Skills a brief tells the role to load (backticked in a load sentence, or any repo skill named in prose)."""
    prose = _prose(text)
    found = {
        skill
        for skill in repo_skills
        if re.search(rf"\b{re.escape(skill)}\b", prose)
    }
    for _, sentence in _prose_sentences_by_h2(text):
        if LOAD_SENTENCE.search(sentence):
            found.update(SKILL_NAME_IN_BACKTICKS.findall(sentence))
    return found


def test_skills_the_step_2_and_step_3_briefs_load_are_scanned() -> None:
    sources = role_facing()
    repo_skills = {
        p.name for p in (ROOT / "skills").iterdir() if p.is_dir() and p.name != "story-to-done"
    }
    brief_sources = [
        sources["step 2 brief"],
        sources["step 3 brief"],
        *(sources[p.name] for p in sorted(ASSETS.glob("brief-*.md"))),
    ]
    loaded: set[str] = set()
    for text in brief_sources:
        loaded.update(_brief_referenced_skills(text, repo_skills))
    assert {"engineering-workflow", "qa-verification"} <= loaded
    scanned = set(SCANNED_SKILLS)
    assert scanned <= set(sources), f"SCANNED_SKILLS missing from role_facing(): {scanned - set(sources)}"
    assert loaded <= scanned, f"role briefs load unscanned skills: {sorted(loaded - scanned)}"


# The historical carve-out phrasings and the role-launch nesting text; none remains anywhere in the
# story-to-done skill text once SKL-516 lands.
CARVE_OUT_PHRASES = (
    "stay allowed",
    "stays allowed",
    "spawns reviewers of its own",
    "launch their review roles",
)


def test_no_carve_out_phrase_remains_in_story_to_done() -> None:
    text = SKILL.read_text()
    for phrase in CARVE_OUT_PHRASES:
        assert phrase not in text, phrase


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


def test_a_multiline_comment_between_bullets_keeps_the_list_together() -> None:
    text = "## Target\nInclude:\n- First\n<!--\nnote\n-->\n- Second"
    assert bullets_after(section(text, "Target"), "Include:") == "- First\n- Second"


def test_a_fence_inside_a_comment_does_not_hide_the_following_brief() -> None:
    text = "## Target\n<!--\n```\nexample\n-->\n- Keep working."
    assert section(text, "Target").endswith("\n- Keep working.")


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


def test_plus_bullets_continue_the_brief_list() -> None:
    body = "It must include:\n- First item.\n+ Launch the reviewer.\nAfter the list.\n"
    assert bullets_after(body, "It must include:") == "- First item.\n+ Launch the reviewer."
