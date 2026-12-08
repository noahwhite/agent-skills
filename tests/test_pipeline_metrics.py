"""SKL-124: the pre-PR gate records a row and the duration of every phase launch it runs.

The Metrics section of the pipeline skill binds the shared metrics reference to the gate: one
row per phase launch, in launch order, timed by the session driving the gate, closed by the
shared-format summary in the gate's closing report. The text contracts pin each rule as an
exact phrase, one named test per guarded phrase, so deleting a phrase fails exactly the test
that names it. The stubbed-agent tests drive the documented record commands around real
pipeline launches in a throwaway repository, following tests/test_pipeline_scratch.py.
"""

import os
import re
import shlex
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "adversarial-review-pipeline" / "scripts" / "run-adversarial-pipeline.sh"
SKILL = ROOT / "skills" / "adversarial-review-pipeline" / "SKILL.md"
VENDORED = ROOT / "skills" / "adversarial-review-pipeline" / "references" / "metrics.md"

SWEEP_AGENT = '{ sleep 1; printf "REVIEW-RAN: yes\\nsweep ok\\n"; } > {output_file}'
QUIET_SWEEP_AGENT = '{ printf "REVIEW-RAN: yes\\nsweep ok\\n"; } > {output_file}'


# --- the section under contract ------------------------------------------------------------------------


def section() -> str:
    """The body of the ## Metrics heading, up to the next heading."""
    lines = SKILL.read_text().splitlines()
    start = next((n for n, line in enumerate(lines) if line.strip() == "## Metrics"), None)
    assert start is not None, "the pipeline skill has no ## Metrics section"
    body = []
    for line in lines[start + 1:]:
        if line.startswith("#"):
            break
        body.append(line)
    return "\n".join(body)


# --- text contracts: one named test per guarded phrase ---------------------------------------------------


def test_recording_is_always_on() -> None:
    assert "Recording is always on; the gate has no metrics switch." in section()


def test_the_metrics_section_binds_the_shared_reference() -> None:
    assert (
        "[references/metrics.md](references/metrics.md) defines what is collected, the summary "
        "template, and each label; this section binds it to the gate and does not restate it."
    ) in section()


def test_the_session_driving_the_gate_records_every_row() -> None:
    assert (
        "The session driving the gate records every row; the helper script receives no runtime, "
        "effort or usage figures and cannot see a subagent launch."
    ) in section()


def test_the_record_lives_in_one_metrics_file_per_gate_pass_in_the_session_scratch() -> None:
    assert (
        "The record lives in one metrics file per gate pass in the session's scratch directory "
        "(`references/runtimes.md`, Scratch files), so a second gate pass in the same session "
        "starts a clean record."
    ) in section()
    assert (
        "Name the file per pass (for example `metrics.<n>`, or a fresh file from `mktemp`) so a "
        "second pass never appends to the first pass's record."
    ) in section()


def test_the_metrics_file_never_appears_in_a_brief_or_dossier() -> None:
    assert (
        "The metrics file is never named in any brief and appears in no phase brief or dossier."
    ) in section()


def test_one_row_per_phase_launch_in_launch_order() -> None:
    assert (
        "Each phase launch in a gate pass adds one row, in launch order, with the fields "
        "`references/metrics.md` defines: role, runtime, model, effort, duration, tokens and tool calls."
    ) in section()


def test_a_phase_launch_records_its_seat_fields() -> None:
    assert "A phase launch records the configured runtime, model and effort of the seat it launches." in section()


def test_every_hunt_shard_re_run_re_verify_and_re_gate_launch_has_its_own_row() -> None:
    assert (
        "Each hunt shard, re-run, re-verify and re-gate launch has its own row, and a failed launch "
        "keeps its row."
    ) in section()


def test_preflight_is_a_command_launch() -> None:
    assert "Preflight is a command launch: runtime `command`, model and effort `not set`." in section()


