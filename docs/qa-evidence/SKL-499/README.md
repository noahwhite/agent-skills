# SKL-499 QA evidence, round 1, 2026-12-12

Path: `no-deployment`.
The repository deploys nothing, so there is no environment, deployed build or fixture account.
The target is the merged commit `d2eee02824f1ec06dd51185b5dc2ceb3cf292bea`, the squash merge of [PR #439](https://github.com/noahwhite/agent-skills/pull/439).
After a fetch, `git merge-base --is-ancestor` of that commit against `origin/main` exits 0.
Verification ran in a throwaway detached worktree at that commit.
The sanitized raw output behind every row is attached to the story as "SKL-499 QA round 1 raw output".

Outcome: all five acceptance criteria and five Definition of Done items are verified, and one Definition of Done item is correct by design.

| Item | Verdict | Evidence |
|---|---|---|
| AC1 top-level coordinator | Verified | `skills/story-to-done/SKILL.md:92`, in `## Coordination`: "In a top-level run, the session that loaded this skill is the coordinator: it coordinates the workflow by launching each workflow seat on that seat's resolved runtime, and moves the workflow between the roles." |
| AC2 gate phases and arbiter on own seats | Verified | `skills/story-to-done/SKILL.md:96`: "The coordinator launches each pre-PR gate phase and the arbiter, each on its own seat". The step 2 gate-ready handler (`SKILL.md:266`) launches each phase and the arbiter on its `profile.review.pre_pr` seat. |
| AC3 no launched role coordinates | Verified | `skills/story-to-done/SKILL.md:102`: "No role the coordinator launches acts as coordinator: each role does only its own work under the brief this skill gives it." |
| AC4 test fails on a seat-launching brief | Verified | `tests/test_coordinator_launches_seats.py` passes at the target (101 passed). Adding "Launch the arbiter on every head before you open the PR." to `assets/brief-engineer.md` fails it (1 failed, naming that line). Adding "If an item fails, coordinate the senior engineer seat for the fix round." to `assets/brief-qa.md` fails it (1 failed, naming that line). With both files restored, it passes again (101 passed). |
| AC5 engineer brief runs no gate phase and no arbiter | Verified | `assets/brief-engineer.md:13` and the step 2 brief list at `SKILL.md:245`: "You run no pre-PR gate phase and no arbiter: the coordinator launches each pre-PR gate phase and the arbiter on its own seat." |
| DoD all acceptance criteria met | Verified | The five rows above. |
| DoD unit/integration tests written and passing | Verified | PR #439 adds `tests/test_coordinator_launches_seats.py` and updates five test modules. The `ci` push run on `main` at `d2eee02` ([48906071147](https://github.com/noahwhite/agent-skills/actions/runs/48906071147)) concluded success, with Lint, Repository tests, Leak scan and skills-ref validate each passing. Its Repository tests step reports "4619 passed in 963.46s". PR #439 changes files under `tests/`, so the DoD asks for both signals: the local `uv run --locked pytest -q -p no:cacheprovider` at `d2eee02` reports "4580 passed in 1050.22s", with no failure or skip. At `d2eee02`, `tests/test_story_to_done.py:1663` selects each distinct awk binary on `PATH` for 39 test cases. The local run found only `mawk`. The [CI runner image](https://github.com/actions/runner-images/releases/tag/ubuntu24%2F20261129.29) also had `gawk`, so running the same cases once per binary accounts for all 39 extra passes in CI. |
| DoD independently reviewed | Verified | Five review-of-record rounds on PR #439. The last is at `0a0860a63a7cae5d86004dfcb312da7e73e6bcee`, the PR head that was merged, and its `commit_id` matches. Gemini 4 Neon High was the reviewer and DeepSeek V4.1 Flash the adjudicator. |
| DoD docs updated | Verified | `skills/story-to-done/SKILL.md`, its brief assets, `references/metrics-protocol.md` and `skills/engineering-workflow/SKILL.md:122` (the caller-supplied gate report) are in the merged commit. |
| DoD verified in a deployed environment (if needed) | Correct by design | Not needed on the `no-deployment` path. |
| DoD no critical bugs/regressions | Verified | The suite and guards are green. The review of record recorded five below-gate findings (Medium and Low) in story comments for the owner to file; none is Critical or High. |

## Re-verification after the reopen, 2026-12-12

The owner reopened SKL-499 for the no-entry ledger read-back defect at `skills/story-to-done/SKILL.md:275` and amended AC4 on 2026-12-12.
Under the owner's standing rule for a round after an AC amendment, this round verifies only the amended AC4 and the delta since round 1, from existing evidence and CI.
The target is the merged commit `53034f985e15e596e6937e5c47e033fb385697a4`, the squash merge of [PR #441](https://github.com/noahwhite/agent-skills/pull/441), an ancestor of `origin/main`.
Its tree equals the tree of the reviewed head `a77dd6fb0df5f04c71eebc526ea1f7c095ab8f11`.
The raw output is attached to the story as "SKL-499 QA re-verification raw output".

| Item | Verdict | Evidence |
|---|---|---|
| AC4 (amended): no test required; the statements of AC1 to AC3 and AC5 stand | Verified | The seat-launch scanner is gone from `tests/test_coordinator_launches_seats.py`, and no scanner symbol remains under `tests/` or `skills/`. The AC1, AC2, AC3 and AC5 statements are unchanged at `SKILL.md:92`, `:96`, `:102`, `:245` and `assets/brief-engineer.md:13`, and their statement tests pass. |
| Delta: the reopened ledger defect | Verified | `SKILL.md:275` now lets a delta-covered head follow a PR that "opened on the restored head described above with its verifier entry and all verified findings from the dropped commits filed". `tests/test_merge_guard.py:490` pins it verbatim through `LEDGER_READ_BACK` (lines 466-485), and removing that sentence fails the pin (1 failed at `:490`). |
| DoD all acceptance criteria met | Verified | The round 1 rows for AC1 to AC3 and AC5, and the amended AC4 row above. |
| DoD docs updated | Verified | `skills/story-to-done/SKILL.md:275` is the revised skill text. |
| DoD unit/integration tests written and passing | Verified | The `ci` pull-request run on the reviewed head ([49034129822](https://github.com/noahwhite/agent-skills/actions/runs/49034129822)) concluded success with "4560 passed in 946.97s". A local full run at the target reports "4521 passed in 1122.63s". |
| DoD independently reviewed | Verified | PR #441 review of record at `a77dd6fb0df5f04c71eebc526ea1f7c095ab8f11`, the merged PR head, with a matching `commit_id` and no findings. |
| DoD verified in a deployed environment (if needed) | Correct by design | Not needed on the `no-deployment` path. |
| DoD no critical bugs/regressions | Verified | The focused modules (470 passed) and the full suite are green, and the review of record has no findings. |
