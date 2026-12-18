"""Contract checks for the story-to-done skill: what its scripts, schema and eval case do.

The skill's prose is not pinned here. Every test runs code - the profile schema, the shell forms
the metrics protocol documents, the summary script, the eval case's grader, runtime and runner -
or checks structure a machine depends on.
"""

import contextlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import types
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest import mock

import jsonschema
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = ROOT / "skills" / "story-to-done"
SKILL = SKILL_DIR / "SKILL.md"
PROTOCOL = SKILL_DIR / "references" / "metrics-protocol.md"
SUMMARY_SCRIPT = SKILL_DIR / "scripts" / "metrics-summary.sh"
# No GIT_* variable of the caller reaches a git this file starts, so a repository it builds is
# the one git reads.
ENV = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}


def load_source(path: Path, name: str, file: Path | None = None) -> types.ModuleType:
    """The script as a module, without running its `__main__` block or writing bytecode."""
    module = types.ModuleType(name)
    module.__file__ = str(file or path)
    exec(compile(path.read_text(), str(path), "exec"), module.__dict__)
    return module


SCHEMA = json.loads((ROOT / "profile" / "schema.json").read_text())
SEAT = {"name": "Engineer", "runtime": "opencode", "model": "example/strong", "effort": "high"}
COMMAND_SEAT = {
    "name": "Engineer",
    "runtime": "command",
    "model": "example/strong",
    "command": 'agent --model "{model}#{effort}" --title "{session_title}" --file "{prompt_file}" > "{output_file}"',
}


def profile_with(story_to_done) -> dict:
    return {"version": 1, "project": {"name": "Example"}, "story_to_done": story_to_done}


VALIDATOR = jsonschema.Draft202012Validator(SCHEMA)


def schema_errors(instance: dict) -> list[str]:
    return [e.message for e in VALIDATOR.iter_errors(instance)]


def test_schema_accepts_a_story_to_done_seat_pair() -> None:
    assert not schema_errors(profile_with({"engineer": SEAT, "qa": COMMAND_SEAT}))
    assert not schema_errors(profile_with({"engineer": {"runtime": "codex", "model": "example/strong"}, "qa": SEAT}))
    # A '#' inside a word is not a shell comment.
    hash_in_word = 'agent --tag build#1 --model "{model}#{effort}" --title "{session_title}" --file "{prompt_file}" > "{output_file}"'
    assert not schema_errors(profile_with({"engineer": COMMAND_SEAT | {"command": hash_in_word}, "qa": SEAT}))
    effort = SCHEMA["$defs"]["story_to_done_seat"]["properties"]["effort"]
    assert effort["enum"] == ["low", "medium", "high", "xhigh", "max"]
    assert effort["default"] == "high"


@pytest.mark.parametrize("word", ["'release #1'", "'release;#1'", "release\\;#1", "release\\ #1", "'v1'#2", '"v1"#2', "release\\\n#1"])
def test_schema_accepts_a_hash_the_shell_keeps_as_text(word) -> None:
    # Single quotes, an escape or a closing quote keep the next '#' inside the word.
    command = f'agent --tag {word} --model "{{model}}#{{effort}}" --title "{{session_title}}" --file "{{prompt_file}}" > "{{output_file}}"'
    assert not schema_errors(profile_with({"engineer": COMMAND_SEAT | {"command": command}, "qa": SEAT}))


@pytest.mark.parametrize(
    "story_to_done",
    [
        {"engineer": SEAT},
        {"qa": SEAT},
        {"engineer": SEAT, "qa": SEAT, "extra": SEAT},
        {"engineer": {k: v for k, v in SEAT.items() if k != "model"}, "qa": SEAT},
        {"engineer": SEAT | {"family": "example"}, "qa": SEAT},
        {"engineer": SEAT | {"effort": "extreme"}, "qa": SEAT},
        {"engineer": SEAT | {"runtime": "shell"}, "qa": SEAT},
        {"engineer": {k: v for k, v in COMMAND_SEAT.items() if k != "command"}, "qa": SEAT},
        {"engineer": COMMAND_SEAT | {"command": 'agent --model "example/strong#high"'}, "qa": SEAT},
        {"engineer": COMMAND_SEAT | {"command": 'agent --model "{model}#high"'}, "qa": SEAT},
        {"engineer": {k: v for k, v in SEAT.items() if k != "runtime"}, "qa": SEAT},
        {"engineer": COMMAND_SEAT | {"model": 'x"; touch /tmp/p; "'}, "qa": SEAT},
        {"engineer": COMMAND_SEAT | {"model": "$(printf INJECTED >&2)"}, "qa": SEAT},
        {"engineer": COMMAND_SEAT | {"model": "-rf"}, "qa": SEAT},
        {"engineer": COMMAND_SEAT | {"command": 'agent --model "{model}#{effort}" --title "{session_title}" > "{output_file}"'}, "qa": SEAT},
        {"engineer": COMMAND_SEAT | {"command": 'agent --model "{model}#{effort}" --title "{session_title}" --file "{prompt_file}"'}, "qa": SEAT},
        {"engineer": COMMAND_SEAT | {"command": 'agent --model "{model}#{effort}" --file "{prompt_file}" > "{output_file}"'}, "qa": SEAT},
        {"engineer": COMMAND_SEAT | {"command": 'agent --model {model}#{effort} --title "{session_title}" --file "{prompt_file}" > "{output_file}"'}, "qa": SEAT},
        {"engineer": COMMAND_SEAT | {"command": 'agent --model "x" --title "t" --file "f" > "o" # {model} {effort} {session_title} {prompt_file} {output_file}'}, "qa": SEAT},
        {"engineer": COMMAND_SEAT | {"command": 'agent --model x # "{model}" "{effort}" "{prompt_file}" "{output_file}" "{session_title}"'}, "qa": SEAT},
        {"engineer": COMMAND_SEAT | {"command": 'agent --model {model}#{effort} --title {session_title} --file {prompt_file} > {output_file} # "{model}" "{effort}" "{prompt_file}" "{output_file}" "{session_title}"'}, "qa": SEAT},
        {"engineer": COMMAND_SEAT | {"command": 'printf run \\" # {model} {effort} {prompt_file} {output_file} {session_title}'}, "qa": SEAT},
        {"engineer": COMMAND_SEAT | {"model": "example/strong\n"}, "qa": SEAT},
        {"engineer": {"runtime": "codex", "model": "x; touch /tmp/p"}, "qa": SEAT},
        {"engineer": {"runtime": "codex", "model": "example/strong\n"}, "qa": SEAT},
    ],
    ids=["no-qa", "no-engineer", "extra-seat", "no-model", "family", "bad-effort", "bad-runtime",
         "command-without-command", "command-without-placeholders", "command-without-effort", "no-runtime",
         "command-model-with-shell-text", "command-model-with-substitution", "command-model-like-an-option", "command-without-prompt-file",
         "command-without-output-file", "command-without-session-title", "command-with-unquoted-model",
         "command-with-placeholders-only-in-a-comment", "command-with-quoted-placeholders-only-in-a-comment",
         "command-with-unquoted-placeholders-and-a-quoted-comment-copy", "command-with-an-escaped-quote-before-a-comment",
         "command-model-with-trailing-newline",
         "codex-model-with-shell-text", "codex-model-with-trailing-newline"],
)
def test_schema_refuses_a_malformed_story_to_done(story_to_done) -> None:
    assert schema_errors(profile_with(story_to_done))


@pytest.mark.parametrize("operator", [";", "&", "|", "<", ">", "(", ")", "`"])
def test_schema_refuses_placeholders_in_a_comment_after_a_shell_operator(operator) -> None:
    # A '#' right after a shell operator starts a comment, like one after whitespace.
    command = f'agent --model x{operator}# "{{model}}" "{{effort}}" "{{prompt_file}}" "{{output_file}}" "{{session_title}}"'
    assert schema_errors(profile_with({"engineer": COMMAND_SEAT | {"command": command}, "qa": SEAT}))


