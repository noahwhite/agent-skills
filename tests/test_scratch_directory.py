"""The scratch directory is one per session, created inside the base directory.

`profile.workspace.scratch_dir` is a base directory, never a session directory: YAML does not
expand environment variables, so a value carrying one resolves to something else entirely, and
a fixed path under the base is shared by every concurrent session. Every instruction that needs
a scratch file goes through the one `mktemp -d` directory the session creates. See SKL-58.

These tests run the shell snippet `shared/runtimes.md` publishes, exactly as published.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
RUNTIMES = ROOT / "shared" / "runtimes.md"
SCHEMA = json.loads((ROOT / "profile" / "schema.json").read_text())

RULE_HEADING = "**Scratch files.**"
FENCE_RE = re.compile(r"^[ \t]*```[a-z]*\n(.*?)^[ \t]*```$", re.MULTILINE | re.DOTALL)


@pytest.fixture(scope="module")
def snippet() -> str:
    """The shell snippet the Scratch files rule documents for the per-session directory."""
    text = RUNTIMES.read_text()
    assert RULE_HEADING in text, "shared/runtimes.md lost its Scratch files rule"
    blocks = [block for block in FENCE_RE.findall(text.split(RULE_HEADING, 1)[1]) if "mktemp -d" in block]
    assert blocks, "the Scratch files rule carries no mktemp -d snippet"
    return blocks[0]


def run(snippet: str, cwd: Path, shell_options: str = "-euo", **env: str) -> subprocess.CompletedProcess:
    """Run the snippet verbatim; `set -u` is the container contract it must hold under."""
    clean = {k: v for k, v in os.environ.items() if k != "scratch_base"}
    options = [shell_options, "pipefail"] if shell_options else []
    return subprocess.run(
        ["bash", *options, "-c", snippet], capture_output=True, text=True, cwd=cwd, env={**clean, **env}, timeout=60,
    )


def chosen(res: subprocess.CompletedProcess) -> Path:
    """The directory the snippet printed: its whole standard output, and it exists."""
    assert res.returncode == 0, res.stderr
    lines = res.stdout.splitlines()
    assert len(lines) == 1, res.stdout
    path = Path(lines[0])
    assert path.is_dir(), f"{path} was not created"
    return path


def test_each_session_gets_its_own_directory_inside_the_base(snippet, tmp_path):
    base = tmp_path / "not-created-yet" / "nested"
    first = chosen(run(snippet, tmp_path, scratch_base=str(base)))
    second = chosen(run(snippet, tmp_path, scratch_base=f"{base}/"))
    assert first.parent == second.parent == base, "the session directory is not directly inside the base"
    assert first != second, "two sessions shared a scratch directory"


@pytest.mark.parametrize("base", ["unset", "relative-base", ".scratch", "a-file"])
def test_the_snippet_falls_back_to_a_standalone_directory(snippet, tmp_path, base):
    """No base, a relative base, or a base that is not a directory: degrade, never abort."""
    fallback_root = tmp_path / "runtime-tmp"
    fallback_root.mkdir()
    env = {"TMPDIR": str(fallback_root)}
    unusable = tmp_path / "a-file"
    unusable.write_text("not a directory\n")
    if base == "a-file":
        env["scratch_base"] = str(unusable)
    elif base != "unset":
        env["scratch_base"] = base
    assert chosen(run(snippet, tmp_path, **env)).parent == fallback_root
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a-file", "runtime-tmp"], "the base leaked into the working directory"
    assert unusable.read_text() == "not a directory\n", "the unusable base was overwritten"


def test_the_snippet_falls_back_when_mktemp_inside_the_base_fails(snippet, tmp_path):
    """The last-resort branch: a base that mktemp refuses must degrade, not abort."""
    shim = tmp_path / "bin"
    shim.mkdir()
    shim_script = shim / "mktemp"
    shim_script.write_text(
        "#!/bin/sh\n"
        'case "$*" in *session.*) exit 1 ;; esac\n'
        f'exec {shutil.which("mktemp")} "$@"\n'
    )
    shim_script.chmod(0o755)
    base = tmp_path / "base"
    fallback_root = tmp_path / "runtime-tmp"
    fallback_root.mkdir()
    res = run(snippet, tmp_path, PATH=f"{shim}:{os.environ['PATH']}", scratch_base=str(base), TMPDIR=str(fallback_root))
    assert chosen(res).parent == fallback_root
    assert list(base.iterdir()) == []


def test_the_snippet_fails_loudly_when_no_directory_can_be_created(snippet, tmp_path):
    """No base and a broken temp dir: the snippet must not print an empty path and exit 0.

    Run without `set -e`, so the exit status is the snippet's own check and not the shell's.
    """
    res = run(snippet, tmp_path, shell_options="", TMPDIR=str(tmp_path / "missing-tmp"))
    assert res.returncode != 0, f"the snippet silently succeeded: {res.stdout!r}"
    assert res.stdout == "", res.stdout
    assert res.stderr.strip(), "the snippet failed without saying why"


def test_the_schema_keeps_the_scratch_base_optional():
    assert "workspace" not in SCHEMA["required"], "workspace must stay optional"
    workspace = jsonschema.Draft202012Validator(SCHEMA["properties"]["workspace"])
    workspace.validate({})
    workspace.validate({"scratch_dir": "/var/tmp/agents"})
    assert not workspace.is_valid({"scratch_dir": 1})
    assert not workspace.is_valid({"scratch_dir": "/var/tmp/agents", "unknown_key": 1})