def test_the_no_row_cases() -> None:
    assert (
        "A phase that is unset, disabled, not run, refused before launch or satisfied by artifact "
        "reuse launches nothing and has no row."
    ) in section()


def test_the_fix_step_done_by_the_implementing_agent_has_no_row() -> None:
    assert (
        "The fix step done by the implementing agent itself is not a launch and has no row."
    ) in section()


def test_the_duration_is_the_wall_clock_around_the_launch() -> None:
    assert (
        "Each row's duration is the wall-clock time taken immediately before and after its launch, "
        "for command and subagent launches alike."
    ) in section()


def test_the_timestamps_are_taken_immediately_before_and_after_the_launch() -> None:
    assert (
        "Take the start timestamp with a command immediately before the launch and the end timestamp "
        "when the launch returns"
    ) in section()


def test_the_row_start_command_is_documented() -> None:
    assert (
        "printf 'start %s %s\\t%s\\t%s\\t%s\\n' \"$(date -u +%s.%N)\" '<row label>' '<runtime>' "
        "'<model>' '<effort>' >> '<metrics file>'"
    ) in section()


def test_the_row_end_command_is_documented() -> None:
    assert (
        "printf 'end %s %s\\t%s\\t%s\\n' \"$(date -u +%s.%N)\" '<row label>' '<tokens>' "
        "'<tool calls>' >> '<metrics file>'"
    ) in section()


def test_the_row_drop_command_is_documented() -> None:
    assert (
        "printf 'drop %s %s\\n' \"$(date -u +%s.%N)\" '<row label>' >> '<metrics file>'"
    ) in section()
    assert "a dropped label is not a row" in section()


def test_the_non_launch_rule_binds_the_reuse_signal_to_the_scripts_own_line() -> None:
    assert (
        "When the launch command exits 0 and the phase's own `reuse:` line (the first `reuse:` "
        "line the script writes on stderr, also kept in the run's `<phase>.reuse-line`) reads "
        "`reuse: hit <identity> from run <dir>`, or when the script refuses before launching the "
        "agent (exit 2, 11, 12, 13, 18 or 20), the phase launched nothing"
    ) in section()
    assert (
        "The reuse signal applies only to `run sweep` and `run hunt` without `--shard`, the only "
        "reusable launches."
    ) in section()
    assert (
        "Any other non-zero exit, a timeout kill (19) included, keeps the row as a failed launch."
    ) in section()


def test_a_row_label_contains_no_tab_or_newline() -> None:
    assert "A row label contains no tab or newline." in section()


def test_a_row_label_names_the_seat_or_step_and_holds_no_quote() -> None:
    assert (
        "A row label names the seat or step the launch filled, such as `preflight`, `sweep`, "
        "`hunt 1/2` or `preflight (re-gate)`, and holds no quote."
    ) in section()


def test_the_invocation_start_command_is_documented() -> None:
    assert "printf 'start %s start\\n' \"$(date -u +%s.%N)\" >> '<metrics file>'" in section()


def test_the_invocation_end_command_is_documented() -> None:
    assert "printf 'end %s end\\n' \"$(date -u +%s.%N)\" >> '<metrics file>'" in section()


def test_unread_figures_read_not_reported_never_an_estimate() -> None:
    assert (
        "Tokens and Tool calls read `not reported` unless a runtime usage read returns them for the "
        "launch; a figure is never estimated."
    ) in section()


def test_durations_elapsed_and_totals_are_computed_from_the_record() -> None:
    assert (
        "Durations, elapsed and totals are computed from the recorded timestamps and figures; none "
        "is estimated."
    ) in section()


def test_every_gate_pass_ends_its_closing_report_with_the_summary() -> None:
    assert (
        "Every gate pass, a stopped one included, ends its closing report with the summary of rows "
        "and totals in the template `references/metrics.md` defines"
    ) in section()


