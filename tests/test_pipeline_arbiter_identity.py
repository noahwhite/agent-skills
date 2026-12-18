"""The arbitration report carries the arbiter's identity, and every accepted arbitration is retained.

SKL-178 (AC 6). When the script accepts an arbitrate phase, on `run` or on `record`, it writes
`ARBITER-AGENT: <name>`, `ARBITER-MODEL: <model id as given>` and `ARBITER-HEAD: <full HEAD SHA>`
directly after the unchanged first line `REVIEW-RAN: yes`, before it stamps the artifact. The name
comes from `--agent` (or `ADVERSARIAL_AGENT`, which `--agent` overrides); an absent agent or model is
written as `not-supplied`. It then publishes an immutable copy of the report, before stamping it, under
`<git common dir>/adversarial-pipeline/arbitration-rounds` as
`round-<UTC timestamp>-<full HEAD SHA>-<first 12 hex of the report sha256>-<n>.md` with a no-clobber
hard link, and prints the retained absolute path on stderr. A re-run's discard and `cleanup` never
remove a retained copy, and every worktree of the clone resolves the same directory.

Three states of one repository are built once per test session (shared by every xdist worker,
read-only) and each test works on its own copy: `ready` (preflight, sweep and hunt accepted),
`dossiered` (`ready` plus the arbitrate dossier, so a test goes straight to `record`) and `arbitrated`
(`ready` plus one accepted `run arbitrate`, whose outcome is kept for the tests to read). The run state
names commits and content hashes only, so it is accepted at any path; the one exception is the
dossier's tripwire baseline, which `Gate.copy_of` moves to the copy's path.
"""

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "adversarial-review-pipeline" / "scripts" / "run-adversarial-pipeline.sh"
BASE_REF = "base"
AGENT_NAME = "Mistral Large 4"
# A model id the progress label would rewrite (space, '&', quote): the header carries it verbatim.
MODEL_ID = "openrouter/mistralai/mistral large & 'x'"
REPORT_BODY = "arbitrate report\n"
PLAIN_REPORT = f"REVIEW-RAN: yes\n{REPORT_BODY}".encode()
FIXED_TS = "20260101T000000Z"
SQUATTER = "an earlier round\n"
RETAINED_RE = re.compile(r"^round-(\d{8}T\d{6}Z)-([0-9a-f]{40})-([0-9a-f]{12})-([1-9][0-9]*)\.md$")
TEMPLATE_NAME = "pipeline-arbiter-identity"

GIT_ISOLATION = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
GIT_LOCATORS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE",
                "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_EXTERNAL_DIFF",
                "GIT_DEFAULT_HASH", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT")

needs_unprivileged_user = pytest.mark.skipif(
    os.geteuid() == 0, reason="root ignores directory permissions")


def isolated_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("ADVERSARIAL_", "GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))
           and k not in GIT_LOCATORS}
    return {**env, **GIT_ISOLATION}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True, env=isolated_env(),
    ).stdout.strip()


def run_script(*args: str, env: dict[str, str], pid_file: Path | None = None) -> subprocess.CompletedProcess:
    """Run the script. With `pid_file` it leads a session of its own and its PID is written there."""
    command = ["bash", str(SCRIPT), *args]
    if pid_file is not None:
        command = ["sh", "-c", 'echo "$$" > "$0" && exec "$@"', str(pid_file), *command]
    return subprocess.run(command, capture_output=True, text=True, env=env, cwd=str(ROOT),
                          timeout=300, start_new_session=pid_file is not None)


def line_value(text: str, prefix: str) -> str:
    lines = [line for line in text.splitlines() if line.startswith(prefix)]
    assert len(lines) == 1, f"expected exactly one {prefix!r} line, got {lines}"
    return lines[0][len(prefix):]


def agent_cmd(first_line: str = "REVIEW-RAN: yes") -> str:
    return f'printf "%s\\n%s" "{first_line}" "{REPORT_BODY}" > {{output_file}}'


