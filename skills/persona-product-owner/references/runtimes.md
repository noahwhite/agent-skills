<!-- GENERATED from shared/runtimes.md by scripts/vendor_shared.py. Edit the source, then rerun the script. -->

# Runtime capability map

The skills name capabilities, not tools.
This table maps each capability to Claude Code and OpenCode V2; OpenCode V1 guidance is legacy, untested; a V1 observation recorded with its version in a cell is an observation, not V1 guidance.
The V2 guidance targets the version in `.opencode-version` at the root of the agent-skills repository, from `@opencode/cli`, pinned by the discovery CI check; discovery is not end-to-end verification of delegated workflows or review models.
V2 supported legacy fields are translated in memory; migration to native syntax is optional, not a claim that every V1 field is broken.
If your runtime is not listed, map each capability to its closest equivalent and say which one you used.

| Capability | Claude Code | OpenCode (version-qualified) |
|---|---|---|
| Todo list (visible plan) | `TaskCreate` / `TaskUpdate` (older builds: `TodoWrite`) | V2: `todowrite` only when `experimental.todo: true` and exposed by the harness; otherwise checklist file (including primary sessions); V1: `todowrite` |
| Load a skill | `Skill` tool | `skill` tool |
| Spawn a subagent | `Agent` tool, `subagent_type` and optional `model` | V2: `subagent` tool and permission action; V1: `task` tool, `subagent_type` |
| Define a reusable subagent | `.claude/agents/<name>.md` | `.opencode/agents/<name>.md`, `mode: subagent` |
| Choose a subagent's model | `model` parameter, or the agent file's `model:` | V2: agent file `model: provider/model#variant`; V1: `model: provider/model` and separate `variant:` |
| Choose a subagent's reasoning effort | `effort` parameter (`low`, `medium`, `high`, `xhigh`, `max`) | V2: `#variant` in the agent model reference; V1: separate `variant:` (provider-specific, for example `high` or `max`) |
| Ask the user a question | `AskUserQuestion` | `question` |
| Wake the manager (merge approval) | `SendMessage` | no push capability; the approvals file plus the manager's watcher is the delivery path |
| Run a shell command | `Bash` | V2: `shell`; V1: `bash` |
| Fetch a URL | `WebFetch` | `webfetch` |
| Hosted evidence (the artifacts a session published for itself) | reachable where the session published artifacts from its own conversation on `claude.ai`: list and download them in that conversation's artifact view, and delete a single artifact with that product's per-artifact delete action; where no per-artifact delete action is exposed, the map gives none and the copy stays | none: an OpenCode session publishes no hosted artifacts, so there is nothing to list, download, or delete |
| Scratch base directory | `$CLAUDE_JOB_DIR/tmp` in background jobs, else `profile.workspace.scratch_dir` | `profile.workspace.scratch_dir` |
| Session label (for agent stamps) | the session or job name if set, else the session id | the session title if set, else the session id |
| Tracker writes from a subagent | a subagent's write can be denied by the auto-mode permission check; only the owner grants it | V2: agent `permissions` rules for `shell`; V1: `permission.bash`; probe the actual write path |
| Read a subagent's usage (duration, tokens, tool calls) | Observed on 2.1.312: a background subagent's completion notice carries a usage block with `subagent_tokens` (one total), `tool_uses` and `duration_ms`, with `tool_uses` 2 for a launch asked to run one command; no input, output or cache token breakdown. The run metrics reference records each figure as returned | V2 `opencode run`, observed on v2.2.0 (the discovery pin above, the version in `.opencode-version` at the root of the agent-skills repository, is not necessarily the version this was observed on): the default output carries no usage figure, so both figures come from `opencode session export <session id>` after the launch exits: Tokens is `.info.tokens` `input` + `output` + `reasoning`, with `cache.read` and `cache.write` excluded, and Tool calls is the count of `type: "tool"` parts in the `content[]` of `type: "assistant"` messages, each part counted once; both figures cover the top-level session only, and child and subagent sessions are excluded; the session id comes from the procedure in the "Usage from shell-launched agents" rule. V2 `subagent` tool launches: `not observed`, not run. V1 (legacy, not V2 guidance), observed on 1.19.3: default `opencode run` output carries no usage figure (`not reported`); `opencode run --format json` emits one `step_finish` event per model step with `part.tokens` (`total`, `input`, `output`, `reasoning`, `cache`) and one `tool_use` event per tool call, each event with a millisecond `timestamp`, and no run total or tool-call count field; a `task` subagent's result carries its text, session id, model and start and end times, and its tokens and tool calls are `not reported`; its `--format json` notes are legacy and are not a V2 usage source. The run metrics reference records each figure as returned |
| Persistent memory (the agent-written store the "Retire superseded memory" rule of the engineering-practice capability (`shared/engineering-practice.md`) acts on; that rule does not apply where a cell reads `none`, and where a cell reads `not observed` the agent reports the rule as unchecked rather than skipping it silently) | Observed on 2.1.281: a per-project directory `~/.claude/projects/<key>/memory/`, keyed by the session's working directory with each `/` and `.` replaced by `-` (for example `/workspace` keys `-workspace`), so two directories can share one key (`/srv/app.v1` and `/srv/app-v1`) and each worktree has its own store; it holds one Markdown file per note and a `MEMORY.md` index of one-line links to the notes, which is loaded into each session's context; the agent edits notes and the index with its file tools (`Read`, `Write`, `Edit`) and deletes a note file with `rm` through `Bash`, the path quoted as one argument | V2, checked on 2026-11-09 against the version then in `.opencode-version` at the root of the agent-skills repository: `not observed` (the CLI lists no memory command and no memory file was found under its config or data directory, which does not show that no store exists); V1: `not observed` |

