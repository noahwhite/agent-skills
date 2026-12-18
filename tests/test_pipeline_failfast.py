"""A gate phase that cannot run is failed fast, and its failure is diagnosable.

SKL-20, SKL-127, SKL-147, SKL-365. The pipeline script takes the model id it was given (`--model`),
can check that model's availability before spending any agent budget (`--probe-cmd`), runs the
agent under one SIGKILL deadline of its whole process group, shows progress on stderr without
touching the artifact, fails a phase whose agent or probe changed the primary checkout, and prints
the streams it can see when a phase fails.

Every scenario drives the script with fake agent and probe commands in a throwaway repository. The
starting states (an accepted preflight; an accepted sweep and hunt after it; a linked worktree with
its own preflight) are built once per session for every xdist worker and copied per test: the
gate's state lives under `<repo>/.git/adversarial-pipeline` and names no absolute path, so a copy
is accepted as it stands. A test that needs the agent to be running waits for a file the agent
writes, and one that needs a process gone reads /proc. The only real time a test waits out is a
deadline or a progress line of the script itself, which counts in whole wall-clock seconds.
"""

import errno
import os
import re
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "adversarial-review-pipeline" / "scripts" / "run-adversarial-pipeline.sh"
RUNTIMES_COPIES = [ROOT / "shared" / "runtimes.md", *sorted(ROOT.glob("skills/*/references/runtimes.md"))]
ECHOED_REVIEWED_FILE = ROOT / "tests" / "fixtures" / "sandbox_echo" / "echoed-reviewed-file.txt"

OK_AGENT = '{ printf "REVIEW-RAN: yes\\nsweep ok\\n"; } > {output_file}'
WAIT = 60  # seconds a test waits for something that normally takes milliseconds


def clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """The test's own environment: the gate's ADVERSARIAL_* variables must never leak in."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("ADVERSARIAL_")}
    return {**env, **(extra or {})}


def run_script(*args: str, env: dict[str, str], **kwargs) -> subprocess.CompletedProcess:
    if "stdout" not in kwargs and "stderr" not in kwargs:
        kwargs["capture_output"] = True
    return subprocess.run(["bash", str(SCRIPT), *args], text=True, env=env, cwd=str(ROOT), timeout=180, **kwargs)


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return done.stdout.strip()


@dataclass
class Gate:
    """A throwaway repository with an accepted preflight, its session scratch directory, and the
    artifact paths the script's `paths` command reported for it."""

    base: Path
    rel: dict[str, str]

    @property
    def repo(self) -> Path:
        return self.base / "repo"

    @property
    def scratch(self) -> Path:
        return self.base / "session-scratch"

    @property
    def env(self) -> dict[str, str]:
        return clean_env({"TMPDIR": str(self.base / "runtime-tmp")})

    @property
    def config(self) -> Path:
        return self.repo / ".git" / "config"

    @property
    def worktree_config(self) -> Path:
        return self.repo / ".git" / "config.worktree"

    @property
    def sib(self) -> Path:
        """The linked worktree of the `linked` state."""
        return self.base / "sib"

    @property
    def sib_config(self) -> Path:
        """The linked worktree's own config.worktree."""
        return self.repo / ".git" / "worktrees" / "sib" / "config.worktree"

    @property
    def head(self) -> str:
        return (self.repo / ".git" / "refs" / "heads" / self.branch).read_text().strip()

    @property
    def branch(self) -> str:
        return (self.repo / ".git" / "HEAD").read_text().strip().removeprefix("ref: refs/heads/")

    def worktrees(self) -> list[str]:
        """The linked worktrees git has registered for the repository."""
        registered = self.repo / ".git" / "worktrees"
        return sorted(p.name for p in registered.iterdir()) if registered.is_dir() else []

    def artifact(self, phase: str) -> Path:
        return self.repo / self.rel[phase]

    def stamp(self, phase: str) -> Path:
        return Path(f"{self.artifact(phase)}.stamp")

    def state_bytes(self) -> bytes:
        """Every file the gate keeps for the repository: its run state and snapshots."""
        root = self.repo / ".git" / "adversarial-pipeline"
        return b"".join(p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file())

    def args(self, command: str, phase: str, *extra: str, repo: Path | None = None) -> list[str]:
        scratch = [] if command == "record" else ["--scratch", str(self.scratch)]
        return [command, phase, "--repo", str(repo or self.repo), "--base", "HEAD", *scratch, *extra]

    def run(self, phase: str, *extra: str, agent: str | None = OK_AGENT, model: str | None = "m",
            env: dict[str, str] | None = None, repo: Path | None = None, **kwargs) -> subprocess.CompletedProcess:
        flags = [*(["--model", model] if model is not None else []),
                 *(["--agent-cmd", agent] if agent is not None else []), *extra]
        return run_script(*self.args("run", phase, *flags, repo=repo), env=env or self.env, **kwargs)

    def sweep(self, *extra: str, **kwargs) -> subprocess.CompletedProcess:
        return self.run("sweep", *extra, **kwargs)

    def dossier(self, phase: str = "sweep") -> None:
        done = run_script(*self.args("dossier", phase), env=self.env)
        assert done.returncode == 0, done.stdout + done.stderr

    def record(self, *extra: str, phase: str = "sweep") -> subprocess.CompletedProcess:
        return run_script(*self.args("record", phase, "--model", "m", *extra), env=self.env)


PATHS_FILE = "artifact-paths.txt"   # in a template: `<phase> <path relative to the repository>` lines


def preflight(gate: Gate, repo: Path) -> None:
    done = run_script("preflight", "--full-suite", "on", "--repo", str(repo), "--base", "HEAD",
                      "--test-cmd", "true", "--scratch", str(gate.scratch), env=gate.env)
    assert done.returncode == 0, done.stdout + done.stderr


def build_preflighted(base: Path) -> None:
    """A repository with one commit and an accepted preflight. `git init` copies no template, so the
    hooks directory exists and is empty and a copy is a handful of files."""
    gate = Gate(base, {})
    for name in ("repo", "session-scratch", "runtime-tmp"):
        (base / name).mkdir()
    git(gate.repo, "init", "-q", "--template=")
    (gate.repo / ".git" / "hooks").mkdir()
    with open(gate.config, "a") as fh:
        fh.write("[user]\n\temail = agent-skills@example.com\n\tname = agent-skills\n")
    (gate.repo / "tracked.txt").write_text("one\n")
    git(gate.repo, "add", "tracked.txt")
    git(gate.repo, "commit", "-qm", "init")
    preflight(gate, gate.repo)
    listed = run_script("paths", "--repo", str(gate.repo), "--base", "HEAD", env=gate.env)
    assert listed.returncode == 0, listed.stdout + listed.stderr
    rel = {}
    for line in listed.stdout.splitlines():
        name, _, path = line.partition(" ")
        if path.startswith(str(gate.repo)):
            rel[name] = str(Path(path).relative_to(gate.repo))
    assert {"sweep", "hunt", "arbitrate"} <= set(rel), listed.stdout
    (base / PATHS_FILE).write_text("".join(f"{name} {path}\n" for name, path in rel.items()))


def load(base: Path) -> Gate:
    lines = (base / PATHS_FILE).read_text().splitlines()
    return Gate(base, dict(line.split(" ", 1) for line in lines))


def relocate_worktree(gate: Gate, built_at: Path) -> None:
    """A linked worktree and its repository name each other by absolute path: point both at the copy."""
    for link in (gate.sib / ".git", gate.repo / ".git" / "worktrees" / "sib" / "gitdir"):
        link.write_text(link.read_text().replace(str(built_at), str(gate.base)))