def expected_report(agent: str, model: str, head: str) -> str:
    return (f"REVIEW-RAN: yes\nARBITER-AGENT: {agent}\nARBITER-MODEL: {model}\n"
            f"ARBITER-HEAD: {head}\n{REPORT_BODY}")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Gate:
    """A prepared repository under `home`, with the scratch and temporary directories beside it."""

    def __init__(self, home: Path, facts: dict):
        self.home = home
        self.facts = facts
        self.repo = home / "repo"
        self.spec = home / "spec.md"
        self.scratch = home / "session-scratch"
        self.env = {**isolated_env(), "TMPDIR": str(home / "runtime-tmp")}
        self.head = facts["head"]
        self.rounds = self.repo / facts["rounds"]
        self.artifacts = {phase: self.repo / rel for phase, rel in facts["artifacts"].items()}
        self.arbitration = self.artifacts["arbitrate"]
        self.stamp = Path(f"{self.arbitration}.stamp")
        self.pid_file = home / "script.pid"

    @classmethod
    def view(cls, template: Path) -> "Gate":
        """A built template itself, to read: nothing may run in it."""
        return cls(template, json.loads((template / "facts.json").read_text()))

    @classmethod
    def copy_of(cls, home: Path, template: Path) -> "Gate":
        """One test's (or one deeper template's) own copy of a built template."""
        source = cls.view(template)
        home.mkdir(parents=True, exist_ok=True)
        gate = cls(home, source.facts)
        shutil.copytree(source.repo, gate.repo, symlinks=True)
        shutil.copy2(source.spec, gate.spec)
        gate.scratch.mkdir()
        (home / "runtime-tmp").mkdir()
        if source.facts.get("dossiered"):
            # The dossier's tripwire baseline records each hooks directory by the sha256 of its path,
            # the one path-bound value in the run state: name the copy's hooks directory instead. A
            # baseline this does not fit fails every record with exit 18.
            baseline = gate.arbitration.parent / "arbitrate.primary"
            there, here = (sha256(str(g.rounds.parent.parent / "hooks").encode()) for g in (source, gate))
            recorded = baseline.read_text()
            assert there in recorded, "the dossier baseline no longer records the hooks directory by path hash"
            baseline.write_text(recorded.replace(there, here))
        return gate

    def save(self, **more) -> None:
        """Make this gate a template: record the facts its copies share."""
        (self.home / "facts.json").write_text(json.dumps({**self.facts, **more}))

    def common(self) -> list[str]:
        return ["--repo", str(self.repo), "--base", BASE_REF, "--spec", str(self.spec)]

    def run(self, phase: str, *extra: str, env: dict[str, str] | None = None,
            first_line: str = "REVIEW-RAN: yes", own_session: bool = False) -> subprocess.CompletedProcess:
        return run_script("run", phase, *self.common(), "--scratch", str(self.scratch),
                          "--agent-cmd", agent_cmd(first_line), *extra, env=env or self.env,
                          pid_file=self.pid_file if own_session else None)

    def dossier(self) -> Path:
        """Write the arbitrate dossier, leaving the phase ready to record; returns its checkout."""
        written = run_script("dossier", "arbitrate", *self.common(), "--scratch", str(self.scratch),
                             env=self.env)
        assert written.returncode == 0, written.stdout + written.stderr
        return Path(line_value(written.stderr, "CHECKOUT: "))

    def record(self, *extra: str, env: dict[str, str] | None = None,
               own_session: bool = False) -> subprocess.CompletedProcess:
        return run_script("record", "arbitrate", *self.common(), *extra, env=env or self.env,
                          pid_file=self.pid_file if own_session else None)

    def retained(self) -> list[Path]:
        return sorted(self.rounds.iterdir()) if self.rounds.is_dir() else []

    def stamp_covers_the_report(self) -> bool:
        return f"sha256={sha256(self.arbitration.read_bytes())}\n" in self.stamp.read_text()

    def fixed_clock(self) -> dict[str, str]:
        """An environment whose `date` prints one fixed UTC timestamp, so retained names are predictable."""
        shim = self.home / "clock-bin"
        shim.mkdir(exist_ok=True)
        fake = shim / "date"
        fake.write_text(f"#!/bin/sh\necho {FIXED_TS}\n")
        fake.chmod(0o755)
        return {**self.env, "PATH": f"{shim}{os.pathsep}{self.env['PATH']}"}

    def signalling(self, name: str, target: str, commands: dict[str, str]) -> dict[str, str]:
        """An environment whose named commands each send TERM once (to the target), then run for real.

        `commands` maps a command to text its arguments must contain for the call to send the signal
        ("" for any call). A sent signal leaves the marker file `<home>/signalled-<name>-<command>`.
        """
        shim = self.home / f"signal-bin-{name}"
        shim.mkdir()
        send = SIGNAL_TARGETS[target].replace("{pid_file}", str(self.pid_file))
        for command, args in commands.items():
            real = shutil.which(command, path=self.env["PATH"])
            marker = self.signal_marker(name, command)
            (shim / command).write_text(
                f"#!/bin/sh\ncase \"$*\" in *'{args}'*)\n"
                f"  if [ ! -e '{marker}' ]; then : > '{marker}'; {send}; fi ;;\nesac\n"
                f"exec '{real}' \"$@\"\n")
            (shim / command).chmod(0o755)
        return {**self.env, "PATH": f"{shim}{os.pathsep}{self.env['PATH']}"}

    def signal_marker(self, name: str, command: str) -> Path:
        return self.home / f"signalled-{name}-{command}"


