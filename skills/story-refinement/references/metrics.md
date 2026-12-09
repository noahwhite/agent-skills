<!-- GENERATED from shared/metrics.md by scripts/vendor_shared.py. Edit the source, then rerun the script. -->

# Run metrics

Read this when a skill's metrics switch is on.
This file is the single home for what a run collects, the summary template, and the independence and posting rules.
The consuming skill decides when the switch is on and where each figure is taken; this file decides what is recorded and how the summary is posted.

## What is collected

### One row per launch

Record one row per subagent or command launch that the facilitator or coordinator itself spawns, including each re-launch and the tracker-write preflight where the skill has one.
Round counters are not rows; they are listed separately under the extras below.

Each row has these fields, in this order:

1. **Role:** the role the launch filled.
2. **Runtime:** the role's configured `runtime` value; for a `story-to-done` role, the session runtime it was launched on, since that skill's arguments set only model and effort.
   The runtime is recorded as a data value; this file names no runtime's tools or paths.
3. **Model:** the model the launch ran on.
4. **Effort:** the reasoning effort the launch ran at, or `not set` where the role has none.
5. **Duration:** the wall-clock duration the facilitator or coordinator measures from timestamps it takes immediately before the launch and after the launch returns; it is derived from those same two instants the `Start` and `End` fields record, with no separate measurement.
6. **Start:** the UTC instant taken immediately before the launch.
7. **End:** the UTC instant taken when the launch returns.
   Each is a UTC timestamp in whole-second RFC 3339 form `YYYY-MM-DDTHH:MM:SSZ`, with no fractional seconds.
   The metrics file keeps recording both as epoch seconds exactly as the existing `start` and `end` record forms write them, and the renderer converts each recorded instant to this form by truncating to whole seconds.
   The `Start` and `End` cells are those instants shown to whole seconds, so Duration is never estimated from them.
8. **Tokens:** the token count the runtime's usage report returns for that launch.
9. **Tool calls:** the tool-call count the runtime's usage report returns for that launch.

A launch of a shell command that fills no configured role names what the command does as its role, records `command` as its runtime, and records `not set` for its model and effort; a spawned role, including one that runs a tracker-write preflight, records its own configured runtime, model, and effort.

What each runtime's usage report returns is in the "Read a subagent's usage (duration, tokens, tool calls)" row of `references/runtimes.md`, and for a shell-launched agent in its "Usage from shell-launched agents" rule.

### Figures

- Roles spawned inside a delegated role get no row; their usage counts only if the parent's figure is stated to include it.
- A figure the runtime does not return is `not reported`; it is never estimated or inferred.
- A figure the runtime returns only per step or per event, never as one figure for the launch, is `not reported`; summing the steps would infer it.
- A figure the runtime reports as one total for the launch's whole session, such as a session-level export total read after the launch, is one figure for the launch: the per-step `not reported` rule above does not apply to it, and it enters the run total once per launch.
  A resumed launch's session-level total also covers the earlier launches of that session, so it is `cumulative` under the rule below.
- A resumed role's figures are recorded as returned.
  A figure that is cumulative over earlier launches is marked `cumulative` in its row and is excluded from the run total unless the runtime separately reports a launch-scoped figure.

### Run totals

- The elapsed wall-clock runs from the recorded `invocation_start`, the UTC timestamp taken with a command right after the todo list is created, once the `metrics` switch resolved on, to `invocation_end`, a UTC timestamp taken with a command immediately before the closing message or closing report, or, where the skill composes the summary before that message, immediately before the summary is composed.
  A posted summary and the closing report therefore share one `invocation_end`, and the elapsed it reports excludes the post and its read-back.
  Elapsed is computed from those two recorded timestamps only, never from file, directory, or log times, and is never estimated.
  When `invocation_start` was not recorded, the elapsed wall-clock reads `not reported`.
  When `invocation_end` was not recorded, the elapsed wall-clock also reads `not reported`.
- Per figure (tokens and tool calls), the sum of the launch-scoped figures that were reported.
- A per-figure total with no reported launch-scoped figure reads `not reported`, never `0`.
- A total is labelled `partial`, with the count of launches not reported and the count excluded as `cumulative`, only when either count is non-zero.
- An invocation that performs no launch states `no launches`, the end state or stop reason, and `not applicable` for every per-figure total.

### `story-refinement` extras

- **Accept rounds:** the number of accept rounds run.
- **Pointing rounds:** one per blind value collection: Step 3, each split slice estimate under the Split rule, and each anchoring recovery re-run.
  A Step 4 basis-challenge round is not a blind value collection, so it is not a pointing round: its launches are the timed-launch rows, counted like every other launch.
- **Re-votes:** one per Step 4 re-vote.
- **Anchoring events:** the number of anchoring events.
- **Outcome:** one of: the recorded estimate; "refined, not pointed (<type>)" for an accepted Bug, Investigation or Spike; "not accepted" with the two-round cap for a Bug, an Investigation or a Spike; unpointed, which on the Step 4 residual variance rule is the variance stop that names the story and the derived values; split with the slice count, plus `needs input` for each slice that stopped unpointed; or the stop reason, including `needs input` on a denied tracker write, `missing valid value` on a Step 3 off-sequence stop, or the Step 4 unpointed variance stop.
- **Denied tracker writes fallback:** whether the denied tracker writes fallback was used.

