# SKL-504 QA evidence, round 1, 2026-12-12

Path: `no-deployment`.
The repository deploys nothing, so there is no environment, deployed build or fixture account.
The target is the merged commit `53034f985e15e596e6937e5c47e033fb385697a4`, the squash merge of [PR #441](https://github.com/noahwhite/agent-skills/pull/441).
After a fetch, `git merge-base --is-ancestor` of that commit against `origin/main` exits 0.
Its tree equals the tree of the reviewed head `a77dd6fb0df5f04c71eebc526ea1f7c095ab8f11`.
Verification ran in throwaway detached worktrees at the target.
The sanitized raw output behind every row is attached to the story as "SKL-504 QA round 1 raw output".

Outcome: two acceptance criteria and four Definition of Done items are verified, one Definition of Done item is correct by design, and AC3 with the Definition of Done item that depends on it is pending an owner ruling.

| Item | Verdict | Evidence |
|---|---|---|
| AC1 no no-entry fact for the unreachable dropped-fixer case | Verified | `skills/story-to-done/SKILL.md:275` now allows a no-entry merged head in "only two cases", the delta-covered head and the loop that converged at its review stage. The third fact ("or a loop you ran converged and the coordinator then dropped the fixer commit ...") is gone. The rule instead states that the restored head already carries the `escalation-verification` entry from the pass before the fix. |
| AC2 the senior engineer is named as the filer | Verified | The sentence that replaces fact 3 reads "the senior engineer files every verified finding the dropped commits carried", and the findings clause reads "unless the senior engineer filed every verified finding from that pass". No sentence at `SKILL.md:275` gives the coordinator a filing act. Fact 3 no longer exists as a numbered fact, so this row reads AC2 as applying to the sentence that replaced it; AC1 requires that removal. |
| AC3 first clause: the verbatim pin matches the revised text | Verified | `tests/test_merge_guard.py:486-505` asserts `LEDGER_READ_BACK` in the step 2 body and passes (37 passed). Removing the restored-head sentence fails it (1 failed at `:490`). Removing the senior-engineer filing sentence also fails it (1 failed at `:490`). Restored, it passes. |
| AC3 second clause: "a coordinator reading fact 1 stops only on a head it ran a gate on" | Pending owner ruling | Reading A, the source finding's false-abort case: a delta head after a PR opened on a restored head must not stop. The revised first case continues there ("or that the PR opened on the restored head described above with its verifier entry and all verified findings from the dropped commits filed"), so the clause is met. Reading B, literal: every stop the read-back makes falls on a head the coordinator ran a gate on. The revised text still stops "any other no-entry merged head", which by definition is a head it ran no gate round or verifier pass on, so the clause fails. Owner: the product owner. |
| DoD all acceptance criteria met | Pending owner ruling | Depends on the AC3 ruling. |
| DoD unit/integration tests written and passing | Verified | PR #441 updates the pin and changes files under `tests/`, so both signals are recorded. The `ci` pull-request run on the reviewed head ([49034129822](https://github.com/noahwhite/agent-skills/actions/runs/49034129822)) concluded success, and its Repository tests step reports "4560 passed in 946.97s". A local full run at the target reports "4521 passed in 1122.63s". |
| DoD independently reviewed | Verified | PR #441 review of record at `a77dd6fb0df5f04c71eebc526ea1f7c095ab8f11`, the merged PR head, with a matching `commit_id` and no findings. Gemini 4 Neon High was the reviewer and DeepSeek V4.1 Flash the adjudicator. |
| DoD docs updated | Verified | `skills/story-to-done/SKILL.md:275` is the revised skill text. |
| DoD verified in a deployed environment (if needed) | Correct by design | Not needed on the `no-deployment` path. |
| DoD no critical bugs/regressions | Verified | The focused modules (470 passed) and the full suite are green, and the review of record has no findings. |

## Round 2, after the AC3 amendment, 2026-12-13

On 2026-12-13 the owner amended AC3's second clause to "a delta-reviewed head after a restored head does not stop the loop", replacing "a coordinator reading fact 1 stops only on a head it ran a gate on".
Under the owner's standing rule for a round after an AC amendment, this round verifies only the amended AC3 and the delta since round 1, from existing evidence and CI.
The target is unchanged: the merged commit `53034f985e15e596e6937e5c47e033fb385697a4`, an ancestor of `origin/main`, whose tree equals the tree of the reviewed head `a77dd6fb0df5f04c71eebc526ea1f7c095ab8f11`.
Since round 1, `main` gained only `c9d77ba`, which changes files under `docs/qa-evidence/` alone, so the round 1 rows for AC1, AC2 and the other Definition of Done items stand.
The raw output is attached to the story as "SKL-504 QA round 2 raw output".

Outcome: AC3 and the Definition of Done item that depends on it are verified, and no item is pending.

| Item | Verdict | Evidence |
|---|---|---|
| AC3 first clause: the verbatim pin matches the revised text | Verified | `LEDGER_READ_BACK` (`tests/test_merge_guard.py:466-485`) appears verbatim in `skills/story-to-done/SKILL.md:275` at the target, and the round 1 mutations fail its assert at `:490`. The `ci` pull-request run on the reviewed head ([49034129822](https://github.com/noahwhite/agent-skills/actions/runs/49034129822)) concluded success. |
| AC3 second clause (amended): a delta-reviewed head after a restored head does not stop the loop | Verified | The first no-entry case at `SKILL.md:275`, "the review of record covered this head by delta alone after the PR opened", holds when "the PR opened on the restored head described above with its verifier entry and all verified findings from the dropped commits filed". The sentence after the second case, "Record which case applies and continue", applies to both cases. `LEDGER_READ_BACK`, asserted at `tests/test_merge_guard.py:490`, pins the whole passage, and `:499` also pins its prefix "the PR opened on the restored head described above with its verifier entry". |
| DoD all acceptance criteria met | Verified | The round 1 rows for AC1 and AC2, and the AC3 rows above. |
