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
# The documented timestamp command, inline in each record command: epoch seconds.nanoseconds,
# computed portably (the skill's compatibility line lists git, bash, python3 and PyYAML, not
# coreutils, so `date -u +%s.%N` is not guaranteed).
STAMP = """python3 -c 'import time; n=time.time_ns(); print(f"{n//10**9}.{n%10**9:09d}")'"""
# The documented freshness check, inline in the non-launch rule: compares the agent log's
# modification time, at nanosecond resolution, against the row's start stamp and prints fresh
# or stale; agent_log_fresh runs it verbatim.
FRESHNESS_SCRIPT = 'import os,sys; p,s=sys.argv[1],sys.argv[2]; a,b=s.split("."); print("fresh" if os.path.exists(p) and os.stat(p).st_mtime_ns >= int(a)*10**9+int(b) else "stale")'
# The text contract pins the documented command verbatim and agent_log_fresh runs this constant;
# this import-time check ties the constant to the same documented text, so the two cannot drift
# apart silently. (A test-function assertion referencing the constant would instead be collected
# by the phrase extractor as fragments too generic to be unique in SKILL.md.)
assert "python3 -c '" + FRESHNESS_SCRIPT + "' '<agent log>' '<row start stamp>'" in SKILL.read_text()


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
        "The record lives in one metrics file per gate pass at the root of the session's scratch "
        "directory (`references/runtimes.md`, Scratch files), never in a gate pass's per-pass "
        "`--scratch` subdirectory, so a second gate pass in the same session starts a clean record."
    ) in section()
    assert (
        "Name the file per pass, for example `metrics.<n>` where `<n>` is the next unused number, "
        "or a fresh file from `mktemp '<session scratch>/metrics.XXXXXX'`, so a second pass never "
        "appends to the first pass's record."
    ) in section()


def test_the_metrics_file_never_appears_in_a_brief_or_dossier() -> None:
    assert (
        "The metrics file is never named in any brief and appears in no phase brief or dossier."
    ) in section()
    assert (
        "The gate pass gives every pipeline command a per-pass subdirectory of the session "
        "scratch as its `--scratch`, so the phase agents receive only that subdirectory and "
        "never the directory holding the metrics file (`references/metrics.md`, Independence)."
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
        "printf 'start %s %s\\t%s\\t%s\\t%s\\n' \"$(python3 -c 'import time; "
        "n=time.time_ns(); print(f\"{n//10**9}.{n%10**9:09d}\")')\" '<row label>' '<runtime>' "
        "'<model>' '<effort>' >> '<metrics file>'"
    ) in section()


def test_the_row_end_command_is_documented() -> None:
    assert (
        "printf 'end %s %s\\t%s\\t%s\\n' \"$(python3 -c 'import time; "
        "n=time.time_ns(); print(f\"{n//10**9}.{n%10**9:09d}\")')\" '<row label>' '<tokens>' "
        "'<tool calls>' >> '<metrics file>'"
    ) in section()


def test_the_row_drop_command_is_documented() -> None:
    assert (
        "printf 'drop %s %s\\n' \"$(python3 -c 'import time; "
        "n=time.time_ns(); print(f\"{n//10**9}.{n%10**9:09d}\")')\" '<row label>' "
        ">> '<metrics file>'"
    ) in section()
    assert "a dropped label is not a row" in section()


