"""The repository's own profiles seat no Codex, and the example's agy seats launch as documented.

The agy seats run against a stub `agy` on PATH, so the test proves the launch shape (flags, deny
rules, working directory, brief on stdin) and the report filter without a network call.
"""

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

STUB = r"""#!/usr/bin/env python3
import json, os, pathlib, sys
log = pathlib.Path(os.environ["STUB_LOG"])
log.write_text(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(), "stdin": sys.stdin.read()}))
mode = os.environ["STUB_MODE"]
print("stub-agy-stderr", file=sys.stderr)
ok = {"status": "SUCCESS", "response": "REVIEW-RAN: yes\nreport body"}
bad = {"status": "ERROR", "error": "unknown model"}
outputs = {
    "success": ([ok], 0),
    "error-exit-1": ([bad], 1),
    "error-exit-0": ([bad], 0),
    "blank-response": ([{"status": "SUCCESS", "response": "  \n"}], 0),
    "no-response-key": ([{"status": "SUCCESS"}], 0),
    "no-output": ([], 0),
    "success-then-error": ([ok, bad], 0),
    "two-successes": ([ok, ok], 0),
    "success-non-zero-exit": ([ok], 3),
}
if mode == "not-json":
    print("Error: stdin is not a terminal")
    sys.exit(0)
objects, code = outputs[mode]
for obj in objects:
    print(json.dumps(obj))
sys.exit(code)
"""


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


def command(seat: str) -> str:
    node = EXAMPLE
    for key in AGY_SEATS[seat]:
        node = node[key]
    assert node["runtime"] == "command"
    assert node["model"] == "gemini-4-neon-high"
    return node["command"]


def launch(seat: str, mode: str, tmp_path: pathlib.Path, brief: bool = True, stale_report: bool = False):
    assert shutil.which("jq"), "the agy seats need jq on PATH"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "agy"
    stub.write_text(STUB)
    stub.chmod(0o755)
    # The checkout path carries a space, quotes and `$`, so a lost quote in the fill shows.
    checkout = tmp_path / "check out \"q\" 'a' $HOME"
    checkout.mkdir()
    caller = tmp_path / "caller"
    caller.mkdir()
    if brief:
        (caller / "brief.md").write_text("Review this.\nSecond line.\n")
    if stale_report:
        (caller / "out").mkdir()
        (caller / "out" / "report.md").write_text("stale report from an earlier run\n")
    # Filled exactly as the skills fill a seat: the helper, then the values in the environment.
    fill = subprocess.run(
        ["python3", "-I", str(HELPER), "prompt_file=AGENT_PROMPT_FILE", "output_file=AGENT_OUTPUT_FILE",
         "checkout=AGENT_CHECKOUT"],
        input=command(seat), capture_output=True, text=True, check=True,
    )
    env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
               STUB_LOG=str(tmp_path / "stub.json"), STUB_MODE=mode,
               AGENT_PROMPT_FILE="brief.md", AGENT_OUTPUT_FILE="out/report.md", AGENT_CHECKOUT=str(checkout))
    filled = fill.stdout
    result = subprocess.run(["bash", "-c", filled], cwd=caller, env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=60)
    log = tmp_path / "stub.json"
    seen = json.loads(log.read_text()) if log.exists() else None
    return result, seen, caller / "out" / "report.md", checkout, caller


@pytest.mark.parametrize("seat", sorted(AGY_SEATS))
def test_agy_seat_passes_the_brief_on_stdin_and_writes_the_response(seat, tmp_path):
    result, seen, report, checkout, caller = launch(seat, "success", tmp_path)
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


@pytest.mark.parametrize(
    "mode",
    [
        "error-exit-1",
        "error-exit-0",
        "blank-response",
        "no-response-key",
        "no-output",
        "not-json",
        "success-then-error",
        "two-successes",
        "success-non-zero-exit",
    ],
)
@pytest.mark.parametrize("seat", sorted(AGY_SEATS))
def test_agy_seat_fails_without_a_report_unless_the_result_succeeded(seat, mode, tmp_path):
    result, _, report, _, _ = launch(seat, mode, tmp_path, stale_report=True)
    assert result.returncode != 0
    assert "stub-agy-stderr" in result.stderr
    assert not report.exists()


@pytest.mark.parametrize("seat", sorted(AGY_SEATS))
def test_agy_seat_with_a_missing_brief_fails_naming_it_and_never_launches_agy(seat, tmp_path):
    result, seen, report, _, _ = launch(seat, "success", tmp_path, brief=False)
    assert result.returncode != 0
    assert seen is None
    assert not report.exists()
    assert "brief.md: No such file or directory" in result.stderr
    assert "cat:" not in result.stderr
