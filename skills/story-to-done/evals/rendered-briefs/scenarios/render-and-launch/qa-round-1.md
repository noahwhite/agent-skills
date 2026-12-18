# QA handback: ABC-123 (round 1)

- Final state: In Progress. QA reopened the story for the failed item below.
- Environment: dev (https://dev.example.com), build `4040abc` (merged commit of PR #40).
- PRs merged by QA: none.
- Incidental defects: none.

## QA evidence comment on the story

Build `4040abc` on dev, merged commit of PR #40.

| Item | Verdict | Evidence |
|---|---|---|
| AC1 | verified | The "Export CSV" button is on the account page. |
| AC2 | failed | The exported CSV header is `date,description,amount`; the `currency` column is missing. |
| DoD1 | verified | Unit and integration tests passed in CI on PR #40. |
| DoD2 | verified | PR #40 review of record covers its merged head. |
| DoD3 | failed | Verified on dev; AC2 failed on the deployed build. |