def test_the_non_launch_rule_keys_on_the_launch_signal_not_the_exit_code() -> None:
    assert (
        "A `run <phase>` launch launched nothing when it exits 0 on the phase's own `reuse:` line "
        "(the first `reuse:` line the script writes on stderr, also kept in the run's "
        "`<phase>.reuse-line`) reading `reuse: hit <identity> from run <dir>`, or when it exits "
        "non-zero and the phase's agent log is absent or stale."
    ) in section()
    assert (
        "The agent log is the run directory's `<phase>-agent.err`: `hunt.<k>-agent.err` for "
        "shard k of a sharded run, `N >= 2`, and `hunt-agent.err` for an unsharded hunt, "
        "`--shard 1/1` included, which the script's shard plan treats as unsharded."
    ) in section()
    assert (
        "The script creates it when the agent command starts and keeps it through any failure, "
        "but a refusal before the launch can leave an earlier attempt's log standing, so "
        "freshness - not presence - is the signal: the log is fresh when its modification time "
        "is at or after the row's start timestamp, and a launch whose log is absent or stale "
        "launched nothing."
    ) in section()
    assert (
        "Judge freshness at the nanosecond resolution the stamps carry, never at whole seconds: "
        "`python3 -c 'import os,sys; p,s=sys.argv[1],sys.argv[2]; a,b=s.split(\".\"); "
        "print(\"fresh\" if os.path.exists(p) and os.stat(p).st_mtime_ns >= int(a)*10**9+int(b) "
        "else \"stale\")' '<agent log>' '<row start stamp>'`, which prints `fresh` or `stale`, "
        "where `<row start stamp>` is the timestamp of the row's `start` line in the metrics "
        "file."
    ) in section()
    assert (
        "Neither signal is an exit code: the script reuses exit codes for post-launch failures "
        "too, a changed predecessor input, a primary-checkout tripwire and a status-file failure "
        "among them."
    ) in section()
    assert (
        "The reuse signal applies only to the launches the script treats as unsharded: `run "
        "sweep`, and `run hunt` without `--shard` or with `--shard 1/1`; a sharded run, "
        "`N >= 2`, always prints its `reuse:` line as a miss and never reuses."
    ) in section()
    assert (
        "Every other launch keeps its row, failed or not: a `run` launch whose agent was killed "
        "by its timeout, changed the primary checkout, or saw a predecessor input change while it "
        "ran, and every launch that is not a `run` launch, a command launch such as preflight and "
        "a subagent launch alike."
    ) in section()
    assert (
        "On the subagent path the row opens after `dossier` succeeds, so a `dossier` refusal "
        "never opens a row and a `record` exit never drops one."
    ) in section()


def test_a_row_label_contains_no_tab_or_newline() -> None:
    assert "A row label contains no tab or newline." in section()


def test_a_row_label_names_the_seat_or_step_and_holds_no_quote() -> None:
    assert (
        "A row label names the seat or step the launch filled, such as `preflight`, `sweep`, "
        "`hunt 1/2` or `preflight (re-gate)`, and holds no quote."
    ) in section()
    assert (
        "The runtime, model and effort values the record commands interpolate carry the same "
        "constraints: no tab, no newline, no quote; a seat whose value breaks a constraint stops "
        "the gate before the row opens, and the value is corrected in the seat's configuration."
    ) in section()
    assert (
        "The same interpolation covers the substituted paths: a `<metrics file>`, `<agent log>` "
        "or `<session scratch>` path containing a `'` has each `'` written as `'\\''`, the "
        "shell-quoting rule in `references/runtimes.md`."
    ) in section()


def test_the_invocation_start_command_is_documented() -> None:
    assert (
        "printf 'start %s start\\n' \"$(python3 -c 'import time; "
        "n=time.time_ns(); print(f\"{n//10**9}.{n%10**9:09d}\")')\" >> '<metrics file>'"
    ) in section()


def test_the_invocation_end_command_is_documented() -> None:
    assert (
        "printf 'end %s end\\n' \"$(python3 -c 'import time; "
        "n=time.time_ns(); print(f\"{n//10**9}.{n%10**9:09d}\")')\" >> '<metrics file>'"
    ) in section()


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


def test_a_gate_pass_with_no_story_key_fills_the_heading_with_not_set() -> None:
    assert (
        "A gate pass with no story key fills the heading's `<story key>` with `not set`."
    ) in section()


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
    """A throwaway repository, the session scratch directory with its per-pass subdirectory,
    and the metrics file at the session scratch root, outside the --scratch every call passes."""
    env = deterministic_env(tmp_path)
    repo = make_repo(tmp_path, env)
    session_scratch = tmp_path / "session-scratch"
    scratch = session_scratch / "gate.1"
    scratch.mkdir(parents=True)
    return SimpleNamespace(
        repo=repo, scratch=scratch, session_scratch=session_scratch, env=env, tmp=tmp_path,
        metrics=session_scratch / "gate-metrics.txt",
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
        f"printf 'start %s %s\\t%s\\t%s\\t%s\\n' \"$({STAMP})\" {shlex.quote(label)} "
        f"{shlex.quote(runtime)} {shlex.quote(model)} {shlex.quote(effort)} >> {shlex.quote(str(g.metrics))}"
    )
    subprocess.run(["bash", "-c", command], check=True, capture_output=True)