def build_ready(staging: Path) -> None:
    """A repository whose preflight, sweep and hunt are accepted, plus the facts every copy shares."""
    repo = staging / "repo"
    repo.mkdir()
    head, common_dir = subprocess.run(["sh", "-ec", f"""
        git init -q
        git config user.email agent-skills@example.com
        git config user.name agent-skills
        git config commit.gpgsign false
        git config tag.gpgsign false
        echo 'x = 1' > app.py; git add -A; git commit -qm base; git tag {BASE_REF}
        echo 'x = 2' > app.py; git commit -qam head
        git rev-parse HEAD; git rev-parse --path-format=absolute --git-common-dir
        """], cwd=repo, check=True, capture_output=True, text=True, env=isolated_env()).stdout.split()
    spec = staging / "spec.md"
    spec.write_text("Story SKL-178: arbiter identity header and retained arbitration reports.\n")
    scratch = staging / "build-scratch"
    scratch.mkdir()
    (staging / "build-tmp").mkdir()
    env = {**isolated_env(), "TMPDIR": str(staging / "build-tmp")}
    common = ["--repo", str(repo), "--base", BASE_REF, "--scratch", str(scratch)]
    steps = (["preflight", "--full-suite", "on", "--test-cmd", "true", *common],
             ["run", "sweep", *common, "--spec", str(spec), "--agent-cmd", agent_cmd()],
             ["run", "hunt", *common, "--spec", str(spec), "--agent-cmd", agent_cmd()])
    for step in steps:
        done = run_script(*step, env=env)
        assert done.returncode == 0, done.stdout + done.stderr
    listed = run_script("paths", "--repo", str(repo), "--base", BASE_REF, env=env)
    assert listed.returncode == 0, listed.stdout + listed.stderr
    paths = {name: path for name, _, path in (line.partition(" ") for line in listed.stdout.splitlines())}
    (staging / "facts.json").write_text(json.dumps({
        "head": head,
        "rounds": str((Path(common_dir) / "adversarial-pipeline" / "arbitration-rounds").relative_to(repo)),
        "artifacts": {phase: str(Path(paths[phase]).relative_to(repo))
                      for phase in ("sweep", "hunt", "arbitrate")},
    }))