@pytest.fixture(scope="session")
def templates(build_once):
    """`templates(name)`: a starting state, built once for all workers and never written to again."""

    def derived(name: str, extend) -> Path:
        def build(base: Path) -> None:
            shutil.copytree(templates("preflighted"), base, symlinks=True, dirs_exist_ok=True)
            extend(load(base))
        return build_once(f"failfast-{name}", build)

    def hunted(gate: Gate) -> None:
        assert_exit(gate.sweep(), 0)
        assert_exit(gate.run("hunt"), 0, "hunt")

    def sibling(gate: Gate) -> None:
        git(gate.repo, "worktree", "add", "-q", "-b", "sib", str(gate.sib))
        preflight(gate, gate.sib)

    def templates(name: str) -> Path:
        if name == "preflighted":
            return build_once("failfast-preflighted", build_preflighted)
        return derived(name, {"hunted": hunted, "sibling": sibling}[name])

    return templates


def copy_of(template: Path, tmp_path: Path) -> Gate:
    base = tmp_path / "gate"
    shutil.copytree(template, base, symlinks=True)
    return load(base)


@pytest.fixture
def gate(templates, tmp_path) -> Gate:
    """An accepted preflight, and nothing after it."""
    return copy_of(templates("preflighted"), tmp_path)


@pytest.fixture
def hunted(templates, tmp_path) -> Gate:
    """An accepted preflight, sweep and hunt: the state arbitration starts from."""
    return copy_of(templates("hunted"), tmp_path)


@pytest.fixture
def linked(templates, tmp_path) -> Gate:
    """A second worktree of the repository, `sib` on its own branch, with its own accepted preflight."""
    template = templates("sibling")
    gate = copy_of(template, tmp_path)
    relocate_worktree(gate, template)
    return gate


def completion_lines(stderr: str, phase: str = "sweep") -> list[str]:
    return [line for line in stderr.splitlines() if f"phase={phase} complete elapsed=" in line]


def assert_exit(result: subprocess.CompletedProcess, code: int, phase: str = "sweep") -> None:
    """The process status, and exactly one completion line that carries the same status."""
    assert result.returncode == code, result.stdout + result.stderr
    lines = completion_lines(result.stderr, phase)
    assert len(lines) == 1 and lines[0].endswith(f"exit={code}"), (lines, result.stderr)


def assert_refused(result: subprocess.CompletedProcess) -> None:
    """A usage refusal: exit 2 before the attempt starts, so no completion line at all."""
    assert result.returncode == 2, result.stdout + result.stderr
    assert "complete elapsed=" not in result.stderr, result.stderr


def q(path: Path | str) -> str:
    return shlex.quote(str(path))


def then_ok(*commands: str) -> str:
    """An agent that runs the commands, then writes a valid report."""
    return "; ".join([*commands, OK_AGENT])


def wait_for(condition, what: str, proc: subprocess.Popen | None = None) -> None:
    deadline = time.monotonic() + WAIT
    while not condition():
        if proc is not None and proc.poll() is not None:
            pytest.fail(f"the gate exited {proc.returncode} before {what}")
        if time.monotonic() >= deadline:
            if proc is not None:
                proc.kill()
            pytest.fail(f"timed out waiting until {what}")
        time.sleep(0.02)


def is_gone(pid: int) -> bool:
    """The process no longer runs: it has no /proc entry, or only a zombie's."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
    except (FileNotFoundError, ProcessLookupError):
        return True


def assert_child_killed(pidfile: Path, why: str) -> None:
    """The background child the agent left behind was killed with the phase's process group."""
    pid = int(pidfile.read_text())
    wait_for(lambda: is_gone(pid), f"{why} (pid {pid} is still running)")


def release(fifo: Path, proc: subprocess.Popen) -> None:
    """Let a command blocked on `read -r _ < fifo` go on, without blocking when it is not there yet."""
    deadline = time.monotonic() + WAIT
    while True:
        try:
            fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
            break
        except OSError as error:   # ENXIO: no reader yet
            if error.errno != errno.ENXIO or time.monotonic() >= deadline or proc.poll() is not None:
                proc.kill()
                pytest.fail(f"nothing ever read the release FIFO {fifo}: {error}")
            time.sleep(0.02)
    try:
        os.write(fd, b"go\n")
    finally:
        os.close(fd)


def run_until_started(gate: Gate, started: Path, attempt, reset=lambda: None) -> subprocess.CompletedProcess:
    """A phase killed by its deadline, in which the command under test did start. The script counts
    the deadline in whole wall-clock seconds, so `--timeout 1` expires at the next second boundary:
    the attempt is launched early in a second, and when the boundary still comes first (a loaded
    machine) it is repeated with a longer deadline instead of always waiting for a long one."""
    for seconds in ("1", "2", "6", "30"):
        into_second = time.time() % 1
        if into_second > 0.3:
            time.sleep(1 - into_second)
        result = attempt(seconds)
        assert_exit(result, 19)
        if started.exists():
            return result
        reset()
    pytest.fail(f"the command never started within a 30s deadline: {result.stderr}")


def config_changes(stderr: str) -> dict[str, str]:
    """The key names the failure reports, per `<file> <verb>` (for example `config added`)."""
    line = next(line for line in stderr.splitlines() if "Git config changes" in line)
    body = line.split("): ", 1)[1].rstrip().removesuffix(".")
    out = {}
    for note in body.split("; "):
        match = re.fullmatch(r"(config(?:\.worktree)? (?:added|removed|changed)) (.*)", note)
        if match:
            out[match[1]] = match[2]
    return out


def fake_git(gate: Gate, body: str) -> dict[str, str]:
    """An environment whose `git` runs the given shell lines first, then the real git."""
    fakebin = gate.base / "fakebin"
    fakebin.mkdir(exist_ok=True)
    wrapper = fakebin / "git"
    wrapper.write_text(f'#!/usr/bin/env bash\n{body}\nexec {q(shutil.which("git"))} "$@"\n')
    wrapper.chmod(0o755)
    env = gate.env
    return {**env, "PATH": f"{fakebin}:{env['PATH']}"}


# --- an accepted phase: the launch line, the completion line, and echoed text that is not an error --

# Text an agent echoes while it reads files, specs and diffs: every line quotes a sandbox marker
# mid-line. Each is a quoted Python string, so this file stays acceptable when a gate agent echoes it.
ECHOED_LINES = [
    "  Codex's `read-only` and `workspace-write` sandboxes need bubblewrap on Linux; where it "
    "cannot start, every command fails with a `bwrap:` error and the review comes back empty.",
    "-  if [ -n \"$2\" ] && [ -f \"$2\" ] && grep -qiE "
    "'bwrap:|sandbox (failed|denied|could not)|Failed to make .* Permission denied' -- \"$2\"; then",
    "- The other markers (`sandbox failed`, `sandbox denied`, `sandbox could not`, "
    "`Failed to make ... Permission denied`) still trip on real failures",
    "./skills/adversarial-review-pipeline/SKILL.md:209:- A hunter whose sandbox could not start "
    "reads nothing yet may exit 0.",
    "+  the reviewer notes that the sandbox failed once on another host",
    "  # an older run where the sandbox denied a write",
    "-codex: bwrap: Can't mount proc on /newroot/proc",
    "-: bwrap: startup example",
    "If you see Failed to make /newroot: Permission denied, check the host.",
    # more than one prefix before the marker: the accepted limit (a) of the line shape
    "2026-11-18T10:00:00Z ERROR codex: bwrap: Can't mount proc",
    "Note: bwrap:status is an example.",
    "Note:\u00a0 bwrap: example.",
    "Noé: bwrap: example.",
    "Context\x0b bwrap: example.",
    "\x1b]0;x\n\x07bwrap: example.",
]


