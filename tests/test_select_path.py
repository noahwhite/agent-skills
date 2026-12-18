"""SKL-270: the run's path (spike, no-deployment, deployed) chosen by one deterministic script.

The selection table, the profile-content failures and the command-line refusals call the script's
main() in this process with an explicit --profile, so no real profile is read and no interpreter is
started per case. Profile discovery, the shell-quoting rule and the exit-code contract of the
process run shared/select-path.py through python3, with AGENT_SKILLS_PROFILE pointing at a
temporary profile (or unset) and HOME at an empty directory.
"""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "shared" / "select-path.py"
SKILLS = ("engineering-workflow", "qa-verification", "story-to-done")
ABSENT = object()

_spec = importlib.util.spec_from_file_location("select_path_under_test", SOURCE)
select_path = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(select_path)


def make_profile(environments=ABSENT, integration="main", spike_label="Spike"):
    doc = {"version": 1, "git": {"integration_branch": integration}, "tracker": {"labels": {}}}
    if integration is ABSENT:
        del doc["git"]["integration_branch"]
    if spike_label is not ABSENT:
        doc["tracker"]["labels"]["spike"] = spike_label
    if environments is not ABSENT:
        doc["environments"] = environments
    return doc


def dump(profile):
    return profile if isinstance(profile, str) else yaml.safe_dump(profile)


DEPLOYED_ENVS = [{"name": "dev", "branch": "main"}]
OTHER_ENVS = [{"name": "dev", "branch": "develop"}]


# --- in process: main() with an explicit --profile ------------------------------------------------------


def call(tmp_path, capsys, profile, *args):
    """(exit code, stdout, stderr) of main() over ``profile`` (a mapping, raw YAML, or a Path)."""
    if isinstance(profile, Path):
        path = profile
    else:
        path = tmp_path / "profile.yaml"
        path.write_text(dump(profile))
    capsys.readouterr()
    try:
        code = select_path.main(["--profile", str(path), *args])
    except SystemExit as exc:  # argparse refuses a malformed command line by exiting
        code = exc.code
    out, err = capsys.readouterr()
    return code, out, err


def assert_exit_16(result):
    code, out, err = result
    assert code == 16
    assert out == ""
    assert err.count("\n") == 1 and err.strip(), repr(err)


