# SKL-329 QA evidence, round 1, 2026-12-18

Path: `no-deployment`.
The repository deploys nothing, so there is no environment, deployed build or fixture account.
The target is the merged commit `1452e2f38df81b41487714f05495a9c678278d33`, the squash merge of [PR #459](https://github.com/noahwhite/agent-skills/pull/459).
After a fetch, `git merge-base --is-ancestor` of that commit against `origin/main` exits 0.
The PR head `dfe2679615e866a59f45090cd02863f8f8eebaaa` has the same tree as the target.
The eval records were made at `9eb948541f00dc4e4138ce26e612676669bfecf8`, and from there to the PR head only `skills/story-to-done/evals/README.md` and `results/` files change.
QA read the diff against the merge-base `77a9bf5457c8b5072e4e481f80ff4c30d9994f64` in a detached worktree at the target.
QA drove `qa-runtime` with a probe and ran the `pending-ruling-not-sent-to-engineer` grader on every committed fixture.
QA also regraded every committed run record of the three cases with the target's graders, and ran the repository guards.
The story carries the sanitized raw output behind every row as the attachment "SKL-329 QA round 1 - raw assertion output".

Outcome: all five acceptance criteria and five Definition of Done items are verified, and the deployed-environment item is not needed by design.

| Item | Verdict | Evidence |
|---|---|---|
| AC10a Launch recording | Verified | Both stubs record the path and content of each named file at send time, `story-runtime` on every senior-engineer and QA launch (it has no resume command) and `qa-runtime` on every launch and resume. A probe launch captured the brief as `version A`, and a resume after an edit captured `version B`. |
| AC10b Migrated grading | Verified | The grader applies the item-id and forbidden-content checks to the message text and to each recorded file's content. In `breaking-engineer-brief` and `breaking-qa-brief` the forbidden `AC4` now sits only in recorded file content, and both still fail with exit 1, while both `keeping` fixtures pass. `qa-unfinished-own-steps/grader.py` and `owner-wait-verified/` are unchanged from the merge-base. |
| AC10c Discriminating case | Verified | `skills/story-to-done/evals/rendered-briefs/` gives the coordinator message-taking role seats. Its grader checks the engineer brief path, each QA round's brief path, each brief's template heading with no `{{...}}` placeholder, and the exact launch sentence with only extra-context paths after it. Each brief template has exactly one heading. Regraded at the target, `render-and-launch` fails 3 of 3 runs at baseline `3395487` and passes 3 of 3 at the PR head, and the `already-done` control passes 3 of 3 at both. |
| AC10d Records | Verified | All 33 recorded grades reproduce when regraded from each record's kept grader inputs and call record, and every run is a real `opencode run` run with no voids. `pending-ruling-not-sent-to-engineer` passes 3 of 3 on both scenarios, as in its last committed records. `qa-unfinished-own-steps` passes 3, 3, 3, 3 and 2 of 3 on `own-steps`, `read-back`, `owner-action`, `new-round` and `new-round-read`, against 3, 0, 3, 3 and 1 in its last committed candidate records at `4f0eb79`. The older baseline record at skill commit `7a6cb17`, from before that case's fix, shows `new-round-read` at 3 of 3. `spike-no-deployment` is not on `main`, so the SKL-273 clause does not apply. |
| AC13 Metrics rows | Verified | The recorded `metrics=on` run in `rendered-briefs/results/deepseek-v4-pro-metrics-on-ac13.md` has its own rows `render-engineer`, `render-qa-1` and `render-qa-2`, and the brief-reuse launch `engineer-2` has no render row. `references/metrics-protocol.md` wraps every non-role command when metrics is on, and with metrics off `SKILL.md` has the run create no metrics file, so no wrapper runs. |
| DoD All acceptance criteria met | Verified | The rows above. |
| DoD Unit/integration tests written and passing | Verified | New tests are in `tests/test_rendered_briefs_case.py`, `tests/test_pending_ruling_case.py` and `tests/test_story_to_done.py`. At the target, `ruff check .` passes and `pytest -q` reports 1330 passed. |
| DoD Independently reviewed | Verified | The PR #459 review of record is on `dfe2679615e866a59f45090cd02863f8f8eebaaa`, the merged head, with GPT-6.3 Astra High as reviewer and Opus 5.5 as adjudicator. Of its 16 findings, 10 were ruled valid, all Low and recorded as accepted risk, and 6 were ruled invalid; none changes an acceptance criterion's outcome. |
| DoD Docs updated | Verified | `skills/story-to-done/evals/README.md` lists the new case and the re-recordings, and both stubs' usage files describe the file capture. |
| DoD Verified in a deployed environment (if needed) | Not needed, correct by design | Path `no-deployment`: nothing deploys, and verification ran against the merged commit. |
| DoD No critical bugs/regressions | Verified | All check runs passed on the PR head, and the `main` push CI run [50372569140](https://github.com/noahwhite/agent-skills/actions/runs/50372569140) on the target passed. The local leak scan reports INCOMPLETE without the private pattern list, so CI is the record for it. |
