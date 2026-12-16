"""Contract checks binding every merge to the head its review of record covered."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CODE_REVIEW = ROOT / "shared" / "code-review.md"
GITHUB = ROOT / "shared" / "github.md"
MERGE_APPROVAL = ROOT / "shared" / "merge-approval.md"
TODO_TRACKING = ROOT / "shared" / "todo-tracking.md"
SKILLS = ROOT / "skills"

GUARD = "run the merge guard in `references/code-review.md`"
EXPECTED_HEAD = "the reviewed full head SHA as the expected-head condition"
MATCH_HEAD = "--match-head-commit <full reviewed SHA>"
UNGUARDED_STOP = "stop and report the merge blocked"
UPDATE_QUALIFIER = "even when CI is green and the base changes touch none of the PR's files."
MERGE_RULES = (
    "The merge rules: a review of record binds only to the exact head it reviewed, "
    "so any change to the head, including an update-branch, needs a delta review posted before merging; "
    "every merge must " + GUARD + " and carry " + EXPECTED_HEAD
    + " (on GitHub, `gh pr merge <n> " + MATCH_HEAD + "`)."
)
READ_BACK_QUERY = (
    "read the PR yourself with `gh pr view <n> --json headRefOid,mergeCommit` "
    "and `gh api --paginate repos/<owner>/<repo>/pulls/<n>/reviews`."
)
READ_BACK = (
    "Select the review of record as merge guard step 2 in `references/code-review.md` does: "
    "resolve the expected author as `profile.review.record_author` when set, otherwise the login of the "
    "authenticated account (`gh api user --jq .login`); among the reviews in state `COMMENTED` whose body "
    "begins with `Review of record`, keep only those whose `user.login` equals the expected author "
    "(case-insensitive), and select the one with the greatest `submitted_at`.\n"
    "Compare the merged PR's `headRefOid` (its head at merge, not the merge commit) separately with that review's `commit_id` "
    "and with the full head SHA on its first line.\n"
    "Except under the explicit per-PR review waiver in The gate, marker reviews but none by the expected author, "
    "an expected author that cannot be resolved, a missing review, a missing SHA, or either mismatch "
    "is reported with the PR, the expected author (or `unresolved` and the failing command), "
    "each excluded review's `user.login` and `html_url`, and all available SHAs, and stops the loop.\n"
    "For a waived PR, compare the merged PR's `headRefOid` with the SHA recorded when the user gave the instruction; "
    "report and stop if that SHA is missing or differs."
)
REVIEW_POLICY_SENTENCE = (
    "> The review of record is posted as one PR review with the comment event, never as an issue comment."
)
COMMENT_REVIEW = "`--comment` PR review"
SKILL_LINES = {
    "engineering-workflow": (
        "Post the review of record on the PR as one PR review with the comment event "
        "(`gh pr review <n> --comment --body-file <file>`; first line `Review of record <full head SHA>`, "
        "then findings, verdict per finding, fix commit, issue link or `recorded` per valid finding, the models used), "
        "never as an issue comment, **before** attempting the merge.",
        "- The review of record completed at the current head, every valid finding is fixed, filed or recorded as "
        "`references/code-review.md` (Handling findings) states, "
        "and its " + COMMENT_REVIEW + " is posted and visible.",
        "- If it is `human`: tell the user the PR is merge-ready "
        "(link, head SHA, review-of-record " + COMMENT_REVIEW + " link, its `html_url`) and wait; resume at step 11 once it is merged.",
        "[scripts/pr-status.sh](scripts/pr-status.sh) prints the current branch's PR state, checks, "
        "PR reviews (including the `--comment` review of record) and issue comments.",
    ),
    "qa-verification": (
        "- Fix what the adjudicator rules valid, except what `references/code-review.md` (Handling findings) "
        "files or records, and post the review of record on the PR as a "
        + COMMENT_REVIEW + " before the merge, never after.",
    ),
    "persona-release-manager": (
        "- Re-run the review at the new head after any change, then post the review of record on the PR as a "
        + COMMENT_REVIEW + " before the merge.",
    ),
}


def section(text: str, heading: str, level: str = "##") -> str:
    match = re.search(rf"^{level} {re.escape(heading)}\s*$", text, re.MULTILINE)
    assert match, f"missing section: {heading}"
    rest = text[match.end():]
    following = re.search(rf"^#{{1,{len(level)}}} ", rest, re.MULTILINE)
    return rest[: following.start()] if following else rest


def skill(name: str) -> str:
    return (SKILLS / name / "SKILL.md").read_text()


REVIEWS_READ = (
    "2. Resolve the expected author as `profile.review.record_author` when set, otherwise the login of the "
    "authenticated account (`gh api user --jq .login`).\n"
    "   Except under the explicit per-PR review waiver in The gate, if neither yields a login, the guard does not "
    "merge and reports the failing command (the command and its exit status or empty output).\n"
    "   Read the PR's reviews with `gh api --paginate repos/<owner>/<repo>/pulls/<n>/reviews`.\n"
    "   Among the reviews in state `COMMENTED` whose body begins with `Review of record`, keep only those whose "
    "`user.login` equals the expected author (case-insensitive), and select the one with the greatest "
    "`submitted_at`; the guard's output lists each marker review it excluded, with its `user.login`, `html_url` "
    "and `commit_id`.\n"
    "   The latest review is the one with the greatest `submitted_at`, not the last in the list.\n"
    "   Take both its `commit_id` and the full head SHA on its first line."
)
FAIL_CLOSED = (
    "3. Except under the explicit per-PR review waiver in The gate, "
    "if no such review exists, either SHA is missing, or either differs from the live head, do not merge: "
    "review the delta since the reviewed head (Rounds), post that review of record, and start again at step 1."
)


def test_code_review_defines_the_merge_guard_in_order() -> None:
    body = section(CODE_REVIEW.read_text(), "Merge guard")
    steps = (
        "Every merge, by any role, runs this guard immediately before the merge command.",
        "1. Read the live PR head SHA (`gh pr view <n> --json headRefOid`).",
        REVIEWS_READ,
        FAIL_CLOSED,
        "4. Merge with " + EXPECTED_HEAD,
        MATCH_HEAD,
        "If the merge command cannot carry an expected-head condition, " + UNGUARDED_STOP + " instead of merging unguarded.",
    )
    positions = [body.find(step) for step in steps]
    assert -1 not in positions, f"merge guard missing: {steps[positions.index(-1)]}"
    assert positions == sorted(positions), "merge guard steps out of order"


def test_merge_guard_selects_the_latest_review_by_submission_time() -> None:
    body = section(CODE_REVIEW.read_text(), "Merge guard")
    assert "The latest review is the one with the greatest `submitted_at`, not the last in the list." in body


def test_merge_guard_no_longer_reads_a_comment() -> None:
    body = section(CODE_REVIEW.read_text(), "Merge guard")
    assert "review-of-record comment" not in body


def test_merge_guard_binds_a_user_waiver_to_its_head() -> None:
    body = section(CODE_REVIEW.read_text(), "Merge guard")
    assert (
        "When the user gave the explicit per-PR instruction to skip the review (The gate), "
        "there is no review of record on the PR: step 2 reads the head SHA the PR had when the user gave that instruction, "
        "and step 4 carries that full SHA."
    ) in body
    assert (
        "Record that full SHA (`gh pr view <n> --json headRefOid`) as soon as the user gives the instruction, "
        "unless the user named it; if a push could have landed between the instruction and that read, "
        "confirm the SHA with the user before relying on it."
    ) in body
    assert "The waiver covers only that head; if the head has changed since, do not merge, and ask the user again." in body
    assert (
        "Under that waiver, use the head SHA recorded when the user gave the instruction, "
        "as the paragraph below specifies."
    ) in body


def test_review_of_record_is_posted_as_a_comment_pr_review() -> None:
    body = section(CODE_REVIEW.read_text(), "Review of record")
    lines = (
        "Post the review of record as one PR review with the comment event, at the reviewed head, never as an issue comment: "
        "on GitHub, `gh pr review <n> --comment --body-file <file>`, with the body file in the scratch directory, never in the checkout.",
        "The body's first line is `Review of record <full 40-character head SHA>`, followed by the reviewer and adjudicator names and models, "
        "the reviewer's findings, the verdict per finding, and the fix commit for each valid one, "
        "the tracker issue link for a confirmed `pre-existing` one, or `recorded` for one below the severity gate.",
        "Each delta round posts a new review; never edit an earlier one.",
        "If the host denies the post, do not fall back to an issue comment: report the exact command and the denial, and stop.",
        "Post it, confirm it landed, and only then move to merging.",
    )
    positions = [body.find(line) for line in lines]
    assert -1 not in positions, f"review of record step 4 missing: {lines[positions.index(-1)]}"
    assert positions == sorted(positions), "review of record step 4 out of order"
    assert "Post the review of record as one PR comment" not in body


def test_review_of_record_step_4_carves_out_only_pre_existing_and_below_gate_findings() -> None:
    body = section(CODE_REVIEW.read_text(), "Review of record")
    assert (
        "Fix every finding ruled valid in the same PR, except a confirmed `pre-existing` finding, "
        "which is filed instead, and a delta-round finding below the severity gate, which is recorded instead "
        "(Handling findings)."
    ) in body


def test_the_adjudicator_gets_the_cumulative_diff_in_every_round() -> None:
    # SKL-343: the pre-existing rule is judged against the PR's cumulative diff, so a delta-round
    # adjudicator gets that range as well as the delta.
    body = section(CODE_REVIEW.read_text(), "Review of record")
    assert (
        "Give it the diff reference (the PR's cumulative `origin/<base>...HEAD` in every round, and in a later "
        "round also the delta since the last reviewed head) and the reviewer's findings"
    ) in body


def test_a_delta_round_brief_carries_the_prior_review_and_the_adjudicator_brief_never_does() -> None:
    # SKL-343
    rounds = section(CODE_REVIEW.read_text(), "Rounds", "###")
    lines = (
        "A delta round's reviewer brief carries every earlier `Review of record <sha>` PR review on the PR, their findings and "
        "per-finding verdicts, labelled as historical context that does not decide the current verdict.",
        "The reviewer raises a finding already adjudicated there only when the delta changes the code it concerns "
        "or newly calls, imports or exercises that code.",
        "- The adjudicator brief, and any shadow-adjudicator brief, never carry the prior review of record; "
        "both stay clean, neutral.",
    )
    positions = [rounds.find(line) for line in lines]
    assert -1 not in positions, f"Rounds line missing: {lines[positions.index(-1)]}"
    assert positions == sorted(positions), "Rounds lines out of order"


def test_the_pre_existing_tag_is_defined_once_under_handling_findings() -> None:
    # SKL-343
    text = CODE_REVIEW.read_text()
    assert text.count("`pre-existing` tag:") == 1
    body = section(text, "Handling findings")
    lines = (
        "- `pre-existing` tag: the defect is present at the base SHA (the merge base of the reviewed head and the "
        "integration branch) in code the PR's cumulative diff (base SHA to head, in every round) neither changes "
        "nor newly calls, imports or exercises.",
        "The adjudicator confirms the tag against the base SHA; an unconfirmed tag is handled as any other finding.",
        "A confirmed `pre-existing` finding is listed in the review of record and does not block the merge; "
        "before merge, the engineer files it as a tracker issue and links that issue in the review-of-record thread.",
        "It is the only finding the engineer files rather than fixes in the PR.",
        "A Medium or Low finding accepted with a reason in the pre-PR arbiter report does not thereby gain "
        "`pre-existing` status.",
    )
    positions = [body.find(line) for line in lines]
    assert -1 not in positions, f"pre-existing rule line missing: {lines[positions.index(-1)]}"
    assert positions == sorted(positions), "pre-existing rule lines out of order"


SEVERITY_GATE = (
    "- A finding that is fixed and names more locations of the same defect is fixed at every location.",
    "- Valid findings are fixed in the PR, never filed as follow-ups, except a confirmed `pre-existing` finding "
    "and a delta-round finding below the severity gate.",
    "- Severity gate: in round 1 every valid finding is fixed.",
    "In a delta round (round 2 onward), a valid finding forces a fix and a new head only when the adjudicator rules "
    "it Critical or High, rules that it blocks merge, or rules that it changes an acceptance criterion's outcome.",
    "Every other valid delta-round finding (Medium, Low, nit) is below the severity gate: it is not fixed, and the "
    "engineer records its full text in the PR body and in a story comment when there is a story.",
    "When no finding forces a fix, the reviewed head merges as is; the merge guard still requires a review of record "
    "on that exact head.",
    "The recorded text is the owner's hand-off for filing, so it must be complete enough to file: the finding's "
    "`file:line`, severity, rationale, failure scenario and the adjudicator's verdict.",
)


def test_handling_findings_defines_the_severity_gate_once() -> None:
    # Delta rounds fix only Critical, High, blocking or AC-changing findings; the rest are recorded.
    text = CODE_REVIEW.read_text()
    assert text.count("- Severity gate:") == 1
    body = section(text, "Handling findings")
    positions = [body.find(line) for line in SEVERITY_GATE]
    assert -1 not in positions, f"severity gate line missing: {SEVERITY_GATE[positions.index(-1)]}"
    assert positions == sorted(positions), "severity gate lines out of order"
    review_of_record = section(text, "Review of record")
    # The adjudicator gets the criteria it rules on, and rules on all three triggers.
    assert "plus the story's acceptance criteria when there is a story, and ask it to verify" in review_of_record
    assert "whether it blocks merge, and whether it changes an acceptance criterion's outcome" in review_of_record
    # Every other statement of the rule defers to Handling findings instead of restating the threshold.
    assert (
        "The only valid findings left unfixed are a confirmed `pre-existing` one, which is filed, and a delta-round "
        "one below the severity gate, which is recorded (Handling findings)."
    ) in section(text, "The gate")
    assert (
        "The severity gate (Handling findings) decides which of a delta round's valid findings are fixed and so start "
        "another round."
    ) in section(text, "Rounds", "###")
    assert "with every valid finding handled as its Handling findings section states." in skill("persona-architect")
    assert "to remediate the valid findings as `references/code-review.md` (Handling findings) states," in skill(
        "persona-staff-devops"
    )


def test_gate_requires_the_review_of_record_as_a_pr_review() -> None:
    body = section(CODE_REVIEW.read_text(), "The gate")
    assert (
        "Never attempt a merge until the review of record is posted on the PR as a PR review, "
        "except under the explicit per-PR review waiver in The gate."
    ) in body


def test_shadow_verdicts_go_in_the_review_of_record() -> None:
    body = section(CODE_REVIEW.read_text(), "Shadow adjudicators", "###")
    assert (
        "Record each shadow's verdicts beside the adjudicator's in the review of record, "
        "under an \"Adjudicator comparison\" heading, with an agreement summary."
    ) in body


def test_update_branch_is_a_head_change_that_needs_a_delta_review() -> None:
    text = CODE_REVIEW.read_text()
    assert (
        "An update-branch that changes the head SHA creates a new head that needs a delta review before the PR merges, "
        + UPDATE_QUALIFIER
    ) in section(text, "Merge guard")
    assert (
        "After an update that changes the head SHA, the review of record is stale until a delta review covers "
        "the new head (Merge guard), " + UPDATE_QUALIFIER
    ) in section(text, "Watching the PR")


def test_merge_owner_points_at_the_guard() -> None:
    body = section(CODE_REVIEW.read_text(), "Merge owner")
    assert "merge without asking, through the merge guard below" in body


def test_github_never_merges_green_alone() -> None:
    body = section(GITHUB.read_text(), "Merging")
    assert "merge whichever PR is green immediately" not in body
    assert "merge a PR as soon as it is green and its review of record covers its current head" in body
    assert "the merge guard in `references/code-review.md` passes" in body
    assert (
        "After any merge, update the remaining PRs except promotion PRs (Promotion) and re-arm their watches; "
        "each update that changes the head SHA needs a delta review before that PR merges."
    ) in body


def test_github_merge_bar_requires_the_comment_review_with_a_waiver_exception() -> None:
    body = section(GITHUB.read_text(), "Merging")
    for sentence in (
        "Except under the explicit per-PR review waiver in The gate, the merge bar requires a completed review of record at the current head.",
        "Post it as a `--comment` PR review and confirm its state is `COMMENTED` and its `commit_id` matches that head before any merge attempt.",
        "Under the waiver, use the head SHA recorded when the user gave the instruction and run the merge guard.",
    ):
        assert sentence in body, f"github.md Merging missing: {sentence}"
    assert "review-of-record comment" not in body


def test_merge_approval_url_is_the_review_html_url() -> None:
    text = MERGE_APPROVAL.read_text()
    assert (
        "The review-of-record URL is the review's `html_url` from the reviews API (`#pullrequestreview-<id>`), "
        "not a PR comment URL and not the PR URL alone."
    ) in text
    assert "#issuecomment-" not in text
    assert "#pullrequestreview-1 |" in text


def test_todo_tracking_names_the_review_of_record() -> None:
    text = TODO_TRACKING.read_text()
    assert "each review round and finding, the review of record, the merge," in text
    assert "review-of-record comment" not in text


def test_engineering_workflow_merge_uses_the_guard() -> None:
    body = section(skill("engineering-workflow"), "10. Merge")
    autonomous = next(ln for ln in body.splitlines() if ln.startswith("- If `profile.review.merge_owner` is `agent`:"))
    assert GUARD in autonomous
    assert EXPECTED_HEAD in autonomous
    assert MATCH_HEAD in autonomous
    approved = next(ln for ln in body.splitlines() if ln.startswith("4. Re-read the live PR,"))
    assert "run the merge guard in `references/code-review.md`" in approved
    assert UNGUARDED_STOP + " instead of merging unguarded" in approved


def test_qa_evidence_merge_uses_the_guard() -> None:
    text = skill("qa-verification")
    line = next(ln for ln in text.splitlines() if "Merge only on the exact final head" in ln)
    assert GUARD in line
    assert EXPECTED_HEAD in line
    assert MATCH_HEAD in line
    assert "if the merge command cannot carry it, " + UNGUARDED_STOP in line


def test_story_to_done_briefs_carry_the_merge_rules() -> None:
    text = skill("story-to-done")
    for heading in (
        "2. Senior engineer: implement to deployment review",
        "3. QA agent: verify the deployed story",
    ):
        assert MERGE_RULES in section(text, heading), f"{heading} brief missing the merge rules"


def test_story_to_done_reads_back_the_reviewed_head() -> None:
    text = skill("story-to-done")
    engineer = section(text, "2. Senior engineer: implement to deployment review")
    assert "the head SHA each PR's review of record covered" in engineer
    for heading in (
        "2. Senior engineer: implement to deployment review",
        "3. QA agent: verify the deployed story",
    ):
        body = section(text, heading)
        assert READ_BACK_QUERY + "\n" + READ_BACK in body, f"{heading} missing the reviewed-head read-back"
    done = section(text, "4. Act on the QA outcome")
    assert "the evidence PR is merged on the head its review of record covered" in done


def test_story_to_done_read_backs_open_with_their_own_lead_in() -> None:
    text = skill("story-to-done")
    assert (
        "Then, for every PR it merged, " + READ_BACK_QUERY
    ) in section(text, "2. Senior engineer: implement to deployment review")
    assert (
        "For every PR it merged, such as the evidence PR, " + READ_BACK_QUERY
    ) in section(text, "3. QA agent: verify the deployed story")


def test_story_to_done_read_backs_compare_each_sha_separately_and_fail_closed() -> None:
    text = skill("story-to-done")
    for heading in (
        "2. Senior engineer: implement to deployment review",
        "3. QA agent: verify the deployed story",
    ):
        body = section(text, heading)
        assert (
            "Compare the merged PR's `headRefOid` (its head at merge, not the merge commit) separately with that review's `commit_id` "
            "and with the full head SHA on its first line."
        ) in body, heading
        assert (
            "Except under the explicit per-PR review waiver in The gate, marker reviews but none by the expected author, "
            "an expected author that cannot be resolved, a missing review, a missing SHA, or either mismatch "
            "is reported with the PR, the expected author (or `unresolved` and the failing command), "
            "each excluded review's `user.login` and `html_url`, and all available SHAs, and stops the loop."
        ) in body, heading


def test_story_to_done_read_backs_check_a_waived_pr_against_the_recorded_sha() -> None:
    text = skill("story-to-done")
    for heading in (
        "2. Senior engineer: implement to deployment review",
        "3. QA agent: verify the deployed story",
    ):
        assert (
            "For a waived PR, compare the merged PR's `headRefOid` with the SHA recorded when the user gave the instruction; "
            "report and stop if that SHA is missing or differs."
        ) in section(text, heading), heading


# Review of record round 2 finding 1: the ledger read-back is scoped to the gate rounds and loop
# verifier passes the coordinator ran on the merged head, so a post-PR head that a delta review
# covered alone, and a loop that converged at its review stage before any verifier pass, merge
# without a ledger entry instead of aborting a valid, fully reviewed PR at read-back. Review of
# record round 3 finding 1: a delta review needs an earlier qualified PR head. This includes
# the restored head when every verified finding from the dropped commits was filed.
# Review of record round 4 finding 1: a merged head whose last gate round or loop
# verifier pass returned findings stops the loop unless every verified finding was filed through the
# dropped-fixer handling. The restored head already has the verifier entry from before the fix.
LEDGER_READ_BACK = (
    "For each gate round and each loop verifier pass you ran on the merged PR's `headRefOid`, check "
    "for a matching entry in the `## Arbitration ledger` you hold for that PR. If a round or pass you "
    "ran on that head has no entry, report it with the PR and stop the loop. If the last gate round "
    "or loop verifier pass on that head returned findings rather than convergence, report the PR, the "
    "ledger's head coverage and the last gate result and stop the loop unless the senior engineer "
    "filed every verified finding from that pass through the gate-ready handling above. When the "
    "coordinator drops one or more fixer commits and the senior engineer files every verified "
    "finding the dropped commits carried without changing code, the restored head already has the "
    "`escalation-verification` entry from the pass before the fix. A merged head on which you ran no "
    "gate round or loop verifier pass can lack an entry in only two cases. First, the review of "
    "record covered this head by delta alone after the PR opened. This case requires that your gate "
    "or loop converged on an earlier head of the same PR or that the PR opened on the restored head "
    "described above with its verifier entry and all verified findings from the dropped commits "
    "filed. Second, the two-lens loop you ran on this head converged at its review stage before any "
    "verifier pass. Record which case applies and continue. Any other "
    "no-entry merged head stops the loop. Report the PR, the ledger's head coverage and the last gate "
    "result. The review of record alone never shows that the pre-PR gate converged or that the senior "
    "engineer filed its findings."
)


def test_story_to_done_read_back_scopes_the_ledger_check_to_the_rounds_it_ran() -> None:
    body = section(skill("story-to-done"), "2. Senior engineer: implement to deployment review")
    assert LEDGER_READ_BACK in body
    assert "a merged head with no entry in the held ledger" not in body
    # Review of record round 3 finding 1: the read-back no longer continues on any no-entry head.
    assert "the read-back records that the head never went through a gate and continues" not in body
    assert "Any other no-entry merged head" in body
    # Review of record round 4 finding 1: the convergence check covers entry-present heads, not just
    # no-entry heads, and a dropped-fixer merge whose findings were all filed is not aborted.
    assert "returned findings rather than convergence" in body
    assert "one of three facts holds" not in body
    assert "the PR opened on the restored head described above with its verifier entry" in body
    assert "the senior engineer files every verified finding the dropped commits carried" in body
    assert "the senior engineer filed every verified finding from that pass" in body
    assert "every verified finding that pass carried was filed" not in body
    assert "filing every verified finding the dropped commit carried" not in body
    assert "dropped the fixer commit that carried the convergence" not in body


def test_skills_name_the_comment_pr_review() -> None:
    for name, lines in SKILL_LINES.items():
        text = skill(name)
        for line in lines:
            assert line in text.splitlines(), f"{name} missing: {line}"


def test_review_policy_says_the_review_of_record_is_a_pr_review() -> None:
    for name in ("linear-user-story", "linear-bug"):
        block = [ln for ln in skill(name).splitlines() if ln.startswith("> ")]
        assert REVIEW_POLICY_SENTENCE in block, f"{name} Review Policy missing the format sentence"
        policy = block.index(next(ln for ln in block if ln.startswith("> **Review Policy**")))
        assert block.index(REVIEW_POLICY_SENTENCE) == policy + 2, f"{name} sentence not in the Review Policy block"