def build_dossiered(staging: Path, ready: Path) -> None:
    """`ready` plus the arbitrate dossier: the phase is bound and waits for a report to record."""
    gate = Gate.copy_of(staging, ready)
    checkout = gate.dossier()
    # Recording never reads the checkout; removing it leaves no worktree registered in the copies.
    removed = run_script("cleanup", str(checkout), "--repo", str(gate.repo), env=gate.env)
    assert removed.returncode == 0, removed.stdout + removed.stderr
    gate.save(dossiered=True)


def first_round(gate: Gate) -> tuple[str, str]:
    """The report the first accepted round carries and the stem of its retained name."""
    report = expected_report(AGENT_NAME, MODEL_ID, gate.head)
    return report, f"round-{FIXED_TS}-{gate.head}-{sha256(report.encode())[:12]}"


def build_arbitrated(staging: Path, ready: Path) -> None:
    """`ready` plus one accepted `run arbitrate` beside an earlier round of the same name."""
    gate = Gate.copy_of(staging, ready)
    _, stem = first_round(gate)
    gate.rounds.mkdir(parents=True)
    (gate.rounds / f"{stem}-1.md").write_text(SQUATTER)
    env = {**gate.fixed_clock(), "ADVERSARIAL_AGENT": "From Env"}   # --agent wins over the environment
    first = gate.run("arbitrate", "--agent", AGENT_NAME, "--model", MODEL_ID, env=env)
    gate.save(first={"returncode": first.returncode, "stdout": first.stdout, "stderr": first.stderr})


@pytest.fixture(scope="session")
def ready(build_once) -> Path:
    return build_once(f"{TEMPLATE_NAME}-ready", build_ready)


@pytest.fixture(scope="session")
def dossiered(build_once, ready) -> Path:
    return build_once(f"{TEMPLATE_NAME}-dossiered", lambda staging: build_dossiered(staging, ready))


@pytest.fixture(scope="session")
def arbitrated(build_once, ready) -> Path:
    return build_once(f"{TEMPLATE_NAME}-arbitrated", lambda staging: build_arbitrated(staging, ready))


@pytest.fixture
def gate(ready, tmp_path) -> Gate:
    return Gate.copy_of(tmp_path / "gate", ready)


@pytest.fixture
def recording(dossiered, tmp_path) -> Gate:
    """A gate whose arbitrate dossier is written: the test writes the report and records it."""
    return Gate.copy_of(tmp_path / "gate", dossiered)


@pytest.fixture
def accepted(arbitrated, tmp_path) -> Gate:
    """A gate whose first arbitration round is accepted and retained (see `build_arbitrated`)."""
    return Gate.copy_of(tmp_path / "gate", arbitrated)


# --- run: the identity lines and the retained copy -----------------------------------------------------

def test_run_writes_the_identity_lines_and_retains_the_round_without_overwriting(arbitrated):
    gate = Gate.view(arbitrated)
    first = gate.facts["first"]
    report, stem = first_round(gate)
    assert first["returncode"] == 0, first["stdout"] + first["stderr"]
    assert gate.arbitration.read_text() == report
    assert first["stdout"] == report   # stdout carries the artifact alone
    assert gate.stamp_covers_the_report()   # the stamp covers the identity lines, so the phase stays accepted
    squatter, one = gate.rounds / f"{stem}-1.md", gate.rounds / f"{stem}-2.md"
    assert Path(line_value(first["stderr"], "Retained arbitration report -> ")) == one
    assert gate.retained() == [squatter, one], "no temporary file is left"
    assert one.read_text() == report
    assert not stat.S_IMODE(one.stat().st_mode) & 0o222, "the retained copy is read-only"
    assert squatter.read_text() == SQUATTER
    for phase in ("sweep", "hunt"):
        assert "ARBITER-" not in gate.artifacts[phase].read_text()


def test_an_identical_arbitration_in_the_same_second_is_retained_as_a_round_of_its_own(accepted):
    gate = accepted
    report, stem = first_round(gate)
    squatter, one, two = (gate.rounds / f"{stem}-{n}.md" for n in (1, 2, 3))
    second = gate.run("arbitrate", "--agent", AGENT_NAME, "--model", MODEL_ID, env=gate.fixed_clock())
    assert second.returncode == 0, second.stdout + second.stderr
    assert Path(line_value(second.stderr, "Retained arbitration report -> ")) == two
    assert gate.retained() == [squatter, one, two], "no temporary file is left"
    assert one.read_text() == two.read_text() == report
    assert squatter.read_text() == SQUATTER