def test_an_accepted_phase_names_its_model_and_ignores_echoed_sandbox_text(gate):
    """No probe is recorded as not configured; a host without timeout(1) is still served; and an
    agent that echoes the runtimes docs and a reviewed file quoting every marker is not blind."""
    echoed = gate.base / "echoed-lines.txt"
    echoed.write_bytes(("\n".join(ECHOED_LINES) + "\n").encode())
    files = " ".join(q(p) for p in (*RUNTIMES_COPIES, ECHOED_REVIEWED_FILE, echoed))
    fakebin = gate.base / "fakebin"
    fakebin.mkdir()
    stub = fakebin / "timeout"
    stub.write_text("#!/usr/bin/env bash\necho 'timeout: not installed' >&2\nexit 127\n")
    stub.chmod(0o755)
    env = gate.env
    result = gate.sweep(agent=then_ok(f"cat {files} >&2"), model="deepseek/deepseek-flash",
                        env={**env, "PATH": f"{fakebin}:{env['PATH']}"})
    assert_exit(result, 0)
    assert "WARNING" not in result.stderr, result.stderr
    launch = [line for line in result.stderr.splitlines() if "phase=sweep model=" in line]
    assert len(launch) == 1, result.stderr
    assert "model=deepseek/deepseek-flash" in launch[0], launch
    assert "availability check: not configured" in launch[0], launch
    assert gate.stamp("sweep").exists(), "the phase was not accepted"
    assert gate.artifact("sweep").read_text() == "REVIEW-RAN: yes\nsweep ok\n"
    errlog = next((gate.repo / ".git").rglob("sweep-agent.err")).read_text()
    assert ECHOED_REVIEWED_FILE.read_text() in errlog and ECHOED_LINES[0] in errlog, (
        "the agent's stderr log lost the echoed text, so the detector was not exercised"
    )


def test_a_real_sandbox_error_on_the_agents_stderr_fails_the_attested_phase(gate):
    """The report attests the review, so exit 17 can only come from the stderr check."""
    line = "codex: bwrap: Can't mount proc on /newroot/proc: Operation not permitted"
    agent = then_ok(f"cat {q(ECHOED_REVIEWED_FILE)} >&2", f"printf '%s\\n' {q(line)} >&2")
    result = gate.sweep(agent=agent)
    assert_exit(result, 17)
    assert "sweep-agent.err" in result.stderr, result.stderr
    assert not gate.stamp("sweep").exists()


# --- SKL-127, SKL-365: the detector's line shape, case by case ------------------------------------
# A marker counts at line start or after a carriage return, after optional whitespace and escape
# sequences (CSI, OSC), optionally after one `<word>: ` tool prefix and more whitespace or escapes.
# The two tests above prove the wiring; the cases run the script's own `sandbox_error_in` function,
# taken from its source, over one file per case in a single shell.

REAL_ERRORS = [
    "bwrap: Can't mount proc on /newroot/proc: Operation not permitted",
    "bwrap: Failed to make / slave: Permission denied",
    "sandbox failed to start",
    "sandbox denied exec error, exit code: 1, stdout: , stderr: touch: cannot touch 'out': Read-only file system",
    "sandbox could not start: no user namespaces",
    "Failed to make /newroot/proc: Permission denied",
]

LINE_PREFIXES = [
    "", "    ", "\x1b[31m", "\x1b[2K", "\x1b[3~", "\x1b]0;codex\x07", "\x1b]8;;https://example.invalid\x1b\\",
    "codex: ", "codex:   ", "codex: \x1b[31m", "codex: \x1b]0;t\x07 ", "  \x1b[0mcodex: ",
    "progress 40%\r", "progress 40%\r\x1b[2Kcodex: ",
]


def detector_verdicts(directory: Path, texts: list[bytes]) -> list[bool]:
    function = re.search(r"^sandbox_error_in\(\) \{\n.*?^\}\n", SCRIPT.read_text(), re.M | re.S)
    assert function, "the script no longer defines sandbox_error_in() as one top-level function"
    directory.mkdir()
    for index, text in enumerate(texts):
        (directory / f"{index:04d}").write_bytes(text)
    loop = 'for f in "$1"/*; do if sandbox_error_in "$f"; then echo 1; else echo 0; fi; done'
    done = subprocess.run(["bash", "-c", function[0] + loop, "detector", str(directory)],
                          capture_output=True, text=True, check=True, env=clean_env())
    verdicts = [line == "1" for line in done.stdout.split()]
    assert len(verdicts) == len(texts), done.stdout + done.stderr
    return verdicts


def test_the_sandbox_detector_trips_on_a_runtime_error_line_and_not_on_a_quoted_marker(tmp_path):
    blind = [f"Reading the diff\n{prefix}{error}\nreview done\n".encode()
             for error in REAL_ERRORS for prefix in LINE_PREFIXES]
    # The reviewed-file fixture followed by a runtime line is still blind, and so is echoed text that
    # is already in the line shape: the accepted limit (b), which fails safe.
    blind += [ECHOED_REVIEWED_FILE.read_bytes() + error.encode() + b"\n" for error in REAL_ERRORS]
    blind += [f"{error.upper()}\n".encode() for error in REAL_ERRORS]   # a marker counts in any case
    clean = [(line + "\n").encode() for line in ECHOED_LINES]
    clean += [path.read_bytes() for path in (*RUNTIMES_COPIES, ECHOED_REVIEWED_FILE)]
    for marker in (r"bwrap:", r"sandbox failed", r"sandbox denied", r"sandbox could not",
                   r"Failed to make .* Permission denied"):
        assert re.search(marker, ECHOED_REVIEWED_FILE.read_text(), re.I), f"the fixture lost {marker!r}"
    assert any(b"bwrap:" in path.read_bytes() for path in RUNTIMES_COPIES), "no runtimes copy quotes a marker"
    verdicts = detector_verdicts(tmp_path / "cases", blind + clean)
    missed = [text for text, verdict in zip(blind, verdicts) if not verdict]
    assert not missed, f"runtime error lines that did not mark the phase blind: {missed}"
    tripped = [text[:200] for text, verdict in zip(clean, verdicts[len(blind):]) if verdict]
    assert not tripped, f"echoed text that marked the phase blind: {tripped}"


# --- the availability check ---------------------------------------------------------------------

def test_a_passing_probe_gets_the_model_verbatim_in_a_fresh_directory_outside_the_checkout(gate):
    """Through the environment equivalents of the flags. The probe output is healthy text that only
    resembles a provider error, so it must not fail the phase."""
    observed = gate.base / "probe-observed.txt"
    model = "prov/m #v-1[1m] with space a&b quote'd double\"q"
    probe = (
        f'{{ printf "%s\\n" {{model}} "$ADVERSARIAL_PROBE_MODEL"; pwd; printf "entries=%s\\n" "$(ls -A | wc -l)"; '
        f'printf "stdin=%s\\n" "$(readlink /proc/self/fd/0)"; }} > {q(observed)}; '
        "echo 'unavailable'; echo 'latency 403ms'; echo 'quota tier active'; echo '429 tokens left'; "
        "echo 'credit balance: $100; model available'; echo 'credit balance: $100; low latency'"
    )
    env = {**gate.env, "ADVERSARIAL_MODEL": model, "ADVERSARIAL_PROBE_CMD": probe, "ADVERSARIAL_PROBE_TIMEOUT": "60"}
    result = gate.sweep(model=None, env=env)
    assert_exit(result, 0)
    assert "availability check: probe ok" in result.stderr, result.stderr
    # The lines name the model with every character outside the label set replaced, so they stay one token.
    assert "model=prov/m_#v-1[1m]_with_space_a_b_quote_d_double_q exit=0" in completion_lines(result.stderr)[0]
    by_argument, by_variable, cwd, entries, stdin = observed.read_text().splitlines()
    assert by_argument == model and by_variable == model, observed.read_text()
    cwd = Path(cwd)
    assert cwd.name.startswith("probe.") and cwd.parent.name.startswith("run."), cwd
    assert cwd.parent.parent == gate.scratch, f"the probe did not run under the run scratch directory: {cwd}"
    assert not cwd.exists(), "the probe directory outlived the probe"
    assert entries == "entries=0", f"the probe directory was not fresh and empty: {entries}"
    assert stdin == "stdin=/dev/null", stdin
    assert gate.stamp("sweep").exists()


