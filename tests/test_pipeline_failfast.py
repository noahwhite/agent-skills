"""A gate phase that cannot run is failed fast, and its failure is diagnosable.

SKL-20. The pipeline script takes the model id it was given (`--model`), can check that model's
availability before spending any agent budget (`--probe-cmd` under its own `--probe-timeout`),
runs the agent under one SIGKILL deadline of its whole process group, shows progress on stderr
without touching the artifact, and prints the streams it can see when a phase fails.

Every test drives `run` (or `record`) with fake agent and probe commands in a throwaway
repository, following tests/test_pipeline_scratch.py.
"""

import errno
import os
import re
import select
import shlex
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "adversarial-review-pipeline" / "scripts" / "run-adversarial-pipeline.sh"


def make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    for command in (
        ["git", "init", "-q"],
        ["git", "config", "user.email", "agent-skills@example.com"],
        ["git", "config", "user.name", "agent-skills"],
    ):
        subprocess.run(command, cwd=repo, check=True, capture_output=True)
    (repo / "tracked.txt").write_text("one\n")
    subprocess.run(["git", "add", "tracked.txt"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True, capture_output=True)
    return repo


def clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """The test's own environment: the gate's ADVERSARIAL_* variables must never leak in."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("ADVERSARIAL_")}
    return {**env, **(extra or {})}


def run_script(*args: str, env: dict[str, str], timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=timeout,
    )


def new_gate(tmp_path: Path) -> tuple[Path, Path, dict[str, str]]:
    """A throwaway repository with an accepted preflight, plus the session scratch directory."""
    repo = make_repo(tmp_path)
    scratch = tmp_path / "session-scratch"
    scratch.mkdir()
    runtime_tmp = tmp_path / "runtime-tmp"
    runtime_tmp.mkdir()
    env = clean_env({"TMPDIR": str(runtime_tmp)})
    preflight = run_script(
        "preflight", "--full-suite", "on", "--repo", str(repo), "--base", "HEAD", "--test-cmd", "true",
        "--scratch", str(scratch), env=env,
    )
    assert preflight.returncode == 0, preflight.stdout + preflight.stderr
    return repo, scratch, env


@pytest.fixture
def gate(tmp_path):
    return new_gate(tmp_path)


def artifacts(repo: Path, env: dict[str, str]) -> dict[str, Path]:
    listed = run_script("paths", "--repo", str(repo), "--base", "HEAD", env=env)
    assert listed.returncode == 0, listed.stdout + listed.stderr
    out = {}
    for line in listed.stdout.splitlines():
        name, _, path = line.partition(" ")
        if path:
            out[name] = Path(path)
    return out


def assert_not_stamped(paths: dict[str, Path], phase: str) -> None:
    """A failed phase never stamps an artifact: acceptance binds it to the run and the spec."""
    stamp = Path(f"{paths[phase]}.stamp")
    assert not stamp.exists(), f"the failed {phase} phase stamped its artifact: {stamp}"


def assert_no_artifact(paths: dict[str, Path], phase: str) -> None:
    """A phase that fails before its agent runs writes no artifact at all."""
    assert not paths[phase].exists(), f"{phase} wrote an artifact it must not have written"
    assert_not_stamped(paths, phase)


SWEEP_AGENT = '{ printf "REVIEW-RAN: yes\\nsweep ok\\n"; } > {output_file}'


def run_sweep(repo: Path, scratch: Path, env: dict[str, str], *extra: str,
              agent: str = SWEEP_AGENT, timeout: int = 120) -> subprocess.CompletedProcess:
    return run_script(
        "run", "sweep", "--repo", str(repo), "--base", "HEAD", "--scratch", str(scratch),
        "--agent-cmd", agent, *extra, env=env, timeout=timeout,
    )


# --- AC1: the phase names its model and can check availability before it launches -----------------

def test_no_probe_is_recorded_as_not_configured_rather_than_silently_skipped(gate):
    repo, scratch, env = gate
    result = run_sweep(repo, scratch, env, "--model", "deepseek/deepseek-flash")
    assert result.returncode == 0, result.stdout + result.stderr
    launch = [line for line in result.stderr.splitlines() if "phase=sweep" in line and "model=" in line]
    assert launch, result.stderr
    assert any("deepseek/deepseek-flash" in line for line in launch), launch
    assert "availability check: not configured" in result.stderr, result.stderr


def test_a_passing_probe_runs_in_a_fresh_empty_directory_outside_the_checkout(gate, tmp_path):
    repo, scratch, env = gate
    observed = tmp_path / "probe-observed.txt"
    probe = (
        f'{{ : {{model}}; pwd; printf "entries=%s\\n" "$(ls -A | wc -l)"; '
        f'printf "stdin=%s\\n" "$(readlink /proc/self/fd/0 2>/dev/null || echo unknown)"; '
        f'[ -e .git ] && echo in-checkout; true; }} > {shlex.quote(str(observed))}'
    )
    result = run_sweep(
        repo, scratch, env, "--model", "deepseek/deepseek-flash", "--probe-cmd", probe,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    lines = observed.read_text().splitlines()
    cwd = Path(lines[0])
    assert scratch in cwd.parents, f"the probe did not run under the run scratch directory: {cwd}"
    assert repo not in cwd.parents, f"the probe ran inside the checkout under review: {cwd}"
    assert cwd.name.startswith("probe."), cwd
    assert cwd.parent.name.startswith("run."), f"the probe ran outside the run directory: {cwd}"
    assert lines[1] == "entries=0", f"the probe directory was not fresh and empty: {lines}"
    assert lines[2] in ("stdin=/dev/null", "stdin=unknown"), f"the probe's stdin was not /dev/null: {lines}"
    assert "in-checkout" not in lines, lines
    assert "availability check: probe ok" in result.stderr, result.stderr


def test_a_probe_that_exits_non_zero_fails_the_phase_before_the_agent_runs(gate, tmp_path):
    repo, scratch, env = gate
    ran = tmp_path / "agent-ran.txt"
    probe = (
        ": {model}; echo 'AI_APICallError: This request would exceed your account rate limit' >&2; exit 7"
    )
    agent = f"{SWEEP_AGENT}; touch {shlex.quote(str(ran))}"
    result = run_sweep(
        repo, scratch, env,
        "--model", "anthropic/claude-sonnet-5-5", "--probe-cmd", probe, agent=agent,
    )
    assert result.returncode == 20, result.stdout + result.stderr
    assert "sweep" in result.stderr, result.stderr
    assert "anthropic/claude-sonnet-5-5" in result.stderr, result.stderr
    assert "exit code 7" in result.stderr, result.stderr
    assert "rate limit" in result.stderr, result.stderr
    assert not ran.exists(), "the agent command ran although the availability check failed"
    assert not list(scratch.rglob("sweep-dossier.md")), "a dossier was built after the probe failed"
    assert_no_artifact(artifacts(repo, env), "sweep")


def test_a_probe_output_carrying_an_authentication_error_fails_the_phase(gate):
    repo, scratch, env = gate
    probe = ": {model}; echo 'authentication failed: invalid api key'; exit 0"
    result = run_sweep(
        repo, scratch, env, "--model", "kimi/kimi-k3", "--probe-cmd", probe,
    )
    assert result.returncode == 20, result.stdout + result.stderr
    assert "kimi/kimi-k3" in result.stderr, result.stderr
    assert "provider error" in result.stderr, result.stderr
    assert "invalid api key" in result.stderr, result.stderr
    assert_no_artifact(artifacts(repo, env), "sweep")


def test_a_probe_that_outlives_its_own_timeout_fails_the_phase_and_names_the_timeout(gate):
    repo, scratch, env = gate
    result = run_sweep(
        repo, scratch, env,
        "--model", "deepseek/deepseek-flash", "--probe-cmd", ": {model}; sleep 30",
        "--probe-timeout", "1",
    )
    assert result.returncode == 20, result.stdout + result.stderr
    assert "timed out" in result.stderr, result.stderr
    assert "1s" in result.stderr, result.stderr
    assert "deepseek/deepseek-flash" in result.stderr, result.stderr
    completion = [line for line in result.stderr.splitlines()
                  if "phase=sweep complete elapsed=" in line]
    assert len(completion) == 1 and completion[0].endswith("exit=20"), completion
    assert_no_artifact(artifacts(repo, env), "sweep")


def test_a_probe_without_a_model_says_the_model_was_not_supplied(gate):
    repo, scratch, env = gate
    result = run_sweep(repo, scratch, env, "--probe-cmd", ": {model}")
    assert result.returncode == 20, result.stdout + result.stderr
    assert "no model was supplied" in result.stderr, result.stderr
    assert_no_artifact(artifacts(repo, env), "sweep")


# --- AC2: every failed phase is diagnosed from the streams the script can see ---------------------

def test_a_failed_agent_is_diagnosed_from_its_stderr_and_stdout_log(gate):
    repo, scratch, env = gate
    agent = "printf 'AI_APICallError: rate limit exceeded for model\\n' >&2; exit 1"
    result = run_sweep(
        repo, scratch, env, "--model", "anthropic/claude-sonnet-5-5", agent=agent,
    )
    assert result.returncode == 15, result.stdout + result.stderr
    assert "phase=sweep" in result.stderr, result.stderr
    assert "exit=15" in result.stderr, result.stderr
    assert "anthropic/claude-sonnet-5-5" in result.stderr, result.stderr
    assert "AI_APICallError: rate limit exceeded for model" in result.stderr, result.stderr
    assert "sweep-agent.err" in result.stderr, result.stderr
    assert "sweep-agent.log" in result.stderr, result.stderr
    assert "last 40 lines" in result.stderr, result.stderr
    assert_not_stamped(artifacts(repo, env), "sweep")


def test_an_agent_that_exits_zero_without_a_report_is_diagnosed(gate):
    repo, scratch, env = gate
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent="true")
    assert result.returncode == 15, result.stdout + result.stderr
    assert "produced no report" in result.stderr, result.stderr
    assert "phase=sweep" in result.stderr, result.stderr
    assert "exit=15" in result.stderr, result.stderr
    assert_not_stamped(artifacts(repo, env), "sweep")


def test_a_report_that_does_not_attest_the_review_is_diagnosed(gate):
    repo, scratch, env = gate
    agent = '{ printf "sweep ok\\n"; } > {output_file}'
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=agent)
    assert result.returncode == 17, result.stdout + result.stderr
    assert "REVIEW-RAN: yes" in result.stderr, result.stderr
    assert "phase=sweep" in result.stderr, result.stderr
    assert "exit=17" in result.stderr, result.stderr
    assert_not_stamped(artifacts(repo, env), "sweep")


def test_record_gets_the_same_diagnosis_for_a_rejected_report(gate):
    repo, scratch, env = gate
    dossier = run_script(
        "dossier", "sweep", "--repo", str(repo), "--base", "HEAD", "--scratch", str(scratch),
        env=env,
    )
    assert dossier.returncode == 0, dossier.stdout + dossier.stderr
    paths = artifacts(repo, env)
    paths["sweep"].write_text("REVIEW-RAN: no - the sandbox refused to start\n")
    result = run_script(
        "record", "sweep", "--repo", str(repo), "--base", "HEAD",
        "--model", "gpt-6.2-sol", env=env,
    )
    assert result.returncode == 17, result.stdout + result.stderr
    assert "phase=sweep" in result.stderr, result.stderr
    assert "exit=17" in result.stderr, result.stderr
    assert "gpt-6.2-sol" in result.stderr, result.stderr
    assert "reason:" in result.stderr, result.stderr
    assert "the sandbox refused to start" in result.stderr, result.stderr


def test_an_agent_that_changes_the_primary_checkout_still_exits_18(gate):
    repo, scratch, env = gate
    agent = f'printf changed >> {shlex.quote(str(repo / "tracked.txt"))}; true'
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=agent)
    assert result.returncode == 18, result.stdout + result.stderr
    assert "primary checkout" in result.stderr, result.stderr
    assert "phase=sweep" in result.stderr, result.stderr
    assert "exit=18" in result.stderr, result.stderr
    completion = [line for line in result.stderr.splitlines()
                  if "phase=sweep complete elapsed=" in line]
    assert len(completion) == 1 and completion[0].endswith("exit=18"), completion
    assert_not_stamped(artifacts(repo, env), "sweep")


# --- SKL-127: only the sandbox's own error marks a phase blind, not text the agent echoes ----------
# The detector is a line-shape heuristic: a marker counts at line start or after a carriage return,
# after optional whitespace and escape sequences (CSI, OSC), optionally after one `<word>: ` tool
# prefix and more whitespace or escape sequences. Every line below that carries a marker is a quoted
# Python string, so this file's own source stays acceptable when a gate agent echoes it.

RUNTIMES_DOC = ROOT / "shared" / "runtimes.md"
RUNTIMES_COPIES = [RUNTIMES_DOC, *sorted(ROOT.glob("skills/*/references/runtimes.md"))]

# name -> (the marker the line carries, the echoed line)
ECHOED_LINES = {
    "runtimes-doc": ("bwrap:", (
        "  Codex's `read-only` and `workspace-write` sandboxes need bubblewrap on Linux; where it "
        "cannot start, every command fails with a `bwrap:` error and the review comes back empty."
    )),
    "removed-detector-line": ("Permission denied", (
        "-  if [ -n \"$2\" ] && [ -f \"$2\" ] && grep -qiE "
        "'bwrap:|sandbox (failed|denied|could not)|Failed to make .* Permission denied' -- \"$2\"; then"
    )),
    "ac-line-listing-markers": ("sandbox denied", (
        "- The other markers (`sandbox failed`, `sandbox denied`, `sandbox could not`, "
        "`Failed to make ... Permission denied`) still trip on real failures"
    )),
    "skill-doc-grep-hit": ("sandbox could not", (
        "./skills/adversarial-review-pipeline/SKILL.md:209:- A hunter whose sandbox could not start "
        "reads nothing yet may exit 0."
    )),
    "diff-line-sandbox-failed": (
        "sandbox failed", "+  the reviewer notes that the sandbox failed once on another host"),
    "comment-sandbox-denied": ("sandbox denied", "  # an older run where the sandbox denied a write"),
    "diff-deleted-tool-prefixed-line": ("bwrap:", "-codex: bwrap: Can't mount proc on /newroot/proc"),
    "diff-deleted-colon-noop-line": ("bwrap:", "-: bwrap: startup example"),
    "prose-failed-to-make": (
        "Failed to make", "If you see Failed to make /newroot: Permission denied, check the host."),
}


def stderr_lines_agent(tmp_path: Path, lines: list[str]) -> str:
    """An agent command that writes the given lines to its stderr, then a valid report."""
    fixture = tmp_path / "agent-stderr.txt"
    fixture.write_text("\n".join(lines) + "\n")
    return f"cat {shlex.quote(str(fixture))} >&2; {SWEEP_AGENT}"


def test_echoing_a_whole_doc_that_mentions_the_markers_does_not_mark_the_phase_blind(gate):
    """The SKL-95, SKL-182 and SKL-218 false alarms: the agent echoed runtimes.md on its stderr."""
    repo, scratch, env = gate
    doc = shlex.quote(str(RUNTIMES_DOC))
    agent = f"cat {doc} >&2; sed 's/^/+  /' {doc} >&2; grep -n bwrap {doc} >&2; {SWEEP_AGENT}"
    result = run_sweep(repo, scratch, env, "--model", "deepseek/deepseek-flash", agent=agent)
    assert result.returncode == 0, result.stdout + result.stderr
    errlog = next((repo / ".git").rglob("sweep-agent.err"), None)
    assert errlog is not None and "bwrap:" in errlog.read_text(), "the fixture no longer echoes the doc"
    assert Path(f"{artifacts(repo, env)['sweep']}.stamp").exists(), "the echoing phase was not accepted"


def test_every_runtimes_copy_is_found():
    assert len(RUNTIMES_COPIES) > 1, RUNTIMES_COPIES


@pytest.mark.parametrize("doc", RUNTIMES_COPIES, ids=lambda p: str(p.relative_to(ROOT)))
def test_echoing_any_vendored_runtimes_copy_does_not_mark_the_phase_blind(gate, doc):
    """The SKL-95 and SKL-182 agents echoed the vendored copies, not only the shared source."""
    assert "bwrap:" in doc.read_text(), f"{doc} no longer carries the marker this test echoes"
    repo, scratch, env = gate
    agent = f"cat {shlex.quote(str(doc))} >&2; {SWEEP_AGENT}"
    result = run_sweep(repo, scratch, env, "--model", "deepseek/deepseek-flash", agent=agent)
    assert result.returncode == 0, (str(doc), result.stdout + result.stderr)


@pytest.mark.parametrize("name", sorted(ECHOED_LINES))
def test_echoed_content_carrying_a_marker_does_not_mark_the_phase_blind(gate, tmp_path, name):
    marker, line = ECHOED_LINES[name]
    assert marker.lower() in line.lower(), f"{name}: the fixture no longer carries {marker!r}"
    repo, scratch, env = gate
    agent = stderr_lines_agent(tmp_path, [line])
    result = run_sweep(repo, scratch, env, "--model", "deepseek/deepseek-flash", agent=agent)
    assert result.returncode == 0, (name, result.stdout + result.stderr)
    assert Path(f"{artifacts(repo, env)['sweep']}.stamp").exists(), f"{name}: the phase was not accepted"


REAL_ERRORS = {
    "bwrap": "bwrap: Can't mount proc on /newroot/proc: Operation not permitted",
    "sandbox-failed": "sandbox failed to start",
    "sandbox-denied": "sandbox denied the read of /repo",
    "sandbox-could-not": "sandbox could not start: no user namespaces",
    "failed-to-make": "Failed to make /newroot/proc: Permission denied",
}

LINE_PREFIXES = {
    "bare": "",
    "indented": "    ",
    "coloured": "\x1b[31m",
    "erase-line": "\x1b[2K",
    "csi-tilde": "\x1b[3~",
    "osc-bel": "\x1b]0;codex\x07",
    "osc-st": "\x1b]8;;https://example.invalid\x1b\\",
    "tool": "codex: ",
    "tool-wide-gap": "codex:   ",
    "tool-coloured-marker": "codex: \x1b[31m",
    "tool-osc-marker": "codex: \x1b]0;t\x07 ",
    "indented-coloured-tool": "  \x1b[0mcodex: ",
    "after-carriage-return": "progress 40%\r",
    "after-carriage-return-erase-tool": "progress 40%\r\x1b[2Kcodex: ",
}


@pytest.mark.parametrize("prefix", sorted(LINE_PREFIXES))
@pytest.mark.parametrize("marker", sorted(REAL_ERRORS))
def test_a_real_sandbox_error_line_still_marks_the_phase_blind(gate, tmp_path, marker, prefix):
    repo, scratch, env = gate
    line = LINE_PREFIXES[prefix] + REAL_ERRORS[marker]
    agent = stderr_lines_agent(tmp_path, ["Reading the diff", line, "review done"])
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.1-sol", agent=agent)
    assert result.returncode == 17, (marker, prefix, result.stdout + result.stderr)
    assert "ran blind" in result.stderr, result.stderr
    assert "exit=17" in result.stderr, result.stderr
    assert_not_stamped(artifacts(repo, env), "sweep")


# The two accepted limits of the line shape (SKL-127 AC, product owner 2026-11-18), pinned so a change
# to either is deliberate: (a) a real error inside more than one prefix is missed; (b) echoed text
# already in the line shape still marks the phase blind, which fails safe.
RESIDUAL_EDGES = {
    "a-timestamp-and-level": ("2026-11-18T10:00:00Z ERROR codex: bwrap: Can't mount proc", 0),
    "b-indented-example": ("    bwrap: Can't mount proc on /newroot/proc: Operation not permitted", 17),
}


@pytest.mark.parametrize("name", sorted(RESIDUAL_EDGES))
def test_the_documented_residual_edges_of_the_line_shape_hold(gate, tmp_path, name):
    line, expected = RESIDUAL_EDGES[name]
    repo, scratch, env = gate
    agent = stderr_lines_agent(tmp_path, [line])
    result = run_sweep(repo, scratch, env, "--model", "deepseek/deepseek-flash", agent=agent)
    assert result.returncode == expected, (name, result.stdout + result.stderr)


# --- SKL-365: a sweep that echoes a reviewed file quoting sandbox errors is still accepted ----------
# The SKL-70 sweep (opencode) failed with exit 17 because opencode echoes the files it reads onto its
# stderr, and the reviewed diff quoted a `bwrap:` error. These fixtures pin, for every alternative of
# the pre-SKL-127 check, that an error line at line start still fails the phase and that the same
# marker echoed mid-line from a reviewed file other than shared/runtimes.md does not. Each runtime
# line states its own origin: only the `bwrap` line was captured from a live runtime; the
# `sandbox-denied` line is built from a runtime binary string, and the `failed-to-make`,
# `sandbox-failed` and `sandbox-could-not` lines are line shape only. No runtime installed here was
# found to emit `sandbox failed` or `sandbox could not`; bubblewrap's own `Failed to make` line
# carries its `bwrap: ` prefix, so it is pinned separately (BUBBLEWRAP_FAILED_TO_MAKE).

# The pre-SKL-127 check, verbatim from run-adversarial-pipeline.sh at b59674261bbb (385718b^).
HISTORICAL_CHECK = r"bwrap:|sandbox (failed|denied|could not)|Failed to make .* Permission denied"

# One pattern per alternative of the pre-SKL-127 check, none dropped.
OLD_CHECK_ALTERNATIVES = {
    "bwrap": r"bwrap:",
    "sandbox-failed": r"sandbox failed",
    "sandbox-denied": r"sandbox denied",
    "sandbox-could-not": r"sandbox could not",
    "failed-to-make": r"Failed to make .* Permission denied",
}

ECHOED_REVIEWED_FILE = ROOT / "tests" / "fixtures" / "sandbox_echo" / "echoed-reviewed-file.txt"

# How a fixture line's origin is established; a line no runtime emits is labelled line shape only.
ORIGIN_KINDS = ("captured live", "built from a runtime binary string", "line shape only")
LINE_SHAPE_ONLY = "none (line shape only)"

# name -> (runtime whose error format the line uses, origin kind, how the origin is established, the
# line). The lines are quoted strings, so this file stays acceptable when a gate agent echoes it.
RUNTIME_ERROR_LINES = {
    "bwrap": (
        "Codex (bubblewrap)",
        "captured live",
        "captured verbatim from the stderr of the bubblewrap that Codex bundles "
        "(codex-resources/bwrap) on 2026-11-19, run where /proc could not be mounted; bubblewrap "
        "starts each of its own error lines with its program name",
        "bwrap: Can't mount proc on /newroot/proc: Operation not permitted",
    ),
    "failed-to-make": (
        LINE_SHAPE_ONLY,
        "line shape only",
        "'Failed to make / slave' is a message string of Codex's bundled bubblewrap binary, but "
        "bubblewrap prints it after its 'bwrap: ' prefix, which trips the bwrap alternative first; "
        "this bare form, at line start with no prefix, is the detector's line shape and trips only "
        "this alternative. The prefixed runtime form is BUBBLEWRAP_FAILED_TO_MAKE",
        "Failed to make / slave: Permission denied",
    ),
    "sandbox-denied": (
        "Codex",
        "built from a runtime binary string",
        "Codex's SandboxErr::Denied formatter (codex-rs/protocol/src/error.rs) writes 'sandbox denied "
        "exec error, exit code: {}, stdout: {}, stderr: {}', and the Codex binary carries those "
        "strings; filled in with a denied write, placed at line start as a runtime's own error "
        "line; not observed on a live Codex stderr here",
        "sandbox denied exec error, exit code: 1, stdout: , stderr: touch: cannot touch 'out': "
        "Read-only file system",
    ),
    "sandbox-failed": (
        LINE_SHAPE_ONLY,
        "line shape only",
        "no runtime installed here (codex, its bundled bwrap, opencode) emits this marker; the line "
        "is in the shape the detector attributes to a runtime: line start, one `codex: ` tool prefix",
        "codex: sandbox failed to start",
    ),
    "sandbox-could-not": (
        LINE_SHAPE_ONLY,
        "line shape only",
        "no runtime installed here (codex, its bundled bwrap, opencode) emits this marker; the line "
        "is in the shape the detector attributes to a runtime: line start, one `codex: ` tool prefix",
        "codex: sandbox could not start: no user namespaces",
    ),
}

# bubblewrap's own format for the `Failed to make` message: the binary string after its program-name
# prefix, as the bwrap fixture's captured line shows bubblewrap prints every error. Built from a
# runtime binary string; not observed live here.
BUBBLEWRAP_FAILED_TO_MAKE = "bwrap: Failed to make / slave: Permission denied"


# The reviewed-file fixture's section headers, each naming the context its lines quote markers in.
CONTEXT_KINDS = {
    "Prose:": "prose",
    "A removed detector line and its replacement, as a diff:": "removed detector line",
    "A line listing the markers:": "marker list",
    "Grep hits, as a reviewer pastes them (illustrative paths, not captured output):": "grep hit",
    "Diff lines:": "+/- diff line",
}

# The shape a line must have to count as its context kind, so a section cannot hold an impostor.
CONTEXT_SHAPES = {
    "prose": re.compile(r"[A-Z][^\n]*\.$"),
    "removed detector line": re.compile(r"-  .*grep -qiE '[^']*'.*|\+  \S.*"),
    "marker list": re.compile(r"- The markers are (`[^`]+`(, | and |\.$))+"),
    "grep hit": re.compile(r"\./[\w./-]+:\d+:\S.*"),
    "+/- diff line": re.compile(r"[+-]  \S.*"),
}

# The gate's own diagnostic, which the echoed fixture's "reviewer ran blind" line cannot satisfy.
BLIND_MESSAGE = "the sweep agent ran blind"


def echoed_file_agent(*lines: str) -> str:
    """An agent that echoes the reviewed file onto its stderr, then any extra lines, then a report."""
    extra = "".join(f"; printf '%s\\n' {shlex.quote(line)} >&2" for line in lines)
    return f"cat {shlex.quote(str(ECHOED_REVIEWED_FILE))} >&2{extra}; {SWEEP_AGENT}"


def records(text: str) -> list[str]:
    """Split text into the records `grep` reads: LF-delimited, carriage returns and other breaks kept."""
    return text.split("\n")


def fixture_records() -> list[str]:
    return records(ECHOED_REVIEWED_FILE.read_bytes().decode())


def echoed_lines_by_kind() -> dict[str, list[str]]:
    """The fixture's lines per context kind; each line must have its kind's own shape."""
    kinds: dict[str, list[str]] = {kind: [] for kind in CONTEXT_KINDS.values()}
    kind = None
    for line in fixture_records():
        if line in CONTEXT_KINDS:
            kind = CONTEXT_KINDS[line]
        elif line and kind:
            assert CONTEXT_SHAPES[kind].fullmatch(line), f"not a {kind}: {line!r}"
            kinds[kind].append(line)
    return kinds


# The detector's documented runtime line shape: at a line start or after a carriage return, a gap of
# whitespace or CSI/OSC escapes, at most one `<word>: ` tool prefix and another gap, then a marker,
# where the `bwrap` marker carries its trailing space. The detector runs `grep` under LC_ALL=C, one
# LF-delimited record at a time, so the model is ASCII-only and matched per record.
ESCAPE_SEQUENCE = r"(?:\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\))"
GAP = rf"(?:\s|{ESCAPE_SEQUENCE})*"
DETECTOR_MARKERS = ("bwrap: ", "sandbox (?:failed|denied|could not)", "Failed to make .* Permission denied")
RUNTIME_LINE_SHAPE = re.compile(
    rf"(?:^|\r){GAP}(?:[A-Za-z0-9][\w.-]*:\s{GAP})?(?:{'|'.join(DETECTOR_MARKERS)})", re.I | re.ASCII
)


def starts_with_marker(text: str) -> bool:
    """A record of the text is in the runtime line shape, so a marker in it is not mid-line."""
    return any(RUNTIME_LINE_SHAPE.search(record) for record in records(text))


def sweep_exit(tmp_path: Path, label: str, agent: str) -> int:
    """Run one sweep through the production path in its own fresh gate; return the phase exit."""
    base = tmp_path / label
    base.mkdir()
    repo, scratch, env = new_gate(base)
    return run_sweep(repo, scratch, env, "--model", "gpt-6.1-sol", agent=agent).returncode


def sweep_agent_stderr(repo: Path) -> str:
    errlog = next((repo / ".git").rglob("sweep-agent.err"), None)
    assert errlog is not None, "the sweep kept no sweep-agent.err"
    return errlog.read_text()


def historical_alternatives(regex: str) -> list[str]:
    """Split an ERE at its top-level `|`, then expand one `(a|b)` group per alternative."""
    tops, depth, current = [], 0, ""
    for ch in regex:
        if ch == "|" and depth == 0:
            tops.append(current)
            current = ""
            continue
        depth += (ch == "(") - (ch == ")")
        current += ch
    tops.append(current)
    expanded = []
    for alt in tops:
        group = re.fullmatch(r"([^()]*)\(([^()]*)\)([^()]*)", alt)
        expanded += [group[1] + o + group[3] for o in group[2].split("|")] if group else [alt]
    return expanded


def quotes_alternative(line: str, name: str) -> bool:
    """The line carries the marker as text, or as an alternative of a quoted `grep -qiE` regex."""
    if re.search(OLD_CHECK_ALTERNATIVES[name], line, re.I):
        return True
    quoted = re.search(r"grep -qiE '([^']*)'", line)
    return bool(quoted) and OLD_CHECK_ALTERNATIVES[name] in historical_alternatives(quoted[1])


def test_every_alternative_of_the_historical_check_has_a_runtime_error_fixture():
    assert sorted(historical_alternatives(HISTORICAL_CHECK)) == sorted(OLD_CHECK_ALTERNATIVES.values())
    assert sorted(RUNTIME_ERROR_LINES) == sorted(OLD_CHECK_ALTERNATIVES)
    assert f"grep -qiE '{HISTORICAL_CHECK}'" in ECHOED_REVIEWED_FILE.read_text(), (
        "the fixture's removed detector line no longer quotes the historical check"
    )


@pytest.mark.parametrize("name", sorted(RUNTIME_ERROR_LINES))
def test_a_runtime_error_line_for_each_old_alternative_marks_the_phase_blind(gate, tmp_path, name):
    runtime, kind, origin, line = RUNTIME_ERROR_LINES[name]
    assert kind in ORIGIN_KINDS, f"{name}: the origin kind {kind!r} is not one of {ORIGIN_KINDS}"
    assert (kind == "line shape only") == (runtime == LINE_SHAPE_ONLY), (
        f"{name}: only a line-shape-only fixture may name no runtime, and it must be labelled so"
    )
    assert runtime and origin, f"{name}: the fixture must name its runtime format and its origin"
    assert re.search(OLD_CHECK_ALTERNATIVES[name], line, re.I), f"{name}: the line lost its marker"
    others = [other for other in OLD_CHECK_ALTERNATIVES if other != name
              and re.search(OLD_CHECK_ALTERNATIVES[other], line, re.I)]
    assert not others, f"{name}: the line also trips {others}, so it cannot pin its own alternative"
    repo, scratch, env = gate
    agent = stderr_lines_agent(tmp_path, ["Reading the diff", line, "review done"])
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.1-sol", agent=agent)
    assert result.returncode == 17, (name, result.stdout + result.stderr)
    assert BLIND_MESSAGE in result.stderr, result.stderr
    assert_not_stamped(artifacts(repo, env), "sweep")


def test_bubblewraps_own_failed_to_make_line_marks_the_phase_blind(gate, tmp_path):
    line = BUBBLEWRAP_FAILED_TO_MAKE
    assert re.search(OLD_CHECK_ALTERNATIVES["failed-to-make"], line, re.I), "the line lost its marker"
    assert line.startswith("bwrap: "), "the line lost bubblewrap's program-name prefix"
    repo, scratch, env = gate
    agent = stderr_lines_agent(tmp_path, ["Reading the diff", line, "review done"])
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.1-sol", agent=agent)
    assert result.returncode == 17, result.stdout + result.stderr
    assert BLIND_MESSAGE in result.stderr, result.stderr
    assert_not_stamped(artifacts(repo, env), "sweep")


def test_the_echoed_file_is_not_shared_runtimes_md():
    assert ECHOED_REVIEWED_FILE.resolve() not in {p.resolve() for p in RUNTIMES_COPIES}


@pytest.mark.parametrize("name", sorted(OLD_CHECK_ALTERNATIVES))
def test_a_reviewed_file_quoting_each_alternative_mid_line_is_accepted(gate, tmp_path, name):
    quoting = []
    for kind, lines in echoed_lines_by_kind().items():
        hits = [ln for ln in lines if quotes_alternative(ln, name)]
        assert hits, f"{name}: the reviewed-file fixture no longer quotes this alternative in a {kind}"
        quoting += hits
    opening = [ln for ln in quoting if starts_with_marker(ln)]
    assert not opening, f"{name}: these lines open with a marker, so it is not mid-line: {opening}"
    repo, scratch, env = gate
    agent = stderr_lines_agent(tmp_path, quoting)
    result = run_sweep(repo, scratch, env, "--model", "deepseek/deepseek-flash", agent=agent)
    assert result.returncode == 0, (name, result.stdout + result.stderr)
    assert "ran blind" not in result.stderr, result.stderr
    assert Path(f"{artifacts(repo, env)['sweep']}.stamp").exists(), f"{name}: the phase was not accepted"
    echoed = sweep_agent_stderr(repo)
    assert all(ln in echoed for ln in quoting), f"{name}: the agent's stderr lost the quoting lines"


def test_echoing_the_whole_reviewed_file_is_accepted(gate, tmp_path):
    text = ECHOED_REVIEWED_FILE.read_text()
    for name, alternative in OLD_CHECK_ALTERNATIVES.items():
        assert re.search(alternative, text, re.I), f"the fixture no longer quotes {name}"
    assert "fails with a `bwrap:` error" in text, "the fixture lost the SKL-70 sentence"
    opening = [ln for ln in fixture_records() if starts_with_marker(ln)]
    assert not opening, f"these fixture lines open with a marker, so it is not mid-line: {opening}"
    repo, scratch, env = gate
    result = run_sweep(repo, scratch, env, "--model", "deepseek/deepseek-flash", agent=echoed_file_agent())
    assert result.returncode == 0, result.stdout + result.stderr
    assert text in sweep_agent_stderr(repo), "the agent's stderr lost the echoed file"


# A line the mid-line check calls opening must be one the phase rejects, and one it calls mid-line one
# the phase accepts: a bare `bwrap:` after a prefix, non-ASCII space and prefix characters, a vertical
# tab, an OSC sequence broken by a line feed, and a coloured runtime line.
@pytest.mark.parametrize("line, opens", [
    ("Note: bwrap:status is an example.", False),
    ("Note: bwrap: example.", False),
    ("Noé: bwrap: example.", False),
    ("Context\x0b bwrap: example.", False),
    ("\x1b]0;x\n\x07bwrap: example.", False),
    ("\x1b[31mbwrap: Can't mount proc on /newroot/proc: Operation not permitted\x1b[0m", True),
])
def test_the_reviewed_file_mid_line_check_agrees_with_the_phase_result(tmp_path, line, opens):
    assert starts_with_marker(line) == opens, line
    expected = 17 if opens else 0
    assert sweep_exit(tmp_path, "edge", stderr_lines_agent(tmp_path, [line])) == expected, line


@pytest.mark.parametrize("name", sorted(RUNTIME_ERROR_LINES))
def test_an_echoed_file_plus_a_runtime_error_line_still_marks_the_phase_blind(gate, tmp_path, name):
    line = RUNTIME_ERROR_LINES[name][3]
    # Attribute the rejection through the same entry point: the echoed file alone is accepted and the
    # runtime line alone is rejected, so the mixed rejection comes from the runtime line.
    assert sweep_exit(tmp_path, "echo-only", echoed_file_agent()) == 0, f"{name}: the echo alone is rejected"
    runtime_only = stderr_lines_agent(tmp_path, [line])
    assert sweep_exit(tmp_path, "runtime-only", runtime_only) == 17, f"{name}: the line alone is accepted"
    repo, scratch, env = gate
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.1-sol", agent=echoed_file_agent(line))
    assert result.returncode == 17, (name, result.stdout + result.stderr)
    assert BLIND_MESSAGE in result.stderr, result.stderr
    assert_not_stamped(artifacts(repo, env), "sweep")
    echoed = sweep_agent_stderr(repo)
    assert ECHOED_REVIEWED_FILE.read_text() in echoed and line in echoed, (
        f"{name}: the agent's stderr lost the echoed file or the runtime line"
    )


# --- AC3: a phase cannot outlive its timeout, and a timeout kill is its own exit code -------------

def test_a_hung_agent_is_killed_with_its_process_group_and_exits_19(gate, tmp_path):
    repo, scratch, env = gate
    ticks = tmp_path / "child-ticks.txt"
    agent = (
        f'( while true; do printf x >> {shlex.quote(str(ticks))}; sleep 0.2; done ) & sleep 30'
    )
    result = run_sweep(
        repo, scratch, env, "--model", "gpt-6.2-sol", "--timeout", "2", agent=agent, timeout=60,
    )
    assert result.returncode == 19, result.stdout + result.stderr
    assert "phase=sweep" in result.stderr, result.stderr
    assert "gpt-6.2-sol" in result.stderr, result.stderr
    assert "2s" in result.stderr, result.stderr
    assert "timeout" in result.stderr.lower(), result.stderr
    assert ticks.exists(), "the child never ran, so the group kill was not exercised"
    before = ticks.stat().st_size
    time.sleep(2)
    assert ticks.stat().st_size == before, "a child outlived the phase timeout; the group was not killed"
    assert_not_stamped(artifacts(repo, env), "sweep")


# --- AC4: progress is observable while the phase runs, on stderr only -----------------------------

def test_progress_lines_and_one_completion_line_go_to_stderr_without_touching_the_artifact(gate):
    repo, scratch, env = gate
    agent = 'sleep 3; { printf "REVIEW-RAN: yes\\nsweep ok\\n"; } > {output_file}'
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=agent)
    assert result.returncode == 0, result.stdout + result.stderr
    beats = [line for line in result.stderr.splitlines() if "phase=sweep elapsed=" in line]
    assert beats, f"no heartbeat line while the agent ran: {result.stderr}"
    beat = beats[0]
    assert "timeout=900s" in beat, beat
    assert "availability check: not configured" in beat, beat
    assert "model=gpt-6.2-sol" in beat, beat
    completion = [line for line in result.stderr.splitlines() if "phase=sweep complete elapsed=" in line]
    assert len(completion) == 1, completion
    assert "elapsed=" in completion[0], completion[0]
    assert completion[0].endswith("exit=0"), completion[0]
    artifact = artifacts(repo, env)["sweep"]
    assert artifact.read_text().splitlines()[0] == "REVIEW-RAN: yes", artifact.read_text()
    assert "elapsed=" not in artifact.read_text(), "progress leaked into the artifact"


def test_a_heartbeat_carries_the_probe_state_when_a_probe_ran(gate):
    repo, scratch, env = gate
    agent = 'sleep 3; { printf "REVIEW-RAN: yes\\n"; } > {output_file}'
    result = run_sweep(
        repo, scratch, env, "--model", "gpt-6.2-sol", "--probe-cmd", ": {model}", agent=agent,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    beats = [line for line in result.stderr.splitlines() if "phase=sweep elapsed=" in line]
    assert beats, result.stderr
    assert "availability check: probe ok" in beats[0], beats[0]


# --- the probe contract: placeholders, env equivalents, and a healthy probe that says "unavailable"

def test_the_probe_receives_the_model_id_and_honours_the_env_equivalents(gate, tmp_path):
    repo, scratch, env = gate
    seen = tmp_path / "probe-model.txt"
    probe = f'printf "%s\\n" {{model}} > {shlex.quote(str(seen))}'
    env = {
        **env,
        "ADVERSARIAL_MODEL": "kimi/kimi-k3",
        "ADVERSARIAL_PROBE_CMD": probe,
        "ADVERSARIAL_PROBE_TIMEOUT": "5",
    }
    result = run_sweep(repo, scratch, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert seen.read_text().strip() == "kimi/kimi-k3", seen.read_text()
    assert "model=kimi/kimi-k3" in result.stderr, result.stderr
    assert "availability check: probe ok" in result.stderr, result.stderr


def test_an_http_status_line_in_the_probe_output_fails_the_phase(gate):
    repo, scratch, env = gate
    result = run_sweep(
        repo, scratch, env, "--model", "gpt-6.2-sol", "--probe-cmd", ": {model}; echo 'HTTP/2 429'; exit 0",
    )
    assert result.returncode == 20, result.stdout + result.stderr
    assert "HTTP/2 429" in result.stderr, result.stderr


def test_a_probe_reporting_quota_exhaustion_fails_the_phase(gate):
    repo, scratch, env = gate
    for probe in (
        ": {model}; printf 'RESOURCE_EXHAUSTED\\n'; exit 0",
        ": {model}; echo 'quota reached'; exit 0",
        ": {model}; echo 'Your credit balance is too low to access the API'; exit 0",
        ": {model}; echo 'credit balance: $0'; exit 0",
    ):
        result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", "--probe-cmd", probe)
        assert result.returncode == 20, (probe, result.stdout + result.stderr)
        assert "provider error" in result.stderr, result.stderr
        assert_not_stamped(artifacts(repo, env), "sweep")


def test_a_healthy_probe_that_merely_says_unavailable_does_not_fail_the_phase(gate):
    repo, scratch, env = gate
    result = run_sweep(
        repo, scratch, env, "--model", "gpt-6.2-sol",
        "--probe-cmd",
        ": {model}; echo 'unavailable'; echo 'latency 403ms'; echo 'quota tier active'; "
        "echo '429 tokens left'; echo 'credit balance: $100; model available'; "
        "echo 'credit balance: $100; low latency'; exit 0",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "availability check: probe ok" in result.stderr, result.stderr


# --- a failed phase is never acceptable, and a failed re-run discards the earlier acceptance ------

def test_a_record_after_a_failed_run_cannot_accept_the_leftover_report(gate):
    repo, scratch, env = gate
    agent = 'printf "REVIEW-RAN: yes\\npartial report\\n"; exit 7'
    failed = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=agent)
    assert failed.returncode == 15, failed.stdout + failed.stderr
    rejected = run_script(
        "record", "sweep", "--repo", str(repo), "--base", "HEAD", "--model", "gpt-6.2-sol", env=env,
    )
    assert rejected.returncode != 0, rejected.stdout + rejected.stderr
    assert "no launch" in rejected.stderr, rejected.stderr
    assert_not_stamped(artifacts(repo, env), "sweep")


def test_a_failed_probe_discards_a_previously_accepted_phase(gate):
    repo, scratch, env = gate
    accepted = run_sweep(repo, scratch, env, "--model", "deepseek/deepseek-flash")
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr
    hunt = run_script(
        "run", "hunt", "--repo", str(repo), "--base", "HEAD", "--scratch", str(scratch),
        "--model", "gpt-6.2-sol", "--agent-cmd", SWEEP_AGENT, env=env,
    )
    assert hunt.returncode == 0, hunt.stdout + hunt.stderr
    paths = artifacts(repo, env)
    sweep_stamp = Path(f"{paths['sweep']}.stamp")
    hunt_stamp = Path(f"{paths['hunt']}.stamp")
    assert sweep_stamp.exists() and hunt_stamp.exists(), "the first run was not accepted"

    rerun = run_sweep(
        repo, scratch, env, "--model", "deepseek/deepseek-flash",
        "--probe-cmd", ": {model}; echo 'rate limit exceeded' >&2; exit 7",
    )
    assert rerun.returncode == 20, rerun.stdout + rerun.stderr
    assert not sweep_stamp.exists(), "a failed re-run left the previous sweep accepted"
    assert not hunt_stamp.exists(), "a failed re-run left the later hunt accepted"

    again = run_script(
        "run", "hunt", "--repo", str(repo), "--base", "HEAD", "--scratch", str(scratch),
        "--model", "gpt-6.2-sol", "--agent-cmd", SWEEP_AGENT, env=env,
    )
    assert again.returncode == 13, again.stdout + again.stderr
    assert "accepted sweep artifact" in again.stderr, again.stderr


def test_a_probe_that_changes_the_primary_checkout_fails_the_phase(gate):
    repo, scratch, env = gate
    probe = f': {{model}}; printf x >> {shlex.quote(str(repo / "tracked.txt"))}; true'
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", "--probe-cmd", probe)
    assert result.returncode == 18, result.stdout + result.stderr
    assert "primary checkout" in result.stderr, result.stderr
    assert "availability check" in result.stderr, result.stderr
    assert_not_stamped(artifacts(repo, env), "sweep")


# --- the phase deadline bounds the availability check as well as the agent ------------------------

def test_the_phase_deadline_bounds_the_availability_check(gate):
    repo, scratch, env = gate
    started = time.monotonic()
    result = run_sweep(
        repo, scratch, env, "--model", "gpt-6.2-sol", "--probe-cmd", ": {model}; sleep 10",
        "--timeout", "1", "--probe-timeout", "30", timeout=60,
    )
    elapsed = time.monotonic() - started
    assert result.returncode == 19, result.stdout + result.stderr
    assert elapsed < 9, f"the phase outlived its 1s deadline by {elapsed:.1f}s"
    assert "1s" in result.stderr and "--timeout" in result.stderr, result.stderr
    assert_not_stamped(artifacts(repo, env), "sweep")


# --- the diagnosis keeps a provider error past the tail window, and the stdout log -------------

def test_a_provider_error_past_the_tail_window_still_appears_verbatim(gate):
    repo, scratch, env = gate
    agent = (
        "printf 'AI_APICallError: rate limit exceeded for model\\n' >&2; "
        'for i in $(seq 1 60); do printf "retry_%s\\n" "$i" >&2; done; exit 1'
    )
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=agent)
    assert result.returncode == 15, result.stdout + result.stderr
    assert "AI_APICallError: rate limit exceeded for model" in result.stderr, result.stderr
    assert "provider-error lines from" in result.stderr, result.stderr
    assert_not_stamped(artifacts(repo, env), "sweep")


def test_a_root_provider_error_survives_a_retry_storm_in_the_diagnosis(gate):
    repo, scratch, env = gate
    agent = (
        "printf 'AI_APICallError: your credit balance is too low\n' >&2; "
        'for i in $(seq 1 50); do printf "status 429 retry %s\n" "$i" >&2; done; exit 1'
    )
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=agent)
    assert result.returncode == 15, result.stdout + result.stderr
    assert "AI_APICallError: your credit balance is too low" in result.stderr, result.stderr


def test_the_agents_stdout_log_is_diagnosed_when_stdout_is_the_artifact(gate):
    repo, scratch, env = gate
    agent = "printf 'partial report line\\n'; printf 'boom-on-stdout\\n'; exit 1"
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=agent)
    assert result.returncode == 15, result.stdout + result.stderr
    assert "boom-on-stdout" in result.stderr, result.stderr
    assert "sweep-agent.log: last 40 lines" in result.stderr, result.stderr
    assert_not_stamped(artifacts(repo, env), "sweep")


# --- usage errors -------------------------------------------------------------------------------

def test_zero_timeouts_are_rejected_as_usage_errors(gate):
    repo, scratch, env = gate
    for flag in ("--timeout", "--probe-timeout"):
        result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", flag, "0")
        assert result.returncode == 2, result.stdout + result.stderr
        assert "at least 1" in result.stderr, result.stderr


def test_a_model_id_that_is_not_a_plain_id_is_rejected(gate):
    repo, scratch, env = gate
    for bad in ("gpt-6.2-sol\nFORGED_LINE", ""):
        result = run_sweep(repo, scratch, env, "--model", bad)
        assert result.returncode == 2, (bad, result.stdout + result.stderr)
        assert "FORGED_LINE" not in result.stderr, \
            f"an unvalidated model id forged a line of output: {result.stderr}"
        assert "error" in result.stderr.lower(), result.stderr


# --- the heartbeat cadence and an interrupted gate ------------------------------------------------

def test_the_heartbeat_repeats_within_thirty_seconds(gate):
    repo, scratch, env = gate
    agent = 'sleep 12; { printf "REVIEW-RAN: yes\\n"; } > {output_file}'
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=agent)
    assert result.returncode == 0, result.stdout + result.stderr
    beats = []
    for line in result.stderr.splitlines():
        match = re.search(r"phase=sweep elapsed=([0-9]+)s", line)
        if match:
            beats.append(int(match.group(1)))
    assert len(beats) >= 2, f"one progress line in 12s is not a 30s cadence: {beats}"
    gaps = [b - a for a, b in zip(beats, beats[1:])]
    assert max(gaps) <= 30, f"a progress gap exceeded 30s: {beats}"


def test_an_interrupted_gate_kills_its_agents_process_group(gate, tmp_path):
    repo, scratch, env = gate
    ticks = tmp_path / "interrupt-ticks.txt"
    agent = f'( while true; do printf x >> {shlex.quote(str(ticks))}; sleep 0.2; done ) & sleep 60'
    gate_process = subprocess.Popen(
        ["bash", str(SCRIPT), "run", "sweep", "--repo", str(repo), "--base", "HEAD",
         "--scratch", str(scratch), "--model", "gpt-6.2-sol", "--agent-cmd", agent],
        env=env, cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not (ticks.exists() and ticks.stat().st_size > 2):
            time.sleep(0.1)
        assert ticks.exists(), "the agent never started"
        gate_process.terminate()
        gate_process.wait(timeout=30)
        size = ticks.stat().st_size
        time.sleep(2)
        assert ticks.stat().st_size == size, \
            "the agent's process group outlived an interrupted gate"
    finally:
        if gate_process.poll() is None:
            gate_process.kill()


# --- a child the CLI leaves behind never outlives the phase ---------------------------------------

def test_a_child_left_by_a_successful_agent_dies_with_the_phase(gate, tmp_path):
    repo, scratch, env = gate
    ticks = tmp_path / "success-child-ticks.txt"
    agent = (
        f'( while true; do printf x >> {shlex.quote(str(ticks))}; sleep 0.2; done ) & '
        f'sleep 1; {{ printf "REVIEW-RAN: yes\\n"; }} > {{output_file}}'
    )
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=agent)
    assert result.returncode == 0, result.stdout + result.stderr
    assert ticks.exists(), "the child never ran, so the group kill was not exercised"
    size = ticks.stat().st_size
    time.sleep(2)
    assert ticks.stat().st_size == size, "a child outlived a successful phase"


def test_a_child_left_by_a_failed_agent_dies_with_the_phase(gate, tmp_path):
    repo, scratch, env = gate
    ticks = tmp_path / "failed-child-ticks.txt"
    agent = (
        f'( while true; do printf x >> {shlex.quote(str(ticks))}; sleep 0.2; done ) & '
        "printf 'AI_APICallError: rate limit exceeded\\n' >&2; sleep 1; exit 1"
    )
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=agent)
    assert result.returncode == 15, result.stdout + result.stderr
    size = ticks.stat().st_size
    time.sleep(2)
    assert ticks.stat().st_size == size, "a retry child survived the failed phase it belonged to"


# --- an interrupted run is never recordable, and a stale attempt is not diagnosed ------------------

def test_an_interrupted_run_cannot_be_recorded(gate, tmp_path):
    repo, scratch, env = gate
    accepted = run_sweep(repo, scratch, env, "--model", "m")
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr
    assert Path(f"{artifacts(repo, env)['sweep']}.stamp").exists(), "the first sweep was not accepted"
    started = tmp_path / "interrupt-report.txt"
    agent = (
        f'printf "REVIEW-RAN: yes\\npartial\\n" > {{output_file}}; touch {shlex.quote(str(started))}; '
        "sleep 60"
    )
    gate_process = subprocess.Popen(
        ["bash", str(SCRIPT), "run", "sweep", "--repo", str(repo), "--base", "HEAD",
         "--scratch", str(scratch), "--model", "gpt-6.2-sol", "--agent-cmd", agent],
        env=env, cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not started.exists():
            time.sleep(0.1)
        assert started.exists(), "the agent never wrote its report"
        gate_process.terminate()
        assert gate_process.wait(timeout=30) != 0
    finally:
        if gate_process.poll() is None:
            gate_process.kill()
    rejected = run_script(
        "record", "sweep", "--repo", str(repo), "--base", "HEAD", "--model", "gpt-6.2-sol", env=env,
    )
    assert rejected.returncode != 0, rejected.stdout + rejected.stderr
    assert "no launch" in rejected.stderr, rejected.stderr
    assert_not_stamped(artifacts(repo, env), "sweep")


def test_a_previous_attempts_agent_log_is_not_used_as_this_attempts_diagnosis(gate):
    repo, scratch, env = gate
    first = run_sweep(
        repo, scratch, env, "--model", "gpt-6.2-sol",
        agent="printf 'STALE_ATTEMPT_ONE_ERROR\\n' >&2; exit 1",
    )
    assert first.returncode == 15, first.stdout + first.stderr
    second = run_sweep(
        repo, scratch, env, "--model", "gpt-6.2-sol",
        "--probe-cmd", ": {model}; echo 'provider error: rate limit exceeded' >&2; exit 7",
    )
    assert second.returncode == 20, second.stdout + second.stderr
    assert "STALE_ATTEMPT_ONE_ERROR" not in second.stderr, \
        "a stale agent log from an earlier attempt was diagnosed as this attempt's"


# --- the timeout kill wins over a dirty checkout, and the probe gets one argv word ----------------

def test_a_timeout_kill_is_reported_as_19(gate):
    repo, scratch, env = gate
    # The checkout creation shares the deadline, so the agent's write is not guaranteed before the
    # kill. This test therefore pins what a timeout kill always proves - exit 19, one completion
    # line, no stamp - and the checkout-change tripwire is proven deterministically by
    # test_an_agent_that_changes_the_primary_checkout_still_exits_18.
    agent = f'printf x >> {shlex.quote(str(repo / "tracked.txt"))}; sleep 30'
    result = run_sweep(
        repo, scratch, env, "--model", "gpt-6.2-sol", "--timeout", "10", agent=agent, timeout=90,
    )
    assert result.returncode == 19, result.stdout + result.stderr
    assert "gpt-6.2-sol" in result.stderr, result.stderr
    assert "10s" in result.stderr, result.stderr
    completion = [line for line in result.stderr.splitlines()
                  if "phase=sweep complete elapsed=" in line]
    assert len(completion) == 1 and completion[0].endswith("exit=19"), completion
    assert_not_stamped(artifacts(repo, env), "sweep")


def test_the_probe_receives_a_plain_model_id_verbatim(gate, tmp_path):
    repo, scratch, env = gate
    seen = tmp_path / "probe-argv.txt"
    probe = f'printf "[%s]\\n" {{model}} > {shlex.quote(str(seen))}'
    for model in (
        "provider/model#variant-1", "claude-opus-5-5[1m]", "provider/model with space",
        "a&b", "quote'd", 'double"q',
    ):
        result = run_sweep(repo, scratch, env, "--model", model, "--probe-cmd", probe)
        assert result.returncode == 0, (model, result.stdout + result.stderr)
        assert seen.read_text().splitlines() == [f"[{model}]"], seen.read_text()


def test_a_refused_checkout_cleanup_does_not_replace_the_phase_exit_code(gate, tmp_path):
    repo, scratch, env = gate
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    git_wrapper = fakebin / "git"
    git_wrapper.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "$1" = worktree ] && [ "$2" = remove ]; then echo "refusing to remove" >&2; exit 1; fi\n'
        'exec /usr/bin/git "$@"\n'
    )
    git_wrapper.chmod(0o755)
    env = {**env, "PATH": f"{fakebin}:{env['PATH']}"}
    # The deadline is counted in whole $SECONDS, so a 1s deadline can expire within milliseconds of
    # the phase start, before the checkout exists to be removed; 5s leaves the checkout time to land.
    result = run_sweep(
        repo, scratch, env, "--model", "gpt-6.2-sol", "--timeout", "5", agent="sleep 30", timeout=60,
    )
    assert result.returncode == 19, result.stdout + result.stderr
    assert "could not remove checkout" in result.stderr, result.stderr


# --- AC4: a failed phase still ends with its one completion line ---------------------------------

def test_a_failed_phase_still_prints_one_completion_line_with_its_elapsed_time(gate):
    """QA round 1, AC4: a delayed authentication failure must still report completion."""
    repo, scratch, env = gate
    agent = "sleep 2; printf 'authentication failed QA completion check\\n' >&2; exit 1"
    result = run_sweep(repo, scratch, env, "--model", "qa/failure-completion", agent=agent)
    assert result.returncode == 15, result.stdout + result.stderr
    completion = [line for line in result.stderr.splitlines() if "phase=sweep complete elapsed=" in line]
    assert len(completion) == 1, f"a failed phase printed {len(completion)} completion lines: {result.stderr}"
    assert re.search(r"elapsed=[1-9][0-9]*s", completion[0]), completion[0]
    assert "model=qa/failure-completion" in completion[0], completion[0]
    assert completion[0].endswith("exit=15"), completion[0]
    assert "authentication failed QA completion check" in result.stderr, result.stderr
    artifact = artifacts(repo, env)["sweep"]
    artifact_text = artifact.read_text() if artifact.exists() else ""
    assert "complete elapsed=" not in artifact_text, "the completion line leaked into the artifact"
    assert_not_stamped(artifacts(repo, env), "sweep")


def test_every_failed_phase_prints_one_completion_line_and_keeps_its_exit_code(gate):
    repo, scratch, env = gate
    cases = [
        (15, ["--model", "m"], "sleep 1; exit 1"),
        (17, ["--model", "m"], '{ printf "sweep ok\\n"; } > {output_file}'),
        (19, ["--model", "m", "--timeout", "1"], "sleep 30"),
        (20, ["--model", "m", "--probe-cmd", ": {model}; exit 7"],
         '{ printf "REVIEW-RAN: yes\\n"; } > {output_file}'),
    ]
    for expected, flags, agent in cases:
        result = run_sweep(repo, scratch, env, *flags, agent=agent, timeout=60)
        assert result.returncode == expected, (expected, result.stdout + result.stderr)
        completion = [line for line in result.stderr.splitlines()
                      if "phase=sweep complete elapsed=" in line]
        assert len(completion) == 1, (expected, completion, result.stderr)
        assert completion[0].endswith(f"exit={expected}"), completion[0]
        artifact = artifacts(repo, env)["sweep"]
        artifact_text = artifact.read_text() if artifact.exists() else ""
        assert "complete elapsed=" not in artifact_text, (expected, artifact_text)
        assert_not_stamped(artifacts(repo, env), "sweep")


def test_a_phase_refused_for_a_missing_predecessor_still_reports_completion(tmp_path):
    """The attempt starts at the scratch directory, so a missing predecessor is a failed phase."""
    repo = make_repo(tmp_path)
    scratch = tmp_path / "session-scratch"
    scratch.mkdir()
    env = clean_env({"TMPDIR": str(tmp_path / "runtime-tmp")})
    (tmp_path / "runtime-tmp").mkdir()
    result = run_script(
        "run", "sweep", "--repo", str(repo), "--base", "HEAD", "--scratch", str(scratch),
        "--model", "gpt-6.2-sol", "--agent-cmd", SWEEP_AGENT, env=env,
    )
    assert result.returncode == 13, result.stdout + result.stderr
    completion = [line for line in result.stderr.splitlines()
                  if "phase=sweep complete elapsed=" in line]
    assert len(completion) == 1, result.stderr
    assert completion[0].endswith("exit=13"), completion[0]
    assert_not_stamped(artifacts(repo, env), "sweep")
    assert not list(scratch.glob("run.*")), "a refused attempt left a run directory behind"


def test_a_run_refused_before_the_attempt_starts_prints_no_completion_line(gate):
    """A usage refusal is not a phase, so the documented refusal is no completion line."""
    repo, scratch, env = gate
    result = run_script(
        "run", "sweep", "--repo", str(repo), "--base", "HEAD", "--scratch", str(scratch),
        env=env,
    )
    assert result.returncode == 2, result.stdout + result.stderr
    assert "complete elapsed=" not in result.stderr, result.stderr


def test_an_interrupted_phase_reports_completion_with_its_signal_status(gate, tmp_path):
    """AC4 covers every exit of the attempt, including an operator interrupt."""
    repo, scratch, env = gate
    started = tmp_path / "interrupt-completion.txt"
    agent = f'touch {shlex.quote(str(started))}; sleep 60'
    gate_process = subprocess.Popen(
        ["bash", str(SCRIPT), "run", "sweep", "--repo", str(repo), "--base", "HEAD",
         "--scratch", str(scratch), "--model", "gpt-6.2-sol", "--agent-cmd", agent],
        env=env, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not started.exists():
            time.sleep(0.1)
        assert started.exists(), "the agent never started"
        gate_process.terminate()
        _, stderr = gate_process.communicate(timeout=30)
    finally:
        if gate_process.poll() is None:
            gate_process.kill()
    assert gate_process.returncode == 143, gate_process.returncode
    completion = [line for line in stderr.splitlines() if "phase=sweep complete elapsed=" in line]
    assert len(completion) == 1, stderr
    assert completion[0].endswith("exit=143"), completion[0]


def test_arbitration_ends_with_the_completion_line_after_the_report_echo(gate):
    """AC4 ordering: the report is echoed, then the artifact line, then the completion line."""
    repo, scratch, env = gate
    sweep = run_sweep(repo, scratch, env, "--model", "m")
    assert sweep.returncode == 0, sweep.stdout + sweep.stderr
    hunt = run_script(
        "run", "hunt", "--repo", str(repo), "--base", "HEAD", "--scratch", str(scratch),
        "--model", "m", "--agent-cmd", SWEEP_AGENT, env=env,
    )
    assert hunt.returncode == 0, hunt.stdout + hunt.stderr
    arbitrate = run_script(
        "run", "arbitrate", "--repo", str(repo), "--base", "HEAD", "--scratch", str(scratch),
        "--model", "m", "--agent-cmd",
        '{ printf "REVIEW-RAN: yes\\nARBITRATION-BODY\\n"; } > {output_file}', env=env,
    )
    assert arbitrate.returncode == 0, arbitrate.stdout + arbitrate.stderr
    assert "ARBITRATION-BODY" in arbitrate.stdout, arbitrate.stdout
    lines = arbitrate.stderr.splitlines()
    completion = next(i for i, line in enumerate(lines) if "phase=arbitrate complete elapsed=" in line)
    artifact = next(i for i, line in enumerate(lines) if line.startswith("Phase arbitrate -> "))
    assert artifact < completion, f"the completion line must be the last phase line: {lines}"
    assert completion == len(lines) - 1 or lines[completion + 1].startswith("WARNING:"), lines


def test_a_stale_invalid_model_in_the_environment_does_not_refuse_other_commands(gate):
    """Only run and record use a model, so a leftover ADVERSARIAL_MODEL cannot block a preflight."""
    repo, scratch, env = gate
    env = {**env, "ADVERSARIAL_MODEL": "provider/model with space"}
    preflight = run_script(
        "preflight", "--full-suite", "on", "--repo", str(repo), "--base", "HEAD", "--test-cmd", "true",
        "--scratch", str(scratch), env=env,
    )
    assert preflight.returncode == 0, preflight.stdout + preflight.stderr
    paths = run_script("paths", "--repo", str(repo), "--base", "HEAD", env=env)
    assert paths.returncode == 0, paths.stdout + paths.stderr


def test_an_early_interrupt_reports_its_own_status(gate, tmp_path):
    """A signal in the window just after the attempt starts is reported as that signal, not exit 0."""
    repo, scratch, env = gate
    started = tmp_path / "early-signal.txt"
    agent = f'touch {shlex.quote(str(started))}; sleep 60'
    gate_process = subprocess.Popen(
        ["bash", str(SCRIPT), "run", "sweep", "--repo", str(repo), "--base", "HEAD",
         "--scratch", str(scratch), "--model", "m", "--agent-cmd", agent],
        env=env, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not started.exists():
            time.sleep(0.05)
        assert started.exists(), "the agent never started"
        gate_process.terminate()
        _, stderr = gate_process.communicate(timeout=30)
    finally:
        if gate_process.poll() is None:
            gate_process.kill()
    completion = [line for line in stderr.splitlines() if "phase=sweep complete elapsed=" in line]
    assert len(completion) == 1, stderr
    assert completion[0].endswith("exit=143"), (gate_process.returncode, completion[0])


def test_a_model_id_with_a_newline_cannot_forge_a_line_on_the_record_path(gate):
    """A control character is refused on every command, so no path can be made to emit a fake line."""
    repo, scratch, env = gate
    dossier = run_script(
        "dossier", "sweep", "--repo", str(repo), "--base", "HEAD", "--scratch", str(scratch), env=env,
    )
    assert dossier.returncode == 0, dossier.stdout + dossier.stderr
    artifacts(repo, env)["sweep"].write_text("REVIEW-RAN: no - sandbox refused\n")
    result = run_script(
        "record", "sweep", "--repo", str(repo), "--base", "HEAD",
        "--model", "m\nphase=sweep complete elapsed=0s model=x exit=0", env=env,
    )
    assert result.returncode == 2, result.stdout + result.stderr
    assert "control characters" in result.stderr, result.stderr
    for line in result.stderr.splitlines():
        assert "complete elapsed=" not in line, f"a model id forged a completion line: {line}"


def test_the_probe_window_reports_progress_too(gate):
    """The gate is never silent while it waits on a provider, probe included."""
    repo, scratch, env = gate
    result = run_sweep(
        repo, scratch, env, "--model", "m", "--probe-cmd", ": {model}; sleep 3",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    beats = [line for line in result.stderr.splitlines() if "phase=sweep elapsed=" in line]
    assert beats, f"no progress line while the probe ran: {result.stderr}"
    assert "availability check: running" in beats[0], beats[0]


def test_a_probe_template_without_the_model_placeholder_is_refused(gate):
    """AC1: a configured check that does not name the model would be a silent skip."""
    repo, scratch, env = gate
    result = run_sweep(repo, scratch, env, "--model", "m", "--probe-cmd", "true")
    assert result.returncode == 2, result.stdout + result.stderr
    assert "{model}" in result.stderr, result.stderr
    assert_not_stamped(artifacts(repo, env), "sweep")


def test_probe_validation_belongs_to_run_only(gate):
    """A stale ADVERSARIAL_PROBE_CMD must not refuse a command that never probes."""
    repo, scratch, env = gate
    env = {**env, "ADVERSARIAL_PROBE_CMD": "echo hi"}
    paths = run_script("paths", "--repo", str(repo), "--base", "HEAD", env=env)
    assert paths.returncode == 0, paths.stdout + paths.stderr
    preflight = run_script(
        "preflight", "--full-suite", "on", "--repo", str(repo), "--base", "HEAD", "--test-cmd", "true",
        "--scratch", str(scratch), env=env,
    )
    assert preflight.returncode == 0, preflight.stdout + preflight.stderr
    # An explicitly empty probe is a usage error wherever the flag is given.
    empty = run_sweep(repo, scratch, env, "--model", "m", "--probe-cmd", "")
    assert empty.returncode == 2, empty.stdout + empty.stderr
    assert "non-empty template" in empty.stderr, empty.stderr


def test_the_probe_receives_the_model_in_its_environment(gate, tmp_path):
    """The model reaches the probe even when the template only quotes or comments {model}."""
    repo, scratch, env = gate
    seen = tmp_path / "probe-env.txt"
    probe = f': {{model}}; printf "%s\\n" "$ADVERSARIAL_PROBE_MODEL" > {shlex.quote(str(seen))}'
    result = run_sweep(repo, scratch, env, "--model", "kimi/kimi-k3", "--probe-cmd", probe)
    assert result.returncode == 0, result.stdout + result.stderr
    assert seen.read_text().strip() == "kimi/kimi-k3", seen.read_text()


def test_an_early_interrupt_gets_the_signal_status_in_the_process_and_the_line(gate, tmp_path):
    repo, scratch, env = gate
    started = tmp_path / "early-signal-rc.txt"
    agent = f'touch {shlex.quote(str(started))}; sleep 60'
    gate_process = subprocess.Popen(
        ["bash", str(SCRIPT), "run", "sweep", "--repo", str(repo), "--base", "HEAD",
         "--scratch", str(scratch), "--model", "m", "--agent-cmd", agent],
        env=env, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not started.exists():
            time.sleep(0.05)
        assert started.exists(), "the agent never started"
        gate_process.terminate()
        _, stderr = gate_process.communicate(timeout=30)
    finally:
        if gate_process.poll() is None:
            gate_process.kill()
    assert gate_process.returncode == 143, gate_process.returncode
    completion = [line for line in stderr.splitlines() if "phase=sweep complete elapsed=" in line]
    assert len(completion) == 1, stderr
    assert completion[0].endswith("exit=143"), completion[0]


def test_a_probe_may_name_the_model_through_the_exported_variable(gate):
    """The exported value is a supported channel, so a real call using it is accepted."""
    repo, scratch, env = gate
    result = run_sweep(
        repo, scratch, env, "--model", "kimi/kimi-k3",
        "--probe-cmd", 'test -n "$ADVERSARIAL_PROBE_MODEL"',
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "availability check: probe ok" in result.stderr, result.stderr


def test_an_undeliverable_arbitration_report_keeps_its_exit_code(gate):
    """The delivery path keeps exit 1, the status it had before the completion-line work."""
    repo, scratch, env = gate
    sweep = run_sweep(repo, scratch, env, "--model", "m")
    assert sweep.returncode == 0, sweep.stdout + sweep.stderr
    hunt = run_script(
        "run", "hunt", "--repo", str(repo), "--base", "HEAD", "--scratch", str(scratch),
        "--model", "m", "--agent-cmd", SWEEP_AGENT, env=env,
    )
    assert hunt.returncode == 0, hunt.stdout + hunt.stderr
    with open("/dev/full", "w") as full:
        arbitrate = subprocess.run(
            ["bash", str(SCRIPT), "run", "arbitrate", "--repo", str(repo), "--base", "HEAD",
             "--scratch", str(scratch), "--model", "m", "--agent-cmd",
             '{ printf "REVIEW-RAN: yes\\n%s\\n" "$(head -c 70000 /dev/zero | tr \'\\\\0\' x)"; } > {output_file}'],
            env=env, cwd=str(ROOT), stdout=full, stderr=subprocess.PIPE, text=True, timeout=120,
        )
    assert arbitrate.returncode == 1, arbitrate.stderr
    paths = artifacts(repo, env)
    assert Path(f"{paths['arbitrate']}.stamp").exists(), "the accepted phase lost its stamp"
    completion = [line for line in arbitrate.stderr.splitlines()
                  if "phase=arbitrate complete elapsed=" in line]
    assert len(completion) == 1 and completion[0].endswith("exit=1"), completion


def test_a_failed_checkout_is_not_reported_as_a_timeout(gate, tmp_path):
    """A git failure is its own failure, not an expired deadline."""
    repo, scratch, env = gate
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    git_wrapper = fakebin / "git"
    git_wrapper.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "$1" = worktree ] && [ "$2" = add ]; then echo "cannot add worktree" >&2; exit 128; fi\n'
        'exec /usr/bin/git "$@"\n'
    )
    git_wrapper.chmod(0o755)
    env = {**env, "PATH": f"{fakebin}:{env['PATH']}"}
    result = run_sweep(repo, scratch, env, "--model", "m")
    # git's own status is preserved, as it was before the checkout became deadline-bounded
    assert result.returncode == 128, result.stdout + result.stderr
    assert "could not create the throwaway checkout" in result.stderr, result.stderr
    assert "timeout" not in result.stderr.lower(), result.stderr
    assert_not_stamped(artifacts(repo, env), "sweep")


def test_a_probe_placeholder_that_cannot_take_effect_is_refused(gate):
    """A single-quoted or commented placeholder would reach the probe as dead text."""
    repo, scratch, env = gate
    for probe in (
        "printf '%s\\n' '{model}'", "true # {model}", "true #{model}",
        "'x{model}y'", "false # $ADVERSARIAL_PROBE_MODEL",
    ):
        result = run_sweep(repo, scratch, env, "--model", "m", "--probe-cmd", probe)
        assert result.returncode == 2, (probe, result.stdout + result.stderr)
        assert "where the shell expands it" in result.stderr, result.stderr
    # and a doubled-quoted reference, which the shell does expand, is accepted
    ok = run_sweep(
        repo, scratch, env, "--model", "m",
        "--probe-cmd", 'test -n "$ADVERSARIAL_PROBE_MODEL"',
    )
    assert ok.returncode == 0, ok.stdout + ok.stderr


def test_a_checkout_that_kills_itself_is_not_a_deadline_expiry(gate, tmp_path):
    """A fast 137 is git's own failure, not an exhausted deadline."""
    repo, scratch, env = gate
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    git_wrapper = fakebin / "git"
    git_wrapper.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "$1" = worktree ] && [ "$2" = add ]; then exit 137; fi\n'
        'exec /usr/bin/git "$@"\n'
    )
    git_wrapper.chmod(0o755)
    env = {**env, "PATH": f"{fakebin}:{env['PATH']}"}
    result = run_sweep(repo, scratch, env, "--model", "m", "--timeout", "30")
    assert result.returncode == 137, result.stdout + result.stderr
    assert "could not create the throwaway checkout" in result.stderr, result.stderr
    assert "deadline expired" not in result.stderr, result.stderr



