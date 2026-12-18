# SKL-534 QA evidence, round 1, 2026-12-18

Path: `no-deployment`.
The repository deploys nothing, so there is no environment, deployed build or fixture account.
The target is the merged commit `2c588e070ed1505401ec35458577523aeea26bf8`, the squash merge of [PR #452](https://github.com/noahwhite/agent-skills/pull/452).
After a fetch, `git merge-base --is-ancestor` of that commit against `origin/main` exits 0.
The PR head `460635866ba98915f22c9e335035e502539685cb` has the same tree as the target (`0a1debef814f64d5357e0a880fb04f08e0216e70`).
Verification drove `skills/story-to-done/scripts/render-brief.py` in a detached worktree at the target, and compared each render with the same render from a detached worktree at the parent `1de6523`.
The sanitized raw output behind every row is attached to the story as "SKL-534 QA round 1 raw AC output" and "SKL-534 QA round 1 suite and CI output".

Outcome: all three acceptance criteria and five Definition of Done items are verified, and the deployed-environment item is not needed by design.

| Item | Verdict | Evidence |
|---|---|---|
| AC1 The engineer brief, not the QA brief, carries the proportionality rule on every path | Verified | The engineer render on `deployed`, `no-deployment` and `spike` carries the quoted rule text exactly once. The QA render on all three paths carries neither the rule text nor the phrase "proportionality rule". |
| AC2 The engineer brief asks the hand-back to return each worktree path on every path | Verified | The engineer render on all three paths carries "Your hand-back must return each worktree path you worked in."; no QA render carries it. Against the parent commit, each engineer render gains exactly three lines (the `worktree:` line and the two rules) and loses none. |
| AC3 The `worktree:` line directly after `path:`, from a new checked renderer input | Verified | On all three paths the line after `path: <path>` is exactly `worktree: <the --worktree value>`, and it is the only `worktree:` line. Fifteen refusal cases each exit non-zero with one `render-brief.py:` stderr line, empty stdout and the existing brief unchanged: `--worktree` missing on an engineer render, given on a QA render, relative, empty, with a `.`, `..` or empty component, with a trailing slash, with a space, through a symlink, naming a missing path or a regular file, repeated, empty through `--worktree=`, and abbreviated. |
| Verification: the deployed QA render's pinned hash is unchanged | Verified | The three QA renders at the target are byte-identical to the parent's renders with the same inputs, and the merged diff changes none of the three `*_QA_SHA256` pins in `tests/test_render_brief.py`. |
| DoD All acceptance criteria met | Verified | The rows above. |
| DoD Unit/integration tests written and passing | Verified | `tests/test_render_brief.py` asserts the three rules on every engineer path, the QA renders' absence of them, the extended argument set, and one failure case per new refusal. PR head CI run [50226808911](https://github.com/noahwhite/agent-skills/actions/runs/50226808911) passed Repository tests and the leak scan, with discovery green. The PR changes `tests/`, so both signals apply: the full suite at the target passed locally (4439 passed). |
| DoD Independently reviewed | Verified | PR #452 review of record at `460635866ba98915f22c9e335035e502539685cb`, the merged head, with a matching `commit_id`, after the round 1 review of record at `189809b1681cf8721b2dcae06ec7154052a6ea7e`. GPT-6.3 Astra High was the reviewer and Opus 5.5 the adjudicator; round 2 has no findings. |
| DoD Docs updated | Verified | The renderer's usage docstring lists `--worktree` for an engineer render and the `{{worktree}}` token. No other doc in the repository documents the renderer's arguments; wiring the renderer into `SKILL.md` belongs to SKL-328. |
| DoD Verified in a deployed environment (if needed) | Not needed, correct by design | Path `no-deployment`: nothing deploys, and verification ran against the merged commit. |
| DoD No critical bugs/regressions | Verified | The `main` push CI run [50229230912](https://github.com/noahwhite/agent-skills/actions/runs/50229230912) on the target passed Lint, Repository tests (4478 passed), Leak scan, skills-ref validate and opencode discovery. Locally at the target, `ruff check .` passes, `skills-ref validate skills/story-to-done/` passes and `scripts/vendor_shared.py --check` exits 0. The local leak scan reports INCOMPLETE without the private pattern list, so the CI leak scan, which loads it, is the record. |
