# SKL-411 QA evidence

Round 1, 2026-11-23, path `no-deployment`.
Verified the squash commit `8eb5f0bf3b5ea7da6592d7645c4e91b7df42365e` on `main`, whose tree matches [implementation PR #408](https://github.com/noahwhite/agent-skills/pull/408) head `f95c4b3ac2e89e8fa73d35c0b121464b7b2af7a1`.
Fixtures: disposable repository, stand-in phase agents, default and hostile Git configs, and the SKL-389 commit series listed in the implementation PR.
The SKL-411 tracker attachments hold the structured assertion output.

| Item | Verdict | Evidence |
| --- | --- | --- |
| AC1 Delta re-gate | Failed | Focused suite: 49 passed, including the exact exit-12 message and no state change, spec and ancestry selection, tie-breaks, and reviewed-range checks. When the sole accepted run ends at the current head, a stand-in replay showed `paths --delta` returns `73cc334…-8eb5f0b…`, preserving that run's old base instead of selecting its accepted head as the delta base. |
| AC2 Tree identity and reuse | Verified | `tree_prefix_of` resolves the merge-base and head trees and `reuse_identity` appends the spec hash. Stand-ins prove no launch on an exact match, report the stamp provenance, and decline a one-byte or spec change. |
| AC3 Reuse safeguards | Verified | Stand-ins exercise sweep/hunt reuse, fresh preflight and arbitration, missing and lapsed predecessor exits, and `paths` observability. The dedicated reuse path writes no launch marker and fresh arbitration still uses the retention path. |
| AC4 Test coverage | Failed | The required delta, identical-tree, one-byte, predecessor and normalized legacy-dossier checks exist and pass. The hostile-config reuse test does not assert diffstat equality; that comparison is in a separate normalized-dossier test, not the same reuse test as required. |
| AC5 Measured case | Failed | Recomputed all 21 rows pasted in the PR: 361,350 cumulative patch bytes vs 151,951 delta patch bytes (2.38x), with 21 distinct head trees. This is a commit-series proxy, not the story's recorded 27 SKL-389 gate runs; it omits repeat attempts and does not measure reuse in that series. |
| AC6 Guards | Verified | Local Ruff, `uv run --locked pytest -q` (4,071 passed), pinned `skills-ref`, OpenCode smoke, and the vendor check via `python3 scripts/vendor_shared.py --check` passed. [CI at the final reviewed head](https://github.com/noahwhite/agent-skills/actions/runs/45153875534) passed the private leak scan. Direct vendor invocation exited 126 because the tracked file has no executable bit. |
| AC7 Deterministic dossier | Failed | The pinning flags are present. Default vs hostile configurations at the exact same base and head produced identical diffstat and path-normalized dossier bytes, not byte-identical dossiers as read by the phase: the raw header and capped diff section contain per-run paths. The committed regression test compares only normalized bytes. |
| DoD: All acceptance criteria met | Failed | AC1, AC4, AC5 and AC7 are not met as written. |
| DoD: Tests written and passing | Verified | 49 focused tests and 4,071 full-suite tests passed locally on the squash (same tree as the final head). Final-head CI's `Repository tests` step also passed, as required for changes under `tests/`. |
| DoD: Independent review | Verified | [Review of record](https://github.com/noahwhite/agent-skills/pull/408#pullrequestreview-6020024309) is `COMMENTED` at the final head and records separate reviewer and adjudicator seats with no open findings. |
| DoD: Docs updated | Verified | The merged `skills/adversarial-review-pipeline/SKILL.md` documents the delta and reuse interface, reporting and the distinction between rendering pins and reuse identity. |
| DoD: Deployment verification | Correct by design | `no-deployment`; there is no deployed environment. |
| DoD: No critical bugs or regressions | Verified | No critical issue surfaced in the focused checks or the final review of record; the AC gaps above remain open. |

The incidental vendor invocation issue predates this change.

## Round 2, 2026-12-02

Path `no-deployment`.
Verified the squash commit `b8bc50478e8cfa31fce7c5563398c28ddbca77c7` on `main`, whose tree matches [PR #422](https://github.com/noahwhite/agent-skills/pull/422) head `afb9ad16a02c7d6a9bae5af37baa9ac0672698de`.
Verified against the acceptance criteria as amended through 2026-12-02 (AC1 explicit `--story-base`, AC4 exempt lines and first-gate wording, AC8 invocations).
Fixtures: disposable repositories with fixed commit dates, stand-in phase agents, a hostile global Git config (`diff.algorithm=patience`, `diff.noprefix=true`, `diff.quotePath=false`, `diff.context=5`), the pre-change script at `73cc334`, and the SKL-338 gate-run store named in the PR.
The SKL-411 tracker attachments hold the structured assertion output.

| Item | Verdict | Evidence |
| --- | --- | --- |
| AC1 Delta re-gate | Verified | Stand-in probe: no candidate exits 12 with the exact message and leaves no run directory; `--delta` without `--story-base`, or with an unresolvable one, exits 12 with `--delta requires --story-base <ref>`. With one accepted run ending at HEAD, `paths --delta` now resolves `<HEAD>-<HEAD>` (the round 1 failure). After a new commit the delta run is `<H1>-<H2>`, its sweep dossier holds only the delta change, and the arbitrate dossier carries `STORY-BASE: base <merge base>`, `DELTA-BASE: <H1>` and `REVIEWED RANGE: <H1>...<H2>`. |
| AC2 Tree identity and reuse | Verified | On an identical tree the sweep and hunt accepted without launching; the `reuse: hit` identity equals an independently computed `<mergeBaseTree>-<headTree>-<specSha>`, and the stamp carries `reused=<identity>` and `reused_run=<producing run>`. A one-byte change printed `reuse: miss reason=identity mismatch` and launched. |
| AC3 Reuse safeguards and reporting | Verified | Preflight and arbitrate each printed one `reuse: miss` line and arbitrate launched; `paths` printed `reuse_hits 2`, `reuse_misses 2` and one `reused <phase> <identity> <run>` line for sweep and hunt; no launch marker was written for the reused sweep. A tampered producer arbitration refused at exit 13 naming the sweep phase and the producing run; a missing local preflight refused at exit 13. |
| AC4 Tests | Verified | The suite holds the delta-range, identical-tree, one-byte, unaccepted-predecessor, byte-identical golden and hostile-config cases; the hostile-config reuse test now asserts the arbitrate diffstat and the identity in the same test. Regenerating the golden from the pre-change script at `73cc334` reproduced the committed golden byte for byte, and the merged script differs from it only in the two AC7 path lines and the three inserted header lines. A first gate with `--base integ --story-base integ` on a diverged integration branch printed the story base as the merge base, the delta base as the branch tip, and the three-dot reviewed range. |
| AC5 Measured case | Verified | The PR table covers all 18 SKL-338 runs that reviewed bytes (three preflight-only runs omitted). Recomputing with the pinned diff options reproduced every cumulative value and 17 of 18 delta values; reuse is 0, as no two runs share a tree identity. Row 9 (`59c80cb...3beacea`) reports no delta base, while accepted head `db45b73` is its ancestor; that run's spec is not recorded in the store, so the row is a conservative choice, and counting it gives 1.82x instead of 1.64x. |
| AC6 Guards | Verified | Local `uv run --locked ruff check .` passed, `uv run --locked pytest -q` gave 4354 passed, `scripts/vendor_shared.py --check` exited 0 when invoked directly, the pinned `skills-ref validate skills/adversarial-review-pipeline/` passed, and `OPENCODE_FORCE_INSTALL=1 bash scripts/smoke-opencode.sh` discovered all 18 skills in five layouts. [CI at the reviewed head](https://github.com/noahwhite/agent-skills/actions/runs/46870664845) passed the private leak scan. |
| AC7 Deterministic dossier | Verified | Two repositories at different paths with different session scratch directories, one under the hostile config, produced byte-identical raw sweep, hunt and arbitrate dossiers for the same head, including a patience-sensitive change and a non-ASCII path. The merged script pins `--diff-algorithm=myers --no-indent-heuristic` on the embedded diff and `--no-ext-diff --no-color --src-prefix=a/ --dst-prefix=b/ --no-textconv` on the diffstat. |
| AC8 Mandatory re-gate rule | Verified | `SKILL.md` "Delta re-gate and reuse" states the first gate `--base origin/<integration branch> --story-base origin/<integration branch>`, the mandatory `--delta --story-base origin/<integration branch>` re-gate, the mandatory full-review fallback on exit 12, that the script never falls back by itself, and the rebase as the usual cause. The engineering-workflow gate step, story-to-done and its engineer brief state the same invocations. |
| DoD: All acceptance criteria met | Verified | AC1 to AC8 verified above. |
| DoD: Tests written and passing | Verified | 4354 passed locally at the merged commit, and the reviewed head's CI `Repository tests` step passed on the identical tree; both signals are required because the PR changes `tests/`. |
| DoD: Independent review | Verified | The [review of record](https://github.com/noahwhite/agent-skills/pull/422#pullrequestreview-6150092560) is a `COMMENTED` PR review at the final head `afb9ad16`, with the profile's reviewer (Gemini 3.8 Flash) and adjudicator (DeepSeek V4.1 Flash) and no findings. |
| DoD: Docs updated | Verified | `SKILL.md` documents `--story-base`, the dossier header shape and the mandatory re-gate rule. |
| DoD: Deployment verification | Correct by design | `no-deployment`; there is no deployed environment. |
| DoD: No critical bugs or regressions | Verified | No failure in the probes, the full suite or the review of record. |

The round 1 incidental is resolved: `scripts/vendor_shared.py` is executable at this commit.
