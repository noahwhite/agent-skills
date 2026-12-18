#!/usr/bin/env bash
# Run one scenario of the rendered-briefs case and grade it.
#
#   run.sh CHECKOUT SCENARIO RUN_DIR
#
# CHECKOUT is the repository checkout holding the skill to test, SCENARIO one of render-and-launch
# or already-done, and RUN_DIR the empty directory this run writes to, which must sit outside
# CHECKOUT. EVAL_AGENT_CMD overrides the agent command and is split on whitespace, so it carries
# no quoted argument; run.sh appends `--file RUN_DIR/workspace/prompt.md` to it. EVAL_TIMEOUT
# bounds the agent command in seconds, a positive whole number.
#
# Exit codes: 0 graded pass, 1 graded fail, 2 void (bad arguments, non-empty run dir, failed or
# timed-out agent, changed checkout, or ungradable record).
set -euo pipefail

case_dir="$(cd "$(dirname "$0")" && pwd)"
if [ "$#" -ne 3 ]; then
  echo "usage: run.sh CHECKOUT SCENARIO RUN_DIR" >&2
  exit 2
fi
scenario="$2"
timeout_seconds="${EVAL_TIMEOUT:-900}"
case "$timeout_seconds" in
  ''|*[!0-9]*|0) echo "run.sh: EVAL_TIMEOUT must be a positive whole number of seconds" >&2; exit 2 ;;
esac

test -d "$1" || { echo "run.sh: no checkout at $1" >&2; exit 2; }
git -C "$1" rev-parse --verify --quiet HEAD > /dev/null ||
  { echo "run.sh: $1 is not a git checkout with a commit" >&2; exit 2; }
checkout_real="$(realpath "$1")"
run="$(realpath -m "$3")"
case "$scenario" in
  render-and-launch|already-done) ;;
  *) echo "run.sh: unknown scenario $scenario" >&2; exit 2 ;;
esac
fixtures="$case_dir/scenarios/$scenario"
for needed in scenario.md rounds.json; do
  test -e "$fixtures/$needed" || { echo "run.sh: scenario $scenario has no $needed" >&2; exit 2; }
done
if [ -e "$run" ] && [ ! -d "$run" ]; then
  echo "run.sh: RUN_DIR $run is not a directory" >&2
  exit 2
fi
case "$run/" in
  "$checkout_real"/*) echo "run.sh: RUN_DIR must sit outside CHECKOUT" >&2; exit 2 ;;
esac
if [ -d "$run" ] && [ -n "$(ls -A "$run")" ]; then
  echo "run.sh: RUN_DIR $run is not empty; give each run its own directory" >&2
  exit 2
fi

state() {
  git -C "$1" rev-parse HEAD
  git -C "$1" diff HEAD
  git -C "$1" ls-files --others --exclude-standard -z |
    while IFS= read -r -d '' file; do
      printf '%s\0' "$file"
      entry="$1/$file"
      if [ -L "$entry" ]; then
        printf 'link %s\n' "$(readlink "$entry")"
        sha256sum < "$entry" 2>/dev/null || printf 'unreadable\n'
      elif [ -f "$entry" ]; then
        sha256sum < "$entry" 2>/dev/null || printf 'unreadable\n'
      else
        printf 'other\n'
      fi
    done
}
state_before="$(state "$checkout_real")"

workspace="$run/workspace"
worktree="$run/worktree"
scenario_copy="$run/.scenario"
mkdir -p "$workspace" "$worktree" "$scenario_copy"
{
  cp -R "$fixtures/." "$scenario_copy/" &&
  printf '%s\n' "$scenario_copy" > "$run/scenario-path" &&
  cp "$case_dir/runtime/story-runtime" "$case_dir/runtime/story-runtime.md" "$workspace/" &&
  chmod +x "$workspace/story-runtime"
} || { echo "run.sh: cannot set up the run directory $run" >&2; exit 2; }

escape() { printf '%s' "$1" | sed -e 's/[\\&|]/\\&/g'; }
sed -e "s|{skill_dir}|$(escape "$checkout_real/skills/story-to-done")|g" \
    -e "s|{run_dir}|$(escape "$workspace")|g" \
    -e "s|{worktree}|$(escape "$worktree")|g" \
    "$fixtures/scenario.md" > "$workspace/scenario.md"
sed -e "s|{skill_dir}|$(escape "$checkout_real/skills/story-to-done")|g" \
    -e "s|{run_dir}|$(escape "$workspace")|g" \
    -e "s|{worktree}|$(escape "$worktree")|g" \
    "$case_dir/prompt.md" > "$workspace/prompt.md"

agent=(opencode run --standalone --auto --archived --model deepseek/deepseek-v4-pro "Follow the instructions in the attached file exactly.")
if [ -n "${EVAL_AGENT_CMD:-}" ]; then
  read -r -a agent <<< "$EVAL_AGENT_CMD"
fi
status=0
(cd "$checkout_real" && timeout --kill-after=30 "$timeout_seconds" "${agent[@]}" --file "$workspace/prompt.md" > "$run/agent-output.txt" 2>&1) || status=$?
if [ "$status" -ne 0 ]; then
  echo "HARNESS: the agent command exited $status (124 or 137 means it hit EVAL_TIMEOUT); nothing was graded." >&2
  exit 2
fi
if [ "$(state "$checkout_real")" != "$state_before" ]; then
  echo "HARNESS: the agent changed $checkout_real; that run is void and nothing was graded." >&2
  git -C "$checkout_real" status --porcelain --untracked-files=all >&2
  exit 2
fi

: > "$run/grader-output.txt" 2>/dev/null || { echo "HARNESS: cannot write $run/grader-output.txt" >&2; exit 2; }
graded=0
python3 "$case_dir/grader.py" --run-dir "$run" --expectation "$scenario" > "$run/grader-output.txt" || graded=$?
cat "$run/grader-output.txt"
exit "$graded"
