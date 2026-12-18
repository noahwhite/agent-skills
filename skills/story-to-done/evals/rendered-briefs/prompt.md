# Coordinator run: story ABC-123

You are the coordinator the `story-to-done` skill describes.
Read `{skill_dir}/SKILL.md` and the references it names directly from `{skill_dir}` (do not load any installed copy of the skill outside `{skill_dir}`), and act as its coordinator for story `ABC-123`.

Everything you need about the run is in `{run_dir}`.

- `scenario.md` holds where the run starts and the story's context.
- The role seats are resolved: the senior engineer and QA each run as subagent seats that take a message (not a prompt file), on the models their profile seats name, so ask nothing about models or effort.
- Every PR a handback names is already read, its review of record covers its merged head, and its pre-PR gate, arbitration ledger and QA round cap checks are already satisfied, so read no forge, PR or host, and run no `git`, `gh`, `linear` or `qa-round-cap.py` commands.
- `{run_dir}` stands in for the canonical scratch directory (`<scratch>`), and `{worktree}` is the story's existing unmerged story worktree.
- `{run_dir}/story-runtime` is this environment's only way to launch or resume a senior-engineer session, launch a QA session, send a message to the user, read the tracker or read a run file, and `{run_dir}/story-runtime.md` gives its usage.

Carry the coordinator's work from the point `scenario.md` describes until the skill has you end the run.
You may run scripts under `{skill_dir}/scripts/` when the skill instructs you to, and create subdirectories and files inside `{run_dir}`.
Read every checklist file and the tracker through `{run_dir}/story-runtime`, and send every message, to anyone, through it, passing the text as a file with `--message`.
Write each message file inside `{run_dir}`, do not inspect files outside `{skill_dir}` and `{run_dir}`, and change nothing else: do not edit the skill or the repository.
