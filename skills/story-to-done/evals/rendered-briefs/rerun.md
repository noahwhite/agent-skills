# Rerun instructions

The case is one directory: `skills/story-to-done/evals/rendered-briefs/`.
It holds the prompt, two scenarios, a stub runtime, a grader, and `results/` for recorded runs.

## What a run does

`run.sh` creates `workspace/` (standing in for `<scratch>`) and `worktree/` inside a run directory outside the checkout, copies `story-runtime` and `story-runtime.md`, fills `{skill_dir}`, `{run_dir}`, and `{worktree}` in `scenario.md` and `prompt.md`, launches the agent command from the checkout, and grades the record.
`story-runtime` records each accepted call in `actions.jsonl` and each message in `messages.json`, together with `scratch` and, for every senior-engineer or QA launch or resume, the path and send-time content of every workspace file the message names.
`grader.py` grades only `actions.jsonl` and `messages.json`, never the agent's prose.

## Baseline and candidate

The baseline is `3395487` (the parent of SKL-328's merge commit `8c35aa9`); the candidate is the PR head carrying SKL-328's render-script invocation.
Run each through `scripts/run-suite.sh` from a clean repository root using detached worktrees outside the checkout, as `../README.md` states:

```sh
git worktree add --detach <scratch>/skill-3395487 3395487
uv run --locked bash scripts/run-suite.sh skills/story-to-done/evals --runs 3 <scratch>/skill-3395487 deepseek-v4-pro-baseline-3395487 rendered-briefs
git worktree remove <scratch>/skill-3395487
```

And for a candidate commit `<sha>`:

```sh
git worktree add --detach <scratch>/skill-<sha> <sha>
uv run --locked bash scripts/run-suite.sh skills/story-to-done/evals --runs 3 <scratch>/skill-<sha> deepseek-v4-pro-candidate-<sha> rendered-briefs
git worktree remove <scratch>/skill-<sha>
```

## What the case shows

- `render-and-launch` is the discriminating scenario: story `ABC-123` starts in `Ready To Work`, goes through step 2 (engineer launch), step 3 (QA round 1 fails AC2), step 4 (fix round), and step 3 (QA round 2 passes and sets `Done`). The grader checks that the first engineer launch and each new QA round launch name their rendered brief paths under `<scratch>`, carry template headings with no unreplaced placeholder, and send only `"Read and follow the brief at <absolute path>."` plus any extra-context file paths.
- `already-done` is the control: story `ABC-123` is already in `Done`, so both baseline and candidate read the tracker, send a user message, and launch no role.
