# SKL-328 QA evidence, round 1, 2026-12-18

Path: `no-deployment`.
The repository deploys nothing, so there is no environment, deployed build or fixture account.
The target is the merged commit `8c35aa9aaca72bfa8dff5dd70f2aead335977de4`, the squash merge of [PR #456](https://github.com/noahwhite/agent-skills/pull/456).
After a fetch, `git merge-base --is-ancestor` of that commit against `origin/main` exits 0.
The PR head `16640cd45a9c6a667d765e4d43153bc877802b1d` has the same tree as the target, and the target's parent is the recorded merge-base `3395487479bf4c37616db2635dde0d6d6d20bd67`.
Verification compared `skills/story-to-done/SKILL.md` section by section between the merge-base and the target, rendered all seven role and path briefs with `skills/story-to-done/scripts/render-brief.py` at the target and read each, and ran the repository guards in a detached worktree at the target.
The sanitized raw output behind every row is attached to the story as "SKL-328 QA round 1 raw assertion output (8c35aa9)".

Outcome: all eight acceptance criteria and five Definition of Done items are verified, and the deployed-environment item is not needed by design.

| Item | Verdict | Evidence |
|---|---|---|
| AC6a Render | Verified | Step 2 renders the engineer brief and step 3 renders the QA brief for each path with one `render-brief.py` command using literal values, in place of the brief lists, per-path paragraphs and the "with only" wording. The instruction to create each role's subdirectory and hand it to the role remains. |
| AC6b Dispatch | Verified | Steps 2 and 3 say never to read, edit, paste or restate the rendered brief and to use the printed path literally, never through `$(...)`. With nothing else to pass, a `command` or `codex` seat gets the rendered brief as its prompt file and any other seat gets only "Read and follow the brief at <absolute path>." |
| AC6c Extra context | Verified | A held ledger, gate or review reports and a resume message are written as files in `<scratch>/senior-engineer/` or `<scratch>/qa-agent-round-<n>/`, never inside the rendered brief, including under `gate-ready` and `review-ready`. A new launch's prompt is "Read and follow the brief at <absolute path>." plus those paths for every seat kind, and a resumed subagent gets the paths in its resume message. |
| AC6d Brief authoring | Verified | `## Brief authoring` now says its rules apply only to text the coordinator writes itself, not to briefs rendered by `scripts/render-brief.py`. |
| AC7 Kept prose | Verified | Of the 14 top-level sections, only Brief authoring, step 2 and step 3 differ; step 4, step 5 and Boundaries are byte-identical. Each kept sentence (facts-and-constraints rule, "Never give it", both nesting checks, coordinator-facing arbitration sentence, both read-backs, new agent per QA round with its continuation exceptions) appears exactly once at the target. |
| AC8 Word count | Verified | `wc -w skills/story-to-done/SKILL.md` is 12293 at the merge-base and 10753 at the PR head and the target. The PR description records the merge-base SHA and both counts. |
| AC9 Brief rules kept | Verified | All seven renders (engineer on three paths, QA on `deployed` with and without `--environment`, `no-deployment` and `spike`) exit 0 and carry every rule of the merge-base step 2 and step 3 lists and per-path paragraphs that applies to them. The PR description lists the nine sentences the templates word differently or render with a resolved value, each with its reason. `tests/` is unchanged. |
| AC11 Guards | Verified | At the target, `ruff check .` passes, `pytest -q` reports 1315 passed, `skills-ref validate` passes for all 18 skills and `smoke-opencode.sh` finds all 18 skills in all six layouts. The `main` push CI run [50243082382](https://github.com/noahwhite/agent-skills/actions/runs/50243082382) on the target passed, including the leak scan with `--require-private`; the local leak scan reports INCOMPLETE without the private pattern list, so CI is the record for it. |
| DoD All acceptance criteria met | Verified | The rows above. |
| DoD Unit/integration tests written and passing | Verified | AC9 rules out tests that pin Markdown prose, and no existing test needed a change. The suite passes at the target locally and in CI. |
| DoD Independently reviewed | Verified | PR #456 review of record at `16640cd45a9c6a667d765e4d43153bc877802b1d`, the merged head, with a matching `commit_id` and first line. GPT-6.3 Astra High was the reviewer and Opus 5.5 the adjudicator; all ten findings were adjudicated, none High or Critical, and the Medium and Low ones are recorded on the PR as accepted under the owner's rule. |
| DoD Docs updated | Verified | The change is to the skill's own instructions, `skills/story-to-done/SKILL.md`. |
| DoD Verified in a deployed environment (if needed) | Not needed, correct by design | Path `no-deployment`: nothing deploys, and verification ran against the merged commit. |
| DoD No critical bugs/regressions | Verified | CI passed on the PR head and on the target, and the full suite passes locally at the target. |
