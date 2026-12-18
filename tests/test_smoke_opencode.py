"""Exercise the discovery runner with only the external CLI mocked."""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def smoke():
    spec = importlib.util.spec_from_file_location("smoke_opencode", ROOT / "scripts/smoke_opencode.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def bundle(tmp_path):
    root = tmp_path / "bundle"
    for name in ("alpha", "beta"):
        directory = root / "skills" / name
        directory.mkdir(parents=True)
        (directory / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Example\n---\nOK\n")
        (directory / "references").mkdir()
        (directory / "references/policy.md").write_text("Policy\n")
    (root / "skills.json").write_text(json.dumps({"skills": {"alpha": [], "beta": []}}))
    return root


def fake_cli(monkeypatch, smoke, *, omit=None, wrong_path=False, malformed=False, fail=False,
             truncate=False, stop_fails=False, duplicate=False, busy_port=0):
    calls = []
    api_calls = []
    start_attempts = []

    def run(argv, *, cwd, env, **kwargs):
        calls.append((argv, Path(cwd), env))
        assert "OPENCODE_CONFIG_CONTENT" not in env
        assert "LINEAR_API_KEY" not in env
        assert "OPENAI_API_KEY" not in env
        assert kwargs["check"] and kwargs["timeout"] > 0
        if argv[1:3] == ["service", "start"]:
            # Simulate another process taking the free port between getsockname
            # and the first start attempt (retry must pick a new port).
            if len(start_attempts) < int(busy_port):
                start_attempts.append(argv)
                raise subprocess.CalledProcessError(
                    1, argv, stderr="port is already in use by another process")
            start_attempts.append(argv)
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[1:3] == ["service", "stop"] and stop_fails:
            raise subprocess.CalledProcessError(9, argv, stderr="stop broken")
        if argv[1:4] == ["api", "get", "/api/skill"]:
            assert argv[4:] == ["--header", f"x-opencode-directory:{cwd}"]
            if fail:
                raise subprocess.CalledProcessError(1, argv, stderr="API unavailable")
            project = Path(cwd)
            paths = [*project.glob(".*/skills/*/SKILL.md"),
                     *Path(env["HOME"]).glob(".*/skills/*/SKILL.md"),
                     *Path(env["XDG_CONFIG_HOME"]).glob("opencode/skills/*/SKILL.md")]
            # Captured V2 response: envelope data items use id/path, not name/location.
            payload = {"location": {"directory": str(project)}, "data": [
                {"id": p.parent.name, "name": "Display label", "path": str(p), "content": "OK"}
                for p in paths if p.parent.name != omit
            ]}
            if wrong_path:
                next(item for item in payload["data"] if item["id"] == "alpha")["path"] = "/builtin/alpha.md"
            if malformed:
                payload = []
            if duplicate:
                payload["data"].append(dict(payload["data"][0]))
                payload["data"][-1]["path"] = "/foreign/alpha.md"
            api_calls.append(payload)
            body = json.dumps(payload)
            # The real 2.1.3 CLI sometimes returns a truncated body with exit 0.
            # Call 1 stays the empty registration envelope; truncate call 2 only.
            if truncate and len(api_calls) == 2:
                body = body[:-len(body) // 3]
            if len(api_calls) == 1 and not malformed:
                return subprocess.CompletedProcess(
                    argv, 0, json.dumps({"location": {"directory": str(project)}, "data": []}), "")
            return subprocess.CompletedProcess(argv, 0, body, "")
        return subprocess.CompletedProcess(argv, 0, "", "")
    monkeypatch.setattr(smoke.subprocess, "run", run)
    monkeypatch.setattr(smoke.time, "sleep", lambda _: None)
    return calls, api_calls


def test_all_layouts_wait_for_registration_and_keep_supporting_files(smoke, bundle, tmp_path, monkeypatch):
    for layout in smoke.LAYOUTS:
        calls, api_calls = fake_cli(monkeypatch, smoke)
        smoke.check_layout(bundle, tmp_path / layout, layout, "opencode", timeout=1)
        assert len(api_calls) == 2, layout
        assert calls[-1][0] == ["opencode", "service", "stop"]
        assert calls[1][0][1:4] == ["service", "set", "port"]
        assert (Path(api_calls[-1]["data"][0]["path"]).parent / "references/policy.md").is_file(), layout
    assert len(smoke.LAYOUTS) == 6


@pytest.mark.parametrize("defect", ["missing", "wrong-path", "malformed", "api-failure"])
def test_discovery_fails_closed_and_stops_its_service(smoke, bundle, tmp_path, monkeypatch, defect):
    calls, _ = fake_cli(monkeypatch, smoke, omit="beta" if defect == "missing" else None,
                        wrong_path=defect == "wrong-path", malformed=defect == "malformed",
                        fail=defect == "api-failure")
    with pytest.raises((RuntimeError, subprocess.CalledProcessError)) as exc:
        smoke.check_layout(bundle, tmp_path / "fixture", "project-agents", "opencode", timeout=.01)
    if defect == "missing":
        assert "beta" in str(exc.value)
    if defect == "wrong-path":
        assert "alpha" in str(exc.value)
    assert calls[-1][0] == ["opencode", "service", "stop"]


def test_truncated_api_response_is_retried_within_the_deadline(smoke, bundle, tmp_path, monkeypatch):
    calls, api_calls = fake_cli(monkeypatch, smoke, truncate=True)
    smoke.check_layout(bundle, tmp_path / "fixture", "project-agents", "opencode", timeout=1)
    assert len(api_calls) == 3
    assert calls[-1][0] == ["opencode", "service", "stop"]


def test_undecodable_or_invalid_responses_until_deadline_fail_with_a_diagnosis(smoke, bundle, tmp_path, monkeypatch):
    calls, _ = fake_cli(monkeypatch, smoke, malformed=True)
    with pytest.raises(RuntimeError) as exc:
        smoke.check_layout(bundle, tmp_path / "fixture", "project-agents", "opencode", timeout=.01)
    assert "invalid V2 skill response" in str(exc.value)
    assert "the deadline" in str(exc.value)
    assert "project-agents" in str(exc.value)
    assert calls[-1][0] == ["opencode", "service", "stop"]


def test_canonical_path_comparison_tolerates_a_symlinked_discovery_path(smoke, bundle, tmp_path, monkeypatch):
    fake_cli(monkeypatch, smoke, wrong_path=True)
    # The expected path is where check_layout copies the skill (the fixture destination),
    # not the bundle source: the fake API 'resolved' /builtin/alpha.md onto that path.
    expected_alpha = str(tmp_path / "fixture" / "project" / ".agents" / "skills" / "alpha" / "SKILL.md")
    monkeypatch.setattr(smoke.os.path, "realpath",
                        lambda p: expected_alpha if str(p) == "/builtin/alpha.md" else str(p))
    # A success path, so the deadline must outlast the first poll: a 10 ms budget loses the
    # race under load and fails with "did not discover" instead of exercising the path check.
    # One second matches the other success-path tests in this file; the fake CLI answers on the
    # first poll, so it is a bound on the race, not a wait.
    smoke.check_layout(bundle, tmp_path / "fixture", "project-agents", "opencode", timeout=1)


def test_stop_failure_preserves_the_discovery_error_and_reports_cleanup(smoke, bundle, tmp_path, monkeypatch):
    calls, _ = fake_cli(monkeypatch, smoke, fail=True, stop_fails=True)
    with pytest.raises(RuntimeError) as exc:
        smoke.check_layout(bundle, tmp_path / "fixture", "project-agents", "opencode", timeout=.01)
    message = str(exc.value)
    assert "API unavailable" in message
    assert "service stop" in message
    assert calls[-1][0] == ["opencode", "service", "stop"]


def test_stop_failure_after_success_fails_the_layout(smoke, bundle, tmp_path, monkeypatch):
    fake_cli(monkeypatch, smoke, stop_fails=True)
    with pytest.raises(RuntimeError, match="service stop"):
        smoke.check_layout(bundle, tmp_path / "fixture", "project-agents", "opencode", timeout=1)


def test_occupied_port_is_retried_with_a_new_port(smoke, bundle, tmp_path, monkeypatch):
    calls, _ = fake_cli(monkeypatch, smoke, busy_port=1)
    smoke.check_layout(bundle, tmp_path / "fixture", "project-agents", "opencode", timeout=1)
    sets = [argv for argv, _, _ in calls if argv[1:3] == ["service", "set"]]
    starts = [argv for argv, _, _ in calls if argv[1:3] == ["service", "start"]]
    assert len(sets) == 2
    assert len(starts) == 2
    assert calls[-1][0] == ["opencode", "service", "stop"]


def test_persistent_occupied_port_fails_the_layout(smoke, bundle, tmp_path, monkeypatch):
    calls, _ = fake_cli(monkeypatch, smoke, busy_port=99)
    with pytest.raises(RuntimeError, match="port is already in use|in use"):
        smoke.check_layout(bundle, tmp_path / "fixture", "project-agents", "opencode", timeout=.01)
    # Nothing was ever started, so nothing is stopped (and three fresh ports were tried).
    assert not any(argv[1:3] == ["service", "stop"] for argv, _, _ in calls)
    assert len(calls) == 7  # git init + 3 x (set + start)


def test_duplicate_id_with_a_different_path_is_rejected(smoke, bundle, tmp_path, monkeypatch):
    fake_cli(monkeypatch, smoke, duplicate=True)
    with pytest.raises(RuntimeError, match="duplicate id [a-z]+"):
        smoke.check_layout(bundle, tmp_path / "fixture", "project-agents", "opencode", timeout=.01)


def test_manifest_prevents_deleted_skill_from_shrinking_expectation(smoke, bundle, tmp_path, monkeypatch):
    (bundle / "skills/beta/SKILL.md").unlink()
    fake_cli(monkeypatch, smoke)
    with pytest.raises(RuntimeError, match="beta"):
        smoke.check_layout(bundle, tmp_path / "fixture", "project-agents", "opencode", timeout=.01)


def test_ci_runs_the_wrapper_forced_and_sets_no_version_so_the_file_pin_applies():
    """SKL-214: the pinned OpenCode version lives only in .opencode-version."""
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    [step] = [step for step in workflow["jobs"]["discovery"]["steps"]
              if "scripts/smoke-opencode.sh" in step.get("run", "")]
    assert step["run"].strip() == "bash scripts/smoke-opencode.sh"
    assert step["env"]["OPENCODE_FORCE_INSTALL"] == "1"

    def env_blocks(node):
        if isinstance(node, dict):
            if isinstance(node.get("env"), dict):
                yield node["env"]
            for value in node.values():
                yield from env_blocks(value)
        elif isinstance(node, list):
            for value in node:
                yield from env_blocks(value)

    assert [block for block in env_blocks(workflow) if "OPENCODE_VERSION" in block] == []


# A pin the wrapper tests put in their own .opencode-version; it must differ from the real one,
# or a wrapper that read the repository's file would pass them.
OTHER_PIN = "7.8.9"


def test_version_file_is_one_version_and_one_newline_checked_out_with_lf_endings():
    content = (ROOT / ".opencode-version").read_bytes()
    assert re.fullmatch(rb"[0-9]+\.[0-9]+\.[0-9]+\n", content), repr(content)
    assert content.decode().strip() != OTHER_PIN
    result = subprocess.run(["git", "check-attr", "text", "eol", "--", ".opencode-version"],
                            cwd=ROOT, capture_output=True, text=True, check=True)
    assert result.stdout.splitlines() == [".opencode-version: text: set",
                                          ".opencode-version: eol: lf"]


def test_timeout_requires_a_finite_positive_deadline(smoke, tmp_path, monkeypatch, capsys):
    for timeout in ("0", "-1", "nan", "inf"):
        monkeypatch.setattr(sys, "argv", ["smoke_opencode.py", "--root", str(tmp_path / "absent"),
                                          "--timeout", timeout])
        with pytest.raises(SystemExit) as exit_info:
            smoke.main()
        assert exit_info.value.code == 2, timeout
        assert "--timeout must be finite and positive" in capsys.readouterr().err, timeout


FIFO = object()

# The external CLI edges, as shell so a wrapper run starts no extra interpreter. Each call is one
# log line of tab-separated fields: the tool, the path it ran as, then its arguments.
FAKE_OPENCODE = r"""#!/usr/bin/env bash
set -euo pipefail
{ printf 'opencode\t%s' "$0"; printf '\t%s' "$@"; printf '\n'; } >> "__LOG__"
case "${1-} ${2-}" in
  "--version ") echo "opencode v__VERSION__" ;;
  "service set") [ "$#" -eq 4 ] && [ "$3" = port ] && [ "$4" -gt 0 ] ;;
  "service start"|"service stop") [ "$#" -eq 2 ] ;;
  "api get")
    [ "$#" -eq 5 ] && [ "$3" = /api/skill ] && [ "$4" = --header ]
    project="${5#x-opencode-directory:}"
    [ "$5" != "$project" ] && [ "$project" = "$PWD" ]
    sep=""
    printf '{"data": ['
    for path in "$project"/.agents/skills/*/SKILL.md "$project"/.claude/skills/*/SKILL.md \
                "$project"/.opencode/skills/*/SKILL.md "$HOME"/.agents/skills/*/SKILL.md \
                "$HOME"/.claude/skills/*/SKILL.md "$XDG_CONFIG_HOME"/opencode/skills/*/SKILL.md; do
      [ -f "$path" ] || continue
      id="${path%/SKILL.md}"
      printf '%s{"id": "%s", "path": "%s"}' "$sep" "${id##*/}" "$path"
      sep=", "
    done
    [ -n "$sep" ]
    printf ']}\n' ;;
  *) echo "Unexpected opencode command: $*" >&2; exit 64 ;;
esac
"""

FAKE_NPM = r"""#!/usr/bin/env bash
set -euo pipefail
{ printf 'npm\t%s' "$0"; printf '\t%s' "$@"; printf '\n'; } >> "__LOG__"
prefix="$3"
cp "$prefix/package.json" "__LOG__.manifest"
[ "__FAILURE__" != npm ] || exit 42
version="${@: -1}"; version="${version##*@}"
[ "__FAILURE__" != version ] || version=0.0.0
mkdir -p "$prefix/node_modules/.bin"
sed "s/__VERSION__/$version/" "__CLI__" > "$prefix/node_modules/.bin/opencode"
chmod +x "$prefix/node_modules/.bin/opencode"
"""

# Stands in for the discovery runner where a test is about the wrapper alone: it records what the
# wrapper handed over and which opencode is first on PATH.
STUB_RUNNER = """import json, shutil, sys
with open(__LOG__ + ".runner", "w") as stream:
    json.dump({"argv": sys.argv[1:], "binary": shutil.which("opencode")}, stream)
"""


@pytest.fixture
def wrapper_cli(tmp_path, bundle):
    """A copy of the wrapper in a temporary repository root, with its external CLI edges replaced.

    real_runner keeps the discovery runner real too; otherwise STUB_RUNNER stands in for it."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "commands.log"
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy(ROOT / "scripts/smoke-opencode.sh", repo / "scripts/smoke-opencode.sh")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    cli = FAKE_OPENCODE.replace("__LOG__", str(log))
    (tmp_path / "opencode.template").write_text(cli)

    def run(*, installed, requested, force=False, failure=None, pin=None, script=None,
            timeout=30, real_runner=False):
        """requested=None leaves OPENCODE_VERSION unset; pin=None leaves no .opencode-version, and
        pin=FIFO makes it a named pipe that blocks any read; script runs another path to the
        wrapper, such as a symlink."""
        if real_runner:
            shutil.copy(ROOT / "scripts/smoke_opencode.py", repo / "scripts/smoke_opencode.py")
        else:
            (repo / "scripts/smoke_opencode.py").write_text(STUB_RUNNER.replace("__LOG__", repr(str(log))))
        (repo / ".opencode-version").unlink(missing_ok=True)
        if pin is FIFO:
            os.mkfifo(repo / ".opencode-version")
        elif pin is not None:
            (repo / ".opencode-version").write_text(pin)
        for name, text in (("opencode", cli.replace("__VERSION__", installed)),
                           ("npm", FAKE_NPM.replace("__LOG__", str(log)).replace("__FAILURE__", str(failure))
                            .replace("__CLI__", str(tmp_path / "opencode.template")))):
            (bin_dir / name).write_text(text)
            (bin_dir / name).chmod(0o755)
        for leftover in (log, Path(f"{log}.manifest"), Path(f"{log}.runner")):
            leftover.unlink(missing_ok=True)
        env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}")
        env.pop("OPENCODE_VERSION", None)
        if requested is not None:
            env["OPENCODE_VERSION"] = requested
        env.pop("OPENCODE_FORCE_INSTALL", None)
        if force:
            env["OPENCODE_FORCE_INSTALL"] = "1"
        result = subprocess.run(
            ["bash", str(script or repo / "scripts/smoke-opencode.sh"),
             "--root", str(bundle), "--timeout", "1"],
            env=env, text=True, capture_output=True, timeout=timeout, cwd=elsewhere,
        )
        calls = [dict(tool=fields[0], binary=fields[1], argv=fields[2:])
                 for fields in (line.split("\t") for line in (log.read_text().splitlines() if log.exists() else []))]
        runner = Path(f"{log}.runner")
        result.runner = json.loads(runner.read_text()) if runner.exists() else None
        manifest = Path(f"{log}.manifest")
        result.manifest = json.loads(manifest.read_text()) if manifest.exists() else None
        return result, calls

    return run


def npm_targets(calls):
    return [arg for call in calls if call["tool"] == "npm"
            for arg in call["argv"] if arg.startswith("@opencode/cli@")]


def test_wrapper_forced_install_of_the_file_pin_runs_real_discovery_on_every_layout(wrapper_cli):
    """CI's path: OPENCODE_FORCE_INSTALL=1 and no override, with the wrapper and the runner real.
    The installed CLI already matches, so only the force installs; the pin is trimmed."""
    result, calls = wrapper_cli(installed=OTHER_PIN, requested=None, force=True,
                                pin=f"  {OTHER_PIN} \n\n", real_runner=True)
    assert result.returncode == 0, result.stderr
    [install] = [call for call in calls if call["tool"] == "npm"]
    assert install["argv"] == ["install", "--prefix", install["argv"][2], "--no-audit", "--no-fund",
                               "--ignore-scripts=false", f"@opencode/cli@{OTHER_PIN}"]
    # npm takes its install-script policy from the project's package.json.
    assert result.manifest == {"private": True, "allowScripts": {"@opencode/cli": True}}
    discovery = [call for call in calls if call["argv"][:3] == ["api", "get", "/api/skill"]]
    assert len(discovery) == 6
    assert result.stdout.count("opencode discovered all 2 skills") == 6
    assert sum(call["argv"] == ["service", "stop"] for call in calls) == 6
    assert all("node_modules/.bin/opencode" in call["binary"] for call in discovery), "the installed CLI runs"


def test_wrapper_with_the_requested_cli_installed_installs_nothing_and_forwards_its_arguments(
        wrapper_cli, bundle):
    result, calls = wrapper_cli(installed="2.3.4", requested="2.3.4")
    assert result.returncode == 0, result.stderr
    assert npm_targets(calls) == []
    runner = result.runner
    assert runner["argv"][:2] == ["--root", runner["argv"][1]]
    assert Path(runner["argv"][1]).name == "repo", "the wrapper names its own repository root first"
    assert runner["argv"][2:] == ["--root", str(bundle), "--timeout", "1"]
    assert "node_modules" not in runner["binary"]


# SKL-214: version resolution. OPENCODE_VERSION wins when non-empty; otherwise the trimmed
# content of <repo root>/.opencode-version; otherwise exit 1 before any npm or opencode call.
@pytest.mark.parametrize("requested,pin,target", [
    ("2.3.4", None, "2.3.4"),              # an override replaces another CLI, no file needed
    ("2.3.4", f"{OTHER_PIN}\n", "2.3.4"),  # and wins over the file
    (None, f"  {OTHER_PIN} \n\n", OTHER_PIN),
    ("", f"{OTHER_PIN}\n", OTHER_PIN),     # an empty override is no override
], ids=["override", "override-over-file", "unset-padded-file", "empty-plain-file"])
def test_wrapper_installs_the_resolved_version_over_another_cli(wrapper_cli, requested, pin, target):
    result, calls = wrapper_cli(installed="0.0.1", requested=requested, pin=pin)
    assert result.returncode == 0, result.stderr
    assert npm_targets(calls) == [f"@opencode/cli@{target}"]
    assert result.manifest == {"private": True, "allowScripts": {"@opencode/cli": True}}
    assert "node_modules/.bin/opencode" in result.runner["binary"], "discovery runs the installed CLI"


def test_wrapper_override_never_reads_the_version_file(wrapper_cli):
    # A read of the FIFO would block until the timeout, so passing proves the file is not read.
    result, calls = wrapper_cli(installed="2.3.4", requested="2.3.4", pin=FIFO, force=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert npm_targets(calls) == ["@opencode/cli@2.3.4"], "a forced install resolves the override too"


@pytest.mark.parametrize("requested,pin", [(None, None), ("", ""), (None, " \n\t\n")],
                         ids=["unset-missing", "empty-empty", "unset-whitespace"])
def test_wrapper_without_any_version_exits_before_npm_or_opencode(wrapper_cli, requested, pin):
    result, calls = wrapper_cli(installed="0.0.1", requested=requested, pin=pin)
    assert result.returncode == 1
    assert ".opencode-version" in result.stderr
    assert calls == [] and result.runner is None


@pytest.mark.parametrize("failure", ["npm", "version"])
def test_wrapper_install_failure_never_starts_discovery(wrapper_cli, failure):
    result, calls = wrapper_cli(installed="0.0.1", requested=None, pin=f"{OTHER_PIN}\n", failure=failure)
    assert sum(call["tool"] == "npm" for call in calls) == 1
    assert all(call["argv"] == ["--version"] for call in calls if call["tool"] == "opencode")
    assert result.runner is None
    if failure == "npm":
        assert result.returncode == 42
    else:
        assert result.returncode == 1
        assert f"Expected OpenCode {OTHER_PIN}" in result.stderr


def test_wrapper_finds_the_version_file_when_run_through_a_chain_of_symlinks(wrapper_cli, tmp_path):
    links = tmp_path / "links"
    links.mkdir()
    (links / "hop0").symlink_to(tmp_path / "repo/scripts/smoke-opencode.sh")
    (links / "hop1").symlink_to("hop0")
    result, calls = wrapper_cli(installed="0.0.1", requested=None, pin=f"{OTHER_PIN}\n",
                                script=links / "hop1")
    assert result.returncode == 0, result.stderr
    assert npm_targets(calls) == [f"@opencode/cli@{OTHER_PIN}"]
    assert result.runner is not None