## Rules that follow from the map

- **Merge-approval wake.** The delegated engineer records the request in the approvals file before it wakes the manager.
  The wake is a prompt to read the file, never the record itself.
  Where the runtime has no push capability, the approvals file plus the manager's watcher is the delivery path.
  The handshake is defined once in the merge-approval capability.
- **Scratch files.** Create exactly one scratch directory for the session's lifetime with `mktemp -d` inside the base directory the runtime or the profile gives, and use it for every scratch artifact of the session: gate dossiers, throwaway checkouts, agent config homes, checklist files, and subagent inputs.
  The base directory is the runtime's own scratch directory when the runtime provides one (the capability row above), else `profile.workspace.scratch_dir`; it is a base only, never the directory a session works in, and the runtime's base wins when both exist.
  A skill passes each voter, engineer, or QA only its own subdirectory of the session directory, never the session directory itself and never another role's files, so that no voter is handed another voter's votes or inputs.
  Pass every other subagent and shell-launched agent you start the session's directory or a directory inside it.
  A subagent or agent handed the session's directory or a subdirectory of it uses that as its own session's scratch directory instead of creating another; a checkout or worktree it is handed to work in is never its scratch directory.
  When neither the runtime nor `profile.workspace.scratch_dir` gives a directory, create one with a standalone `mktemp -d` and use it for the whole task.
  A base that cannot be created or written falls back the same way.
  Keep the base outside every repository under review: a session directory inside a checkout shows up as untracked work and fails the clean-tree preflight.
  Never write to a fixed file directly under the base directory or under `/tmp`; parallel sessions collide there.
  The one deliberate exception is the merge-approval rendezvous, which is an engagement's shared file rather than a session's scratch (the merge-approval handshake).

  ```bash
  # One scratch directory per session: inside the base directory when there is one. Run it once
  # per session. Pass each voter, engineer, or QA only its own subdirectory of the printed path,
  # and every other subagent and shell-launched agent the printed path or a directory inside it.
  # scratch_base is the runtime's scratch base when it gives one, else profile.workspace.scratch_dir,
  # and is empty when neither gives one. A relative base is refused, not resolved.
  case "${scratch_base:-}" in /*) ;; *) scratch_base="" ;; esac
  if [ -n "$scratch_base" ] && mkdir -p -- "$scratch_base" && [ -w "$scratch_base" ]; then
    scratch="$(mktemp -d -- "${scratch_base%/}/session.XXXXXX")" || scratch="$(mktemp -d)"
  else
    scratch="$(mktemp -d)"
  fi
  if [ -z "$scratch" ] || [ ! -d "$scratch" ]; then
    printf 'could not create a scratch directory\n' >&2
    exit 1
  fi
  printf '%s\n' "$scratch"
  ```
