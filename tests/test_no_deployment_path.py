"""SKL-162, SKL-282 and SKL-269: the run paths (spike, no-deployment, deployed).

SKL-162 selects exactly one path in engineering-workflow step 1; SKL-282 hands the no-deployment and
spike paths off to deployment review in steps 11 and 12 without a deploy; SKL-269 has qa-verification
apply the same path conditions and verify those two paths without a deployed environment. SKL-270
replaces both skills' prose selection with a call to `scripts/select-path.py`.
"""

import hashlib
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "engineering-workflow" / "SKILL.md"


def section(text: str, heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\s*$", text, re.MULTILINE)
    assert match, f"missing section: {heading}"
    rest = text[match.end():]
    following = re.search(r"^## ", rest, re.MULTILINE)
    return rest[: following.start()] if following else rest


def step_one_lines() -> list[str]:
    return section(SKILL.read_text(encoding="utf-8"), "1. Triage the story").splitlines()


# Each normative sentence of the step 1 path selection, pinned whole on its own line, so a
# deleted or reworded sentence fails exactly one test id.
#
# SKL-270 replaced SKL-162's prose selection (the "brief-governs" and "select-before-later-steps"
# sentences, the four ask-case bullets with their "ask-intro", "ask-precedence" and
# "ask-answer-is-path" sentences, and the three selection bullets under "select-intro") with a call
# to `scripts/select-path.py`, so the path is chosen by unit-tested code and the three skills that
# select it cannot disagree. The ask cases, the selection conditions and their precedence moved into
# the script; `tests/test_select_path.py` asserts each output and its precedence over the next, so the
# removed `test_ask_cases_are_exactly_the_four_named_cases`,
# `test_selection_conditions_are_ordered_spike_then_no_deployment_then_deployed` and
# `test_ask_cases_come_before_the_selection_they_take_precedence_over` keep their coverage there.
# The script call, the label and recorded-path arguments, the exit-status rule and the `ask:` handling
# are pinned below in their place, and the subsection stays closed to unpinned lines.
PINS = {
    "triage-item": '6. Select the run\'s path as "Select the path" below states, before any later step runs.',
    "move-after-path": "7. Move it to `profile.tracker.states.in_progress` and read it back to confirm.",
    "subsection": "### Select the path",
    "three-paths": "A run follows exactly one path: `spike`, `no-deployment` or `deployed`.",
    "select-before-later-steps": "Select the path before any later step runs.",
    "run-script": (
        "From inside the target repository, run `python3 <skill dir>/scripts/select-path.py --title='<story title>'`, "
        "where `<skill dir>` is the absolute directory your runtime loaded this skill from."
    ),
    "labels": (
        "Add `--label='<name>'` for each label name the story carries as read from the tracker, under the "
        'differing-team rule in [references/linear.md](references/linear.md) "Team resolution"; the script '
        "compares names only."
    ),
    # The title and labels are tracker text, so the call single-quotes them and the shell expands none.
    "quoting": "Write each `'` inside the title or a label as `'\\''`, so the shell expands nothing in either.",
    "brief-recorded-path": (
        "When a brief holds a line whose whole text is exactly `path: spike`, `path: no-deployment` or "
        "`path: deployed`, add `--recorded-path` with that value, so the path is never reselected."
    ),
    "script-output": (
        "The script prints one line, the path or an `ask:` line, and exits 0; any other exit status is no "
        "path: stop and report its stderr line."
    ),
    "ask-handling": (
        "On an `ask:` line, when the user invoked this skill directly, ask the user and accept only `spike`, "
        "`no-deployment` or `deployed` as the answer, which is the path; when this skill runs as a "
        "story-to-done role, stop and quote the `ask:` line in the handback."
    ),
    "no-inference": "Never infer a path from prose, and read one only from an exact `path:` line as above.",
    "path-governs-run": "The selected path governs the whole run.",
}


@pytest.mark.parametrize("pin", list(PINS.values()), ids=list(PINS))
def test_step_one_pins_path_selection_sentence(pin: str) -> None:
    assert pin in step_one_lines(), f"step 1 must read the pinned sentence exactly: {pin}"


def block_after(lines: list[str], intro: str) -> list[str]:
    """The bullet lines that directly follow ``intro``, after any blank lines."""
    assert intro in lines, f"missing block intro: {intro}"
    start = lines.index(intro) + 1
    while start < len(lines) and not lines[start].strip():
        start += 1
    block = []
    for line in lines[start:]:
        if not line.startswith("- "):
            break
        block.append(line)
    return block


TRACKER_FALLBACK = "If the tracker cannot be updated, stop and say the transition was not performed; never claim it was."
SUBSECTION_ORDER = (
    "subsection",
    "three-paths",
    "select-before-later-steps",
    "run-script",
    "labels",
    "quoting",
    "brief-recorded-path",
    "script-output",
    "ask-handling",
    "no-inference",
    "path-governs-run",
)


def test_path_is_selected_before_the_story_moves_to_in_progress() -> None:
    lines = step_one_lines()
    assert lines.index(PINS["triage-item"]) + 1 == lines.index(PINS["move-after-path"])


# Step 1 holds no unpinned addition: its non-blank lines other than the pins hash to the base
# commit 7ae1b94 step 1 without its "6. Move it to ..." line, which "move-after-path" renumbers, and with
# SKL-237's unestimated-type reading of the two "refined and pointed" lines (tests/test_story_refinement.py).
STEP_ONE_UNPINNED_SHA256 = "5b947c13a751f6608d794f636f864b0b5fdc82ffb13b986f2c4054c55f930222"


def test_step_one_has_no_unpinned_line() -> None:
    pins = set(PINS.values())
    rest = [line for line in step_one_lines() if line.strip() and line not in pins]
    assert hashlib.sha256("\n".join(rest).encode()).hexdigest() == STEP_ONE_UNPINNED_SHA256


def test_subsection_directly_follows_the_tracker_fallback_paragraph() -> None:
    lines = step_one_lines()
    assert lines.index(PINS["subsection"]) == lines.index(TRACKER_FALLBACK) + 2


def test_subsection_holds_only_the_pinned_sentences_in_order() -> None:
    lines = step_one_lines()
    body = [line for line in lines[lines.index(PINS["subsection"]):] if line.strip()]
    assert body == [PINS[key] for key in SUBSECTION_ORDER]


# AC3: the path selection lives in step 1 only; no pinned sentence appears in any later step.
@pytest.mark.parametrize("key", list(PINS), ids=list(PINS))
def test_path_selection_sentence_appears_only_in_step_one(key: str) -> None:
    lines = SKILL.read_text(encoding="utf-8").splitlines()
    assert lines.count(PINS[key]) == 1, f"{key} must appear exactly once in the skill"


# SKL-282: steps 11 and 12 hand a `no-deployment` or `spike` run off to deployment review without a
# deploy, and a spike with no tracked-file change skips steps 4 to 10.
# Each normative sentence SKL-282 adds, pinned whole on its own line within its step, so a deleted
# or reworded sentence fails its own test id.
SPIKE_NO_CHANGE_PINS = {
    "spike-subsection": "### Spike with no tracked-file change",
    "spike-three-checks": (
        "On the `spike` path, before step 4, fetch `origin`, confirm the checkout is on the spike's branch "
        "(`git branch --show-current` names it) and that the branch contains every commit of "
        "`origin/<profile.git.integration_branch>` (`git rev-list --count "
        "HEAD..origin/<profile.git.integration_branch>` prints `0`; otherwise update the branch first), and "
        "check for a tracked-file change in the working tree (`git diff --name-only`), the index "
        "(`git diff --cached --name-only`) and the commits relative to `origin/<profile.git.integration_branch>` "
        "(`git diff --name-only origin/<profile.git.integration_branch>...HEAD`)."
    ),
    "spike-no-hidden-changes": (
        "A stash or a file marked assume-unchanged or skip-worktree hides a tracked-file change from those "
        "checks, so `git stash list` must print no entry made on the spike's branch (one that reads "
        "`WIP on <branch>:` or `On <branch>:`), and `git ls-files -v` must print no line whose tag is a "
        "lowercase letter (assume-unchanged) or `S` (skip-worktree)."
    ),
    "spike-check-failure-stops": (
        "A failed fetch, or a `git` command above that exits non-zero, never reads as no tracked-file change: "
        "stop and resolve it before deciding."
    ),
    "spike-skip-and-recheck": (
        "Skip steps 4 to 10 only when all three checks show no tracked-file change, and repeat the fetch, the "
        "branch confirmations and every check immediately before step 12."
    ),
    "spike-untracked-deliverable": (
        "An untracked file is not a tracked-file change, so a deliverable that exists only as an untracked "
        "file is linked on the story as an attachment, and the step 12 note says it had no PR review or CI "
        "check."
    ),
    "spike-deliverable-no-secret": (
        "Before you link any deliverable on the story, as a comment or an attachment, confirm it holds no "
        "secret."
    ),
    "spike-change-runs-gates": (
        "If a tracked-file change appears at any point, complete steps 4 to 10 with every applicable gate, and "
        "the merge path of step 12 applies."
    ),
    "spike-merge-path-sticks": (
        "Once a tracked-file change has appeared, the spike stays on that merge path and the checks are not "
        "repeated, so a merged spike is never sent back through steps 4 to 10."
    ),
    "spike-pr-gates-unchanged": (
        "Any PR a spike produces runs every gate steps 4 to 10 define: the `spike` path changes no gate, "
        "waiver, admin override or expected-head condition."
    ),
}
STEP_ELEVEN_PINS = {
    "deploy-deployed-only": "This step runs on the `deployed` path only.",
    "deploy-skipped": "On the `no-deployment` and `spike` paths, skip it: claim no deploy and verify none.",
    "steps-through-merge-unchanged": (
        "Every step up to and including the merge runs on those two paths as on the `deployed` path, except "
        'steps 4 to 10 when the "Spike with no tracked-file change" subsection lets a spike skip them.'
    ),
}
STEP_TWELVE_PINS = {
    "deployed-conditions-scoped": (
        '"Only after the deployment is verified", its "(never on merge alone)" parenthetical and the Done '
        "sentence above apply to the `deployed` path only."
    ),
    "handoff-subsection": "### Handoff on the `no-deployment` and `spike` paths",
    "handoff-merged-commit-defined": (
        "The merged commit is the commit that merging this story's PR in step 10 put on the integration "
        "branch, as `profile.git.merge_method` produced it: the merge commit, the squash commit or the last "
        "rebased commit, which `gh pr view <PR number> --json mergeCommit --jq .mergeCommit.oid` prints."
    ),
    # `handoff-after-merge` pins exactly AC1's condition: the merged commit confirmed on the
    # integration branch after a fetch (ancestry check only). It replaces an earlier pin of the same id
    # that also required the story's change to still be in effect on that branch, and the
    # `handoff-reverted-stops` pin that stopped the handoff when it was not. Both were dropped by the
    # owner's scope ruling on PR 224 (option (b)): that check went beyond AC1 and drew a new valid
    # finding in each of six review rounds. AC1's coverage is kept by this pin together with
    # `handoff-merged-commit-defined` and `test_handoff_blocks_appear_once_in_order`.
    "handoff-after-merge": (
        "Run this step once a fetch of `origin` shows the merged commit on "
        "`origin/<profile.git.integration_branch>` (`git merge-base --is-ancestor <merged commit> "
        "origin/<profile.git.integration_branch>` exits 0)."
    ),
    "handoff-spike-no-change": (
        "For a spike with no tracked-file change, run it instead once the checks repeated immediately before "
        "this step still show no tracked-file change and each deliverable is linked on the story as a comment "
        "or an attachment."
    ),
    # SKL-270 replaced SKL-282's "naming the path and the merged commit" with the exact `path: <value>`
    # line, which story-to-done and qa-verification pass to `scripts/select-path.py` as
    # `--recorded-path`; this pin keeps the merged commit and now also pins that line's format.
    "handoff-note": (
        "1. Add a concise implementation and handoff note naming the merged commit and carrying the path as a "
        "line whose whole text is exactly `path: <value>` (`path: no-deployment` or `path: spike`)."
    ),
    "handoff-note-no-change": (
        "   For a spike with no tracked-file change, the note names the path, states there is no merged commit, "
        "and says the spike had no tracked-file change and that steps 4 to 10 were skipped."
    ),
    "handoff-note-deliverables": (
        "   On `spike`, the note also names, for each deliverable the spike's Deliverables section lists, its "
        "link and, when the deliverable is a tracked artifact, its commit on "
        "`origin/<profile.git.integration_branch>`."
    ),
    "handoff-move": "2. Move the story to `profile.tracker.states.in_deployment_review`.",
    "handoff-state-absent": (
        "   If the profile sets no `in_deployment_review` state, stop and say the transition was not "
        "performed; never invent a state name."
    ),
    "handoff-read-back": "3. Read the story back to confirm the state.",
    "handoff-done-merged-commit": (
        "Done comes later, after the acceptance criteria are verified against the merged commit, not in a "
        "deployed environment (see `references/linear.md`)."
    ),
    "handoff-done-deliverables": (
        "For a spike with no tracked-file change, Done comes later, after the acceptance criteria are verified "
        "against the deliverables the step 12 note links."
    ),
}
HANDOFF_PINS = {
    **SPIKE_NO_CHANGE_PINS,
    **STEP_ELEVEN_PINS,
    **STEP_TWELVE_PINS,
}
HANDOFF_SECTIONS = {
    **dict.fromkeys(SPIKE_NO_CHANGE_PINS, "3. TDD per slice"),
    **dict.fromkeys(STEP_ELEVEN_PINS, "11. Deploy and verify"),
    **dict.fromkeys(STEP_TWELVE_PINS, "12. Deployment review"),
}


@pytest.mark.parametrize("key", list(HANDOFF_PINS), ids=list(HANDOFF_PINS))
def test_handoff_pins_sentence_in_its_step(key: str) -> None:
    lines = section(SKILL.read_text(encoding="utf-8"), HANDOFF_SECTIONS[key]).splitlines()
    heading = STEP_TWELVE_PINS["handoff-subsection"]
    if key in STEP_TWELVE_PINS and key not in ("deployed-conditions-scoped", "handoff-subsection"):
        # The handoff list repeats the `deployed` read-back line, so these pins are looked up only
        # below the handoff subsection heading.
        assert heading in lines, "step 12 must hold the handoff subsection"
        lines = lines[lines.index(heading):]
    assert HANDOFF_PINS[key] in lines, f"step {HANDOFF_SECTIONS[key]} must read the pinned sentence: {key}"


def added_blocks() -> list[str]:
    """The exact text SKL-282 inserts into steps 3, 11 and 12, built from the pins in order."""
    p = HANDOFF_PINS
    spike = (
        f"{p['spike-subsection']}\n\n{p['spike-three-checks']}\n{p['spike-no-hidden-changes']}\n"
        f"{p['spike-check-failure-stops']}\n{p['spike-skip-and-recheck']}\n{p['spike-untracked-deliverable']}\n"
        f"{p['spike-deliverable-no-secret']}\n{p['spike-change-runs-gates']}\n{p['spike-merge-path-sticks']}\n{p['spike-pr-gates-unchanged']}\n\n"
    )
    eleven = f"{p['deploy-deployed-only']}\n{p['deploy-skipped']}\n{p['steps-through-merge-unchanged']}\n\n"
    twelve = (
        f"\n{p['deployed-conditions-scoped']}\n\n{p['handoff-subsection']}\n\n"
        f"{p['handoff-merged-commit-defined']}\n{p['handoff-after-merge']}\n"
        f"{p['handoff-spike-no-change']}\n\n"
        f"{p['handoff-note']}\n{p['handoff-note-no-change']}\n{p['handoff-note-deliverables']}\n"
        f"{p['handoff-move']}\n{p['handoff-state-absent']}\n{p['handoff-read-back']}\n\n"
        f"{p['handoff-done-merged-commit']}\n{p['handoff-done-deliverables']}\n"
    )
    return [spike, eleven, twelve]


# SKL-282 replaced SKL-162's `test_steps_two_to_twelve_are_unchanged`, which hashed steps 2 to 12
# whole against the base commit 7ae1b94 and so failed on any edit, including the step 3, 11 and 12
# additions SKL-282 is in scope to make. Its coverage is kept, not loosened: the same digest of the
# same text still has to match once the three SKL-282 blocks are cut out, so every pre-existing
# sentence of steps 2 to 12 (the `deployed` path text of steps 11 and 12 included) must stay byte for
# byte as it was, and the blocks themselves are kept whole and in order by the pins in
# `HANDOFF_PINS` and `test_handoff_blocks_appear_once_in_order`.
# The severity gate re-baselined it for three lines of steps 8 and 9 (the Remediate intro, the review-of-record
# line and the review-of-record merge-readiness bullet); tests/test_merge_guard.py pins the last two.
STEPS_TWO_TO_TWELVE_SHA256 = "d0155b7d60778ae01adb1f16eba7140474c8c127531b159d31b4f8dd26a90eb3"
# SKL-270 makes the `deployed` step 12 note carry the exact `path: deployed` line that story-to-done
# and qa-verification pass to `scripts/select-path.py` as `--recorded-path`. The digest above is kept:
# that one line is pinned here and swapped back to its pre-SKL-270 text before hashing, so every other
# byte of steps 2 to 12 still has to match.
DEPLOYED_NOTE = (
    "2. Add a concise implementation and deployment note carrying the path as a line whose whole text is "
    "exactly `path: deployed`."
)
DEPLOYED_NOTE_BEFORE_SKL_270 = "2. Add a concise implementation and deployment note."
# SKL-70 adds two step 2 lines: one accepts a worktree the brief names, one keeps a branch only behind its
# base from a recut. The digest above is kept: both lines are pinned here (and in
# tests/test_engineering_workflow_worktree.py) and cut out before hashing.
WORKTREE_CLAUSE = (
    "When the brief, or a later message resuming you, names a `worktree:` path, work in that worktree from then "
    "on and leave any earlier one, run every repository command (git, tests, builds, scripts and `gh`) with "
    "that worktree as the working directory or the repository argument, and cut no other story worktree, after "
    "confirming that its branch is based on the base the branch rule in `references/github.md` selects "
    "(`origin/<profile.git.integration_branch>` by default) and recutting it per the worktree rule in "
    "`references/github.md` if it is not; without a `worktree:` line, cut the branch and worktree as the "
    "sentence above states."
)
NO_RECUT_CLAUSE = (
    "That confirmation is the base hard gate in `references/github.md`, which a branch that is only behind its "
    "base still passes, so such a branch, including one that heads an open PR, is never recut."
)
# SKL-346 adds two lines to the Verify stage of step 4's Escalation section. The digest above is kept the
# same way: those lines are pinned here and cut out before hashing, so every other byte still has to match.
VERIFIER_LINES = (
    "   It writes, each on its own line of its report, `VERIFIED-HEAD: <full head SHA>` for the head it verified "
    "and `VERIFIER: <agent name> <model id>` for itself, and the caller saves that report to a file and cites its "
    "absolute path, or the `https://` URL where it is published.\n"
    "   The optional accelerator below writes neither line and saves no report, so a round whose report must be "
    "cited runs this stage by hand.\n"
)
# SKL-411 (AC8) adds the re-gate base line to step 4. The digest above is kept the same way: the line is
# pinned here and cut out before hashing, so every other byte still has to match.
REGATE_LINE = (
    "The re-gate base follows that skill's \"Delta re-gate and reuse\" section: the first gate of a story passes "
    "`--base origin/<integration branch> --story-base origin/<integration branch>`, a re-gate after a fix must pass "
    "`--delta --story-base origin/<integration branch>`, and when `--delta` exits 12 "
    "because no accepted run is an ancestor of HEAD (usually after a rebase onto a moved base) the re-gate must "
    "pass `--base origin/<integration branch> --story-base origin/<integration branch>`, a full review the script "
    "never falls back to by itself.\n"
)
# SKL-499 adds the caller-supplied gate report line to step 4. The digest above is kept the same way: the
# line is pinned here and cut out before hashing, so every other byte still has to match, and
# tests/test_coordinator_launches_seats.py pins the line whole in the step 4 section.
CALLER_SUPPLIED_GATE_LINE = (
    "When the caller supplies the gate's report for the head under review, that report is the gate's output "
    "and the engineer runs no gate phase."
)
# SKL-516 appends the caller-supplies sentence to the step 7 review of record line, and the
# optional-reviewer and shadow-adjudicator story-to-done override sentences to steps 6 and 7. The
# digest above is kept the same way: each sentence is pinned here and cut out before hashing, which
# restores the lines byte for byte, so every other byte still has to match, and
# tests/test_coordinator_launches_seats.py pins the rules across the loaded skills.
STORY_TO_DONE_CALLER_SUPPLIES_SENTENCE = (
    " Under story-to-done the caller supplies every reviewer, adjudicator and phase report, and the "
    "role launches none: the caller launches the review of record's reviewer and adjudicator on their "
    "`profile.review` seats and returns both reports to the role, which posts the review of record."
)
STORY_TO_DONE_OPTIONAL_REVIEWERS_SENTENCE = (
    " Under story-to-done the caller launches each enabled `profile.review.optional_reviewers` "
    "entry and returns the report, and the role launches none."
)
STORY_TO_DONE_SHADOW_ADJUDICATORS_SENTENCE = (
    " Under story-to-done the caller launches each enabled `profile.review.shadow_adjudicators` "
    "entry and returns the report, and the role launches none."
)


def steps_two_to_twelve() -> str:
    text = SKILL.read_text(encoding="utf-8")
    start = text.index("\n## 2. Plan slices\n") + 1
    end = text.index("\n## Operational rules\n") + 1
    return text[start:end]


# SKL-387 states the one-green-signal rule in step 3 item 5, step 5 item 1 and the step 9
# "All required checks are green" bullet. Those lines are part of the digest below: the baseline was
# re-baselined to the text that carries them, so the whole of steps 2 to 12 - the rule lines
# included - still has to match byte for byte, and their wording and placement are pinned a second
# time, per sentence, by `tests/test_one_green_signal.py`. Nothing here loads that module, so a
# change to its constants can never break collection of this one.


def test_handoff_blocks_appear_once_in_order() -> None:
    text = steps_two_to_twelve()
    positions = []
    for block in added_blocks():
        assert text.count(block) == 1, f"the SKL-282 block must appear exactly once, whole:\n{block}"
        positions.append(text.index(block))
    assert positions == sorted(positions)


def test_steps_two_to_twelve_outside_the_handoff_blocks_are_unchanged() -> None:
    text = steps_two_to_twelve()
    for block in added_blocks():
        text = text.replace(block, "", 1)
    assert text.count(f"\n{DEPLOYED_NOTE}\n") == 1, "step 12 must carry the `path: deployed` note line once"
    text = text.replace(f"\n{DEPLOYED_NOTE}\n", f"\n{DEPLOYED_NOTE_BEFORE_SKL_270}\n", 1)
    step_two = section(SKILL.read_text(encoding="utf-8"), "2. Plan slices")
    assert step_two.count(f"\n{WORKTREE_CLAUSE}\n") == 1, "step 2 must carry the SKL-70 worktree clause once"
    assert text.count(f"\n{WORKTREE_CLAUSE}\n") == 1, "the SKL-70 worktree clause appears nowhere else"
    text = text.replace(f"\n{WORKTREE_CLAUSE}\n", "\n", 1)
    assert step_two.count(f"\n{NO_RECUT_CLAUSE}\n") == 1, "step 2 must carry the SKL-70 no-recut clause once"
    assert text.count(f"\n{NO_RECUT_CLAUSE}\n") == 1, "the SKL-70 no-recut clause appears nowhere else"
    text = text.replace(f"\n{NO_RECUT_CLAUSE}\n", "\n", 1)
    assert text.count(VERIFIER_LINES) == 1, "the Verify stage must carry the SKL-346 verifier line once"
    text = text.replace(VERIFIER_LINES, "", 1)
    assert text.count(REGATE_LINE) == 1, "step 4 must carry the SKL-411 re-gate base line once"
    text = text.replace(REGATE_LINE, "", 1)
    assert text.count(f"\n{CALLER_SUPPLIED_GATE_LINE}\n") == 1, \
        "steps 2 to 12 must carry the SKL-499 caller-supplied report line once; its step 4 placement " \
        "is pinned by tests/test_coordinator_launches_seats.py"
    text = text.replace(f"\n{CALLER_SUPPLIED_GATE_LINE}\n", "", 1)
    assert section(SKILL.read_text(encoding="utf-8"), "6. Optional reviewers (never blocking)") \
        .count(STORY_TO_DONE_OPTIONAL_REVIEWERS_SENTENCE) == 1, \
        "step 6 must carry the SKL-516 optional-reviewers story-to-done override once"
    text = text.replace(STORY_TO_DONE_OPTIONAL_REVIEWERS_SENTENCE, "", 1)
    assert section(SKILL.read_text(encoding="utf-8"), "7. Review of record (required)") \
        .count(STORY_TO_DONE_CALLER_SUPPLIES_SENTENCE) == 1, \
        "step 7 must carry the SKL-516 caller-supplies sentence once"
    text = text.replace(STORY_TO_DONE_CALLER_SUPPLIES_SENTENCE, "", 1)
    assert section(SKILL.read_text(encoding="utf-8"), "7. Review of record (required)") \
        .count(STORY_TO_DONE_SHADOW_ADJUDICATORS_SENTENCE) == 1, \
        "step 7 must carry the SKL-516 shadow-adjudicators story-to-done override once"
    text = text.replace(STORY_TO_DONE_SHADOW_ADJUDICATORS_SENTENCE, "", 1)
    assert hashlib.sha256(text.encode()).hexdigest() == STEPS_TWO_TO_TWELVE_SHA256


# SKL-282: the lifecycle rules in `references/linear.md` (vendored from `shared/linear.md`) govern
# step 12, so they scope their deploy conditions for the `no-deployment` and `spike` handoff.
LINEAR_HANDOFF_PINS = {
    "linear-handoff": (
        "- On the `no-deployment` and `spike` paths that `engineering-workflow` selects in its step 1, nothing "
        "is deployed: the move to deployment review follows the handoff its step 12 defines, and every "
        "condition in this file on a deploy or a deployed environment reads as verification against the "
        "merged commit, or, for a spike with no tracked-file change, against the deliverables the step 12 note "
        "links."
    ),
    "linear-handoff-no-pr": (
        "  A spike with no tracked-file change has no PR, so for it every condition in this file on a merged PR "
        "reads as the deliverables the step 12 note links."
    ),
}
LINEAR_FILES = {
    "shared": ROOT / "shared" / "linear.md",
    "engineering-workflow": ROOT / "skills" / "engineering-workflow" / "references" / "linear.md",
}


@pytest.mark.parametrize("copy", list(LINEAR_FILES))
@pytest.mark.parametrize("key", list(LINEAR_HANDOFF_PINS))
def test_linear_lifecycle_scopes_deploy_conditions_to_the_deployed_path(key: str, copy: str) -> None:
    lines = section(LINEAR_FILES[copy].read_text(encoding="utf-8"), "Status lifecycle").splitlines()
    assert LINEAR_HANDOFF_PINS[key] in lines


# SKL-269: qa-verification applies the same path conditions as engineering-workflow step 1 and
# verifies the `no-deployment` and `spike` paths against a target other than a deployed environment.
# Each new sentence is pinned whole on its own line within its section, so a deleted or reworded
# sentence fails its own test id. No existing pin is replaced.
QA_SKILL = ROOT / "skills" / "qa-verification" / "SKILL.md"

QA_DESCRIPTION_PINS = {
    "qa-description": (
        "  Also verifies a spike, or a story whose profile has no deployed environment, against its merged "
        "commit or its deliverables."
    ),
}
QA_INTRO_PINS = {
    "qa-intro-deployed-path": (
        "The deployed story, live environment and deployed behavior above belong to the `deployed` path, one "
        'of the three paths "The run\'s path" below defines.'
    ),
    "qa-intro-other-paths": (
        "On the `no-deployment` and `spike` paths, QA verifies the AC and DoD against the path's target that "
        '"The environment under test" names, without a live environment.'
    ),
    "qa-intro-committed-artifacts": (
        "There, inspecting committed artifacts for acceptance is permitted, and it does not replace the "
        "code-review gates."
    ),
    "qa-intro-brief": (
        "A delegated QA agent's brief may also state the run's path, and on the `no-deployment` and `spike` "
        "paths it names that path's target in place of the environment."
    ),
}
# The path selection uses the wording of engineering-workflow step 1 (`PINS`), except the sentence
# that names what waits on the path (QA runs no verification until then) and the sentence that
# falls back to the step 12 note's `path:` line when no brief states a path.
# The shared values are taken from `PINS` on purpose, since the two skills select the path the same
# way: a change to one of those engineering-workflow sentences must be made in qa-verification in the
# same change.
# SKL-270 replaced SKL-269's prose ask cases and selection conditions here with the same script call
# as engineering-workflow (see the comment above `PINS`); `tests/test_select_path.py` covers the
# cases, so `test_qa_ask_cases_and_selection_use_the_engineering_workflow_wording` was removed.
QA_PATH_PINS = {
    "qa-path-section": "## The run's path",
    "qa-three-paths": PINS["three-paths"],
    "qa-select-before-verification": "Select the path before any verification runs.",
    "qa-run-script": PINS["run-script"],
    "qa-labels": PINS["labels"],
    "qa-quoting": PINS["quoting"],
    "qa-brief-recorded-path": PINS["brief-recorded-path"],
    "qa-note-recorded-path": (
        "Without that brief line, add `--recorded-path` with the value of the latest `engineering-workflow` "
        "step 12 note line whose whole text is exactly `path: spike`, `path: no-deployment` or "
        "`path: deployed`, when one exists, and add nothing otherwise."
    ),
    "qa-script-output": PINS["script-output"],
    "qa-ask-handling": PINS["ask-handling"],
    "qa-no-inference": PINS["no-inference"],
    "qa-path-governs-run": PINS["path-governs-run"],
}
QA_ENV_PINS = {
    "qa-env-other-paths": (
        "On the `no-deployment` and `spike` paths, QA chooses no environment and confirms no deployed build: "
        "every bullet above except the QA credentials bullet applies to the `deployed` path only, and QA "
        "verifies against the path's target instead:"
    ),
    "qa-env-target-no-deployment": (
        "- `no-deployment`: the target is the merged commit the `engineering-workflow` step 12 note names, "
        "confirmed on `profile.git.integration_branch` (after a fetch of `origin`, `git merge-base "
        "--is-ancestor <merged commit> origin/<profile.git.integration_branch>` exits 0); if it is not there, "
        "stop: the story is not yet testable, and it stays in `profile.tracker.states.in_deployment_review`."
    ),
    "qa-env-target-spike": (
        "- `spike`: the target is each deliverable the `engineering-workflow` step 12 note links, read at its "
        "commit on `profile.git.integration_branch` when it has one."
    ),
    "qa-env-record-no-deployment": "On `no-deployment`, record the merged commit SHA.",
    "qa-env-record-spike": (
        "On `spike`, record each deliverable's link and its commit SHA when one exists, or record that the "
        "deliverable has no commit."
    ),
    "qa-env-no-environment": (
        "Neither path requires or records an environment or a deployed build SHA; where a later step records "
        "the build SHA, the environment or the fixtures (the step 4 evidence comment, the step 5 evidence "
        "`README.md` and the completion summary), record the path and the target records above instead."
    ),
    "qa-env-dependency-rule": (
        "On both paths, every later condition on a deploy, a deployed build or the environment under test "
        "reads as the path's target, so step 1's dependency status rule verifies an item directly only when "
        "its dependency is in `profile.tracker.states.in_deployment_review` or `profile.tracker.states.done` "
        "and its change is contained in the target, and flags it blocked otherwise."
    ),
    "qa-env-containment": (
        "A dependency's change is contained in the target when its merged commit is an ancestor of the target "
        "commit (`git merge-base --is-ancestor <dependency merged commit> <target commit>` exits 0); when the "
        "target or the dependency has no commit, such as a spike deliverable, the change is contained only "
        "when the target links the dependency's merged commit or, for a dependency with no commit, each "
        "deliverable the dependency's `engineering-workflow` step 12 note links."
    ),
    "qa-env-no-lanes": (
        "On both paths, steps 2 and 3 apply to the `deployed` path only, except step 3's rule on mutating "
        "confirms (its item 3), which applies on every path: QA verifies each AC and DoD item by "
        "inspecting the target (the committed artifacts, or a deliverable linked as a comment or an "
        "attachment), and the item's evidence is the commands QA ran with their output, or the deliverable it "
        "read; no screenshot is required."
    ),
    "qa-env-dod-not-needed": (
        'On both paths, rule the DoD line "Verified in a deployed environment (if needed)" not needed with the '
        "verdict correct by design, giving the path as the reason, count it as met for step 6 and tick that box."
    ),
}
QA_PINS = {**QA_DESCRIPTION_PINS, **QA_INTRO_PINS, **QA_PATH_PINS, **QA_ENV_PINS}
# The pin inventory, listed apart from the pins so a pinned sentence cannot be dropped together with
# its pin and its block entry while the suite stays green.
QA_PIN_KEYS = (
    "qa-description",
    "qa-intro-deployed-path",
    "qa-intro-other-paths",
    "qa-intro-committed-artifacts",
    "qa-intro-brief",
    "qa-path-section",
    "qa-three-paths",
    "qa-select-before-verification",
    "qa-run-script",
    "qa-labels",
    "qa-quoting",
    "qa-brief-recorded-path",
    "qa-note-recorded-path",
    "qa-script-output",
    "qa-ask-handling",
    "qa-no-inference",
    "qa-path-governs-run",
    "qa-env-other-paths",
    "qa-env-target-no-deployment",
    "qa-env-target-spike",
    "qa-env-record-no-deployment",
    "qa-env-record-spike",
    "qa-env-no-environment",
    "qa-env-dependency-rule",
    "qa-env-containment",
    "qa-env-no-lanes",
    "qa-env-dod-not-needed",
)


def test_qa_pin_inventory_is_complete() -> None:
    assert tuple(QA_PINS) == QA_PIN_KEYS


def text_between(text: str, start: str, end: str) -> str:
    """The text from ``start`` up to ``end``, failing with the missing marker named."""
    assert start in text, f"missing marker: {start!r}"
    begin = text.index(start)
    assert end in text[begin:], f"missing marker after {start!r}: {end!r}"
    return text[begin : text.index(end, begin)]


def qa_description_lines() -> list[str]:
    return text_between(QA_SKILL.read_text(encoding="utf-8"), "\ndescription: >-\n", "\nlicense: ").splitlines()


def qa_intro_lines() -> list[str]:
    return text_between(QA_SKILL.read_text(encoding="utf-8"), "\n# QA verification\n", "\n## Read first\n").splitlines()


def qa_path_lines() -> list[str]:
    text = QA_SKILL.read_text(encoding="utf-8")
    return [QA_PATH_PINS["qa-path-section"], *section(text, "The run's path").splitlines()]


def qa_env_lines() -> list[str]:
    return section(QA_SKILL.read_text(encoding="utf-8"), "The environment under test").splitlines()


QA_SECTION_LINES = {
    **dict.fromkeys(QA_DESCRIPTION_PINS, qa_description_lines),
    **dict.fromkeys(QA_INTRO_PINS, qa_intro_lines),
    **dict.fromkeys(QA_PATH_PINS, qa_path_lines),
    **dict.fromkeys(QA_ENV_PINS, qa_env_lines),
}


@pytest.mark.parametrize("key", list(QA_PINS), ids=list(QA_PINS))
def test_qa_pins_sentence_in_its_section(key: str) -> None:
    assert QA_PINS[key] in QA_SECTION_LINES[key](), f"qa-verification must read the pinned sentence: {key}"


# The path section is closed on purpose: a sentence added to it must be added to `QA_PATH_PINS` too,
# so every rule that decides the path is pinned.
def test_qa_path_section_holds_only_the_pinned_sentences_in_order() -> None:
    assert [line for line in qa_path_lines() if line.strip()] == list(QA_PATH_PINS.values())


def test_qa_path_section_comes_before_the_environment_section() -> None:
    text = QA_SKILL.read_text(encoding="utf-8")
    assert "\n## The environment under test\n" in text_between(
        text, "\n## The run's path\n", "\n## 1. Read the story and enumerate what to verify\n"
    )


def test_qa_targets_are_exactly_the_two_paths() -> None:
    assert block_after(qa_env_lines(), QA_ENV_PINS["qa-env-other-paths"]) == [
        QA_ENV_PINS["qa-env-target-no-deployment"],
        QA_ENV_PINS["qa-env-target-spike"],
    ]


def qa_added_blocks() -> list[str]:
    """The exact text SKL-269 inserts into qa-verification, built from the pins in order."""
    description = f"{QA_DESCRIPTION_PINS['qa-description']}\n"
    intro = "".join(f"{line}\n" for line in QA_INTRO_PINS.values())
    p = QA_PATH_PINS
    path = f"{p['qa-path-section']}\n\n" + "".join(f"{p[key]}\n" for key in list(p)[1:]) + "\n"
    e = QA_ENV_PINS
    env = (
        f"\n{e['qa-env-other-paths']}\n\n{e['qa-env-target-no-deployment']}\n{e['qa-env-target-spike']}\n\n"
        f"{e['qa-env-record-no-deployment']}\n{e['qa-env-record-spike']}\n{e['qa-env-no-environment']}\n"
        f"{e['qa-env-dependency-rule']}\n{e['qa-env-containment']}\n{e['qa-env-no-lanes']}\n{e['qa-env-dod-not-needed']}\n"
    )
    return [description, intro, path, env]


def test_qa_added_blocks_appear_once_in_order() -> None:
    text = QA_SKILL.read_text(encoding="utf-8")
    positions = []
    for block in qa_added_blocks():
        assert text.count(block) == 1, f"the SKL-269 block must appear exactly once, whole:\n{block}"
        positions.append(text.index(block))
    assert positions == sorted(positions)


# The `deployed` text is unchanged: with the four SKL-269 blocks cut out, qa-verification's
# SKILL.md hashes to QA_BASE_SHA256, which was first the file at the base commit f9b6659 and is
# since the file as each re-baselining story below left it, with these blocks cut out.
# A later story that changes qa-verification's SKILL.md outside these blocks re-baselines this hash
# to the sha256 of the file at its own base with these blocks cut out, and says so in its PR.
# SKL-270 re-baselined it for its one change outside the blocks: the `compatibility:` line now names
# python3 and PyYAML>=6, which `scripts/select-path.py` needs (the path block is rebuilt from the new
# pins and cut out as before).
# SKL-284 re-baselined it for its one change outside the blocks: the QA evidence comment's first line is
# exactly `## QA evidence` (section 4, item 5), which story-to-done's qa-round-cap.py counts rounds by.
# SKL-182 re-baselined it for its changes outside the blocks: the "Await the gate" bullet in section 5,
# the incomplete line in the completion summary and the todo-tracking index line; tests/test_qa_await_gate.py
# pins the first two, and the index line is pinned only by this hash.
# The severity gate re-baselined it for the two section 5 lines on acting on the adjudication, which
# tests/test_qa_await_gate.py and tests/test_merge_guard.py pin.
# SKL-516 re-baselined it for its change outside the blocks: the "Await the gate" bullet carries
# the story-to-done caller-supplies statement and scopes the role's own launch mechanics (lines
# 148-152) to outside story-to-done; tests/test_qa_await_gate.py pins the bullet whole.
QA_BASE_SHA256 = "d9a92c144b703285c6caf9c97e71eaea05fa714c2f23cd17d2df9609d8e180c6"


def test_qa_text_outside_the_added_blocks_is_unchanged() -> None:
    text = QA_SKILL.read_text(encoding="utf-8")
    for block in qa_added_blocks():
        text = text.replace(block, "", 1)
    assert hashlib.sha256(text.encode()).hexdigest() == QA_BASE_SHA256
