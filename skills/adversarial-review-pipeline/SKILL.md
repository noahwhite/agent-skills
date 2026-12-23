---
name: adversarial-review-pipeline
description: >-
  Run the pre-PR adversarial code-review gate: a deterministic preflight (clean tree, and suite green in a
  detached worktree at HEAD when the full-suite option is on), a cheap sweep over the diff, an empirical verify-and-hunt pass that
  mutates and runs code in a throwaway worktree, one bounded arbitration by a strong reviewer, then
  fix and one bounded re-verify. Use on every pre-PR review, and when asked to run the adversarial
  gate, the pre-PR pipeline, or the sweep, hunt and arbitrate review. The two-lens loop in
  engineering-workflow is its escalation path, not an alternative.
license: Apache-2.0
compatibility: Requires git (also for repository-root discovery), bash, python3, PyYAML>=6 and the CLIs of the agents configured for each review role.
---

# Pre-PR adversarial gate (sweep, hunt, arbitrate)

The gate every change runs before a PR exists.
It breaks single-model self-validation bias by tiering the work by cost, and it front-loads the two cheapest things that catch the most: a deterministic check that needs no model, and an adversary that mutates and runs code.

Read [references/profile.md](references/profile.md) first, then the overlay for this skill if `profile.overlays` names one.
[references/runtimes.md](references/runtimes.md) maps "spawn a subagent", "scratch directory" and shell-launched agents to your runtime.
Review-of-record rules live in [references/code-review.md](references/code-review.md); credential rules in [references/secrets.md](references/secrets.md); diagnosis and fix discipline in [references/engineering-practice.md](references/engineering-practice.md).

This is the only default pre-PR gate.
Do not alternate it with another gate shape across stories: alternating architectures makes results incomparable and leaves each shape's blind spots open for a full cycle.

## Roles and models

Every model comes from the profile; never substitute one.
If a configured agent cannot run on this runtime, stop and say so (see `references/runtimes.md`, Models).

| Phase | Agent | Job | Why this tier |
|---|---|---|---|
| 0 Preflight | none (deterministic) | Clean tree, every intended file committed, and, when the full-suite option is `on`, suite green in a detached worktree at HEAD | Free, seconds, catches a class no reviewer should spend tokens on |
| 1 Sweep | `profile.review.pre_pr.sweeper` | Read the diffstat and the diff its dossier embeds (its read-only checkout holds anything not embedded), emit a raw candidate list with `file:line` and a concrete failure scenario, and probe each acceptance rule as its dossier asks | Large context at the lowest price; volume over precision |
| 2 Verify and hunt | `profile.review.pre_pr.hunter` | For each candidate: mutate, run, report VERIFIED or REFUTED with the command and result, and report NOT-REACHED (budget spent) for any it did not check; hunt only defects those candidates directly point at, inside the dossier's exploration budget; and probe each acceptance rule as its dossier asks | The only phase that proves rather than asserts |
| 3 Arbitrate | `profile.review.pre_pr.arbiter` | From the diffstat, both phase reports and its own read-only checkout (its dossier embeds no diff): filter false positives, weigh empirical evidence over theory, catch cross-module regressions, name accepted risks, decide converged or not | Strongest reasoning, spent once on a pre-filtered bundle |
| 4 Fix and re-verify | the implementing agent | Fix in-scope findings, re-run each proving mutant (it must now fail), one bounded re-verify | Closes the loop without unbounded ping-pong |

The sweep is configurable: if `profile.review.pre_pr.sweeper` is unset, record "sweep: not configured" and run Phase 2 as hunt only.
A sweeper whose `enabled` is `false` is skipped the same way: record "<name>: disabled" and pass `--no-sweep` to the hunt and to arbitration, whose dossiers report the sweep as absent.
The hunter and the arbiter are required; if either is unset, the gate is blocked on it.
A mandatory seat with `enabled: false` is the same blocked gate: `profile/schema.json` refuses such a profile, and a session that finds one stops before any phase starts, so a report can never stand for a seat that never ran.
Never substitute another seat for a disabled or unset one.
The arbiter must be a different agent from the implementing agent.

Phase 1 output is never the deliverable.
Phase 2 is evidence.
Phase 3 is the report the gate is judged on.

## Ordering rule (do not violate)

**Phase 2 runs before any fix.**
Once you start fixing, Phase 2 reviews a moved head: its REFUTED verdicts become artifacts of your own edits rather than an assessment of the diff, and the evidence is wasted.
Sweep, verify, arbitrate, then fix.

## The helper script

[scripts/run-adversarial-pipeline.sh](scripts/run-adversarial-pipeline.sh) runs the preflight and launches each model phase generically. Under story-to-done the caller supplies every reviewer, adjudicator and phase report, and the role launches none: the caller launches each phase on its seat and supplies the role with its report.
Its header documents every option and exit code.

Invoke it by its installed absolute path, with the current directory in the repository under review.
`$PIPELINE` in the examples below stands for `<skill dir>/scripts/run-adversarial-pipeline.sh`, where `<skill dir>` is the absolute directory your runtime loaded this skill from; the consumer repository does not contain the script.
The script reviews the repository of the current directory, or the one `--repo <dir>` names; it never uses its own location, and it refuses to run in the skills repository itself unless `--repo` names that repository.

Every phase belongs to one run, keyed by the base and head commit SHAs, under `git rev-parse --git-path adversarial-pipeline` (worktree-safe); `paths --base "$BASE"` prints the run's artifact paths.

- Each phase deletes its previous artifact before it launches, and accepts only a non-empty report written after that launch whose first line is `REVIEW-RAN: yes`.
  It then stamps the report with the sha256 of the report, of the spec, and of every predecessor artifact its dossier was built from.
- Each phase refuses to start (exit 13) unless its predecessors are accepted for the same run and the same spec: the sweep needs a PASS preflight, the hunt needs the sweep, and arbitration needs the sweep and the hunt.
  With no sweeper configured, pass `--no-sweep` to the hunt and to arbitration alike.
