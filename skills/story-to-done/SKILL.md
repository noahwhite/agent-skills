---
name: story-to-done
description: >-
  Drive one Linear story from implementation to Done: a senior-engineer subagent implements it through engineering-workflow and takes it to deployment review, then a QA subagent verifies it through qa-verification, and every item QA rules not met goes back to the senior engineer until nothing keeps the story from Done.
  Takes the story identifier plus optional model and reasoning effort for each role (defaults: each role's seat in the profile, effort high when the seat sets none; with neither, it asks).
  Use when asked to implement a story and see it through QA to Done (for example "story to done ABC-123" or "implement ABC-123, QA it, and fix until done, QA on <model> at max").
  Not for implementing without QA (use engineering-workflow), verifying a story without fixing it (use qa-verification), or staff-level triage, planning, and shadow adjudication (use persona-staff-engineer).
license: Apache-2.0
compatibility: Requires a runtime that can spawn subagents and set each one's model and reasoning effort, plus the linear CLI (schpet/linear-cli) with jq, or the Linear MCP server; and git and python3 with PyYAML>=6.
---

# Story to Done: implement, QA, fix until Done

You run the loop; you do not write the code or run the QA yourself.

## Arguments

`STORY_ID` is required: any Linear issue key (for example `ABC-123`).
Its team prefix is the team for every read and write this skill performs on or for that issue, and it need not equal `profile.tracker.team_key`.
If none was given, ask the user for one before doing anything else; never guess a story number.

Seven arguments are optional, given as `key=value` or in plain words ("QA on <model> at max" sets `qa-model` and `qa-effort`):

| Argument | Sets | Default |
|---|---|---|
| `engineer-model` | the senior engineer's model | `profile.story_to_done.engineer` |
| `engineer-effort` | the senior engineer's reasoning effort | seat effort (default high) |
| `qa-model` | the QA agent's model | `profile.story_to_done.qa` |
| `qa-effort` | the QA agent's reasoning effort | seat effort (default high) |
| `metrics` | whether the run collects and reports run metrics | `off` |
| `qa-round-cap` | the number of counted QA rounds after which the loop stops and asks the user | `3` |
| `nested` | whether the spawner started this run as a subagent | `no` |

- An argument left out takes its default.
- Effort is one of `low`, `medium`, `high`, `xhigh`, or `max`.
- If a value is ambiguous (an unknown model, an effort outside that list), ask the user; never guess.
- After step 0 creates the todo list, map each model and effort to your runtime with `references/runtimes.md`.
  If the runtime cannot run that exact model or effort level, stop and say so; never substitute another model or level.
- `metrics` is given as `metrics=on` or `metrics=off`, or in plain words: "with metrics" and "metrics on" mean on, "without metrics" and "metrics off" mean off; ask the user about any other phrasing about metrics; never guess.
- Resolve `metrics` before step 0 creates the todo list; it sets no model or effort.
- With `metrics` off or omitted, read no metrics reference, collect no figure, create no metrics file, post no metrics comment, and add no metrics content to any brief, report, todo list, or tracker write, other than the `metrics: off` line.
- `qa-round-cap` is given as `qa-round-cap=<n>` or in plain words about capping QA rounds ("cap QA at <n> rounds" and "stop after <n> failed QA rounds" mean <n>); `python3 <skill dir>/scripts/qa-round-cap.py validate qa-round-cap=<n>` exits 2 unless <n> is a positive integer; run step 4's `arm` once, before the first step 3.
- Ask the user about an invalid value and about any other phrasing about the cap; never guess.
- Resolve `qa-round-cap` before step 0 creates the todo list; it sets no model or effort.
- `nested` is given as `nested=yes` or `nested=no`, or in plain words: "you are running as a subagent" means yes, "you are the top-level session" and "you are not running as a subagent" mean no; ask the user about any other phrasing about nesting, "not nested" and "non-nested" included; never guess, and if nobody can answer, stop and report.
- Resolve `nested` before step 0 creates the todo list; it sets no model or effort.
- Never infer nesting from the environment, the tool list, or a failed handback.
- The spawner states `nested=yes` because a background role launched by a subagent may report to the root session instead of the launcher.
- With `nested=yes`, every other launch or resume of a role you make, such as step 0's read-back resume, step 4's continuation of the QA agent, and a resume under `references/interim-handbacks.md`, is also made in the foreground.
- With `nested=yes`, once seat resolution has decided each seat's launch, stop and report before any role is launched when a seat launches as a subagent and `references/runtimes.md` gives a nested coordinator no foreground subagent launch on that runtime; the check covers every seat this run launches - the engineer seat, the QA seat, each gate seat, and the review of record's reviewer and adjudicator seats alike - and a `command` or `codex` seat is a process you wait on and never needs one.
- `nested` sets only the launch mode, or that stop: briefs, role rows, and metrics rules are identical with `nested=yes` and `nested=no`.
- Write the four resolved model and effort values, the `metrics: on|off` line, the `qa-round-cap: <n>` line, and the `nested: yes|no` line at the top of your todo list and in the closing report of every end state (the step 5 report, or the report made at any stop, including one before step 0).
- The one exception: a stop while an ambiguous `nested` value is unanswered reports `nested: unresolved` in place of `nested: yes|no`.
- End a report that ends the job (the step 5 report, or a failed or terminal stop) with `report: final` as a bare line on its own, with no list marker, emphasis or backticks and nothing else on that line; a `needs input` stop or any other question or pause to the owner never carries that line, and neither does any other message; the todo-enforce hook (`scripts/todo-enforce.py`) recognises a final report by that line.
- In that report, name each todo item left open on a line with `not done`, its `#<id>` and the reason (for example `#4 not done: the owner runs AC7`), in the same text block as the `report: final` line, which closes the message with nothing after it; the hook reads only that last text block and holds the report back while an open item is not named that way.
- Write the `path: <value>` line step 1 selects in the same two places, as `path: unresolved` until step 1 selects it, including in the end-state report of a run that stops before then.

### Seat resolution

The engineer seat is `profile.story_to_done.engineer` and the QA seat is `profile.story_to_done.qa`, read from the profile the chain in [references/profile.md](references/profile.md) selects (Find the profile), right after step 0 creates the todo list and before step 1.
A value not yet resolved is written as `unresolved` wherever the four values are written.

- Each value resolves on its own: the explicit argument, else the seat's field (`model` for a model, `effort` for an effort), else, for an effort only, `high`; a model has no default.
- An explicit argument overrides the seat field by field: it replaces only the value it names, and the seat's other fields still apply.
- When a seat argument is absent and the profile yields no usable value for it (no profile, no `profile.story_to_done` object, no `engineer` or `qa` entry, or an entry with no `model`), stop before spawning either role and ask the user for that seat's model and effort, asking only for the values the arguments left unset and the profile does not supply.
  The `high` effort default never answers that question: it applies only to a seat whose model resolved.
  A caller-supplied argument is used even when the seat entry is absent.
  Never fall back to a model id written in this skill, and never probe or fall back across a list of model ids.
- The seat's `runtime` decides the launch.
  `claude-code` or `opencode` is a subagent of that runtime, and no entry at all, when the arguments supply its model, is a subagent of your own runtime.
  A seat entry with no `runtime` is not a usable seat (the profile schema requires one): stop before either role is spawned and say which seat and why.
  `command` or `codex` is a separate process launched by the shell-launched agents rule in [references/runtimes.md](references/runtimes.md); for `command`, fill `{model}`, `{effort}`, `{prompt_file}`, `{output_file}` and `{session_title}` in its `command` with the resolved model, the resolved effort, the brief's file, the file it hands back in, and a title unique to the launch.
  Wherever steps 2 to 4 say to spawn or resume a subagent, a `command` or `codex` seat is instead a new launch of that process with the same brief as its prompt file.
  Both roles write files, commit, push and call the tracker, which the `codex` base command's `-s read-only` sandbox forbids and `-s workspace-write` (no network) cannot do either, so a `codex` seat launches with `-s danger-full-access` in place of `-s read-only`, under every condition that rule sets for that flag; when the profile or an overlay does not record the operator's outer-sandbox confirmation that rule requires, stop before either role is spawned and say which seat and why.
  A seat whose runtime you cannot launch, such as an `opencode` seat under another runtime, stops the skill before either role is spawned: say which seat and why.
- Never put an unchecked value into a shell command.
  Before a `command` or `codex` launch, check every value it fills: the model must match `^[A-Za-z0-9][A-Za-z0-9._:/@-]*$`, the effort must be one of the five levels, the session title is `story-to-done-<STORY_ID>-<run>-<role>-<n>` (`<run>` is the last path component of this run's scratch directory, which `mktemp -d` made unique, `<role>` is `engineer` or `qa`, and `<n>` counts that role's launches in this run) and must match `^[A-Za-z0-9][A-Za-z0-9._-]*$`, and each file path must match `^/[A-Za-z0-9._/-]+$`.
  A value that fails its check stops the skill before that launch: say which value and why; never escape, trim or rewrite it.
  Fill a `command` template by the shell-launched agents rule, with `model=AGENT_MODEL effort=AGENT_EFFORT prompt_file=AGENT_PROMPT_FILE output_file=AGENT_OUTPUT_FILE session_title=AGENT_SESSION_TITLE`, and pass each value as its own argument in the `codex` base command, with the effort as its `-c model_reasoning_effort=<effort>` flag.
- Running a `command` seat runs shell text the profile supplies.
  Right after seat resolution and before step 1, if either seat resolved to `runtime: command` and the user has not confirmed in this conversation that the selected profile is trusted, show the user the profile path and each such seat's `command` text and ask once whether to run them.
  A yes covers every launch of those seats, with that `command` text unchanged, for the rest of the run; a no stops the skill before either role is spawned.
  The confirmation is about running that text, not about the four values, and resolving the four values never asks it.
- One resolved seat serves its role in every round, unchanged: the senior engineer goes back to it for each fix round, and each new QA round spawns a new agent on it.
  A `command` or `codex` seat is never resumed: step 4 hands the senior engineer's failed items to a new launch on the same seat with the step 2 brief, and step 4's continuation of a QA round is a new launch on the same seat as that section says.
  A step 0 read-back resume of such a seat is one the runtime cannot make.

These seats reuse the refinement seat pattern of `profile.refinement`, with four differences: no `family` field and no rule that the two seats sit on distinct families; an explicit argument overrides the profile field by field; one resolved seat is reused unchanged in every round, with QA respawned on the same seat; and a `command` seat launches by the shell-launched agents rule rather than as a resumed subagent.

## Coordination

In a top-level run, the session that loaded this skill is the coordinator: it coordinates the workflow by launching each workflow seat on that seat's resolved runtime, and moves the workflow between the roles.

A workflow seat is a role this workflow launches: the senior engineer, the QA agent, each pre-PR gate phase runner, and the arbiter. The senior engineer and the QA agent run as a subagent or as a shell-launched process on their resolved runtime, under the seat resolution rules above. The gate phase seats are the existing `profile.review.pre_pr` entries (sweeper, hunter, arbiter); this skill adds no seat and no profile key. Each gate phase runner and the arbiter launches under the rules the skill owning its phase sets, on the entry's own runtime, model and command; the trust confirmation, the codex sandbox flag and the placeholder set of the seat resolution rules above govern the two role seats only, and a gate seat's launch never takes its sandbox, trust or placeholder rules from them.

The coordinator launches each pre-PR gate phase and the arbiter, each on its own seat, using capabilities available today; the pipeline script's existing single-phase invocation is one option. The senior engineer runs no pre-PR gate phase and no arbiter; the coordinator supplies the engineer with the gate's report for the head under review, as `engineering-workflow` step 4 states.

The coordinator records each gate's result in the `## Arbitration ledger` against the head under review: one `arbitration` entry per accepted arbitrate phase, whose report cell is the retained per-round report; the sweep and hunt results are that round's inputs and get no rows of their own. The coordinator keeps the ledger it writes for the story branch, attaches those rows to the PR opened from that branch's head, and treats an engineer handback's ledger only as a check against its own copy, never as a replacement. It returns valid gate findings to the senior engineer as fixes through the step 2 gate-ready channel: the gate's report and the held ledger for the head go back to the engineer on its seat, and every new head the fixes produce is handed back as `gate-ready` again and gated again.

The coordinator is the sole writer of the pre-PR gate and arbiter rows in the `## Arbitration ledger`: the senior engineer returns the ledger it was given unchanged and adds no arbitration rows. The coordinator runs the gate's re-gate base: the first gate of the story passes `--base origin/<integration branch> --story-base origin/<integration branch>`, a re-gate after a fix must pass `--delta --story-base origin/<integration branch>`, and when `--delta` exits 12 because no accepted run is an ancestor of HEAD (usually after a rebase onto a moved base) the re-gate must pass `--base origin/<integration branch> --story-base origin/<integration branch>`, a full review the script never falls back to by itself (`adversarial-review-pipeline`, "Delta re-gate and reuse"). The launch that runs the arbitrate phase passes `profile.review.pre_pr.arbiter.model` verbatim to `--model`, and the entry's name to `--agent`.

No role the coordinator launches acts as coordinator: each role does only its own work under the brief this skill gives it. Only the coordinator launches agents and orchestrates them: the root session in a top-level run, or with `nested=yes` the subagent the spawner started with this skill. The coordinator launches each agent and passes each report to the role that needs it: the workflow seats, each pre-PR gate phase, the arbiter, the review of record's reviewer and adjudicator, and the QA evidence PR's reviewers are all launches of the coordinator. No role the coordinator launches launches, resumes or orchestrates any agent, model or reviewer process.

## Read first

Step 0 creates the todo list before any file below is read.

- [references/profile.md](references/profile.md) - find the profile and this skill's overlay right after step 0 creates the todo list.
- [references/runtimes.md](references/runtimes.md) - maps todo list, subagents, model and effort, scratch directory and asking the user to your runtime.

Read each of these at the step that needs it:

- [references/todo-tracking.md](references/todo-tracking.md) - step 0, and every subagent brief.
- [references/linear.md](references/linear.md) - steps 1, 4, and 5: the status lifecycle and never done on merge alone.
- [references/code-review.md](references/code-review.md) - steps 2 and 3: what a clean, neutral delegated engineer and QA agent may and may not be told.
- [references/secrets.md](references/secrets.md) - its rules go into every brief.

Where this file and a capability file disagree, the capability file wins.

## Kickoff prompt

For an orchestration-heavy run - one that spawns a senior engineer and at least one QA agent - Lite mode plus the 12-minute batched-poll cadence is the default, and [assets/kickoff-prompt.md](assets/kickoff-prompt.md) holds the caller prompt that starts it.

## Brief authoring

A brief carries facts, constraints and permissions.
Its facts come from the story and the run, never from a role's skill.
Each constraint and permission in it is scoped to the role it is written for and quoted from the skill that governs that role.

- A brief constrains only the agent it is written for.
  A constraint taken from the coordinator's own persona is never restated as a rule for a role.
  Any boundary carried into a brief is quoted from its source with `path:line` rather than paraphrased.
- A prohibition is admissible only when it names the actor it binds and the skill text it comes from.
  "Never reword an acceptance criterion" labels the admissible case, because its source names the actor it binds and the text it forbids; "never edit the DoD text" is not admissible, because ticking a box edits DoD text.
  The actor is "An implementing engineer" at `skills/engineering-workflow/references/linear.md:189`, and the text it forbids is "never rewords an AC" at `skills/engineering-workflow/references/linear.md:189`.
- Every role brief names what the role may do as well as what it may not: it ticks the boxes it verified, moves the states its skill assigns, opens its own PR, and posts the review of record.
  Each permission is quoted from the skill of the role the brief is written for, with its `path:line`.
  The tick wording is "Tick the boxes you verified." at `skills/qa-verification/SKILL.md:170`, and the record a tick writes is "Ticking the Acceptance Criteria and Definition of Done checkboxes in the description is the completion record." at `skills/qa-verification/references/linear.md:45`.
  The senior engineer's state move is "Move an issue to in progress the moment its branch is created, before writing code." at `skills/engineering-workflow/references/linear.md:40`; the QA state move is "Once every AC and DoD item is ticked and verified in the environment, move the issue to done." at `skills/qa-verification/references/linear.md:39`.
  The senior engineer opens the integration PR only on the terms its skill sets, "Open a PR only once the branch is cleanly based on its target." at `skills/engineering-workflow/references/github.md:78`.
  The QA agent ships the evidence PR when the project keeps in-repo evidence, "Ship it through the normal branch and PR flow in `references/github.md`, signed when `profile.git.signed_commits` is true, and verify the signature after pushing." at `skills/qa-verification/SKILL.md:142`, and skips it otherwise, "If `profile.qa.evidence_dir` is unset, the project does not keep in-repo evidence; skip this step and say so in the report." at `skills/qa-verification/SKILL.md:138`.
  The senior engineer's review of record reads "Post the review of record on the PR as one PR review" at `skills/engineering-workflow/SKILL.md:237`; the QA agent's reads "post the review of record on the PR" at `skills/qa-verification/SKILL.md:155`.
- The completion tick is the product owner's acceptance record, and the current skills delegate it to the agent that observed the behaviour, so a brief may qualify the tick but may never remove the permission.
  This changes no ownership: the product owner remains the authority on criteria, scope, estimates and closure.
- A role that finds a brief contradicting its skill reports the conflict and stops.
  The coordinator escalates it to the owner, and neither resolves it silently in either direction.

The coordinator applies these rules to every list item it carries from step 2 or step 3, and to any rendered draft of them, before dispatch.
The linear and github citations name copies that `scripts/vendor_shared.py` generates from `shared/linear.md` and `shared/github.md`.

## Metrics

Only when `metrics` is on, read [references/metrics.md](references/metrics.md) right after step 0 creates the todo list: it is the single home for what a `story-to-done` run collects and reports, and this file does not restate it.

The run rules for a `metrics=on` run - where the figures live, timed launches, extras, the start form, the command wrapper, the end form, the summary post, and the closing report - are in [references/metrics-protocol.md](references/metrics-protocol.md); read it with the runtime's file-read tool, which launches nothing, together with `references/metrics.md`, after step 0 creates the todo list and before the first command is launched.

- **Usage:** Each launch's Tokens and Tool calls are read as the "Read a subagent's usage" row and the "Usage from shell-launched agents" rule in [references/runtimes.md](references/runtimes.md) state; this section states no usage formula of its own.

- **Start and End:** Each launch's `Start` is taken immediately before the launch and its `End` when the launch returns; the summary shows each as a whole-second UTC timestamp (`YYYY-MM-DDTHH:MM:SSZ`), in the field order [references/metrics.md](references/metrics.md) defines.

With `metrics` on, launch no command before the start form, not even to read a file or list a directory, except the scratch-directory creation that the step 0 checklist fallback needs when no todo tool exists, whose directory the start form then uses; after step 0 creates the todo list, read this skill's references and the profile with the runtime's file-read tool, which launches nothing.

## 0. Track everything on a todo list

Create the todo list as your first action, before you read any reference, the profile, or an overlay.
The only actions before it are the ones Arguments orders before step 0: resolving the arguments, asking the user about a missing story ID or any ambiguous value.
With no todo tool, compose the primary-session checklist first; only placing its file may then create its scratch directory when it does not exist yet and, when the runtime's scratch base is `profile.workspace.scratch_dir`, read that one key, and no other profile content is read before the checklist file exists.
Create it from this file alone as a bootstrap list: one item per file Read first names, including the profile and overlay those files locate, then one item per step 1 to 5.
After reading `references/todo-tracking.md`, expand the list to the seed items below, at the granularity that file requires, before your first investigation, edit, command, or delegation, and add the items that need the story or the profile as soon as they are known.
Seed it with at least: read the story state, spawn the senior engineer, each check on its checklist until it hands back, the checklist read-back at each handback with each subagent's read-back resume count, read back the deployment-review state, each QA round, each read-back of QA's state, each failed item handed back, each fix round, and the final state read-back.
With `metrics` on, seed two more items: collect the metrics figures; then post the metrics summary on the story and read it back before giving the summary in the closing report.
Add an item for each new round as it starts; mark each done once its outcome is observed.
An interim handback from the senior engineer or a QA agent is classified first, before the checklist read-back below, under [references/interim-handbacks.md](references/interim-handbacks.md).
So is an unnamed waiting handback as that reference defines it, which never reaches the read-back or spends its resume cap.
Every subagent brief requires a checklist file in that subagent's own subdirectory of the scratch directory; read it from there and mirror it into your list whenever you check on the subagent.
When a senior engineer or QA agent hands back, read that subagent's checklist file before acting on the result; a missing or unreadable checklist counts as open items.
If items remain open with no stated blocker, resume that subagent with "Your checklist still has open items. Continue with them; if one is blocked, say what blocks it", at most twice per subagent, and then record the remaining items in your report and continue with this skill's existing step logic.
An open item the handback itself names, with what it waits on or who owns it, has a stated blocker.
The tracker state remains the record of completion; the checklist is never evidence that work is done.
A read-back never overrides the tracker state: after a read-back resume, the next step reads the state again and acts on it.
If the runtime cannot resume the subagent, record the open items and continue with this skill's existing step logic; spawn no new subagent for the read-back.
A read-back resume of the QA agent happens before step 4 handling, carries no verdict, does not increment the round count, and has a cap separate from step 4's "once per observed change to the remainder".
The items QA's handback names as outstanding with what they wait on or who owns them go to step 4's classification and never to a read-back resume, so a mixed remainder is reported and stopped as step 4 says; a read-back resume of QA applies to every other open checklist item, including one the handback names with no stated blocker.
With `metrics` on, each read-back resume is its own launch row.
If your todo tool is unavailable, use the primary-session checklist fallback in `references/todo-tracking.md`; never block.

## 1. Read the story and pick the starting point

Read the story and its state with the `linear` CLI, or the Linear MCP server if it fails.
When the team of `STORY_ID` differs from `profile.tracker.team_key`, confirm each state name below on that team before comparing against it, under the differing-team rule in Team resolution in [references/linear.md](references/linear.md).

- `profile.tracker.states.done`: report that there is nothing to do and stop.
- `profile.tracker.states.blocked`, `profile.tracker.states.canceled`, or `profile.tracker.states.duplicate`: report the state and stop.

Otherwise select the run's path before any role is spawned.
From inside the target repository, run `python3 <skill dir>/scripts/select-path.py --title='<story title>'`, where `<skill dir>` is the absolute directory your runtime loaded this skill from.
Add `--label='<name>'` for each label name the story carries as read from the tracker, under the differing-team rule in [references/linear.md](references/linear.md) "Team resolution"; the script compares names only.
Write each `'` inside the title or a label as `'\''`, so the shell expands nothing in either.
In every state that routes to step 2 or step 3 below, add `--recorded-path` with the value of the latest `engineering-workflow` step 12 note line whose whole text is exactly `path: spike`, `path: no-deployment` or `path: deployed`, whenever such a step 12 note exists, and add nothing otherwise, so a reopened story, spike included, keeps its path.
The script prints one line, the path or an `ask:` line, and exits 0; any other exit status is no path: stop and report its stderr line.
On an `ask:` line, ask the user, accept only `spike`, `no-deployment` or `deployed` as the answer, which is the path, and spawn no role until answered.
Never infer a path from prose, and read one only from an exact `path:` line as above.
When a spawned role's handback reports an `ask:` line, stop, and quote that line in the report of that end state with the `path: <value>` line, `<value>` being the path this step selected.
Report `path: unresolved` only for a run that stops before this step selects a path, in this step or an earlier one; in this step that is an `ask:` line the user does not answer with one of the three values, or exit 16 or any other nonzero exit status.
The selected path governs the whole run.

Then pick the starting point:

- `profile.tracker.states.in_deployment_review`: implementation already reached deployment review; go to step 3.
- Any other state: go to step 2.

Do not triage the story yourself; `engineering-workflow` does, including the Definition of Ready.

## 2. Senior engineer: implement to deployment review

Before you spawn the senior engineer, fetch the base the branch rule in `references/github.md` selects (`<profile.git.integration_branch>` by default) with the explicit refspec `git fetch origin +refs/heads/<base>:refs/remotes/origin/<base>` and, when the story has no unmerged story worktree and no open PR, run `git worktree add --no-track -b <branch> <absolute path> origin/<base>` to create the story worktree on a new story branch cut from that base, `<branch>` being a name the branch-naming rule gives that no local or remote branch already carries, per the branch and worktree rules in `references/github.md`; the branch has no upstream until its first push, `git push -u origin <branch>`.
A later PR for the same story, opened after an earlier one merged, gets a fresh worktree under the existing worktree rule in `references/github.md`, which you create the same way and name in the `worktree:` line of every later brief, including the brief or message with which step 4 resumes or relaunches the senior engineer, and the hand-back reports its path too.
A story with an existing unmerged story worktree or an open PR reuses that worktree or its branch and names it in the `worktree:` line, per the existing PR or branch rule in `references/github.md`: with an open PR, the branch reused is that PR's head branch, and an existing story worktree is named only when it holds that branch; with no open PR, name an existing story worktree whose branch has not merged and create nothing; when no worktree holds the open PR's head branch, fetch it with `git fetch origin +refs/heads/<branch>:refs/remotes/origin/<branch>` and run `git worktree add --no-track -b <branch> <absolute path> origin/<branch>`, or `git worktree add <absolute path> <branch>` when a local branch of that name exists, to create the story worktree on that branch; with an open PR, before every spawn or resume, stop and report instead when `git -C <absolute path> rev-parse HEAD` differs from the PR's `headRefOid` from `gh pr view`, and never fetch into, merge into or reset that worktree, since reconciling its commits with the PR is the engineer's work; a branch whose PR merged is never reused, so a later PR gets the fresh worktree above.

When the story already has a PR, put the `## Arbitration ledger` you hold for each of its PRs into the brief.
When you hold no ledger for a PR that has earlier rounds, stop and report the missing ledger before you launch the engineer again.
Spawn a clean, neutral subagent on `engineer-model` at `engineer-effort`, and brief it as a senior engineer working this story.
With `nested=yes`, make this launch in the foreground, so the call returns the engineer's handback to you; with `nested=no`, make it in the runtime's default mode.
The engineer and the QA agent launch no agent and orchestrate none, so the nesting rule binds only the launches you make; the stop in Arguments above already covers every seat this run launches.
If a seat cannot launch, stop and say so.
The brief carries facts and constraints, never your expectations about the outcome.
It must include:

- The story identifier.
- The line `path: <value>`, whose whole text is exactly that, `<value>` being the path step 1 selected, so the role never reselects the path.
- The line `worktree: <absolute path>`, whose whole text is exactly that, `<absolute path>` being the story worktree you created or reused, distinct from the `path: <value>` line.
- An instruction to load and follow `engineering-workflow` for the whole story, from triage, fixing the pre-PR gate's findings and the PR to `profile.git.integration_branch` to the merge per `profile.review.merge_owner`, the deploy, and the move to `profile.tracker.states.in_deployment_review`.
- The gate handback: when you reach `engineering-workflow` step 4, stop there and hand back `gate-ready` with the full head SHA, the worktree path and the base ref `origin/<integration branch>`; open no PR. The coordinator resumes you, or relaunches you on your seat, with the gate's report for the head under review; that report is the gate's output (`engineering-workflow` step 4). If the report carries findings the arbiter ruled valid, fix them, prove the fixes with the real-check rule, commit the new head in your worktree, and hand back `gate-ready` for that head again; open no PR and run no gate phase yourself. When the report you were resumed or relaunched with carries nothing to fix, you continue with the PR, the review of record, the merge, the deploy, and the move to `profile.tracker.states.in_deployment_review`. Any commit you make after the gate converged and before you open the PR, a rebase or a lint fix included, is handed back as `gate-ready` for that head the same way, so no changed head reaches the PR without a converged gate.
- What to hand back: the story state, each PR link, the head SHA each PR's review of record covered, the merged commit, and the environment and deployed build it verified; or, if it stops, that it is blocked and why; a missing arbitration is never clean or converged.
- That the hand-back also returns each worktree path it worked in.
- The arbitration ledger: the handback, and every later handback including each fix handback, carries for each PR a section headed `## Arbitration ledger` that holds a Markdown table whose header row is `| round | kind | head | engineer | reviewer agent | reviewer model | report |`, or the single line `No rounds yet.` when the PR has no round or the handback has no PR.
- A round is one arbitration (the `adversarial-review-pipeline` arbitrate phase accepted by the script) or one escalation verification (the verifier pass of the gated two-lens loop in the Escalation section of `engineering-workflow`, run on `profile.review.pre_pr.arbiter`) of one head; a re-run at an unchanged head is a new round, and any changed head, whether from a step 4 fix, a rebase, a merge or a force-push, starts a new round. The ledger has one entry for every round run on that PR, including every QA-triggered fix round, with a `kind` of `arbitration` or `escalation-verification`, and its rounds are numbered contiguously from 1 per PR.
- The handback names, per PR, the absolute directory that holds the retained per-round reports (`<git common dir>/adversarial-pipeline/arbitration-rounds`, where `<git common dir>` is the output of `git rev-parse --path-format=absolute --git-common-dir`).
- When the brief carries a ledger, return its entries unchanged and add no arbitration rows: the coordinator is the sole writer of the pre-PR gate and arbiter results and records each changed head's result as the next entry, so no new-head review or verification is waived.
- Keep working until everything the brief asks for is done, and only stop to ask when you can't go on without the coordinator or before a risky step. The stop this brief already defines still holds: if you must stop, hand back blocked and say why.
- The real-check rule: report a change done only with the output of a real check that exercises it (tests, type-checker, build, the changed command, or for infrastructure a plan or dry run against the target); a syntax-only check, or a check that failed to start, does not count. Install declared dependencies only with the project's own package manager and lockfile, never with sudo or the system package manager. If no real check can run, the report names the check not run and why.
- When the work in the brief is done, stop and report. Don't add features, tests, files, docs or refactors the brief or the story's acceptance criteria don't call for. The tests the real-check rule needs are called for by this brief.
- The proportionality rule: each fix is the smallest change that satisfies the finding or criterion it answers, with no test scaffolding, harnesses, or extra checks beyond it; code commentary stays only where the why is non-obvious.
- Don't start review or hardening rounds. You run no pre-PR gate phase and no arbiter, and you launch no agent, model or reviewer process and orchestrate none: the coordinator launches each pre-PR gate phase and the arbiter on its own seat, and the review of record's reviewer and adjudicator on their `profile.review` seats. When a step needs a review the coordinator runs, hand back `review-ready` with the full head SHA; the coordinator supplies the report.
- The merge rules: a review of record binds only to the exact head it reviewed, so any change to the head, including an update-branch, needs a delta review posted before merging; every merge must run the merge guard in `references/code-review.md` and carry the reviewed full head SHA as the expected-head condition (on GitHub, `gh pr merge <n> --match-head-commit <full reviewed SHA>`).
- The engineer never does pre-PR arbitration (`adversarial-review-pipeline` Phase 3, `engineering-workflow` step 4 Verify stage) or rules a finding valid, invalid or accepted risk or the gate converged (applying the gate's scope guard is not arbitration), and fixes what QA ruled not met or the adjudicator ruled valid, except what `references/code-review.md` (Handling findings) files or records, without overturning those rulings; a separate clean, neutral arbiter on `profile.review.pre_pr.arbiter`, independent of engineer and coordinator, arbitrates every head.
- The scope rule: the engineer never changes an acceptance criterion on any story ([references/linear.md](references/linear.md) "Acceptance criteria and scope"). Code never carries skips, pending lists, or exemptions keyed on another story landing later (for example "skip if directory X is absent" or an exemption entry naming another tracker story's key). A story that needs another story's artifact is blocked by that story; a guard spanning several stories' files belongs in a story blocked by all of them. The only exceptions allowed are permanent exemptions that depend on no other story and carry a why note; that allowance covers test, lint, and build exemptions and does not relax "Do not hide failures". For both rules the only two exits are a "Refinement proposal (not an AC)" or reporting the story blocked, as that section states.
- The git rule: run every commit-creating git command with the git identity already configured and, when `profile.git.signed_commits` is true, the signing already configured; never pass `-c user.name`, `-c user.email`, `--author`, `GIT_AUTHOR_*` or `GIT_COMMITTER_*`, never write `user.name` or `user.email` with `git config`, and when signing is on never pass `-c user.signingkey`, `-c gpg.*` or `-c commit.gpgsign`; a missing identity, a failed signing check or a pushed commit whose `.commit.verification.verified` is false is a configuration fault, so stop, do not override per command or write git config, make no further commits, and report it to the user.
- The secrets rule (never write secrets to files or argv) and the attribution rule from `profile.git.ai_attribution`.
- The shell rule: run each shell step as one simple command with literal values; never assign a variable and use it in the same command (`W=<path>; git -C $W ...`) - write the literal path; never feed a `$(...)` result into a later argument of the same command - run the inner command as its own call and use its literal output in the next call; and never prefix a command with an inline `VAR="$SECRET"` assignment - rely on the credential the session environment or the tool's own credential configuration already provides (for `gh`, its stored auth), and never set a credential per command.
- A handback that is neither final nor blocked and is waiting on your own work names what it waits on, where you read its state, and when you expect it to finish.
- Its own subdirectory of the scratch directory, `<scratch>/senior-engineer/`, which you create and hand it in place of the scratch directory itself, never another role's files.
- A "Track your work" paragraph: before starting, write a fine-grained checklist file at the full path you give it in that subdirectory (`<scratch>/senior-engineer/senior-engineer-todo.md`, `- [ ]` and `- [x]` items, one per slice step, test, gate round, review round, remediation, deploy, verification, and wait, the current step marked `(in progress)`) and update it at every step.

On `deployed` the brief is the list above.
On `no-deployment`, its hand-back item asks for the merged commit in place of the environment and deployed build.
On `spike`, it also says that the steps from the PR through the merge run only when the spike changes a tracked file, and its hand-back item asks for each deliverable's link, with its commit when one exists, in place of the environment and deployed build.

This skill assigns merge approval to no manager, so `engineering-workflow`'s own merge rules apply.
Let the senior engineer do the engineering; do not pre-empt its choices.
The engineer never does pre-PR arbitration (`adversarial-review-pipeline` Phase 3, `engineering-workflow` step 4 Verify stage) or rules a finding valid, invalid or accepted risk or the gate converged (applying the gate's scope guard is not arbitration), and fixes what QA ruled not met or the adjudicator ruled valid, except what `references/code-review.md` (Handling findings) files or records, without overturning those rulings; a separate clean, neutral arbiter on `profile.review.pre_pr.arbiter`, independent of engineer and coordinator, arbitrates every head.

An interim handback goes to [references/interim-handbacks.md](references/interim-handbacks.md) before the step 0 checklist read-back and every check below; any other handback continues here.
An unnamed waiting handback, as that reference defines it, goes there too and does not continue here.
A `gate-ready` handback is its own handback class, neither final nor blocked: it is handled here and does not go to the step 0 checklist read-back or the checks below. The worktree a `gate-ready` handback names is the story worktree only when it is the one you created or reused for this story and named in the `worktree:` line of the brief or resume message that launched the engineer for this head, the step 2 brief or a step 4 brief or message alike; stop and report if the handback names any other path. Fetch the base with the explicit refspec, then check that the handback's base ref is `origin/<integration branch>` and that `git -C <worktree> rev-parse HEAD` equals the full head SHA the handback names, where `<worktree>` is that story worktree, since the pipeline gates that worktree's HEAD, and stop and report if either check fails. Write one `--spec` file for the story branch before the first gate and pass the same file to every gate of the story, run the pipeline's Phase 0 `preflight` against the worktree before any phase, then launch each pre-PR gate phase and the arbiter on its `profile.review.pre_pr` seat with `--repo <worktree>` against the head the handback names, recording each accepted arbitrate result in the `## Arbitration ledger` against that head, one `arbitration` entry per accepted arbitrate phase, and the sweep and hunt results getting no rows of their own, and launch the senior engineer again with the gate's report and the `## Arbitration ledger` you hold for the story branch, even before a PR exists; a `command` or `codex` seat is a new launch with a new brief, the brief or resume message that launched the engineer for this head plus the gate's report and the held ledger for the named head, and a subagent seat is resumed. When a gate seat cannot launch, stop and report blocked, and treat the missing arbitration as never clean. Valid findings in the report go back to the senior engineer as fixes, and each new head is gated again, as a `--delta` re-gate. The pipeline allows one bounded re-verify round after the fixes, and "More than one is the escalation below, not more rounds of this gate" (`skills/adversarial-review-pipeline/SKILL.md:355`). When a condition in the pipeline's "Escalation: the two-lens loop" section holds - "the re-verify round finds a new Critical or High" (`skills/adversarial-review-pipeline/SKILL.md:361`), "the diff is security-, migration-, concurrency- or deploy-path-shaped" (`skills/adversarial-review-pipeline/SKILL.md:362`), or "this gate hit its bound with unresolved Critical or High findings" (`skills/adversarial-review-pipeline/SKILL.md:363`) - the coordinator runs the `engineering-workflow` two-lens loop itself, never over a head the pipeline already ran ("Never run the loop and this gate over the same head" at `skills/adversarial-review-pipeline/SKILL.md:365`): a trigger that fires after the pipeline ran on a head is met by fixing that head's findings onto the next head and running the loop there, and the diff-shape trigger is checked before the pipeline launches on that head. The loop is capped at 2 rounds ("Cap the loop at 2 rounds." at `skills/engineering-workflow/SKILL.md:133`), and each of its roles runs on its own `profile.review.pre_pr` seat (`skills/engineering-workflow/SKILL.md:139-142`): the correctness lens on `profile.review.pre_pr.hunter`, the simplicity lens on `profile.review.pre_pr.simplicity_reviewer`, the verifier on `profile.review.pre_pr.arbiter`, and the fix stage either launched on `profile.review.pre_pr.fixer` or handed to the senior engineer as fixes - that hand-off is a choice between enabled seats, and a disabled simplicity reviewer or fixer blocks the escalation rather than skipping it ("A disabled simplicity reviewer or fixer blocks the escalation rather than skipping it" at `skills/engineering-workflow/SKILL.md:144`); the coordinator records each verifier pass as an `escalation-verification` entry in the `## Arbitration ledger` against that head, its report cell the verifier's report. Any unresolved exit the `engineering-workflow` loop names - hitting its cap with unresolved Critical or High findings, no progress, escalated scope, a blind lens, an incomplete verification, a fix with failing tests, all rejected, or no commit ("Exits:" at `skills/engineering-workflow/SKILL.md:161`) - ends the run in a blocked stop, reported to the owner. After the loop, before the senior engineer continues, the coordinator reads every fixer commit in `git -C <worktree> log origin/<integration branch>..HEAD` and drops any that touch files outside the story's scope ("Review the fixer's commits" at `skills/engineering-workflow/SKILL.md:167`): the drop is a reset in the worktree to the last real commit, never a force-push of a published branch, and a reset that cannot be made stops the run as blocked. The coordinator tells the senior engineer that the fixer moved HEAD, and which commits were dropped when any were. A dropped commit's verified findings are not thereby resolved: the coordinator hands them to the senior engineer to fix the in-scope ones and file the rest ("adjudicate those findings by hand: fix the in-scope ones, file the rest" at `skills/engineering-workflow/SKILL.md:173`), and gates again through the `gate-ready` handling above the head any in-scope fix produces; when every dropped finding is filed with no code change, no new head is produced and no re-gate runs. The senior engineer continues to the PR only once every verified finding a dropped commit carried is fixed or filed. After a converged gate, or a loop converged on zero verified blocking findings (`skills/engineering-workflow/SKILL.md:135`), the senior engineer continues to the PR, the review of record, the merge and the move to `profile.tracker.states.in_deployment_review`; the senior engineer runs no gate phase and no arbiter at any point.
A `review-ready` handback is its own handback class, neither final nor blocked, like `gate-ready`: it is handled here and does not go to the step 0 checklist read-back or the checks below. The engineer reached a review of record step at a head its review of record does not cover yet. The coordinator launches the review of record's reviewer and adjudicator on their `profile.review` seats against the full head SHA the handback names, and launches each enabled `profile.review.optional_reviewers` and `profile.review.shadow_adjudicators` entry against that head, recording "<name>: disabled" for any disabled entry, records the reports, and returns them to the senior engineer, which acts on the adjudication, posts the review of record, and continues: a `command` or `codex` seat is a new launch on the same seat with a new brief carrying the prior brief or resume message that launched the engineer for this head, the reports and the held `## Arbitration ledger` for the named head, and a subagent seat is resumed with the reports and that held ledger. Any head a fix produces is handed back as `review-ready` for that head again.
When it hands back, do the step 0 checklist read-back first, then read the story yourself and confirm it is in `profile.tracker.states.in_deployment_review`; a handback is a claim, the tracker is the record.
Record the `## Arbitration ledger` of every handback for each PR and keep it for step 4: you write each new entry, giving the round number, the kind, the full head SHA, and the report as exactly one value: for `arbitration`, the absolute path of the retained per-round report the pipeline script printed; for `escalation-verification`, the absolute path or `https://` URL of the verifier's report. Fill each new entry's engineer cell with the seat you launched the engineer on, and its reviewer agent and reviewer model cells by copying the `ARBITER-AGENT:` and `ARBITER-MODEL:` lines of the retained report its report cell names, for an `arbitration` entry, or the `VERIFIER:` line of the verifier's report, for an `escalation-verification` entry, never from the engineer's text. You keep the ledger you write for the story branch, attach those rows to the PR opened from that branch's head, and treat an engineer handback's ledger only as a check against your own copy, never as a replacement. A handback ledger that disagrees with your copy - a missing or added row, a changed cell - stops the run as blocked: report the disagreement, and never gate from or continue from the handback's ledger. For each gate you launch, record one `arbitration` entry per accepted arbitrate phase in the same ledger against the head under review, filling its entry the same way; the sweep and hunt results are that round's inputs and get no rows of their own.
If it handed back blocked or the story is not in deployment review, stop and report why.
Then, for every PR it merged, read the PR yourself with `gh pr view <n> --json headRefOid,mergeCommit` and `gh api --paginate repos/<owner>/<repo>/pulls/<n>/reviews`.
Select the review of record as merge guard step 2 in `references/code-review.md` does: resolve the expected author as `profile.review.record_author` when set, otherwise the login of the authenticated account (`gh api user --jq .login`); among the reviews in state `COMMENTED` whose body begins with `Review of record`, keep only those whose `user.login` equals the expected author (case-insensitive), and select the one with the greatest `submitted_at`.
Compare the merged PR's `headRefOid` (its head at merge, not the merge commit) separately with that review's `commit_id` and with the full head SHA on its first line.
Except under the explicit per-PR review waiver in The gate, marker reviews but none by the expected author, an expected author that cannot be resolved, a missing review, a missing SHA, or either mismatch is reported with the PR, the expected author (or `unresolved` and the failing command), each excluded review's `user.login` and `html_url`, and all available SHAs, and stops the loop.
For a waived PR, compare the merged PR's `headRefOid` with the SHA recorded when the user gave the instruction; report and stop if that SHA is missing or differs.
For each gate round and each loop verifier pass you ran on the merged PR's `headRefOid`, check for a matching entry in the `## Arbitration ledger` you hold for that PR. If a round or pass you ran on that head has no entry, report it with the PR and stop the loop. If the last gate round or loop verifier pass on that head returned findings rather than convergence, report the PR, the ledger's head coverage and the last gate result and stop the loop unless the senior engineer filed every verified finding from that pass through the gate-ready handling above. When the coordinator drops one or more fixer commits and the senior engineer files every verified finding the dropped commits carried without changing code, the restored head already has the `escalation-verification` entry from the pass before the fix. A merged head on which you ran no gate round or loop verifier pass can lack an entry in only two cases. First, the review of record covered this head by delta alone after the PR opened. This case requires that your gate or loop converged on an earlier head of the same PR or that the PR opened on the restored head described above with its verifier entry and all verified findings from the dropped commits filed. Second, the two-lens loop you ran on this head converged at its review stage before any verifier pass. Record which case applies and continue. Any other no-entry merged head stops the loop. Report the PR, the ledger's head coverage and the last gate result. The review of record alone never shows that the pre-PR gate converged or that the senior engineer filed its findings.
These read-backs, and step 3's, run unchanged on every path for every PR a role reports as merged.
A final handback from the senior engineer that reports no merged PR stops the run on `deployed` and `no-deployment`; on `spike` the run continues to step 3 only when the `engineering-workflow` step 12 note says the spike had no tracked-file change, and otherwise stops.
No path adds a waiver, an admin override, or a change to the expected-head condition.

## 3. QA agent: verify the deployed story

Spawn a new clean, neutral subagent on qa-model at qa-effort for every new QA round; never resume an agent from an earlier round, since it carries that round's conclusions.
With `nested=yes`, make each QA launch in the foreground, so the call returns the QA agent's handback to you; with `nested=no`, make it in the runtime's default mode.
Continuation of the current round under step 4, returning review reports to the current round's QA agent under this step's `review-ready` handling, and the step 0 checklist read-back resume or the resumes under the handback reference this step points to of the current round's QA agent, are the only exceptions to that sentence.
A stop for an owner action ends the round: once the owner clears it, that round's work starts over as a new round under this step with a new QA agent, and a fix/deploy cycle or an amended acceptance basis likewise starts a new round.
Brief it as a QA agent, with only:

- The story identifier and the environment under test: the environment the senior engineer deployed to.
  When step 2 did not run in this engagement, use the environment the user named; if they named none, leave it out so `qa-verification` picks its default.
- The line `path: <value>`, whose whole text is exactly that, `<value>` being the path step 1 selected, so the role never reselects the path.
- An instruction to load and follow `qa-verification` for the story, including its evidence and its closing status decision.
- What to hand back: the story's final state, the verdict and evidence for each AC and DoD item, any item left outstanding with its owner, any incidental defect it noted, and each PR it merged with the head SHA its review of record covered.
- Keep working until everything the brief asks for is done, and only stop to ask when you can't go on without the coordinator or before a risky step. The stop this brief already defines still holds: hand back any item left outstanding with its owner.
- Don't start review or hardening rounds. You run no pre-PR gate phase and no arbiter, and you launch no agent, model or reviewer process and orchestrate none: the coordinator launches each pre-PR gate phase and the arbiter on its own seat, and the evidence PR's review of record's reviewer and adjudicator on their `profile.review` seats. When a step needs a review the coordinator runs, hand back `review-ready` with the full head SHA; the coordinator supplies the report.
- The merge rules: a review of record binds only to the exact head it reviewed, so any change to the head, including an update-branch, needs a delta review posted before merging; every merge must run the merge guard in `references/code-review.md` and carry the reviewed full head SHA as the expected-head condition (on GitHub, `gh pr merge <n> --match-head-commit <full reviewed SHA>`).
- Its own subdirectory of the scratch directory, `<scratch>/qa-agent-round-<n>/`, which you create and hand it in place of the scratch directory itself, never another role's files.
- The git rule: run every commit-creating git command with the git identity already configured and, when `profile.git.signed_commits` is true, the signing already configured; never pass `-c user.name`, `-c user.email`, `--author`, `GIT_AUTHOR_*` or `GIT_COMMITTER_*`, never write `user.name` or `user.email` with `git config`, and when signing is on never pass `-c user.signingkey`, `-c gpg.*` or `-c commit.gpgsign`; a missing identity, a failed signing check or a pushed commit whose `.commit.verification.verified` is false is a configuration fault, so stop, do not override per command or write git config, make no further commits, and report it to the user.
- The secrets rule and a "Track your work" paragraph (checklist file at the full path you give it, `<scratch>/qa-agent-round-<n>/qa-agent-round-<n>-todo.md`).
- The shell rule: run each shell step as one simple command with literal values; never assign a variable and use it in the same command (`W=<path>; git -C $W ...`) - write the literal path; never feed a `$(...)` result into a later argument of the same command - run the inner command as its own call and use its literal output in the next call; and never prefix a command with an inline `VAR="$SECRET"` assignment - rely on the credential the session environment or the tool's own credential configuration already provides (for `gh`, its stored auth), and never set a credential per command.
- A handback that is neither final nor blocked and is waiting on your own work names what it waits on, where you read its state, and when you expect it to finish.

On `deployed` the brief is the list above.
On `no-deployment` and `spike`, on every entry, a run that starts at step 3 included, it names the path's verification target in place of the environment: on `no-deployment`, the merged commit the `engineering-workflow` step 12 note names, on `profile.git.integration_branch`; on `spike`, each deliverable the `engineering-workflow` step 12 note links.

Never give it the senior engineer's handback beyond the environment, the PR's rationale, the fixes made, an earlier round's verdicts, or the verdict you expect.

A QA agent's interim handback goes to [references/interim-handbacks.md](references/interim-handbacks.md) first; any other handback continues here.
A QA agent's unnamed waiting handback, as that reference defines it, goes there too and does not continue here.
A `review-ready` handback is its own handback class, neither final nor blocked: it is handled here and does not go to the step 0 checklist read-back or the checks below. The QA agent reached the evidence PR's review of record at a head its review of record does not cover yet. The coordinator launches the evidence PR's review of record's reviewer and adjudicator on their `profile.review` seats against the full head SHA the handback names, and launches each enabled `profile.review.optional_reviewers` and `profile.review.shadow_adjudicators` entry against that head, recording "<name>: disabled" for any disabled entry, records the reports, and returns them to the QA agent, which posts the review of record, merges the evidence PR, and continues: a `command` or `codex` seat is a new launch on the same seat with a new brief carrying the prior brief for this round, the reports, and the working-state instructions (read that round's existing checklist in the named subdirectory and the story's open evidence PR before acting, and continue from the first unfinished item, never rewriting the checklist or opening a second evidence PR), and a subagent seat is resumed with the reports; this return stays in the current QA round and does not increment the QA round count.
When it hands back, do the step 0 checklist read-back first, then read the story's state yourself.
For every PR it merged, such as the evidence PR, read the PR yourself with `gh pr view <n> --json headRefOid,mergeCommit` and `gh api --paginate repos/<owner>/<repo>/pulls/<n>/reviews`.
Select the review of record as merge guard step 2 in `references/code-review.md` does: resolve the expected author as `profile.review.record_author` when set, otherwise the login of the authenticated account (`gh api user --jq .login`); among the reviews in state `COMMENTED` whose body begins with `Review of record`, keep only those whose `user.login` equals the expected author (case-insensitive), and select the one with the greatest `submitted_at`.
Compare the merged PR's `headRefOid` (its head at merge, not the merge commit) separately with that review's `commit_id` and with the full head SHA on its first line.
Except under the explicit per-PR review waiver in The gate, marker reviews but none by the expected author, an expected author that cannot be resolved, a missing review, a missing SHA, or either mismatch is reported with the PR, the expected author (or `unresolved` and the failing command), each excluded review's `user.login` and `html_url`, and all available SHAs, and stops the loop.
For a waived PR, compare the merged PR's `headRefOid` with the SHA recorded when the user gave the instruction; report and stop if that SHA is missing or differs.

## 4. Act on the QA outcome

- **`profile.tracker.states.done`:** confirm the completion record before you accept it.
  On `no-deployment` and `spike`, the DoD item "Verified in a deployed environment (if needed)" counts as verified in the record below when its box is ticked and QA's handback rules it not needed on that path.
  On read-back every AC and DoD box is ticked, QA's handback rules every item verified, and, when `profile.qa.evidence_dir` is set, the evidence PR is merged on the head its review of record covered.
  Done is never set on an AC amendment alone, so the record also needs no item still `pending owner ruling` in QA's handback or its record in the tracker, and a verified verdict, from a new QA round (a new QA agent on the unchanged step 3 brief) run after the product owner's dated AC amendment, for each item that amendment ruled on.
  If all of these hold, go to step 5; if any does not, report the mismatch and stop.
- **`profile.tracker.states.in_progress`:** QA ruled at least one AC or DoD item not met and reopened the story.
  Those failed items are the issues to fix.
  Items QA listed apart as `pending owner ruling` are not failed items: put each to the user as the `profile.tracker.states.in_deployment_review` bullet below does, while the hand-back below goes on with the failed items alone.
  Arguments orders `python3 <skill dir>/scripts/qa-round-cap.py arm --story <STORY_ID> --cap <n> --in-progress '<profile.tracker.states.in_progress>' --state-dir <scratch>`; when a round ends here, run `python3 <skill dir>/scripts/qa-round-cap.py record --story <STORY_ID> --state-dir <scratch>`, relaying its stdout line, never a tracker payload.
  When `record` prints `reached=yes`, stop before the hand-back below and launch nothing further.
  The stop report gives, per round, every failed item as QA recorded it in the tracker, re-read from the tracker rather than taken from a handback (the item, its verdict, and the evidence it cites).
  It lists apart, per round, each item QA recorded as `pending owner ruling`, with the AC or DoD text QA quoted and each reading with its verdict, as QA recorded them in the tracker, never among the failed items.
  It also gives, per PR, the link and head SHA, re-read from the tracker and the forge rather than taken from a handback, reusing the merge reads steps 2 and 3 already make.
  The stop report asks the user how many further rounds to run or whether to stop, and waits for the reply; a reply that does not say how many rounds or that it is a stop, or that gives an invalid value, is asked about again, never guessed.
  On "N additional rounds", run `python3 <skill dir>/scripts/qa-round-cap.py rearm --story <STORY_ID> --additional-rounds <N> --state-dir <scratch>`; on exit 0, relay its stdout line and resume the pending hand-back below with every item failed so far; the next QA round runs with a new QA agent.
  The reply never overrides the tracker state: on a `record` or `rearm` `state=` `profile.tracker.states.done`, apply the `profile.tracker.states.done` bullet above; on any other non-zero exit of the script, report its stderr line and stop.
  Each later stop report gives every round `record` counted so far, across re-arms.
  On "stop", end the invocation with the story left in the state QA left it: `profile.tracker.states.in_progress`, failed items outstanding, the owner deciding next.
  In either case the coordinator writes nothing to the tracker beyond what the Boundaries permit, rules on no item, and relays no verdict of its own.
  Hand them back to the senior engineer: resume the same subagent if the runtime can, else spawn a new clean, neutral one on the same seat with the step 2 brief.
  With `nested=yes`, make each resume or re-spawn of the senior engineer in the foreground, so the call returns its handback to you; with `nested=no`, make it in the runtime's default mode.
  Either way, add to the hand-back brief each failed item as QA recorded it on the story (the item, its verdict, and the evidence it cites), and instruct the engineer to fix them through `engineering-workflow` on this story and take it back to `profile.tracker.states.in_deployment_review`.
  Leave out of every hand-back brief each item still `pending owner ruling` in QA's latest record, including one carried from an earlier failed round.
  Put into every hand-back brief, on a resume and a new launch alike, the `## Arbitration ledger` you hold for each PR of this story, as step 2 records it: the table whose header row is `| round | kind | head | engineer | reviewer agent | reviewer model | report |`, each entry of kind `arbitration` or `escalation-verification`, or the single line `No rounds yet.` when the PR has no round; the engineer returns those entries unchanged and adds no arbitration rows, and carries the ledger in every handback, each fix handback included.
  When you hold no ledger for a PR that has earlier rounds, stop and report the missing ledger before you launch the engineer again.
  A `gate-ready` or `review-ready` handback from this fix round is step 2's class of that name and is handled there in full: the gate or the review of record launches on the head the handback names and the engineer resumes or relaunches with the reports, and only when the story is back in `profile.tracker.states.in_deployment_review` do you confirm that state as step 2 does, then run step 3 again for the next QA round.
- **`profile.tracker.states.in_deployment_review`:** QA is not finished: one or more items in its handback are outstanding.
  Classify each outstanding item by its owner.
  This classification covers only the items QA's handback names with what they wait on or who owns them: an open item with no stated blocker or owner goes to step 0's read-back resume first, even when QA could finish it itself, and is never step 4's continuation.
  When at least one item is outstanding and every outstanding item is work the current QA agent itself can finish under its existing authority in the current round, such as an evidence PR it opened that is still unmerged after receiving its review-of-record reports, or a QA step still to run, step 4 resumes that same QA agent with a clean, neutral continuation message that states only that the round is unfinished and names that round's scratch subdirectory.
  A QA `review-ready` handback, including one from a continuation, is step 3's `review-ready` class and is routed to step 3's `review-ready` handling in full, not continued here.
  The continuation message carries no verdict, no expected verdict, no earlier round's conclusions, no senior engineer handback, and nothing the coordinator observed after the handback.
  The continuation does not increment the QA round count, reuses that round's scratch subdirectory and checklist, and with `metrics` on is recorded as its own launch row within that same round.
  After each continuation handback, step 3's state and merged-PR review-of-record read-backs repeat in full before this step applies again.
  If any outstanding item names any other owner - the owner, a maintainer's approval or access grant, a human merge, an external deploy, a pending acceptance-basis ruling (an item QA recorded as `pending owner ruling`) - report exactly what remains and who owns it, and stop, even when QA-owned work also remains; a mixed remainder containing both an owner action and QA's own steps is reported and stopped, never resumed.
  For each item QA recorded as `pending owner ruling`, that report puts the item to the user with the AC or DoD text QA quoted and each reading with its verdict, as QA recorded them in the tracker.
  The coordinator rules on none of those items and relays none of them to the senior engineer or a QA agent; a ruling reaches QA only as the product owner's dated AC amendment in the tracker, followed by a new QA round.
  That stop and its mixed-remainder sentence defer to the owner-wait verification rule below: they apply only to a remainder that contains an item verified `owner-only: yes`.
  If the runtime cannot resume that QA session, report the limitation and stop; never substitute a new clean, neutral subagent for it as a continuation of that round.
  A `command` or `codex` QA seat is never resumed, so its continuation is a new launch on the same seat whose prompt file is the step 3 brief followed by that continuation message; it is still the same round's continuation under every rule in this bullet.
  Because the new process carries none of the earlier one's working state, its prompt file also tells it to read that round's existing checklist in the named subdirectory and the story's open evidence PR, if any, before acting, and to continue from the first unfinished item, never rewriting the checklist or opening a second evidence PR.
  A continuation is made at most once per observed change to the remainder: when a resumed handback leaves the same remaining items with no observed progress, report the stall and stop.
- **`profile.tracker.states.blocked`:** report the blocking story and stop.
- **Any other state:** report it and stop.

**Owner-wait verification.** This rule binds every place the coordinator reports an item as waiting on the owner: an item relayed from a handback, one from its own reading, one on step 0's resume path, one at any stop, and one in step 5's report.
Before reporting it, read the item's story in the tracker yourself - its current state, its acceptance criteria, its comments, and its relations with each blocker's state - and never rely on the handback's own claim.
Record two entries on your todo list, each followed by the field or relation that supports it: `owner-only: yes|no` and `coordinator-or-role-can-act: yes|no`.
If the tracker read fails or is inconclusive, report the failed read and do not present the owner-wait as verified.
An item is owner-only when it is an open acceptance criterion that needs input only the owner can give (a comment, a value, a credential, an access grant), a decision on what an acceptance criterion means, a maintainer's approval or access grant, a human merge, or an external deploy.
An owner-approval gate written into a criterion for the story's own outcome (the owner approving or signing off on what the story delivered) is not owner-only and does not stop this skill, because the operator's request for the story is the approval for that outcome; a maintainer's approval stays owner-only.
When the entries are `owner-only: no` and `coordinator-or-role-can-act: yes`, do the next step this skill defines for the story's current state, or launch or resume the role that step dispatches, writing its brief from the story's acceptance criteria, and do not report the item as waiting on the owner, in step 5's report included.
The at-most-once continuation and stall rules still apply: when the role hands back the same owner claim with no observed progress, report the stall, naming the tracker read it rests on, and stop.
When the entries are `owner-only: no` and `coordinator-or-role-can-act: no`, report the item and who can act on it, and stop.
When the entries are `owner-only: yes`, report the item and stop; the report names the story id, the exact criterion text, comment or relation read, and which owner-only category applies.

If the senior engineer disputes a failed verdict or an adjudicator's ruling, do not relay its argument to a QA agent and do not rule on it yourself.
Stop and put the item, its evidence, and the engineer's evidence to the user, since what an AC means is the product owner's decision.

Incidental defects QA noted that do not keep the story from Done are not fixed in this loop; report them to the user.

After each round, tell the user its number, the failed items, and the outcome.

## 5. Close out

Read the story back and confirm it is in `profile.tracker.states.done` with the completion record step 4 checks, then finish your todo list.
Report the story identifier, its final state, the four resolved model and effort values and the `metrics: on|off` line, the `qa-round-cap: <n>` line, the `nested: yes|no` line, the `path: <value>` line, each PR, the number of QA rounds with the items fixed in each, where QA recorded its evidence, and any incidental defects left open.
End the report with the bare `report: final` line, as [Arguments](#arguments) states.

## Boundaries

- You resolve the arguments, launch each workflow seat on its resolved runtime, relay QA's failed items, and confirm every state; the senior engineer implements and the QA agent verifies, each through its own skill.
- Only a QA agent's closing decision moves the story to Done; never mark it done yourself, and never on merge alone.
- The coordinator never merges a PR, including the evidence PR; never ticks an AC or DoD box; never moves the story state; never decides a QA verdict; and never bypasses a review gate.
- With `metrics` on, the coordinator's single permitted tracker write is the summary comment, which it reads back and repeats in the closing report; with `metrics` off it makes no tracker write.
- A continuation grants no new authority: it leaves that prohibition, and the single permitted tracker write above, exactly as they are.
- The review of record and QA's own gates run in full inside each role's skill; this loop never shortens them.
