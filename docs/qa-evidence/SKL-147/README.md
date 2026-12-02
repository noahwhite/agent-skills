# SKL-147 QA evidence

Round 1, 2026-12-02, path `no-deployment`.
Verified the squash commit `5466975ce04d91860269d5765af0f50041a31cae` on `main`, from [implementation PR #419](https://github.com/noahwhite/agent-skills/pull/419) at reviewed head `000d6fbce89c478d239dc96eec69dadc19371afa`.
The pre-fix script is the same file at the parent commit `bb0376c3169a2c3cf7b6011a7c78c270b52e0e85`.
Fixtures: throwaway repositories built by QA probe scripts, each with a primary checkout, a sibling worktree and a local bare `origin`, and fake agents and probes that block on a FIFO.
The SKL-147 tracker attachments hold the raw command output behind each verdict: `red-prefix.log`, `green-fix.log`, `qa-probes.log`, `guards.log`, `skills-ref.log` and `pytest-full.log`.

| Item | Verdict | Evidence |
| --- | --- | --- |
| AC1 Tamper detection stays fail-closed | Verified | `test_a_change_to_any_key_outside_the_excluded_set_fails_the_phase` covers every key the criterion names, plus `user.name` removed and mixed-case `[CORE]` and `[BRANCH "<checked-out>"]`, on the agent and probe paths, and passed. `test_on_a_detached_head_no_branch_entries_are_excluded` passed. In the QA probe, a sibling worktree writing `user.signingkey` and `remote.origin.pushurl` during the agent gave exit 18. |
| AC2 Guards | Verified | At the target, `uv run --locked ruff check .` passed, `uv run --locked pytest -q` gave 4344 passed, `bash -n` on the script exited 0, `skills-ref validate` at the pinned ref passed for all 18 skill directories, and `scripts/vendor_shared.py --check` exited 0; the merge changes no generated file. The private-pattern leak scan needs the CI secret, and [CI on the merged commit](https://github.com/noahwhite/agent-skills/actions/runs/46819706304), a push run that calls `leak_scan.py --require-private`, succeeded on every step. |
| AC3 Config that cannot be read fails closed | Pending owner ruling | See "Pending owner ruling" below. |
| AC4 Adjacent protections | Verified | `test_a_change_to_the_rest_of_the_fingerprint_still_fails_the_phase` covers HEAD, tracked and untracked status, the diff, both hooks directories and the primary checkout's own `config.worktree` on the agent, probe and timeout paths, and passed. `test_a_write_to_a_sibling_worktrees_config_worktree_is_accepted` passed. The two named existing tests passed, and the merge removes no line from `tests/test_pipeline_failfast.py`. |
| AC5 Diagnostics | Verified | In the QA probe the exit 18 message reads `config added "remote.origin.pushurl", "user.signingkey"`, and the written values appear nowhere in the gate's output or run state. An invalid typed value written mid-phase is reported as `config changed "core.filemode"` without the value. `test_a_config_failure_names_the_changed_keys_but_never_their_values` passed. |
| AC6 Sibling writes do not trip the gate | Verified | In the QA probe, a sibling worktree ran `git config branch.z.*`, `git push -u`, `git checkout -b x origin/x`, `git branch -d x` and `git config --unset` while the phase blocked. On the fix the agent and probe paths exited 0 with a normal phase report, and the timeout path exited 19 with no "changed the primary checkout" note. On the pre-fix script the same runs exited 18, 18, and 19 with that note. |
| AC7 Documentation | Verified | The script's tripwire header comment, the `primary_state` comment and `skills/adversarial-review-pipeline/SKILL.md` state the excluded set, the reason and the three residual risks. No other skill text describes the exit 18 check. The stale "lines 461-476" reference is absent repo-wide. |
| AC8 Reproduction and regression tests | Verified | The sibling-write tests build a primary checkout and a sibling worktree with a local bare remote, block the fake agent or probe on a FIFO, and run the criterion's `branch.<name>.*` writes; they use no sleep, network or `gh`. On the pre-fix script the agent and probe branch-write tests failed with exit 18, the timeout test failed on the "changed the primary checkout" note, and the other-key test failed because the message names no key; on the fix all four passed. Each case named in AC1, AC3, AC4 and AC5 has a test that passed. |
| DoD: Fix verified red and green | Verified | `red-prefix.log` holds the red run on the pre-fix script and `green-fix.log` the green run on the fix, both attached to SKL-147. The story cites the 2026-11-30 incidents as motivation only. |
| DoD: Docs and comments updated | Verified | As AC7. |
| DoD: No new regressions | Verified | Every AC2 guard passed, and the AC4 tests exercise the accept, probe and timeout paths. |
| DoD: Root cause identified | Verified | The PR body states the whole-file hash cause, lists the keys written by each named command (including `gh pr checkout 414`) in a scratch repository, and states that the 2026-11-30 writer was not identified. |
| DoD: Independently reviewed | Verified | [Review of record](https://github.com/noahwhite/agent-skills/pull/419#pullrequestreview-6145419901) is `COMMENTED` at head `000d6fb` from separate reviewer and adjudicator seats with no finding, and it accepts the excluded set and its residual risk explicitly. The merged head equals the reviewed head. |
| DoD: Regression protection | Verified | The tests named in AC8 are in `tests/test_pipeline_failfast.py`. |

## Pending owner ruling

AC3 text: "if `config` or `config.worktree` cannot be parsed by git when the fingerprint is taken, the phase fails with exit 18 and the outcome is never the same as an absent or empty config."
Evidence: an unparseable `config` or `config.worktree` at launch, mid-phase, at record and on the probe and timeout paths exits 18; created and deleted config files exit 18; an absent config at launch exits 0.
A `.git/config` that is a directory at launch exits 11 ("not inside a Git repository") before any fingerprint is taken, and the agent never runs.
Reading 1: the clause applies only once the gate can take a fingerprint, and git does not open the repository at all here, so the case is outside it and the outcome still differs from an absent config; verdict verified.
Reading 2: the fingerprint is taken when the phase starts, so a config git cannot parse at that point must give exit 18; verdict failed for this case.
Owner: the product owner.
PR #419 lists this case (C2) as accepted and not fixed.
