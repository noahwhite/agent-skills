# SKL-501 QA evidence, round 1, 2026-12-12

Path: `no-deployment`.
The repository deploys nothing, so there is no environment, deployed build or fixture account.
The target is the merged commit `53034f985e15e596e6937e5c47e033fb385697a4`, the squash merge of [PR #441](https://github.com/noahwhite/agent-skills/pull/441).
After a fetch, `git merge-base --is-ancestor` of that commit against `origin/main` exits 0.
Its tree equals the tree of the reviewed head `a77dd6fb0df5f04c71eebc526ea1f7c095ab8f11`.
Verification ran in throwaway detached worktrees at the target and at the pre-fix commit `d2eee02824f1ec06dd51185b5dc2ceb3cf292bea`.
The sanitized raw output behind every row is attached to the story as "SKL-501 QA round 1 raw output".

Outcome: both acceptance criteria and five Definition of Done items are verified, and one Definition of Done item is correct by design.

| Item | Verdict | Evidence |
|---|---|---|
| AC1 `section()` returns the text after an unclosed fenced `<!--` unchanged | Verified | A probe loads `section()` from `tests/test_coordinator_launches_seats.py` at the target. For a backtick fence and a tilde fence holding an unclosed `<!--`, and for one followed by a later real comment, the text after the fence comes back unchanged. The same probe against the pre-fix `section()` at `d2eee02` returns only the fence line in all three cases. |
| AC2 (amended 2026-12-12) a brief instruction after such a fence is still returned | Verified | The same probe returns "- Launch the arbiter on every head." after the fence at the target and loses it at `d2eee02`. The regression test `test_a_fenced_comment_opener_does_not_hide_the_following_brief` (`tests/test_coordinator_launches_seats.py:486`) passes. The seat-launch scanner is gone: no `shipped_briefs`, `BAD_BRIEFS` or `_launch_body` remains under `tests/` or `skills/`. |
| DoD all acceptance criteria met | Verified | The two rows above. |
| DoD unit/integration tests written and passing | Verified | PR #441 adds the regression cases and changes files under `tests/`, so both signals are recorded. The `ci` pull-request run on the reviewed head ([49034129822](https://github.com/noahwhite/agent-skills/actions/runs/49034129822)) concluded success, and its Repository tests step reports "4560 passed in 946.97s". A local full run at the target reports "4521 passed in 1122.63s". |
| DoD independently reviewed | Verified | PR #441 review of record at `a77dd6fb0df5f04c71eebc526ea1f7c095ab8f11`, the merged PR head, with a matching `commit_id` and no findings. Gemini 4 Neon High was the reviewer and DeepSeek V4.1 Flash the adjudicator. |
| DoD docs updated | Verified | The change is confined to a test helper, and its docstrings describe the new fence and comment handling. |
| DoD verified in a deployed environment (if needed) | Correct by design | Not needed on the `no-deployment` path. |
| DoD no critical bugs/regressions | Verified | The focused modules (470 passed) and the full suite are green, and the review of record has no findings. |