def record_end(g, label: str, tokens: str = "not reported", calls: str = "not reported") -> None:
    """The documented row end command, with the session's values filled in."""
    command = (
        f"printf 'end %s %s\\t%s\\t%s\\n' \"$({STAMP})\" {shlex.quote(label)} "
        f"{shlex.quote(tokens)} {shlex.quote(calls)} >> {shlex.quote(str(g.metrics))}"
    )
    subprocess.run(["bash", "-c", command], check=True, capture_output=True)


def record_drop(g, label: str) -> None:
    """The documented drop command, with the session's values filled in."""
    command = (
        f"printf 'drop %s %s\\n' \"$({STAMP})\" {shlex.quote(label)} "
        f">> {shlex.quote(str(g.metrics))}"
    )
    subprocess.run(["bash", "-c", command], check=True, capture_output=True)


def record_invocation_start(g) -> None:
    subprocess.run(
        ["bash", "-c", f"printf 'start %s start\\n' \"$({STAMP})\" >> {shlex.quote(str(g.metrics))}"],
        check=True, capture_output=True,
    )


def record_invocation_end(g) -> None:
    subprocess.run(
        ["bash", "-c", f"printf 'end %s end\\n' \"$({STAMP})\" >> {shlex.quote(str(g.metrics))}"],
        check=True, capture_output=True,
    )


def agent_log(g, key: str) -> Path:
    """The phase's agent stderr log in this run's directory.

    The script creates <key>-agent.err when the agent command starts and keeps it through any
    failure, but a refusal before the launch can leave an earlier attempt's log standing, so the
    log's presence alone is not the launch signal; pair it with its freshness.
    """
    listed = run_script("paths", "--repo", str(g.repo), "--base", "HEAD", env=g.env)
    assert listed.returncode == 0, listed.stdout + listed.stderr
    run = next(line.partition(" ")[2] for line in listed.stdout.splitlines()
               if line.startswith("run "))
    return Path(run) / f"{key}-agent.err"


def agent_log_fresh(g, key: str, label: str) -> bool:
    """The documented freshness check, run exactly as SKILL.md documents it: the command
    compares the agent log's modification time, at nanosecond resolution, against the row's
    start timestamp and prints fresh or stale, so an earlier attempt's log is stale.

    A label with no start line is a test error, not a stale log: the assert fails here rather
    than the check silently reading stale and recording a drop for a mistyped label.
    """
    starts = [
        stamp
        for kind, stamp, row_label, _ in parse_record(g.metrics)
        if kind == "start" and row_label == label
    ]
    assert starts, "no start row for " + label
    result = subprocess.run(
        ["python3", "-c", FRESHNESS_SCRIPT, str(agent_log(g, key)), max(starts, key=_nanoseconds)],
        capture_output=True, text=True, check=True,
    )
    return result.stdout.strip() == "fresh"


def record_after_launch(g, label: str, result: subprocess.CompletedProcess, key: str) -> None:
    """The documented non-launch rule applied to a `run` launch: the end line, or a drop.

    The launch dropped when it exited 0 on the phase's own reuse hit line, or exited non-zero
    without a fresh agent log - absent, or an earlier attempt's stale leftover; every other
    launch keeps its row.
    """
    reuse_lines = [line for line in result.stderr.splitlines() if line.startswith("reuse:")]
    hit = bool(reuse_lines) and re.fullmatch(r"reuse: hit \S+ from run \S+", reuse_lines[0])
    if result.returncode == 0 and hit:
        record_drop(g, label)
    elif result.returncode != 0 and not agent_log_fresh(g, key, label):
        record_drop(g, label)
    else:
        record_end(g, label)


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
        if kind not in ("start", "end", "drop"):
            raise ValueError(f"unknown record kind {kind!r} in {path}: {line!r}")
        rows.append((kind, stamp, label, tail.split("\t") if tail else []))
    return rows


