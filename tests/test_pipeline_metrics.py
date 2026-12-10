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
from datetime import datetime, timezone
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
# The documented read-back of a `run` launch's held stamp: the provisional completion record the
# capture wrapper appends to the metrics file at the launch's completion, matched by the row's
# label. The label reaches the comparison through the shell environment: an awk assignment operand
# processes escape sequences, so a label carrying a backslash would miss its own provisional
# record; the environment value carries the label verbatim.
HELD_STAMP = """awk '$1 == "pending" && substr($0, length($1) + length($2) + 3) == ENVIRON["ROW_LABEL"] { print $2; exit }'"""
# The text contract pins the documented commands verbatim and the fixtures run these constants;
# these import-time checks tie the constants to the same documented text, so the two cannot drift
# apart silently. (A test-function assertion referencing the constants would instead be collected
# by the phrase extractor as fragments too generic to be unique in SKILL.md.)
assert "python3 -c '" + FRESHNESS_SCRIPT + "' '<agent log>' '<row start stamp>'" in SKILL.read_text()
assert f"stamp=$(ROW_LABEL='<row label>' {HELD_STAMP} '<metrics file>' 2>/dev/null)" in SKILL.read_text()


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
        "`references/metrics.md` defines: role, runtime, model, effort, duration, start, end, "
        "tokens and tool calls."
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


def test_the_start_timestamp_is_taken_before_the_launch_and_the_end_at_its_completion() -> None:
    assert (
        "Take the start timestamp with a command immediately before the launch and the end timestamp "
        "when the launch completes"
    ) in section()


def test_the_two_instants_are_the_rows_start_and_end_shown_to_whole_seconds() -> None:
    assert (
        "Those two instants are the row's `Start` and `End`: the summary shows each as a "
        "whole-second UTC timestamp (`YYYY-MM-DDTHH:MM:SSZ`), in the field order "
        "`references/metrics.md` defines."
    ) in section()


def test_a_subagent_launch_completes_at_its_completion_signal_not_at_dispatch() -> None:
    assert (
        "A subagent launch completes at its completion signal - the terminal completion or failure "
        "notification, or the written report artifact"
    ) in section()
    assert (
        "a launch that returns \"Async agent launched\" has not completed, the end timestamp is not "
        "taken at dispatch, and the row stays open until the completion signal arrives"
    ) in section()


def test_the_terminal_notification_precedes_the_report_artifact() -> None:
    """The completion signals have a stated precedence and a defined 'written': the terminal
    notification closes the row even if the subagent keeps working before it arrives, and the
    report artifact is the signal only where no notification reaches the spawner."""
    assert (
        "The launch completes at the first terminal completion or failure notification to arrive; "
        "the report artifact is the completion signal only on a runtime that delivers no "
        "notification to the spawner, and the report counts as written when its `REVIEW-RAN:` "
        "first line is there."
    ) in section()


def test_a_stopped_pass_with_an_in_flight_launch_closes_the_row_before_composing() -> None:
    assert (
        "A pass that stops while a subagent launch is in flight records that row's end timestamp "
        "when the in-flight launch's completion signal arrives, before it composes the summary"
    ) in section()
    assert "No row reaches the summary open" in section()


def test_a_stopped_pass_waits_only_within_the_seat_s_phase_deadline() -> None:
    """The stopped-pass wait is bounded by the seat's phase deadline, and a lost completion signal
    ends the row at the deadline expiry with a fixed-class-word stop reason, so the stopped pass
    always closes its row and always composes."""
    assert (
        "The wait is bounded: the pass waits for the completion signal no longer than the seat's "
        "phase deadline - the `--timeout` the launch was given, 900 seconds by default - measured "
        "from the row's start timestamp"
    ) in section()
    assert (
        "if no completion signal arrives by the deadline it records the row's end timestamp at the "
        "deadline expiry and the heading's stop reason names it with a fixed class word, as in "
        "`stopped: hunt no completion signal (timeout)`"
    ) in section()


def test_the_end_stamp_is_taken_before_the_launch_is_classified() -> None:
    """The end stamp ordering is in the contract, not only in the fixtures: the stamp is taken when
    the launch completes, before the reuse-line read and the freshness check, and the `run` launch
    wrapper holds it in the metrics file itself as a provisional completion record keyed by the
    row's label - the Independence rule keeps a launch timestamp in the metrics file, never in a
    side file. The wrapper keeps the launch's own exit status, the end and drop commands read the
    held stamp back from the provisional record, and a stamp that is missing, empty or older than
    the row's start is a record error."""
    assert (
        "The end timestamp is taken when the launch completes, failed or not, before the launch is "
        "classified: before the `reuse:` line is read and before the freshness check runs, so no "
        "classification helper counts as launch time."
    ) in section()
    assert (
        "A `run <phase>` launch takes the stamp in the same shell command as the launch itself and "
        "holds it in the metrics file as a provisional completion record keyed by the row's label: "
        "`<launch command>; rc=$?; "
        "printf 'pending %s %s\\n' \"$(python3 -c 'import time; n=time.time_ns(); "
        "print(f\"{n//10**9}.{n%10**9:09d}\")')\" '<row label>' >> '<metrics file>'; (exit \"$rc\")"
    ) in section()
    assert (
        "The wrapper's exit status is the launch's own: the Non-launch classification, the shard "
        "driver's stop at the first non-zero exit and the stop reason's exit code all read it"
    ) in section()
    assert (
        "The provisional record is keyed by the row's unique label, so no earlier launch's stamp "
        "can be misread, and if this launch is killed before the provisional record is written the "
        "guard below recovers to a fresh stamp; the record only appends, so the provisional line "
        "stays in the file after the end or drop line carries its stamp, and a provisional line is "
        "not a row."
    ) in section()
    assert (
        "Its `end` line then writes the held stamp read back from the provisional record with the "
        "recovery folded into the command, "
        "`stamp=$(ROW_LABEL='<row label>' awk '$1 == \"pending\" && "
        "substr($0, length($1) + length($2) + 3) == ENVIRON[\"ROW_LABEL\"] "
        "{ print $2; exit }' '<metrics file>' 2>/dev/null); "
        "[ -n \"$stamp\" ] || "
        "stamp=$(python3 -c 'import time; n=time.time_ns(); "
        "print(f\"{n//10**9}.{n%10**9:09d}\")'); "
        "printf 'end %s %s\\t%s\\t%s\\n' \"$stamp\" '<row label>' "
        "'<tokens>' '<tool calls>' >> '<metrics file>'"
    ) in section()
    assert (
        "The row label reaches the comparison through the shell environment, never an awk "
        "assignment operand: an assignment operand processes escape sequences, so a label carrying "
        "a backslash would miss its own provisional record and the guard would take a fresh stamp "
        "instead of the held one."
    ) in section()
    assert "The environment value carries the label verbatim." in section()
    assert (
        "A `run <phase>` launch's drop writes the held stamp read back from the provisional record "
        "the wrapper held at the launch's completion, before the classification below, with the "
        "same missing-or-empty guard: "
        "`stamp=$(ROW_LABEL='<row label>' awk '$1 == \"pending\" && "
        "substr($0, length($1) + length($2) + 3) == ENVIRON[\"ROW_LABEL\"] "
        "{ print $2; exit }' '<metrics file>' 2>/dev/null); "
        "[ -n \"$stamp\" ] || "
        "stamp=$(python3 -c 'import time; n=time.time_ns(); "
        "print(f\"{n//10**9}.{n%10**9:09d}\")'); "
        "printf 'drop %s %s\\n' \"$stamp\" '<row label>' "
        ">> '<metrics file>'"
    ) in section()
    assert (
        "If the held stamp is missing or empty when the `end` or `drop` line is written - the "
        "wrapper was killed before the provisional record was written - the launch is over by the "
        "time the session reads the missing record, so the guard above takes the stamp immediately "
        "with the standard stamp command and writes that stamp; the documented commands never "
        "append a missing or empty stamp, because the record only appends and a poisoned line "
        "cannot be removed by following the skill"
    ) in section()
    assert (
        "An `end` or `drop` line is written only when the stamp it carries is this row's: a stamp "
        "that is missing, empty, or older than the row's start stamp is a record error the summary "
        "refuses."
    ) in section()


