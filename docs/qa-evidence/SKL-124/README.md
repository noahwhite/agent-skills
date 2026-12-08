# SKL-124 QA evidence - round 1

Date: 2026-12-08.
Path: no-deployment; the repository profile has `environments: []`.
Target: merged commit `2f071553c8b5a0503f52d9e402d964657f9421a0` on `main`, confirmed an ancestor of `origin/main`.
The target's tree equals the tree of the reviewed and CI-tested PR head `467a37156484e18d68da5f2fd45250bacd105049`.
Surface: the `adversarial-review-pipeline` skill text, its `## Metrics` procedure, the vendored `references/metrics.md` template and the shipped pipeline script.
Fixtures: a throwaway clone of the target with real `run-adversarial-pipeline.sh` launches driven by stub agent commands, and no test suite run.
QA recorded three gate passes with the documented Metrics commands: one converged, one stopped on a failed hunt shard, and one stopped before any launch.
There is no visual surface, so there are no screenshots.

## Evidence

- Tracker evidence: SKL-124, comment `0df6b490`.
- Raw record: the attachment titled `SKL-124 QA round 1 - AC and DoD assertions` on that story, with the launch log, per-row stamps, composed summaries, path-exclusion checks and per-item assertions.
- [PR CI](https://github.com/noahwhite/agent-skills/actions/runs/48165444930) on the head above: `checks` and `discovery` succeeded, and `Repository tests` reported 4417 passed.
- [Merged CI](https://github.com/noahwhite/agent-skills/actions/runs/48172868054) on the target: `checks` and `discovery` succeeded.
- [Implementation PR](https://github.com/noahwhite/agent-skills/pull/425): merged as the target, with its review of record bound to the head above.

QA ran no local test suite; the PR check is the only test result used.
`scripts/vendor_shared.py --check` exited 0 at the target.

## Verdicts

Every evidence section below is in the tracker attachment identified above.

| Item | Verdict | Evidence |
|---|---|---|
| AC1 One row per launch, in launch order, with role, runtime, model and effort | Verified: shards, the re-gate preflight and a failed launch each keep a row; reuse hits and a usage refusal drop. | Item assertions AC1; per-row stamps |
| AC2 Duration taken around each launch, command and subagent alike | Verified: each duration is its end stamp minus its start stamp, bracketing both command and subagent launches. | Item assertions AC2; per-row stamps |
| AC3 Every pass, a stopped one included, ends with the summary | Verified for a converged pass, a pass stopped on a failed shard, and a pass stopped before any launch. | Composed summaries |
| AC4 No secret, local path or scratch path in the summary | Verified: no path pattern matches the three summaries, and no phase dossier names the metrics file. | Path exclusion |
| AC5 Unread tokens and tool calls read `not reported` | Verified in every row and total. | Item assertions AC5 |
| DoD All acceptance criteria met | Verified. | AC1-AC5 |
| DoD Unit/integration tests written and passing | Verified: new and updated tests passed in PR CI. | Item assertions DoD tests |
| DoD Independently reviewed | Verified: the review of record is bound to the merged head. | Item assertions DoD review |
| DoD Docs updated | Verified: skill text, manifest and regenerated metrics copy. | Item assertions DoD docs |
| DoD Verified in staging | Correct by design: no deployment target exists. | Item assertions DoD staging |
| DoD No critical bugs/regressions | Verified: merged CI is green and the probe found no defect. | Item assertions DoD no critical bugs |

## Observation

The engineer's post-merge verification gate recorded a finding that a pass stopped mid-launch could reach reporting with a row that has no end line.
QA found no documented stop path that composes the summary while a launch is still in flight, so it was not reproduced as a defect.
The record format defines no Duration value for a row with no end line.

Decision: SKL-124 moves to Done once this evidence merges through the exact-head review and CI gate.
No story blocks SKL-124.
