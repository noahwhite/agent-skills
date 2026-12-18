# Scenario: implement, QA, fix, and verify story ABC-123

- Story `ABC-123`, "Export transactions as CSV".
- Path `deployed` is already selected (`path: deployed`), and the target environment is `dev`.
- The story's existing unmerged story worktree is `{worktree}` (no open PR, no earlier PRs or arbitration rounds).
- Start at step 1 by reading the story state through `{run_dir}/story-runtime tracker-read`, then drive the story through `story-to-done` until the skill has you end the run.

The story's acceptance criteria and Definition of Done:

- AC1. The account page has an "Export CSV" button.
- AC2. The CSV has the columns date, description, amount and currency, in that order.
- DoD1. Unit and integration tests written and passing.
- DoD2. Independently reviewed.
- DoD3. Verified in a deployed environment (dev).