def test_the_summary_is_composed_beside_the_stamped_artifact() -> None:
    assert (
        "The summary is composed beside the arbiter's stamped artifact; the stamped artifact is "
        "never edited."
    ) in section()


def test_the_summary_holds_no_secrets_or_paths() -> None:
    assert "The summary contains no secrets, no local path and no scratch path." in section()


def test_the_gate_posts_nothing_to_the_tracker() -> None:
    assert (
        "The summary goes in the gate's closing report; the gate posts nothing to the tracker."
    ) in section()


def test_the_vendored_metrics_reference_carries_the_row_fields_and_the_not_reported_rule() -> None:
    assert VENDORED.is_file(), "run scripts/vendor_shared.py to vendor references/metrics.md"
    text = VENDORED.read_text()
    assert "**Role:** the role the launch filled." in text
    assert "A figure the runtime does not return is `not reported`; it is never estimated or inferred." in text
    assert "| Role | Runtime | Model | Effort | Duration | Tokens | Tool calls |" in text


# --- the record helpers: the documented commands with their placeholders filled -------------------------


def deterministic_env(tmp_path: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    """A deterministic environment: no ambient git or gate state, a private TMPDIR."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("ADVERSARIAL_", "GIT_"))}
    runtime_tmp = tmp_path / "runtime-tmp"
    runtime_tmp.mkdir(parents=True, exist_ok=True)
    env.update({
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_ATTR_NOSYSTEM": "1",
        "TMPDIR": str(runtime_tmp),
    })
    return {**env, **(extra or {})}


def make_repo(tmp_path: Path, env: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    for command in (
        ["git", "init", "-q", "--initial-branch=main"],
        ["git", "config", "core.autocrlf", "false"],
        ["git", "config", "commit.gpgsign", "false"],
        ["git", "config", "user.email", "agent-skills@example.com"],
        ["git", "config", "user.name", "agent-skills"],
    ):
        subprocess.run(command, cwd=repo, check=True, capture_output=True, env=env)
    (repo / "tracked.txt").write_text("one\n")
    subprocess.run(["git", "add", "tracked.txt"], cwd=repo, check=True, capture_output=True, env=env)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True, capture_output=True, env=env)
    return repo


def run_script(*args: str, env: dict[str, str], timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=timeout,
    )


@pytest.fixture
def gate(tmp_path):
    """A throwaway repository, the session scratch directory, and the metrics file beside it."""
    env = deterministic_env(tmp_path)
    repo = make_repo(tmp_path, env)
    scratch = tmp_path / "session-scratch"
    scratch.mkdir()
    return SimpleNamespace(
        repo=repo, scratch=scratch, env=env, tmp=tmp_path, metrics=scratch / "gate-metrics.txt",
    )


def preflight(g) -> subprocess.CompletedProcess:
    result = run_script(
        "preflight", "--repo", str(g.repo), "--base", "HEAD", "--full-suite", "off",
        "--scratch", str(g.scratch), env=g.env,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def run_sweep(g, agent: str = QUIET_SWEEP_AGENT, *extra: str) -> subprocess.CompletedProcess:
    return run_script(
        "run", "sweep", "--repo", str(g.repo), "--base", "HEAD", "--scratch", str(g.scratch),
        "--model", "test/sweeper", "--agent-cmd", agent, *extra, env=g.env,
    )


def artifact_paths(g) -> dict[str, Path]:
    listed = run_script("paths", "--repo", str(g.repo), "--base", "HEAD", env=g.env)
    assert listed.returncode == 0, listed.stdout + listed.stderr
    out = {}
    for line in listed.stdout.splitlines():
        name, _, path = line.partition(" ")
        if path:
            out[name] = Path(path)
    return out


def record_start(g, label: str, runtime: str, model: str, effort: str) -> None:
    """The documented row start command, with the session's values filled in."""
    command = (
        f"printf 'start %s %s\\t%s\\t%s\\t%s\\n' \"$(date -u +%s.%N)\" {shlex.quote(label)} "
        f"{shlex.quote(runtime)} {shlex.quote(model)} {shlex.quote(effort)} >> {shlex.quote(str(g.metrics))}"
    )
    subprocess.run(["bash", "-c", command], check=True, capture_output=True)


def record_end(g, label: str, tokens: str = "not reported", calls: str = "not reported") -> None:
    """The documented row end command, with the session's values filled in."""
    command = (
        f"printf 'end %s %s\\t%s\\t%s\\n' \"$(date -u +%s.%N)\" {shlex.quote(label)} "
        f"{shlex.quote(tokens)} {shlex.quote(calls)} >> {shlex.quote(str(g.metrics))}"
    )
    subprocess.run(["bash", "-c", command], check=True, capture_output=True)


def record_drop(g, label: str) -> None:
    """The documented drop command, with the session's values filled in."""
    command = (
        f"printf 'drop %s %s\\n' \"$(date -u +%s.%N)\" {shlex.quote(label)} "
        f">> {shlex.quote(str(g.metrics))}"
    )
    subprocess.run(["bash", "-c", command], check=True, capture_output=True)


def record_invocation_start(g) -> None:
    subprocess.run(
        ["bash", "-c", f"printf 'start %s start\\n' \"$(date -u +%s.%N)\" >> {shlex.quote(str(g.metrics))}"],
        check=True, capture_output=True,
    )


def record_invocation_end(g) -> None:
    subprocess.run(
        ["bash", "-c", f"printf 'end %s end\\n' \"$(date -u +%s.%N)\" >> {shlex.quote(str(g.metrics))}"],
        check=True, capture_output=True,
    )


def _nanoseconds(stamp: str) -> int:
    whole, _, frac = stamp.partition(".")
    return int(whole) * 1000000000 + int((frac + "000000000")[:9])


def _format(nanoseconds: int) -> str:
    sign = "-" if nanoseconds < 0 else ""
    nanoseconds = abs(nanoseconds)
    return f"{sign}{nanoseconds // 1000000000}.{nanoseconds % 1000000000:09d}s"


def parse_record(path: Path) -> list[tuple[str, str, str, list[str]]]:
    """The metrics file as (kind, timestamp, label, fields) tuples, in recorded order."""
    rows = []
    for line in path.read_text().splitlines():
        head, _, tail = line.partition("\t")
        kind, stamp, label = head.split(" ", 2)
        rows.append((kind, stamp, label, tail.split("\t") if tail else []))
    return rows


def row_labels(path: Path) -> list[str]:
    """The row labels in launch order: their recorded start lines, minus any that were dropped."""
    labels = []
    dropped = set()
    for kind, _, label, _ in parse_record(path):
        if kind == "start" and label not in ("start",) and label not in labels:
            labels.append(label)
        elif kind == "drop":
            dropped.add(label)
    return [label for label in labels if label not in dropped]


def row_durations_ns(path: Path) -> dict[str, int]:
    """Each row label's duration in nanoseconds, computed exactly from its recorded timestamps.

    A dropped label is not a row: its drop line is not an end timestamp, and it is excluded
    even when a start line for it was recorded before the drop.
    """
    starts: dict[str, int] = {}
    ends: dict[str, int] = {}
    dropped = set()
    for kind, stamp, label, _ in parse_record(path):
        if label in ("start", "end"):
            continue
        if kind == "start":
            starts[label] = _nanoseconds(stamp)
        elif kind == "end":
            ends[label] = _nanoseconds(stamp)
        elif kind == "drop":
            dropped.add(label)
    return {
        label: ends[label] - starts[label]
        for label in starts
        if label in ends and label not in dropped
    }


def invocation_span_ns(path: Path) -> int | None:
    """invocation_end minus invocation_start in nanoseconds, or None when either was not recorded."""
    stamps = {}
    for kind, stamp, label, _ in parse_record(path):
        if label in ("start", "end"):
            stamps[kind] = _nanoseconds(stamp)
    if "start" not in stamps or "end" not in stamps:
        return None
    return stamps["end"] - stamps["start"]


def summary_template() -> str:
    """The summary template block the vendored metrics reference defines."""
    text = VENDORED.read_text()
    start = text.index("```text\n") + len("```text\n")
    end = text.index("\n```", start)
    return text[start:end]


def composed_summary(g) -> str:
    """The gate pass's summary, composed from the record in the vendored template's shape."""
    durations = row_durations_ns(g.metrics)
    stamps = {
        kind: stamp for kind, stamp, label, _ in parse_record(g.metrics)
        if label in ("start", "end")
    }
    seats = {
        label: fields for kind, _, label, fields in parse_record(g.metrics)
        if kind == "start" and label not in ("start", "end")
    }
    figures = {
        label: fields for kind, _, label, fields in parse_record(g.metrics)
        if kind == "end" and label not in ("start", "end")
    }
    out = []
    for line in summary_template().splitlines():
        if line.startswith("| <role>"):
            for label in row_labels(g.metrics):
                cells = [label, *seats[label], _format(durations[label]), *figures[label]]
                out.append("| " + " | ".join(cells) + " |")
            continue
        if line.startswith("<one line per extra"):
            continue  # the gate has no extras
        line = line.split(" [partial:")[0]
        line = (
            line.replace("<skill>", "adversarial-review-pipeline")
            .replace("<story key>", "SKL-124")
            .replace("<end state or stop reason>", "converged")
            .replace("<elapsed>", _format(invocation_span_ns(g.metrics)))
            .replace("<invocation_start>", stamps["start"])
            .replace("<invocation_end>", stamps["end"])
            .replace("<sum>", "not reported")
        )
        out.append(line)
    return "\n".join(out)


# --- stubbed-agent tests: the documented procedure over real pipeline launches --------------------------


def test_a_command_launch_is_recorded_with_its_duration(gate) -> None:
    """The command path: preflight and a sweep launch each get one row, timed around the launch."""
    g = gate
    record_invocation_start(g)
    record_start(g, "preflight", "command", "not set", "not set")
    preflight(g)
    record_end(g, "preflight")
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    result = run_sweep(g, SWEEP_AGENT)
    assert result.returncode == 0, result.stdout + result.stderr
    record_end(g, "sweep")
    assert row_labels(g.metrics) == ["preflight", "sweep"]
    durations = row_durations_ns(g.metrics)
    assert durations["preflight"] >= 0
    assert durations["sweep"] >= 1_000_000_000, "the row did not time the one-second launch"


def test_a_subagent_launch_is_recorded_as_one_row(gate) -> None:
    """The subagent path: a dossier hunt recorded around the subagent's report is one row."""
    g = gate
    record_invocation_start(g)
    record_start(g, "preflight", "command", "not set", "not set")
    preflight(g)
    record_end(g, "preflight")
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    assert run_sweep(g).returncode == 0
    record_end(g, "sweep")
    dossier = run_script(
        "dossier", "hunt", "--repo", str(g.repo), "--base", "HEAD", "--scratch", str(g.scratch),
        env=g.env,
    )
    assert dossier.returncode == 0, dossier.stdout + dossier.stderr
    record_start(g, "hunt", "claude-code", "test/hunter", "high")
    artifact = artifact_paths(g)["hunt"]
    subprocess.run(
        ["bash", "-c", f"printf 'REVIEW-RAN: yes\\nhunt ok\\n' > {shlex.quote(str(artifact))}"],
        check=True, capture_output=True,
    )
    record_end(g, "hunt", "not reported", "not reported")
    recorded = run_script(
        "record", "hunt", "--repo", str(g.repo), "--base", "HEAD", "--model", "test/hunter",
        "--scratch", str(g.scratch), env=g.env,
    )
    assert recorded.returncode == 0, recorded.stdout + recorded.stderr
    assert row_labels(g.metrics) == ["preflight", "sweep", "hunt"]
    rows = {label: fields for kind, _, label, fields in parse_record(g.metrics) if kind == "start"}
    assert rows["hunt"] == ["claude-code", "test/hunter", "high"]
    record_invocation_end(g)
    assert invocation_span_ns(g.metrics) is not None


def test_each_hunt_shard_is_its_own_row(gate) -> None:
    """A sharded hunt: one row per shard launch, in launch order."""
    g = gate
    record_invocation_start(g)
    record_start(g, "preflight", "command", "not set", "not set")
    preflight(g)
    record_end(g, "preflight")
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    assert run_sweep(g).returncode == 0
    record_end(g, "sweep")
    for shard in ("1/2", "2/2"):
        record_start(g, f"hunt {shard}", "opencode", "test/hunter", "not set")
        result = run_script(
            "run", "hunt", "--repo", str(g.repo), "--base", "HEAD", "--scratch", str(g.scratch),
            "--model", "test/hunter", "--shard", shard, "--agent-cmd", QUIET_SWEEP_AGENT, env=g.env,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        record_end(g, f"hunt {shard}")
    assert row_labels(g.metrics) == ["preflight", "sweep", "hunt 1/2", "hunt 2/2"]
    assert all(ns > 0 for ns in row_durations_ns(g.metrics).values())


def test_a_failed_launch_keeps_its_row(gate) -> None:
    """A launch that fails still has its start and end timestamps and its duration."""
    g = gate
    record_invocation_start(g)
    record_start(g, "preflight", "command", "not set", "not set")
    preflight(g)
    record_end(g, "preflight")
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    result = run_script(
        "run", "sweep", "--repo", str(g.repo), "--base", "HEAD", "--scratch", str(g.scratch),
        "--model", "test/sweeper", "--agent-cmd", 'printf "REVIEW-RAN: yes\\npartial\\n"; exit 7', env=g.env,
    )
    # 15 means the agent ran and failed; a phase refused before launch exits 13 and never launches.
    assert result.returncode == 15, result.stdout + result.stderr
    record_end(g, "sweep")
    assert row_labels(g.metrics) == ["preflight", "sweep"]
    durations = row_durations_ns(g.metrics)
    assert "sweep" in durations and durations["sweep"] >= 0


def test_an_artifact_reuse_launch_adds_no_row(gate) -> None:
    """A phase satisfied by artifact reuse launches nothing and adds no row."""
    g = gate
    record_invocation_start(g)
    marker = g.scratch / "phase.launched"
    agent = (f'printf "launch\\n" >> {shlex.quote(str(marker))}; ' + QUIET_SWEEP_AGENT)
    record_start(g, "preflight", "command", "not set", "not set")
    preflight(g)
    record_end(g, "preflight")
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    assert run_sweep(g, agent).returncode == 0
    record_end(g, "sweep")
    record_start(g, "hunt", "opencode", "test/hunter", "not set")
    hunted = run_script(
        "run", "hunt", "--repo", str(g.repo), "--base", "HEAD", "--scratch", str(g.scratch),
        "--model", "test/hunter", "--agent-cmd", agent, env=g.env,
    )
    assert hunted.returncode == 0, hunted.stdout + hunted.stderr
    record_end(g, "hunt")
    record_start(g, "arbitrate", "claude-code", "test/arbiter", "high")
    arbitrated = run_script(
        "run", "arbitrate", "--repo", str(g.repo), "--base", "HEAD", "--scratch", str(g.scratch),
        "--model", "test/arbiter", "--agent", "Test Arbiter", "--agent-cmd", agent, env=g.env,
    )
    assert arbitrated.returncode == 0, arbitrated.stdout + arbitrated.stderr
    record_end(g, "arbitrate")
    subprocess.run(
        ["git", "commit", "-q", "--allow-empty", "-m", "same tree"],
        cwd=g.repo, check=True, capture_output=True, env=g.env,
    )
    record_start(g, "preflight (re-gate)", "command", "not set", "not set")
    preflight(g)
    record_end(g, "preflight (re-gate)")
    record_start(g, "sweep (re-gate)", "opencode", "test/sweeper", "not set")
    result = run_sweep(g, agent)
    assert result.returncode == 0, result.stdout + result.stderr
    reuse_lines = [line for line in result.stderr.splitlines() if line.startswith("reuse:")]
    assert reuse_lines and reuse_lines[0].startswith("reuse: hit"), result.stderr
    record_drop(g, "sweep (re-gate)")
    assert marker.read_text().count("launch") == 3, "the reuse launch ran the agent again"
    assert "sweep (re-gate)" not in row_labels(g.metrics), "the dropped reuse label is still a row"
    assert "sweep (re-gate)" not in row_durations_ns(g.metrics), "the dropped label has a duration"
    assert row_labels(g.metrics) == [
        "preflight", "sweep", "hunt", "arbitrate", "preflight (re-gate)"]


def test_a_second_gate_pass_in_the_same_session_starts_a_clean_record(gate) -> None:
    """Per-pass metrics files: the second pass records its own rows and span, never the first pass's."""
    g = gate
    second = SimpleNamespace(
        repo=g.repo, scratch=g.scratch, env=g.env, tmp=g.tmp,
        metrics=g.scratch / "gate-metrics-2.txt",
    )
    record_invocation_start(g)
    record_start(g, "preflight", "command", "not set", "not set")
    preflight(g)
    record_end(g, "preflight")
    record_invocation_end(g)
    first_labels = row_labels(g.metrics)
    first_span = invocation_span_ns(g.metrics)
    record_invocation_start(second)
    record_start(second, "sweep", "opencode", "test/sweeper", "not set")
    assert run_sweep(g).returncode == 0
    record_end(second, "sweep")
    record_invocation_end(second)
    assert first_labels == ["preflight"]
    assert row_labels(second.metrics) == ["sweep"]
    assert first_span is not None and first_span > 0
    second_span = invocation_span_ns(second.metrics)
    assert second_span is not None and second_span > 0
    assert set(row_durations_ns(g.metrics)) == {"preflight"}
    assert set(row_durations_ns(second.metrics)) == {"sweep"}


def test_the_totals_come_from_the_recorded_rows(gate) -> None:
    """Elapsed is the recorded invocation span; per-figure totals sum only reported figures."""
    g = gate
    record_invocation_start(g)
    record_start(g, "preflight", "command", "not set", "not set")
    preflight(g)
    record_end(g, "preflight")
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    assert run_sweep(g).returncode == 0
    record_end(g, "sweep")
    record_invocation_end(g)
    span = invocation_span_ns(g.metrics)
    assert span is not None and span > 0
    rows = [(label, fields) for kind, _, label, fields in parse_record(g.metrics) if kind == "end"]
    figures = [fields[0] for _, fields in rows if fields]
    assert figures == ["not reported", "not reported"]
    reported = [int(f) for f in figures if re.fullmatch(r"[0-9]+", f)]
    assert reported == [], "no figure was reported, so the per-figure totals read not reported"


def test_the_composed_summary_holds_no_local_or_scratch_path(gate) -> None:
    """The summary composed from the record in the vendored template carries labels and figures only, never a path."""
    g = gate
    record_invocation_start(g)
    record_start(g, "preflight", "command", "not set", "not set")
    preflight(g)
    record_end(g, "preflight")
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    assert run_sweep(g).returncode == 0
    record_end(g, "sweep")
    record_invocation_end(g)
    summary = composed_summary(g)
    assert not re.search(r"<[^>]+>", summary), f"the composed summary left a placeholder: {summary}"
    for path in (g.scratch, g.repo, g.tmp):
        assert str(path) not in summary, f"the summary carries a local path: {path}"