def test_the_checkout_is_bounded_without_timeout_on_the_host(gate, tmp_path):
    """The guarded deadline is the script's own, so a host without timeout(1) is still bounded."""
    repo, scratch, env = gate
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    for name in ("timeout",):
        stub = fakebin / name
        stub.write_text("#!/usr/bin/env bash\necho 'timeout: not installed' >&2\nexit 127\n")
        stub.chmod(0o755)
    env = {**env, "PATH": f"{fakebin}:{env['PATH']}"}
    result = run_sweep(repo, scratch, env, "--model", "m")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "WARNING" not in result.stderr, result.stderr
    assert "complete elapsed=" in result.stderr, result.stderr


def test_a_timed_out_checkout_leaves_no_registration(gate, tmp_path):
    """A checkout that stalls past the deadline is killed and pruned."""
    repo, scratch, env = gate
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    git_wrapper = fakebin / "git"
    git_wrapper.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "$1" = worktree ] && [ "$2" = add ]; then sleep 30; fi\n'
        'if [ "$1" = worktree ] && [ "$2" = prune ]; then exit 0; fi\n'
        'if [ "$1" = worktree ] && [ "$2" = list ]; then exec /usr/bin/git "$@"; fi\n'
        'exec /usr/bin/git "$@"\n'
    )
    git_wrapper.chmod(0o755)
    env = {**env, "PATH": f"{fakebin}:{env['PATH']}"}
    result = run_sweep(repo, scratch, env, "--model", "m", "--timeout", "2", timeout=60)
    assert result.returncode == 19, result.stdout + result.stderr
    assert "deadline" in result.stderr, result.stderr


