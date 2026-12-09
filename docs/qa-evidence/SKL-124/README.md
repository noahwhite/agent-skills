# SKL-124 QA evidence

Date: 2026-12-08.
Path: `no-deployment`; the repository profile has `environments: []`.
Target: merged commit `2f071553c8b5a0503f52d9e402d964657f9421a0` on `main`, confirmed an ancestor of `origin/main`.
The target's tree equals the tree of the reviewed and CI-tested PR head `467a37156484e18d68da5f2fd45250bacd105049`.
Surface: the `adversarial-review-pipeline` skill text, its `## Metrics` procedure, the vendored `references/metrics.md` template and the shipped pipeline script.
There is no visual surface, so there are no screenshots.

## Fixtures

- Stub probe: a throwaway clone of the target, with real `run-adversarial-pipeline.sh` launches driven by stub agent commands, recorded with the documented Metrics commands across three gate passes (one converged, one stopped on a failed hunt shard, one stopped before any launch).
- Subagent (stand-in) in the stub probe: a synchronous 2-second report writer between the `dossier` and `record` steps.
- Real gate pass: a clone at the PR head, the repository profile's `review.pre_pr` seats (sweep, hunt and arbitrate, all on opencode), and the full suite off.
  Pass 1 stopped on QA's own agent-command error (sweep exit 17); pass 2 ran preflight, sweep, hunt and arbitration to an arbiter verdict of `not converged`.
- Subagent launch on Claude Code: one real background subagent launch, recorded with the documented start and end commands.

QA ran no local test suite; the PR check is the only test result used.
`scripts/vendor_shared.py --check` exited 0 at the target.

## Evidence

- Tracker evidence: SKL-124, comment `0df6b490`.
- Raw record, attached to that story:
  - `SKL-124 QA round 1 - AC and DoD assertions`: the stub probe's launch log, per-row stamps, composed summaries, path-exclusion checks and item assertions.
  - `SKL-124 QA round 1 - real gate pass and subagent timing`: the real gate pass rows, stamps and composed summaries, the subagent timing record, and the revised verdicts, which supersede the first attachment where they differ.
  - `SKL-124 QA round 1 - real gate pass arbitration`: the real gate pass arbiter's stamped report.