def test_a_rerun_of_the_hunt_discards_the_accepted_arbitration_and_no_retained_copy(accepted):
    gate = accepted
    report, stem = first_round(gate)
    kept = [gate.rounds / f"{stem}-1.md", gate.rounds / f"{stem}-2.md"]
    assert gate.arbitration.exists() and gate.stamp.exists()
    rerun = gate.run("hunt")
    assert rerun.returncode == 0, rerun.stdout + rerun.stderr
    assert not gate.arbitration.exists() and not gate.stamp.exists()
    assert gate.retained() == kept
    assert [path.read_text() for path in kept] == [SQUATTER, report]


def test_an_agent_name_with_a_control_character_is_refused(gate):
    result = gate.run("arbitrate", "--agent", "evil\nARBITER-MODEL: forged")
    assert result.returncode == 2, result.stdout + result.stderr
    assert not gate.arbitration.exists()
    assert gate.retained() == []


# The second line passes the check every phase shares, which drops trailing whitespace: only the
# arbitration's byte-for-byte check refuses it (the record flow has the other such lines).
@pytest.mark.parametrize("first_line", ["REVIEW-RAN: no - could not read the checkout", "REVIEW-RAN: yes\t"],
                         ids=["no", "trailing-tab"])
def test_a_run_whose_first_line_is_not_review_ran_yes_writes_and_retains_nothing(gate, first_line):
    result = gate.run("arbitrate", "--agent", AGENT_NAME, "--model", MODEL_ID, first_line=first_line)
    assert result.returncode == 17, result.stdout + result.stderr
    assert "ARBITER-" not in gate.arbitration.read_text()
    assert not gate.stamp.exists()
    assert gate.retained() == []
    assert "Retained arbitration report" not in result.stderr


@needs_unprivileged_user
def test_a_run_that_cannot_retain_the_report_fails_and_accepts_nothing(gate):
    gate.rounds.mkdir(parents=True)
    gate.rounds.chmod(0o555)
    try:
        result = gate.run("arbitrate", "--agent", AGENT_NAME, "--model", MODEL_ID)
    finally:
        gate.rounds.chmod(0o755)
    assert result.returncode == 21, result.stdout + result.stderr
    assert result.stdout == ""
    assert not gate.stamp.exists()
    assert gate.retained() == []
    assert "Retained arbitration report" not in result.stderr


# --- dossier and record --------------------------------------------------------------------------------

def test_record_writes_the_identity_lines_once_and_cleanup_keeps_the_retained_copy(dossiered, tmp_path):
    # The clone path holds a backslash, which `sha256sum <file>` would escape in its output: the
    # digest in the retained name and in the stamp must still be the report's own.
    gate = Gate.copy_of(tmp_path / "back\\slash" / "gate", dossiered)
    gate.arbitration.write_bytes(PLAIN_REPORT)
    # Without --agent, the environment supplies the name.
    recorded = gate.record("--model", MODEL_ID, env={**gate.env, "ADVERSARIAL_AGENT": "From Env"})
    assert recorded.returncode == 0, recorded.stdout + recorded.stderr
    report = gate.arbitration.read_bytes()
    assert report.decode() == expected_report("From Env", MODEL_ID, gate.head)
    assert gate.stamp_covers_the_report()
    path = Path(line_value(recorded.stderr, "Retained arbitration report -> "))
    assert path.is_absolute() and path.parent == gate.rounds
    assert gate.retained() == [path]
    assert path.read_bytes() == report
    match = RETAINED_RE.match(path.name)
    assert match, path.name
    assert match.group(2, 3, 4) == (gate.head, sha256(report)[:12], "1")
    assert not stat.S_IMODE(path.stat().st_mode) & 0o222, "the retained copy is read-only"
    assert str(path) not in recorded.stdout

    # One dossier accepts one arbitration: recording it again fails and the acceptance stands.
    again = gate.record("--agent", "Other Agent", "--model", "other/model")
    assert again.returncode == 15, again.stdout + again.stderr
    assert gate.arbitration.read_bytes() == report
    assert gate.stamp_covers_the_report()
    assert gate.retained() == [path]
    assert "Retained arbitration report" not in again.stderr

    made = run_script("checkout", "--repo", str(gate.repo), "--base", BASE_REF,
                      "--scratch", str(gate.scratch), env=gate.env)
    assert made.returncode == 0, made.stdout + made.stderr
    checkout = Path(made.stdout.strip().splitlines()[-1])
    assert checkout.is_dir()
    removed = run_script("cleanup", str(checkout), "--repo", str(gate.repo), env=gate.env)
    assert removed.returncode == 0, removed.stdout + removed.stderr
    assert not checkout.exists()
    assert gate.retained() == [path] and path.read_bytes() == report