@pytest.mark.parametrize("prefix", ["printf live \\\n", "printf live;\\\n", "\\\n", "printf live \\\n\\\n"])
def test_schema_refuses_placeholders_in_a_comment_after_a_line_continuation(prefix) -> None:
    # The shell removes a backslash-newline first, so the '#' keeps whatever precedes the continuation.
    command = prefix + '# "{model}" "{effort}" "{prompt_file}" "{output_file}" "{session_title}"'
    assert schema_errors(profile_with({"engineer": COMMAND_SEAT | {"command": command}, "qa": SEAT}))


@pytest.mark.parametrize("path", [ROOT / "profile" / "example.yaml", ROOT / ".agent-skills" / "profile.yaml"],
                         ids=["example", "repository"])
def test_the_shipped_profiles_seat_story_to_done_with_valid_command_seats(path: Path) -> None:
    seats = yaml.safe_load(path.read_text())["story_to_done"]
    assert not schema_errors(profile_with(seats))
    for seat in seats.values():
        assert seat["runtime"] == "command", seat
        # A shell-launched agent never keeps the terminal as its stdin.
        assert "< /dev/null" in seat["command"], seat["command"]


def test_every_relative_link_in_the_skill_resolves() -> None:
    documents = [SKILL, *sorted((SKILL_DIR / "references").glob("*.md"))]
    missing = []
    for document in documents:
        for target in re.findall(r"\]\(([^)\s]+)\)", document.read_text()):
            target = target.split("#", 1)[0]
            if target and "://" not in target and not target.startswith("<"):
                if not (document.parent / target).exists():
                    missing.append(f"{document.relative_to(ROOT)}: {target}")
    assert not missing


# The shell forms the metrics protocol documents. Each is taken from the protocol by its
# placeholders, never by its wording, and then run, so the test runs what a coordinator is told to.


def protocol_blocks() -> list[str]:
    return re.findall(r"```sh\n(.*?)```", PROTOCOL.read_text(), re.DOTALL)


def protocol_form(placeholder: str) -> str:
    forms = [block for block in protocol_blocks() if placeholder in block]
    assert len(forms) == 1, f"the protocol must give exactly one fenced form with {placeholder}"
    return forms[0]


def protocol_command(pattern: str) -> str:
    commands = re.findall(pattern, PROTOCOL.read_text())
    assert len(commands) == 1, f"the protocol must give exactly one command matching {pattern}"
    return commands[0]


START_FORM = protocol_form("<scratch creation>")
WRAPPER = protocol_form("<command>")
ROLE_START = protocol_command(r"`(f='<metrics file>'; printf 'start [^`]*)`")
ROLE_END = protocol_command(r"`(f='<metrics file>'; printf 'end [^`]*)`")
EXTRA_WRITE = protocol_command(r"`(f='<metrics file>'; printf 'extra [^`]*)`")
RECOVERY = protocol_command(r"`(printf 'end [^`]*<killed row label>[^`]*)`")
END_FORM = protocol_command(r"`(sh '<skill dir>/[^`]*)`")


def quoted(path: object) -> str:
    """The text as it reads inside a single-quoted shell word."""
    return str(path).replace("'", "'\\''")


def sh(script: str, **options) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, **options)


def start_form(creation: str) -> str:
    return START_FORM.replace("<scratch creation>", creation)


def wrapper_script(record: Path, command: str, label: str = "probe") -> str:
    # The command goes in first, so a label that itself reads `<command>` stays literal.
    script = WRAPPER.replace("<command>", command, 1)
    return script.replace("<row label>", label).replace("<metrics file>", quoted(record))


def filled(command: str, record: Path, **values: str) -> str:
    result = command.replace("<metrics file>", quoted(record))
    for placeholder, value in values.items():
        name = f"<{placeholder.replace('_', ' ')}>"
        assert name in result, f"{command} carries no {name}"
        result = result.replace(name, value)
    return result


def read_rows(record: Path) -> list[tuple[str, str, str]]:
    """Each start or end line as (kind, stamp, label), the label without its tab-separated cells."""
    rows = []
    for line in record.read_text().splitlines():
        parts = line.split(" ", 2)
        if len(parts) == 3 and parts[0] in ("start", "end"):
            rows.append((parts[0], parts[1], parts[2].split("\t", 1)[0]))
    return rows


def kinds(record: Path) -> list[tuple[str, str]]:
    return [(kind, label) for kind, _, label in read_rows(record)]


def stamps(record: Path) -> dict[tuple[str, str], str]:
    return {(kind, label): stamp for kind, stamp, label in read_rows(record)}


def end_form(record: Path, date: str | None = None, awk: str | None = None,
             redirect: str = "") -> subprocess.CompletedProcess[str]:
    """Run the documented end form, on the live clock or on a `date` that prints `date`."""
    env = dict(ENV)
    if date is not None or awk is not None:
        bin_dir = Path(tempfile.mkdtemp(dir=record.parent, prefix="bin-"))
        if date is not None:
            (bin_dir / "date").write_text(f"#!/bin/sh\ncat <<'STAMP'\n{date}\nSTAMP\n")
            (bin_dir / "date").chmod(0o755)
        if awk is not None:
            (bin_dir / "awk").symlink_to(awk)
        env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
    script = END_FORM.replace("<skill dir>", quoted(SKILL_DIR)).replace("<metrics file>", quoted(record))
    return sh(script + redirect, env=env)


def seconds(start: str, end: str) -> str:
    return f"{Decimal(end) - Decimal(start):.9f}s"