- **Nested subagents.** A delegated agent that runs a review gate spawns subagents of its own.
  Claude Code allows that.
  OpenCode V2 defaults `experimental.subagent_depth` to 1; top-level `subagent_depth` is ignored with a warning.
  The built-in `general` cannot launch children: use a custom child with a `subagent` allow rule and `experimental.subagent_depth: 2` (example below), or launch review roles as shell commands per the shell-launched agents rule.
  Alternatively the primary session can run review roles after the delegated agent hands back its PR, only when the calling skill permits that handback boundary.
  V1 legacy guidance: raise top-level `subagent_depth` to 2 and grant `permission: { task: allow }` to the child.
  Both versions also need skill loading available; V2 uses the `skill` permission action, while V1 uses `permission.skill` / `tools.skill`.
  A coordinator started as a subagent cannot tell that it is one: the runtime documentation read for this rule gives no in-agent signal that identifies a subagent in every mode.
  A signal observed on one runtime or mode is recorded with its version and date and is not relied on; for example, a nested coordinator called the `SubagentHandback` tool in the SKL-95 run (`docs/qa-evidence/SKL-95/raw-output-round-2.txt`).
  So a spawner that starts a coordinator as a subagent states so in the brief, and a nested coordinator whose skill takes that input (for `story-to-done`, `nested=yes`) launches its roles in the foreground, so each call returns the role's handback to it; where this map gives it no foreground subagent launch, it stops and reports rather than launching a role as a subagent.
  A role launched by the shell-launched agents rule below (`runtime: command` or `runtime: codex`) is a process the coordinator waits on, so it needs no foreground subagent launch and that stop never applies to it.
  Claude Code: the fork-mode gate decides whether a nested coordinator can launch in the foreground.
  `CLAUDE_CODE_FORK_SUBAGENT` is on by default (from v2.1.302; interactive terminal from v2.1.232); set it to `0` to turn it off.
  While it is on, the main conversation cannot wait for a subagent in interactive terminal, VS Code or desktop sessions; in `claude -p` and the Agent SDK it can.
  So with fork mode on in an interactive terminal, VS Code or desktop session, a nested coordinator has no foreground subagent launch.
  The docs also say that in an interactive terminal a spawning subagent waits for its background nested subagents, and that under `claude -p` and the Agent SDK a background nested subagent may report to the main conversation if it outlasts the spawning subagent.
  `SubagentHandback` is documented as a delivery tool, provided only in auto mode to local non-fork subagents (v2.1.271 or later), not as a way to detect being a subagent.
  Sources, read 2026-10-30: [sub-agents](https://code.claude.com/docs/en/sub-agents.md), [env-vars](https://code.claude.com/docs/en/env-vars.md), [tools-reference](https://code.claude.com/docs/en/tools-reference.md).
  Observed on Claude Code v2.1.312, 2026-10-30: with fork mode on, a nested launch with no background flag returned asynchronously, and the `Agent` tool schema had no `run_in_background` parameter.
  Observed in SKL-94 QA round 1 Run 1 (`docs/qa-evidence/SKL-94/README.md`): a nested Claude Code coordinator launched QA in the background, its turn ended before QA handed back, and QA's handback never reached it; one run, recorded, not a general rule.
  OpenCode V2: [Tools](https://opencode.ai/v2/docs/tools) (read 2026-11-17, with the CLI at the version in `.opencode-version`; the page names no version) documents no foreground form of the `subagent` call: "Subagents always run in the background", and the parent receives a `<subagent>` message when the child goes idle.
  So a nested coordinator on OpenCode V2 has no foreground subagent launch.
  OpenCode V2 depth: [Config](https://opencode.ai/v2/docs/config) says `subagent_depth` "Defaults to `1`, so a subagent cannot start another subagent", so each hop below the primary session takes one level.
  A top-level spawner -> coordinator -> role -> reviewer chain needs `experimental.subagent_depth: 3`; when the spawner is itself a subagent, add one level per hop above it (4 when the spawner is a direct child of the primary session).
  The depth-2 example below stays for its use: a top-level coordinator whose delegated agent runs reviewers.
- **Delegated working directory.** A delegated agent (a subagent) starts in the working directory of the session that spawns it, and no runtime in the map lets the delegating session set that directory to a chosen path.
  The delegating session therefore creates the per-story worktree itself before the spawn and names its absolute path in the brief, and the delegated agent addresses every file and git command to that path, by absolute path or `git -C <path>`.
  A runtime's own worktree isolation does not replace the per-story worktree, because it chooses its own branch, base and lifetime.
  Removing the worktree is not part of the spawn and stays with the existing branch and worktree rules and the `cleanup` skill.
- **Tracker writes from a subagent.** State only what was observed.
  On Claude Code, on 2026-10-21 a subagent's tracker write was denied by the auto-mode permission check, although a matching `permissions.allow` rule existed.
  The same write passed in a later session after the owner's own message in that session asked for PO tracker writes.
  Approval relayed by the facilitator was not accepted.
  An agent's edit of the auto-mode allow list was denied as self-modification, so only the owner can grant the permission.
  The remedy is an owner action: state the authorization in the session before the ceremony, or add the permission themselves.
  The preflight probe in Step 1 of `story-refinement` is the deciding check; an allow rule alone was not sufficient.
  On OpenCode V2, use the agent's ordered `permissions` rules with action `shell` for CLI writes; V1 uses the agent file's `permission.bash` setting.
  MCP writes have their own permission path; the real preflight probe remains decisive, not the presence of a shell allow rule.
- **Hosted evidence.** A skill that touches hosted evidence reads this row and names no host itself.
  A capability the row gives but the session cannot reach is a failure the skill reports loudly, with a non-zero exit and an error line naming it, never a silent skip and never a pass.
- **Todo availability.** The record of work is required in every runtime; only its storage differs.
  OpenCode V2 ships todos off by default (`experimental.todo: true` opts in, and the harness must still expose the tool), so the checklist file is what every session falls back to when no todo tool is exposed (see `references/todo-tracking.md`).
- **Models.** A skill that asks for a specific model role (reviewer, adjudicator) takes the model from the profile.
  If the runtime cannot run that model, stop and say so; do not silently substitute another model for a review of record.
  A gate phase launched through `run-adversarial-pipeline.sh` takes the model id with `--model` and, when the consumer configures one, an availability probe with `--probe-cmd`; the script never resolves or substitutes a model.
  The script reads only a phase's own stderr, its stdout log and its artifact, never a runtime's session log or event stream: a runtime that reports provider errors only there must surface them on the phase's stderr in its `--agent-cmd` template, or a rate-limited or unauthorized model cannot be diagnosed.
  A phase killed by its `--timeout` exits 19, and a failed availability check exits 20 unless the phase deadline expired during the check, in which case the timeout-kill rule (19) applies; report either as a failed phase, never as a clean one.
  A gate-script phase's `--timeout` bounds its work against a provider (the availability check, the checkout, the agent command); the local bookkeeping around them is not bounded.
  While it spends model budget it reports progress on stderr (first after a second, then at least every 30 seconds) and ends with one completion line carrying the elapsed time and the phase's own exit status, on failure as well as success and that line is the last one the phase itself writes, so its status is the process's (teardown output can follow it, and a SIGKILL leaves no line); a phase that cannot deliver its report fails the process while staying accepted; a dossier and record subagent flow has no such lines.
  The same holds for a reasoning effort a skill asks for: if the runtime or model does not offer that level, stop and say so; never substitute another level.
  On Claude Code, `CLAUDE_CODE_EFFORT_LEVEL` overrides every subagent's effort and removes the `effort` parameter; if it differs from the effort a skill asks for, stop and say so.
  `CLAUDE_CODE_SUBAGENT_MODEL_FORCE` is an on/off flag: when it is on, the `model` parameter is removed and a subagent runs on `CLAUDE_CODE_SUBAGENT_MODEL`, or on the main session's model when that is unset or `inherit`; if that model differs from the one a skill asks for, stop and say so.
  Under the flag, a fork and a skill that runs in a subagent with `model: inherit` still run on the main session's model, and the built-in Explore subagent runs on its own listed model when only the flag is set; never use one of these for a model-pinned role.
- **Shell-launched agents.** An agent with `runtime: command` or `runtime: codex` in the profile runs as a separate process.
  Give it its prompt as a file and read its result from its output file.
  Fill a `command` template's placeholders (`{prompt_file}`, `{output_file}`, `{checkout}`, `{model}`, `{effort}`, `{session_title}`) with `scripts/fill-command-placeholders.py`, which ships with every skill, never by pasting a value into the text.
  It reads the `command` text unchanged on stdin and prints it with each placeholder it is given replaced by `${VAR+"${VAR}"}`, a reference to an environment variable, for example `python3 <skill dir>/scripts/fill-command-placeholders.py prompt_file=AGENT_PROMPT_FILE output_file=AGENT_OUTPUT_FILE < <template file> > <launch file>`.
  The launch then runs `bash <launch file>` with each value in its variable, single-quoted in the assignment with each `'` written as `'\''`, for example `AGENT_PROMPT_FILE='<prompt_file>' AGENT_OUTPUT_FILE='<output_file>' bash <launch file>`.
  The replacement is the same in every context, so the template is never parsed: a placeholder may stand unquoted (`--file {prompt_file}`), inside double quotes (`< "{prompt_file}"`, `out="{output_file}"`), inside `$(...)`, backticks or an unquoted here-document, and a value with a space, a quote, `$`, a backtick, a backslash, `;` or a newline arrives as one literal word, never as shell code.
  Like any shell variable it does not expand inside single quotes, `$'...'` or a quoted here-document (`<<'EOF'`), so a template never puts a placeholder there.
  The helper refuses (exit 2) a placeholder right after a backslash, whatever the number of backslashes and across `\`-newline continuations, because the backslash can escape the reference's `$` (inside backticks bash removes one level of backslashes before the inner parse); keep a literal backslash apart from the placeholder, as in `"a\\""{prompt_file}"`.
  The reference is right for one shell parse, so a template never hands a filled placeholder to a second parse such as `eval` or `bash -c "..."`.
  Never leave its stdin on the terminal (a CLI agent run in the background otherwise waits on stdin until it times out): redirect stdin from the prompt file when the CLI reads its prompt on stdin, as Codex does with `-`, and from `/dev/null` otherwise.
  For `runtime: codex`, the base command is `codex exec -m <model> -s read-only --skip-git-repo-check --cd <checkout> -o <output_file> - < <prompt_file>`.
  `--skip-git-repo-check` is part of the base command: Codex otherwise refuses to run in a directory that is not a git repository, such as a scratch directory a launch is handed, and exits at once with "Not inside a trusted directory".
  When the launch has a reasoning effort, add `-c model_reasoning_effort=<effort>` (observed on the Codex CLI, whose session header then reads `reasoning effort: <effort>` for each of `xhigh` and `max`); if the CLI or the model rejects that level, stop and say so, never dropping the flag or substituting another level.
  The `-` makes Codex read the prompt from stdin, which here is the prompt file, so a long prompt never hits the argument-length limit and nothing waits on a terminal.
  Codex's `read-only` and `workspace-write` sandboxes need bubblewrap on Linux; where it cannot start, every command fails with a `bwrap:` error and the review comes back empty.
  ⛔ That error means the reviewer cannot run as configured: report the review unavailable, never empty or clean, and do not substitute another reviewer.
  The fix is to make the sandbox work (for example, allow unprivileged user namespaces on the host or container).
  `-s danger-full-access` is acceptable only when the operator has confirmed that the whole session already runs inside an outer sandbox they control, such as a disposable container or VM holding no credentials beyond what the review needs; the profile or an overlay records that confirmation, and an agent never assumes it.
  A worktree is not that boundary: it only keeps edits out of the main checkout, while the process can still read credentials, reach the network, and write anywhere the user can.
  Under that flag, run every phase against a throwaway detached worktree, never the primary checkout, and afterwards confirm that `git status --porcelain` of the primary checkout is unchanged.
- **Usage from shell-launched agents.** The run metrics reference records what each launch returns; this bullet states what was observed and, for OpenCode V2 `opencode run`, how a launch's usage is read.
  For `runtime: codex`, observed on codex-cli 0.163.0: `codex exec` prints `tokens used` and one total on stderr; with `--json`, the `turn.completed` event carries `usage` (`input_tokens`, `cached_input_tokens`, `cache_write_input_tokens`, `output_tokens`, `reasoning_output_tokens`) and each tool call is a `command_execution` item, with no tool-call count or duration field (`not reported`).
  Any other codex version is `not observed` until it is run.
  For `runtime: command` launches whose command invokes `opencode run` on OpenCode V2, observed on v2.2.0, usage comes from the launch's session export, never from its output.
  A metrics-on launch runs in the default output format, with no `--format json`.
  No Tokens or Tool calls figure is derived from `step_finish` or other stream events: on v2.2.0 the stream emitted one `step_finish` for a session of two model steps, so summing it undercounts.
  The session key is a launch-unique `--title`: a title no other session carries, which `story-refinement` fills through a role command's `{session_title}` placeholder.
  A launcher that does not fill the placeholder gives its launches no launch-unique title, so their usage is `not reported`.
  Metrics-on launches that this repository's skills control omit `--standalone`, so the session stays in the shared background service where the lookup below resolves it, and never use `--continue`.
  A consumer profile's own OpenCode voter wrapper that passes `--standalone` is outside this repository and is not changed by it.
  After the launch exits successfully, its session id is the id of the one entry of `opencode session list --format json --max-count 1000`, run from the launch's working directory, whose `title` equals the launch's title.
  Zero or more than one match records `not reported` for both cells; the newest session, or a session no other launch has claimed, is never taken in its place.
  An empty title matches no session, so it also records `not reported` for both cells.
  Two concurrent launches in one project each resolve their own session, because their titles differ.
  The usage is read from `opencode session export <session id>`.
  On v2.2.0, output of `opencode session` written to a pipe or a command substitution stopped at 262144 bytes, so a longer export did not parse; the list and the export are therefore written to files in a directory of their own inside the launch's scratch directory, never read through a pipe, and the directory is removed once the figures are read.
  Tokens is `.info.tokens` `input` + `output` + `reasoning` of the export, and Tool calls is the count of `type: "tool"` parts in the `content[]` of `type: "assistant"` messages, each part counted once.
  Cache read and cache write (`.info.tokens.cache`) are excluded from Tokens.
  The figures cover the top-level session only: a child or subagent session the launch spawns is a separate session, absent from the list, and its usage is excluded; the spawn itself is one tool part of the parent.
  A launch that resumes a session by explicit id (`-s <session id>`) exports that id in place of the lookup, and both figures are marked `cumulative`: the export covers the whole session, and v2.2.0 names no launch-scoped figure, since per-message `tokens` are per step.
  A list or an export that fails (on v2.2.0 an unknown id exits 1 with `Session not found`) or does not parse, or a missing session id, records `not reported` for both cells, and an absent field, or, for the tool count, an export with no messages or an assistant message without a `content` array, records `not reported` for its own cell; the launch counts toward the `partial` label of each affected total, and a cell never reads `0` and never carries another session's figure.
  The list and the export read the launch's usage after its end timestamp is taken, so they are not part of its Duration.
  Only the two derived figures are recorded; the raw export, prompts and tool output are never written to the summary, the story or the repository, and the export file exists only in the scratch directory until the figures are read.

  ```bash
  # Read one `opencode run` launch's usage (OpenCode V2, observed on v2.2.0) after it exits
  # successfully. Run it from the launch's working directory with `title` set to the launch's
  # unique --title and `scratch` set to the launch's own scratch directory; for a launch that
  # resumed a session by explicit id, set `resume_id` to that id instead, and both figures print
  # marked `cumulative`. The list and the export go to files, never through a pipe, and are removed
  # when the subshell exits, an interrupt included. A figure that cannot be read stays
  # `not reported`, and the failing command prints the reason on stderr.
  (
    tokens='not reported'
    tool_calls='not reported'
    mark=''
    dir=''
    id=''
    trap 'rm -rf -- "$dir"' EXIT
    trap 'exit 130' INT TERM HUP
    if dir="$(mktemp -d "$scratch/opencode-usage.XXXXXX")"; then
      if [ -n "${resume_id-}" ]; then
        id="$resume_id"
        mark=' cumulative'
      elif [ -n "${title-}" ] &&
        opencode session list --format json --max-count 1000 > "$dir/list.json"; then
        id="$(jq -er --arg t "$title" '[.[] | select(.title == $t)]
          | if length == 1 then .[0].id else error("not exactly one session titled \($t)") end' "$dir/list.json")" || id=''
      fi
      if [ -n "${id-}" ] && opencode session export "$id" > "$dir/export.json"; then
        tokens="$(jq -e '.info.tokens
          | if ([.input, .output, .reasoning] | all(type == "number")) then .input + .output + .reasoning
            else error("a token field is absent") end' "$dir/export.json")$mark" || tokens='not reported'
        tool_calls="$(jq -e 'if (.messages | type) != "array" or (.messages | length) == 0
          then error("the export has no messages")
          elif any(.messages[]; .type == "assistant" and (.content | type) != "array")
          then error("an assistant message has no content array")
          else [.messages[] | select(.type == "assistant") | .content[] | select(.type == "tool")] | length end' "$dir/export.json")$mark" || tool_calls='not reported'
      fi
    fi
    printf 'tokens: %s\ntool calls: %s\n' "$tokens" "$tool_calls"
  )
  ```

  For any other `runtime: command` program, arbitrary `command` programs have no common usage contract.
  `not observed` means the runtime or version line was not run; `not reported` means it ran and returned no figure.

## Roles without MCP tools

A skill that launches a role with no MCP tool exposed reads this section.
A role with MCP tools loads their definitions, which can outweigh its whole brief many times over, and can write to any system they reach.
A voter keeps no tool and answers from its brief; a product owner keeps the shell, file and skill tools and uses the tracker CLI.
A tracker reference's MCP fallback is not available to such a role, so a CLI write that fails is a denied write.
A tool-free role writes no file: it returns its input or value as its final message (a command seat on stdout), and the facilitator writes it verbatim to the file the skill names for that role; a command seat's `{output_file}` is that file.

- **Claude Code subagent.** Name an agent definition in the role's `agent` field; without one the role runs as a general-purpose subagent with the session's MCP servers.
  A voter definition carries `tools: []` and `disallowedTools: mcp__*`.
  A product owner definition names no `tools` and carries `disallowedTools: mcp__*`.
  Start a new session after adding a definition.
- **OpenCode V2 command seat or subagent.** Pass `--agent ID`, or name the role's `agent`, with an agent file whose `permissions` deny action `*` first and then allow only what the role keeps; a subagent needs `mode: subagent` or `all`.
  The agent-skills repository's `.opencode/agents/` holds one for each role, for command seats, where `--model` sets the model.
  A subagent takes its model from its agent file, so each native voter needs its own file carrying that voter's `model`.
  A product owner file's `external_directory` rules name the session's scratch base and the directory the skills resolve to; a clone or scratch base kept elsewhere replaces those paths.
  Before launching that seat, the facilitator checks that the product owner's scratch directory lies under a named base, and stops naming the mismatch if it does not.
  Configured MCP servers still connect; the deny keeps their tools and instructions out of the role's context.
- **Antigravity command seat.** Keep the CLI's MCP configuration free of servers and deny `mcp(*)` in `--settings`; the deny rule blocks calls and is not known to stop definitions loading.
  A voter also denies `command(*)`, `read_file(*)`, `write_file(*)`, `read_url(*)` and `execute_url(*)`.
- **Any other runtime, and every new seat.** Before its first ceremony, ask the seat to list its tools and run nothing; any tool in a voter's answer, or an MCP tool in a product owner's, means it is not isolated.

## OpenCode V2 configuration and invocation

Use native V2 syntax in new examples, keeping each agent or command entry entirely native or entirely legacy rather than mixing nested formats.
`permissions` is an ordered array of `{action, resource, effect}` rules; the last matching rule wins, so broad rules precede exceptions.
V2 action `subagent` replaces V1 `task`, and `shell` replaces V1 `bash`.
This custom child can run nested reviewers when the parent's permissions also allow launching it:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "experimental": { "subagent_depth": 2 },
  "agents": {
    "delegated-engineer": {
      "description": "Implement a story and run its review gates",
      "mode": "subagent",
      "model": "anthropic/claude-sonnet-4-5#high",
      "permissions": [
        { "action": "subagent", "resource": "*", "effect": "allow" },
        { "action": "skill", "resource": "*", "effect": "allow" }
      ]
    }
  }
}
```

The model above illustrates syntax, not a substitute for a profile's required role model.
Scope child-agent permissions to the review roles needed where possible, and check the actual exposed tools before delegation.
For CLI tracker writes, a V2 agent permission rule has the shape `{ "action": "shell", "resource": "linear *", "effect": "allow" }`; this does not authorize unrelated write paths or override a denial elsewhere.

### Automation

For the V2 CLI at the version in `.opencode-version` at the root of the agent-skills repository, use `opencode run --agent ID --model provider/model#variant "PROMPT"` for automation, not flags on the root interactive command.
Replace placeholders with a real configured agent ID and the exact required provider, model, and variant.
The root TUI rejects `--agent` and `--model`; V1 root invocations using those flags are legacy guidance, not V2 commands.
Check `opencode --version` and `opencode run --help` on the installed binary before relying on its invocation contract.
For long or sensitive briefs, use a prompt file through the supported invocation path rather than placing secrets in argv, and obey the shell-launched agents stdin rule above.

### Interactive sessions

Use configuration defaults (`default_agent` and root `model`) and reusable agent files for interactive startup, or command frontmatter to select an explicit agent and `model: provider/model#variant` for that command.
Selecting a primary agent does not change the session model, and changing `default_agent` does not replace the agent already stored on an existing session.
The root `model` default can retain its `#variant` for fresh sessions; a root default or primary agent file alone does not pin an existing session's model and effort, so verify the effective model and variant on a resumed or already-selected session.
Use an explicit command model reference for a variant-pinned interactive role and verify the effective model before starting the role.
For per-process defaults, `OPENCODE_CONFIG_CONTENT` can supply inline configuration with a private server (`opencode --standalone`), rather than assuming a previously started shared server adopts a new client's environment.
For example, `OPENCODE_CONFIG_CONTENT='{"default_agent":"build","model":"anthropic/claude-sonnet-4-5"}' opencode --standalone` sets fresh-session defaults, not a guarantee for a resumed session or reasoning variant.
Do not change shared service settings or restart another session's server to force a role's defaults.

Authoritative V2 references:

- [Agents](https://opencode.ai/v2/docs/agents): model references, custom children, and ordered permissions.
- [Config](https://opencode.ai/v2/docs/config): experimental depth/todo settings and root model limits.
- [V1 migration](https://opencode.ai/v2/docs/migrate-v1): supported translation versus ignored fields.
- [CLI](https://opencode.ai/v2/docs/cli): automation and private-server startup.
- [Skills](https://opencode.ai/v2/docs/skills): skill loading and discovery.
- [Tools](https://opencode.ai/v2/docs/tools): the `subagent` call and its launch mode.