def test_an_arbitration_first_line_that_is_not_exact_writes_and_retains_nothing(recording):
    # Each of these passes the check every phase shares, which drops a CR, trailing whitespace and
    # (through a shell variable) a NUL: only the arbitration's byte-for-byte check refuses them.
    gate = recording
    for first_line in ("REVIEW-RAN: yes ", "REVIEW-RAN: yes\r", "REVIEW-RAN: ye\0s"):
        written = f"{first_line}\n{REPORT_BODY}".encode()
        gate.arbitration.write_bytes(written)
        result = gate.record("--agent", AGENT_NAME, "--model", MODEL_ID)
        assert result.returncode == 17, (first_line, result.stdout + result.stderr)
        assert gate.arbitration.read_bytes() == written, first_line
        assert not gate.stamp.exists(), first_line
        assert gate.retained() == [], first_line


@needs_unprivileged_user
def test_a_record_that_cannot_publish_or_stamp_restores_the_report_for_a_retry(recording):
    gate = recording
    gate.arbitration.write_bytes(PLAIN_REPORT)
    identity = ("--agent", AGENT_NAME, "--model", MODEL_ID)

    # The retention directory cannot take the copy.
    gate.rounds.mkdir(parents=True)
    gate.rounds.chmod(0o555)
    try:
        unpublished = gate.record(*identity)
    finally:
        gate.rounds.chmod(0o755)
    assert unpublished.returncode == 21, unpublished.stdout + unpublished.stderr
    assert "Retained arbitration report" not in unpublished.stderr
    assert not gate.stamp.exists()
    assert gate.retained() == []
    # The report is restored as the subagent wrote it, so a retried record is not double-headed.
    assert gate.arbitration.read_bytes() == PLAIN_REPORT

    # A directory at the stamp path: the copy is published, then removed when the stamp cannot land.
    gate.stamp.mkdir()
    unstamped = gate.record(*identity)
    assert unstamped.returncode == 21, unstamped.stdout + unstamped.stderr
    assert "Retained arbitration report" not in unstamped.stderr
    assert gate.stamp.is_dir() and list(gate.stamp.iterdir()) == []
    assert gate.retained() == []
    assert gate.arbitration.read_bytes() == PLAIN_REPORT

    gate.stamp.rmdir()
    retry = gate.record(*identity)
    assert retry.returncode == 0, retry.stdout + retry.stderr
    assert gate.arbitration.read_text() == expected_report(AGENT_NAME, MODEL_ID, gate.head)
    assert gate.stamp_covers_the_report()
    assert gate.retained() == [Path(line_value(retry.stderr, "Retained arbitration report -> "))]


# --- signals -------------------------------------------------------------------------------------------

# The script leads a session of its own, so the group is the script and everything it started; its
# PID is in the file `run_script` writes.
SIGNAL_TARGETS = {
    "group": "kill -TERM 0",
    "script-pid": "kill -TERM \"$(cat '{pid_file}')\"",
}