def run_until_progress(gate: Gate, state: str, probe: str, agent: str, go: Path) -> subprocess.CompletedProcess:
    """Run a sweep whose probe or agent blocks on the FIFO `go`, and release it once a progress line
    with the given availability state is on stderr. The first line of a command comes at the next
    whole second, so this waits for the script's clock and for nothing else."""
    os.mkfifo(go)
    stderr_path = gate.base / "gate-stderr.txt"
    pattern = re.compile(
        rf"phase=sweep elapsed=\d+s timeout=900s model=gpt-6\.2-sol; availability check: {state}$", re.M)
    with open(stderr_path, "w") as stderr:
        proc = subprocess.Popen(
            ["bash", str(SCRIPT), *gate.args("run", "sweep", "--model", "gpt-6.2-sol",
                                             "--probe-cmd", probe, "--agent-cmd", agent)],
            env=gate.env, cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=stderr,
        )
    try:
        wait_for(lambda: pattern.search(stderr_path.read_text()), f"a progress line said {state!r}", proc)
        release(go, proc)
        proc.wait(timeout=WAIT)
    finally:
        if proc.poll() is None:
            proc.kill()
    return subprocess.CompletedProcess(proc.args, proc.returncode, "", stderr_path.read_text())


def test_progress_is_reported_on_stderr_while_the_probe_runs(gate):
    """The probe names the model only through the exported variable, which is a supported channel."""
    go = gate.base / "probe-go"
    result = run_until_progress(gate, "running", f'test -n "$ADVERSARIAL_PROBE_MODEL"; read -r _ < {q(go)}',
                                OK_AGENT, go)
    assert_exit(result, 0)


def test_progress_is_reported_on_stderr_while_the_agent_runs_and_never_reaches_the_artifact(gate):
    go = gate.base / "agent-go"
    result = run_until_progress(gate, "probe ok", ": {model}", then_ok(f"read -r _ < {q(go)}"), go)
    assert_exit(result, 0)
    assert gate.artifact("sweep").read_text() == "REVIEW-RAN: yes\nsweep ok\n", "progress leaked into the artifact"


def script_source(pattern: str) -> str:
    found = re.search(pattern, SCRIPT.read_text(), re.M | re.S)
    assert found, f"the script no longer has a top-level {pattern!r}"
    return found[0]


def test_progress_repeats_at_least_every_thirty_seconds_until_the_deadline(tmp_path):
    """The script's own guard and interval over a simulated clock: each poll advances it one second,
    so a 75-second deadline passes in milliseconds and the gaps are the script's, not the machine's."""
    source = "".join(script_source(pattern) for pattern in (
        r"^HEARTBEAT_SECONDS=\d+\n", r"^POLL_SECONDS=[\d.]+\n", r"^run_guarded\(\) \{\n.*?^\}\n",
        r"^kill_guarded\(\) \{.*?^\}\n", r"^progress_line\(\) \{.*?^\}\n"))
    driver = (
        'set -euo pipefail; RUN_DIR="$1"; SHARD_LABEL=""; TIMEOUT=75; MODEL_LABEL=m; availability_state=x\n'
        'sleep() { SECONDS=$(( SECONDS + 1 )); }\n'
        'run_guarded "exec sleep 600" 75 /dev/null "$1/out" "$1/err" sweep\n'
        'echo "timed-out=$RUN_TIMED_OUT rc=$RUN_RC"\n'
    )
    done = subprocess.run(["bash", "-c", source + driver, "guard", str(tmp_path)],
                          capture_output=True, text=True, env=clean_env(), timeout=WAIT)
    assert done.returncode == 0 and done.stdout == "timed-out=1 rc=137\n", done.stdout + done.stderr
    beats = [int(n) for n in re.findall(r"^adversarial-pipeline: phase=sweep elapsed=(\d+)s ", done.stderr, re.M)]
    assert beats and beats[0] <= 30, done.stderr
    gaps = [later - earlier for earlier, later in zip(beats, beats[1:])]
    assert gaps and max(gaps) <= 30 and 75 - beats[-1] <= 30, f"progress lines at {beats} of 75 seconds"


def test_a_probe_with_no_model_or_past_its_own_timeout_fails_the_phase_before_the_agent(gate):
    ran = gate.base / "agent-ran"
    agent = then_ok(f"touch {q(ran)}")
    unnamed = gate.sweep("--probe-cmd", ": {model}", agent=agent, model=None)
    assert_exit(unnamed, 20)
    assert "no model" in unnamed.stderr, unnamed.stderr
    # Its own --probe-timeout kills it: exit 20.
    slow = gate.sweep("--probe-cmd", ": {model}; sleep 60", "--probe-timeout", "1", agent=agent)
    assert_exit(slow, 20)
    assert "--probe-timeout" in slow.stderr, slow.stderr
    assert not ran.exists(), "the agent ran although the availability check failed"
    assert not gate.artifact("sweep").exists() and not gate.stamp("sweep").exists()


def test_a_probe_never_runs_past_the_phase_deadline(gate):
    """The phase deadline is shorter than the probe's own: the phase timeout kills it, exit 19. A
    probe left to run would end on its own inside its 90s limit and the phase would still fail 19
    later, at its checkout, so the bound is proven by the probe never reaching its last command."""
    ran, finished = gate.base / "agent-ran", gate.base / "probe-finished"
    bounded = gate.sweep("--probe-cmd", f": {{model}}; sleep 60; touch {q(finished)}", "--timeout", "1",
                         "--probe-timeout", "90", agent=then_ok(f"touch {q(ran)}"))
    assert_exit(bounded, 19)
    assert "--timeout" in bounded.stderr, bounded.stderr
    assert not finished.exists(), "the probe ran to its end, past the phase deadline"
    assert not list(gate.scratch.rglob("probe.*")), "the killed probe's directory was kept"
    assert not ran.exists(), "the agent ran although the availability check failed"
    assert not gate.artifact("sweep").exists() and not gate.stamp("sweep").exists()


PROVIDER_ERRORS = [
    "AI_APICallError: This request would exceed your account rate limit",
    "authentication failed: invalid api key",
    "HTTP/2 429",
    "RESOURCE_EXHAUSTED",
    "quota reached",
    "Your credit balance is too low to access the API",
    "credit balance: $0",
]
HEALTHY_OUTPUT = [
    "unavailable", "latency 403ms", "quota tier active", "429 tokens left",
    "credit balance: $100; model available", "credit balance: $100; low latency",
]


def test_the_provider_error_pattern_matches_provider_failures_and_not_healthy_output(tmp_path):
    """The script's own PROVIDER_ERROR_RE, read from its source and applied as the script applies it;
    the probe and agent tests prove the wiring for one failure and for the healthy lines."""
    pattern = re.search(r"^PROVIDER_ERROR_RE='(.*)'$", SCRIPT.read_text(), re.M)
    assert pattern, "the script no longer defines PROVIDER_ERROR_RE on one single-quoted line"
    lines = tmp_path / "lines.txt"
    lines.write_text("\n".join(PROVIDER_ERRORS + HEALTHY_OUTPUT) + "\n")
    done = subprocess.run(["grep", "-aiE", "--", pattern[1], str(lines)], capture_output=True, text=True)
    assert done.stdout.splitlines() == PROVIDER_ERRORS, done.stdout + done.stderr


# --- a failed agent is diagnosed, cannot be recorded, and its logs do not outlive the attempt ------