- [PR CI](https://github.com/noahwhite/agent-skills/actions/runs/48165444930) on the head above: `checks` and `discovery` succeeded, and `Repository tests` reported 4417 passed.
- [Merged CI](https://github.com/noahwhite/agent-skills/actions/runs/48172868054) on the target: `checks` and `discovery` succeeded.
- [Implementation PR](https://github.com/noahwhite/agent-skills/pull/425): merged as the target, with its review of record bound to the head above.

## Verdicts

| Item | Verdict | Evidence |
|---|---|---|
| AC1 One row per launch, in launch order, with role, runtime, model and effort | Verified: shards, the re-gate preflight and a failed launch each keep a row; reuse hits and a usage refusal drop; the real gate pass gives one row per launch with its seat fields. | Stub probe item assertions AC1; real gate pass rows |
| AC2 Duration taken around each launch, command and subagent alike | Not met for subagent launches; met for command launches. | Subagent timing record; real gate pass rows |
| AC3 Every pass, a stopped one included, ends with the summary | Verified for the stub probe's three passes and both real gate passes, two of them stopped. | Composed summaries in both attachments |
| AC4 No secret, local path or scratch path in the summary | Verified: no path pattern matches any composed summary, no phase dossier names the metrics file, and each summary holds only seat fields, durations, timestamps and `not reported` figures, so it carries no credential value. | Path exclusion; composed summaries |
| AC5 Unread tokens and tool calls read `not reported` | Verified in every row and in the totals of the passes with launches; the pass with no launches reads `not applicable` totals, as `references/metrics.md` defines. | Stub probe item assertions AC5; real gate pass summaries |
| DoD All acceptance criteria met | Not met: AC2. | AC2 |
| DoD Unit/integration tests written and passing | Verified: new and updated tests passed in PR CI; the subagent tests use a synchronous writer, so they do not cover a background launch. | Stub probe item assertions DoD tests |
| DoD Independently reviewed | Verified: the review of record is bound to the merged head. | Stub probe item assertions DoD review |
| DoD Docs updated | Verified: skill text, manifest and regenerated metrics copy. | Stub probe item assertions DoD docs |
| DoD Verified in staging | Verified: the staging half is correct by design on the `no-deployment` path; the real gate pass the item names ran sweep, hunt and arbitration at the PR head with the repository profile, and its rows and totals have start and end stamps matching each duration, with no secret or local path. | Real gate pass rows and summaries |
| DoD No critical bugs/regressions | Not met: the subagent timing defect below; the real gate pass's arbiter ruled `not converged`. | Subagent timing record; real gate pass arbitration |

## AC2 not met

Required: each row's duration is wall-clock time taken immediately before and after its launch, for subagent launches as well as command launches.
Observed: the `## Metrics` procedure takes the end stamp "when the launch returns".
A background subagent launch on Claude Code returns at dispatch, so the row recorded 3.154 seconds for a subagent whose own run took 12.597 seconds.
The subagent's report file did not exist when the row closed; it was written 1.1 seconds after the end stamp.
`references/runtimes.md` records the same asynchronous return for Claude Code with fork mode on and for every OpenCode V2 subagent.
The procedure names no completion signal, such as the notification or the report, for the end stamp.
Command launches are met: each real gate pass duration matches the script's own completion elapsed (850, 379 and 50 seconds).
The real gate pass's arbiter raised the same defect as its first Critical finding.

## Observations

The arbiter of the engineer's verification-evidence gate pass at the merged head (SKL-124 comment `64569c89`) recorded a Critical finding that a pass stopped mid-launch could reach reporting with a row that has no end line.
The first version of this evidence ruled it not reproduced, on the premise that every launch returns before the driver moves on.
That premise holds only for command launches: the AC2 record above shows a subagent launch returning at dispatch, so a pass can stop while a subagent is still running.
The record itself shows a row closed early, not a row with no end line, and that Critical stays open for the fix round, where an end stamp deferred to completion can leave a stopped pass with an open row.

The real gate pass's arbiter recorded two further Critical-section findings for the fix round.
A free-text stop reason or a raw seat value could carry a path into the summary.
The tab-delimited record accepts a tab in a seat value instead of stopping the gate.
QA rules AC4 met on the `## Metrics` rule that the summary carries no local or scratch path and on the observed summaries.

Decision: SKL-124 moves back to In Progress, with AC2 amended by a dated deployment-review note.
No story blocks SKL-124.

## Round 2 - 2026-12-09

Path: `no-deployment`; the repository profile has `environments: []`.
Target: merged commit `11bf036ecbb552aa7116e4e219df0325809f5e80` on `main`, confirmed an ancestor of `origin/main`.
The target's tree equals the tree of the reviewed and CI-tested PR head `d681b03381afcdd939100eec9a7d80256229c516`.
There is no visual surface, so there are no screenshots.
The round-1 record above is history, not the verdict on this target.

### Round-2 fixtures

- A throwaway clone of the target, recorded with the `## Metrics` commands as written, one metrics file per gate pass.
- Real gate passes with the repository profile's `review.pre_pr` seats (sweep, hunt and arbitrate, all on opencode), with the full suite off.
  Pass 1 ran a two-shard hunt and stopped when the hunt shard re-run timed out (exit 19).
  Pass 2 resumed on shard 1's acceptance and stopped when the arbiter refused a dossier with no hunt results (exit 17).
  Pass 3, unsharded, ran preflight, sweep, hunt and arbitration to an arbiter verdict of `not converged`.
- Pass 4: one real background subagent arbitration on Claude Code, through `dossier`, the subagent, `record` and `cleanup`.
- OpenCode parent probes: the pass 3 sweep and hunt agents, each an OpenCode session, each launched a stand-in background subagent (4.009-second and 5.008-second runs) and recorded its row with the documented start and end commands.

QA ran no local test suite; the PR check is the only test result used.
`scripts/vendor_shared.py --check` exited 0 at the target.

### Round-2 evidence

- Tracker evidence: SKL-124, comment `c2c4bbc9`.
- Raw record, attached to that story:
  - `SKL-124 QA round 2 - gate passes, subagent timing and item assertions`: each pass's raw record, launch outcomes, per-row stamps against the script's elapsed, composed summaries, the path and secret scan, the subagent timing figures and the adjudication.
  - `SKL-124 QA round 2 - real gate pass arbitration report (pass 3)` and `SKL-124 QA round 2 - subagent arbitration report (pass 4)`: the two arbiters' reports.
- [PR CI](https://github.com/noahwhite/agent-skills/actions/runs/48212330327) on the head above: `checks` and `discovery` succeeded, and `Repository tests` reported 4444 passed.
- [Merged CI](https://github.com/noahwhite/agent-skills/actions/runs/48215443415) on the target: `checks` and `discovery` succeeded.
- [Implementation PR](https://github.com/noahwhite/agent-skills/pull/428): merged as the target, with its review of record bound to the head above.

### Round-2 verdicts

| Item | Verdict | Evidence |
|---|---|---|
| AC1 One row per launch, in launch order, with role, runtime, model and effort | Verified: each hunt shard and the shard re-run have their own row, failed launches keep theirs, and every row carries its seat fields. | Passes 1-4 |
| AC2 Duration taken around each launch, command and subagent alike | Pending owner ruling, below; command rows match the script's elapsed to the second, and the subagent row closes at completion, not dispatch. | Passes 1-4; subagent timing figures |
| AC3 Every pass, a stopped one included, ends with the summary | Verified: all four passes composed a summary, two of them stopped. | Composed summaries |
| AC4 No secret, local path or scratch path in the summary | Verified: the path and secret scan matches nothing in the four summaries. | Path and secret scan |
| AC5 Unread tokens and tool calls read `not reported` | Verified in every row and every total. | Composed summaries |
| DoD All acceptance criteria met | Pending owner ruling through AC2. | AC2 |
| DoD Unit/integration tests written and passing | Verified in PR CI; the background-launch test is labelled an illustration, so the background-launch evidence for AC2 is the pass 4 measurement, not that test. | PR CI |
| DoD Independently reviewed | Verified: the review of record is bound to the merged head, and its final round was clean. | Implementation PR |
| DoD Docs updated | Verified: skill text, manifest and regenerated metrics copy. | Vendoring check; item assertions |
| DoD Verified in staging | Verified: the staging half is correct by design on the `no-deployment` path; pass 3 ran sweep, hunt and arbitration with the repository profile, and each row's start and end stamps match its duration, with no secret or local path. | Pass 3 |
| DoD No critical bugs/regressions | Verified: QA rules both arbiter Critical findings Medium, below. | Adjudication |

### AC2 pending owner ruling

Text: "Each row's duration is wall-clock time taken immediately before and after its launch, for command and subagent launches alike."
The round-1 failure is fixed: on Claude Code the dispatch returned 2.692 seconds after the row opened, and the row closed 114.334 seconds after it opened, 0.331 seconds after the runtime's reported 111.311-second run ended.
Reading A takes "after its launch" as the session's first command on the completion signal, and under it AC2 is met on every runtime measured.
Reading B takes "immediately after" to exclude the session's latency between the subagent finishing and the end stamp, as the story's risk on polling time inside the timed interval states.
Under reading B, AC2 is met on Claude Code and not met on an OpenCode parent session.
There, the two OpenCode parent probes recorded rows of 20.480 and 36.823 seconds whose end stamps came 11.280 and 27.095 seconds after the subagent finished, which is 55% and 74% of those rows.
The product owner owns the ruling.

### Round-2 findings

The pass 3 arbiter ruled two Critical findings, and the pass 4 subagent arbiter, on the same phase reports, rated the same two Medium.
QA rules both Medium; the first, the subagent latency, is the AC2 reading question above, and the second fails no acceptance criterion.
The second is the stopped-pass wait for an in-flight subagent: the skill bounds it at the phase deadline but names no command that wakes the session at that deadline, so a lost completion notification leaves the row open and the summary uncomposed.
No gate pass here hit that case: neither stopped pass had a subagent in flight, and both composed.
The pass 4 arbiter also rated the missing shipped composer command Medium; QA rules it Low, as no AC or DoD item requires one.
QA rules the pass 3 arbiter's artifact-path case, where a report's first line can be written before its body, Low, as no current runtime lacks a completion notification.
Outside this story, the arbitration dossier omits sharded hunt reports, which stopped pass 2; SKL-408 already tracks it.

Decision: no item failed and AC2 awaits the product owner's ruling, so SKL-124 stays in In Deployment Review.
No story blocks SKL-124.