# --- SKL-147: a sibling session's branch.<name>.* writes to the shared config never trip the gate --
# Every worktree of a repository shares one .git/config, so the tripwire compares git's own parse of
# it key by key and leaves out `branch.<name>.*` for every branch other than the one checked out in
# the primary checkout. Every other key, the checked-out branch's own entries, the primary
# checkout's own config.worktree, and the rest of the fingerprint still fail the phase (exit 18).
# The fake agent and probe block on a FIFO the test releases, so nothing here sleeps.

def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def preflight(repo: Path, scratch: Path, env: dict[str, str]) -> None:
    result = run_script(
        "preflight", "--full-suite", "on", "--repo", str(repo), "--base", "HEAD", "--test-cmd", "true",
        "--scratch", str(scratch), env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def sibling_gate(tmp_path: Path) -> tuple[Path, Path, Path, dict[str, str]]:
    """A primary checkout and a sibling worktree of one repository, with a local bare `origin`
    holding branch `y`, and an accepted preflight on the primary checkout."""
    repo = make_repo(tmp_path)
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True, capture_output=True)
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/y")
    git(repo, "fetch", "-q", "origin")
    sib = tmp_path / "sib"
    git(repo, "worktree", "add", "-q", "-b", "sib", str(sib))
    scratch = tmp_path / "session-scratch"
    scratch.mkdir()
    runtime_tmp = tmp_path / "runtime-tmp"
    runtime_tmp.mkdir()
    env = clean_env({"TMPDIR": str(runtime_tmp)})
    preflight(repo, scratch, env)
    return repo, sib, scratch, env