### `story-to-done` extras

- **QA rounds:** the number of QA rounds.
- **Failed items:** the failed items per QA round.
- **Fix rounds:** the number of fix rounds.
- **PRs merged:** the number of PRs merged.
- **Start:** the state found at the start, and whether the implementation step ran.
- **Time to deployment review:** from the invocation's start to the coordinator's read-back confirming `profile.tracker.states.in_deployment_review`; `not applicable` when the implementation step did not run or the story never reached that state.
- **QA round durations:** each QA round's duration, which is its launch row's duration.
- **End state:** Done or the stop reason.

## Summary template

```text
Run metrics: <skill> <story key> - <end state or stop reason>

| Role | Runtime | Model | Effort | Duration | Start | End | Tokens | Tool calls |
|---|---|---|---|---|---|---|---|---|
| <role> | <runtime> | <model or not set> | <effort or not set> | <duration> | <start> | <end> | <tokens> | <tool calls> |

<one line per extra of this skill: name: value>

Totals
- Elapsed wall-clock: <elapsed> (<invocation_start> to <invocation_end>)
- Tokens: <sum> [partial: <n> not reported, <n> cumulative]
- Tool calls: <sum> [partial: <n> not reported, <n> cumulative]
```

The heading line names the skill, the story key, and the invocation's end state or stop reason.
Each launch gets one table row with the fields in the order above; a figure cell holds the number, `not reported`, or the number followed by `cumulative`.
Rows are listed in launch order, so the n-th row for a role is that role's n-th launch.
An extra with one value per QA round lists the values on its one line in round order, as `round 1: <value>; round 2: <value>`, with a `;` inside a value written as `\;`.
In a cell value, a `|` is written as `\|` and a line break as a space.
The bracketed `partial` note appears only under the condition in Run totals.
When the elapsed wall-clock is `not reported`, a timestamp that was not recorded reads `not recorded` in its place.
The `Start` and `End` cells show the launch's recorded instants as whole-second UTC timestamps (`YYYY-MM-DDTHH:MM:SSZ`); each absent timestamp reads `not recorded`, never an estimate.
Each row carries only its own launch's `Start` and `End`: rows pair by row label, never by role, so a resumed launch neither inherits nor overwrites an earlier launch's timestamps and overlapping launches that finish in a different order from dispatch keep their own values.
With no launches, the table is replaced by the line `no launches`, the elapsed wall-clock is still given, and each per-figure total reads `not applicable`.

## Independence

- Collected figures live only in one metrics file in the session's one scratch directory (the Scratch files rule in `references/runtimes.md`).
  Every skill passes each voter, engineer, and QA only its own per-role or per-story subdirectory of that directory, never the directory itself and never another role's files, so that no voter is handed another voter's votes or inputs.
- The metrics file is never named in any brief.
- The per-launch `Start` and `End` timestamps live only in the metrics file and the posted summary, and appear in no brief of any role (voter, reviewer, engineer, QA or other subagent).
- The poster the consuming skill names writes the metrics file and posts the summary: the facilitator for `story-refinement`, the coordinator for `story-to-done`.
- No brief and no voter-visible record contains this invocation's metrics or another role's figures from this invocation, other than the summary comment this invocation posts at its end.
  A summary comment an earlier invocation posted on the story is not a breach.

## Posting

- Subject to the ordering below, the summary is posted at the end of every invocation that reaches a permitted post, as one comment on the story, read back, and repeated in the closing report (the facilitator's closing message where the skill has no report).
- A resumed run is a new invocation and posts its own comment, except a resume in the same session after the owner authorizes the denied tracker writes fallback, which is the same invocation.
- If the post is denied or unavailable, the summary goes in the closing report with the denied write named, and no other tool or server is tried.
- The comment contains no secrets and no local or scratch paths.
  The template has no placeholder for a path.
- Whenever the invocation ends before a post is permitted, the totals and the stop reason go in the closing report and no post is attempted.

### `story-refinement` order

- The comment is posted only when no further voter round will run in this invocation, after the pointing, unpointed, or split record and every slice re-estimate.
- For a Bug, an Investigation or a Spike, which has no pointing record, the comment is posted after the refinement comment, every Accept round result comment and the triage writes are read back, on an accepted and on a "not accepted" outcome alike.
- On a stop before the pointing, unpointed or split record exists (for a Bug, an Investigation or a Spike, before the refinement comment exists), the comment is posted only after the three Stage 1 voter inputs are recorded and every voter context launched in the round that stopped has finished or stopped.
- Both are subject to the denied tracker writes fallback.
  While a tracker write is denied and the owner has not authorized the denied tracker writes fallback, no post is attempted.
- The comment is never posted while an anchoring recovery, its Step 3 re-run, or any Step 4 re-vote that follows them, is still to run in this invocation.

### `story-to-done`

- The coordinator makes no tracker write other than its summary comment: the delegated engineer and QA make their own writes, and failed QA items reach the engineer in the hand-back brief, never as a coordinator tracker write.
- The coordinator never sets the story state.