- A phase's inputs (the spec, `--no-sweep`, and each predecessor artifact, plus for the hunt the identity of its emitted prompt) are bound when its dossier is written; a report whose inputs changed since then is refused (exit 13).
- Re-running a phase, or the preflight, discards every later phase, including a report still in flight (its `record` then exits 15), so arbitration never pairs a new sweep with an old hunt.
- A new commit is a new run: every phase starts again from the preflight.
- Every model phase runs in its own throwaway detached worktree at HEAD; no agent runs in the primary checkout.
  The dossier names no per-run path, so its bytes are the same on any machine: its `CHECKOUT:` line and its scratch sentence refer to `ADVERSARIAL_CHECKOUT` and `ADVERSARIAL_SESSION_SCRATCH`, which `run` exports to the agent.
  Under `run` that worktree is also the agent command's working directory; under `dossier` the subagent is told to work there.
  A tripwire compares the primary checkout before and after each agent and the availability probe: HEAD and its branch, tracked and untracked status, the diff, the git config keys and values (the shared config and the primary checkout's own `config.worktree`, read by git's parser without include expansion), and the hooks directory (the default one and any `core.hooksPath`); any change fails the phase (exit 18), and a config change is reported by key name only, with a subsection that could carry a credential (such as a URL) shown as a hash.
  Any part git cannot read (a config it cannot parse, an unreadable index) fails the phase too, before the agent starts when it is unreadable at launch; git's own error text is never forwarded, because it can quote a config value.
  The one excluded set, in the shared config only, is `branch.<name>.*` for every branch other than the one checked out in the primary checkout when the phase starts (nothing on a detached HEAD), because every worktree shares one config and a sibling session's `git push -u`, `git checkout -b x origin/x`, `gh pr checkout` and branch cleanup write those keys.
  Residual risks: a change to another branch's upstream or push remote is not detected, `include.path` target files are not fingerprinted by content, and a sibling session's write to any other key during a phase still fails it.
  It does not see ignored files or edits to files that were already untracked, so it is a tripwire, not a boundary: the agent's sandbox is the boundary (see `references/runtimes.md`).

Common inputs:

- `--base origin/<integration branch>`, the integration branch being `profile.git.integration_branch`, after `git fetch origin <integration branch>`.
  A local branch of that name is usually stale and would hand reviewers the whole merged delta.
  Every command except `cleanup` needs it, or `--delta --story-base origin/<integration branch>` in its place on a re-gate after a fix ("Delta re-gate and reuse").
- `--spec <file>`: the story text and acceptance criteria, so reviewers can reject out-of-scope work as a category.
  Write it to the session's scratch directory (`references/runtimes.md`, Scratch files), never the profile's base directory.
  A `--spec` naming a missing file is an error; only omitting it gives the "judge scope from the diff alone" fallback.
- `--test-cmd`: `profile.project.test_command`; `--test-dir` when the suite must run from a subdirectory; the preflight runs it only when `--full-suite` is `on`.
- `--full-suite on|off`: the full-suite option, read by `preflight` only (Phase 0 below).
- `--scratch <dir>`: the absolute path of the scratch directory for this gate pass, passed to every command so the dossiers and throwaway checkouts stay in it; the script gives each run its own directory inside it and hands the directory to the phase agent as `ADVERSARIAL_SESSION_SCRATCH`.
  The gate pass makes it a per-pass subdirectory of the session's scratch directory (`references/runtimes.md`, Scratch files), never the session directory itself, so the phase agents never see the directory holding the metrics file (Metrics, below).
  Never pass the profile's base directory; omitted, the script creates a standalone directory per invocation, so two commands no longer share one.
  The script keeps its own run state (accepted phases, logs, stamps) under the repository's git dir (`git rev-parse --git-path adversarial-pipeline`), keyed by base and head: that is the script's state, not a session scratch artifact.
- `--model ID` (`ADVERSARIAL_MODEL`), `--probe-cmd TEMPLATE` (`ADVERSARIAL_PROBE_CMD`), `--probe-timeout SECONDS` and `--timeout SECONDS`: the model id the phase was given (printed as a label in which anything outside letters, digits and `.` `_` `/` `:` `@` `#` `+` `~` `,` `[` `]` `-` becomes `_`, and rejected only when it contains control characters), the optional availability check and the phase deadline.
  See "Availability, timeout, progress and diagnosis" below; the script never resolves a model.

Launching a phase depends on the profile agent's `runtime`:

