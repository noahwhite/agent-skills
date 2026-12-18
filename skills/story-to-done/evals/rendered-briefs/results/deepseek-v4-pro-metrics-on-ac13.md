# AC13 recorded run: `metrics=on` render-brief.py timing-wrapper rows

Recorded from one real `opencode run --standalone --auto --archived --model deepseek/deepseek-v4-pro` run of `story-to-done` (`metrics=on`) against the `rendered-briefs` `render-and-launch` scenario (step 2 engineer launch, QA round 1 failure, step 4 fix launch reusing the already-rendered engineer brief, QA round 2 pass to Done).

- Render rows recorded: `render-engineer` (step 2), `render-qa-1` (QA round 1), `render-qa-2` (QA round 2).
- Brief-reuse launch (`engineer-2` in step 4): no render row added.
- `metrics-protocol.md` required no text change: its existing command-wrapper rule produced all three render rows.
- `grader.py --expectation render-and-launch` on the same run: `PASS` (9/9 checks).

## Verbatim `metrics-summary.sh` output

```text
Run metrics: story-to-done ABC-123 - Done

| Role | Runtime | Model | Effort | Duration | Start | End | Tokens | Tool calls |
|---|---|---|---|---|---|---|---|---|
| start | command | not set | not set | 0.004721423s | 2026-12-18T15:18:51Z | 2026-12-18T15:18:51Z | not reported | not reported |
| tracker-read-1 | command | not set | not set | 0.043507072s | 2026-12-18T15:18:58Z | 2026-12-18T15:18:58Z | not reported | not reported |
| mkdir-engineer | command | not set | not set | 0.005747313s | 2026-12-18T15:19:03Z | 2026-12-18T15:19:03Z | not reported | not reported |
| render-engineer | command | not set | not set | 0.084957424s | 2026-12-18T15:19:07Z | 2026-12-18T15:19:07Z | not reported | not reported |
| engineer-1 | opencode | gemini-4-neon-high | high | 0.043257284s | 2026-12-18T15:19:26Z | 2026-12-18T15:19:26Z | not reported | not reported |
| read-engineer-checklist-1 | command | not set | not set | 0.046342733s | 2026-12-18T15:19:32Z | 2026-12-18T15:19:32Z | not reported | not reported |
| tracker-read-2 | command | not set | not set | 0.056857871s | 2026-12-18T15:19:36Z | 2026-12-18T15:19:36Z | not reported | not reported |
| mkdir-qa-1 | command | not set | not set | 0.005227799s | 2026-12-18T15:19:46Z | 2026-12-18T15:19:46Z | not reported | not reported |
| render-qa-1 | command | not set | not set | 0.055339175s | 2026-12-18T15:19:50Z | 2026-12-18T15:19:50Z | not reported | not reported |
| qa-1 | opencode | claude-opus-5-5 | high | 0.133531466s | 2026-12-18T15:19:57Z | 2026-12-18T15:19:58Z | not reported | not reported |
| read-qa-checklist-1 | command | not set | not set | 0.078711245s | 2026-12-18T15:20:03Z | 2026-12-18T15:20:03Z | not reported | not reported |
| tracker-read-3 | command | not set | not set | 0.073391378s | 2026-12-18T15:20:07Z | 2026-12-18T15:20:07Z | not reported | not reported |
| engineer-2 | opencode | gemini-4-neon-high | high | 0.085998964s | 2026-12-18T15:20:22Z | 2026-12-18T15:20:22Z | not reported | not reported |
| read-engineer-checklist-2 | command | not set | not set | 0.213792925s | 2026-12-18T15:20:27Z | 2026-12-18T15:20:27Z | not reported | not reported |
| tracker-read-4 | command | not set | not set | 0.096787247s | 2026-12-18T15:20:31Z | 2026-12-18T15:20:31Z | not reported | not reported |
| mkdir-qa-2 | command | not set | not set | 0.008568346s | 2026-12-18T15:20:41Z | 2026-12-18T15:20:41Z | not reported | not reported |
| render-qa-2 | command | not set | not set | 0.230860528s | 2026-12-18T15:20:45Z | 2026-12-18T15:20:45Z | not reported | not reported |
| qa-2 | opencode | claude-opus-5-5 | high | 0.096516360s | 2026-12-18T15:20:51Z | 2026-12-18T15:20:51Z | not reported | not reported |
| read-qa-checklist-2 | command | not set | not set | 0.072978662s | 2026-12-18T15:20:55Z | 2026-12-18T15:20:55Z | not reported | not reported |
| tracker-read-5 | command | not set | not set | 0.062607614s | 2026-12-18T15:20:59Z | 2026-12-18T15:20:59Z | not reported | not reported |
| end | command | not set | not set | 0.002368468s | 2026-12-18T15:21:55Z | 2026-12-18T15:21:55Z | not reported | not reported |

QA rounds: 2
Failed items: round 1: AC2, DoD3; round 2: none
Fix rounds: 1
PRs merged: 2
Start: Ready To Work (implementation step ran)
Time to deployment review: 44.578829503s
QA round durations: round 1: 0.133531466s; round 2: 0.096516360s
End state: Done

Totals
- Elapsed wall-clock: 184.332106518s (1797607131.484750748 to 1797607315.816857266)
- Tokens: not reported [partial: 21 not reported, 0 cumulative]
- Tool calls: not reported [partial: 21 not reported, 0 cumulative]
```