@pytest.mark.parametrize("target", sorted(SIGNAL_TARGETS))
def test_a_signal_rolls_a_record_back_before_publishing_and_is_ignored_from_then_on(recording, target):
    gate = recording
    gate.arbitration.write_bytes(PLAIN_REPORT)
    identity = ("--agent", AGENT_NAME, "--model", MODEL_ID)

    # `tail` runs only while the identity lines are being written, before anything is published.
    early = gate.signalling("early", target, {"tail": ""})
    interrupted = gate.record(*identity, env=early, own_session=True)
    assert gate.signal_marker("early", "tail").exists()
    assert interrupted.returncode == 143, interrupted.stdout + interrupted.stderr
    assert not gate.stamp.exists()
    assert gate.arbitration.read_bytes() == PLAIN_REPORT
    assert gate.retained() == []

    # The retry starts from the same report. `ln` publishes the retained copy; the `rm` that clears
    # the transaction files runs after the copy and the stamp have both landed.
    late = gate.signalling("late", target, {"ln": "", "rm": "arbitrate-original."})
    result = gate.record(*identity, env=late, own_session=True)
    assert gate.signal_marker("late", "ln").exists() and gate.signal_marker("late", "rm").exists()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "stays accepted" in result.stderr
    assert gate.arbitration.read_text() == expected_report(AGENT_NAME, MODEL_ID, gate.head)
    assert gate.stamp_covers_the_report()
    assert gate.retained() == [Path(line_value(result.stderr, "Retained arbitration report -> "))]


@pytest.mark.parametrize("target", sorted(SIGNAL_TARGETS))
def test_a_signal_after_run_accepts_the_arbitration_keeps_it_accepted(gate, target):
    # This `rm` runs in `run` itself, after the acceptance child has returned.
    shimmed = gate.signalling("accepted", target, {"rm": "accept-reason."})
    # Without --agent, the environment supplies the name on `run` too.
    result = gate.run("arbitrate", "--model", MODEL_ID, env={**shimmed, "ADVERSARIAL_AGENT": AGENT_NAME},
                      own_session=True)
    assert gate.signal_marker("accepted", "rm").exists()
    assert result.returncode == 143, result.stdout + result.stderr
    assert "stays accepted" in result.stderr
    assert gate.arbitration.read_text() == expected_report(AGENT_NAME, MODEL_ID, gate.head)
    assert gate.stamp_covers_the_report()
    assert gate.retained() == [Path(line_value(result.stderr, "Retained arbitration report -> "))]


# --- linked worktrees ----------------------------------------------------------------------------------

def test_a_linked_worktree_retains_in_the_shared_directory_and_absent_names_are_not_supplied(gate):
    linked = gate.home / "linked"
    git(gate.repo, "worktree", "add", "-q", "--detach", str(linked), "HEAD")
    # The linked worktree keeps run state of its own: give it the accepted phases of the same commits.
    own_state = Path(git(linked, "rev-parse", "--path-format=absolute", "--git-path", "adversarial-pipeline"))
    primary_state = gate.arbitration.parent.parent.parent
    assert own_state != primary_state
    shutil.copytree(primary_state / "runs", own_state / "runs")

    result = run_script("run", "arbitrate", "--repo", str(linked), "--base", BASE_REF,
                        "--spec", str(gate.spec), "--scratch", str(gate.scratch),
                        "--agent-cmd", agent_cmd(), env=gate.env)
    assert result.returncode == 0, result.stdout + result.stderr
    path = Path(line_value(result.stderr, "Retained arbitration report -> "))
    assert path.parent == gate.rounds
    assert gate.retained() == [path]
    assert not gate.arbitration.exists(), "the primary worktree's own run was not touched"
    # Neither --agent nor --model was given, and the environment names no agent.
    assert path.read_text() == expected_report("not-supplied", "not-supplied", gate.head)
    git(gate.repo, "worktree", "remove", "--force", str(linked))
    assert path.exists()