# The nine outputs in precedence order. Each case keeps the conditions of every later output true
# where it can, so it also proves its precedence over the next.
SELECTIONS = [
    # 1. a valid recorded path wins over every ask case
    ("recorded-spike", make_profile(), ["--title", "[Spike] x", "--recorded-path", "spike"], "spike"),
    ("recorded-no-deployment", make_profile(), ["--title", "[Spike] x", "--recorded-path", "no-deployment"],
     "no-deployment"),
    ("recorded-deployed-over-no-integration-branch", make_profile(environments=OTHER_ENVS),
     ["--title", "t", "--recorded-path", "deployed"], "deployed"),
    # 2. any other recorded value asks, matched exactly
    ("recorded-wrong-case", make_profile(), ["--title", "t", "--recorded-path", "Spike"],
     "ask: invalid-recorded-path"),
    ("recorded-empty", make_profile(environments=[]), ["--title", "t", "--recorded-path", ""],
     "ask: invalid-recorded-path"),
    # 3. absent or null environments ask over the spike cases
    ("environments-absent-spike-title", make_profile(), ["--title", "[Spike] x"], "ask: environments-absent"),
    ("environments-null-spike-label", make_profile(environments=None), ["--title", "t", "--label", "Spike"],
     "ask: environments-absent"),
    # 4. no entry on the integration branch asks over the spike cases
    ("no-integration-entry-spike-title", make_profile(environments=OTHER_ENVS), ["--title", "[Spike] x"],
     "ask: no-integration-branch"),
    ("no-integration-entry-spike-label", make_profile(environments=OTHER_ENVS),
     ["--title", "t", "--label", "Spike"], "ask: no-integration-branch"),
    ("integration-branch-unset", make_profile(environments=[{"name": "dev"}], integration=ABSENT),
     ["--title", "t"], "ask: no-integration-branch"),
    ("integration-branch-empty", make_profile(environments=[{"name": "dev", "branch": ""}], integration=""),
     ["--title", "t"], "ask: no-integration-branch"),
    ("integration-branch-not-a-string", make_profile(environments=[{"name": "dev", "branch": 3}], integration=3),
     ["--title", "t"], "ask: no-integration-branch"),
    ("entry-not-a-mapping", make_profile(environments=["dev"]), ["--title", "t"], "ask: no-integration-branch"),
    ("entry-without-branch-or-not-a-mapping-is-skipped",
     make_profile(environments=["dev", {"name": "dev"}, {"name": "stage", "branch": "main"}]),
     ["--title", "t"], "deployed"),
    # 5. a spike title without the profile's spike label
    ("spike-title-other-label", make_profile(environments=DEPLOYED_ENVS),
     ["--title", "[Spike] x", "--label", "Bug"], "ask: spike-title-without-label"),
    ("spike-title-label-key-unset", make_profile(environments=DEPLOYED_ENVS, spike_label=ABSENT),
     ["--title", "[Spike] x", "--label", "Spike"], "ask: spike-title-without-label"),
    ("spike-title-wrong-case-label", make_profile(environments=[]),
     ["--title", "[Spike] x", "--label", "spike"], "ask: spike-title-without-label"),
    # 6. the spike label without a spike title
    ("spike-label-other-title", make_profile(environments=DEPLOYED_ENVS),
     ["--title", "[User Story] x", "--label", "Spike"], "ask: spike-label-without-title"),
    ("spike-label-wrong-case-title", make_profile(environments=[]),
     ["--title", "[spike] x", "--label", "Spike"], "ask: spike-label-without-title"),
    # 7. title and label together select spike over no-deployment
    ("spike", make_profile(environments=[]),
     ["--title", "[Spike] x", "--label", "Other", "--label", "Spike"], "spike"),
    ("spike-dash-leading-label-in-equals-form", make_profile(environments=[], spike_label="--Spike"),
     ["--title=[Spike] x", "--label=--Spike"], "spike"),
    # 8. empty environments select no-deployment over deployed
    ("no-deployment", make_profile(environments=[]), ["--title", "t"], "no-deployment"),
    ("no-deployment-wrong-case-title-and-label", make_profile(environments=[]),
     ["--title", "[spike] x", "--label", "spike"], "no-deployment"),
    # 9. an entry on the integration branch selects deployed
    ("deployed", make_profile(environments=DEPLOYED_ENVS), ["--title", "t"], "deployed"),
]


@pytest.mark.parametrize("profile, args, expected", [case[1:] for case in SELECTIONS], ids=[c[0] for c in SELECTIONS])
def test_the_selection_table(tmp_path, capsys, profile, args, expected):
    assert call(tmp_path, capsys, profile, *args) == (0, expected + "\n", "")


@pytest.mark.parametrize(
    "profile",
    [
        "git: [unclosed\n", "- a\n- b\n",
        make_profile(environments={}), make_profile(environments="dev"), make_profile(environments=3),
    ],
    ids=["not-yaml", "not-a-mapping", "environments-mapping", "environments-string", "environments-number"],
)
def test_exit_16_on_a_profile_that_cannot_be_used(tmp_path, capsys, profile):
    # A valid recorded path never rescues an unusable profile.
    assert_exit_16(call(tmp_path, capsys, profile, "--title", "t", "--recorded-path", "deployed"))


def test_exit_16_names_a_missing_explicit_profile_with_control_characters_escaped(tmp_path, capsys):
    result = call(tmp_path, capsys, tmp_path / "a\rb\nc.yaml", "--title", "t")
    assert_exit_16(result)
    assert "a\\rb\\nc.yaml" in result[2]


def test_exit_16_when_the_profile_is_a_fifo(tmp_path, capsys):
    os.mkfifo(tmp_path / "profile.yaml")
    assert_exit_16(call(tmp_path, capsys, tmp_path / "profile.yaml", "--title", "t"))


@pytest.mark.parametrize(
    "args",
    [
        [], ["--label", "Spike"], ["--title", "t", "--bogus"], ["--title"], ["--title", "t", "--rec", "deployed"],
        ["--title", ""], ["--title="],
    ],
    ids=["no-title", "label-only", "unknown-flag", "title-without-value", "abbreviated-flag", "empty-title", "empty-title-equals"],
)
def test_a_malformed_command_line_exits_2(tmp_path, capsys, args):
    code, out, _ = call(tmp_path, capsys, make_profile(environments=[]), *args)
    assert (code, out) == (2, "")