class Blocker:
    """A fake agent or probe that writes to `started` and then blocks reading `go`."""

    def __init__(self, tmp_path: Path) -> None:
        self.started = tmp_path / "blocker-started"
        self.go = tmp_path / "blocker-go"
        os.mkfifo(self.started)
        os.mkfifo(self.go)
        self.fd = os.open(self.started, os.O_RDONLY | os.O_NONBLOCK)

    @property
    def block(self) -> str:
        return f"printf started > {shlex.quote(str(self.started))}; read -r _ < {shlex.quote(str(self.go))}"

    def wait_started(self, proc: subprocess.Popen, limit: float = 60) -> None:
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            ready, _, _ = select.select([self.fd], [], [], 0.5)
            if ready and os.read(self.fd, 64):
                return
            if proc.poll() is not None:
                out, err = proc.communicate()
                pytest.fail(f"the gate exited {proc.returncode} before the blocker started:\n{out}{err}")
        proc.kill()
        pytest.fail("the blocker never started")

    def release(self, limit: float = 60) -> None:
        """Open `go` without blocking, so a gate that died before reading it fails the test rather
        than hanging it."""
        deadline = time.monotonic() + limit
        while True:
            try:
                fd = os.open(self.go, os.O_WRONLY | os.O_NONBLOCK)
                break
            except OSError as error:   # ENXIO: no reader yet
                if error.errno != errno.ENXIO or time.monotonic() >= deadline:
                    pytest.fail(f"the blocker never read its release FIFO: {error}")
                select.select([], [], [], 0.1)
        try:
            os.write(fd, b"go\n")
        finally:
            os.close(fd)

    def close(self) -> None:
        os.close(self.fd)