def test_invocation_end_is_recorded_after_every_row_s_end() -> None:
    assert (
        "invocation_end is recorded after every opened row's end timestamp: no row's end is "
        "recorded after invocation_end, and a record whose row ends after invocation_end is a "
        "record error the summary refuses."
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
    assert (
        "A subagent launch, and a command launch with no classification step, keep the "
        "single-command form, its stamp taken when the launch ends - when the command returns, "
        "or when the subagent's completion signal arrives"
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
        "The same interpolation covers the substituted paths: a `<metrics file>`, `<agent log>` "
        "or `<session scratch>` path containing a `'` has each `'` written as `'\\''`, the "
        "shell-quoting rule in `references/runtimes.md`."
    ) in section()


def test_seat_values_are_public_display_identifiers_validated_as_data() -> None:
    assert (
        "The runtime, model and effort values the record commands interpolate carry the same "
        "constraints: no tab, no newline, no quote, no backslash, and no local path or "
        "credential-shaped value - they are the seat's public display identifiers, resolved from "
        "its configuration before recording."
    ) in section()
    assert (
        "Credential-shaped means matching a credential shape, the generic shapes the skill "
        "carries with it: a provider key prefix - `sk-`, `ghp_`, `gho_`, `ghs_`, `ghu_`, "
        "`ghr_`, `github_pat_`, `lin_api_`, an `xox`-prefixed app token, an AWS `AKIA` key or a "
        "Google `AIza` key - followed by at least eight further key characters, or a PEM "
        "private-key header."
    ) in section()
    assert (
        "The session validates each resolved value as data before the record command runs, checking "
        "the value itself and not trusting its shell quoting, because shell quoting protects the "
        "command's words but not the tab-delimited record."
    ) in section()
    assert (
        "A value that breaks a constraint is rejected without echoing it: the record is left "
        "untouched, the seat is not launched, the gate stops with a fixed reason, and the value is "
        "corrected in the seat's configuration."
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


def test_the_stop_reason_is_a_public_label_never_a_raw_diagnostic() -> None:
    assert (
        "The heading's end state or stop reason is a public label, never free text or a raw "
        "diagnostic: it is composed from the gate's public identifiers - the phase label, the step "
        "and the exit code - and a fixed failure-class word"
    ) in section()
    assert (
        "a raw diagnostic can carry a path or a secret, so it stays in the run's log and never "
        "enters the summary"
    ) in section()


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
    assert "| Role | Runtime | Model | Effort | Duration | Start | End | Tokens | Tool calls |" in text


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


# The sanitization rule the pipeline skill binds (SKILL.md Metrics): a value the record commands
# interpolate or the summary composes is a public display identifier. It carries no control
# character, no quote, no backslash, no absolute or ~ path, and no credential-shaped secret; the
# credential shapes mirror the inline list in SKILL.md, which travels with the installed skill
# (the skill runs in consumer repositories that have no leak-scan script). The patterns are a
# representative check of the fixtures; the rule in SKILL.md is the contract.
def assert_public_value(value: str, what: str) -> None:
    if re.search(r"[\t\n\r'\\\"]", value):
        raise ValueError(f"the {what} carries a control character, a quote or a backslash")
    if re.search(r"(?<![\w])[/~]", value):
        raise ValueError(f"the {what} carries a local path")
    if (
        re.search(r"\b(?:sk|gh[pousr]|github_pat|lin_api)[_-][A-Za-z0-9_-]{8,}", value)
        or re.search(r"\bxox[a-z]+[-_][A-Za-z0-9_-]{8,}", value)
        or re.search(r"\b(?:AKIA|AIza)[A-Za-z0-9_-]{8,}", value)
        or "PRIVATE KEY-----" in value
    ):
        raise ValueError(f"the {what} carries a credential-shaped value")


def record_start(g, label: str, runtime: str, model: str, effort: str) -> None:
    """The documented row start command, with the session's values filled in.

    The session validates each resolved value as data before the record command runs (SKILL.md
    Metrics, Recording a row): a value carrying a control character, a quote, a backslash, a local
    path or a credential-shaped secret is rejected, the record is left untouched and the seat is
    not launched. The reserved labels `start` and `end` are rejected the same way: they belong to
    the two gate pass timestamps, and a row holding one crashes the composer.
    """
    if label in ("start", "end"):
        raise ValueError(f"the row label {label!r} is reserved for the gate pass timestamps")
    for value, what in ((label, "row label"), (runtime, "runtime"), (model, "model"),
                        (effort, "effort")):
        assert_public_value(value, what)
    command = (
        f"printf 'start %s %s\\t%s\\t%s\\t%s\\n' \"$({STAMP})\" {shlex.quote(label)} "
        f"{shlex.quote(runtime)} {shlex.quote(model)} {shlex.quote(effort)} >> {shlex.quote(str(g.metrics))}"
    )
    subprocess.run(["bash", "-c", command], check=True, capture_output=True)


def record_pending(g, label: str) -> None:
    """The documented provisional completion record, as the `run <phase>` capture wrapper holds it.

    SKILL.md Metrics, Recording a row: a `run <phase>` launch takes the end stamp in the same
    shell command as the launch itself and appends it to the metrics file as a provisional record
    keyed by the row's label, so the stamp lands when the launch completes and before any
    classification (the reuse-line read or the freshness check), and the Independence rule keeps
    it in the metrics file, never in a side file; the end and drop lines then write the held
    stamp read back from the provisional record. Here the launch has already returned, so the
    hold runs on its own.
    """
    command = (
        f"printf 'pending %s %s\\n' \"$({STAMP})\" {shlex.quote(label)} "
        f">> {shlex.quote(str(g.metrics))}"
    )
    subprocess.run(["bash", "-c", command], check=True, capture_output=True)


def record_end(g, label: str, tokens: str = "not reported", calls: str = "not reported") -> None:
    """The documented row end command, with the session's values filled in."""
    command = (
        f"printf 'end %s %s\\t%s\\t%s\\n' \"$({STAMP})\" {shlex.quote(label)} "
        f"{shlex.quote(tokens)} {shlex.quote(calls)} >> {shlex.quote(str(g.metrics))}"
    )
    subprocess.run(["bash", "-c", command], check=True, capture_output=True)


def record_end_at(g, label: str, tokens: str = "not reported",
                  calls: str = "not reported") -> None:
    """The documented row end command for a `run` launch: it writes the held stamp read back from
    the provisional record the wrapper held at the launch's completion, before the launch was
    classified, with the documented guard - a missing or empty stamp (the wrapper was killed
    before the provisional record was written) recovers to a fresh stamp instead of poisoning
    the record."""
    command = (
        f"stamp=$(ROW_LABEL={shlex.quote(label)} {HELD_STAMP} {shlex.quote(str(g.metrics))} 2>/dev/null); "
        f"[ -n \"$stamp\" ] || stamp=$({STAMP}); "
        f"printf 'end %s %s\\t%s\\t%s\\n' \"$stamp\" {shlex.quote(label)} "
        f"{shlex.quote(tokens)} {shlex.quote(calls)} "
        f">> {shlex.quote(str(g.metrics))}"
    )
    subprocess.run(["bash", "-c", command], check=True, capture_output=True)


def record_drop(g, label: str) -> None:
    """The documented drop command, with the session's values filled in."""
    command = (
        f"printf 'drop %s %s\\n' \"$({STAMP})\" {shlex.quote(label)} "
        f">> {shlex.quote(str(g.metrics))}"
    )
    subprocess.run(["bash", "-c", command], check=True, capture_output=True)


def record_drop_at(g, label: str) -> None:
    """The documented drop command for a `run` launch: it writes the held stamp read back from the
    provisional record the wrapper held at the launch's completion, before the launch was
    classified, with the documented guard - a missing or empty stamp recovers to a fresh stamp."""
    command = (
        f"stamp=$(ROW_LABEL={shlex.quote(label)} {HELD_STAMP} {shlex.quote(str(g.metrics))} 2>/dev/null); "
        f"[ -n \"$stamp\" ] || stamp=$({STAMP}); "
        f"printf 'drop %s %s\\n' \"$stamp\" {shlex.quote(label)} "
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
    launch keeps its row. The end stamp is held in the provisional record when the launch
    completes and before the reuse-line read or the freshness check (record_pending appends the
    documented provisional record), so those helper commands are not counted as launch time;
    both the end and the drop write the held stamp read back through the documented commands.
    """
    record_pending(g, label)
    reuse_lines = [line for line in result.stderr.splitlines() if line.startswith("reuse:")]
    hit = bool(reuse_lines) and re.fullmatch(r"reuse: hit \S+ from run \S+", reuse_lines[0])
    if result.returncode == 0 and hit:
        record_drop_at(g, label)
    elif result.returncode != 0 and not agent_log_fresh(g, key, label):
        record_drop_at(g, label)
    else:
        record_end_at(g, label)


def _nanoseconds(stamp: str) -> int:
    whole, _, frac = stamp.partition(".")
    return int(whole) * 1000000000 + int((frac + "000000000")[:9])


def _format(nanoseconds: int) -> str:
    sign = "-" if nanoseconds < 0 else ""
    nanoseconds = abs(nanoseconds)
    return f"{sign}{nanoseconds // 1000000000}.{nanoseconds % 1000000000:09d}s"


def _instant(nanoseconds: int | None) -> str:
    """A recorded instant shown to whole seconds, the way the summary renders `Start` and `End`
    (SKL-240): truncated epoch seconds in RFC 3339 UTC form, or `not recorded` when absent."""
    if nanoseconds is None:
        return "not recorded"
    return datetime.fromtimestamp(nanoseconds // 1000000000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def row_instants(g, label: str) -> tuple[str, str]:
    """The row's Start and End cells: each recorded instant truncated to whole seconds, or
    `not recorded` when that record is absent (SKL-240, Rendering and missing values)."""
    stamps = {(kind, lbl): stamp for kind, stamp, lbl, _ in parse_record(g.metrics)
              if lbl not in ("start", "end")}
    return (
        _instant(_nanoseconds(stamps["start", label])) if ("start", label) in stamps else "not recorded",
        _instant(_nanoseconds(stamps["end", label])) if ("end", label) in stamps else "not recorded",
    )


def parse_record(path: Path) -> list[tuple[str, str, str, list[str]]]:
    """The metrics file as (kind, timestamp, label, fields) tuples, in recorded order.

    `pending` is the provisional completion record the `run <phase>` capture wrapper holds at the
    launch's completion: keyed by the row's label, it is not a row - the end or drop line that
    carries its stamp supersedes it, and the record only appends, so it stays in the file."""
    rows = []
    for line in path.read_text().splitlines():
        head, _, tail = line.partition("\t")
        kind, stamp, label = head.split(" ", 2)
        if kind not in ("start", "end", "drop", "pending"):
            raise ValueError(f"unknown record kind {kind!r} in {path}: {line!r}")
        rows.append((kind, stamp, label, tail.split("\t") if tail else []))
    return rows


def row_labels(path: Path) -> list[str]:
    """The row labels in launch order: their recorded start lines, minus any that were dropped.

    A row label is unique within the gate pass, so a second start for a label already started is
    a record error and raises rather than collapsing the two starts into one row.
    """
    labels = []
    dropped: set[str] = set()
    for kind, _, label, _ in parse_record(path):
        if kind == "start" and label not in ("start",):
            if label in dropped:
                raise ValueError(f"the dropped label {label!r} was reused in {path}")
            if label in labels:
                raise ValueError(f"the row label {label!r} was started twice in {path}")
            labels.append(label)
        elif kind == "drop":
            dropped.add(label)
    return [label for label in labels if label not in dropped]


def row_durations_ns(path: Path) -> dict[str, int]:
    """Each row label's duration in nanoseconds, computed exactly from its recorded timestamps.

    A dropped label is not a row: its drop line is not an end timestamp, and it is excluded
    even when a start line for it was recorded before the drop, and even when an end line for
    it was also recorded - a label both ended and dropped is a contradictory record and raises.
    The drop line's stamp follows the same rule as the end line's (SKILL.md Metrics, Recording
    a row): a stamp that is missing, empty, or older than the row's start stamp - a stamp
    misread from an earlier launch, which the wrapper's label-keyed provisional record and
    held-stamp rule keep out of the record - is a record error and raises, and so is a dropped
    label that was restarted,
    a label started, ended or dropped twice, or a row started with neither an end nor a drop.
    """
    starts: dict[str, int] = {}
    ends: dict[str, int] = {}
    dropped: dict[str, int] = {}
    for kind, stamp, label, _ in parse_record(path):
        if label in ("start", "end"):
            continue
        if kind == "start":
            if label in dropped:
                raise ValueError(f"the dropped label {label!r} was reused in {path}")
            if label in starts:
                raise ValueError(f"the row label {label!r} was started twice in {path}")
            starts[label] = _nanoseconds(stamp)
        elif kind == "end":
            if label in ends:
                raise ValueError(f"the row label {label!r} was ended twice in {path}")
            ends[label] = _nanoseconds(stamp)
        elif kind == "drop":
            if not stamp:
                raise ValueError(f"the drop of {label!r} carries no stamp in {path}")
            if label in dropped:
                raise ValueError(f"the dropped label {label!r} was dropped twice in {path}")
            dropped[label] = _nanoseconds(stamp)
    dangling = sorted(label for label in starts if label not in ends and label not in dropped)
    if dangling:
        raise ValueError(f"rows with neither an end nor a drop in {path}: {', '.join(dangling)}")
    ended_and_dropped = sorted(label for label in dropped if label in ends)
    if ended_and_dropped:
        raise ValueError(
            f"rows both ended and dropped in {path}: {', '.join(ended_and_dropped)}"
        )
    stale_drop = sorted(
        label for label in starts
        if label in dropped and dropped[label] < starts[label]
    )
    if stale_drop:
        raise ValueError(f"rows whose drop precedes their start in {path}: {', '.join(stale_drop)}")
    negative = sorted(
        label for label in starts
        if label in ends and ends[label] < starts[label]
    )
    if negative:
        raise ValueError(f"rows whose end precedes their start in {path}: {', '.join(negative)}")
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


def _escape_cell(value: str) -> str:
    r"""The shared template: in a cell value, a `|` is written as `\|` and a line break as a space."""
    return value.replace("|", "\\|").replace("\n", " ")


def _figure_total(figures: dict[str, list[str]], rows: list[str], index: int) -> str:
    """One per-figure total value: the sum of the reported figures, plus the `partial` note when
    any launch was not reported or excluded as cumulative (shared metrics reference, Run totals)."""
    if not rows:
        return "not applicable"
    values = [figures[label][index] for label in rows if len(figures[label]) > index]
    not_reported = sum(1 for v in values if v == "not reported")
    cumulative = sum(1 for v in values if v.endswith("cumulative"))
    reported = [int(v) for v in values if re.fullmatch(r"[0-9]+", v)]
    total = str(sum(reported)) if reported else "not reported"
    if not_reported or cumulative:
        return f"{total} [partial: {not_reported} not reported, {cumulative} cumulative]"
    return total


def composed_summary(g, end_state: str) -> str:
    """The gate pass's summary, composed from the record in the vendored template's shape.

    `end_state` is the heading's public end state or stop reason label; a value carrying a tab,
    a local path or a credential-shaped secret is rejected (SKILL.md Metrics, Summary). A pass
    with no launches composes the reference's no-launch form: the table is replaced by the line
    `no launches` and each per-figure total reads `not applicable`.
    """
    assert_public_value(end_state, "end state or stop reason")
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
    # SKILL.md Metrics, Gate pass timestamps: invocation_end is recorded after every opened row's
    # end timestamp; a row whose end lands after invocation_end is a record error the summary
    # refuses, not a row rendered inside an elapsed shorter than itself.
    invocation_end = stamps.get("end")
    if invocation_end is not None:
        late = sorted(
            row_label
            for kind, stamp, row_label, _ in parse_record(g.metrics)
            if kind == "end" and row_label not in ("start", "end")
            and _nanoseconds(stamp) > _nanoseconds(invocation_end)
        )
        if late:
            raise ValueError(
                f"rows whose end is recorded after invocation_end: {', '.join(late)}"
            )
    span = invocation_span_ns(g.metrics)
    elapsed = _format(span) if span is not None else "not reported"
    out = []
    table_open = False
    skip_blank = False
    for line in summary_template().splitlines():
        if skip_blank and line == "":
            skip_blank = False
            continue
        skip_blank = False
        if line.startswith("|"):
            if table_open:
                continue
            if not rows:
                out.append("no launches")
                table_open = True
            elif line.startswith("| <role>"):
                table_open = True
                for label in rows:
                    start_cell, end_cell = row_instants(g, label)
                    cells = [label, *seats[label], _format(durations[label]), start_cell, end_cell,
                             *figures[label]]
                    out.append("| " + " | ".join(_escape_cell(c) for c in cells) + " |")
            else:
                out.append(line)
            continue
        if line.startswith("<one line per extra"):
            skip_blank = True  # the gate has no extras: drop the placeholder and the blank after it
            continue
        if line.startswith("- Tokens:"):
            out.append(f"- Tokens: {_figure_total(figures, rows, 0)}")
            continue
        if line.startswith("- Tool calls:"):
            out.append(f"- Tool calls: {_figure_total(figures, rows, 1)}")
            continue
        line = (
            line.replace("<skill>", "adversarial-review-pipeline")
            .replace("<story key>", "SKL-124")
            .replace("<end state or stop reason>", end_state)
            .replace("<elapsed>", elapsed)
            .replace("<invocation_start>", stamps.get("start", "not recorded"))
            .replace("<invocation_end>", stamps.get("end", "not recorded"))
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
    """The subagent path: a dossier hunt recorded around the subagent's report is one row.

    The report artifact path is resolved before the start stamp, so the path helper is not
    counted as launch time; the report write stands in for the subagent's run, and the row's end
    timestamp is taken after it, at the completion signal.
    """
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
    artifact = artifact_paths(g)["hunt"]
    record_start(g, "hunt", "claude-code", "test/hunter", "high")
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


def test_a_background_subagent_launch_closes_its_row_at_completion_not_at_dispatch(gate) -> None:
    """An illustration of the documented recording order over a stubbed background launch, not the
    pin of AC2 - the pin is the prose contract (test_a_subagent_launch_completes_at_its_completion_
    signal_not_at_dispatch): the stub's dispatch acknowledgement is a synchronous printf, its run a
    synchronous sleep, and the test itself records the row end afterwards, so what the duration
    assertion checks is that the stub's one-second run elapsed before the row closed.

    A runtime whose subagent launch returns at dispatch behaves like the stub: the launch
    acknowledges dispatch immediately and completes later, so the row's end timestamp is taken at
    the completion signal - the written report - after the subagent's run, not at dispatch."""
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
    artifact = artifact_paths(g)["hunt"]
    record_start(g, "hunt", "claude-code", "test/hunter", "high")
    # The launch acknowledges dispatch immediately, as a background subagent's does; it has not
    # completed, so no end timestamp is taken here.
    dispatched = subprocess.run(
        ["bash", "-c", "printf 'Async agent launched\\n'"],
        check=True, capture_output=True, text=True,
    )
    assert "Async agent launched" in dispatched.stdout
    # The subagent completes later: its report is the completion signal, written after a one-second
    # run. The row closes only here.
    subprocess.run(
        ["bash", "-c", f"{{ sleep 1; printf 'REVIEW-RAN: yes\\nhunt ok\\n'; }} > {shlex.quote(str(artifact))}"],
        check=True, capture_output=True,
    )
    record_end(g, "hunt", "not reported", "not reported")
    assert row_labels(g.metrics) == ["preflight", "sweep", "hunt"]
    durations = row_durations_ns(g.metrics)
    assert durations["hunt"] >= 1_000_000_000, (
        "the row closed at dispatch, not at the completion signal: the duration does not span the "
        "subagent's one-second run"
    )


def test_a_seat_value_with_a_tab_is_rejected_and_the_record_left_untouched(gate) -> None:
    """A tab inside a seat value does not enter the tab-delimited record: the session validates
    the value as data and rejects it before the row opens, leaving the record untouched."""
    g = gate
    record_invocation_start(g)
    before = g.metrics.read_text()
    with pytest.raises(ValueError):
        record_start(g, "sweep", "opencode", "test\tmodel", "not set")
    assert g.metrics.read_text() == before, "the rejected value reached the record"
    assert row_labels(g.metrics) == []


def test_a_credential_shaped_seat_value_is_rejected_and_the_record_left_untouched(gate) -> None:
    """A credential-shaped seat value is not recorded: the session validates it as data and
    rejects it before the row opens, without echoing it into the record."""
    g = gate
    record_invocation_start(g)
    before = g.metrics.read_text()
    # Synthetic credential-shaped values, built at runtime so no credential-shaped literal sits
    # in the file; the shapes are the inline list in SKILL.md, and the AWS and Google forms
    # carry no separator after the prefix.
    pem_header = "-----BEGIN " + "OPENSSH PRIVATE KEY" + "-----"
    for credential_shaped in ("sk-" + "a1" * 12, "AKIA" + "B2" * 8, "AIza" + "S3" * 8,
                              "lin_api_" + "c3" * 12, "ghs_" + "d4" * 12, pem_header):
        with pytest.raises(ValueError):
            record_start(g, "sweep", "opencode", credential_shaped, "not set")
    assert g.metrics.read_text() == before, "the rejected value reached the record"
    assert row_labels(g.metrics) == []


def test_a_control_character_or_backslash_seat_value_is_rejected(gate) -> None:
    """A carriage return or a backslash inside a seat value does not enter the record either:
    both would corrupt the tab-delimited record or the composed table cell."""
    g = gate
    record_invocation_start(g)
    before = g.metrics.read_text()
    for bad in ("test\rmodel", "test\\model"):
        with pytest.raises(ValueError):
            record_start(g, "sweep", "opencode", bad, "not set")
    assert g.metrics.read_text() == before, "the rejected value reached the record"
    assert row_labels(g.metrics) == []


def test_a_reserved_row_label_is_rejected_and_the_record_left_untouched(gate) -> None:
    """The reserved labels `start` and `end` belong to the two gate pass timestamps: a row that
    carries one would crash the composer, so the row is refused before it opens."""
    g = gate
    record_invocation_start(g)
    before = g.metrics.read_text()
    for reserved in ("start", "end"):
        with pytest.raises(ValueError):
            record_start(g, reserved, "opencode", "test/sweeper", "not set")
    assert g.metrics.read_text() == before, "the reserved label reached the record"
    assert row_labels(g.metrics) == []


def test_a_stop_reason_carrying_a_path_is_rejected_before_the_summary(gate) -> None:
    """A raw diagnostic carrying a local path is not composed into the heading: the composer
    rejects the unsafe stop reason instead of rendering it."""
    g = gate
    record_invocation_start(g)
    record_invocation_end(g)
    with pytest.raises(ValueError):
        composed_summary(g, "stopped: sweep failed (/tmp/qa-scratch/sweep-agent.err, exit 2)")


def test_a_second_start_for_a_label_is_rejected(gate) -> None:
    """Two starts for one label do not collapse into one row with the later duration: a row label
    is unique within the gate pass, so reading a record that holds two starts for a label raises."""
    g = gate
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    record_end(g, "sweep")
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    with pytest.raises(ValueError):
        row_durations_ns(g.metrics)
    with pytest.raises(ValueError):
        row_labels(g.metrics)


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


def test_the_documented_wrapper_returns_the_launchs_own_exit_status(gate) -> None:
    """The documented `run <phase>` capture wrapper runs the launch, holds the stamp in the
    metrics file as a provisional record, and then exits with the launch's own status: a
    pre-launch refusal inside the wrapper (missing --agent-cmd, exit 2) still exits non-zero,
    the provisional record holds this launch's stamp, and the non-launch rule classifies the
    refusal as a drop, so a launch that launched nothing gets no row and the stop reason keeps
    its exit code."""
    g = gate
    record_invocation_start(g)
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    err_file = g.session_scratch / "wrap.err"
    # The documented wrapper, verbatim in shape, around a launch the script refuses before any
    # agent; the stderr redirection is a fixture detail so the classification can read it.
    wrapper = (
        f"bash {shlex.quote(str(SCRIPT))} run sweep --repo {shlex.quote(str(g.repo))} "
        f"--base HEAD --scratch {shlex.quote(str(g.scratch))} --model test/sweeper "
        f"2> {shlex.quote(str(err_file))}; "
        f"rc=$?; printf 'pending %s %s\\n' \"$({STAMP})\" 'sweep' "
        f">> {shlex.quote(str(g.metrics))}; "
        f"(exit \"$rc\")"
    )
    wrapped = subprocess.run(
        ["bash", "-c", wrapper], capture_output=True, text=True, env=g.env,
    )
    assert wrapped.returncode == 2, wrapped.stdout + wrapped.stderr
    held = [stamp for kind, stamp, lbl, _ in parse_record(g.metrics)
            if kind == "pending" and lbl == "sweep"]
    assert held, "the wrapper left no provisional record"
    # The refusal is classified with the stamp the wrapper itself held - not a fresh one -
    # so the test proves the recorded timestamp is the wrapper's held stamp.
    assert wrapped.returncode != 0 and not agent_log_fresh(g, "sweep", "sweep")
    record_drop_at(g, "sweep")
    assert row_labels(g.metrics) == [], "the pre-launch refusal kept a row"
    assert "sweep" not in row_durations_ns(g.metrics)
    drops = [stamp for kind, stamp, lbl, _ in parse_record(g.metrics)
             if kind == "drop" and lbl == "sweep"]
    assert drops == held, "the recorded stamp is not the wrapper's held stamp"


def test_the_documented_wrapper_holds_a_stamp_that_closes_a_kept_row(gate) -> None:
    """The documented wrapper and the classification together on the kept path: a successful
    launch holds its stamp in the provisional record, the fresh agent log keeps the row, and the
    end line carries the wrapper's held stamp - not a fresh one taken at classification time."""
    g = gate
    record_invocation_start(g)
    # The script requires a preflight at this head before any phase run; here it is a fixture
    # step, and the test asserts on the sweep row the wrapper holds and the classification closes.
    preflight(g)
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    wrapper = (
        f"bash {shlex.quote(str(SCRIPT))} run sweep --repo {shlex.quote(str(g.repo))} "
        f"--base HEAD --scratch {shlex.quote(str(g.scratch))} --model test/sweeper "
        f"--agent-cmd {shlex.quote(QUIET_SWEEP_AGENT)}; "
        f"rc=$?; printf 'pending %s %s\\n' \"$({STAMP})\" 'sweep' "
        f">> {shlex.quote(str(g.metrics))}; "
        f"(exit \"$rc\")"
    )
    wrapped = subprocess.run(
        ["bash", "-c", wrapper], capture_output=True, text=True, env=g.env,
    )
    assert wrapped.returncode == 0, wrapped.stdout + wrapped.stderr
    held = [stamp for kind, stamp, lbl, _ in parse_record(g.metrics)
            if kind == "pending" and lbl == "sweep"]
    assert held, "the wrapper left no provisional record"
    assert agent_log_fresh(g, "sweep", "sweep")
    record_end_at(g, "sweep")
    record_invocation_end(g)
    assert row_labels(g.metrics) == ["sweep"]
    ends = [stamp for kind, stamp, lbl, _ in parse_record(g.metrics)
            if kind == "end" and lbl == "sweep"]
    assert ends == held, "the end line does not carry the wrapper's held stamp"


def test_the_held_stamp_read_back_carries_a_backslash_bearing_label_verbatim(gate) -> None:
    """A row label may carry a backslash - the label rules bar a tab, a newline and a quote, not a
    backslash - and the end line must write the held stamp for such a label, not miss the
    provisional record and fall back to a fresh stamp taken at classification time. The label
    reaches the comparison through the shell environment, which carries it verbatim; an awk
    assignment operand would process its escape sequences and miss. The start line is written with
    the documented command directly: the record_start fixture's representative value check is
    stricter than the label rule, and the rule in SKILL.md is the contract."""
    g = gate
    record_invocation_start(g)
    label = "hunt\\1"
    subprocess.run(
        ["bash", "-c",
         f"printf 'start %s %s\\t%s\\t%s\\t%s\\n' \"$({STAMP})\" {shlex.quote(label)} "
         f"opencode test/sweeper 'not set' >> {shlex.quote(str(g.metrics))}"],
        check=True, capture_output=True,
    )
    record_pending(g, label)
    record_end_at(g, label)
    record_invocation_end(g)
    held = [stamp for kind, stamp, lbl, _ in parse_record(g.metrics)
            if kind == "pending" and lbl == label]
    assert held, "the provisional record left no held stamp"
    ends = [stamp for kind, stamp, lbl, _ in parse_record(g.metrics)
            if kind == "end" and lbl == label]
    assert ends == held, "the end line does not carry the held stamp for the backslash label"
    assert row_labels(g.metrics) == [label]


def test_the_held_stamp_drop_read_back_carries_a_backslash_bearing_label_verbatim(gate) -> None:
    """The drop line follows the same read-back rule as the end line: a label carrying a
    backslash writes the held stamp, not a fresh one - the label reaches the comparison through
    the shell environment, which carries it verbatim."""
    g = gate
    record_invocation_start(g)
    label = "drop\\2"
    subprocess.run(
        ["bash", "-c",
         f"printf 'start %s %s\\t%s\\t%s\\t%s\\n' \"$({STAMP})\" {shlex.quote(label)} "
         f"opencode test/sweeper 'not set' >> {shlex.quote(str(g.metrics))}"],
        check=True, capture_output=True,
    )
    record_pending(g, label)
    record_drop_at(g, label)
    held = [stamp for kind, stamp, lbl, _ in parse_record(g.metrics)
            if kind == "pending" and lbl == label]
    assert held, "the provisional record left no held stamp"
    drops = [stamp for kind, stamp, lbl, _ in parse_record(g.metrics)
             if kind == "drop" and lbl == label]
    assert drops == held, "the drop line does not carry the held stamp for the backslash label"
    assert row_labels(g.metrics) == []


def test_a_row_ending_before_its_start_is_refused(gate) -> None:
    """A stamp misread from an earlier launch - the row's end older than its start - is a record
    error the summary refuses, never a negative duration rendered into the table."""
    g = gate
    record_invocation_start(g)
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    earlier = "1000.000000000"
    subprocess.run(
        ["bash", "-c",
         f"printf 'end %s %s\\t%s\\t%s\\n' {shlex.quote(earlier)} 'sweep' 'not reported' "
         f"'not reported' >> {shlex.quote(str(g.metrics))}"],
        check=True, capture_output=True,
    )
    record_invocation_end(g)
    with pytest.raises(ValueError):
        composed_summary(g, "converged")


def test_a_row_with_a_bad_drop_stamp_is_refused(gate) -> None:
    """The drop line's stamp follows the same rule as the end line's: an empty stamp (the missing
    stamp file's empty cat) or one older than the row's start is a record error the summary
    refuses, and a label both ended and dropped is a contradictory record."""
    g = gate
    record_invocation_start(g)
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    subprocess.run(
        ["bash", "-c",
         f"printf 'drop %s %s\\n' '' 'sweep' >> {shlex.quote(str(g.metrics))}"],
        check=True, capture_output=True,
    )
    record_invocation_end(g)
    with pytest.raises(ValueError):
        composed_summary(g, "converged")
    stale = g.session_scratch / "stale.1"
    stale.write_text(
        "start 2000.000000000 start\n"
        "start 2000.100000000 sweep\topencode\ttest/sweeper\tnot set\n"
        "drop 1999.000000000 sweep\n"  # an earlier launch's stamp
        "end 2001.000000000 end\n"
    )
    with pytest.raises(ValueError):
        row_durations_ns(stale)
    both = g.session_scratch / "both.1"
    both.write_text(
        "start 2000.000000000 start\n"
        "start 2000.100000000 sweep\topencode\ttest/sweeper\tnot set\n"
        "end 2000.200000000 sweep\tnot reported\tnot reported\n"
        "drop 2000.300000000 sweep\n"  # a contradictory record
        "end 2001.000000000 end\n"
    )
    with pytest.raises(ValueError):
        row_durations_ns(both)


def test_the_documented_recovery_closes_a_killed_wrapper_s_row(gate) -> None:
    """The killed-wrapper path end to end: the wrapper was killed before the provisional record
    was written, the record holds no pending line for the row, and the documented guarded
    commands recover to a fresh stamp - the record never carries a missing or empty stamp, and
    the stopped pass composes."""
    g = gate
    record_invocation_start(g)
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    # The wrapper was killed before the provisional record: no pending line was appended.
    assert not [kind for kind, _, _, _ in parse_record(g.metrics) if kind == "pending"]
    record_end_at(g, "sweep")
    record_invocation_end(g)
    assert row_labels(g.metrics) == ["sweep"]
    summary = composed_summary(g, "stopped: sweep no completion signal (killed)")
    assert "sweep" in summary
    # The drop path recovers the same way: a second row, dropped through the same guard.
    record_start(g, "hunt", "opencode", "test/hunter", "not set")
    record_drop_at(g, "hunt")
    assert "hunt" not in row_labels(g.metrics)
    assert "hunt" not in row_durations_ns(g.metrics)


def test_a_label_ended_or_dropped_twice_is_refused(gate) -> None:
    """A second end or drop line for one label is a record error, never an overwrite that hides
    an earlier stale stamp from the summary's checks."""
    g = gate
    double_drop = g.session_scratch / "double-drop.1"
    double_drop.write_text(
        "start 2000.000000000 start\n"
        "start 2000.100000000 sweep\topencode\ttest/sweeper\tnot set\n"
        "drop 1999.000000000 sweep\n"   # a stale first drop
        "drop 2000.200000000 sweep\n"   # a recovery append: must not hide the stale one
        "end 2001.000000000 end\n"
    )
    with pytest.raises(ValueError):
        row_durations_ns(double_drop)
    double_end = g.session_scratch / "double-end.1"
    double_end.write_text(
        "start 2000.000000000 start\n"
        "start 2000.100000000 sweep\topencode\ttest/sweeper\tnot set\n"
        "end 1999.000000000 sweep\tnot reported\tnot reported\n"
        "end 2000.200000000 sweep\tnot reported\tnot reported\n"
        "end 2001.000000000 end\n"
    )
    with pytest.raises(ValueError):
        row_durations_ns(double_end)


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
    summary = composed_summary(g, "converged")
    assert not re.search(r"<[^>]+>", summary), f"the composed summary left a placeholder: {summary}"
    for path in (g.scratch, g.repo, g.tmp):
        assert str(path) not in summary, f"the summary carries a local path: {path}"


def test_a_stopped_pass_with_no_launches_composes_the_no_launches_summary(gate) -> None:
    """AC3's stopped branch: a pass that launched nothing still composes, with the no-launch wording."""
    g = gate
    record_invocation_start(g)
    record_invocation_end(g)
    assert row_labels(g.metrics) == []
    summary = composed_summary(g, "stopped: sweep failed (exit 17)")
    assert "no launches" in summary
    assert "not applicable" in summary
    assert not re.search(r"<[^>]+>", summary), f"the composed summary left a placeholder: {summary}"


def test_the_composed_summary_matches_the_expected_for_a_launched_pass(gate) -> None:
    """The complete summary of a converged launched pass: the heading, one row per launch with its
    seat fields, and the per-figure totals carrying the partial note (every launch not reported)."""
    g = gate
    record_invocation_start(g)
    record_start(g, "preflight", "command", "not set", "not set")
    preflight(g)
    record_end(g, "preflight")
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    assert run_sweep(g).returncode == 0
    record_end(g, "sweep")
    record_invocation_end(g)
    durations = row_durations_ns(g.metrics)
    stamps = {kind: stamp for kind, stamp, label, _ in parse_record(g.metrics)
              if label in ("start", "end")}
    expected = "\n".join([
        "Run metrics: adversarial-review-pipeline SKL-124 - converged",
        "",
        "| Role | Runtime | Model | Effort | Duration | Start | End | Tokens | Tool calls |",
        "|---|---|---|---|---|---|---|---|---|",
        f"| preflight | command | not set | not set | {_format(durations['preflight'])} "
        f"| {row_instants(g, 'preflight')[0]} | {row_instants(g, 'preflight')[1]} "
        "| not reported | not reported |",
        f"| sweep | opencode | test/sweeper | not set | {_format(durations['sweep'])} "
        f"| {row_instants(g, 'sweep')[0]} | {row_instants(g, 'sweep')[1]} "
        "| not reported | not reported |",
        "",
        "Totals",
        f"- Elapsed wall-clock: {_format(invocation_span_ns(g.metrics))} "
        f"({stamps['start']} to {stamps['end']})",
        "- Tokens: not reported [partial: 2 not reported, 0 cumulative]",
        "- Tool calls: not reported [partial: 2 not reported, 0 cumulative]",
    ])
    assert composed_summary(g, "converged") == expected


def test_the_composed_summary_matches_the_expected_for_a_stopped_pass(gate) -> None:
    """The complete summary of a stopped pass: the public stop reason in the heading, the rows
    recorded before the stop, and the per-figure totals carrying the partial note."""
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
    assert result.returncode == 15, result.stdout + result.stderr
    record_after_launch(g, "sweep", result, "sweep")
    record_invocation_end(g)
    stop_reason = f"stopped: sweep failed (exit {result.returncode})"
    durations = row_durations_ns(g.metrics)
    stamps = {kind: stamp for kind, stamp, label, _ in parse_record(g.metrics)
              if label in ("start", "end")}
    expected = "\n".join([
        f"Run metrics: adversarial-review-pipeline SKL-124 - {stop_reason}",
        "",
        "| Role | Runtime | Model | Effort | Duration | Start | End | Tokens | Tool calls |",
        "|---|---|---|---|---|---|---|---|---|",
        f"| preflight | command | not set | not set | {_format(durations['preflight'])} "
        f"| {row_instants(g, 'preflight')[0]} | {row_instants(g, 'preflight')[1]} "
        "| not reported | not reported |",
        f"| sweep | opencode | test/sweeper | not set | {_format(durations['sweep'])} "
        f"| {row_instants(g, 'sweep')[0]} | {row_instants(g, 'sweep')[1]} "
        "| not reported | not reported |",
        "",
        "Totals",
        f"- Elapsed wall-clock: {_format(invocation_span_ns(g.metrics))} "
        f"({stamps['start']} to {stamps['end']})",
        "- Tokens: not reported [partial: 2 not reported, 0 cumulative]",
        "- Tool calls: not reported [partial: 2 not reported, 0 cumulative]",
    ])
    assert composed_summary(g, stop_reason) == expected


def test_the_composed_summary_handles_a_missing_invocation_timestamp(gate) -> None:
    """A record without invocation_start or invocation_end still composes: the elapsed wall-clock
    reads not reported and each timestamp that was not recorded reads not recorded."""
    g = gate
    record_start(g, "preflight", "command", "not set", "not set")
    preflight(g)
    record_end(g, "preflight")
    summary = composed_summary(g, "converged")
    assert "- Elapsed wall-clock: not reported (not recorded to not recorded)" in summary
    assert not re.search(r"<[^>]+>", summary), f"the composed summary left a placeholder: {summary}"


def test_the_composed_summary_refuses_a_record_with_an_open_row(gate) -> None:
    """No row reaches the summary open: a record whose row was started but has neither an end nor
    a drop cannot compose. This is what keeps a stopped pass with an in-flight launch from reaching
    the summary with an open row - the pass must close the row at the completion signal first."""
    g = gate
    record_invocation_start(g)
    record_start(g, "hunt", "claude-code", "test/hunter", "high")
    # The subagent launch is in flight: the row is open, with no end or drop recorded yet.
    record_invocation_end(g)
    with pytest.raises(ValueError):
        composed_summary(g, "converged")


def test_a_stopped_pass_closes_an_in_flight_row_at_the_deadline_expiry(gate) -> None:
    """The bounded wait's record: a stopped pass whose in-flight launch never delivered a
    completion signal records the row's end at the deadline expiry, then invocation_end, and the
    summary composes with a defined duration for that row and the fixed-class-word stop reason."""
    g = gate
    record_invocation_start(g)
    record_start(g, "hunt", "claude-code", "test/hunter", "high")
    # The wait runs to the deadline: the stub's run stands in for it, and no completion signal
    # arrives, so the row's end is recorded at the deadline expiry.
    subprocess.run(["bash", "-c", "sleep 1"], check=True, capture_output=True)
    record_end(g, "hunt")
    record_invocation_end(g)
    summary = composed_summary(g, "stopped: hunt no completion signal (timeout)")
    assert row_durations_ns(g.metrics)["hunt"] >= 1_000_000_000
    assert "| hunt | claude-code | test/hunter | high |" in summary
    assert not re.search(r"<[^>]+>", summary), f"the composed summary left a placeholder: {summary}"


def test_the_composed_summary_refuses_a_row_ended_after_invocation_end(gate) -> None:
    """invocation_end is recorded after every opened row's end timestamp: a record whose row end
    lands after invocation_end is a record error the summary refuses, not a row rendered inside an
    elapsed shorter than itself."""
    g = gate
    record_invocation_start(g)
    record_start(g, "sweep", "opencode", "test/sweeper", "not set")
    record_invocation_end(g)
    record_end(g, "sweep")  # the row closes after invocation_end: the record is out of order
    with pytest.raises(ValueError):
        composed_summary(g, "converged")


def test_a_pipe_in_a_cell_value_is_escaped(gate) -> None:
    r"""In a cell value a `|` is written as `\|` (shared metrics reference), so a pipe in a seat
    value does not break the table into extra columns."""
    g = gate
    record_invocation_start(g)
    record_start(g, "sweep", "opencode", "test|sweeper", "not set")
    record_end(g, "sweep")
    record_invocation_end(g)
    summary = composed_summary(g, "converged")
    assert r"| sweep | opencode | test\|sweeper | not set |" in summary