# --- as a process: discovery, quoting and the exit codes ------------------------------------------------


def fake_git(tmp_path, body):
    """A directory holding only a `git` shell script with ``body``, for use as PATH."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    git = bin_dir / "git"
    git.write_text(f"#!/bin/sh\n{body}\n")
    git.chmod(0o755)
    return str(bin_dir)


# Reports no work tree whatever the real temporary directory sits in, so the absence tests hold
# even when pytest's TMPDIR is inside a repository holding .agent-skills/profile.yaml.
NO_WORK_TREE = "echo 'fatal: not a git repository (or any of the parent directories): .git' >&2; exit 128"


def run(tmp_path, *args, profile=None, env_profile=True, cwd=None, path=None, script=SOURCE):
    """Run the script; ``profile`` is a mapping written as YAML, or raw text."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "AGENT_SKILLS_PROFILE"}
    env["HOME"] = str(home)
    if path is not None:
        env["PATH"] = path
    if env_profile:
        profile_file = tmp_path / "profile.yaml"
        if profile is not None:
            profile_file.write_text(dump(profile))
        env["AGENT_SKILLS_PROFILE"] = str(profile_file)
    return subprocess.run(
        [sys.executable, str(script), *args],
        env=env, cwd=cwd or tmp_path, capture_output=True, text=True, timeout=60,
    )


def home_profile(tmp_path, profile):
    config = tmp_path / "home" / ".config" / "agent-skills"
    config.mkdir(parents=True)
    (config / "profile.yaml").write_text(dump(profile))


def process_exit_16(res):
    assert_exit_16((res.returncode, res.stdout, res.stderr))


def test_the_profile_flag_overrides_the_environment_variable_and_git_never_runs(tmp_path):
    marker = tmp_path / "git-ran"
    path = fake_git(tmp_path, f": > '{marker}'; exit 1")
    env_selected = run(tmp_path, "--title", "t", profile=make_profile(environments=[]), path=path)
    assert (env_selected.returncode, env_selected.stdout, env_selected.stderr) == (0, "no-deployment\n", "")
    other = tmp_path / "other.yaml"
    other.write_text(dump(make_profile(environments=DEPLOYED_ENVS)))
    flagged = run(tmp_path, "--profile", str(other), "--title", "t", path=path)
    assert (flagged.returncode, flagged.stdout) == (0, "deployed\n")
    # A valid profile at $AGENT_SKILLS_PROFILE is never a fallback for a missing --profile.
    missing = run(tmp_path, "--profile", str(tmp_path / "missing.yaml"), "--title", "t", path=path)
    process_exit_16(missing)
    assert "missing.yaml" in missing.stderr
    assert not marker.exists(), "git ran although a profile was named"


def test_without_the_environment_variable_the_repository_profile_is_read(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".agent-skills").mkdir(parents=True)
    (repo / "sub").mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / ".agent-skills" / "profile.yaml").write_text(dump(make_profile(environments=[])))
    # The home profile would select deployed, so the repository profile is the one that was read.
    home_profile(tmp_path, make_profile(environments=DEPLOYED_ENVS))
    res = run(tmp_path, "--title", "t", env_profile=False, cwd=repo / "sub")
    assert (res.returncode, res.stdout) == (0, "no-deployment\n")


