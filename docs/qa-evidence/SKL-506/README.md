# SKL-506 QA evidence, round 1, 2026-12-12

Path: `no-deployment`.
The repository deploys nothing, so there is no environment, deployed build or fixture account.
The target is the merged commit `53034f985e15e596e6937e5c47e033fb385697a4`, the squash merge of [PR #441](https://github.com/noahwhite/agent-skills/pull/441).
After a fetch, `git merge-base --is-ancestor` of that commit against `origin/main` exits 0.
Its tree equals the tree of the reviewed head `a77dd6fb0df5f04c71eebc526ea1f7c095ab8f11`.
The sanitized raw output behind every row is attached to the story as "SKL-506 QA round 1 raw output".

Outcome: the acceptance criterion and five Definition of Done items are verified, and one Definition of Done item is correct by design.

| Item | Verdict | Evidence |
|---|---|---|
| AC1 the SKL-499 README states the cause of the 39-test gap | Verified | `docs/qa-evidence/SKL-499/README.md:20` states that `tests/test_story_to_done.py:1663` runs 39 cases per distinct awk binary on `PATH`, that the local run found only `mawk`, and that CI had a second binary. The cause holds: at `d2eee02` that line builds `AWKS` from the distinct real paths of `awk`, `gawk`, `mawk` and `nawk`, and on this host all resolve to `/usr/bin/mawk`, with 39 collected test ids carrying it. CI minus local is 39 at `d2eee02` (4619 and 4580) and again at this target (CI 4560, local 4521). |
| DoD all acceptance criteria met | Verified | The row above. |
| DoD unit/integration tests written and passing | Verified | The change is one README line, and the suite stays green on the merged tree: the `ci` pull-request run on the reviewed head ([49034129822](https://github.com/noahwhite/agent-skills/actions/runs/49034129822)) concluded success with "4560 passed in 946.97s". A local full run at the target reports "4521 passed in 1122.63s". |
| DoD independently reviewed | Verified | PR #441 review of record at `a77dd6fb0df5f04c71eebc526ea1f7c095ab8f11`, the merged PR head, with a matching `commit_id` and no findings. Gemini 4 Neon High was the reviewer and DeepSeek V4.1 Flash the adjudicator. |
| DoD docs updated | Verified | The README line is the deliverable. |
| DoD verified in a deployed environment (if needed) | Correct by design | Not needed on the `no-deployment` path. |
| DoD no critical bugs/regressions | Verified | The suite is green and the review of record has no findings. |

Note: the README names the second CI binary as `gawk` and links the runner image release for it.
That release page, the image's software list, its apt toolset and the runner-images source at that tag do not name `gawk`.
The 39-per-binary mechanism and the one-extra-binary arithmetic are verified; the binary's name is not shown by the cited page.
