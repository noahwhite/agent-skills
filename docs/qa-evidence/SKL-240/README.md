# SKL-240 QA evidence, round 1, 2026-12-10

Path: `no-deployment`.
The repository deploys nothing, so there is no environment, deployed build or fixture account.
The target is the merged commit `39525a5d92d1a3eccbc3eb6f2b2848862388ab0d`, the squash merge of [PR #434](https://github.com/noahwhite/agent-skills/pull/434).
After a fetch, `git merge-base --is-ancestor` of that commit against `origin/main` exits 0.
Verification ran in a throwaway detached worktree at that commit.
The fixture is a synthetic metrics record built for this run: complete launches, a resumed role as its own row, two overlapping launches that finish in reverse order, a launch with no end record, a launch with no start record, a leap-day launch with sub-second stamps, and an invocation window wider than every launch window.
The sanitized raw output behind every row is attached to the story as "SKL-240 QA round 1 raw output" (probe, script comparison and guards), "SKL-240 QA round 1 raw output supplement" (file excerpts, the added test names, the changed files and the main CI run), "SKL-240 QA round 1 raw output supplement 2" (the full skill-text diff, whose `shared/metrics.md` hunks leave the Run totals and QA round duration text untouched, the nine-column header pins and the names of the record-shape runtime tests), and "SKL-240 QA round 1 raw output supplement 3" (the full bodies of those seven tests, including the no-start test's `not recorded` and `End` assertions, and the diff hunk that added them).

Outcome: eight criteria and four Definition of Done items are verified, and one Definition of Done item is correct by design.
Skill text agreement and DoD all acceptance criteria met are `pending owner ruling`, so the story stays In Deployment Review.

| Item | Verdict | Evidence |
|---|---|---|
| Skill text agreement | Pending owner ruling | The five named places agree with the field order and timestamp form and say when `Start` and `End` are taken. The `start` and `end` record forms and the command recipes in `metrics-protocol.md` are unchanged. Its edit also adds new end-form refusal and correction rules for invalid timestamps and duplicate ends, which go beyond stating which instants the cells show. See the ruling below. |
| Rendering and missing values | Verified | `metrics-summary.sh` prints the nine-column header. The no-end row renders its `Start`, `not recorded` and `lost`. The no-start row renders `not recorded`, its `End`, `lost`, and its figures, and its Runtime, Model and Effort cells match the pre-change script's output for the same record. |
| Vendoring | Verified | `vendor_shared.py --check` exits 0, and each of the three copies is the generated header plus the exact source. |
| Resumed and overlapping launches | Verified | The resumed role row and the two overlapping rows each show their own instants. |
| Duration and Run totals | Verified | Elapsed is computed from `invocation_start` to the end form's `invocation_end` only. A launch row from 2024 outside the window does not move it, and the Run totals and QA round duration text are unchanged. |
| Independence | Verified | `shared/metrics.md` Independence states the rule for `Start` and `End`, and `tests/test_metrics.py` pins it. No brief template in the three skills changed or mentions the timestamps, and no test greps free prose for the bare words. |
| Capture and derivation | Verified | Every rendered cell, including the self-stamped `end` row at `1796927850`, matches GNU `date -u` for the truncated epoch second. `.999999999` stays in its second, and the fixture rows' Durations are unchanged from the pre-change script. |
| Tests and guards | Verified | The three test files carry the new header pins and runtime tests for all six record shapes plus a vendored-copy drift test. Locally at the merged commit, ruff, pytest (4475 passed), skills-ref validate, `vendor_shared.py --check` and the opencode smoke pass, and the leak scan passes on public patterns only. The `ci` push run on `main` at `39525a5`, which runs the leak scan with `--require-private`, concluded success. |
| Field definition | Verified | `shared/metrics.md` items 1 to 9 give the order and the whole-second RFC 3339 form, and state that epoch seconds stay on disk and are truncated when rendered. |
| DoD all acceptance criteria met | Pending owner ruling | Waits on Skill text agreement. |
| DoD unit/integration tests written and passing | Verified | The Tests and guards row. |
| DoD independently reviewed | Verified | The review of record on PR #434 covers round 1 at `c4b810b` and a delta round at `bccf530`, which is the merged head. Gemini 4 Neon High was the reviewer and Opus 5.5 the adjudicator, the seats of the owner's home profile, which governs this repository's stories, and the verdict was clean. |
| DoD docs updated | Verified | `shared/metrics.md`, `shared/README.md`, `metrics-protocol.md`, the three Metrics sections and the three vendored copies are in the merged commit. |
| DoD verified in a deployed environment (if needed) | Correct by design | Not needed on the `no-deployment` path. |
| DoD no critical bugs/regressions | Verified | The suite and guards are green. For the same record, the pre-change and post-change scripts give identical fixture-row Duration, Runtime, Model, Effort, Tokens and Tool calls, and identical Tokens and Tool calls totals. The `end` row and Elapsed differ only because each run stamps its own `end` from the clock. |

## Pending owner ruling: Skill text agreement

Quoted text: "The edit to `metrics-protocol.md` only states which recorded instants the `Start` and `End` cells show; its `start` and `end` record forms and command recipes are unchanged, and SKL-209 owns the recipes."
Evidence: the merged edit to `skills/story-to-done/references/metrics-protocol.md` adds `start, end` to the Timed launches field list and one sentence on what the cells show.
It also extends the end-form sentence with timestamp refusals and adds two sentences.
The first new sentence makes a row label that ends twice, or a missing, invalid or out-of-range timestamp, a stop with no correction.
The second covers rerunning on a refused end-form capture.
These rules answer round-1 finding 3 of the PR #434 review of record ("`metrics-protocol.md` lacks a correction and stop rule for the stamp-missing, stamp-invalid, stamp-out-of-range and label-ends-twice rejections"), ruled valid, Medium and blocking, and fixed in `3abc0d9`.
Reading A: "only" limits the whole edit to stating what the cells show, so the added refusal and correction rules break it (not met).
Reading B: "only" marks the boundary with SKL-209, spelled out after the semicolon: record forms and command recipes unchanged, and both are unchanged (met).
Owner: the product owner.
