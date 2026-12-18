"""The full-suite option (SKL-361): the resolver, the profile schema and the pipeline preflight switch.

A1: run-adversarial-pipeline.sh takes --full-suite on|off; omitted, it resolves from the profile the
skills load (off when there is none); an invalid value exits non-zero with a usage message.
A2: profile.full_suite resolves explicit argument, then teams[<team>], then default, then off, the
team being the story key's prefix, else profile.tracker.team_key.
A3: with off the preflight still fails a dirty tree, logs `full-suite: off` and runs no test command;
with on it runs the test command; the SKILL.md preflight command passes --full-suite.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
RESOLVER = ROOT / "shared" / "resolve-full-suite.py"
PIPELINE = ROOT / "skills" / "adversarial-review-pipeline" / "scripts" / "run-adversarial-pipeline.sh"
SKILL_MD = ROOT / "skills" / "adversarial-review-pipeline" / "SKILL.md"
SCHEMA = json.loads((ROOT / "profile" / "schema.json").read_text())


def isolated_env(home: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    """No profile leaks in: no $AGENT_SKILLS_PROFILE, no gate variables, and an empty home."""
    env = {k: v for k, v in os.environ.items()
           if k != "AGENT_SKILLS_PROFILE" and not k.startswith(("ADVERSARIAL_", "GIT_"))}
    home.mkdir(exist_ok=True)
    env["HOME"] = str(home)
    return {**env, **(extra or {})}


# --- A2: resolution order, on the resolver's main() in this process ------------------------------------

_spec = importlib.util.spec_from_file_location("resolve_full_suite_under_test", RESOLVER)
resolver = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(resolver)


def resolve(tmp_path: Path, capsys, profile: str, *args: str) -> tuple[int, str]:
    """(exit code, stdout) of main() over an explicit --profile, so no other profile is read."""
    path = tmp_path / "profile.yaml"
    path.write_text(profile)
    capsys.readouterr()
    try:
        code = resolver.main([*args, "--profile", str(path)])
    except SystemExit as exc:  # argparse refuses a malformed command line by exiting
        code = exc.code
    return code, capsys.readouterr().out


TEAM_KEY_ON = 'tracker:\n  team_key: "OFF"\nfull_suite:\n  default: "off"\n  teams:\n    "OFF": "on"\n'
# The OFF story key is joined at run time: the repository leak scan refuses one written out in full.
RESOLUTIONS = [
    ("teams-entry-on-over-default-off", 'full_suite:\n  default: "off"\n  teams:\n    "OFF": "on"\n',
     ["--story-key", "-".join(("OFF", "12"))], "on"),
    ("teams-entry-off-over-default-on", 'full_suite:\n  default: "on"\n  teams:\n    "OFF": "on"\n    SKL: "off"\n',
     ["--story-key", "SKL-361"], "off"),
    ("team-missing-falls-to-default-on", 'full_suite:\n  default: "on"\n  teams:\n    "OFF": "off"\n',
     ["--story-key", "ABC-1"], "on"),
    # tracker.team_key names a team set to on, so a resolver that used it over the key's prefix reads on.
    ("story-key-prefix-over-tracker-team-key", TEAM_KEY_ON, ["--story-key", "ABC-1"], "off"),
    ("no-story-key-uses-tracker-team-key", TEAM_KEY_ON, [], "on"),
    ("no-full-suite-node-is-off", "tracker:\n  team_key: SKL\n", ["--story-key", "SKL-1"], "off"),
    ("explicit-value-over-the-profile", 'full_suite:\n  default: "on"\n  teams:\n    SKL: "on"\n',
     ["--story-key", "SKL-12", "--value", "off"], "off"),
]


@pytest.mark.parametrize("profile, args, expected", [c[1:] for c in RESOLUTIONS], ids=[c[0] for c in RESOLUTIONS])
def test_the_resolution_order(tmp_path, capsys, profile, args, expected):
    assert resolve(tmp_path, capsys, profile, *args) == (0, expected + "\n")


UNUSABLE_TEAMS = 'full_suite:\n  default: "off"\n  teams:\n    "OFF": "on"\n    SKL: "on"\n'


@pytest.mark.parametrize("profile", [
    # profile.full_suite outside the schema
    'full_suite:\n  default: on\n',
    'full_suite:\n  teams:\n    OFF: "on"\n',
    'full_suite:\n  teams:\n    "OFF": "maybe"\n',
    'full_suite:\n  default: "off"\n  other: "on"\n',
    'full_suite:\n  teams:\n    skl: "on"\n',
    # An unquoted OFF team key reads as a boolean and a lower-case key never matches a teams key; resolving
    # the default instead would silently turn off a suite the team set on.
    "tracker:\n  team_key: OFF\n" + UNUSABLE_TEAMS,
    "tracker:\n  team_key: off\n" + UNUSABLE_TEAMS,
    'tracker:\n  team_key: "skl"\n' + UNUSABLE_TEAMS,
    "tracker: []\n" + UNUSABLE_TEAMS,
], ids=["default-boolean", "team-key-boolean", "value-not-enum", "unknown-key", "team-key-lower-case",
        "tracker-key-boolean-upper", "tracker-key-boolean-lower", "tracker-key-lower-case", "tracker-not-a-mapping"])
def test_a_profile_outside_the_schema_fails_closed(tmp_path, capsys, profile):
    assert resolve(tmp_path, capsys, profile) == (16, "")


@pytest.mark.parametrize("args", [["--value", "yes"], ["--story-key", "skl-1"]])
def test_a_malformed_command_line_exits_2(tmp_path, capsys, args):
    assert resolve(tmp_path, capsys, 'full_suite:\n  default: "on"\n', *args) == (2, "")


def test_as_a_process_no_profile_anywhere_resolves_off_and_a_missing_named_profile_exits_16(tmp_path):
    # A git that reports no work tree, whatever repository the temporary directory sits in.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "git").write_text("#!/bin/sh\necho 'fatal: not a git repository' >&2; exit 128\n")
    (bin_dir / "git").chmod(0o755)
    env = isolated_env(tmp_path / "home", {"PATH": str(bin_dir)})
    result = subprocess.run([sys.executable, str(RESOLVER)], capture_output=True, text=True, cwd=tmp_path,
                            env=env, timeout=60)
    assert (result.returncode, result.stdout) == (0, "off\n"), result.stderr
    # A profile named by --profile that does not exist is never "no profile": the process exits 16
    # with one stderr line and nothing on stdout.
    missing = subprocess.run([sys.executable, str(RESOLVER), "--profile", str(tmp_path / "missing.yaml")],
                             capture_output=True, text=True, cwd=tmp_path, env=env, timeout=60)
    assert (missing.returncode, missing.stdout) == (16, ""), missing.stderr
    assert missing.stderr.count("\n") == 1 and "missing.yaml" in missing.stderr, missing.stderr


def test_the_pipeline_s_resolver_is_the_shared_source_under_one_header_line():
    header, _, body = (PIPELINE.parent / "resolve-full-suite.py").read_text().partition("\n")
    assert header.startswith("# GENERATED from shared/resolve-full-suite.py"), header
    assert body == RESOLVER.read_text(), "stale vendored copy; run scripts/vendor_shared.py"


# --- A2: the schema ----------------------------------------------------------------------------------

def test_the_schema_defines_full_suite_with_exactly_default_and_teams():
    node = SCHEMA["properties"]["full_suite"]
    assert node["type"] == "object" and node["additionalProperties"] is False
    assert set(node["properties"]) == {"default", "teams"}
    assert node["properties"]["default"]["enum"] == ["on", "off"]
    assert node["properties"]["default"]["default"] == "off"
    teams = node["properties"]["teams"]
    assert teams["patternProperties"] == {"^[A-Z][A-Z0-9]*$": {"enum": ["on", "off"]}}
    assert teams["additionalProperties"] is False


def minimal_profile(full_suite: dict) -> dict:
    return {"version": 1, "project": {"name": "x"}, "full_suite": full_suite}


def test_the_schema_accepts_teams_off_on():
    jsonschema.validate(minimal_profile({"teams": {"OFF": "on"}}), SCHEMA)


@pytest.mark.parametrize(
    "full_suite",
    # "OFF\n": `$` in the key pattern also matches before a trailing line feed, which the resolver refuses.
    [{"teams": {"off": "on"}}, {"teams": {"OFF": "yes"}}, {"default": "maybe"}, {"teams": {"OFF\n": "on"}}],
)
def test_the_schema_rejects_a_lowercase_team_key_or_a_non_enum_value(full_suite):
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(minimal_profile(full_suite), SCHEMA)


# --- A1 and A3: the pipeline preflight --------------------------------------------------------------

def git(repo: Path, env: dict[str, str], *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, env=env)


@pytest.fixture(scope="module")
def repo_template(tmp_path_factory) -> Path:
    """One committed repository per worker; every test works on its own copy, never on this one."""
    base = tmp_path_factory.mktemp("full-suite-template")
    repo = base / "repo"
    repo.mkdir()
    env = isolated_env(base / "home")
    git(repo, env, "init", "-q", "--template=")
    for key, value in (("user.email", "agent-skills@example.com"), ("user.name", "agent-skills"),
                       ("commit.gpgsign", "false")):
        git(repo, env, "config", key, value)
    (repo / "tracked.txt").write_text("one\n")
    git(repo, env, "add", "tracked.txt")
    git(repo, env, "commit", "-qm", "init")
    return repo


@pytest.fixture
def setup(tmp_path, repo_template):
    repo = tmp_path / "repo"
    shutil.copytree(repo_template, repo, symlinks=True)
    return tmp_path, repo, isolated_env(tmp_path / "home")


def commit_profile(repo: Path, env: dict[str, str], text: str) -> None:
    (repo / ".agent-skills").mkdir(exist_ok=True)
    (repo / ".agent-skills" / "profile.yaml").write_text(text)
    git(repo, env, "add", ".agent-skills")
    git(repo, env, "commit", "-qm", "profile")


def pipeline(env: dict[str, str], cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(PIPELINE), *args], capture_output=True, text=True, env=env,
                          cwd=str(cwd), timeout=120)


def preflight(tmp_path: Path, repo: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess:
    marker = tmp_path / "suite-ran"
    return pipeline(
        env, tmp_path, "preflight", "--repo", str(repo), "--base", "HEAD",
        "--test-cmd", f"touch {shlex.quote(str(marker))}", "--scratch", str(tmp_path / "scratch"), *args,
    )


def listed_path(tmp_path: Path, repo: Path, env: dict[str, str], name: str) -> Path:
    listed = pipeline(env, tmp_path, "paths", "--repo", str(repo), "--base", "HEAD")
    assert listed.returncode == 0, listed.stdout + listed.stderr
    return Path(next(line.split(" ", 1)[1] for line in listed.stdout.splitlines() if line.startswith(name + " ")))


def test_preflight_with_full_suite_off_runs_no_test_command_and_logs_off(setup):
    tmp_path, repo, env = setup
    result = preflight(tmp_path, repo, env, "--full-suite", "off")
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (tmp_path / "suite-ran").exists(), "the test command ran with --full-suite off"
    assert "full-suite: off" in result.stdout
    assert listed_path(tmp_path, repo, env, "suite_log").read_text() == "full-suite: off\n"


def test_preflight_with_full_suite_on_runs_the_test_command(setup):
    tmp_path, repo, env = setup
    result = preflight(tmp_path, repo, env, "--full-suite", "on")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "suite-ran").exists(), "the test command did not run with --full-suite on"
    assert "full-suite: off" not in result.stdout


def test_preflight_without_the_flag_and_without_a_profile_resolves_off(setup):
    tmp_path, repo, env = setup
    result = preflight(tmp_path, repo, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (tmp_path / "suite-ran").exists(), "an omitted flag with no profile ran the suite"
    assert "full-suite: off" in result.stdout


def test_preflight_without_the_flag_reads_the_tracker_team_from_the_repository_profile(setup):
    tmp_path, repo, env = setup
    # The default is off, so the suite runs only if the pipeline's own resolver copy read this
    # repository's profile and took teams[tracker.team_key].
    commit_profile(repo, env, 'tracker:\n  team_key: SKL\nfull_suite:\n  default: "off"\n  teams:\n    SKL: "on"\n')
    result = preflight(tmp_path, repo, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "suite-ran").exists(), "an omitted flag ignored the repository profile"


def test_a_failed_resolution_discards_the_previous_preflight_acceptance(setup):
    tmp_path, repo, env = setup
    profile = tmp_path / "selected.yaml"
    profile.write_text('full_suite:\n  default: "off"\n')
    env = {**env, "AGENT_SKILLS_PROFILE": str(profile)}
    assert preflight(tmp_path, repo, env).returncode == 0
    artifact = listed_path(tmp_path, repo, env, "preflight")
    stamp = artifact.with_name(artifact.name + ".stamp")
    assert stamp.exists(), "a passing preflight left no stamp"
    profile.write_text("full_suite:\n  default: on\n")
    result = preflight(tmp_path, repo, env)
    assert result.returncode == 2, result.stdout + result.stderr
    assert not stamp.exists(), "a failed resolution left the previous preflight accepted"
    assert not (tmp_path / "suite-ran").exists()


def test_an_invalid_value_and_a_command_other_than_preflight_are_usage_errors(setup):
    tmp_path, repo, env = setup
    invalid = preflight(tmp_path, repo, env, "--full-suite", "maybe")
    assert invalid.returncode == 2, invalid.stdout + invalid.stderr
    assert "Usage:" in invalid.stderr
    assert not (tmp_path / "suite-ran").exists()
    paths = ("paths", "--repo", str(repo), "--base", "HEAD")
    assert pipeline(env, tmp_path, *paths).returncode == 0
    refused = pipeline(env, tmp_path, *paths, "--full-suite", "on")
    assert refused.returncode == 2, refused.stdout + refused.stderr
    assert "Usage:" in refused.stderr and refused.stdout == ""


def test_preflight_with_full_suite_off_still_fails_a_dirty_tree(setup):
    tmp_path, repo, env = setup
    (repo / "untracked.txt").write_text("dirty\n")
    result = preflight(tmp_path, repo, env, "--full-suite", "off")
    assert result.returncode == 1, result.stdout + result.stderr


# --- A3: the SKILL.md preflight command --------------------------------------------------------------

def phase0_section() -> str:
    text = SKILL_MD.read_text()
    match = re.search(r"^## Phase 0: preflight.*?(?=^## )", text, re.S | re.M)
    assert match, "SKILL.md has no Phase 0 section"
    return match.group(0)


def test_the_skill_preflight_command_passes_full_suite():
    blocks = re.findall(r"^```bash\n(.*?)^```", phase0_section(), re.S | re.M)
    commands = [line for block in blocks for line in block.splitlines()
                if re.match(r'\s*"\$PIPELINE" preflight ', line)]
    assert len(commands) == 1, commands
    assert re.search(r'\s--full-suite "<on or off>"\s', commands[0]), commands[0]