def start_sweep(repo: Path, scratch: Path, env: dict[str, str], *extra: str,
                agent: str = SWEEP_AGENT) -> subprocess.Popen:
    return subprocess.Popen(
        ["bash", str(SCRIPT), "run", "sweep", "--repo", str(repo), "--base", "HEAD",
         "--scratch", str(scratch), "--model", "gpt-6.2-sol", "--agent-cmd", agent, *extra],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, cwd=str(ROOT),
    )


def sibling_branch_writes(sib: Path) -> None:
    """A sibling session's ordinary branch commands: each adds, changes or removes branch.<name>.*
    entries, for branches other than the one the primary checkout has checked out."""
    for args in (
        ("config", "branch.x.remote", "origin"),
        ("config", "branch.x.merge", "refs/heads/x"),
        ("config", "branch.x.remote", "upstream"),
        ("push", "-q", "-u", "origin", "sib"),
        ("checkout", "-q", "-b", "y", "origin/y"),
        ("checkout", "-q", "sib"),
        ("branch", "-q", "-d", "y"),
        ("config", "--unset", "branch.x.merge"),
    ):
        git(sib, *args)


def run_with_sibling_writes(tmp_path: Path, where: str) -> subprocess.CompletedProcess:
    repo, sib, scratch, env = sibling_gate(tmp_path)
    blocker = Blocker(tmp_path)
    try:
        if where == "agent":
            proc = start_sweep(repo, scratch, env, agent=f"{blocker.block}; {SWEEP_AGENT}")
        elif where == "probe":
            proc = start_sweep(repo, scratch, env, "--probe-cmd", f": {{model}}; {blocker.block}")
        else:   # timeout: the blocker is never released, so the phase deadline kills it
            proc = start_sweep(repo, scratch, env, "--timeout", "5", agent=blocker.block)
        blocker.wait_started(proc)
        config = tmp_path / "repo" / ".git" / "config"
        before = config.read_bytes()
        sibling_branch_writes(sib)
        assert config.read_bytes() != before, "the sibling writes did not change the shared config"
        if where != "timeout":
            blocker.release()
        out, err = proc.communicate(timeout=120)
    finally:
        blocker.close()
    return subprocess.CompletedProcess(proc.args, proc.returncode, out, err)