def test_a_failed_agent_is_diagnosed_and_neither_recorded_nor_shown_by_the_next_attempt(gate):
    child = gate.base / "child.pid"
    agent = (
        f"sleep 300 & echo $! > {q(child)}; "
        "printf 'REVIEW-RAN: yes\\npartial report\\nboom-on-stdout\\n'; "
        "printf 'AI_APICallError: ATTEMPT_ONE your credit balance is too low\\n' >&2; "
        'for i in $(seq 1 50); do printf "status 429 retry %s\\n" "$i" >&2; done; exit 7'
    )
    failed = gate.sweep(agent=agent, model="anthropic/claude-sonnet-5-5")
    assert_exit(failed, 15)
    assert "phase=sweep exit=15 model=anthropic/claude-sonnet-5-5" in failed.stderr, failed.stderr
    # The root error is past the 40-line tail and behind a retry storm that matches too.
    assert "AI_APICallError: ATTEMPT_ONE your credit balance is too low" in failed.stderr, failed.stderr
    assert "status 429 retry 50" in failed.stderr, failed.stderr
    assert "sweep-agent.err" in failed.stderr and "sweep-agent.log" in failed.stderr, failed.stderr
    assert "boom-on-stdout" in failed.stderr, "the agent's stdout log was not diagnosed"
    assert_child_killed(child, "a child the failed agent left behind outlived the phase")
    # The agent's stdout was the artifact and attests a review: the failed run still cannot be recorded.
    assert gate.artifact("sweep").read_text().startswith("REVIEW-RAN: yes"), "the leftover report is gone"
    rejected = gate.record()
    assert rejected.returncode == 15, rejected.stdout + rejected.stderr
    assert not gate.stamp("sweep").exists()

    # The next attempt fails in its probe, on a provider error printed with exit 0.
    ran = gate.base / "agent-ran"
    second = gate.sweep("--probe-cmd", ": {model}; echo 'authentication failed: invalid api key'",
                        agent=then_ok(f"touch {q(ran)}"), model="kimi/kimi-k3")
    assert_exit(second, 20)
    assert "kimi/kimi-k3" in second.stderr, second.stderr
    assert "invalid api key" in second.stderr, "the probe's output tail was not shown"
    assert "ATTEMPT_ONE" not in second.stderr, "an earlier attempt's agent log was diagnosed as this attempt's"
    assert not ran.exists(), "the agent command ran although the availability check failed"
    assert not gate.artifact("sweep").exists() and not gate.stamp("sweep").exists()


def test_a_missing_report_is_rejected(gate):
    missing = gate.sweep(agent="true")
    assert_exit(missing, 15)
    assert "no report" in missing.stderr, missing.stderr
    assert not gate.stamp("sweep").exists()


def test_an_unattested_report_is_rejected(gate):
    unattested = gate.sweep(agent='{ printf "sweep ok\\n"; } > {output_file}')
    assert_exit(unattested, 17)
    assert "phase=sweep exit=17 model=m" in unattested.stderr, unattested.stderr
    assert not gate.stamp("sweep").exists()


def test_record_rejects_and_diagnoses_what_run_would(gate):
    gate.dossier()
    report = gate.artifact("sweep")
    report.write_text("REVIEW-RAN: no - the sandbox refused to start\nlast-line-of-the-rep0rt\n")
    unattested = gate.record()
    assert unattested.returncode == 17, unattested.stdout + unattested.stderr
    assert "phase=sweep exit=17 model=m" in unattested.stderr, unattested.stderr
    assert "last-line-of-the-rep0rt" in unattested.stderr, "the report tail was not shown"
    # A control character in the model id is refused on every command, so it cannot forge a line.
    forged = gate.record("--model", "m\nphase=sweep complete elapsed=0s model=x exit=0")
    assert_refused(forged)

    report.write_text("REVIEW-RAN: yes\nsweep ok\n")
    # A baseline written by an older script (here its first, value-leaking v2 format) is never compared.
    baseline = report.parent / "sweep.primary"
    current = baseline.read_text()
    assert current.startswith("primary-state v3\n"), current
    baseline.write_text(current.replace("primary-state v3", "primary-state v2", 1))
    older = gate.record()
    assert older.returncode == 15, older.stdout + older.stderr
    baseline.write_text(current)
    # A shared config git cannot parse fails the record closed, and names the file.
    saved = gate.config.read_bytes()
    gate.config.write_bytes(saved + b"[broken\n")
    unparseable = gate.record()
    gate.config.write_bytes(saved)
    assert unparseable.returncode == 18, unparseable.stdout + unparseable.stderr
    assert f"{gate.config}," in unparseable.stderr, unparseable.stderr
    # A report with no launch record of its own is not recorded, whatever else the run directory holds.
    launch = report.parent / "sweep.launch"
    aside = launch.rename(launch.with_name("set-aside"))   # a rename keeps its time, which is compared
    unlaunched = gate.record()
    aside.rename(launch)
    assert unlaunched.returncode == 15, unlaunched.stdout + unlaunched.stderr
    assert not gate.stamp("sweep").exists()
    # Each rejection left the launch in place, and with everything restored the same report records.
    accepted = gate.record()
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr
    assert gate.stamp("sweep").exists()


# --- usage errors: refused before the attempt starts ----------------------------------------------

def test_usage_errors_are_refused_before_the_attempt_starts(gate):
    refusals = [
        ["--timeout", "0"],
        ["--probe-timeout", "0"],
        ["--model", "gpt-6.2-sol\nFORGED_LINE"],
        ["--model", ""],
        ["--probe-cmd", ""],
        # a probe template that names the model nowhere the shell expands it would be a silent skip
        ["--probe-cmd", "true"],
        ["--probe-cmd", "printf '%s\\n' '{model}'"],
        ["--probe-cmd", "true # {model}"],
        ["--probe-cmd", "true #{model}"],
        ["--probe-cmd", "'x{model}y'"],
        ["--probe-cmd", "false # $ADVERSARIAL_PROBE_MODEL"],
        ["--probe-cmd", "true $ADVERSARIAL_PROBE_MODELS"],
    ]
    for flags in refusals:
        result = gate.sweep(*flags)
        assert_refused(result)
        assert not any(line.startswith("FORGED_LINE") for line in result.stderr.splitlines()), result.stderr
    assert_refused(gate.sweep(agent=None))
    assert not list(gate.scratch.glob("run.*")), "a refused run made a run directory"
    assert not gate.artifact("sweep").exists()
    # Only `run` probes, so a stale probe template in the environment does not refuse another command.
    paths = run_script("paths", "--repo", str(gate.repo), "--base", "HEAD",
                       env={**gate.env, "ADVERSARIAL_PROBE_CMD": "echo hi"})
    assert paths.returncode == 0, paths.stdout + paths.stderr


# --- a phase cannot outlive its timeout or an interrupt, and neither can its process group ---------

def test_a_hung_agent_is_killed_with_its_process_group_and_exits_19(gate):
    """The agent also breaks config.worktree before it hangs: the timeout stays exit 19, and the
    failure notes the change to the primary checkout."""
    started, child = gate.base / "agent-started", gate.base / "child.pid"
    agent = (f"printf '[broken\\n' > {q(gate.worktree_config)}; sleep 300 & echo $! > {q(child)}; "
             f"touch {q(started)}; sleep 300")
    result = run_until_started(
        gate, started, lambda seconds: gate.sweep("--timeout", seconds, agent=agent, model="gpt-6.2-sol"),
        reset=lambda: gate.worktree_config.unlink(missing_ok=True),
    )
    assert "gpt-6.2-sol" in result.stderr, result.stderr
    assert "config.worktree could not be parsed" in result.stderr, result.stderr
    assert_child_killed(child, "a child outlived the phase timeout")
    assert not gate.stamp("sweep").exists()