def test_without_a_repository_profile_the_home_profile_is_read(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    path = fake_git(tmp_path, NO_WORK_TREE)
    # Nothing anywhere: the variable names a file that does not exist, and no location holds one.
    process_exit_16(run(tmp_path, "--title", "t", "--recorded-path", "deployed", profile=None, cwd=outside, path=path))
    home_profile(tmp_path, make_profile(environments=DEPLOYED_ENVS))
    res = run(tmp_path, "--title", "t", env_profile=False, cwd=outside, path=path)
    assert (res.returncode, res.stdout) == (0, "deployed\n")


@pytest.mark.parametrize(
    "body", [None, "echo 'fatal: unsafe repository' >&2; exit 128"], ids=["git-missing", "git-fails"],
)
def test_exit_16_when_git_fails_without_reporting_no_work_tree(tmp_path, body):
    # The home profile exists, so a git failure that read as "no work tree" would select from it.
    home_profile(tmp_path, make_profile(environments=DEPLOYED_ENVS))
    if body is None:
        path = str(tmp_path / "empty-bin")
        os.mkdir(path)
    else:
        path = fake_git(tmp_path, body)
    process_exit_16(run(tmp_path, "--title", "t", env_profile=False, path=path))


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads through mode 000")
def test_exit_16_when_a_profile_location_cannot_be_checked(tmp_path):
    home_profile(tmp_path, make_profile(environments=DEPLOYED_ENVS))
    repo = tmp_path / "repo"
    (repo / ".agent-skills").mkdir(parents=True)
    (repo / ".agent-skills").chmod(0)
    try:
        path = fake_git(tmp_path, f"echo '{repo}'")
        process_exit_16(run(tmp_path, "--title", "t", env_profile=False, cwd=repo, path=path))
    finally:
        (repo / ".agent-skills").chmod(0o755)


def test_exit_16_when_the_working_directory_is_gone(tmp_path):
    gone = tmp_path / "gone"
    gone.mkdir()
    code = (
        "import os, runpy, sys; os.chdir(sys.argv[1]); os.rmdir(sys.argv[1]); "
        "sys.argv = [sys.argv[2], '--title', 't']; runpy.run_path(sys.argv[0], run_name='__main__')"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "AGENT_SKILLS_PROFILE"}
    env.update(HOME=str(tmp_path / "home"), AGENT_SKILLS_PROFILE="relative-profile.yaml")
    res = subprocess.run(
        [sys.executable, "-c", code, str(gone), str(SOURCE)], env=env, cwd=tmp_path, capture_output=True, text=True, timeout=60,
    )
    process_exit_16(res)


def test_the_title_and_labels_pass_through_the_shell_quoting_rule_unexpanded(tmp_path):
    # The skills' quoting rule: wrap each value in single quotes and write each ' inside it as '\''.
    def quoted(value):
        return "'" + value.replace("'", "'\\''") + "'"

    label = "it's $(: > label-ran)"
    title = "[Spike] it's $(: > title-ran) `: > tick-ran` $HOME"
    (tmp_path / "profile.yaml").write_text(dump(make_profile(environments=[], spike_label=label)))
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(HOME=str(tmp_path / "home"), AGENT_SKILLS_PROFILE=str(tmp_path / "profile.yaml"))
    command = f"{quoted(sys.executable)} {quoted(str(SOURCE))} --title={quoted(title)} --label={quoted(label)}"
    res = subprocess.run(
        ["/bin/sh", "-c", command], env=env, cwd=tmp_path, capture_output=True, text=True, timeout=60,
    )
    # `spike` needs the label byte for byte and the title's exact [Spike] prefix.
    assert (res.returncode, res.stdout, res.stderr) == (0, "spike\n", "")
    assert not any((tmp_path / name).exists() for name in ("label-ran", "title-ran", "tick-ran"))


# --- the vendored copies ---------------------------------------------------------------------------------


def test_skills_json_lists_select_path_for_exactly_the_three_skills():
    executables = json.loads((ROOT / "skills.json").read_text())["executables"]
    listed = sorted(skill for skill, names in executables.items() if "select-path.py" in names)
    assert listed == sorted(SKILLS)


def test_each_vendored_copy_is_the_source_under_one_header_line_and_runs_through_python3(tmp_path):
    source = SOURCE.read_text()
    assert source.splitlines()[0] == "#!/usr/bin/env python3"
    copies = [ROOT / "skills" / skill / "scripts" / "select-path.py" for skill in SKILLS]
    for copy in copies:
        assert not os.access(copy, os.X_OK), copy
        header, _, body = copy.read_text().partition("\n")
        assert header.startswith("# GENERATED from shared/select-path.py"), copy
        assert body == source, f"stale vendored copy: {copy}"
    # The copies are byte-identical, so one run stands for all three.
    res = run(tmp_path, "--title", "t", profile=make_profile(environments=[]), script=copies[0])
    assert (res.returncode, res.stdout) == (0, "no-deployment\n")