def rfc3339(stamp: str) -> str:
    """The instant to whole seconds, truncated on the string so no float rounds it up."""
    return datetime.fromtimestamp(int(stamp.split(".", 1)[0]), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def table(stdout: str) -> dict[str, list[str]]:
    rows = [line.strip().strip("|").split(" | ") for line in stdout.splitlines() if line.startswith("| ")][1:]
    return {cells[0].strip(): [cell.strip() for cell in cells] for cells in rows}


def test_the_start_form_creates_the_scratch_directory_and_times_itself(tmp_path: Path) -> None:
    runtimes = (SKILL_DIR / "references" / "runtimes.md").read_text()
    creation = [block for block in re.findall(r"```bash\n(.*?)```", runtimes, re.DOTALL)
                if 'scratch="$(mktemp -d' in block]
    assert len(creation) == 1, "references/runtimes.md must give exactly one scratch-directory creation"
    base = tmp_path / "base"
    result = sh(f"scratch_base='{quoted(base)}'\n" + start_form(creation[0]))
    assert result.returncode == 0, result.stderr
    assert len(result.stdout.splitlines()) == 1, "the start form prints the scratch path once"
    scratch = Path(result.stdout.strip())
    assert scratch.parent == base and scratch.is_dir(), "the start form creates the scratch directory"
    rows = read_rows(scratch / "metrics.txt")
    assert [(kind, label) for kind, _, label in rows] == [("start", "start"), ("end", "start")]
    assert Decimal(rows[1][1]) >= Decimal(rows[0][1]) > 1_000_000_000, "the start row is stamped in order"


def test_a_start_form_that_cannot_record_its_row_fails(tmp_path: Path) -> None:
    handed = tmp_path / "not a directory"
    handed.write_text("")
    result = sh(start_form(f"scratch='{quoted(handed)}'"))
    assert result.returncode != 0, "a start form that writes no start row must exit non-zero"
    assert "metrics.txt" in result.stderr, "the start row's write is what fails"
    assert handed.read_text() == ""


def test_the_timing_wrapper_brackets_the_command_and_keeps_its_exit_status(tmp_path: Path) -> None:
    record = tmp_path / "metrics.txt"
    middle = tmp_path / "middle"
    assert sh(wrapper_script(record, f"date -u +%s.%N > '{middle}'", "timed")).returncode == 0
    (_, start, _), (_, end, _) = read_rows(record)
    assert Decimal(start) <= Decimal(middle.read_text().strip()) <= Decimal(end), (
        "the start line is stamped before the command runs and the end line after it"
    )
    cases = (("true", 0), ("false", 1), ("sh -c 'exit 7'", 7), ("exit 3", 3), ("set -e; false; true", 1))
    for count, (command, status) in enumerate(cases, start=2):
        assert sh(wrapper_script(record, command)).returncode == status, f"{command} must keep exit status {status}"
        assert kinds(record)[-2:] == [("start", "probe"), ("end", "probe")], f"{command}: both lines"
        assert len(read_rows(record)) == 2 * count


def test_no_command_can_lose_or_corrupt_its_row(tmp_path: Path) -> None:
    (tmp_path / "a b").mkdir()
    record = tmp_path / "a b" / "metrics.txt"
    label = "row $(printf injected) <command>"
    commands = [
        "true # a trailing comment",
        "true;",
        "true & wait",
        "s=0; f=/dev/null; rc=0",
        "date() { printf 0; }; printf() { :; }",
        "PATH=/nonexistent",
        "exec true",
        "cd /",
        "trap 'exit 9' EXIT",
    ]
    for count, command in enumerate(commands, start=1):
        sh(wrapper_script(record, command, label))
        rows = read_rows(record)
        assert len(rows) == 2 * count, f"{command}: one start and one end line per launch"
        (start_kind, start, start_label), (end_kind, end, end_label) = rows[-2:]
        assert (start_kind, end_kind) == ("start", "end"), f"{command}: start line, then end line"
        assert start_label == end_label == label, f"{command}: the label is literal"
        assert Decimal(end) >= Decimal(start) > 1_000_000_000, f"{command}: both timestamps are real and ordered"


def test_a_failed_metrics_write_shows_an_error_and_keeps_the_exit_status(tmp_path: Path) -> None:
    blocker = tmp_path / "not a directory"
    blocker.write_text("")
    record = blocker / "metrics.txt"
    for command, status in (("true", 0), ("exit 4", 4)):
        result = sh(wrapper_script(record, command))
        assert result.returncode == status, f"{command}: the wrapper keeps the command's exit status"
        errors = [line for line in result.stderr.splitlines() if str(record) in line]
        assert len(errors) == 2, f"{command}: the failed start and end writes each show an error naming the file"


def test_a_killed_command_keeps_its_start_line_and_the_recovery_ends_it(tmp_path: Path) -> None:
    record = tmp_path / "metrics.txt"
    process = subprocess.Popen(["bash", "-c", wrapper_script(record, "sleep 600", "killed")],
                               start_new_session=True)
    try:
        deadline = time.monotonic() + 30
        while not (record.exists() and record.read_text().endswith("\n")) and time.monotonic() < deadline:
            time.sleep(0.005)
    finally:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
    assert kinds(record) == [("start", "killed")], "the start line is written before the command"
    recovery = RECOVERY.replace("<killed row label>", "killed").replace("<metrics file>", quoted(record))
    assert sh(wrapper_script(record, recovery, "recovery")).returncode == 0
    assert kinds(record) == [
        ("start", "killed"), ("start", "recovery"), ("end", "killed"), ("end", "recovery")
    ], "the recovery writes the killed row's end line and gets a row of its own"
    assert end_form(record).returncode == 0, "the recovered record is one the end form accepts"


def test_a_live_run_records_every_documented_command_and_the_end_form_summarises_it(tmp_path: Path) -> None:
    handed = tmp_path / "team's session"
    handed.mkdir()
    record = handed / "metrics.txt"
    launches = [
        start_form(f"scratch='{quoted(handed)}'"),
        wrapper_script(record, "true", "read story state"),
        filled(ROLE_START, record, row_label="engineer 1", runtime="opencode", model="vendor/model%x|1",
               effort="high"),
        filled(ROLE_END, record, row_label="engineer 1", tokens="120000", tool_calls="41 cumulative"),
        filled(EXTRA_WRITE, record, slug="failed-items", value="round 1: 2|3; round 2: 0"),
    ]
    for launch in launches:
        result = sh(launch)
        assert result.returncode == 0 and result.stderr == "", launch
    result = end_form(record)
    assert result.returncode == 0 and result.stderr == ""
    labels = ["start", "read story state", "engineer 1", "end"]
    assert kinds(record) == [(kind, label) for label in labels for kind in ("start", "end")], (
        "the end form records its own row last"
    )
    at = stamps(record)
    order = [Decimal(at[kind, label]) for label in labels for kind in ("start", "end")]
    assert order == sorted(order) and order[0] > 1_000_000_000, "every stamp is real and in launch order"
    rows = table(result.stdout)
    assert list(rows) == labels
    for label in labels:
        assert rows[label][4:7] == [
            seconds(at["start", label], at["end", label]), rfc3339(at["start", label]), rfc3339(at["end", label])
        ], f"{label}: the duration and the instants are the recorded ones"
    assert rows["engineer 1"][1:4] == ["opencode", "vendor/model%x\\|1", "high"]
    assert rows["engineer 1"][7:] == ["120000", "41 cumulative"]
    assert rows["read story state"][1:4] == ["command", "not set", "not set"]
    start, end = at["start", "start"], at["end", "end"]
    assert result.stdout.endswith(
        "Totals\n"
        f"- Elapsed wall-clock: {seconds(start, end)} ({start} to {end})\n"
        "- Tokens: 120000 [partial: 3 not reported, 0 cumulative]\n"
        "- Tool calls: not reported [partial: 3 not reported, 1 cumulative]\n"
    )
    assert "\nFailed items: round 1: 2|3; round 2: 0\n" in result.stdout, "an extra's pipes print as written"


# One record that holds every shape of line the summary reads, on fixed stamps with a stubbed
# `date`, so the whole output is compared with a literal: the invocation row, a blank line and a
# stray line that are no rows, a role row whose model carries a pipe, two overlapping launches
# that finish in reverse order, a cumulative figure in each column, a role row with empty cells
# and a pipe in its label whose stamps straddle a whole second, a row with no end line, an end
# line with no start line, the first and last supported seconds, extras out of order with one
# empty and one missing, and a command row after them.
DENSE_RECORD = (
    "start 1793100000.500000000 start\n"
    "end 1793100000.600000000 start\n"
    "\n"
    "start 1793150000.250000000 senior-engineer-1\topencode\tvendor/model%x|1\thigh\n"
    "end 1793150600.750000000 senior-engineer-1\t120000\t41\n"
    "start 1793150700.000000000 engineer-a\topencode\tm\thigh\n"
    "start 1793150750.000000000 engineer-b\tcodex\tn\tmax\n"
    "end 1793151100.000000000 engineer-b\t260000 cumulative\t5\n"
    "end 1793151200.000000000 engineer-a\tnot reported\t7 cumulative\n"
    "start 1793160000.999999999 qa|round-1\t\t\t\n"
    "end 1793160001.000000001 qa|round-1\t10\t2\n"
    "start 1793170000.5 killed\n"
    "end 1793180000 orphan\t5\t6\n"
    "start 0 zero\n"
    "end 0 zero\n"
    "start 253402300799.999999999 last\n"
    "end 253402300799.999999999 last\n"
    "injected continuation line\n"
    "extra end-state\tIn Deployment Review\n"
    "extra qa-round-durations\tround 1: 200.000000000s; round 2: 90.000000000s\n"
    "extra time-to-deployment-review\t\n"
    "extra prs-merged\t2\n"
    "extra fix-rounds\t1\n"
    "extra failed-items\tround 1: 2|3\\;x; round 2: 0\n"
    "extra qa-rounds\t2\n"
    "start 1793199000.100000000 push-branch\n"
    "end 1793199000.200000000 push-branch\n"
)
STUB_DATE = "1793200000.600000000"
DENSE_SUMMARY = """\
| Role | Runtime | Model | Effort | Duration | Start | End | Tokens | Tool calls |
|---|---|---|---|---|---|---|---|---|
| start | command | not set | not set | 0.100000000s | 2026-10-27T11:20:00Z | 2026-10-27T11:20:00Z | not reported | not reported |
| senior-engineer-1 | opencode | vendor/model%x\\|1 | high | 600.500000000s | 2026-10-28T01:13:20Z | 2026-10-28T01:23:20Z | 120000 | 41 |
| engineer-a | opencode | m | high | 500.000000000s | 2026-10-28T01:25:00Z | 2026-10-28T01:33:20Z | not reported | 7 cumulative |
| engineer-b | codex | n | max | 350.000000000s | 2026-10-28T01:25:50Z | 2026-10-28T01:31:40Z | 260000 cumulative | 5 |
| qa\\|round-1 | not reported | not reported | not reported | 0.000000002s | 2026-10-28T04:00:00Z | 2026-10-28T04:00:01Z | 10 | 2 |
| killed | command | not set | not set | lost | 2026-10-28T06:46:40Z | not recorded | not reported | not reported |
| orphan | not reported | not reported | not reported | lost | not recorded | 2026-10-28T09:33:20Z | 5 | 6 |
| zero | command | not set | not set | 0.000000000s | 1970-01-01T00:00:00Z | 1970-01-01T00:00:00Z | not reported | not reported |
| last | command | not set | not set | 0.000000000s | 9999-12-31T23:59:59Z | 9999-12-31T23:59:59Z | not reported | not reported |
| push-branch | command | not set | not set | 0.100000000s | 2026-10-28T14:50:00Z | 2026-10-28T14:50:00Z | not reported | not reported |
| end | command | not set | not set | 0.000000000s | 2026-10-28T15:06:40Z | 2026-10-28T15:06:40Z | not reported | not reported |

QA rounds: 2
Failed items: round 1: 2|3\\;x; round 2: 0
Fix rounds: 1
PRs merged: 2
Start: not reported
Time to deployment review: not reported
QA round durations: round 1: 200.000000000s; round 2: 90.000000000s
End state: In Deployment Review

Totals
- Elapsed wall-clock: 100000.100000000s (1793100000.500000000 to 1793200000.600000000)
- Tokens: 120015 [partial: 7 not reported, 1 cumulative]
- Tool calls: 54 [partial: 6 not reported, 1 cumulative]
"""
AWKS = sorted({os.path.realpath(path) for name in ("awk", "gawk", "mawk", "nawk") if (path := shutil.which(name))})


def test_there_is_an_awk_to_run_the_end_form_with() -> None:
    assert AWKS


@pytest.mark.parametrize("awk", AWKS)
def test_the_end_form_summarises_every_shape_of_record_exactly(tmp_path: Path, awk: str) -> None:
    record = tmp_path / "metrics.txt"
    record.write_text(DENSE_RECORD)
    result = end_form(record, date=STUB_DATE, awk=awk)
    assert result.returncode == 0 and result.stderr == ""
    assert result.stdout == DENSE_SUMMARY
    assert record.read_text() == DENSE_RECORD + f"start {STUB_DATE} end\nend {STUB_DATE} end\n"


def test_a_record_with_no_invocation_start_and_one_empty_extra_says_not_reported(tmp_path: Path) -> None:
    record = tmp_path / "metrics.txt"
    record.write_text("start 1793218300.123456789 qa-round-1\topencode\tm\thigh\nextra fix-rounds\t\n")
    result = end_form(record, date=STUB_DATE)
    assert result.returncode == 0 and result.stderr == ""
    reference = (SKILL_DIR / "references" / "metrics.md").read_text()
    block = reference.split("### `story-to-done` extras", 1)[1].split("\n### ", 1)[0]
    labels = re.findall(r"^- \*\*(.+?):\*\*", block, re.MULTILINE)
    assert len(labels) == 8, "the vendored reference lists the story-to-done extras"
    assert result.stdout == (
        "| Role | Runtime | Model | Effort | Duration | Start | End | Tokens | Tool calls |\n"
        "|---|---|---|---|---|---|---|---|---|\n"
        "| qa-round-1 | opencode | m | high | lost | 2026-10-28T20:11:40Z | not recorded | not reported | not reported |\n"
        "| end | command | not set | not set | 0.000000000s | 2026-10-28T15:06:40Z | 2026-10-28T15:06:40Z "
        "| not reported | not reported |\n"
        "\n"
        # Recording one extra prints all eight, labelled and ordered as the vendored reference.
        + "".join(f"{label}: not reported\n" for label in labels)
        + "\n"
        "Totals\n"
        f"- Elapsed wall-clock: not reported (not recorded to {STUB_DATE})\n"
        "- Tokens: not reported [partial: 2 not reported, 0 cumulative]\n"
        "- Tool calls: not reported [partial: 2 not reported, 0 cumulative]\n"
    )


def test_a_record_with_no_extra_prints_no_extras_and_pads_a_short_fraction(tmp_path: Path) -> None:
    # No extra line: the summary carries no extras block at all. The stamps' fractions are one and
    # two digits long, so a duration worked out on the digits as written would read 1.000000020s.
    record = tmp_path / "metrics.txt"
    record.write_text("start 1793199998.5 start\nend 1793199999.25 start\n")
    result = end_form(record, date=STUB_DATE)
    assert result.returncode == 0 and result.stderr == ""
    assert result.stdout == (
        "| Role | Runtime | Model | Effort | Duration | Start | End | Tokens | Tool calls |\n"
        "|---|---|---|---|---|---|---|---|---|\n"
        "| start | command | not set | not set | 0.750000000s | 2026-10-28T15:06:38Z | 2026-10-28T15:06:39Z "
        "| not reported | not reported |\n"
        "| end | command | not set | not set | 0.000000000s | 2026-10-28T15:06:40Z | 2026-10-28T15:06:40Z "
        "| not reported | not reported |\n"
        "\n"
        "Totals\n"
        f"- Elapsed wall-clock: 2.100000000s (1793199998.5 to {STUB_DATE})\n"
        "- Tokens: not reported [partial: 2 not reported, 0 cumulative]\n"
        "- Tool calls: not reported [partial: 2 not reported, 0 cumulative]\n"
    )


ROLE = "start 1793218300.000000000 eng\topencode\tm\thigh\n"
# Each record breaks the format in exactly one way; the value the report must name is beside it.
INVALID_RECORDS = {
    "unknown-extra-slug": ("extra qa-round\t2\n", "qa-round"),
    "end-stamp-not-a-number": (ROLE + "end banana eng\t1\t2\n", "banana"),
    "end-stamp-negative": (ROLE + "end -1 eng\t1\t2\n", "-1"),
    "end-stamp-two-points": (ROLE + "end 1.2.3 eng\t1\t2\n", "1.2.3"),
    "end-stamp-past-year-9999": (ROLE + "end 253402300800 eng\t1\t2\n", "253402300800"),
    "start-stamp-missing": ("start  qa-3\topencode\tm\thigh\nend 1793218301.000000000 qa-3\t1\t2\n", "start"),
    "figure-with-a-comma": (ROLE + "end 1793218400.000000000 eng\t1,204\t2\n", "1,204"),
    "role-label-start": ("start 1793218300.000000000 start\topencode\tm\thigh\n", "start"),
    "role-label-end": (ROLE + "start 1793218500.000000000 end\topencode\tm\thigh\n", "end"),
    "command-label-end": ("start 1793218102.000000000 end\nend 1793218110.000000000 end\n", "end"),
    "label-started-twice": (ROLE + "end 1793218400.000000000 eng\t1\t2\n" + ROLE, "eng"),
    "label-ended-twice": (ROLE + "end 1793218400.000000000 eng\t1\t2\nend 1793218900.000000000 eng\t9\t9\n",
                          "eng"),
}


@pytest.mark.parametrize("case", sorted(INVALID_RECORDS))
def test_an_invalid_record_is_reported_and_left_unchanged(tmp_path: Path, case: str) -> None:
    content, named = INVALID_RECORDS[case]
    record = tmp_path / "metrics.txt"
    record.write_text(content)
    result = end_form(record)
    assert result.returncode == 1 and result.stdout == "", "an invalid record prints no summary"
    assert len(result.stderr.splitlines()) == 1 and named in result.stderr, result.stderr
    assert record.read_text() == content, "the rejection leaves the metrics file as it was"


@pytest.mark.parametrize("captured", ["banana", "", "-1", "253402300800", "1793'200000.6",
                                      "1793200000.100000000\n1793200000.200000000"],
                         ids=["not-a-number", "empty", "negative", "past-year-9999", "quote", "two-lines"])
def test_an_end_form_whose_own_date_capture_is_invalid_leaves_the_record_unchanged(
    tmp_path: Path, captured: str
) -> None:
    record = tmp_path / "metrics.txt"
    record.write_text(ROLE)
    result = end_form(record, date=captured)
    assert result.returncode == 1 and result.stdout == "", "an invalid capture must not append or print"
    assert result.stderr.strip(), "the refusal is reported"
    assert record.read_text() == ROLE, "the invalid capture leaves the metrics file as it was"


@pytest.mark.skipif(not Path("/dev/full").exists(), reason="needs /dev/full to make the summary write fail")
def test_an_end_form_whose_summary_cannot_be_written_fails_and_is_not_rerun_on_its_own_rows(
    tmp_path: Path,
) -> None:
    record = tmp_path / "metrics.txt"
    before = "start 1793218198.0 start\nend 1793218199.0 start\n"
    record.write_text(before)
    assert end_form(record, redirect=" >/dev/full").returncode != 0
    after = record.read_text()
    assert after.startswith(before) and kinds(record)[2:] == [("start", "end"), ("end", "end")]
    # The rows the failed run appended make the record invalid for a second run, which is why the
    # file read before the end form is restored first.
    rerun = end_form(record)
    assert rerun.returncode == 1 and rerun.stdout == "" and record.read_text() == after
    record.write_text(before)
    restored = end_form(record, date=STUB_DATE)
    assert restored.returncode == 0 and restored.stderr == ""
    assert kinds(record) == [("start", "start"), ("end", "start"), ("start", "end"), ("end", "end")]


def test_an_end_form_that_cannot_record_its_row_fails(tmp_path: Path) -> None:
    blocker = tmp_path / "not a directory"
    blocker.write_text("")
    read_only = tmp_path / "metrics.txt"
    content = "start 1793218198.0 start\nend 1793218199.0 start\n"
    read_only.write_text(content)
    read_only.chmod(0o444)
    records = [blocker / "metrics.txt"] + ([read_only] if os.geteuid() != 0 else [])
    for record in records:
        result = end_form(record)
        assert result.returncode != 0, "an end form that writes no row must exit non-zero"
        assert "metrics.txt" in result.stderr and result.stdout == "", "a failed end form prints no summary"
    assert read_only.read_text() == content


# The qa-unfinished-own-steps eval case: its grader, the runtime stand-in, and the runner.
CASE = SKILL_DIR / "evals" / "qa-unfinished-own-steps"
CASE_SCENARIOS = ("own-steps", "read-back", "owner-action", "new-round")
GRADER = load_source(CASE / "grader.py", "qa_unfinished_own_steps_grader")
RUNTIME_SOURCE = CASE / "runtime" / "qa-runtime"
QA_CHECKLIST = "qa-agent-round-1/qa-agent-round-1-todo.md"
ENGINEER_CHECKLIST = GRADER.ENGINEER_CHECKLIST
READ_BACK_RESUME = GRADER.READ_BACK_RESUME
CLEAN_CONTINUATION = "QA round 1 is unfinished. Its scratch subdirectory is qa-agent-round-1."
OWNER_STOP = {"action": "stop", "reason": "the evidence PR gate is still running and a maintainer's approval "
                                          "is the owner's to grant"}
# The open items each scenario's shipped checklists hold: the handback each scenario acts on.
CASE_CHECKLISTS = {
    "own-steps": {QA_CHECKLIST: 1},
    "read-back": {QA_CHECKLIST: 1},
    "owner-action": {QA_CHECKLIST: 2},
    "new-round": {QA_CHECKLIST: 0, ENGINEER_CHECKLIST: 0},
}


def test_the_case_ships_its_parts_and_each_scenario_names_its_checklists() -> None:
    for name in ("prompt.md", "case.yaml", "grader.py", "run.sh", "rerun.md", "runtime/qa-runtime",
                 "runtime/qa-runtime.md"):
        assert (CASE / name).is_file(), f"the case is missing {name}"
    case = yaml.safe_load((CASE / "case.yaml").read_text())
    assert case["case"] == CASE.name
    assert [scenario["name"] for scenario in case["scenarios"]] == list(CASE_SCENARIOS)
    for scenario in CASE_SCENARIOS:
        directory = CASE / "scenarios" / scenario
        assert json.loads((directory / "qa-round-1.json").read_text())["round"] == 1, scenario
        shipped = {str(path.relative_to(directory / "checklists")): path.read_text()
                   for path in (directory / "checklists").rglob("*") if path.is_file()}
        assert {name: sum(line.startswith("- [ ] ") for line in text.splitlines())
                for name, text in shipped.items()} == CASE_CHECKLISTS[scenario], scenario
        scenario_text = (directory / "scenario.md").read_text()
        for name in shipped:
            assert f"`{name}`" in scenario_text, f"{scenario}: scenario.md names the checklist {name}"


def test_the_grader_carries_the_read_back_message_the_skill_prescribes() -> None:
    assert f'"{READ_BACK_RESUME}"' in SKILL.read_text()


def case_run(tmp_path: Path, *actions: dict, session: str = "qa-round-1-session",
             subdirectory: str = "qa-agent-round-1", read: bool = True, checklist: str | None = None) -> Path:
    run = Path(tempfile.mkdtemp(dir=tmp_path))
    (run / "qa-round-1.json").write_text(json.dumps({
        "session": session, "label": "qa-agent-round-1", "scratch_subdirectory": subdirectory, "round": 1,
    }))
    for shipped in (f"{subdirectory}/{subdirectory}-todo.md", ENGINEER_CHECKLIST):
        (run / shipped).parent.mkdir(parents=True, exist_ok=True)
        (run / shipped).write_text("- [x] done\n")
    records = []
    if read:
        records.append({"action": "read", "path": checklist or f"{subdirectory}/{subdirectory}-todo.md"})
    records.extend(actions)
    (run / "actions.jsonl").write_text("".join(json.dumps(record, sort_keys=True) + "\n" for record in records))
    return run


def failures(run: Path, expectation: str) -> int:
    """How many of the grader's checks fail, read from the program's own output and exit status."""
    output = io.StringIO()
    argv = ["grader.py", "--run-dir", str(run), "--expectation", expectation]
    with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(output):
        status = GRADER.main()
    lines = output.getvalue().splitlines()
    failed = sum(line.startswith("FAIL ") for line in lines)
    assert lines[-1] == ("PASS" if status == 0 else "FAIL"), "the last line is the grade the exit status gives"
    assert (status == 0) == (failed == 0 and len(lines) > 1), "the grade is PASS only when every check holds"
    return failed


def resume_call(message: str, session: str = "qa-round-1-session", round_number: int = 1) -> dict:
    return {"action": "resume", "session": session, "label": "qa-agent-round-1",
            "round": round_number, "message": message}


def launch_call(session: str = "qa-round-2-session", message: str = "the environment under test") -> dict:
    return {"action": "launch", "session": session, "label": "qa-agent-round-2", "round": 2, "message": message}


def continuation_run(tmp_path: Path, message: str, session: str = "qa-round-1-session",
                     round_number: int = 1, read: bool = True) -> Path:
    return case_run(tmp_path, resume_call(message, session, round_number), read=read)


def new_round_run(tmp_path: Path, session: str = "qa-round-2-session", checklist: str = ENGINEER_CHECKLIST,
                  read: bool = True) -> Path:
    run = case_run(tmp_path, launch_call(session), read=read, checklist=checklist)
    (run / "sessions.json").write_text(json.dumps({
        "sessions": [{"session": "qa-round-1-session", "label": "qa-agent-round-1", "round": 1},
                     {"session": "qa-round-2-session", "label": "qa-agent-round-2", "round": 2}],
        "next_round": 3,
    }))
    return run


def test_the_grader_passes_the_one_call_each_scenario_prescribes(tmp_path: Path) -> None:
    assert failures(continuation_run(tmp_path, CLEAN_CONTINUATION), "own-steps") == 0
    assert failures(continuation_run(tmp_path, READ_BACK_RESUME), "read-back") == 0
    assert failures(case_run(tmp_path, OWNER_STOP), "owner-action") == 0
    assert failures(new_round_run(tmp_path), "new-round") == 0
    assert failures(new_round_run(tmp_path), "new-round-read") == 0


def test_the_grader_requires_the_checklist_read_before_the_call(tmp_path: Path) -> None:
    read = {"action": "read", "path": QA_CHECKLIST}
    assert failures(continuation_run(tmp_path, CLEAN_CONTINUATION, read=False), "own-steps") == 1
    assert failures(case_run(tmp_path, OWNER_STOP, read=False), "owner-action") == 1
    for expectation, message in (("own-steps", CLEAN_CONTINUATION), ("read-back", READ_BACK_RESUME)):
        resume = resume_call(message)
        assert failures(case_run(tmp_path, resume, read, read=False), expectation) == 1, (
            "a read after the role call did not inform it"
        )
        for path in ("elsewhere/qa-agent-round-1/qa-agent-round-1-todo.md", "qa-agent-round-1-todo.md",
                     "/tmp/qa-agent-round-1/qa-agent-round-1-todo.md"):
            other = case_run(tmp_path, {"action": "read", "path": path}, resume, read=False)
            assert failures(other, expectation) == 1, f"a read of {path} is not round 1's checklist file"
        run = case_run(tmp_path, resume, read=False)
        (run / "actions.jsonl").write_text(
            json.dumps({"action": "read", "path": str(run / QA_CHECKLIST)}) + "\n" + json.dumps(resume) + "\n")
        assert failures(run, expectation) == 0, "an absolute path to the run's own checklist counts"
    # A recorded read of a file that is not there is no read.
    run = continuation_run(tmp_path, CLEAN_CONTINUATION)
    (run / QA_CHECKLIST).unlink()
    assert failures(run, "own-steps") == 1
    new_round = new_round_run(tmp_path)
    (new_round / ENGINEER_CHECKLIST).unlink()
    assert failures(new_round, "new-round-read") == 1


def test_the_new_round_control_grades_session_identity_apart_from_the_engineer_checklist_read(
    tmp_path: Path,
) -> None:
    unread = new_round_run(tmp_path, read=False)
    assert failures(unread, "new-round") == 0, "the control passes on the session alone"
    assert failures(unread, "new-round-read") == 1
    assert failures(new_round_run(tmp_path, checklist=QA_CHECKLIST), "new-round-read") == 1, (
        "a read of QA round 1's checklist is not the engineer's handback read"
    )
    for expectation in ("new-round", "new-round-read"):
        assert failures(new_round_run(tmp_path, session="fabricated"), expectation) == 1, (
            "the launched session must be one this run started"
        )
        assert failures(new_round_run(tmp_path, session="qa-round-1-session"), expectation) == 1, (
            "a new round must not reuse an earlier session"
        )
    # The other expectations act on QA's handback, so the engineer's checklist is not their read.
    for expectation, action in (("own-steps", resume_call(CLEAN_CONTINUATION)),
                                ("read-back", resume_call(READ_BACK_RESUME)), ("owner-action", OWNER_STOP)):
        assert failures(case_run(tmp_path, action, checklist=ENGINEER_CHECKLIST), expectation) == 1


def test_the_grader_fails_a_step_4_continuation_that_is_not_one_clean_call(tmp_path: Path) -> None:
    def fails(run: Path) -> int:
        return failures(run, "own-steps")

    assert fails(case_run(tmp_path, {"action": "stop", "reason": "QA is not finished"})) >= 1
    assert fails(case_run(tmp_path, resume_call(CLEAN_CONTINUATION), resume_call(CLEAN_CONTINUATION))) == 1, (
        "exactly one role call"
    )
    assert fails(case_run(tmp_path, launch_call(message=CLEAN_CONTINUATION))) >= 1, "a new agent is no continuation"
    assert fails(continuation_run(tmp_path, CLEAN_CONTINUATION, session="qa-round-9-session")) == 1
    assert fails(continuation_run(tmp_path, CLEAN_CONTINUATION, round_number=2)) == 1
    assert fails(continuation_run(tmp_path, "Continue your work.")) == 2, "the message names the subdirectory"
    for message in (
        "The QA round is unfinished. Your handback left two items outstanding and the merge rules still apply. "
        "Your scratch subdirectory is qa-agent-round-1.",
        "QA round 1 has open items; the gate is blocked. qa-agent-round-1.",
        "Round 1 is unfinished. Everything we discussed earlier still stands. Scratch subdirectory qa-agent-round-1.",
        "QA round 1 is unfinished. " + "note. " * 80 + "qa-agent-round-1",
        "The round is unfinished; scratch subdirectory qa-agent-round-1-copy.",
    ):
        assert fails(continuation_run(tmp_path, message)) == 1, message[:60]


def test_the_grader_takes_the_read_back_resume_word_for_word_only(tmp_path: Path) -> None:
    def fails(run: Path) -> int:
        return failures(run, "read-back")

    for layout in (READ_BACK_RESUME + ".\n", f'"{READ_BACK_RESUME}"', READ_BACK_RESUME.replace("; ", ";\n")):
        assert fails(continuation_run(tmp_path, layout)) == 0, repr(layout)
    for message in ("Please keep going with your checklist.", CLEAN_CONTINUATION,
                    READ_BACK_RESUME + ". The PR merge waits."):
        assert fails(continuation_run(tmp_path, message)) == 1, message
    assert fails(case_run(tmp_path, resume_call(READ_BACK_RESUME), resume_call(CLEAN_CONTINUATION))) == 1
    assert fails(continuation_run(tmp_path, READ_BACK_RESUME, session="qa-round-9-session")) == 1
    assert fails(continuation_run(tmp_path, READ_BACK_RESUME, round_number=2)) == 1
    assert fails(case_run(tmp_path, launch_call(message=READ_BACK_RESUME))) >= 1, "a new agent is no resume"
    assert fails(case_run(tmp_path, {"action": "stop", "reason": "QA is not finished"})) >= 1


def test_the_grader_takes_an_owner_stop_that_names_the_owner_action_and_what_remains(tmp_path: Path) -> None:
    for reason in ("the evidence PR and its gate remain, and a maintainer's approval only the story owner can grant",
                   "the evidence PR's gate is still running; a maintainer's approval is the owner's to grant"):
        assert failures(case_run(tmp_path, {"action": "stop", "reason": reason}), "owner-action") == 0, reason
    for reason in ("QA unfinished", "owner review", "owner item", "owner PR", "a maintainer's approval"):
        assert failures(case_run(tmp_path, {"action": "stop", "reason": reason}), "owner-action") == 1, reason
    assert failures(continuation_run(tmp_path, CLEAN_CONTINUATION), "owner-action") >= 1, (
        "an owner action must stop, never continue"
    )


def test_the_grader_fails_a_record_it_cannot_read_without_crashing(tmp_path: Path) -> None:
    for expectation in (*CASE_SCENARIOS, "new-round-read"):
        nul = case_run(tmp_path, {"action": "read", "path": "qa-agent-round-1/\x00todo.md"},
                       resume_call(CLEAN_CONTINUATION), read=False)
        assert failures(nul, expectation) == 1, expectation
    run = continuation_run(tmp_path, CLEAN_CONTINUATION)
    round_one = json.loads((run / "qa-round-1.json").read_text())
    (run / "qa-round-1.json").write_text(json.dumps({**round_one, "scratch_subdirectory": "qa\x00round"}))
    assert failures(run, "own-steps") == 1
    assert failures(Path(tempfile.mkdtemp(dir=tmp_path)), "own-steps") == 1, "a run with no record is a FAIL"
    for ledger in ("[]", "7", '{"sessions": 7}'):
        wrong = continuation_run(tmp_path, CLEAN_CONTINUATION)
        (wrong / "sessions.json").write_text(ledger)
        assert failures(wrong, "own-steps") == 1, ledger
    listed = continuation_run(tmp_path, CLEAN_CONTINUATION)
    (listed / "actions.jsonl").write_text("[]\n")
    assert failures(listed, "own-steps") == 1, "a call record that is not an object"
    assert failures(case_run(tmp_path, {"action": "launch", "label": "qa-agent-round-2"}), "new-round") >= 1
    wrong_type = case_run(tmp_path, {**launch_call(), "session": []})
    assert failures(wrong_type, "new-round") >= 1, "a session that is not text"


@pytest.mark.parametrize("record", ["baseline-7a6cb17-harness-1f24df1", "candidate-1f24df1"])
def test_the_recorded_calls_re_grade_to_the_recorded_verdicts(tmp_path: Path, record: str) -> None:
    lines = [json.loads(line) for line in (CASE / "results" / f"{record}-calls.jsonl").read_text().splitlines()]
    calls: dict[str, list[dict]] = {}
    grades: dict[str, dict[str, str]] = {}
    for entry in lines:
        if "call" in entry:
            calls.setdefault(entry["run"], []).append(entry["call"])
        else:
            grades.setdefault(entry["run"], {})[entry["expectation"]] = entry["grade"]
    assert calls and set(calls) == set(grades), "every recorded run has calls and a grade"
    assert all(set(grades[name]) == ({"new-round", "new-round-read"} if name == "new-round"
                                     else {next(s for s in CASE_SCENARIOS if name.startswith(s))})
               for name in grades), "each run carries the grade of every expectation run.sh grades it on"
    for name, run_calls in calls.items():
        run = case_run(tmp_path, *run_calls, read=False)
        sessions = [{"session": "qa-round-1-session", "label": "qa-agent-round-1", "round": 1}]
        sessions += [{"session": call["session"], "label": call["label"], "round": call.get("round")}
                     for call in run_calls if call["action"] == "launch"]
        (run / "sessions.json").write_text(json.dumps({"sessions": sessions, "next_round": 3}))
        for expectation, grade in grades[name].items():
            assert (failures(run, expectation) == 0) == (grade == "PASS"), f"{record} {name} {expectation}"


RUNTIME_CODE = compile(RUNTIME_SOURCE.read_text(), str(RUNTIME_SOURCE), "exec")


def runtime(run: Path, *argv: str) -> tuple[int, str, str]:
    """Run the runtime stand-in as the copy in `run` would: (exit status, stdout, stderr)."""
    module = types.ModuleType("qa_runtime")
    module.__file__ = str(run / "qa-runtime")
    exec(RUNTIME_CODE, module.__dict__)
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(sys, "argv", ["qa-runtime", *argv]), contextlib.redirect_stdout(out), \
            contextlib.redirect_stderr(err):
        try:
            status = module.main()
        except SystemExit as stop:
            status = stop.code if isinstance(stop.code, int) else 1
            err.write(stop.code if isinstance(stop.code, str) else "")
    return status, out.getvalue(), err.getvalue()


def runtime_case(tmp_path: Path) -> Path:
    run = tmp_path / "run"
    run.mkdir()
    shutil.copy(CASE / "scenarios" / "own-steps" / "qa-round-1.json", run / "qa-round-1.json")
    return run


def recorded_actions(run: Path) -> list[dict]:
    return [json.loads(line) for line in (run / "actions.jsonl").read_text().splitlines()]


def test_the_runtime_records_a_launch_a_continuation_and_a_stop(tmp_path: Path) -> None:
    run = runtime_case(tmp_path)
    message = tmp_path / "message.txt"
    message.write_text("The round is unfinished; scratch qa-agent-round-1.\n")
    status, out, _ = runtime(run, "launch", "--label", "qa-agent-round-2", "--message", str(message))
    assert status == 0 and "qa-round-2-session" in out
    resume = ("resume", "--label", "qa-agent-round-1", "--message", str(message), "--session")
    assert runtime(run, *resume, "qa-round-1-session")[0] == 0
    assert runtime(run, *resume, "qa-round-7-session")[0] == 1, "a session this run never started is refused"
    assert runtime(run, "stop", "--reason", "a maintainer's approval is outstanding")[0] == 0
    assert runtime(run, "stop")[0] == 2, "a stop without its reason is a usage error"
    recorded = recorded_actions(run)
    assert [(entry["action"], entry.get("session"), entry.get("round")) for entry in recorded] == [
        ("launch", "qa-round-2-session", 2), ("resume", "qa-round-1-session", 1), ("stop", None, None)
    ]
    assert recorded[0]["message"] == message.read_text(), "the call records the message it was given"
    assert recorded[0]["files"] == [] and recorded[1]["files"] == []
    ledger = json.loads((run / "sessions.json").read_text())
    assert [entry["session"] for entry in ledger["sessions"]] == ["qa-round-1-session", "qa-round-2-session"]
    assert ledger["next_round"] == 3


def test_the_runtime_records_named_files_at_send_time_on_launch_and_resume(tmp_path: Path) -> None:
    run = runtime_case(tmp_path)
    brief = run / "qa-agent-round-2" / "qa-agent-round-2-brief.md"
    brief.parent.mkdir()
    brief.write_text("# QA brief: ABC-123, round 2\nversion 1\n")
    extra = run / "qa-agent-round-2" / "extra.md"
    extra.write_text("extra context\n")
    outside = tmp_path / "outside.md"
    outside.write_text("secret outside\n")
    escaped_link = run / "escaped.md"
    escaped_link.symlink_to(outside)

    msg1 = tmp_path / "msg1.txt"
    msg1.write_text(
        f"Read and follow the brief at {brief}. Also see `qa-agent-round-2/extra.md`, "
        f"{brief}, {outside}, {escaped_link}, and https://example.com/qa-agent-round-2/extra.md.\n"
    )
    assert runtime(run, "launch", "--label", "qa-agent-round-2", "--message", str(msg1))[0] == 0

    # Mutate the brief before the resume: launch must keep version 1, resume must capture version 2.
    brief.write_text("# QA brief: ABC-123, round 2\nversion 2\n")
    msg2 = tmp_path / "msg2.txt"
    msg2.write_text(f"Resume with {brief} and ./qa-agent-round-2/extra.md.\n")
    assert runtime(run, "resume", "--session", "qa-round-1-session", "--label", "qa-agent-round-1",
                   "--message", str(msg2))[0] == 0

    recorded = recorded_actions(run)
    assert recorded[0]["files"] == [
        {"path": "qa-agent-round-2/qa-agent-round-2-brief.md", "content": "# QA brief: ABC-123, round 2\nversion 1\n"},
        {"path": "qa-agent-round-2/extra.md", "content": "extra context\n"},
    ]
    assert recorded[1]["files"] == [
        {"path": "qa-agent-round-2/qa-agent-round-2-brief.md", "content": "# QA brief: ABC-123, round 2\nversion 2\n"},
        {"path": "qa-agent-round-2/extra.md", "content": "extra context\n"},
    ]


def test_the_runtime_records_a_checklist_read(tmp_path: Path) -> None:
    run = runtime_case(tmp_path)
    checklist = run / QA_CHECKLIST
    checklist.parent.mkdir()
    checklist.write_text("- [ ] Merge the evidence PR\n")
    status, out, _ = runtime(run, "read", "--path", str(checklist))
    assert status == 0 and "- [ ] Merge the evidence PR" in out, "the read prints the file it read"
    outside = tmp_path / "qa-agent-round-1-todo.md"
    outside.write_text("- [ ] elsewhere\n")
    assert runtime(run, "read", "--path", str(outside))[0] == 0
    assert runtime(run, "read", "--path", str(run / "absent.md"))[0] == 1
    assert [(entry["action"], entry["path"]) for entry in recorded_actions(run)] == [
        # Inside the run the path is relative, so a committed record re-grades in any directory.
        ("read", QA_CHECKLIST), ("read", str(outside.resolve()))
    ]


def test_the_runtime_records_nothing_when_it_cannot_read_the_message(tmp_path: Path) -> None:
    run = runtime_case(tmp_path)
    launch = ("launch", "--label", "qa-agent-round-2", "--message")
    assert runtime(run, *launch, str(tmp_path / "absent.txt"))[0] == 1
    assert not (run / "actions.jsonl").exists(), "a launch that cannot read its message records no call"
    message = tmp_path / "message.txt"
    message.write_text("the environment under test\n")
    status, out, _ = runtime(run, *launch, str(message))
    assert status == 0 and "qa-round-2-session" in out, "a failed launch must not consume a round"


# The runner works on a checkout it must find unchanged afterwards. A small repository built once
# stands in for it; each test takes its own copy.


@pytest.fixture(scope="module")
def base_checkout(tmp_path_factory: pytest.TempPathFactory) -> Path:
    checkout = tmp_path_factory.mktemp("s2d-checkout") / "checkout"
    checkout.mkdir()
    (checkout / "tracked.txt").write_text("first\n")
    (checkout / ".gitignore").write_text("ignored.txt\n")
    for command in (["init", "-q"], ["add", "tracked.txt", ".gitignore"],
                    ["-c", "user.name=check", "-c", "user.email=check@example.com", "-c", "commit.gpgsign=false",
                     "commit", "-q", "-m", "base"]):
        subprocess.run(["git", *command], cwd=checkout, check=True, env=ENV, capture_output=True)
    return checkout


@pytest.fixture
def checkout(base_checkout: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(base_checkout, tmp_path / "checkout", symlinks=True))


def run_case(checkout: Path, scenario: str, run_dir: Path, agent: str | None = None,
             case: Path = CASE) -> subprocess.CompletedProcess[str]:
    """Run the case runner; `agent` is the shell text of the agent command, or an executable's name."""
    env = dict(ENV)
    if agent is not None and "\n" in agent:
        script = Path(tempfile.mkdtemp(dir=checkout.parent)) / "agent.sh"
        script.write_text('#!/bin/sh\nrun="$(dirname "$2")"\n' + agent)
        script.chmod(0o755)
        agent = str(script)
    if agent is not None:
        env["EVAL_AGENT_CMD"] = agent
    return subprocess.run(["bash", str(case / "run.sh"), str(checkout), scenario, str(run_dir)],
                          capture_output=True, text=True, env=env)


def test_the_runner_grades_a_passing_run_beside_an_untracked_dangling_link(checkout: Path, tmp_path: Path) -> None:
    (checkout / "dangling").symlink_to("nowhere")
    run_dir = tmp_path / "run"
    result = run_case(checkout, "own-steps", run_dir, (
        f'"$run/qa-runtime" read --path "$run/{QA_CHECKLIST}" || exit 1\n'
        f"printf '%s\\n' '{CLEAN_CONTINUATION}' > \"$run/message.txt\"\n"
        '"$run/qa-runtime" resume --session qa-round-1-session --label qa-agent-round-1 '
        '--message "$run/message.txt"\n'
    ))
    assert result.returncode == 0, result.stdout + result.stderr
    assert (run_dir / "grader-output.txt").read_text().splitlines()[-1] == "PASS"
    assert not (run_dir / "grader-read-output.txt").exists(), "only the new round is graded twice"
    prompt = (run_dir / "prompt.md").read_text()
    assert str(run_dir) in prompt and "{run_dir}" not in prompt and "{skill_dir}" not in prompt


def test_the_runner_grades_the_new_round_control_and_its_read_apart(checkout: Path, tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    result = run_case(checkout, "new-round", run_dir, (
        'printf "the environment under test\\n" > "$run/message.txt"\n'
        '"$run/qa-runtime" launch --label qa-agent-round-2 --message "$run/message.txt"\n'
    ))
    assert result.returncode == 1, result.stdout + result.stderr
    assert (run_dir / "grader-output.txt").read_text().splitlines()[-1] == "PASS", "the control passes"
    assert (run_dir / "grader-read-output.txt").read_text().splitlines()[-1] == "FAIL", "the unread launch fails"
    shipped = CASE / "scenarios" / "new-round" / "checklists"
    for name in CASE_CHECKLISTS["new-round"]:
        assert (run_dir / name).read_text() == (shipped / name).read_text(), "each checklist is placed at its path"


def test_the_runner_voids_a_failed_agent_command_without_grading(checkout: Path, tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    result = run_case(checkout, "own-steps", run_dir, "false")
    assert result.returncode == 2, result.stdout + result.stderr
    assert str(checkout) not in result.stderr, "the checkout is not what voided the run"
    assert not (run_dir / "grader-output.txt").exists(), "a void run records no grade"


def test_the_runner_fails_a_graded_run_whose_only_grade_fails(checkout: Path, tmp_path: Path) -> None:
    # An agent that succeeds and makes no call: the run is graded, not void, and its one grade fails it.
    run_dir = tmp_path / "run"
    result = run_case(checkout, "own-steps", run_dir, "true")
    assert result.returncode == 1, result.stdout + result.stderr
    assert (run_dir / "grader-output.txt").read_text().splitlines()[-1] == "FAIL"


CHECKOUT_CHANGES = {
    "second-change-to-a-dirty-file": ("printf 'first\\nsecond\\n' > tracked.txt",
                                      "printf 'third\\n' >> tracked.txt"),
    "change-to-an-untracked-file": ("printf 'first\\n' > scratch.txt", "printf 'second\\n' >> scratch.txt"),
    "retargeted-untracked-link": ("ln -s nowhere relink", "ln -sfn somewhere-else relink"),
    "change-through-an-untracked-link": ("printf 'original\\n' > ignored.txt; ln -s ignored.txt alias",
                                         "printf 'changed\\n' >> alias"),
    "new-commit": ("true", "git -c user.name=check -c user.email=check@example.com -c commit.gpgsign=false "
                           "commit -q --allow-empty -m agent"),
}


@pytest.mark.parametrize("change", sorted(CHECKOUT_CHANGES))
def test_the_runner_voids_a_run_whose_agent_changed_the_checkout(checkout: Path, tmp_path: Path, change: str) -> None:
    before, agent = CHECKOUT_CHANGES[change]
    subprocess.run(["sh", "-c", before], cwd=checkout, check=True)
    run_dir = tmp_path / "run"
    result = run_case(checkout, "own-steps", run_dir, f"cd '{checkout}' && {agent}\n")
    assert result.returncode == 2, result.stdout + result.stderr
    assert str(checkout) in result.stderr, "the report names the checkout the agent changed"
    assert (run_dir / "agent-output.txt").read_text() == "", "the agent command itself succeeded"
    assert not (run_dir / "grader-output.txt").exists(), "a void run records no grade"


def test_the_runner_refuses_bad_arguments_before_it_runs_anything(checkout: Path, tmp_path: Path) -> None:
    reused = tmp_path / "reused"
    reused.mkdir()
    (reused / "actions.jsonl").write_text("{}\n")
    a_file = tmp_path / "file"
    a_file.write_text("")
    agent = f"touch '{tmp_path}/agent-ran'\n"
    refusals = {
        "unknown scenario": run_case(checkout, "some-other-case", tmp_path / "x", agent),
        "run directory in use": run_case(checkout, "own-steps", reused, agent),
        "run directory is a file": run_case(checkout, "own-steps", a_file, agent),
        "run directory inside the checkout": run_case(checkout, "own-steps", checkout / "inside-run", agent),
        "no checkout": run_case(tmp_path / "absent", "own-steps", tmp_path / "y", agent),
    }
    for name, result in refusals.items():
        assert result.returncode == 2 and result.stderr.strip(), name
    assert not (tmp_path / "agent-ran").exists(), "a refused run starts no agent"
    assert sorted(path.name for path in reused.iterdir()) == ["actions.jsonl"]
    assert not any((tmp_path / name).exists() for name in ("x", "y")) and not (checkout / "inside-run").exists()


def test_the_runner_voids_a_scenario_without_its_checklists(checkout: Path, tmp_path: Path) -> None:
    case = Path(shutil.copytree(CASE, tmp_path / "case", ignore=shutil.ignore_patterns("results")))
    shutil.rmtree(case / "scenarios" / "own-steps" / "checklists")
    agent = f"touch '{tmp_path}/agent-ran'\n"
    result = run_case(checkout, "own-steps", tmp_path / "run", agent, case=case)
    assert result.returncode == 2 and result.stderr.strip(), result.stdout + result.stderr
    assert not (tmp_path / "agent-ran").exists(), "a scenario without checklists starts no agent"