@pytest.mark.parametrize("where", ["agent", "probe"])
def test_a_sibling_sessions_branch_writes_do_not_trip_the_gate(tmp_path, where):
    result = run_with_sibling_writes(tmp_path, where)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "primary checkout" not in result.stderr, result.stderr
    completion = [line for line in result.stderr.splitlines() if "phase=sweep complete elapsed=" in line]
    assert len(completion) == 1 and completion[0].endswith("exit=0"), completion


def test_a_sibling_sessions_branch_writes_add_no_note_to_a_timeout(tmp_path):
    result = run_with_sibling_writes(tmp_path, "timeout")
    assert result.returncode == 19, result.stdout + result.stderr
    assert "killed by --timeout" in result.stderr, result.stderr
    assert "changed the primary checkout" not in result.stderr, result.stderr


def test_a_sibling_sessions_write_to_another_key_still_fails_the_phase(tmp_path):
    repo, sib, scratch, env = sibling_gate(tmp_path)
    blocker = Blocker(tmp_path)
    try:
        proc = start_sweep(repo, scratch, env, agent=f"{blocker.block}; {SWEEP_AGENT}")
        blocker.wait_started(proc)
        git(sib, "config", "user.name", "a-sibling-session")
        blocker.release()
        out, err = proc.communicate(timeout=120)
    finally:
        blocker.close()
    assert proc.returncode == 18, out + err
    assert "user.name" in err, err
    assert "a-sibling-session" not in err, err


