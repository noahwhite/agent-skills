"""SKL-499 and SKL-516: only the coordinator launches agents and orchestrates them.

Exact-line and count pins for `skills/story-to-done/SKILL.md`, its brief assets, and the three
skills a story-to-done role loads (`engineering-workflow`, `qa-verification`,
`adversarial-review-pipeline`):
- AC1: the `## Coordination` section states that only the coordinator (defined for both top-level
  and `nested=yes` modes) launches agents and orchestrates them, names every kind of launch it
  covers, and carries no "stay allowed" carve-out.
- AC2: the step 2 engineer brief and step 3 QA brief (in `SKILL.md` and the brief assets) tell the
  role to launch no agent, model or reviewer process and orchestrate none, and to hand back a named
  ready state (`gate-ready` / `review-ready`) with the full head SHA.
- AC3: each of the three loaded skills states once that under story-to-done the caller supplies
  every reviewer, adjudicator and phase report and the role launches none.
- AC4: the coordinator step 2 and step 3 `review-ready` handling (and step 4 fix-round and QA
  continuation routing) launches the review of record's reviewer and adjudicator and the QA
  evidence PR's reviewers on their `profile.review` seats, records their reports and returns them
  to the role, with the merge guard unchanged.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "story-to-done" / "SKILL.md"
ASSETS = ROOT / "skills" / "story-to-done" / "assets"
WORKFLOW = ROOT / "skills" / "engineering-workflow" / "SKILL.md"
QA_SKILL = ROOT / "skills" / "qa-verification" / "SKILL.md"
PIPELINE = ROOT / "skills" / "adversarial-review-pipeline" / "SKILL.md"

COORDINATION = "Coordination"
STEP_2 = "2. Senior engineer: implement to deployment review"
STEP_3 = "3. QA agent: verify the deployed story"
STEP_4 = "4. Act on the QA outcome"


def section(text: str, heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\s*$", text, re.MULTILINE)
    assert match, f"missing section: {heading}"
    rest = text[match.end():]
    following = re.search(r"^## ", rest, re.MULTILINE)
    return rest[: following.start()] if following else rest


def bullets_after(body: str, intro: str) -> list[str]:
    """The contiguous bullet list that follows the intro line: the brief itself."""
    lines = body.splitlines()
    assert intro in lines, f"no intro line {intro!r} in the body"
    start = lines.index(intro) + 1
    while start < len(lines) and not lines[start].strip():
        start += 1
    brief = []
    for line in lines[start:]:
        if not (line.startswith("- ") or line.startswith("  ")):
            break
        brief.append(line)
    assert brief, f"no brief follows {intro!r}"
    return brief


# AC1 (SKL-499 & SKL-516): every non-blank line of `## Coordination`, pinned verbatim in order, so
# removing or weakening any launch kind, or re-introducing a "stay allowed" carve-out anywhere in
# the section, fails.
TOP_LEVEL_COORDINATION = (
    "In a top-level run, the session that loaded this skill is the coordinator: it coordinates the "
    "workflow by launching each workflow seat on that seat's resolved runtime, and moves the workflow "
    "between the roles."
)
COORDINATION_SEATS_LINE = (
    "A workflow seat is a role this workflow launches: the senior engineer, the QA agent, each "
    "pre-PR gate phase runner, and the arbiter. The senior engineer and the QA agent run as a "
    "subagent or as a shell-launched process on their resolved runtime, under the seat resolution "
    "rules above. The gate phase seats are the existing `profile.review.pre_pr` entries (sweeper, "
    "hunter, arbiter); this skill adds no seat and no profile key. Each gate phase runner and the "
    "arbiter launches under the rules the skill owning its phase sets, on the entry's own runtime, "
    "model and command; the trust confirmation, the codex sandbox flag and the placeholder set of "
    "the seat resolution rules above govern the two role seats only, and a gate seat's launch never "
    "takes its sandbox, trust or placeholder rules from them."
)
COORDINATION_GATE_LAUNCH_LINE = (
    "The coordinator launches each pre-PR gate phase and the arbiter, each on its own seat, using "
    "capabilities available today; the pipeline script's existing single-phase invocation is one "
    "option. The senior engineer runs no pre-PR gate phase and no arbiter; the coordinator supplies "
    "the engineer with the gate's report for the head under review, as `engineering-workflow` step 4 "
    "states."
)
COORDINATION_LEDGER_LINE = (
    "The coordinator records each gate's result in the `## Arbitration ledger` against the head "
    "under review: one `arbitration` entry per accepted arbitrate phase, whose report cell is the "
    "retained per-round report; the sweep and hunt results are that round's inputs and get no rows "
    "of their own. The coordinator keeps the ledger it writes for the story branch, attaches those "
    "rows to the PR opened from that branch's head, and treats an engineer handback's ledger only "
    "as a check against its own copy, never as a replacement. It returns valid gate findings to the "
    "senior engineer as fixes through the step 2 gate-ready channel: the gate's report and the held "
    "ledger for the head go back to the engineer on its seat, and every new head the fixes produce "
    "is handed back as `gate-ready` again and gated again."
)
COORDINATION_SOLE_WRITER_LINE = (
    "The coordinator is the sole writer of the pre-PR gate and arbiter rows in the `## Arbitration "
    "ledger`: the senior engineer returns the ledger it was given unchanged and adds no arbitration "
    "rows. The coordinator runs the gate's re-gate base: the first gate of the story passes `--base "
    "origin/<integration branch> --story-base origin/<integration branch>`, a re-gate after a fix "
    "must pass `--delta --story-base origin/<integration branch>`, and when `--delta` exits 12 "
    "because no accepted run is an ancestor of HEAD (usually after a rebase onto a moved base) the "
    "re-gate must pass `--base origin/<integration branch> --story-base origin/<integration "
    "branch>`, a full review the script never falls back to by itself "
    '(`adversarial-review-pipeline`, "Delta re-gate and reuse"). The launch that runs the arbitrate '
    "phase passes `profile.review.pre_pr.arbiter.model` verbatim to `--model`, and the entry's name "
    "to `--agent`."
)
COORDINATION_ROOT_ONLY_LINE = (
    "No role the coordinator launches acts as coordinator: each role does only its own work under "
    "the brief this skill gives it. Only the coordinator launches agents and orchestrates them: "
    "the root session in a top-level run, or with `nested=yes` the subagent the spawner started "
    "with this skill. The coordinator launches each agent and passes each report to the role that "
    "needs it: the workflow seats, each pre-PR gate phase, the arbiter, the review of record's "
    "reviewer and adjudicator, and the QA evidence PR's reviewers are all launches of the "
    "coordinator. No role the coordinator launches launches, resumes or orchestrates any agent, "
    "model or reviewer process."
)
COORDINATION_LINES = [
    TOP_LEVEL_COORDINATION,
    COORDINATION_SEATS_LINE,
    COORDINATION_GATE_LAUNCH_LINE,
    COORDINATION_LEDGER_LINE,
    COORDINATION_SOLE_WRITER_LINE,
    COORDINATION_ROOT_ONLY_LINE,
]

# AC2: exact-line pins for the step 2 engineer brief and step 3 QA brief (and brief assets).
ENGINEER_BRIEF_LAUNCH_LINE = (
    "- Don't start review or hardening rounds. You run no pre-PR gate phase and no arbiter, and you "
    "launch no agent, model or reviewer process and orchestrate none: the coordinator launches each "
    "pre-PR gate phase and the arbiter on its own seat, and the review of record's reviewer and "
    "adjudicator on their `profile.review` seats. When a step needs a review the coordinator runs, "
    "hand back `review-ready` with the full head SHA; the coordinator supplies the report."
)
QA_BRIEF_LAUNCH_LINE = (
    "- Don't start review or hardening rounds. You run no pre-PR gate phase and no arbiter, and you "
    "launch no agent, model or reviewer process and orchestrate none: the coordinator launches each "
    "pre-PR gate phase and the arbiter on its own seat, and the evidence PR's review of record's "
    "reviewer and adjudicator on their `profile.review` seats. When a step needs a review the "
    "coordinator runs, hand back `review-ready` with the full head SHA; the coordinator supplies "
    "the report."
)

# AC3: the caller-supplies statement in each of the three loaded skills.
CALLER_SUPPLIED_GATE_REPORT = (
    "When the caller supplies the gate's report for the head under review, that report is the gate's "
    "output and the engineer runs no gate phase."
)
CALLER_SUPPLIES_EVERY_REPORT = (
    "Under story-to-done the caller supplies every reviewer, adjudicator and phase report, and the "
    "role launches none"
)
WORKFLOW_STEP_6_LINE = (
    "For each entry in `profile.review.optional_reviewers`, run one review right after the PR opens, "
    "skipping any entry whose `enabled` is `false`. Under story-to-done the caller launches each "
    "enabled `profile.review.optional_reviewers` entry and returns the report, and the role "
    "launches none."
)
WORKFLOW_STEP_7_LINE = (
    "Run the gate in `references/code-review.md` once the PR is open: `profile.review.reviewer` "
    "reviews the head in a throwaway worktree, then `profile.review.adjudicator`, a clean, neutral "
    "agent, verifies each finding against the code. Under story-to-done the caller supplies every "
    "reviewer, adjudicator and phase report, and the role launches none: the caller launches the "
    "review of record's reviewer and adjudicator on their `profile.review` seats and returns both "
    "reports to the role, which posts the review of record."
)
WORKFLOW_STEP_7_SHADOW_LINE = (
    "If `profile.review.shadow_adjudicators` is set, run each one as `references/code-review.md` "
    "describes; it records agreement only and never gates the merge. Under story-to-done the caller "
    "launches each enabled `profile.review.shadow_adjudicators` entry and returns the report, and "
    "the role launches none."
)
QA_STEP_5_CALLER_SUPPLIES_LINE = (
    "  Outside story-to-done, launch the reviewer and the adjudicator in the foreground where the "
    "runtime supports it, so each stays awaitable until it exits. Under story-to-done the caller "
    "supplies every reviewer, adjudicator and phase report, and the role launches none: the caller "
    "launches the evidence PR's reviewer and adjudicator on their `profile.review` seats and "
    "returns both reports to the role, which posts the review of record."
)
PIPELINE_HELPER_CALLER_SUPPLIES_LINE = (
    "[scripts/run-adversarial-pipeline.sh](scripts/run-adversarial-pipeline.sh) runs the preflight "
    "and launches each model phase generically. Under story-to-done the caller supplies every "
    "reviewer, adjudicator and phase report, and the role launches none: the caller launches each "
    "phase on its seat and supplies the role with its report."
)

# AC4: the coordinator step 2 and step 3 review-ready handling and the unchanged merge guard lines.
REVIEW_READY_STEP_2_LINE = (
    "A `review-ready` handback is its own handback class, neither final nor blocked, like "
    "`gate-ready`: it is handled here and does not go to the step 0 checklist read-back or the "
    "checks below. The engineer reached a review of record step at a head its review of record does "
    "not cover yet. The coordinator launches the review of record's reviewer and adjudicator on "
    "their `profile.review` seats against the full head SHA the handback names, and launches each "
    "enabled `profile.review.optional_reviewers` and `profile.review.shadow_adjudicators` entry "
    'against that head, recording "<name>: disabled" for any disabled entry, records the reports, '
    "and returns them to the senior engineer, which acts on the adjudication, posts the review of "
    "record, and continues: a `command` or `codex` seat is a new launch on the same seat with a new "
    "brief carrying the prior brief or resume message that launched the engineer for this head, the "
    "reports and the held `## Arbitration ledger` for the named head, and a subagent seat is resumed "
    "with the reports and that held ledger. Any head a fix produces is handed back as `review-ready` "
    "for that head again."
)
REVIEW_READY_STEP_3_LINE = (
    "A `review-ready` handback is its own handback class, neither final nor blocked: it is handled "
    "here and does not go to the step 0 checklist read-back or the checks below. The QA agent "
    "reached the evidence PR's review of record at a head its review of record does not cover yet. "
    "The coordinator launches the evidence PR's review of record's reviewer and adjudicator on "
    "their `profile.review` seats against the full head SHA the handback names, and launches each "
    "enabled `profile.review.optional_reviewers` and `profile.review.shadow_adjudicators` entry "
    'against that head, recording "<name>: disabled" for any disabled entry, records the reports, '
    "and returns them to the QA agent, which posts the review of record, merges the evidence PR, "
    "and continues: a `command` or `codex` seat is a new launch on the same seat with a new brief "
    "carrying the prior brief for this round, the reports, and the working-state instructions (read "
    "that round's existing checklist in the named subdirectory and the story's open evidence PR "
    "before acting, and continue from the first unfinished item, never rewriting the checklist or "
    "opening a second evidence PR), and a subagent seat is resumed with the reports; this return "
    "stays in the current QA round and does not increment the QA round count."
)
QA_ROUND_EXCEPTION_LINE = (
    "Continuation of the current round under step 4, returning review reports to the current "
    "round's QA agent under this step's `review-ready` handling, and the step 0 checklist "
    "read-back resume or the resumes under the handback reference this step points to of the "
    "current round's QA agent, are the only exceptions to that sentence."
)
STEP_4_FIX_ROUND_ROUTING_LINE = (
    "  A `gate-ready` or `review-ready` handback from this fix round is step 2's class of that "
    "name and is handled there in full: the gate or the review of record launches on the head the "
    "handback names and the engineer resumes or relaunches with the reports, and only when the "
    "story is back in `profile.tracker.states.in_deployment_review` do you confirm that state as "
    "step 2 does, then run step 3 again for the next QA round."
)
STEP_4_QA_CONTINUATION_LINE = (
    "  When at least one item is outstanding and every outstanding item is work the current QA "
    "agent itself can finish under its existing authority in the current round, such as an "
    "evidence PR it opened that is still unmerged after receiving its review-of-record reports, "
    "or a QA step still to run, step 4 resumes that same QA agent with a clean, neutral "
    "continuation message that states only that the round is unfinished and names that round's "
    "scratch subdirectory."
)
STEP_4_QA_REVIEW_READY_LINE = (
    "  A QA `review-ready` handback, including one from a continuation, is step 3's `review-ready` "
    "class and is routed to step 3's `review-ready` handling in full, not continued here."
)
MERGE_RULES_BRIEF_LINE = (
    "- The merge rules: a review of record binds only to the exact head it reviewed, so any change "
    "to the head, including an update-branch, needs a delta review posted before merging; every "
    "merge must run the merge guard in `references/code-review.md` and carry the reviewed full head "
    "SHA as the expected-head condition (on GitHub, "
    "`gh pr merge <n> --match-head-commit <full reviewed SHA>`)."
)
MERGE_GUARD_READ_BACK_LINE = (
    "Select the review of record as merge guard step 2 in `references/code-review.md` does: "
    "resolve the expected author as `profile.review.record_author` when set, otherwise the login "
    "of the authenticated account (`gh api user --jq .login`); among the reviews in state "
    "`COMMENTED` whose body begins with `Review of record`, keep only those whose `user.login` "
    "equals the expected author (case-insensitive), and select the one with the greatest "
    "`submitted_at`."
)

# The gate exchange (SKL-499): step 2 brief gate-ready item and coordinator handling.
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

# AC2 (SKL-516): every line of the step 2 engineer brief list, pinned verbatim in order, so adding
# any bullet that re-allows the engineer to launch reviewers or weakening any bullet fails.
STEP_2_BRIEF_LINES = [
    "- The story identifier.",
    (
        "- The line `path: <value>`, whose whole text is exactly that, `<value>` being the path "
        "step 1 selected, so the role never reselects the path."
    ),
    (
        "- The line `worktree: <absolute path>`, whose whole text is exactly that, `<absolute "
        "path>` being the story worktree you created or reused, distinct from the `path: <value>` "
        "line."
    ),
    (
        "- An instruction to load and follow `engineering-workflow` for the whole story, from "
        "triage, fixing the pre-PR gate's findings and the PR to `profile.git.integration_branch` "
        "to the merge per `profile.review.merge_owner`, the deploy, and the move to "
        "`profile.tracker.states.in_deployment_review`."
    ),
    GATE_HANDBACK_ITEM,
    (
        "- What to hand back: the story state, each PR link, the head SHA each PR's review of "
        "record covered, the merged commit, and the environment and deployed build it verified; "
        "or, if it stops, that it is blocked and why; a missing arbitration is never clean or "
        "converged."
    ),
    "- That the hand-back also returns each worktree path it worked in.",
    (
        "- The arbitration ledger: the handback, and every later handback including each fix "
        "handback, carries for each PR a section headed `## Arbitration ledger` that holds a "
        "Markdown table whose header row is `| round | kind | head | engineer | reviewer agent | "
        "reviewer model | report |`, or the single line `No rounds yet.` when the PR has no round "
        "or the handback has no PR."
    ),
    (
        "- A round is one arbitration (the `adversarial-review-pipeline` arbitrate phase accepted "
        "by the script) or one escalation verification (the verifier pass of the gated two-lens "
        "loop in the Escalation section of `engineering-workflow`, run on "
        "`profile.review.pre_pr.arbiter`) of one head; a re-run at an unchanged head is a new "
        "round, and any changed head, whether from a step 4 fix, a rebase, a merge or a "
        "force-push, starts a new round. The ledger has one entry for every round run on that PR, "
        "including every QA-triggered fix round, with a `kind` of `arbitration` or "
        "`escalation-verification`, and its rounds are numbered contiguously from 1 per PR."
    ),
    (
        "- The handback names, per PR, the absolute directory that holds the retained per-round "
        "reports (`<git common dir>/adversarial-pipeline/arbitration-rounds`, where `<git common "
        "dir>` is the output of `git rev-parse --path-format=absolute --git-common-dir`)."
    ),
    (
        "- When the brief carries a ledger, return its entries unchanged and add no arbitration "
        "rows: the coordinator is the sole writer of the pre-PR gate and arbiter results and "
        "records each changed head's result as the next entry, so no new-head review or "
        "verification is waived."
    ),
    (
        "- Keep working until everything the brief asks for is done, and only stop to ask when "
        "you can't go on without the coordinator or before a risky step. The stop this brief "
        "already defines still holds: if you must stop, hand back blocked and say why."
    ),
    (
        "- The real-check rule: report a change done only with the output of a real check that "
        "exercises it (tests, type-checker, build, the changed command, or for infrastructure a "
        "plan or dry run against the target); a syntax-only check, or a check that failed to "
        "start, does not count. Install declared dependencies only with the project's own package "
        "manager and lockfile, never with sudo or the system package manager. If no real check "
        "can run, the report names the check not run and why."
    ),
    (
        "- When the work in the brief is done, stop and report. Don't add features, tests, files, "
        "docs or refactors the brief or the story's acceptance criteria don't call for. The tests "
        "the real-check rule needs are called for by this brief."
    ),
    (
        "- The proportionality rule: each fix is the smallest change that satisfies the finding "
        "or criterion it answers, with no test scaffolding, harnesses, or extra checks beyond it; "
        "code commentary stays only where the why is non-obvious."
    ),
    ENGINEER_BRIEF_LAUNCH_LINE,
    MERGE_RULES_BRIEF_LINE,
    (
        "- The engineer never does pre-PR arbitration (`adversarial-review-pipeline` Phase 3, "
        "`engineering-workflow` step 4 Verify stage) or rules a finding valid, invalid or accepted "
        "risk or the gate converged (applying the gate's scope guard is not arbitration), and "
        "fixes what QA ruled not met or the adjudicator ruled valid, except what "
        "`references/code-review.md` (Handling findings) files or records, without overturning "
        "those rulings; a separate clean, neutral arbiter on `profile.review.pre_pr.arbiter`, "
        "independent of engineer and coordinator, arbitrates every head."
    ),
    (
        "- The scope rule: the engineer never changes an acceptance criterion on any story "
        '([references/linear.md](references/linear.md) "Acceptance criteria and scope"). Code '
        "never carries skips, pending lists, or exemptions keyed on another story landing later "
        '(for example "skip if directory X is absent" or an exemption entry naming another '
        "tracker story's key). A story that needs another story's artifact is blocked by that "
        "story; a guard spanning several stories' files belongs in a story blocked by all of "
        "them. The only exceptions allowed are permanent exemptions that depend on no other story "
        "and carry a why note; that allowance covers test, lint, and build exemptions and does "
        'not relax "Do not hide failures". For both rules the only two exits are a "Refinement '
        'proposal (not an AC)" or reporting the story blocked, as that section states.'
    ),
    (
        "- The git rule: run every commit-creating git command with the git identity already "
        "configured and, when `profile.git.signed_commits` is true, the signing already "
        "configured; never pass `-c user.name`, `-c user.email`, `--author`, `GIT_AUTHOR_*` or "
        "`GIT_COMMITTER_*`, never write `user.name` or `user.email` with `git config`, and when "
        "signing is on never pass `-c user.signingkey`, `-c gpg.*` or `-c commit.gpgsign`; a "
        "missing identity, a failed signing check or a pushed commit whose "
        "`.commit.verification.verified` is false is a configuration fault, so stop, do not "
        "override per command or write git config, make no further commits, and report it to the "
        "user."
    ),
    (
        "- The secrets rule (never write secrets to files or argv) and the attribution rule from "
        "`profile.git.ai_attribution`."
    ),
    (
        "- The shell rule: run each shell step as one simple command with literal values; never "
        "assign a variable and use it in the same command (`W=<path>; git -C $W ...`) - write the "
        "literal path; never feed a `$(...)` result into a later argument of the same command - "
        "run the inner command as its own call and use its literal output in the next call; and "
        'never prefix a command with an inline `VAR="$SECRET"` assignment - rely on the '
        "credential the session environment or the tool's own credential configuration already "
        "provides (for `gh`, its stored auth), and never set a credential per command."
    ),
    (
        "- A handback that is neither final nor blocked and is waiting on your own work names "
        "what it waits on, where you read its state, and when you expect it to finish."
    ),
    (
        "- Its own subdirectory of the scratch directory, `<scratch>/senior-engineer/`, which you "
        "create and hand it in place of the scratch directory itself, never another role's files."
    ),
    (
        '- A "Track your work" paragraph: before starting, write a fine-grained checklist file at '
        "the full path you give it in that subdirectory "
        "(`<scratch>/senior-engineer/senior-engineer-todo.md`, `- [ ]` and `- [x]` items, one per "
        "slice step, test, gate round, review round, remediation, deploy, verification, and wait, "
        "the current step marked `(in progress)`) and update it at every step."
    ),
]
GATE_READY_CLASS = "A `gate-ready` handback is its own handback class, neither final nor blocked"
GATE_READY_WORKTREE_BINDING = (
    "The worktree a `gate-ready` handback names is the story worktree only when it is the one you "
    "created or reused for this story and named in the `worktree:` line of the brief or resume message "
    "that launched the engineer for this head, the step 2 brief or a step 4 brief or message alike; "
    "stop and report if the handback names any other path"
)
GATE_READY_HEAD_CHECK = (
    "Fetch the base with the explicit refspec, then check that the handback's base ref is "
    "`origin/<integration branch>` and that `git -C <worktree> rev-parse HEAD` equals the full head "
    "SHA the handback names, where `<worktree>` is that story worktree, since the pipeline gates "
    "that worktree's HEAD, and stop and report if either check fails"
)
GATE_READY_SPEC_PREFLIGHT = (
    "Write one `--spec` file for the story branch before the first gate and pass the same file to "
    "every gate of the story, run the pipeline's Phase 0 `preflight` against the worktree before "
    "any phase"
)
GATE_READY_GATE = (
    "launch each pre-PR gate phase and the arbiter on its `profile.review.pre_pr` seat with "
    "`--repo <worktree>` against the head the handback names, recording each accepted arbitrate "
    "result in the `## Arbitration ledger` against that head, one `arbitration` entry per accepted "
    "arbitrate phase, and the sweep and hunt results getting no rows of their own, and launch the "
    "senior engineer again with the gate's report and the `## Arbitration ledger` you hold for the "
    "story branch, even before a PR exists"
)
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
GATE_READY_LOOP_CAP_STOP = (
    "Any unresolved exit the `engineering-workflow` loop names - hitting its cap with unresolved "
    "Critical or High findings, no progress, escalated scope, a blind lens, an incomplete "
    "verification, a fix with failing tests, all rejected, or no commit (\"Exits:\" at "
    "`skills/engineering-workflow/SKILL.md:161`) - ends the run in a blocked stop, reported to the "
    "owner."
)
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
GATE_READY_RELAUNCH = (
    "a `command` or `codex` seat is a new launch with a new brief, the brief or resume message that "
    "launched the engineer for this head plus the gate's report and the held ledger for the named "
    "head, and a subagent seat is resumed"
)
STEP_2_READ_BACK = "When it hands back, do the step 0 checklist read-back first"
STEP_2_BLOCKED_STOP = "If it handed back blocked or the story is not in deployment review, stop and report why."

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


def coordination_lines() -> list[str]:
    return [line for line in section(SKILL.read_text(), COORDINATION).splitlines() if line.strip()]


# ---- AC1: Coordination section ------------------------------------------------------------------


def test_the_coordination_section_lines_are_pinned_verbatim() -> None:
    assert coordination_lines() == COORDINATION_LINES


def test_the_coordination_section_states_only_the_root_session_launches_every_kind() -> None:
    lines = coordination_lines()
    assert lines.count(TOP_LEVEL_COORDINATION) == 1
    assert lines.count(COORDINATION_ROOT_ONLY_LINE) == 1


# ---- AC2: step 2 and step 3 briefs and brief assets --------------------------------------------


def test_the_step_2_brief_list_is_pinned_verbatim() -> None:
    body = section(SKILL.read_text(), STEP_2)
    block = body.split("It must include:\n", 1)[1].split("\nOn `deployed` the brief is the list above.", 1)[0]
    assert [line for line in block.splitlines() if line.strip()] == STEP_2_BRIEF_LINES


def test_the_step_2_brief_list_pins_no_role_launches_and_ready_handbacks() -> None:
    brief = bullets_after(section(SKILL.read_text(), STEP_2), "It must include:")
    assert brief.count(ENGINEER_BRIEF_LAUNCH_LINE) == 1
    assert brief.count(GATE_HANDBACK_ITEM) == 1


def test_the_step_3_brief_list_pins_no_role_launches_and_review_ready_handback() -> None:
    brief = bullets_after(section(SKILL.read_text(), STEP_3), "Brief it as a QA agent, with only:")
    assert brief.count(QA_BRIEF_LAUNCH_LINE) == 1


def test_the_engineer_and_qa_asset_briefs_pin_the_same_rules() -> None:
    engineer_lines = (ASSETS / "brief-engineer.md").read_text().splitlines()
    assert engineer_lines.count(ENGINEER_BRIEF_LAUNCH_LINE) == 1
    assert engineer_lines.count(GATE_HANDBACK_ITEM) == 1
    qa_lines = (ASSETS / "brief-qa.md").read_text().splitlines()
    assert qa_lines.count(QA_BRIEF_LAUNCH_LINE) == 1


# ---- AC3: caller-supplies statement in each of the three loaded skills --------------------------


@pytest.mark.parametrize("path", [WORKFLOW, QA_SKILL, PIPELINE], ids=["engineering-workflow", "qa-verification", "adversarial-review-pipeline"])
def test_each_loaded_skill_carries_the_caller_supplies_sentence_once(path: Path) -> None:
    assert path.read_text().count(CALLER_SUPPLIES_EVERY_REPORT) == 1


def test_engineering_workflow_pins_the_caller_supplied_reports_in_their_sections() -> None:
    text = WORKFLOW.read_text()
    step_4 = section(text, "4. Pre-PR adversarial gate (required)").splitlines()
    assert step_4.count(CALLER_SUPPLIED_GATE_REPORT) == 1
    assert text.count(CALLER_SUPPLIED_GATE_REPORT) == 1
    assert WORKFLOW_STEP_6_LINE in section(text, "6. Optional reviewers (never blocking)").splitlines()
    step_7 = section(text, "7. Review of record (required)").splitlines()
    assert WORKFLOW_STEP_7_LINE in step_7
    assert WORKFLOW_STEP_7_SHADOW_LINE in step_7


def test_qa_verification_and_adversarial_review_pipeline_pin_their_caller_supplies_lines() -> None:
    qa_step_5 = section(QA_SKILL.read_text(), "5. Check the evidence into the repository").splitlines()
    assert QA_STEP_5_CALLER_SUPPLIES_LINE in qa_step_5
    helper = section(PIPELINE.read_text(), "The helper script").splitlines()
    assert PIPELINE_HELPER_CALLER_SUPPLIES_LINE in helper


# ---- AC4: coordinator review-ready handling and unchanged merge guard ---------------------------


def test_coordinator_steps_pin_review_ready_handling_and_unchanged_merge_guard() -> None:
    text = SKILL.read_text()
    step_2 = section(text, STEP_2).splitlines()
    step_3 = section(text, STEP_3).splitlines()
    assert step_2.count(REVIEW_READY_STEP_2_LINE) == 1
    assert step_3.count(REVIEW_READY_STEP_3_LINE) == 1
    assert step_3.count(QA_ROUND_EXCEPTION_LINE) == 1
    assert step_2.count(MERGE_RULES_BRIEF_LINE) == 1
    assert step_3.count(MERGE_RULES_BRIEF_LINE) == 1
    assert step_2.count(MERGE_GUARD_READ_BACK_LINE) == 1
    assert step_3.count(MERGE_GUARD_READ_BACK_LINE) == 1
    assert (ASSETS / "brief-rules.md").read_text().splitlines().count(MERGE_RULES_BRIEF_LINE) == 1


def test_the_review_ready_handback_is_classified_before_the_read_back_and_the_blocked_stop() -> None:
    body = section(SKILL.read_text(), STEP_2)
    assert REVIEW_READY_STEP_2_LINE in body
    assert body.index(REVIEW_READY_STEP_2_LINE) < body.index(STEP_2_READ_BACK)
    assert body.index(REVIEW_READY_STEP_2_LINE) < body.index(STEP_2_BLOCKED_STOP)


def test_step_4_routes_fix_round_and_qa_review_ready_handbacks() -> None:
    step_4 = section(SKILL.read_text(), STEP_4).splitlines()
    assert step_4.count(STEP_4_FIX_ROUND_ROUTING_LINE) == 1
    assert step_4.count(STEP_4_QA_CONTINUATION_LINE) == 1
    assert step_4.count(STEP_4_QA_REVIEW_READY_LINE) == 1


# ---- SKL-499 gate-ready exchange pins -----------------------------------------------------------


def test_the_gate_ready_handback_is_classified_before_the_read_back_and_the_blocked_stop() -> None:
    body = section(SKILL.read_text(), STEP_2)
    assert GATE_READY_CLASS in body
    assert body.index(GATE_READY_CLASS) < body.index(STEP_2_READ_BACK)
    assert body.index(GATE_READY_CLASS) < body.index(STEP_2_BLOCKED_STOP)


def test_the_gate_ready_handback_launches_the_gate_on_the_named_head_and_runs_the_bounded_loop() -> None:
    body = section(SKILL.read_text(), STEP_2)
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
    assert GATE_READY_LOOP_ORDER in body
    assert body.index(GATE_READY_LOOP_ORDER) < body.index(GATE_READY_LOOP_SEATS), (
        "the same-head ordering must precede the loop seats"
    )
    assert GATE_READY_LOOP_SEATS in body
    assert GATE_READY_ESCALATION_ROW in body
    assert GATE_READY_LOOP_CAP_STOP in body
    assert GATE_READY_FIXER_REVIEW in body
    assert GATE_READY_NO_GATE in body


@pytest.mark.parametrize("path,line_no,quote", CITED_LINES)
def test_the_gate_ready_citations_resolve_to_their_lines(path: str, line_no: int, quote: str) -> None:
    lines = (ROOT / path).read_text().splitlines()
    assert quote in lines[line_no - 1], f"{path}:{line_no} does not carry {quote!r}"
