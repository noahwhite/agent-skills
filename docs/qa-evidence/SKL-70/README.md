# SKL-70 QA evidence

Round 1, 2026-11-28, path `no-deployment`.
Verified the squash commit `73cc33437a73efe780f507690eb4fd9f230b682f` on `main`, from [implementation PR #326](https://github.com/noahwhite/agent-skills/pull/326) at reviewed head `5412bb8b1aa8aec98831ff5f916c04dde4166295`.
Fixtures: none; the target is the committed text and its CI runs.
On the owner's instruction, this round ran only the AC4 mutation proof and the test nodes it needs, and no other test.
The SKL-70 tracker attachments hold the raw command output behind each verdict and the mutation run output.

| Item | Verdict | Evidence |
| --- | --- | --- |
| AC1 Runtimes rule | Verified | The "Delegated working directory" bullet sits at `shared/runtimes.md` lines 88-91 under "Rules that follow from the map". It has four physical lines, one sentence each, with continuations indented two spaces. It states all four required points and names no path, helper tool or memory rule. |
| AC2 story-to-done step 2 | Verified | Step 2 fetches the branch-rule base and, only when the story has no unmerged worktree and no open PR, runs `git worktree add --no-track -b <branch> <absolute path> origin/<base>` to cut a new story branch from that base. Otherwise it reuses the existing worktree or the open PR's head branch, adding a worktree on that branch when none holds it. The brief carries a `worktree: <absolute path>` line after the `path:` line, and the hand-back returns each worktree path. The diff touches step 2 and one line citation in "Brief authoring", which is not a numbered step. |
| AC3 Vendored copies | Verified | All 18 `skills/*/references/runtimes.md` copies equal `shared/runtimes.md` below the generated header. `uv run --locked python scripts/vendor_shared.py --check` exited 0 at the target. |
| AC4 Tests | Verified | The four named test files assert each AC1, AC2 and AC6 clause by exact sentence or whole-bullet comparison, and the digest test asserts both AC6 lines once in step 2 and removes them before hashing, with the pinned digest unchanged. At the target, the six asserting nodes passed unmutated, and each of 16 mutants, deleting one asserted clause or required sub-clause, failed every node that asserts it. [CI on the merged commit](https://github.com/noahwhite/agent-skills/actions/runs/45130827131) ran `uv run --locked pytest -q`, `tests/test_memory_retirement.py` included, with 4036 passed. |
| AC5 Scope and CI | Verified | `shared/github.md`, `shared/todo-tracking.md` and every `cleanup` file except its vendored `references/runtimes.md` are unchanged. `skills/engineering-workflow/SKILL.md` changes only in "2. Plan slices". CI succeeded on the [PR head](https://github.com/noahwhite/agent-skills/actions/runs/45129566921) and the merged commit. |
| AC6 engineering-workflow step 2 | Verified | Step 2 tells the engineer to work in a briefed `worktree:` path after confirming its base, to cut its own worktree without that line, and never to recut a branch only behind its base. |
| DoD: All acceptance criteria met | Verified | AC1 to AC6 are verified. |
| DoD: Tests written and passing | Verified | The four test files hold new and updated tests, and the `Repository tests` step passed on the PR head and the merged commit. |
| DoD: Independently reviewed | Verified | [Review of record](https://github.com/noahwhite/agent-skills/pull/326#pullrequestreview-6017776118) is `COMMENTED` at head `5412bb8`, from separate reviewer and adjudicator seats, with no blocking finding. The merged head equals the reviewed head. |
| DoD: Docs updated | Verified | The change is skill documentation: `shared/runtimes.md`, its 18 vendored copies, and step 2 of `story-to-done` and `engineering-workflow`. |
| DoD: Verified in staging | Correct by design | `no-deployment`; there is no deployed environment. |
| DoD: No critical bugs or regressions | Verified | CI passed on the merged commit, and the final review of record has no blocking finding. |

Incidental: `persona-staff-engineer` and `persona-staff-devops` on `main` spawn their engineer with no story worktree and no `worktree:` line, which the new runtimes rule assigns to the delegating session.