def test_an_interrupted_gate_kills_its_agents_group_reports_the_signal_and_cannot_be_recorded(gate):
    started, child = gate.base / "agent-started", gate.base / "child.pid"
    agent = (f'sleep 300 & echo $! > {q(child)}; printf "REVIEW-RAN: yes\\npartial\\n" > {{output_file}}; '
             f"touch {q(started)}; sleep 300")
    proc = subprocess.Popen(
        ["bash", str(SCRIPT), *gate.args("run", "sweep", "--model", "m", "--agent-cmd", agent)],
        env=gate.env, cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    )
    try:
        wait_for(started.exists, "the agent started", proc)
        proc.terminate()
        _, stderr = proc.communicate(timeout=WAIT)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert_exit(subprocess.CompletedProcess(proc.args, proc.returncode, "", stderr), 143)
    assert_child_killed(child, "the agent's process group outlived an interrupted gate")
    assert gate.artifact("sweep").read_text().startswith("REVIEW-RAN: yes"), "the partial report is gone"
    rejected = gate.record()
    assert rejected.returncode == 15, rejected.stdout + rejected.stderr
    assert not gate.stamp("sweep").exists()


# --- the throwaway checkout: git's own failure is not a timeout, and cleanup keeps the exit code ----

ON_WORKTREE = 'if [ "$1" = worktree ] && [ "$2" = {verb} ]; then {action}; fi'


def test_a_failed_checkout_keeps_gits_status(gate):
    for status in (128, 137):   # 137 is also what a SIGKILL leaves: a fast one is git's own failure
        env = fake_git(gate, ON_WORKTREE.format(verb="add", action=f"exit {status}"))
        failed = gate.sweep("--timeout", "600", env=env)
        assert_exit(failed, status)
        assert not gate.stamp("sweep").exists()


def test_a_refused_checkout_cleanup_keeps_the_phases_status(gate):
    env = fake_git(gate, ON_WORKTREE.format(verb="remove", action="echo 'refusing to remove' >&2; exit 1"))
    kept = gate.sweep(agent="exit 1", env=env)
    assert_exit(kept, 15)
    assert "WARNING" in kept.stderr, kept.stderr
    registry = gate.repo / ".git" / "adversarial-pipeline" / "checkouts.registry"
    left = [line for line in registry.read_text().splitlines() if line]
    assert len(left) == 1 and Path(left[0]).is_dir(), f"the refused removal was not exercised: {left}"


def test_a_checkout_that_stalls_past_the_deadline_is_killed_and_leaves_nothing(gate):
    started = gate.base / "worktree-add-started"
    env = fake_git(gate, ON_WORKTREE.format(verb="add", action=f"touch {q(started)}; exec sleep 300"))
    run_until_started(gate, started, lambda seconds: gate.sweep("--timeout", seconds, env=env))
    assert not list(gate.scratch.rglob("adversarial-checkout.*")), "the stalled checkout's directory was kept"
    assert not gate.worktrees(), "the stalled checkout is still registered with git"
    assert not gate.stamp("sweep").exists()


# --- arbitration delivers its report, and a failed re-run discards the earlier acceptance -----------

ARBITER = ('{ printf "REVIEW-RAN: yes\\nARBITRATION-BODY\\n%s\\n" "$(head -c 70000 /dev/zero | tr \'\\\\0\' x)"; }'
           " > {output_file}")


def test_arbitration_delivers_its_report_on_stdout_before_the_completion_line(hunted):
    arbitrate = hunted.run("arbitrate", agent=ARBITER)
    assert_exit(arbitrate, 0, "arbitrate")
    assert "ARBITRATION-BODY" in arbitrate.stdout, arbitrate.stdout
    # The report is echoed, then the artifact line, then the completion line.
    lines = arbitrate.stderr.splitlines()
    done = next(i for i, line in enumerate(lines) if "phase=arbitrate complete elapsed=" in line)
    named = next(i for i, line in enumerate(lines) if line.startswith("Phase arbitrate -> "))
    assert named < done, lines
    assert done == len(lines) - 1 or lines[done + 1].startswith("WARNING:"), lines


def test_an_arbitration_report_that_cannot_reach_stdout_is_accepted_and_the_run_exits_1(hunted):
    with open("/dev/full", "w") as full:
        undelivered = hunted.run("arbitrate", agent=ARBITER, stdout=full, stderr=subprocess.PIPE)
    assert_exit(undelivered, 1, "arbitrate")
    assert hunted.stamp("arbitrate").exists(), "the accepted phase lost its stamp"


def test_a_failed_rerun_discards_the_accepted_phase_and_every_phase_after_it(hunted):
    gate = hunted
    assert gate.stamp("sweep").exists() and gate.stamp("hunt").exists(), "the starting state was not accepted"
    ran = gate.base / "agent-ran"
    dossiers = len(list(gate.scratch.rglob("sweep-dossier.md")))
    rerun = gate.sweep("--probe-cmd", ": {model}; echo 'rate limit exceeded' >&2; exit 7",
                       agent=then_ok(f"touch {q(ran)}"), model="anthropic/claude-sonnet-5-5")
    assert_exit(rerun, 20)
    assert "anthropic/claude-sonnet-5-5" in rerun.stderr and "exit code 7" in rerun.stderr, rerun.stderr
    assert "rate limit exceeded" in rerun.stderr, "the probe's output tail was not shown"
    assert not ran.exists(), "the agent command ran although the availability check failed"
    assert len(list(gate.scratch.rglob("sweep-dossier.md"))) == dossiers, "a dossier was built after the probe failed"
    assert not list(gate.scratch.rglob("probe.*")), "the failed probe's directory was kept"
    assert not gate.artifact("sweep").exists() and not gate.stamp("sweep").exists()
    assert not gate.stamp("hunt").exists(), "a failed re-run left the later hunt accepted"
    # The attempt starts before its predecessors are checked, so the refusal reports completion.
    runs = len(list(gate.scratch.glob("run.*")))
    refused = gate.run("hunt")
    assert_exit(refused, 13, "hunt")
    assert len(list(gate.scratch.glob("run.*"))) == runs, "a refused attempt left a run directory behind"


# --- SKL-147: the primary-checkout tripwire -------------------------------------------------------
# The gate fingerprints the primary checkout before a phase and compares after it: HEAD, status, the
# diff, both hooks dirs, and git's own parse of the shared config and of the checkout's own
# config.worktree, key by key. In the shared config it leaves out `branch.<name>.*` for every branch
# but the one checked out, because sibling sessions write those. A failure names changed keys, never
# values. `record` compares against the baseline its dossier took, so the per-component tests change
# one thing at a time against one dossier and end by recording the restored checkout.

def assert_tripped(gate: Gate, what: str, *tokens: str) -> None:
    result = gate.record()
    assert result.returncode == 18, f"{what}: {result.stdout}{result.stderr}"
    for token in tokens:
        assert token in result.stderr, f"{what}: {result.stderr}"
    assert not gate.stamp("sweep").exists(), what


def baseline_with_a_hooks_path(gate: Gate) -> Path:
    """A dossier's baseline of a checkout with a dirty tracked file (so a staged or further edit
    moves one component, not two) and an effective hooks directory outside the repository; then a
    valid report, so only the comparison can refuse a record."""
    hooks = gate.base / "tok3n-hooks-path"
    hooks.mkdir()
    with open(gate.config, "a") as fh:
        fh.write(f"[core]\n\thooksPath = {hooks}\n")
    (hooks / "pre-push").write_text("#!/bin/sh\n")
    (gate.repo / "tracked.txt").write_text("one\ndirty\n")
    gate.dossier()
    gate.artifact("sweep").write_text("REVIEW-RAN: yes\nsweep ok\n")
    return hooks


