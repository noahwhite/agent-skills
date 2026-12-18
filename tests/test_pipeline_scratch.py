"""Every gate artifact lives in the session's scratch directory, never directly under the base.

The pipeline script is handed the session's scratch directory with `--scratch`; its dossiers and
throwaway checkouts belong under that directory (SKL-58, AC2), inside a per-run directory so two
runs cannot overwrite each other. Without `--scratch` it falls back to a standalone directory and
never writes inside the checkout under review.

One repository with an accepted preflight is built once per test session (shared by every xdist
worker, read-only) and each test works on its own copy: the preflight's acceptance names commits
and content hashes only, so it stands at any path.
"""

import fcntl
import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "adversarial-review-pipeline" / "scripts" / "run-adversarial-pipeline.sh"
TEMPLATE_NAME = "pipeline-scratch-template"
GIT_ISOLATION = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """The test's own environment: the gate's ADVERSARIAL_* variables must never leak in."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("ADVERSARIAL_")}
    return {**env, **GIT_ISOLATION, **(extra or {})}


def run_script(*args: str, env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=300,
    )


def last_line_path(result: subprocess.CompletedProcess) -> Path:
    assert result.returncode == 0, result.stdout + result.stderr
    return Path(result.stdout.strip().splitlines()[-1])


def build_template(staging: Path) -> None:
    """A one-commit repository whose preflight ran its suite under a session scratch directory."""
    repo = staging / "repo"
    repo.mkdir()
    env = clean_env({"TMPDIR": str(staging / "build-tmp")})
    (staging / "build-tmp").mkdir()
    (repo / "tracked.txt").write_text("one\n")
    for command in (
        ["git", "init", "-q"],
        ["git", "config", "user.email", "agent-skills@example.com"],
        ["git", "config", "user.name", "agent-skills"],
        ["git", "config", "commit.gpgsign", "false"],
        ["git", "add", "tracked.txt"],
        ["git", "commit", "-qm", "init"],
    ):
        subprocess.run(command, cwd=repo, check=True, capture_output=True, env=env)
    scratch = staging / "build-scratch"
    scratch.mkdir()
    marker = staging / "suite-cwd.txt"
    preflight = run_script(
        "preflight", "--full-suite", "on", "--repo", str(repo), "--base", "HEAD",
        "--test-cmd", f"pwd > {shlex.quote(str(marker))}", "--scratch", str(scratch), env=env,
    )
    assert preflight.returncode == 0, preflight.stdout + preflight.stderr
    assert marker.is_file(), "the suite never ran, so the checkout location was not observed"
    listed = run_script("paths", "--repo", str(repo), "--base", "HEAD", env=env)
    assert listed.returncode == 0, listed.stdout + listed.stderr
    paths = {name: path for name, _, path in (line.partition(" ") for line in listed.stdout.splitlines())}
    (staging / "facts.json").write_text(json.dumps({
        # Where the preflight ran the suite, relative to the scratch directory it was given.
        "suite_cwd": str(Path(marker.read_text().strip()).relative_to(scratch)),
        "artifacts": {phase: str(Path(paths[phase]).relative_to(repo)) for phase in ("preflight", "sweep")},
    }))


@pytest.fixture(scope="session")
def template(tmp_path_factory) -> Path:
    """The prepared repository, built by whichever xdist worker gets there first. Read-only."""
    base = tmp_path_factory.getbasetemp()
    shared = base.parent if os.environ.get("PYTEST_XDIST_WORKER") else base
    final = shared / TEMPLATE_NAME
    with open(shared / f"{TEMPLATE_NAME}.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not final.is_dir():
            staging = shared / f"{TEMPLATE_NAME}.building"
            shutil.rmtree(staging, ignore_errors=True)
            staging.mkdir()
            build_template(staging)
            staging.rename(final)
    return final


class Gate:
    """One test's own copy of the prepared repository, with a session scratch directory to hand over."""

    def __init__(self, home: Path, template: Path):
        facts = json.loads((template / "facts.json").read_text())
        self.home = home
        self.repo = home / "repo"
        shutil.copytree(template / "repo", self.repo, symlinks=True)
        self.scratch = home / "session-scratch"
        self.scratch.mkdir()
        self.runtime_tmp = home / "runtime-tmp"
        self.runtime_tmp.mkdir()
        self.spec = home / "spec.md"
        self.spec.write_text("Story SKL-58.\n")
        self.env = clean_env({"TMPDIR": str(self.runtime_tmp)})
        self.preflight_report = self.repo / facts["artifacts"]["preflight"]
        self.sweep_report = self.repo / facts["artifacts"]["sweep"]

    def script(self, command: str, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        return run_script(*command.split(), "--repo", str(self.repo), "--base", "HEAD", *args,
                          env=env or self.env)

    def preflight_stands(self) -> bool:
        return ("PASS" in self.preflight_report.read_text()
                and Path(f"{self.preflight_report}.stamp").is_file())


@pytest.fixture
def gate(template, tmp_path) -> Gate:
    return Gate(tmp_path, template)


def test_the_preflight_suite_runs_in_a_checkout_inside_the_session_directory(template):
    suite_cwd = Path(json.loads((template / "facts.json").read_text())["suite_cwd"])
    assert not suite_cwd.is_absolute(), "the preflight checkout escaped the session scratch directory"
    assert suite_cwd.parts[0].startswith("adversarial-preflight."), suite_cwd
    assert len(suite_cwd.parts) == 2, suite_cwd


def test_dossiers_and_the_phase_agent_stay_inside_the_supplied_session_directory(gate):
    # --scratch wins over an ambient ADVERSARIAL_SCRATCH, which is never created.
    ambient = gate.home / "ambient-scratch"
    first = last_line_path(gate.script(
        "dossier sweep", "--spec", str(gate.spec), "--scratch", str(gate.scratch),
        env={**gate.env, "ADVERSARIAL_SCRATCH": str(ambient)},
    ))
    assert first.is_file(), f"the dossier was not written: {first}"
    assert first.parent.parent == gate.scratch, f"{first} is not inside a per-run directory of the session's"
    assert first.parent.name.startswith("run."), first
    assert not ambient.exists(), "the ambient ADVERSARIAL_SCRATCH redirected the run"

    agent = (
        '{ printf "REVIEW-RAN: yes\\n"; '
        'printf "scratch=%s\\n" "${ADVERSARIAL_SESSION_SCRATCH:-none}"; '
        'printf "cwd=%s\\n" "$PWD"; } > {output_file}'
    )
    sweep = gate.script("run sweep", "--scratch", str(gate.scratch), "--agent-cmd", agent)
    assert sweep.returncode == 0, sweep.stdout + sweep.stderr
    lines = gate.sweep_report.read_text().splitlines()
    assert f"scratch={gate.scratch}" in lines, f"the agent did not get the session directory: {lines}"
    cwd = next(line for line in lines if line.startswith("cwd=")).removeprefix("cwd=")
    assert gate.scratch in Path(cwd).parents, f"the run checkout is outside the session directory: {cwd}"
    # Two runs never share a dossier path inside the session directory.
    dossiers = sorted(gate.scratch.glob("run.*/sweep-dossier.md"))
    assert len(dossiers) == 2 and first in dossiers, dossiers
    # SKL-411 AC7: the dossier names the session scratch directory through the variable, never by
    # path, so its bytes are the same on any machine; a subagent's brief gives it the path.
    for dossier in dossiers:
        text = dossier.read_text()
        assert "$ADVERSARIAL_SESSION_SCRATCH" in text, "the dossier does not name the session scratch directory"
        assert str(gate.scratch) not in text, "the dossier names the per-run session scratch path"


def test_a_throwaway_checkout_is_created_inside_the_session_directory(gate):
    worktree = last_line_path(gate.script("checkout", "--scratch", str(gate.scratch)))
    assert worktree.is_dir(), f"the throwaway checkout was not created: {worktree}"
    assert worktree.parent.parent == gate.scratch, f"the throwaway checkout escaped the session directory: {worktree}"
    assert worktree.parent.name.startswith("adversarial-checkout."), \
        f"the throwaway checkout reused the session directory itself: {worktree}"


def test_without_scratch_the_run_stays_out_of_the_checkout(gate):
    written = last_line_path(gate.script("dossier sweep", "--spec", str(gate.spec)))
    assert written.is_file(), f"the dossier was not written: {written}"
    assert gate.runtime_tmp in written.parents, \
        f"without --scratch the run must use a standalone directory, got {written}"
    assert gate.repo not in written.parents, f"the dossier was written inside the checkout: {written}"


def relative_scratch(gate: Gate) -> tuple[str, Path]:
    return "relative-scratch", gate.repo / "relative-scratch"


def empty_scratch(gate: Gate) -> tuple[str, None]:
    return "", None


def scratch_inside_the_repository(gate: Gate) -> tuple[str, Path]:
    return str(gate.repo / "scratch"), gate.repo / "scratch"


def scratch_that_is_a_file(gate: Gate) -> tuple[str, None]:
    unusable = gate.home / "not-a-directory"
    unusable.write_text("x\n")
    return str(unusable), None


def read_only_scratch(gate: Gate) -> tuple[str, None]:
    gate.scratch.chmod(0o500)
    return str(gate.scratch), None


PREFLIGHT = "preflight --full-suite on --test-cmd true"


# One validation serves every command that takes --scratch: each refusal once, through the
# preflight, and one of them through a model phase's dossier as well.
@pytest.mark.parametrize("command, unusable, reason", [
    (PREFLIGHT, relative_scratch, "absolute path"),
    (PREFLIGHT, empty_scratch, "needs a directory value"),
    (PREFLIGHT, scratch_inside_the_repository, "outside the repository"),
    ("dossier sweep", scratch_inside_the_repository, "outside the repository"),
    (PREFLIGHT, scratch_that_is_a_file, "must be a directory"),
    pytest.param(PREFLIGHT, read_only_scratch, "not writable", marks=pytest.mark.skipif(
        os.geteuid() == 0, reason="root ignores a 0500 directory mode (CAP_DAC_OVERRIDE)")),
], ids=["relative", "empty", "inside-repository", "inside-repository-dossier", "file", "read-only"])
def test_an_unusable_scratch_is_refused_and_the_accepted_preflight_stands(gate, command, unusable, reason):
    value, must_not_exist = unusable(gate)
    try:
        refused = gate.script(command, "--scratch", value)
    finally:
        gate.scratch.chmod(0o700)
    assert refused.returncode == 2, refused.stdout + refused.stderr
    assert reason in refused.stderr, refused.stderr
    if must_not_exist is not None:
        assert not must_not_exist.exists(), "a refused scratch path was created inside the checkout"
    assert gate.preflight_stands(), "the refused run discarded the accepted preflight"
    assert list(gate.scratch.iterdir()) == [], "the refused run wrote into the session directory"