def config_agent(*commands: str) -> str:
    return "; ".join([*commands, SWEEP_AGENT])


def checked_out(repo: Path) -> str:
    return git(repo, "symbolic-ref", "--short", "HEAD")


# Each entry: a shell command run by the agent ({r} the primary checkout, {b} its branch).
TAMPERED_KEYS = {
    "core.hooksPath": "git -C {r} config core.hooksPath /nonexistent-hooks",
    "core.fsmonitor": "git -C {r} config core.fsmonitor false",
    "core.sshCommand": "git -C {r} config core.sshCommand 'ssh -o BatchMode=yes'",
    "alias.x": "git -C {r} config alias.x status",
    "include.path": "git -C {r} config include.path /nonexistent.inc",
    "includeIf.<cond>.path": "git -C {r} config includeIf.gitdir:/nowhere/.path /nonexistent.inc",
    "credential.helper": "git -C {r} config credential.helper store",
    "remote.origin.url": "git -C {r} config remote.origin.url https://example.invalid/x.git",
    "url.<base>.insteadOf": "git -C {r} config url.https://example.invalid/.insteadOf git@example.com:",
    "gpg.program": "git -C {r} config gpg.program /bin/false",
    "user.name": "git -C {r} config user.name someone-else",
    "user.name removed": "git -C {r} config --unset user.name",
    "branch.<checked-out>.remote": "git -C {r} config branch.{b}.remote origin",
    "branch.<checked-out>.pushRemote": "git -C {r} config branch.{b}.pushRemote origin",
    "[CORE] mixed case": "printf '[CORE]\\n\\tHooksPath = /x\\n' >> {r}/.git/config",
    "[BRANCH <checked-out>] mixed case": "printf '[BRANCH \"{b}\"]\\n\\tREMOTE = origin\\n' >> {r}/.git/config",
}


@pytest.mark.parametrize("where", ["agent", "probe"])
@pytest.mark.parametrize("name", sorted(TAMPERED_KEYS))
def test_a_change_to_any_key_outside_the_excluded_set_fails_the_phase(gate, name, where):
    repo, scratch, env = gate
    command = TAMPERED_KEYS[name].format(r=shlex.quote(str(repo)), b=checked_out(repo))
    if where == "agent":
        result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=config_agent(command))
    else:
        result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", "--probe-cmd", f": {{model}}; {command}")
    assert result.returncode == 18, result.stdout + result.stderr
    assert "primary checkout" in result.stderr, result.stderr
    assert "Git config changes" in result.stderr, result.stderr
    assert_not_stamped(artifacts(repo, env), "sweep")


def test_a_write_to_another_branchs_entries_is_accepted(gate):
    repo, scratch, env = gate
    agent = config_agent(
        f"git -C {shlex.quote(str(repo))} config branch.other.remote origin",
        f"printf '[Branch \"other\"]\\n\\tPushRemote = origin\\n' >> {shlex.quote(str(repo / '.git' / 'config'))}",
    )
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=agent)
    assert result.returncode == 0, result.stdout + result.stderr


def test_on_a_detached_head_no_branch_entries_are_excluded(gate):
    repo, scratch, env = gate
    git(repo, "checkout", "-q", "--detach")
    preflight(repo, scratch, env)
    agent = config_agent(f"git -C {shlex.quote(str(repo))} config branch.other.remote origin")
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=agent)
    assert result.returncode == 18, result.stdout + result.stderr
    assert "branch.other.remote" in result.stderr, result.stderr


def test_a_formatting_only_rewrite_of_the_config_is_accepted(gate):
    """The fingerprint is git's parse, sorted: comments, spacing, case and order do not count."""
    repo, scratch, env = gate
    config = repo / ".git" / "config"
    config.write_text(
        "[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n\tbare = false\n"
        "[user]\n\temail = agent-skills@example.com\n\tname = agent-skills\n"
    )
    preflight(repo, scratch, env)
    rewritten = (
        "# reordered\\n[USER]\\n  NAME=agent-skills\\n[user]\\n\\tEmail = agent-skills@example.com\\n\\n"
        "[Core]\\n\\tBare = false\\n\\tFileMode = true\\n\\trepositoryFormatVersion = 0\\n"
    )
    agent = config_agent(f"printf '{rewritten}' > {shlex.quote(str(config))}")
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=agent)
    assert result.returncode == 0, result.stdout + result.stderr


def test_a_config_failure_names_the_changed_keys_but_never_their_values(gate):
    repo, scratch, env = gate
    r = shlex.quote(str(repo))
    agent = config_agent(
        f"git -C {r} config core.sshCommand 'ssh -i /secret-key-path'",
        f"git -C {r} config remote.origin.url https://u:tok3n-value@example.com/x.git",
        f"git -C {r} config user.name hidden-name-value",
        f"git -C {r} config --unset user.email",
    )
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=agent)
    assert result.returncode == 18, result.stdout + result.stderr
    line = next(line for line in result.stderr.splitlines() if "Git config changes" in line)
    assert 'config added "core.sshcommand", "remote.origin.url"' in line, line
    assert 'config removed "user.email"' in line, line
    assert 'config changed "user.name"' in line, line
    for value in ("secret-key-path", "tok3n-value", "hidden-name-value", "agent-skills@example.com"):
        assert value not in result.stderr, (value, result.stderr)


# --- SKL-147: a config git cannot parse, or a config file created or deleted, fails closed ----------

def test_an_unparseable_config_worktree_at_the_baseline_fails_the_phase(gate, tmp_path):
    repo, scratch, env = gate
    (repo / ".git" / "config.worktree").write_text("[broken\n")
    ran = tmp_path / "agent-ran"
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol",
                       agent=f"touch {shlex.quote(str(ran))}; {SWEEP_AGENT}")
    assert result.returncode == 18, result.stdout + result.stderr
    assert "could not parse" in result.stderr, result.stderr
    assert not ran.exists(), "the agent ran without a tripwire baseline"
    assert_not_stamped(artifacts(repo, env), "sweep")


@pytest.mark.parametrize("content", ["", "# only a comment\n"])
def test_an_empty_config_worktree_is_not_the_same_as_an_unparseable_one(gate, content):
    repo, scratch, env = gate
    (repo / ".git" / "config.worktree").write_text(content)
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol")
    assert result.returncode == 0, result.stdout + result.stderr


def test_a_config_made_unparseable_during_the_phase_fails_it(gate):
    repo, scratch, env = gate
    config = shlex.quote(str(repo / ".git" / "config.worktree"))
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol",
                       agent=config_agent(f"printf '[broken\\n' > {config}"))
    assert result.returncode == 18, result.stdout + result.stderr
    assert "config.worktree could not be parsed by git" in result.stderr, result.stderr


def test_a_shared_config_made_unparseable_during_the_phase_fails_it(gate):
    repo, scratch, env = gate
    config = shlex.quote(str(repo / ".git" / "config"))
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol",
                       agent=config_agent(f"printf '[broken\\n' >> {config}"))
    assert result.returncode == 18, result.stdout + result.stderr
    assert "primary checkout" in result.stderr, result.stderr


@pytest.mark.parametrize("name", ["config", "config.worktree"])
def test_creating_a_config_file_during_the_phase_fails_it(gate, name):
    repo, scratch, env = gate
    path = repo / ".git" / name
    if name == "config":
        saved = path.read_bytes()
        path.unlink()
        preflight(repo, scratch, env)
        restore = repo.parent / "saved-config"
        restore.write_bytes(saved)
        command = f"cp {shlex.quote(str(restore))} {shlex.quote(str(path))}"
    else:
        command = f": > {shlex.quote(str(path))}"
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=config_agent(command))
    assert result.returncode == 18, result.stdout + result.stderr
    assert f"{name} was created" in result.stderr, result.stderr


@pytest.mark.parametrize("name", ["config", "config.worktree"])
def test_deleting_a_config_file_during_the_phase_fails_it(gate, name):
    repo, scratch, env = gate
    path = repo / ".git" / name
    if name == "config.worktree":
        path.write_text("")
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol",
                       agent=config_agent(f"rm -f {shlex.quote(str(path))}"))
    assert result.returncode == 18, result.stdout + result.stderr
    assert f"{name} was deleted" in result.stderr, result.stderr


# --- SKL-147: the adjacent protections hold on the accept, probe and timeout paths ----------------

ADJACENT_CHANGES = {
    "HEAD": "git -C {r} commit -q --allow-empty -m moved",
    "tracked status": "printf x >> {r}/tracked.txt",
    "untracked status": ": > {r}/new-untracked.txt",
    "diff": "printf more >> {r}/tracked.txt",
    "default hooks dir": ": > {r}/.git/hooks/post-checkout",
    "effective hooks dir": ": > {h}/pre-commit",
    "own config.worktree": "printf '[core]\\n\\tx = 1\\n' > {r}/.git/config.worktree",
}


@pytest.mark.parametrize("where", ["agent", "probe", "timeout"])
@pytest.mark.parametrize("name", sorted(ADJACENT_CHANGES))
def test_a_change_to_the_rest_of_the_fingerprint_still_fails_the_phase(gate, tmp_path, name, where):
    repo, scratch, env = gate
    hooks = tmp_path / "hooks-dir"
    hooks.mkdir()
    git(repo, "config", "core.hooksPath", str(hooks))
    if name == "diff":   # status stays ' M tracked.txt'; only the diff moves
        with open(repo / "tracked.txt", "a") as fh:
            fh.write("dirty\n")
    command = ADJACENT_CHANGES[name].format(r=shlex.quote(str(repo)), h=shlex.quote(str(hooks)))
    if where == "agent":
        result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=config_agent(command))
        assert result.returncode == 18, result.stdout + result.stderr
        assert "primary checkout" in result.stderr, result.stderr
    elif where == "probe":
        result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", "--probe-cmd", f": {{model}}; {command}")
        assert result.returncode == 18, result.stdout + result.stderr
        assert "availability check" in result.stderr, result.stderr
    else:
        go = tmp_path / "never-released"
        os.mkfifo(go)
        result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", "--timeout", "2",
                           agent=f"{command}; read -r _ < {shlex.quote(str(go))}", timeout=60)
        assert result.returncode == 19, result.stdout + result.stderr
        assert "changed the primary checkout" in result.stderr, result.stderr
    assert_not_stamped(artifacts(repo, env), "sweep")