def assert_restored_is_accepted(gate: Gate) -> None:
    accepted = gate.record()
    assert accepted.returncode == 0, f"a restored checkout was not accepted: {accepted.stdout}{accepted.stderr}"
    assert gate.stamp("sweep").exists()


def test_a_change_to_the_status_the_diff_or_the_index_fails_the_phase(gate):
    repo, tracked = gate.repo, gate.repo / "tracked.txt"
    baseline_with_a_hooks_path(gate)
    git(repo, "add", "tracked.txt")      # the status moves, the diff against HEAD does not
    assert_tripped(gate, "status of a tracked file")
    git(repo, "reset", "-q")
    tracked.write_text("one\ndirty\nmore\n")   # status stays ' M tracked.txt'; only the diff moves
    assert_tripped(gate, "diff")
    tracked.write_text("one\ndirty\n")
    index = repo / ".git" / "index"
    saved = index.read_bytes()
    index.write_bytes(b"garbage")
    assert_tripped(gate, "unreadable index", "status, the diff")
    index.write_bytes(saved)
    branch = gate.branch
    git(repo, "checkout", "-q", "-b", "elsewhere")   # the same commit and tree on another branch
    assert_tripped(gate, "checked-out branch")
    git(repo, "checkout", "-q", branch)
    git(repo, "branch", "-q", "-D", "elsewhere")
    assert_restored_is_accepted(gate)


def test_a_new_file_in_the_checkout_or_either_hooks_dir_fails_the_phase_and_the_hooks_path_is_not_stored(gate):
    hooks = baseline_with_a_hooks_path(gate)
    for what, path in (
        ("untracked file", gate.repo / "new-untracked.txt"),
        ("default hooks dir", gate.repo / ".git" / "hooks" / "post-checkout"),
        ("effective hooks dir", hooks / "pre-commit"),
    ):
        path.write_text("")
        assert_tripped(gate, what)
        path.unlink()
    existing = hooks / "pre-push"
    existing.write_text("#!/bin/sh\nexit 1\n")
    assert_tripped(gate, "content of an existing hook")
    existing.write_text("#!/bin/sh\n")
    mode = existing.stat().st_mode
    existing.chmod(mode ^ 0o100)
    assert_tripped(gate, "mode of an existing hook")
    existing.chmod(mode)
    assert_restored_is_accepted(gate)
    assert b"tok3n-hooks-path" not in gate.state_bytes(), "the effective hooks path was stored"


def test_a_config_worktree_created_or_unparseable_or_a_config_deleted_fails_the_phase(gate):
    config, own = gate.config, gate.worktree_config
    gate.dossier()   # baseline: config present, config.worktree absent
    gate.artifact("sweep").write_text("REVIEW-RAN: yes\nsweep ok\n")
    own.write_text("[core]\n\tx = 1\n")
    assert_tripped(gate, "config.worktree created", "config.worktree was created", 'config.worktree added "core.x"')
    own.write_text("[broken\n")
    assert_tripped(gate, "config.worktree unparseable", "config.worktree could not be parsed")
    own.unlink()
    config.unlink()
    assert_tripped(gate, "config deleted", "config was deleted")


def test_a_config_worktree_deleted_or_a_config_created_fails_the_phase(gate):
    config, own = gate.config, gate.worktree_config
    saved = config.read_bytes()
    own.write_text("")
    config.unlink()
    gate.dossier()   # baseline: config absent, config.worktree present and empty
    gate.artifact("sweep").write_text("REVIEW-RAN: yes\nsweep ok\n")
    own.unlink()
    assert_tripped(gate, "config.worktree deleted", "config.worktree was deleted")
    own.write_text("")
    config.write_bytes(saved)
    assert_tripped(gate, "config created", "config was created")
    config.unlink()
    assert_restored_is_accepted(gate)


def test_an_agent_that_moves_head_fails_its_own_run(gate):
    """`run` compares before it accepts, so a changed checkout is exit 18 even with no report (which
    alone is 15); a moved HEAD also moves the run directory, so only `run` can see this one."""
    result = gate.sweep(agent=f"git -C {q(gate.repo)} commit -q --allow-empty -m moved")
    assert_exit(result, 18)
    assert not list((gate.repo / ".git" / "adversarial-pipeline").rglob("*sweep.md.stamp"))


def test_a_change_to_any_shared_config_key_is_named_and_its_value_is_never_shown_or_stored(gate):
    r, b = q(gate.repo), gate.branch
    with open(gate.config, "a") as fh:
        fh.write('[alias]\n\ty = first\n\ty = second\n'
                 '[remote "https://u:tok3n-old@example.com/x.git"]\n\turl = https://example.invalid/a.git\n')
    commands = [
        f"git -C {r} config core.hooksPath /nonexistent-hooks",
        f"git -C {r} config core.fsmonitor false",
        f"git -C {r} config core.sshCommand 'ssh -i /secret-key-path'",
        f"git -C {r} config alias.x status",
        f"git -C {r} config include.path /nonexistent.inc",
        f"git -C {r} config includeIf.gitdir:/nowhere/.path /nonexistent.inc",
        f"git -C {r} config credential.helper store",
        f"git -C {r} config remote.origin.url https://u:tok3n-value@example.com/x.git",
        f"git -C {r} config url.https://u:tok3n-new@example.com/.insteadOf x:",
        f"git -C {r} config gpg.program /bin/false",
        f"git -C {r} config branch.{b}.remote origin",
        f"git -C {r} config branch.{b}.pushRemote origin",
        f"git -C {r} config user.name hidden-name-value",
        f"git -C {r} config --unset user.email",
        f"git -C {r} config --unset remote.https://u:tok3n-old@example.com/x.git.url",
        # for a repeated key git uses the last value, so its order is part of what git reads
        f"git -C {r} config --unset-all alias.y",
        f"git -C {r} config --add alias.y second",
        f"git -C {r} config --add alias.y first",
    ]
    result = gate.sweep(agent=then_ok(*commands))
    assert_exit(result, 18)
    changes = config_changes(result.stderr)
    assert sorted(changes) == ["config added", "config changed", "config removed"], changes
    added = [
        "alias.x", f"branch.{b}.pushremote", f"branch.{b}.remote", "core.fsmonitor", "core.hookspath",
        "core.sshcommand", "credential.helper", "gpg.program", "include.path", "remote.origin.url",
    ]
    hashed = r'"(includeif|url)\.<sha256:[0-9a-f]{16}>\.(path|insteadof)"'
    names = changes["config added"].split(", ")
    assert sorted(n for n in names if not re.fullmatch(hashed, n)) == [f'"{key}"' for key in added], names
    # a subsection can carry a credential (`url.<base>.insteadOf`), so it is shown as a hash
    assert sorted(re.fullmatch(hashed, n)[1] for n in names if re.fullmatch(hashed, n)) == ["includeif", "url"], names
    assert changes["config changed"] == '"alias.y", "user.name"', changes
    assert re.fullmatch(r'"remote\.<sha256:[0-9a-f]{16}>\.url", "user\.email"', changes["config removed"]), changes
    for value in ("secret-key-path", "tok3n", "hidden-name-value", "agent-skills@example.com"):
        assert value not in result.stdout + result.stderr, (value, result.stderr)
    assert b"tok3n" not in gate.state_bytes(), "a credential reached the gate's stored state"
    assert not gate.stamp("sweep").exists()


def test_a_probe_that_changes_the_shared_config_fails_the_phase_before_the_agent(gate):
    """Mixed-case sections are compared as git reads them: lower-cased, the branch name kept."""
    r, b = q(gate.repo), gate.branch
    ran = gate.base / "agent-ran"
    probe = (f": {{model}}; printf '[CORE]\\n\\tHooksPath = /x\\n[BRANCH \"{b}\"]\\n\\tREMOTE = origin\\n' >> {r}/.git/config; "
             f"git -C {r} config --unset user.name")
    result = gate.sweep("--probe-cmd", probe, agent=then_ok(f"touch {q(ran)}"))
    assert_exit(result, 18)
    changes = config_changes(result.stderr)
    assert changes == {"config added": f'"branch.{b}.remote", "core.hookspath"', "config removed": '"user.name"'}
    assert not ran.exists(), "the agent ran after the probe changed the primary checkout"
    assert not gate.stamp("sweep").exists()


