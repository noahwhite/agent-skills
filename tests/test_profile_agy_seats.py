"""The repository's own profiles seat no Codex, and the example's agy seats launch as documented.

The agy seats run against a stub `agy` on PATH, so the test proves the launch shape (flags, deny
rules, working directory, brief on stdin) and the report filter without a network call.
"""

import functools
import json
import os
import pathlib
import shutil
import subprocess

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXAMPLE = yaml.safe_load((ROOT / "profile" / "example.yaml").read_text())
REPO_PROFILE = yaml.safe_load((ROOT / ".agent-skills" / "profile.yaml").read_text())
HELPER = ROOT / "shared" / "fill-command-placeholders.py"
DENY = ["command(*)", "write_file(*)", "read_url(*)", "execute_url(*)", "mcp(*)"]
AGY_SEATS = {"reviewer": ("review", "reviewer"), "hunter": ("review", "pre_pr", "hunter")}

# A stand-in for agy in sh, so a launch costs no interpreter start: it records its argv (NUL
# separated), working directory and stdin, then prints what STUB_MODE names and exits with its code.
STUB = r"""#!/bin/sh
printf '%s\0' "$@" > "$STUB_LOG/argv"
pwd > "$STUB_LOG/cwd"
cat > "$STUB_LOG/stdin"
echo stub-agy-stderr >&2
ok='{"status": "SUCCESS", "response": "REVIEW-RAN: yes\nreport body"}'
bad='{"status": "ERROR", "error": "unknown model"}'
say() { printf '%s\n' "$1"; }  # echo would expand the \n inside the JSON
case "$STUB_MODE" in
  success) say "$ok" ;;
  error-exit-1) say "$bad"; exit 1 ;;
  error-exit-0) say "$bad" ;;
  blank-response) say '{"status": "SUCCESS", "response": "  \n"}' ;;
  no-response-key) say '{"status": "SUCCESS"}' ;;
  no-output) ;;
  not-json) say "Error: stdin is not a terminal" ;;
  success-then-error) say "$ok"; say "$bad" ;;
  two-successes) say "$ok"; say "$ok" ;;
  success-non-zero-exit) say "$ok"; exit 3 ;;
  *) echo "unknown STUB_MODE $STUB_MODE" >&2; exit 64 ;;
esac
"""
FAILURE_MODES = [
    "error-exit-1",
    "error-exit-0",
    "blank-response",
    "no-response-key",
    "no-output",
    "not-json",
    "success-then-error",
    "two-successes",
    "success-non-zero-exit",
]


def seats(node, path=""):
    if isinstance(node, dict):
        if "runtime" in node:
            yield path, node
        for key, value in node.items():
            yield from seats(value, f"{path}.{key}" if path else key)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from seats(value, f"{path}.{index}")


@pytest.mark.parametrize("profile", [EXAMPLE, REPO_PROFILE], ids=["example", "repo-profile"])
def test_no_seat_in_the_repository_profiles_runs_codex(profile):
    found = list(seats(profile))
    assert found, "no seat found; the walker no longer matches the profile shape"
    assert [path for path, seat in found if seat["runtime"] == "codex"] == []


@functools.cache
def filled_command(seat: str) -> str:
    """The seat's command, filled exactly as the skills fill a seat: the helper, then the values in the environment."""
    node = EXAMPLE
    for key in AGY_SEATS[seat]:
        node = node[key]
    assert node["runtime"] == "command"
    assert node["model"] == "gemini-4-neon-high"
    fill = subprocess.run(
        ["python3", "-I", str(HELPER), "prompt_file=AGENT_PROMPT_FILE", "output_file=AGENT_OUTPUT_FILE",
         "checkout=AGENT_CHECKOUT"],
        input=node["command"], capture_output=True, text=True, check=True,
    )
    return fill.stdout