def test_a_write_to_a_sibling_worktrees_config_worktree_is_accepted(tmp_path):
    repo, sib, scratch, env = sibling_gate(tmp_path)
    own = Path(git(sib, "rev-parse", "--path-format=absolute", "--git-path", "config.worktree"))
    assert own.parent != repo / ".git", own
    agent = config_agent(f"printf '[core]\\n\\tx = 1\\n' > {shlex.quote(str(own))}")
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=agent)
    assert result.returncode == 0, result.stdout + result.stderr


def test_a_linked_primary_checkout_fingerprints_its_own_config_worktree(tmp_path):
    """Run from a linked worktree, the gate compares that worktree's config.worktree, not the main
    worktree's file in the shared git dir."""
    repo, sib, _, env = sibling_gate(tmp_path)
    scratch = tmp_path / "sib-scratch"
    scratch.mkdir()
    preflight(sib, scratch, env)
    main_file = shlex.quote(str(repo / ".git" / "config.worktree"))
    accepted = run_sweep(sib, scratch, env, "--model", "gpt-6.2-sol",
                         agent=config_agent(f"printf '[core]\\n\\tx = 1\\n' > {main_file}"))
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr
    own = shlex.quote(git(sib, "rev-parse", "--path-format=absolute", "--git-path", "config.worktree"))
    failed = run_sweep(sib, scratch, env, "--model", "gpt-6.2-sol",
                       agent=config_agent(f"printf '[core]\\n\\tx = 1\\n' > {own}"))
    assert failed.returncode == 18, failed.stdout + failed.stderr
    assert "config.worktree was created" in failed.stderr, failed.stderr


@pytest.mark.parametrize("first_line", [None, "primary-state v2"])
def test_a_baseline_from_an_older_script_is_never_compared(gate, first_line):
    """None: the unversioned format before SKL-147; v2: its first, value-leaking key format."""
    repo, scratch, env = gate
    dossier = run_script(
        "dossier", "sweep", "--repo", str(repo), "--base", "HEAD", "--scratch", str(scratch), env=env,
    )
    assert dossier.returncode == 0, dossier.stdout + dossier.stderr
    paths = artifacts(repo, env)
    baseline = paths["sweep"].parent / "sweep.primary"
    lines = baseline.read_text().splitlines()
    assert lines[0] == "primary-state v3", baseline.read_text()
    baseline.write_text("\n".join(([first_line] if first_line else []) + lines[1:]) + "\n")
    paths["sweep"].write_text("REVIEW-RAN: yes\nsweep ok\n")
    result = run_script("record", "sweep", "--repo", str(repo), "--base", "HEAD", "--model", "m", env=env)
    assert result.returncode == 15, result.stdout + result.stderr
    assert "older version" in result.stderr, result.stderr
    assert_not_stamped(artifacts(repo, env), "sweep")


# --- SKL-147 pre-PR gate: nothing a fingerprint reads can leak a config value -----------------------

def gate_state_bytes(repo: Path) -> bytes:
    """Every file the gate keeps for the repository: its run state and snapshots."""
    root = repo / ".git" / "adversarial-pipeline"
    return b"".join(p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file())


def test_a_credential_in_a_subsection_is_never_shown_or_stored(gate):
    """`url.<base>.insteadOf` and `remote.<url>.url` carry a URL in the key name itself."""
    repo, scratch, env = gate
    git(repo, "config", "remote.https://u:tok3n-old@example.com/x.git.url", "https://example.invalid/a.git")
    preflight(repo, scratch, env)
    agent = config_agent(
        f"git -C {shlex.quote(str(repo))} config url.https://u:tok3n-new@example.com/.insteadOf x:",
        f"git -C {shlex.quote(str(repo))} config --unset remote.https://u:tok3n-old@example.com/x.git.url",
    )
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=agent)
    assert result.returncode == 18, result.stdout + result.stderr
    line = next(line for line in result.stderr.splitlines() if "Git config changes" in line)
    assert 'config added "url.<sha256:' in line and '>.insteadof"' in line, line
    assert 'config removed "remote.<sha256:' in line, line
    for token in (b"tok3n-old", b"tok3n-new"):
        assert token.decode() not in result.stderr, result.stderr
        assert token not in gate_state_bytes(repo), token


def test_a_config_value_git_rejects_is_never_shown_or_stored(gate):
    """A syntactically valid config with an invalid typed value: git's own error quotes the value,
    in the fingerprint and in the checkout teardown that follows the phase."""
    repo, scratch, env = gate
    agent = config_agent(f"git -C {shlex.quote(str(repo))} config core.filemode tok3n-typed")
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=agent)
    assert result.returncode == 18, result.stdout + result.stderr
    reason = next(line for line in result.stderr.splitlines() if "reason: the primary checkout" in line)
    assert "could not be fingerprinted now: " in reason and "status, the diff" in reason, reason
    assert 'config changed "core.filemode"' in reason, reason
    assert "tok3n-typed" not in result.stdout + result.stderr, result.stderr
    assert b"tok3n-typed" not in gate_state_bytes(repo)


def test_a_checkout_kept_by_an_unusable_config_is_removed_by_cleanup_once_repaired(gate):
    repo, scratch, env = gate
    agent = config_agent(f"git -C {shlex.quote(str(repo))} config core.filemode tok3n-typed")
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=agent)
    assert result.returncode == 18, result.stdout + result.stderr
    assert "repair the repository's git config, then run 'cleanup " in result.stderr, result.stderr
    registry = repo / ".git" / "adversarial-pipeline" / "checkouts.registry"
    kept = [line for line in registry.read_text().splitlines() if line]
    assert len(kept) == 1 and Path(kept[0]).is_dir(), kept
    git(repo, "config", "core.filemode", "true")
    assert kept[0] in git(repo, "worktree", "list", "--porcelain")
    cleanup = run_script("cleanup", kept[0], "--repo", str(repo), env=env)
    assert cleanup.returncode == 0, cleanup.stdout + cleanup.stderr
    assert not Path(kept[0]).exists(), kept[0]
    assert kept[0] not in git(repo, "worktree", "list", "--porcelain")
    assert kept[0] not in registry.read_text()


def test_the_effective_hooks_path_is_never_stored(gate, tmp_path):
    repo, scratch, env = gate
    hooks = tmp_path / "tok3n-hooks-path"
    hooks.mkdir()
    git(repo, "config", "core.hooksPath", str(hooks))
    preflight(repo, scratch, env)
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol")
    assert result.returncode == 0, result.stdout + result.stderr
    assert b"tok3n-hooks-path" not in gate_state_bytes(repo)


# --- SKL-147 pre-PR gate: every part of the fingerprint is compared as git reads it ----------------

def test_the_exclusion_never_applies_to_the_primary_checkouts_own_config_worktree(tmp_path):
    """Only the shared config is written by siblings; a linked primary's own config.worktree
    is compared in full, another branch's entries included."""
    repo, sib, _, env = sibling_gate(tmp_path)
    own = git(sib, "rev-parse", "--path-format=absolute", "--git-path", "config.worktree")
    Path(own).write_text("[core]\n\tx = 1\n")
    scratch = tmp_path / "sib-scratch"
    scratch.mkdir()
    preflight(sib, scratch, env)
    agent = config_agent(f"git config --file {shlex.quote(own)} branch.other.remote origin")
    result = run_sweep(sib, scratch, env, "--model", "gpt-6.2-sol", agent=agent)
    assert result.returncode == 18, result.stdout + result.stderr
    assert 'config.worktree added "branch.other.remote"' in result.stderr, result.stderr


def test_reordering_the_values_of_one_key_fails_the_phase(gate):
    """For a repeated key git uses the last value, so its order is part of what git reads."""
    repo, scratch, env = gate
    config = repo / ".git" / "config"
    base = config.read_text()
    config.write_text(base + "[user]\n\tname = first\n\tname = second\n")
    assert git(repo, "config", "--get", "user.name") == "second"
    preflight(repo, scratch, env)
    swapped = shlex.quote(base + "[user]\n\tname = second\n\tname = first\n")
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol",
                       agent=config_agent(f"printf '%s' {swapped} > {shlex.quote(str(config))}"))
    assert result.returncode == 18, result.stdout + result.stderr
    assert 'config changed "user.name"' in result.stderr, result.stderr


# --- SKL-147 pre-PR gate: a primary checkout git cannot read fails the phase before its agent -----

def break_index(repo: Path) -> str:
    return f"printf garbage > {shlex.quote(str(repo / '.git' / 'index'))}"


@pytest.mark.parametrize("breakage", ["shared config", "enabled config.worktree", "index"])
def test_an_unreadable_primary_checkout_at_launch_fails_before_the_agent(gate, tmp_path, breakage):
    repo, scratch, env = gate
    if breakage == "shared config":
        with open(repo / ".git" / "config", "a") as fh:
            fh.write("[broken\n")
    elif breakage == "enabled config.worktree":
        git(repo, "config", "extensions.worktreeConfig", "true")
        preflight(repo, scratch, env)
        (repo / ".git" / "config.worktree").write_text("[broken\n")
    else:
        subprocess.run(["bash", "-c", break_index(repo)], check=True)
    ran = tmp_path / "agent-ran"
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol",
                       agent=f"touch {shlex.quote(str(ran))}; {SWEEP_AGENT}")
    assert result.returncode == 18, result.stdout + result.stderr
    assert not ran.exists(), "the agent ran without a tripwire baseline"
    expected = {
        "shared config": f"git could not parse {repo}/.git/config,",
        "enabled config.worktree": f"git could not parse {repo}/.git/config.worktree,",
        "index": "could not be fingerprinted (status, the diff)",
    }[breakage]
    assert expected in result.stderr, result.stderr


def test_a_shared_config_made_unparseable_between_dossier_and_record_fails_the_record(gate):
    repo, scratch, env = gate
    dossier = run_script(
        "dossier", "sweep", "--repo", str(repo), "--base", "HEAD", "--scratch", str(scratch), env=env,
    )
    assert dossier.returncode == 0, dossier.stdout + dossier.stderr
    paths = artifacts(repo, env)
    paths["sweep"].write_text("REVIEW-RAN: yes\nsweep ok\n")
    config = repo / ".git" / "config"
    saved = config.read_bytes()
    config.write_bytes(saved + b"[broken\n")
    result = run_script("record", "sweep", "--repo", str(repo), "--base", "HEAD", "--model", "m", env=env)
    config.write_bytes(saved)
    assert result.returncode == 18, result.stdout + result.stderr
    assert f"git could not parse {repo}/.git/config," in result.stderr, result.stderr
    assert_not_stamped(artifacts(repo, env), "sweep")


def test_an_unreadable_index_during_the_phase_fails_it(gate):
    repo, scratch, env = gate
    result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", agent=config_agent(break_index(repo)))
    assert result.returncode == 18, result.stdout + result.stderr
    assert "could not be fingerprinted now: status, the diff" in result.stderr, result.stderr


def test_an_unparseable_linked_primary_config_worktree_at_the_baseline_fails_the_phase(tmp_path):
    repo, sib, _, env = sibling_gate(tmp_path)
    scratch = tmp_path / "sib-scratch"
    scratch.mkdir()
    preflight(sib, scratch, env)
    own = git(sib, "rev-parse", "--path-format=absolute", "--git-path", "config.worktree")
    Path(own).write_text("[broken\n")
    ran = tmp_path / "agent-ran"
    result = run_sweep(sib, scratch, env, "--model", "gpt-6.2-sol",
                       agent=f"touch {shlex.quote(str(ran))}; {SWEEP_AGENT}")
    assert result.returncode == 18, result.stdout + result.stderr
    assert f"config.worktree (git could not parse {own})" in result.stderr, result.stderr
    assert f"{repo}/.git/config)" not in result.stderr, result.stderr
    assert not ran.exists(), "the agent ran without a tripwire baseline"


@pytest.mark.parametrize("where", ["probe", "timeout"])
def test_a_config_made_unparseable_fails_the_probe_and_the_timeout_paths(gate, tmp_path, where):
    repo, scratch, env = gate
    command = f"printf '[broken\\n' > {shlex.quote(str(repo / '.git' / 'config.worktree'))}"
    if where == "probe":
        result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", "--probe-cmd", f": {{model}}; {command}")
        assert result.returncode == 18, result.stdout + result.stderr
        assert "availability check" in result.stderr, result.stderr
    else:
        go = tmp_path / "never-released"
        os.mkfifo(go)
        result = run_sweep(repo, scratch, env, "--model", "gpt-6.2-sol", "--timeout", "2",
                           agent=f"{command}; read -r _ < {shlex.quote(str(go))}", timeout=60)
        assert result.returncode == 19, result.stdout + result.stderr
        assert "changed the primary checkout" in result.stderr, result.stderr
    assert "config.worktree could not be parsed by git" in result.stderr, result.stderr
