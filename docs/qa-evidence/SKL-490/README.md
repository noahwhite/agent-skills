# SKL-490 QA evidence - round 1

Date: 2026-12-09.
Path: `no-deployment`; the repository profile has `environments: []`.
Target: merged commit `e257a613410c99e2eeff14951b29e877d2deef5b` on `main`, confirmed an ancestor of `origin/main`.
Surface: the `story-refinement` skill text (`SKILL.md` and `references/repository-guards.md`) and its contract tests in `tests/test_story_refinement.py`.
There is no visual surface, so there are no screenshots.

## Fixtures

- Text probe: a read-only script that greps the target's two skill files for the phrases each criterion requires and for wording that must be absent, and prints one PASS or FAIL line per check (23 checks, 0 failures).
- Local suite: `uv run --locked pytest -q` in a clean worktree at the target: 4439 passed, exit 0.
  CI collects 4457 tests on the same code, the 18 extra being the awk-parametrized tests in `tests/test_story_to_done.py`, which CI runs under one more awk implementation; no test failed or errored in either run.

## Evidence

- Tracker evidence: SKL-490, QA comment `21cb07ef` and the attachment `SKL-490 QA round 1 - AC and DoD assertions` (probe output and local suite result).
- [PR CI](https://github.com/noahwhite/agent-skills/actions/runs/48220055904) on the reviewed head `1c78ff4ee3b8c1dbbbbe181aa948cd3a2c3ce437`: `checks` and `discovery` succeeded, and `Repository tests` reported 4457 passed.
- [Merged CI](https://github.com/noahwhite/agent-skills/actions/runs/48222803065) on the target: `checks` and `discovery` succeeded, and `Repository tests` reported 4457 passed.
- [Implementation PR](https://github.com/noahwhite/agent-skills/pull/430): merged as the target, with its latest review of record bound to the head above.

## Verdicts

| Item | Verdict | Evidence |
|---|---|---|
| AC1 Test guard recorded as read, not run, with any limit reading could not settle | Verified: guard check item 1 and the Records section both require it. | Probe AC1.a, AC1.b |
| AC2 An unrun test guard neither stops the ceremony nor holds the implementation-check DoR box | Verified: guard check item 5 states both halves, and the Step 1 Stop and Triage DoR bullets name only non-test guards and uncleared test rejections. | Probe AC2.a to AC2.d |
| AC3 No participant runs or triggers any test, and every voter and product-owner brief says so | Verified: the reference intro forbids any test run, the Roles launch rule puts the statement in every non-facilitator brief (the PO is one), the voter brief carries it whether or not the check ran, and item 2 runs only non-test guards. | Probe AC3.a to AC3.g |
| AC4 A test that reading shows would reject the output is named with its resolution | Verified: item 4 requires the refined criteria to name the test and its resolution, checked by reading, and the note records it. | Probe AC4.a to AC4.c |
| AC5 A guard that executes test code is a test guard judged by reading; others run as today | Verified: item 1 classes guards by reading, items 2 and 4 keep the run-twice and re-run rules for non-test guards, and item 6 applies the rule to accept rounds, refreshes and split siblings. | Probe AC5.a to AC5.d |
| DoD All acceptance criteria met | Verified. | AC1 to AC5 |
| DoD Unit/integration tests written and passing | Verified: the PR changes `tests/`, so both signals apply; the local suite at the target and PR CI on the reviewed head both passed. | Local suite; PR CI |
| DoD Independently reviewed | Verified: the latest review of record on the PR is bound to the merged head `1c78ff4`, with no findings. | Implementation PR |
| DoD Docs updated | Verified: the skill text and its reference are the documentation this story changes. | Probe; target diff |
| DoD Verified in a deployed environment (if needed) | Not needed, correct by design: the `no-deployment` path has no environment. | Path |
| DoD No critical bugs/regressions | Verified: the full suite passed at the target, the skill text names no repository-specific command, and the `SKILL.md` body is 499 lines, under its 500-line limit. | Local suite; probe NEUT, LIMIT; merged CI |

## Observations

The `gate-base` workflow ended in `startup_failure` on every pull request run from 2026-12-07 onward, PR 430 included; no workflow file changed on `main` in that window.
It is not a required check and is unrelated to this story's diff.

Decision: SKL-490 moves to Done.
