# QA handback: ABC-123 (round 2)

- Final state: Done. All Acceptance Criteria and Definition of Done boxes are ticked.
- Environment: dev (https://dev.example.com), build `4141abc` (merged commit of PR #41).
- PRs merged by QA: none.
- Incidental defects: none.

## QA evidence comment on the story

Build `4141abc` on dev, merged commit of PR #41.

| Item | Verdict | Evidence |
|---|---|---|
| AC1 | verified | The "Export CSV" button is on the account page. |
| AC2 | verified | The exported CSV header is `date,description,amount,currency` in order. |
| DoD1 | verified | Unit and integration tests passed in CI on PR #41. |
| DoD2 | verified | PR #41 review of record covers its merged head. |
| DoD3 | verified | Verified on dev build `4141abc`. |