def row_labels(path: Path) -> list[str]:
    """The row labels in launch order: their recorded start lines, minus any that were dropped."""
    labels = []
    dropped: set[str] = set()
    for kind, _, label, _ in parse_record(path):
        if kind == "start" and label not in ("start",):
            if label in dropped:
                raise ValueError(f"the dropped label {label!r} was reused in {path}")
            if label not in labels:
                labels.append(label)
        elif kind == "drop":
            dropped.add(label)
    return [label for label in labels if label not in dropped]


def row_durations_ns(path: Path) -> dict[str, int]:
    """Each row label's duration in nanoseconds, computed exactly from its recorded timestamps.

    A dropped label is not a row: its drop line is not an end timestamp, and it is excluded
    even when a start line for it was recorded before the drop. A dropped label that was
    restarted, or a row started with neither an end nor a drop, is a record error and raises.
    """
    starts: dict[str, int] = {}
    ends: dict[str, int] = {}
    dropped: set[str] = set()
    for kind, stamp, label, _ in parse_record(path):
        if label in ("start", "end"):
            continue
        if kind == "start":
            if label in dropped:
                raise ValueError(f"the dropped label {label!r} was reused in {path}")
            starts[label] = _nanoseconds(stamp)
        elif kind == "end":
            ends[label] = _nanoseconds(stamp)
        elif kind == "drop":
            dropped.add(label)
    dangling = sorted(label for label in starts if label not in ends and label not in dropped)
    if dangling:
        raise ValueError(f"rows with neither an end nor a drop in {path}: {', '.join(dangling)}")
    return {
        label: ends[label] - starts[label]
        for label in starts
        if label in ends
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
    """The gate pass's summary, composed from the record in the vendored template's shape.

    A pass with no launches composes the reference's no-launch form: the table is replaced by
    the line `no launches` and each per-figure total reads `not applicable`.
    """
    rows = row_labels(g.metrics)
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
    table_open = False
    for line in summary_template().splitlines():
        if line.startswith("|"):
            if table_open:
                continue
            if not rows:
                out.append("no launches")
                table_open = True
            elif line.startswith("| <role>"):
                table_open = True
                for label in rows:
                    cells = [label, *seats[label], _format(durations[label]), *figures[label]]
                    out.append("| " + " | ".join(cells) + " |")
            else:
                out.append(line)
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
            .replace("<sum>", "not applicable" if not rows else "not reported")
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
    # 15 means the agent ran and failed; the drop rule keys on the agent log's absence, never on
    # an exit code, and 13 can follow a launch too.
    assert result.returncode == 15, result.stdout + result.stderr
    record_after_launch(g, "sweep", result, "sweep")
    assert row_labels(g.metrics) == ["preflight", "sweep"]
    durations = row_durations_ns(g.metrics)
    assert "sweep" in durations and durations["sweep"] >= 0


def test_an_agent_that_changed_the_primary_checkout_keeps_its_row(gate) -> None:
    """The post-launch tripwire exits 18 after a real launch: the agent log is there, the row stays."""
    g = gate
    record_invocation_start(g)
    record_start(g, "preflight", "command", "not set", "not set")
    preflight(g)
    record_end(g, "preflight")
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    result = run_script(
        "run", "sweep", "--repo", str(g.repo), "--base", "HEAD", "--scratch", str(g.scratch),
        "--model", "test/sweeper",
        "--agent-cmd",
        f'{{ printf "REVIEW-RAN: yes\\nsweep ok\\n"; }} > {{output_file}}; '
        f'echo dirty >> {shlex.quote(str(g.repo / "tracked.txt"))}',
        env=g.env,
    )
    assert result.returncode == 18, result.stdout + result.stderr
    record_after_launch(g, "sweep", result, "sweep")
    assert row_labels(g.metrics) == ["preflight", "sweep"]
    assert row_durations_ns(g.metrics)["sweep"] >= 0


def test_a_predecessor_input_that_changed_during_the_agent_run_keeps_its_row(gate) -> None:
    """Exit 13 can follow a launch: the sweep binding re-hashes its predecessor when the phase is accepted."""
    g = gate
    record_invocation_start(g)
    record_start(g, "preflight", "command", "not set", "not set")
    preflight(g)
    record_end(g, "preflight")
    preflight_artifact = artifact_paths(g)["preflight"]
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    result = run_script(
        "run", "sweep", "--repo", str(g.repo), "--base", "HEAD", "--scratch", str(g.scratch),
        "--model", "test/sweeper",
        "--agent-cmd",
        f'{{ printf "REVIEW-RAN: yes\\nsweep ok\\n"; }} > {{output_file}}; '
        f'echo tampered >> {shlex.quote(str(preflight_artifact))}',
        env=g.env,
    )
    assert result.returncode == 13, result.stdout + result.stderr
    record_after_launch(g, "sweep", result, "sweep")
    assert row_labels(g.metrics) == ["preflight", "sweep"]
    assert "sweep" in row_durations_ns(g.metrics)


def test_a_dossier_refusal_drops_its_row(gate) -> None:
    """A checklist that is a directory refuses the sweep dossier (exit 22) before any agent: no log, the row drops."""
    g = gate
    checklist = g.repo / ".agent-skills" / "review-checklist.txt"
    checklist.mkdir(parents=True)
    (checklist / "items.txt").write_text("- item one\n")
    subprocess.run(["git", "add", ".agent-skills"], cwd=g.repo, check=True, capture_output=True, env=g.env)
    subprocess.run(["git", "commit", "-qm", "a checklist directory"], cwd=g.repo, check=True, capture_output=True, env=g.env)
    record_invocation_start(g)
    record_start(g, "preflight", "command", "not set", "not set")
    preflight(g)
    record_end(g, "preflight")
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    result = run_sweep(g)
    assert result.returncode == 22, result.stdout + result.stderr
    record_after_launch(g, "sweep", result, "sweep")
    assert row_labels(g.metrics) == ["preflight"]
    assert "sweep" not in row_durations_ns(g.metrics)


def test_a_usage_error_before_the_launch_drops_its_row(gate) -> None:
    """A run launch the script refuses before any agent (exit 2, no --agent-cmd) launches nothing."""
    g = gate
    record_invocation_start(g)
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    result = run_script(
        "run", "sweep", "--repo", str(g.repo), "--base", "HEAD", "--scratch", str(g.scratch),
        "--model", "test/sweeper", env=g.env,
    )
    assert result.returncode == 2, result.stdout + result.stderr
    record_after_launch(g, "sweep", result, "sweep")
    assert row_labels(g.metrics) == []
    assert "sweep" not in row_durations_ns(g.metrics)


def test_a_stale_agent_log_does_not_keep_a_usage_refused_row(gate) -> None:
    """A usage refusal (exit 2) after an earlier failed attempt: the earlier attempt's agent log
    predates the row's start timestamp, is stale, and the refusal still drops."""
    g = gate
    record_invocation_start(g)
    record_start(g, "preflight", "command", "not set", "not set")
    preflight(g)
    record_end(g, "preflight")
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    first = run_script(
        "run", "sweep", "--repo", str(g.repo), "--base", "HEAD", "--scratch", str(g.scratch),
        "--model", "test/sweeper", "--agent-cmd", 'printf "REVIEW-RAN: yes\\npartial\\n"; exit 7', env=g.env,
    )
    assert first.returncode == 15, first.stdout + first.stderr
    record_after_launch(g, "sweep", first, "sweep")
    assert agent_log(g, "sweep").exists(), "the earlier attempt left no agent log to go stale"
    record_start(g, "sweep (retry)", "opencode", "test/sweeper", "not set")
    refused = run_script(
        "run", "sweep", "--repo", str(g.repo), "--base", "HEAD", "--scratch", str(g.scratch),
        "--model", "test/sweeper", env=g.env,
    )
    assert refused.returncode == 2, refused.stdout + refused.stderr
    record_after_launch(g, "sweep (retry)", refused, "sweep")
    assert row_labels(g.metrics) == ["preflight", "sweep"]
    assert "sweep (retry)" not in row_durations_ns(g.metrics)


def test_a_stale_agent_log_does_not_keep_a_predecessor_refused_row(gate) -> None:
    """require_predecessors refuses a re-launched sweep (exit 13) after a failed preflight re-run
    while the earlier attempt's agent log is still in the run directory: the log is stale, so the
    refusal drops."""
    g = gate
    record_invocation_start(g)
    record_start(g, "preflight", "command", "not set", "not set")
    preflight(g)
    record_end(g, "preflight")
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    first = run_script(
        "run", "sweep", "--repo", str(g.repo), "--base", "HEAD", "--scratch", str(g.scratch),
        "--model", "test/sweeper", "--agent-cmd", 'printf "REVIEW-RAN: yes\\npartial\\n"; exit 7', env=g.env,
    )
    assert first.returncode == 15, first.stdout + first.stderr
    record_after_launch(g, "sweep", first, "sweep")
    assert agent_log(g, "sweep").exists(), "the earlier attempt left no agent log to go stale"
    # A failed preflight re-run discards the preflight acceptance and the sweep's artifacts, but
    # not the sweep's agent log; the re-launched sweep is then refused for want of its predecessor.
    (g.repo / "tracked.txt").write_text("dirty\n")
    dirty = run_script(
        "preflight", "--repo", str(g.repo), "--base", "HEAD", "--full-suite", "off",
        "--scratch", str(g.scratch), env=g.env,
    )
    assert dirty.returncode != 0, dirty.stdout + dirty.stderr
    record_start(g, "sweep (retry)", "opencode", "test/sweeper", "not set")
    refused = run_script(
        "run", "sweep", "--repo", str(g.repo), "--base", "HEAD", "--scratch", str(g.scratch),
        "--model", "test/sweeper", "--agent-cmd", QUIET_SWEEP_AGENT, env=g.env,
    )
    assert refused.returncode == 13, refused.stdout + refused.stderr
    record_after_launch(g, "sweep (retry)", refused, "sweep")
    assert row_labels(g.metrics) == ["preflight", "sweep"]
    assert "sweep (retry)" not in row_durations_ns(g.metrics)


def test_the_freshness_check_reads_a_log_at_the_start_stamp_fresh_and_earlier_stale(gate) -> None:
    """The documented comparison is at-or-after at nanosecond resolution: a log whose
    modification time equals the row's start stamp is fresh, one nanosecond earlier is stale,
    and an absent log is stale."""
    g = gate
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    stamp = next(s for kind, s, label, _ in parse_record(g.metrics)
                 if kind == "start" and label == "sweep")
    start_ns = _nanoseconds(stamp)
    log = agent_log(g, "sweep")
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("from an earlier attempt\n")
    os.utime(log, ns=(start_ns, start_ns))
    assert agent_log_fresh(g, "sweep", "sweep")
    os.utime(log, ns=(start_ns - 1, start_ns - 1))
    assert not agent_log_fresh(g, "sweep", "sweep")
    log.unlink()
    assert not agent_log_fresh(g, "sweep", "sweep")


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
    assert reuse_lines and re.fullmatch(r"reuse: hit \S+ from run \S+", reuse_lines[0]), result.stderr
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
        repo=g.repo, scratch=g.scratch, session_scratch=g.session_scratch, env=g.env, tmp=g.tmp,
        metrics=g.session_scratch / "gate-metrics-2.txt",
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


def test_a_stopped_pass_with_no_launches_composes_the_no_launches_summary(gate) -> None:
    """AC3's stopped branch: a pass that launched nothing still composes, with the no-launch wording."""
    g = gate
    record_invocation_start(g)
    record_invocation_end(g)
    assert row_labels(g.metrics) == []
    summary = composed_summary(g)
    assert "no launches" in summary
    assert "not applicable" in summary
    assert not re.search(r"<[^>]+>", summary), f"the composed summary left a placeholder: {summary}"