def test_another_branchs_entries_formatting_and_a_comment_only_config_worktree_are_not_changes(gate):
    r, config = q(gate.repo), gate.config
    config.write_text(
        "[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n\tbare = false\n"
        "[user]\n\temail = agent-skills@example.com\n\tname = agent-skills\n"
    )
    # A config.worktree with nothing in it parses: it is not the same as an unparseable one.
    gate.worktree_config.write_text("# only a comment\n")
    # The fingerprint is git's parse, sorted: comments, spacing, case and order do not count.
    rewritten = (
        "# reordered\\n[USER]\\n  NAME=agent-skills\\n[user]\\n\\tEmail = agent-skills@example.com\\n\\n"
        "[Core]\\n\\tBare = false\\n\\tFileMode = true\\n\\trepositoryFormatVersion = 0\\n"
        "[Branch \"other\"]\\n\\tPushRemote = origin\\n"
    )
    accepted = gate.sweep(agent=then_ok(f"printf '{rewritten}' > {q(config)}",
                                        f"git -C {r} config branch.other.remote origin"))
    assert_exit(accepted, 0)
    written = config.read_text()
    assert "# reordered" in written and "remote = origin" in written, f"the agent's writes did not land: {written}"


def test_on_a_detached_head_no_branchs_entries_are_left_out(gate):
    (gate.repo / ".git" / "HEAD").write_text(gate.head + "\n")
    detached = gate.sweep(agent=then_ok(f"git -C {q(gate.repo)} config branch.another.remote origin"))
    assert_exit(detached, 18)
    assert config_changes(detached.stderr) == {"config added": '"branch.another.remote"'}


def test_an_unreadable_primary_checkout_at_launch_fails_before_the_agent(gate):
    repo, config, own = gate.repo, gate.config, gate.worktree_config
    ran = gate.base / "agent-ran"
    agent = then_ok(f"touch {q(ran)}")
    saved = config.read_bytes()

    own.write_text("[broken\n")   # git itself does not read the file: only the fingerprint does
    result = gate.sweep(agent=agent)
    assert result.returncode == 18, result.stdout + result.stderr
    assert f"git could not parse {own}" in result.stderr, result.stderr
    config.write_bytes(saved + b"[extensions]\n\tworktreeConfig = true\n")   # now git reads it too
    result = gate.sweep(agent=agent)
    assert result.returncode == 18, result.stdout + result.stderr
    assert f"git could not parse {own}," in result.stderr, result.stderr
    own.unlink()
    config.write_bytes(saved + b"[broken\n")
    result = gate.sweep(agent=agent)
    assert result.returncode == 18, result.stdout + result.stderr
    assert f"git could not parse {config}," in result.stderr, result.stderr
    config.write_bytes(saved)
    index = repo / ".git" / "index"
    saved_index = index.read_bytes()
    index.write_bytes(b"garbage")
    result = gate.sweep(agent=agent)
    assert_exit(result, 18)
    assert "status, the diff" in result.stderr, result.stderr
    index.write_bytes(saved_index)
    assert not ran.exists(), "the agent ran without a tripwire baseline"
    assert not gate.stamp("sweep").exists()


def test_a_config_value_git_rejects_is_never_shown_and_cleanup_removes_the_kept_checkout(gate):
    """A syntactically valid config with an invalid typed value: git's own error quotes the value,
    in the fingerprint and in the checkout teardown that follows the phase."""
    repo = gate.repo
    saved = gate.config.read_bytes()
    result = gate.sweep(agent=then_ok(f"git -C {q(repo)} config core.filemode tok3n-typed"))
    assert_exit(result, 18)
    assert config_changes(result.stderr) == {"config changed": '"core.filemode"'}
    assert "status, the diff" in result.stderr, "the unreadable components were not named"
    assert "tok3n-typed" not in result.stdout + result.stderr, result.stderr
    assert b"tok3n-typed" not in gate.state_bytes()
    # The teardown could not run under that config: the checkout is kept, registered, for `cleanup`.
    registry = repo / ".git" / "adversarial-pipeline" / "checkouts.registry"
    kept = [line for line in registry.read_text().splitlines() if line]
    assert len(kept) == 1 and Path(kept[0]).is_dir(), kept
    assert len(gate.worktrees()) == 1, "the kept checkout is not registered with git"
    gate.config.write_bytes(saved)
    cleanup = run_script("cleanup", kept[0], "--repo", str(repo), env=gate.env)
    assert cleanup.returncode == 0, cleanup.stdout + cleanup.stderr
    assert not Path(kept[0]).exists(), kept[0]
    assert not gate.worktrees(), "git still has the removed checkout registered"
    assert kept[0] not in registry.read_text()


SECTION = "printf '[core]\\n\\tx = 1\\n' > "   # an agent command that writes a config file whole


def test_a_sibling_worktrees_writes_are_accepted_from_the_main_checkout(linked):
    """A sibling session's branch entries in the shared config, its own branch's included, and its
    own config.worktree, are not this checkout's."""
    sib = q(linked.sib)
    sibling_writes = then_ok(
        f"git -C {sib} config branch.x.remote origin",
        f"git -C {sib} config branch.x.merge refs/heads/x",
        f"git -C {sib} config branch.sib.remote origin",
        f"git -C {sib} config --unset branch.x.merge",
        SECTION + q(linked.sib_config),
    )
    assert_exit(linked.sweep(agent=sibling_writes), 0)
    assert '[branch "sib"]\n\tremote = origin' in linked.config.read_text(), "the sibling writes did not land"
    assert linked.sib_config.exists(), "the sibling's config.worktree was not written"


def test_the_main_worktrees_config_worktree_is_not_a_linked_primarys_own(linked):
    assert_exit(linked.sweep(agent=then_ok(SECTION + q(linked.worktree_config)), repo=linked.sib), 0)
    assert linked.worktree_config.exists(), "the main worktree's config.worktree was not written"


def test_cleanup_refuses_a_worktree_the_gate_did_not_create(linked):
    """Git lists the sibling as a worktree of the repository, so only the gate's registry protects it."""
    refused = run_script("cleanup", str(linked.sib), "--repo", str(linked.repo), env=linked.env)
    assert refused.returncode == 14, refused.stdout + refused.stderr
    assert (linked.sib / ".git").exists() and linked.worktrees() == ["sib"], "the worktree was removed"


def test_a_linked_primarys_own_config_worktree_is_compared_in_full(linked):
    """Another branch's entries included: only the shared config leaves those out."""
    sib, own = linked.sib, linked.sib_config
    failed = linked.sweep(agent=then_ok(f"git config --file {q(own)} branch.other.remote origin"), repo=sib)
    assert_exit(failed, 18)
    assert config_changes(failed.stderr) == {"config.worktree added": '"branch.other.remote"'}


def test_a_linked_primarys_unparseable_config_worktree_fails_before_the_agent_under_its_own_path(linked):
    own = linked.sib_config
    own.write_text("[broken\n")
    ran = linked.base / "agent-ran"
    unreadable = linked.sweep(agent=then_ok(f"touch {q(ran)}"), repo=linked.sib)
    assert_exit(unreadable, 18)
    assert f"git could not parse {own})" in unreadable.stderr, unreadable.stderr
    assert f"{linked.config})" not in unreadable.stderr, unreadable.stderr
    assert not ran.exists(), "the agent ran without a tripwire baseline"