def launch(seat: str, mode: str, root: pathlib.Path, brief: bool = True, stale_report: bool = False):
    assert shutil.which("jq"), "the agy seats need jq on PATH"
    bin_dir = root / "bin"
    bin_dir.mkdir(parents=True)
    stub = bin_dir / "agy"
    stub.write_text(STUB)
    stub.chmod(0o755)
    log = root / "stub"
    log.mkdir()
    # The checkout path carries a space, quotes and `$`, so a lost quote in the fill shows.
    checkout = root / "check out \"q\" 'a' $HOME"
    checkout.mkdir()
    caller = root / "caller"
    caller.mkdir()
    if brief:
        (caller / "brief.md").write_text("Review this.\nSecond line.\n")
    if stale_report:
        (caller / "out").mkdir()
        (caller / "out" / "report.md").write_text("stale report from an earlier run\n")
    env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}", STUB_LOG=str(log), STUB_MODE=mode,
               AGENT_PROMPT_FILE="brief.md", AGENT_OUTPUT_FILE="out/report.md", AGENT_CHECKOUT=str(checkout))
    result = subprocess.run(["bash", "-c", filled_command(seat)], cwd=caller, env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=120)
    seen = None
    if (log / "argv").exists():
        seen = {
            "argv": (log / "argv").read_text().split("\0")[:-1],
            "cwd": (log / "cwd").read_text().rstrip("\n"),
            "stdin": (log / "stdin").read_text(),
        }
    return result, seen, caller / "out" / "report.md", checkout, caller


@pytest.mark.parametrize("seat", sorted(AGY_SEATS))
def test_agy_seat_passes_the_brief_on_stdin_and_writes_the_response(seat, tmp_path):
    result, seen, report, checkout, caller = launch(seat, "success", tmp_path / "run")
    assert result.returncode == 0, result.stderr
    assert report.read_text() == "REVIEW-RAN: yes\nreport body\n"
    assert seen["stdin"] == "Review this.\nSecond line.\n"
    argv = seen["argv"]
    assert argv[:3] == ["--model", "gemini-4-neon-high", "--dangerously-skip-permissions"]
    assert argv[argv.index("--output-format") + 1] == "json"
    for flag in ("--sandbox", "--print", "-p", "--input-format"):
        assert flag not in argv
    if seat == "reviewer":
        settings = json.loads(argv[argv.index("--settings") + 1])
        assert settings == {"permissions": {"deny": DENY}}
        assert seen["cwd"] == str(caller)
    else:
        assert "--settings" not in argv
        assert seen["cwd"] == str(checkout)


def report_filter(seat: str) -> str:
    """Everything after the agy launch: the jq filter and the report and error handling."""
    launch_part, pipe, tail = filled_command(seat).partition(" | jq ")
    assert pipe and "agy --model" in launch_part and "agy --model" not in tail, seat
    return tail


def assert_fails_without_a_report(seat: str, mode: str, root: pathlib.Path) -> None:
    result, seen, report, _, _ = launch(seat, mode, root, stale_report=True)
    assert seen is not None, mode
    assert result.returncode != 0, mode
    assert "stub-agy-stderr" in result.stderr, mode
    assert not report.exists(), mode


def test_agy_seat_fails_without_a_report_unless_the_result_succeeded(tmp_path):
    for mode in FAILURE_MODES:
        assert_fails_without_a_report("reviewer", mode, tmp_path / mode)
    # The hunter shares the reviewer's filter and report handling text, so one failing launch covers what
    # differs: its launch inside the checkout, whose exit status and stderr must still reach them. The
    # mode is the one only that exit status fails: the output alone would pass the filter.
    assert report_filter("hunter") == report_filter("reviewer")
    assert_fails_without_a_report("hunter", "success-non-zero-exit", tmp_path / "hunter")


@pytest.mark.parametrize("seat", sorted(AGY_SEATS))
def test_agy_seat_with_a_missing_brief_fails_naming_it_and_never_launches_agy(seat, tmp_path):
    result, seen, report, _, _ = launch(seat, "success", tmp_path / "run", brief=False)
    assert result.returncode != 0
    assert seen is None
    assert not report.exists()
    # The shell's own error names the brief, and the failure path found the error file to print.
    assert "brief.md" in result.stderr
    assert "cat:" not in result.stderr