- `command`, `codex` or `opencode`: build a command template from the agent definition and pass it as `--agent-cmd` to `run <phase>`.
  Placeholders: `{prompt_file}` (the dossier), `{output_file}` (the artifact), `{checkout}` (the phase's throwaway worktree).
  The script fills them as the shell-launched agents rule in [references/runtimes.md](references/runtimes.md) sets, from `ADVERSARIAL_PROMPT_FILE`, `ADVERSARIAL_OUTPUT_FILE` and `ADVERSARIAL_CHECKOUT`, so a placeholder may stand unquoted or inside double quotes; like any shell variable it does not expand inside single quotes, so never put one there.
  The command's stdin is the dossier.
  For `runtime: command`, the agent's `command` already is the template.
  For `runtime: codex`, read the prompt from stdin with `-`: `codex exec -m <model> -s read-only --cd {checkout} -o {output_file} -` for the sweep and arbitration; the hunter writes in its checkout, so it uses `codex exec -m <model> -s workspace-write --cd {checkout} -o {output_file} -`.
  Never default to `-s danger-full-access`; see the hunt phase for when it is allowed.
  For `runtime: opencode`, run it non-interactively with the agent's model and a short instruction to read `{prompt_file}` with its file tools and output only the report.
- A subagent runtime (`claude-code`, or the runtime you are in): run `dossier <phase> --scratch "$scratch"` for every phase.
  It creates the phase's throwaway detached checkout of the head first, then writes the dossier, prints the dossier's path on stdout, and the checkout's path and the `--scratch` directory's path on stderr as `CHECKOUT: <path>` and `SESSION-SCRATCH: <path>`; the dossier carries the base on a `BASE: <ref> <base SHA>` line, but names those two directories only through `ADVERSARIAL_CHECKOUT` and `ADVERSARIAL_SESSION_SCRATCH`.
  If the dossier cannot be written, the command removes that checkout itself before it exits.
  Spawn a clean, neutral subagent (its whole brief is the dossier) with the agent's model, tell it to read the dossier and work only in that checkout, give it the checkout's path and the `SESSION-SCRATCH:` path the dossier printed, and save its final report to the phase's artifact path (`paths` prints them).
  The sweep and the arbiter treat the checkout as read-only; only the hunter mutates its own.
  Then run `record <phase>` with the same `--base`, `--spec` and `--no-sweep` as the dossier (for a hunt, also the same `--shard`, or no `--shard` with `ADVERSARIAL_SHARD` unset when the dossier recorded `shard=none`; for arbitration, also the arbiter's `--model` and `--agent`, see "Arbiter identity and retained rounds"); it reads the script's own run state, not a scratch directory.
  It accepts the report only if it is non-empty, newer than the dossier, starts with `REVIEW-RAN: yes`, its inputs still match the dossier's, and the tripwire saw no change to the primary checkout since the dossier was written.
  Remove the checkout with `cleanup <path>` once the phase is recorded; it removes only a checkout the script created and registered, and refuses any other path.

Never put the dossier's contents in argv: argv is visible to other processes, and one argument is capped at 128 KiB, which a sweep or hunt dossier still exceeds on a large diff because it embeds the diff (the arbitrate dossier carries only the diffstat, but the rule is the same for every phase).
Give it to the agent on stdin or as a path it reads.
Every dossier asks for a first line of `REVIEW-RAN: yes`, or `REVIEW-RAN: no - <reason>` when the agent could not read or run what it needed; keep that instruction in any prompt you write yourself.
Every prompt the script writes tells the agent never to write secrets to files or command arguments; keep that line in any prompt you write yourself.

## Availability, timeout, progress and diagnosis

A phase whose model cannot run is failed with its exit code and reason, never skipped and never substituted.
The gate adds no model, provider or reviewer substitution; an explicitly configured fallback is a separate story.

`--model ID` (`ADVERSARIAL_MODEL`) is the model id the phase was given.
The script never resolves one: it echoes the id it was handed, and names it in its progress and failure lines.

`--probe-cmd TEMPLATE` (`ADVERSARIAL_PROBE_CMD`) is an optional availability check spent before any agent budget.
`run` performs it; `dossier` and `record` say they do not, and never pretend to have probed.
Its only placeholder is `{model}`, filled like the `--agent-cmd` placeholders from `ADVERSARIAL_PROBE_MODEL` (the model id exported to the probe), so `{model}` and `"{model}"` both arrive as one word whatever the id holds; a `run` template that names the model through neither `{model}` nor `ADVERSARIAL_PROBE_MODEL` where the shell expands it is refused with exit 2, and a `{model}` inside single quotes stays literal text, so never put one there.
A commented-out placeholder is not detected. Whether the template actually exercises the provider is the template's job, so keep the probe a real call.
It runs with stdin from `/dev/null` in a fresh empty directory under the run's scratch directory, never in the checkout under review, under its own `--probe-timeout` (`ADVERSARIAL_PROBE_TIMEOUT`, default 30 seconds).
A probe that exits non-zero, prints a provider error (rate limit, authentication, quota exhaustion, unavailable or unknown model), or outlives its own `--probe-timeout` fails the phase with exit 20 before the dossier is built and before any agent command runs; when the phase deadline is what expired first the phase exits 19 instead, as a timeout kill.
The message names the phase, the model id supplied, the probe's exit code (or the timeout) and the probe's output tail.
With no probe configured the phase writes `availability check: not configured`, so the absence is visible rather than silent; a configured probe is never silently skipped.
A passing probe is not proof that the real call will run: the observed cause is account state on a listed model, so a phase can still fail after a clean check.

One deadline bounds the phase's work against a provider: `--timeout` (`ADVERSARIAL_TIMEOUT`, default 900, at least 1) covers the availability check, the throwaway checkout and the agent command with its whole process group.
The local bookkeeping after the agent (the tripwire fingerprint and the acceptance checks) and the dossier write are not model work and are not bounded by it.
The agent command runs in its own process group under one SIGKILL deadline of that whole group, and the group is killed when the command returns too, so a child the CLI leaves retrying after the main call failed neither keeps the phase alive nor keeps running past it.
A phase killed by `--timeout` exits 19 and names the phase, the model id when supplied and the timeout in seconds; no other failure path changes its exit code.
An interrupted gate (SIGINT, SIGTERM, SIGHUP) kills the in-flight process group before it exits, so an interruption never orphans an agent.
The probe's own `--probe-timeout` is still honoured, bounded by whatever is left of the phase deadline at that moment.

While the agent runs, `run` writes an elapsed-time line to its own stderr, the first after one second and then at least every 30 seconds (a `run`-only feature: a `dossier` plus `record` subagent flow has no heartbeat), carrying the phase, the elapsed seconds, the configured timeout and the availability-check state, plus one completion line with the elapsed time and the phase's exit status on every exit of the phase attempt, success or failure.
It is the last line the phase itself writes, after the artifact-path line and after an arbitration report has been echoed, so the status it reports is the process's; only teardown's own output (a checkout-cleanup warning) can follow it; its `elapsed` is the whole attempt (a heartbeat line reports the agent's own seconds) and it carries `exit=<status>` after the model id.
An agent can write anything to its own stderr, including a look-alike line, so the phase's completion line is the last such line the phase writes.
A report the gate cannot write to stdout is an error, not a silent success: the process exits 1 (unchanged from before the completion line), the message names the stamped artifact, and the completion line names that status.
That is a delivery failure, not a phase failure: the model's work succeeded, so the phase stays accepted and stamped.
Teardown ignores a second interrupt so the reported status stays final.
A SIGKILL leaves no line at all, and neither does a gate whose stderr is closed mid-phase: the shell dies by SIGPIPE before it can write one.
The phase attempt starts once `run` accepts its agent command, so a `run` refused before that (usage, not a Git repository, a bad base) prints no completion line, because no phase ran.
Stdout carries the artifact alone (arbitration's report), never progress, so do not merge the two streams and read the last line.
Progress never reaches the artifact or the agent's stdout, so a report's first line stays `REVIEW-RAN: yes`.

On a non-zero agent exit, a timeout, or a report `accept_phase` rejects, `run` prints the phase, the exit code, the model id when supplied, and the last 40 lines of `${phase}-agent.err` and `${phase}-agent.log`, plus every provider-error line it detects in the full stderr log, so one is never lost past the tail window; `record` prints the phase, the model id when supplied, the reason and the report tail.
The script cannot read a runtime's own session or event stream: a runtime that reports provider errors only there must surface them on the phase's stderr in its `--agent-cmd` template (`references/runtimes.md`, Models).

A failed phase is never acceptable.
It removes its own launch and binding, so a later `record` of the leftover report fails instead of stamping a report the run declared failed, an interrupt does the same, and a re-run that fails before the agent starts still discards this phase's previous acceptance and every later phase.

## Phase 0: preflight (deterministic)

Set these once, in the consumer repository, before Phase 0:

```bash
PIPELINE="<skill dir>/scripts/run-adversarial-pipeline.sh"   # absolute path the runtime loaded this skill from
BASE="origin/<profile.git.integration_branch>"              # after: git fetch origin <profile.git.integration_branch>
session_scratch="<the path the Scratch files one-liner in references/runtimes.md printed>"  # this session's one directory
scratch="$session_scratch/gate.<n>"                         # this gate pass's subdirectory, the --scratch every command below gets
mkdir -p "$scratch"
SPEC="$scratch/spec.md"                                      # the story text and acceptance criteria, written first
```

The metrics file lives in `$session_scratch`, never in `$scratch` (Metrics, below).

```bash
"$PIPELINE" preflight --base "$BASE" --full-suite "<on or off>" --test-cmd "<profile.project.test_command>" --spec "$SPEC" --scratch "$scratch"
```

`--full-suite` is the full-suite option, `on` or `off`.
Pass the value your brief names; otherwise, from inside the consumer repository, run `python3 <skill dir>/scripts/resolve-full-suite.py --story-key <story key>` and pass the one line it prints.
It reads the profile from the locations the skills load it from and resolves `profile.full_suite.teams` for the story key's prefix, then `profile.full_suite.default`, then `off`; any other exit status is no value: stop and report its stderr line.
Omitted, the script resolves it the same way with no story key, so the team is `profile.tracker.team_key`, and `off` when no profile exists.

It asserts the working tree is clean (`git status --porcelain --untracked-files=all` empty), on any value.
With `on` it creates a detached worktree at `HEAD` and runs the suite there.
With `off` it runs no test command and logs `full-suite: off` in place of the suite log.
It also fails when `python3` cannot run, because the sweep and hunt dossiers need it to cap the embedded diff.
A detached worktree, not an archive export, so tests that shell out to git still work.
Exit codes: 0 PASS (with `off`, a clean tree), 1 FAIL (dirty tree or suite failed), 2 (an invalid `--full-suite`, or an omitted one the profile cannot resolve), 3 INCOMPLETE (`on` and a clean tree but no test command: not a pass).
Any other failure while writing the report exits non-zero rather than passing.

- The suite's exit status is that of its last command, so chain a sequence with `&&` or use one self-checking wrapper.
- The test dir must stay inside the checkout; the script refuses a path that escapes it.
- A SIGKILL cannot be trapped and can leave the temp worktree registered; recover with `git worktree prune`.

A dirty tree is a real finding: a branch whose own contract test passes only against uncommitted files would fail its own CI.
Fix a FAIL before spending any model budget.

## Phase 1: sweep

```bash
"$PIPELINE" run sweep --base "$BASE" --model "<profile.review.pre_pr.sweeper model>" --spec "$SPEC" --scratch "$scratch" --agent-cmd "<template>"
```

The sweeper returns a structured candidate list, each entry with `file:line`, a severity, a one-line claim and a concrete failure scenario.
Expect false positives; Phase 2 exists to remove them.

### Acceptance rules are behavioural probes

Every sweep and hunt dossier carries an `===== ACCEPTANCE RULES ARE BEHAVIOURAL PROBES` block instructing that phase to answer it; `tests/test_pipeline_hunt_budget.py` asserts that both dossiers carry the requirement, its escalation rule, and an unexercised verdict for a rule the phase cannot execute.
Each explicitly stated behavioural rule in the story's acceptance criteria - every command, flag, argument, sequence, exit code, file name and state change a criterion names - is enumerated and exercised against the reviewed head by running the command or sequence the rule names where the phase has an execution channel, and reported PASSED or FAILED with the command and the observation; a rule is never passed from the diff or the documentation alone.
The block never requires an execution channel: a rule a phase cannot execute - its seat has none, or the command cannot run there - is reported under that phase's unexercised verdict (sweep: a `NOT-RUN` probe line carrying the static reading and the reason, repeated as a candidate for the hunt; hunt: `NOT-REACHED`), never passed and never a failed review.
A rule the code asserts, documents or claims but does not enforce is an enforcement finding at blocking severity (`High` or `Critical`), naming the documented rule and the command that contradicts it - never a low-severity documentation finding.
The sweep keeps the checkout it reviews read-only: a rule whose command writes a file is exercised against a copy of that checkout the sweep makes under the session scratch directory.

The sweep dossier ends with a `Review checklist` section: each item of `.agent-skills/review-checklist.txt`, read from the base, whose glob matches a changed path (`*` crosses `/`); `checklist --base "$BASE"` prints them.
The file holds one `<bash glob> | <review item>` per line; `#` comments and blank lines are ignored.
`--no-sweep` skips them.

## Phase 2: verify and hunt

```bash
"$PIPELINE" run hunt --base "$BASE" --model "<profile.review.pre_pr.hunter model>" --spec "$SPEC" --scratch "$scratch" --agent-cmd "<template>"
```

The hunt answers the same `ACCEPTANCE RULES ARE BEHAVIOURAL PROBES` block as the sweep: it enumerates every explicitly stated behavioural rule in the acceptance criteria, exercises each one in its throwaway checkout with the command or sequence the rule names (mutating and reverting as needed), and reports each PASSED or FAILED with the command and the observation after its findings, under the enforcement rule in "Acceptance rules are behavioural probes" above.

### Sharded hunt

`run hunt`, `dossier hunt` and `record hunt` accept `--shard K/N`, a decimal `1 <= K <= N` with no leading zero; `N = 1` is accepted only as `--shard 1/1`, and any other value is a usage error (exit 2).
`--shard` on sweep or arbitrate, or on any command other than run, dossier or record, is a usage error too.
Pass `record hunt` the same `--shard` as `dossier hunt`, exactly as for `--spec` and `--no-sweep`: an omitted flag and `--shard 1/1` both select the unsharded plan, but they must still be repeated exactly at record time, because the launch records which one wrote the dossier (`shard=<k>/<n>`, or `shard=none` for an omitted flag; `ADVERSARIAL_SHARD` supplies the same selection, so unset it for an unsharded record).
A record reaches exit 13 when it finds a usable launch and either the `--shard` selection differs from the one the launch recorded or another bound input changed since the dossier was written (spec, `--no-sweep`, a predecessor artifact, or for the hunt the identity of its emitted prompt); a plan-count conflict exits 2 first, and a record for a shard index with no launch of its own exits 15.
A differing selection is refused at exit 13 without stamping the report, and a missing, empty, unreadable or malformed launch is refused at exit 15.

One `run` invocation is one shard.
With `N >= 2` the shard's artifact is `<run dir>/phase2-hunt.<k>.md` (never `phase2-hunt.md` for that run), and its run-state files are `hunt.<k>.launch`, `hunt.<k>.binding`, `hunt.<k>.primary`, `hunt.<k>.dossier`, `hunt.<k>-agent.err` and `hunt.<k>-agent.log`.
The first sharded invocation records the run's plan in `<run dir>/hunt.shards`: `n=<n>` then each shard's artifact path, one per line.
`paths` prints one `hunt.<k> <path>` line per shard, and `dossier-sizes.md` one `hunt.<k>: <bytes> bytes` line per shard.
`--shard 1/1` and an unsharded run are identical to today's names and dossier.
A hunt dossier written by an earlier version of this script left `hunt.launch` (or `hunt.<k>.launch`) empty, so it has no recorded selection and its hunt phase must be written again before it can be recorded.

Run shards sequentially, one `run` per shard, in shard order.
The driver stops at the first non-zero exit and launches no later shard and no `arbitrate` phase; a failed shard leaves its own stamp absent and every other shard's acceptance standing, and a later `run arbitrate` then refuses at exit 13 naming the unaccepted shard.
Re-running the preflight, or the sweep when the run uses one, removes the plan and every shard artifact and state file.

The hunter works in a throwaway detached worktree of the **unfixed** head, never the working tree.
Its dossier carries an exploration budget and asks for both jobs, demanding execution rather than reasoning:

1. **Verify**: for each candidate the dossier hands it - the sweep report's candidates, or the list it derives from the diff when the run is hunt-only - write and run a minimal adversarial check (mutate, run the suite, revert) and report VERIFIED with the exact command and observed result, or REFUTED with the observation that disproves it.
   An unchecked candidate is NOT-REACHED (budget spent): a candidate may be VERIFIED or REFUTED only if it was actually checked, and the report ends with the candidates it did not check, or `none`.
2. **Hunt** only for defects the candidate list directly points at: a change that applies wrongly, a gate that acts in the wrong environment, a test that passes vacuously, a regression to shipped behaviour.
   Mutate to prove each.

The budget is part of the dossier: verify only the listed candidates plus the defects they directly point at, never run a repository-wide `grep`, `find` or `rg` (path-scoped searches only), run at most 40 shell commands in total, read only paths named in the diffstat unless a candidate names another, and stop once the candidate list is exhausted rather than continuing to explore.
The mode, set by `--no-sweep` and nothing else, decides the candidate source: a sweep run verifies the sweep report's candidates, and a hunt-only run derives the list from the diff itself.

- A hunter whose sandbox could not start reads nothing yet may exit 0.
  A sandbox or permission error on the agent's stderr, or a report whose first line is not `REVIEW-RAN: yes`, is a failed phase, never a clean one (the script exits 17).
  The report itself may quote such error text; only stderr is searched for it.
  That stderr also carries text the agent echoes from files, specs and diffs it reads, so the check is a line-shape heuristic, not a source identifier.
  A marker counts only at the start of a line or right after a carriage return (a progress line rewritten in place), after optional whitespace and terminal escape sequences (CSI, colour included, and OSC), optionally followed by one `<word>: ` tool prefix such as `codex: ` (the word starts with a letter or digit, so a `-` or `+` diff line is never read as a prefix) and more whitespace or escape sequences; the same marker quoted mid-line does not fail the phase.
  Two limits of the line shape are accepted: (a) a real error wrapped in more than one prefix (a timestamp, a log level, `[pid] `, `error: ...: `) is missed; (b) echoed text already in the shape (an indented error example, a `Note: ` line, a diff context line) still fails the phase, which fails safe: rerun it.
  A real wrapper form seen in the wild gets its own bug and fixture rather than a wider rule.
- If the reviewer's own sandbox cannot start on this host (for Codex, its bwrap sandbox), that reviewer is unavailable: stop and say so.
  The one exception is an operator who confirms an outer sandbox, such as a disposable container or VM; only then may it run with `-s danger-full-access`.
  The throwaway worktree is not a sandbox and never justifies that flag.
- Keep at most one invocation of a given CLI reviewer in flight per session, including across the pre-PR gate and the PR review; shared auth and daemons contend.
  When other sessions on the host use the same CLI, give each invocation its own config home seeded with a copy of the login, per `references/code-review.md`.

## Phase 3: arbitration

```bash
"$PIPELINE" run arbitrate --base "$BASE" --model "<profile.review.pre_pr.arbiter model>" --agent "<profile.review.pre_pr.arbiter name>" --spec "$SPEC" --scratch "$scratch" --agent-cmd "<template>"
```

Its dossier carries the story, the diffstat, both phase reports, the base and head, and names its own read-only checkout through `ADVERSARIAL_CHECKOUT`, but carries no diff: the arbiter reads the diff and any file it needs in that checkout.
The arbiter filters hallucinations and unexploitable edge cases, weighs Phase-2 empirical results over Phase-1 theory, surfaces cross-module and architectural regressions, writes the report, and states which categories it found clean.
Its output is the gate's deliverable.

### Delta re-gate and reuse

The first gate of a story passes `--base origin/<integration branch> --story-base origin/<integration branch>`.
A re-gate after a fix must pass `--delta --story-base origin/<integration branch>`: `--delta` resolves the head of the last accepted run from the run store and reviews only the delta since it.
HEAD is its own ancestor, so an accepted run at HEAD itself makes HEAD the delta base.
`--delta` considers only runs accepted for the same spec, so a re-gate passes the same `--spec "$SPEC"` on every command, the preflight included.
When `--delta` exits 12 because no accepted run for the spec is an ancestor of HEAD, it changes no run state, and the re-gate must then pass `--base origin/<integration branch> --story-base origin/<integration branch>`, which reviews the whole diff.
The usual cause of exit 12 is a rebase onto a moved base, which leaves no accepted head in HEAD's ancestry.
The script never falls back to a full review by itself, so that fallback is the caller's explicit choice, and a delta with no ancestor is always a full review: no case is left where the rule cannot be followed.
The story base is only ever the explicit `--story-base REF`: the script never looks it up, stores it or infers it.
`--delta` requires `--story-base`; without it, or with a story base that does not resolve or shares no history with HEAD, every command exits 12 before any run state.
A re-gate passes the same `--delta --story-base origin/<integration branch>` on every command, the preflight included.
The dossier header is a pure function of the refs given.
`BASE:` is the run's base and `REVIEWED RANGE:` is always `<base SHA>...<HEAD SHA>`, the three-dot range the diff is taken over.
`STORY-BASE:` names the story base ref and its merge base with HEAD, so a wrong or advanced `--story-base` is visible; on a run without `--story-base` it says no story base was supplied and the reviewed range is relative to `BASE:` only.
`DELTA-BASE:` names the run's base on every run, equal to `BASE:` on a non-delta run, so the header has one fixed shape.
The story base is provenance, not a diff range, so it need not be an ancestor of HEAD.
A pipeline update that changes a phase prompt lapses the acceptances stamped under the old prompt and the arbitrations built on them, so such a run is neither a delta base (exit 12) nor a reuse producer (exit 13) until its head is gated afresh.

When an accepted run for the same spec has the same tree identity
(`<mergeBaseTree>-<headTree>-<specSha>`), `run sweep` and `run hunt` accept its artifact without
launching a model, and the stamp records `reused=<identity>` and `reused_run=<producing run>`. Every
phase prints exactly one `reuse:` line on stderr - `reuse: hit <identity> from run <dir>` or
`reuse: miss reason=<no accepted run|spec mismatch|identity mismatch|acceptance lapsed>` - and
`paths` prints `reuse_hits <n>`, `reuse_misses <n>` and one `reused <phase> <identity> <producing
run>` line per reused phase. Preflight always runs fresh and arbitration is never reused, so a
stale trace cannot stand in for either. A sharded hunt is a shard set rather than one artifact, so a
sharded `run hunt --shard K/N` always launches and prints its one `reuse:` line as a miss, while the
run's ordinary sweep still donates and a sharded run is still a valid delta base and reuse producer.
A reuse that fails after its copy is undone, so `paths` never reports a hit that did not happen.
The identity is content-addressed, so the diff options pinned for deterministic dossiers do not
affect it.

### Arbiter identity and retained rounds

The script, not the model, records who arbitrated.
When it accepts an arbitrate phase, whether from `run arbitrate` or from `record arbitrate` after a subagent wrote the report, it writes three lines directly after the unchanged first line `REVIEW-RAN: yes` and before it stamps the artifact:

```text
ARBITER-AGENT: <name>
ARBITER-MODEL: <model id exactly as given by --model>
ARBITER-HEAD: <full HEAD SHA>
```

- `--agent NAME` (`ADVERSARIAL_AGENT`) carries the name of the `profile.review.pre_pr.arbiter` entry, and `--model ID` its model; `--agent` wins when both it and `ADVERSARIAL_AGENT` are set.
  Pass both on `run arbitrate` and on `record arbitrate`.
- An absent `--agent` or `--model` value is written as `not-supplied`, and so is an empty one where the command accepts it (`run` still refuses an empty `--model` with exit 2); a reader treats `not-supplied` in either field as a missing field.
- Lines 2 to 4 are the only identity block: the report body below them is the model's text, copied unchanged, so a reader takes the identity from those three lines and never scans the body for `ARBITER-` lines.
- `ARBITER-HEAD` is the HEAD when the script runs, so `record arbitrate` must run at the reviewed head: never record a report after moving the branch.
- A report whose first line is not exactly `REVIEW-RAN: yes` (trailing whitespace or a CR included) fails (exit 17) and writes and retains nothing.

Every accepted arbitration is retained, before its stamp is written, as an immutable, read-only copy of the report with its identity lines in `<git common dir>/adversarial-pipeline/arbitration-rounds`, where `<git common dir>` is the output of `git rev-parse --path-format=absolute --git-common-dir`.
That directory belongs to the clone, not to the run directory, `--scratch` or the worktree, so every worktree of the clone resolves the same directory and removing a worktree loses nothing; a linked worktree's own `git rev-parse --git-path adversarial-pipeline` is under that worktree's git directory, which is why the run state is not used.
The copy is named `round-<UTC timestamp>-<full HEAD SHA>-<first 12 hex of the report sha256>-<n>.md`, with the timestamp as `date -u +%Y%m%dT%H%M%SZ`.
It is written to a temporary file in that directory and published with a no-clobber hard link; when the name exists the next `<n>` is tried, so two byte-identical arbitrations at one head leave two files and nothing is overwritten.
Any failure to write or publish it, or to stamp the report after it, fails the phase (exit 21): no stamp is left, a copy it had published is removed, and the report is restored as the agent wrote it, so the phase is not accepted.
A signal before publishing starts restores it the same way; once publishing starts, the copy and the stamp land together and the phase stays accepted.
On acceptance the script prints `Retained arbitration report -> <path>` on stderr with the copy's absolute path; stdout still carries the artifact alone.
One dossier accepts one arbitration: recording an accepted arbitration again fails (exit 15), and a new round needs a new `dossier arbitrate` or `run arbitrate`.
No re-run, discard or `cleanup` removes a retained copy: a re-run of arbitration at an unchanged head discards `phase3-arbitration.md`, and the retained copy keeps the earlier round countable.

## Phase 4: fix, prove the mutants, one bounded re-verify

1. Fix the in-scope findings (see the scope guard below).
2. **Prove each fix**: re-run the exact mutation Phase 2 used to prove the finding.
   It must now fail.
   A fix without a re-run mutant is an assertion, not evidence.
3. Run Phase 0 again on the new head.
4. **One** re-verify round is allowed when the fixes were non-trivial or touched review-relevant code: the reviewers see the new head and findings are adjudicated the same way.
   More than one is the escalation below, not more rounds of this gate.

## Escalation: the two-lens loop

Escalate to the loop in `engineering-workflow` (its step 4, capped at 2 rounds) only when:

- the re-verify round finds a new Critical or High, or
- the diff is security-, migration-, concurrency- or deploy-path-shaped, or
- this gate hit its bound with unresolved Critical or High findings.

Never run the loop and this gate over the same head; that is duplicate spend.

## Scope guard on fixes

Reviewers report findings about code your diff only consumes (another component's endpoint, a shared library, another story's surface).
Those are follow-ups to file or flag, not work for this PR.
Fix only what this diff's own behaviour depends on, and write the rest down in the PR body as accepted or deferred.

## Final report format (the arbiter's output)

The arbiter prefixes a finding with `pre-existing` only when it meets the `pre-existing` rule in `references/code-review.md` (Handling findings), as the first words of its **The bug:** text (`pre-existing: ...`).

### Critical vulnerabilities and breaking bugs

Only items validated by Phase-2 execution or confirmed by the arbiter's reasoning.

- **File/Line:** `path/to/file.ext:line`
- **The bug:** concise description.
- **Empirical evidence:** the failing test log or exact logic trace.
- **Remediation:** the suggested patch.

### Optimizations and code smells

Lower-priority cleanups, performance and architectural adjustments.
Each Medium or Low is adjudicated: fixed, or explicitly accepted with a reason (the report lists the accepted risks).

### Verified safe modules

Which parts of the diff were attacked and stood up, plus an explicit statement of the categories found clean.

## Metrics

Recording is always on; the gate has no metrics switch.
[references/metrics.md](references/metrics.md) defines what is collected, the summary template, and each label; this section binds it to the gate and does not restate it.

- **Recorder:** The session driving the gate records every row; the helper script receives no runtime, effort or usage figures and cannot see a subagent launch.
- **Location:** The record lives in one metrics file per gate pass at the root of the session's scratch directory (`references/runtimes.md`, Scratch files), never in a gate pass's per-pass `--scratch` subdirectory, so a second gate pass in the same session starts a clean record.
  Name the file per pass, for example `metrics.<n>` where `<n>` is the next unused number, or a fresh file from `mktemp '<session scratch>/metrics.XXXXXX'`, so a second pass never appends to the first pass's record.
  The metrics file is never named in any brief and appears in no phase brief or dossier.
  The gate pass gives every pipeline command a per-pass subdirectory of the session scratch as its `--scratch`, so the phase agents receive only that subdirectory and never the directory holding the metrics file (`references/metrics.md`, Independence).
- **Rows:** Each phase launch in a gate pass adds one row, in launch order, with the fields `references/metrics.md` defines: role, runtime, model, effort, duration, start, end, tokens and tool calls.
  A phase launch records the configured runtime, model and effort of the seat it launches.
  Each hunt shard, re-run, re-verify and re-gate launch has its own row, and a failed launch keeps its row.
  Preflight is a command launch: runtime `command`, model and effort `not set`.
  A phase that is unset, disabled, not run, refused before launch or satisfied by artifact reuse launches nothing and has no row.
  The fix step done by the implementing agent itself is not a launch and has no row.
- **Timing:** Each row's duration is the wall-clock time taken immediately before and after its launch, for command and subagent launches alike.
  Take the start timestamp with a command immediately before the launch and the end timestamp when the launch completes, and record both in the metrics file with the row's label.
  Those two instants are the row's `Start` and `End`: the summary shows each as a whole-second UTC timestamp (`YYYY-MM-DDTHH:MM:SSZ`), in the field order `references/metrics.md` defines.
  The end timestamp is taken by the session's first command on the launch's completion signal; the end stamp is itself a command, so there is always a command at the signal.
  The interval therefore includes the session's wake-up latency between the child finishing and that command; this is accepted and is not an error in the row.
  A command launch completes when the command returns.
  A subagent launch completes at its completion signal - the terminal completion or failure notification, or the written report artifact - because a subagent launch returns at dispatch on the runtimes that launch subagents in the background (`references/runtimes.md`): a launch that returns "Async agent launched" has not completed, the end timestamp is not taken at dispatch, and the row stays open until the completion signal arrives.
  The launch completes at the first terminal completion or failure notification to arrive; the report artifact is the completion signal only on a runtime that delivers no notification to the spawner, and the report counts as written when its `REVIEW-RAN:` first line is there.
- **Stopped passes with an in-flight launch:** A pass that stops while a subagent launch is in flight records that row's end timestamp when the in-flight launch's completion signal arrives, before it composes the summary; the stop does not cancel the in-flight launch.
  The wait is bounded: the pass waits for the completion signal no longer than the seat's phase deadline - the `--timeout` the launch was given, 900 seconds by default - measured from the row's start timestamp, and if no completion signal arrives by the deadline it records the row's end timestamp at the deadline expiry and the heading's stop reason names it with a fixed class word, as in `stopped: hunt no completion signal (timeout)`.
  No row reaches the summary open: the summary is composed only after every opened row has its end timestamp, so a stopped pass with an in-flight launch reports a defined duration for that row.
- **Recording a row:** A row is two commands, neither of which is a launch and neither of which gets a row of its own.
  Immediately before the launch: `printf 'start %s %s\t%s\t%s\t%s\n' "$(python3 -c 'import time; n=time.time_ns(); print(f"{n//10**9}.{n%10**9:09d}")')" '<row label>' '<runtime>' '<model>' '<effort>' >> '<metrics file>'`.
  The end timestamp is taken when the launch completes, failed or not, before the launch is classified: before the `reuse:` line is read and before the freshness check runs, so no classification helper counts as launch time.
  A `run <phase>` launch takes the stamp in the same shell command as the launch itself and holds it in the metrics file as a provisional completion record keyed by the row's label: `<launch command>; rc=$?; printf 'pending %s %s\n' "$(python3 -c 'import time; n=time.time_ns(); print(f"{n//10**9}.{n%10**9:09d}")')" '<row label>' >> '<metrics file>'; (exit "$rc")`.
  The wrapper's exit status is the launch's own: the Non-launch classification, the shard driver's stop at the first non-zero exit and the stop reason's exit code all read it.
  The provisional record is keyed by the row's unique label, so no earlier launch's stamp can be misread, and if this launch is killed before the provisional record is written the guard below recovers to a fresh stamp; the record only appends, so the provisional line stays in the file after the end or drop line carries its stamp, and a provisional line is not a row.
  Its `end` line then writes the held stamp read back from the provisional record with the recovery folded into the command, `stamp=$(ROW_LABEL='<row label>' awk '$1 == "pending" && substr($0, length($1) + length($2) + 3) == ENVIRON["ROW_LABEL"] { print $2; exit }' '<metrics file>' 2>/dev/null); [ -n "$stamp" ] || stamp=$(python3 -c 'import time; n=time.time_ns(); print(f"{n//10**9}.{n%10**9:09d}")'); printf 'end %s %s\t%s\t%s\n' "$stamp" '<row label>' '<tokens>' '<tool calls>' >> '<metrics file>'`, and a drop writes the same held stamp with the same guard (Non-launch below).
  The row label reaches the comparison through the shell environment, never an awk assignment operand: an assignment operand processes escape sequences, so a label carrying a backslash would miss its own provisional record and the guard would take a fresh stamp instead of the held one.
  The environment value carries the label verbatim.
  A subagent launch, and a command launch with no classification step, keep the single-command form, its stamp taken when the launch ends - when the command returns, or when the subagent's completion signal arrives: `printf 'end %s %s\t%s\t%s\n' "$(python3 -c 'import time; n=time.time_ns(); print(f"{n//10**9}.{n%10**9:09d}")')" '<row label>' '<tokens>' '<tool calls>' >> '<metrics file>'`, where `<tokens>` and `<tool calls>` are written exactly as the summary's cells read: the number, or `not reported`.
  If the held stamp is missing or empty when the `end` or `drop` line is written - the wrapper was killed before the provisional record was written - the launch is over by the time the session reads the missing record, so the guard above takes the stamp immediately with the standard stamp command and writes that stamp; the documented commands never append a missing or empty stamp, because the record only appends and a poisoned line cannot be removed by following the skill. This is the recovery for a killed `run` wrapper, the same bounded recovery a stopped pass gets for an in-flight launch's deadline.
  An `end` or `drop` line is written only when the stamp it carries is this row's: a stamp that is missing, empty, or older than the row's start stamp is a record error the summary refuses.
  A row label is unique within the gate pass and is neither `start` nor `end`, the reserved labels of the two gate pass timestamps below.
  A row label contains no tab or newline.
  A row label names the seat or step the launch filled, such as `preflight`, `sweep`, `hunt 1/2` or `preflight (re-gate)`, and holds no quote.
  The runtime, model and effort values the record commands interpolate carry the same constraints: no tab, no newline, no quote, no backslash, and no local path or credential-shaped value - they are the seat's public display identifiers, resolved from its configuration before recording.
  Credential-shaped means matching a credential shape, the generic shapes the skill carries with it: a provider key prefix - `sk-`, `ghp_`, `gho_`, `ghs_`, `ghu_`, `ghr_`, `github_pat_`, `lin_api_`, an `xox`-prefixed app token, an AWS `AKIA` key or a Google `AIza` key - followed by at least eight further key characters, or a PEM private-key header.
  The session validates each resolved value as data before the record command runs, checking the value itself and not trusting its shell quoting, because shell quoting protects the command's words but not the tab-delimited record.
  A value that breaks a constraint is rejected without echoing it: the record is left untouched, the seat is not launched, the gate stops with a fixed reason, and the value is corrected in the seat's configuration.
  The same interpolation covers the substituted paths: a `<metrics file>`, `<agent log>` or `<session scratch>` path containing a `'` has each `'` written as `'\''`, the shell-quoting rule in `references/runtimes.md`.
- **Non-launch:** A launch that launched nothing records a drop in place of the end line, `printf 'drop %s %s\n' "$(python3 -c 'import time; n=time.time_ns(); print(f"{n//10**9}.{n%10**9:09d}")')" '<row label>' >> '<metrics file>'`; a dropped label is not a row and is never reused.
  A `run <phase>` launch's drop writes the held stamp read back from the provisional record the wrapper held at the launch's completion, before the classification below, with the same missing-or-empty guard: `stamp=$(ROW_LABEL='<row label>' awk '$1 == "pending" && substr($0, length($1) + length($2) + 3) == ENVIRON["ROW_LABEL"] { print $2; exit }' '<metrics file>' 2>/dev/null); [ -n "$stamp" ] || stamp=$(python3 -c 'import time; n=time.time_ns(); print(f"{n//10**9}.{n%10**9:09d}")'); printf 'drop %s %s\n' "$stamp" '<row label>' >> '<metrics file>'`.
  A `run <phase>` launch launched nothing when it exits 0 on the phase's own `reuse:` line (the first `reuse:` line the script writes on stderr, also kept in the run's `<phase>.reuse-line`) reading `reuse: hit <identity> from run <dir>`, or when it exits non-zero and the phase's agent log is absent or stale.
  The agent log is the run directory's `<phase>-agent.err`: `hunt.<k>-agent.err` for shard k of a sharded run, `N >= 2`, and `hunt-agent.err` for an unsharded hunt, `--shard 1/1` included, which the script's shard plan treats as unsharded.
  The script creates it when the agent command starts and keeps it through any failure, but a refusal before the launch can leave an earlier attempt's log standing, so freshness - not presence - is the signal: the log is fresh when its modification time is at or after the row's start timestamp, and a launch whose log is absent or stale launched nothing.
  Judge freshness at the nanosecond resolution the stamps carry, never at whole seconds: `python3 -c 'import os,sys; p,s=sys.argv[1],sys.argv[2]; a,b=s.split("."); print("fresh" if os.path.exists(p) and os.stat(p).st_mtime_ns >= int(a)*10**9+int(b) else "stale")' '<agent log>' '<row start stamp>'`, which prints `fresh` or `stale`, where `<row start stamp>` is the timestamp of the row's `start` line in the metrics file.
  Neither signal is an exit code: the script reuses exit codes for post-launch failures too, a changed predecessor input, a primary-checkout tripwire and a status-file failure among them.
  The reuse signal applies only to the launches the script treats as unsharded: `run sweep`, and `run hunt` without `--shard` or with `--shard 1/1`; a sharded run, `N >= 2`, always prints its `reuse:` line as a miss and never reuses.
  Every other launch keeps its row, failed or not: a `run` launch whose agent was killed by its timeout, changed the primary checkout, or saw a predecessor input change while it ran, and every launch that is not a `run` launch, a command launch such as preflight and a subagent launch alike.
  On the subagent path the row opens after `dossier` succeeds, so a `dossier` refusal never opens a row and a `record` exit never drops one.
- **Gate pass timestamps:** At the start of the gate pass, before any launch, record invocation_start with `printf 'start %s start\n' "$(python3 -c 'import time; n=time.time_ns(); print(f"{n//10**9}.{n%10**9:09d}")')" >> '<metrics file>'`; immediately before the closing summary is composed, record invocation_end with `printf 'end %s end\n' "$(python3 -c 'import time; n=time.time_ns(); print(f"{n//10**9}.{n%10**9:09d}")')" >> '<metrics file>'`.
  invocation_end is recorded after every opened row's end timestamp: no row's end is recorded after invocation_end, and a record whose row ends after invocation_end is a record error the summary refuses.
- **Not reported:** Tokens and Tool calls read `not reported` unless a runtime usage read returns them for the launch; a figure is never estimated.
- **Totals:** The summary's totals follow `references/metrics.md`: elapsed wall-clock from invocation_start to invocation_end, and per figure the sum of the launch-scoped figures that were reported, `not reported` when none was.
  Durations, elapsed and totals are computed from the recorded timestamps and figures; none is estimated.
- **Summary:** Every gate pass, a stopped one included, ends its closing report with the summary of rows and totals in the template `references/metrics.md` defines, with every field filled or labelled as that reference defines (`not reported`, `cumulative`, `partial`, or, when the gate pass performed no launch, `no launches` with `not applicable` totals), and the end state or stop reason.
  A gate pass with no story key fills the heading's `<story key>` with `not set`.
  The heading's end state or stop reason is a public label, never free text or a raw diagnostic: it is composed from the gate's public identifiers - the phase label, the step and the exit code - and a fixed failure-class word, as in `stopped: sweep failed (exit 17)` or `invalid scratch directory`; a raw diagnostic can carry a path or a secret, so it stays in the run's log and never enters the summary.
  The summary is composed beside the arbiter's stamped artifact; the stamped artifact is never edited.
  The summary contains no secrets, no local path and no scratch path.
- **No post:** The summary goes in the gate's closing report; the gate posts nothing to the tracker.

## Guardrails

- No fixes before Phase 2.
- Reviewers are read-only against the working tree: the hunter writes only in its throwaway checkout, and neither the hunter nor the arbiter edits the branch.
  Only the implementing agent commits.
- Do not trust a finding's label: Phase 2 disproves Phase 1's guesses, Phase 3 disproves Phase 2's false alarms, and the re-run mutants disprove your own fixes.
- Verdicts are per finding, not a score: report exactly what was attacked and what survived.
- Never use review output as proof that tests pass; run the tests.
- This gate is not the review of record.
  Never merge on this report: the PR still needs CI and the reviewer and adjudicator gate in `references/code-review.md`, and the pre-PR hunter run never counts as the PR review.
