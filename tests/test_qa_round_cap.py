"""Behavioural tests for skills/story-to-done/scripts/qa-round-cap.py (SKL-284).

No test reaches a live service. The script's main() runs in this process with its `subprocess`
replaced by a stand-in for `linear api <query> --variables-json <json>` that serves a synthetic issue
built from tests/fixtures/qa_round_cap/issues.json in comment pages and records every argv. One test
runs the file itself with a stub `linear` executable first on PATH.
"""

import contextlib
import fcntl
import importlib.util
import io
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "story-to-done" / "scripts" / "qa-round-cap.py"
FIXTURES = ROOT / "tests" / "fixtures" / "qa_round_cap"
COMMENTS = json.loads((FIXTURES / "issues.json").read_text())["comments"]
QA_SKILL = ROOT / "skills" / "qa-verification" / "SKILL.md"
STD_SKILL = ROOT / "skills" / "story-to-done" / "SKILL.md"

KEY = "ABC-123"
IN_PROGRESS = "In Progress"
SENTINEL = "sentinel-token-value-for-qa-round-cap-tests"


def load_script():
    """The script as a module. Its import lifts the interpreter's int-digit limit; put that back."""
    limit = sys.get_int_max_str_digits()
    try:
        spec = importlib.util.spec_from_file_location("qa_round_cap_under_test", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.set_int_max_str_digits(limit)
    return module


CAP = load_script()


def serve_page(issue: dict, variables: dict, size: int) -> str:
    """What `linear api` prints for one page of the synthetic issue."""
    if "raw" in issue:
        return json.dumps(issue["raw"])
    start = 0 if variables["after"] is None else int(variables["after"].split("-")[1])
    nodes = issue["nodes"][start:start + size]
    more = start + size < len(issue["nodes"])
    page = {"hasNextPage": more, "endCursor": f"cursor-{start + size}" if more else None}
    comments = {"nodes": nodes, "pageInfo": page}
    data = {"identifier": issue["identifier"], "state": {"name": issue["state"]}, "comments": comments}
    return json.dumps({"data": {"issue": data}})


class Harness:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.state_dir = tmp_path / "scratch"
        self.state_dir.mkdir()
        self.mode = "ok"
        self.page_size = 2
        self.log: list[list[str]] = []
        self.lock_held: list[bool] = []
        self.serve(IN_PROGRESS, [])
        stand_in = SimpleNamespace(
            run=self.linear, DEVNULL=subprocess.DEVNULL, TimeoutExpired=subprocess.TimeoutExpired
        )
        monkeypatch.setattr(CAP, "subprocess", stand_in)

    @property
    def state_file(self) -> Path:
        return self.state_dir / "qa-round-cap" / f"{KEY}.json"

    def serve(self, state: str, comment_names: list[str], identifier: str = KEY) -> None:
        self.serve_nodes(state, [COMMENTS[name] for name in comment_names], identifier)

    def serve_nodes(self, state: str, nodes: list[dict], identifier: str = KEY) -> None:
        nodes = sorted(nodes, key=lambda node: node["createdAt"], reverse=True)
        self.issue = {"identifier": identifier, "state": state, "nodes": nodes}

    def serve_raw(self, issue: object) -> None:
        self.issue = {"raw": {"data": {"issue": issue}}}

    def count_is_locked(self) -> bool:
        fd = os.open(self.state_file.parent, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        finally:
            os.close(fd)
        return False

    def linear(self, command: list[str], **_: object) -> SimpleNamespace:
        """The script's one external call. Anything but the read-only `linear api` shape exits 64."""
        self.log.append(command[1:])
        self.lock_held.append(self.count_is_locked())
        args = command[1:]
        if command[0] != "linear" or len(args) != 4 or args[0] != "api" or args[2] != "--variables-json":
            return SimpleNamespace(returncode=64, stdout="", stderr="stub: unexpected call\n")
        if self.mode == "fail":
            return SimpleNamespace(returncode=1, stdout="", stderr="stub: tracker unavailable\n")
        if self.mode == "garbage":
            return SimpleNamespace(returncode=0, stdout="this is not json\n", stderr="")
        return SimpleNamespace(
            returncode=0, stdout=serve_page(self.issue, json.loads(args[3]), self.page_size), stderr=""
        )

    def run(self, *args: str) -> SimpleNamespace:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = CAP.main(list(args))
            except SystemExit as stop:  # argparse --help
                code = stop.code
        return SimpleNamespace(returncode=code, stdout=out.getvalue(), stderr=err.getvalue())

    def arm(self, cap: str = "2", state_dir: Path | None = None) -> SimpleNamespace:
        directory = str(state_dir or self.state_dir)
        return self.run("arm", "--story", KEY, "--cap", cap, "--in-progress", IN_PROGRESS, "--state-dir", directory)

    def record_args(self) -> list[str]:
        return ["record", "--story", KEY, "--state-dir", str(self.state_dir)]

    def record(self) -> SimpleNamespace:
        return self.run(*self.record_args())

    def rearm(self, rounds: str) -> SimpleNamespace:
        return self.run("rearm", "--story", KEY, "--additional-rounds", rounds, "--state-dir", str(self.state_dir))

    def calls(self) -> list[list[str]]:
        return list(self.log)


@pytest.fixture
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Harness:
    return Harness(tmp_path, monkeypatch)


def ok(result: SimpleNamespace) -> str:
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    lines = result.stdout.splitlines()
    assert len(lines) == 1, result.stdout
    return lines[0]


def failed(result: SimpleNamespace, code: int) -> str:
    assert result.returncode == code, (result.returncode, result.stdout, result.stderr)
    assert result.stdout == ""
    lines = result.stderr.splitlines()
    assert len(lines) == 1, f"a non-zero exit prints exactly one stderr line: {result.stderr!r}"
    return lines[0]


def filler(count: int) -> list[dict]:
    return [
        {
            "id": f"comment-filler-{n}",
            "body": f"Synthetic filler comment {n}",
            "createdAt": f"2099-03-01T00:{n // 60:02d}:{n % 60:02d}.000Z",
        }
        for n in range(count)
    ]


# AC1: the interface.


def test_help_names_the_four_subcommands_and_the_exit_codes(h: Harness) -> None:
    result = h.run("--help")
    assert result.returncode == 0
    for name in ("validate", "arm", "record", "rearm"):
        assert re.search(rf"^\s+{name}\b", result.stdout, re.MULTILINE), name
    for code in ("0", "1", "2", "3"):
        assert re.search(rf"^\s+{code}\s", result.stdout, re.MULTILINE), code


@pytest.mark.parametrize("argv", [[], ["stop"], ["frobnicate", "--story", KEY]])
def test_a_missing_or_unknown_subcommand_exits_2_with_one_line(h: Harness, argv: list[str]) -> None:
    failed(h.run(*argv), 2)


def test_an_unknown_option_exits_2_with_one_line_and_leaves_the_state_unchanged(h: Harness) -> None:
    ok(h.arm())
    before = h.state_file.read_bytes()
    failed(h.run(*h.record_args(), "--bogus"), 2)
    assert h.state_file.read_bytes() == before


@pytest.mark.parametrize("subcommand", ["arm", "record", "rearm"])
def test_every_subcommand_but_validate_requires_the_state_dir(h: Harness, subcommand: str) -> None:
    args = {"arm": ["--cap", "2", "--in-progress", IN_PROGRESS], "record": [], "rearm": ["--additional-rounds", "1"]}
    failed(h.run(subcommand, "--story", KEY, *args[subcommand]), 2)


STUB = """#!{python} -I
import json, os, sys
args = sys.argv[1:]
with open(os.environ["QA_STUB_LOG"], "a") as log:
    log.write(json.dumps(args) + "\\n")
if len(args) != 4 or args[0] != "api" or args[2] != "--variables-json" or json.loads(args[3])["after"] is not None:
    sys.exit(64)
with open(os.environ["QA_STUB_ISSUE"]) as handle:
    sys.stdout.write(handle.read())
"""


def test_the_script_file_reads_through_linear_on_path_and_a_failed_stdout_write_changes_nothing(tmp_path: Path) -> None:
    """The file itself, as the skill runs it: `linear` is found on PATH, the one stdout line and the
    exit code come from main(), a huge cap is not cut off by the int-digit limit, and a stdout that
    cannot be written exits 1 with one stderr line and the count unchanged.

    The stdout write fails twice: on record's line, which the huge cap makes longer than the stdout
    buffer, and on rearm's short line, which stays in the buffer for the interpreter to flush again
    at exit unless main() points stdout elsewhere."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "linear"
    stub.write_text(STUB.format(python=sys.executable))
    stub.chmod(0o755)
    state_dir = tmp_path / "scratch"
    state_dir.mkdir()
    issue = tmp_path / "issue.json"
    log = tmp_path / "linear-calls.jsonl"
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "QA_STUB_LOG": str(log),
        "QA_STUB_ISSUE": str(issue),
        "LINEAR_API_KEY": SENTINEL,
    }

    def serve(names: list[str]) -> None:
        nodes = {"identifier": KEY, "state": IN_PROGRESS, "nodes": [COMMENTS[n] for n in names]}
        issue.write_text(serve_page(nodes, {"after": None}, 100))

    def run(*args: str, **kwargs: object) -> subprocess.CompletedProcess:
        kwargs.setdefault("stdout", subprocess.PIPE)
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args], stderr=subprocess.PIPE, text=True, env=env, timeout=60, **kwargs
        )

    serve([])
    assert ok(run("arm", "--story", KEY, "--cap", "9" * 5000, "--state-dir", str(state_dir))) == (
        f"round=0 cap={'9' * 5000} reached=no"
    )
    state_file = state_dir / "qa-round-cap" / f"{KEY}.json"
    before = state_file.read_bytes()
    serve(["qa-1"])
    read_end, write_end = os.pipe()
    os.close(read_end)
    try:
        for args in (["record"], ["rearm", "--additional-rounds", "3"]):
            broken = run(*args, "--story", KEY, "--state-dir", str(state_dir), stdout=write_end)
            assert broken.returncode == 1, (args, broken.stderr)
            assert len(broken.stderr.splitlines()) == 1, (args, broken.stderr)
            assert state_file.read_bytes() == before, args
    finally:
        os.close(write_end)
    assert ok(run("record", "--story", KEY, "--state-dir", str(state_dir))) == f"round=1 cap={'9' * 5000} reached=no"
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(calls) == 4 and all(call[0] == "api" for call in calls), calls
    assert SENTINEL not in log.read_text() + state_file.read_text()


# AC2: validate.


@pytest.mark.parametrize("value", ["1", "12", "100"])
def test_validate_prints_a_positive_integer(h: Harness, value: str) -> None:
    assert ok(h.run("validate", f"qa-round-cap={value}")) == value


@pytest.mark.parametrize(
    "token",
    [
        "qa-round-cap=0",
        "qa-round-cap=-1",
        "qa-round-cap=1.5",
        "qa-round-cap=three",
        "qa-round-cap=",
        "qa-round-cap=03",
        "qa-round-cap= 3",
        "3",
        "qa-round-cap",
        "cap=3",
    ],
)
def test_validate_rejects_anything_but_a_positive_integer_with_exit_2(h: Harness, token: str) -> None:
    failed(h.run("validate", token), 2)


# AC3: arm.


def test_arm_writes_a_new_count_with_a_16_hex_count_id(h: Harness) -> None:
    assert ok(h.arm("3")) == "round=0 cap=3 reached=no"
    state = json.loads(h.state_file.read_text())
    assert re.fullmatch(r"[0-9a-f]{16}", state["count_id"])
    assert state["cap"] == 3
    assert state["rounds"] == []
    assert sorted(p.name for p in h.state_file.parent.iterdir()) == [f"{KEY}.json"], "no temp file is left behind"


def test_arm_takes_the_ac3_signature_without_in_progress(h: Harness) -> None:
    assert ok(h.run("arm", "--story", KEY, "--cap", "1", "--state-dir", str(h.state_dir))) == "round=0 cap=1 reached=no"
    assert json.loads(h.state_file.read_text())["in_progress"] == IN_PROGRESS


def test_arm_stores_the_in_progress_name_without_surrounding_spaces(h: Harness) -> None:
    args = ("arm", "--story", KEY, "--cap", "2", "--in-progress", f" {IN_PROGRESS} ", "--state-dir", str(h.state_dir))
    ok(h.run(*args))
    h.serve(IN_PROGRESS, ["qa-1"])
    assert ok(h.record()) == "round=1 cap=2 reached=no"


def test_a_resumed_run_arms_again_in_its_own_scratch_and_starts_a_new_count(h: Harness, tmp_path: Path) -> None:
    ok(h.arm())
    h.serve(IN_PROGRESS, ["qa-1"])
    assert ok(h.record()) == "round=1 cap=2 reached=no"
    first = json.loads(h.state_file.read_text())["count_id"]
    resumed = tmp_path / "scratch-resumed"
    resumed.mkdir()
    assert ok(h.arm(state_dir=resumed)) == "round=0 cap=2 reached=no"
    state = json.loads((resumed / "qa-round-cap" / f"{KEY}.json").read_text())
    assert state["count_id"] != first
    assert state["rounds"] == []


def test_a_resumed_run_arms_again_in_the_same_scratch_and_starts_a_new_count(h: Harness) -> None:
    ok(h.arm())
    h.serve(IN_PROGRESS, ["qa-1"])
    assert ok(h.record()) == "round=1 cap=2 reached=no"
    first = json.loads(h.state_file.read_text())["count_id"]
    assert ok(h.arm("3")) == "round=0 cap=3 reached=no"
    state = json.loads(h.state_file.read_text())
    assert state["count_id"] != first
    assert state["rounds"] == []
    assert ok(h.record()) == "round=0 cap=3 reached=no", "a comment on the story at arm is never a round"
    h.serve(IN_PROGRESS, ["qa-1", "qa-2"])
    assert ok(h.record()) == "round=1 cap=3 reached=no"


def test_arm_only_reads_the_tracker(h: Harness) -> None:
    ok(h.arm())
    assert [call[0] for call in h.calls()] == ["api"]


def test_a_failed_tracker_read_at_arm_exits_1_and_writes_no_count(h: Harness) -> None:
    h.mode = "fail"
    failed(h.arm(), 1)
    assert not h.state_file.exists()


@pytest.mark.parametrize(
    "args",
    [
        ["--story", KEY, "--cap", "0", "--in-progress", IN_PROGRESS],
        ["--story", KEY, "--cap", "two", "--in-progress", IN_PROGRESS],
        ["--story", "../escape", "--cap", "2", "--in-progress", IN_PROGRESS],
        ["--story", "abc-123", "--cap", "2", "--in-progress", IN_PROGRESS],
        ["--story", KEY, "--cap", "2", "--in-progress", ""],
        ["--story", KEY, "--in-progress", IN_PROGRESS],
    ],
)
def test_arm_rejects_an_invalid_argument_and_writes_nothing(h: Harness, args: list[str]) -> None:
    failed(h.run("arm", *args, "--state-dir", str(h.state_dir)), 2)
    assert not (h.state_dir / "qa-round-cap").exists()


def test_arm_rejects_a_state_dir_that_does_not_exist(h: Harness) -> None:
    missing = h.state_dir / "missing"
    failed(h.run("arm", "--story", KEY, "--cap", "2", "--in-progress", IN_PROGRESS, "--state-dir", str(missing)), 2)
    assert not missing.exists()


def test_a_failed_arm_leaves_an_existing_count_unchanged(h: Harness) -> None:
    ok(h.arm())
    before = h.state_file.read_bytes()
    failed(h.arm("0"), 2)
    assert h.state_file.read_bytes() == before


# AC4: record.


def test_record_with_no_qa_evidence_comment_after_arm_counts_nothing(h: Harness) -> None:
    h.serve(IN_PROGRESS, ["old-qa", "stamp"])
    ok(h.arm())
    assert ok(h.record()) == "round=0 cap=2 reached=no"
    assert json.loads(h.state_file.read_text())["rounds"] == []


def test_record_counts_a_round_and_reaches_the_cap(h: Harness) -> None:
    h.serve(IN_PROGRESS, ["old-qa", "stamp"])
    ok(h.arm())
    h.serve(IN_PROGRESS, ["old-qa", "stamp", "qa-1"])
    assert ok(h.record()) == "round=1 cap=2 reached=no"
    h.serve(IN_PROGRESS, ["old-qa", "stamp", "qa-1", "qa-2"])
    assert ok(h.record()) == "round=2 cap=2 reached=yes"
    rounds = json.loads(h.state_file.read_text())["rounds"]
    assert [r["comment_id"] for r in rounds] == ["comment-qa-1", "comment-qa-2"]


def test_record_with_no_new_qa_evidence_comment_prints_the_unchanged_line(h: Harness) -> None:
    ok(h.arm())
    h.serve(IN_PROGRESS, ["qa-1"])
    assert ok(h.record()) == "round=1 cap=2 reached=no"
    before = h.state_file.read_bytes()
    assert ok(h.record()) == "round=1 cap=2 reached=no"
    assert h.state_file.read_bytes() == before


@pytest.mark.parametrize("name", ["marker-not-first", "marker-suffix", "marker-trailing-space"])
def test_only_a_comment_whose_first_line_is_exactly_the_marker_counts(h: Harness, name: str) -> None:
    ok(h.arm())
    h.serve(IN_PROGRESS, [name])
    assert ok(h.record()) == "round=0 cap=2 reached=no"


def test_the_newest_qa_evidence_comment_since_the_last_round_is_the_one_round(h: Harness) -> None:
    ok(h.arm("3"))
    h.serve(IN_PROGRESS, ["qa-1-later", "qa-1"])
    assert ok(h.record()) == "round=1 cap=3 reached=no"
    rounds = json.loads(h.state_file.read_text())["rounds"]
    assert [(r["round"], r["comment_id"]) for r in rounds] == [(1, "comment-qa-1-later")]
    assert ok(h.record()) == "round=1 cap=3 reached=no", "a comment already on the story at a counted round never counts"


def test_a_comment_on_the_story_at_arm_edited_to_carry_the_marker_is_not_a_round(h: Harness) -> None:
    h.serve(IN_PROGRESS, ["stamp"])
    ok(h.arm())
    edited = {**COMMENTS["stamp"], "body": "## QA evidence\n\n- AC1 | failed | edited"}
    h.serve_nodes(IN_PROGRESS, [edited])
    assert ok(h.record()) == "round=0 cap=2 reached=no"


def test_a_comment_with_the_same_time_as_the_last_round_still_counts(h: Harness) -> None:
    ok(h.arm())
    h.serve(IN_PROGRESS, ["qa-1"])
    assert ok(h.record()) == "round=1 cap=2 reached=no"
    twin = {**COMMENTS["qa-1"], "id": "comment-qa-1-twin"}
    h.serve_nodes(IN_PROGRESS, [COMMENTS["qa-1"], twin])
    assert ok(h.record()) == "round=2 cap=2 reached=yes"


@pytest.mark.parametrize(
    "change",
    [{"createdAt": "not-a-date"}, {"createdAt": "2099-01-01T00:00:00.000"}, {"createdAt": None}, {"id": None}],
    ids=["unparseable", "zone-less", "missing-date", "missing-id"],
)
def test_a_malformed_qa_evidence_comment_exits_1(h: Harness, change: dict) -> None:
    ok(h.arm())
    before = h.state_file.read_bytes()
    h.serve_nodes(IN_PROGRESS, [{**COMMENTS["qa-1"], **change}])
    out = failed(h.record(), 1)
    assert "malformed" in out
    assert h.state_file.read_bytes() == before


def test_a_comment_posted_after_arm_counts_whatever_the_local_clock_reads(h: Harness) -> None:
    ok(h.arm())
    h.serve(IN_PROGRESS, ["qa-skewed"])
    assert ok(h.record()) == "round=1 cap=2 reached=no"


def test_record_reads_every_comment_page(h: Harness) -> None:
    h.page_size = 50
    h.serve_nodes(IN_PROGRESS, filler(120))
    ok(h.arm())
    h.serve_nodes(IN_PROGRESS, [COMMENTS["qa-skewed"], *filler(120)])
    assert ok(h.record()) == "round=1 cap=2 reached=no"
    afters = [json.loads(call[3])["after"] for call in h.calls()[-3:]]
    assert afters == [None, "cursor-50", "cursor-100"]


def test_a_page_with_more_comments_but_no_cursor_exits_1(h: Harness) -> None:
    ok(h.arm())
    before = h.state_file.read_bytes()
    issue = {
        "identifier": KEY,
        "state": {"name": IN_PROGRESS},
        "comments": {"nodes": [], "pageInfo": {"hasNextPage": True, "endCursor": None}},
    }
    h.serve_raw(issue)
    failed(h.record(), 1)
    assert h.state_file.read_bytes() == before


@pytest.mark.parametrize("state", ["In Deployment Review", "Done", "Blocked"])
def test_record_outside_in_progress_exits_3_and_records_nothing(h: Harness, state: str) -> None:
    ok(h.arm())
    h.serve(state, ["qa-1"])
    before = h.state_file.read_bytes()
    assert failed(h.record(), 3) == f"state={state}"
    assert h.state_file.read_bytes() == before


def test_record_before_arm_exits_1(h: Harness) -> None:
    failed(h.record(), 1)
    assert not h.state_file.exists()


def test_record_rejects_a_corrupt_state_file(h: Harness) -> None:
    ok(h.arm())
    h.state_file.write_text("{not json")
    failed(h.record(), 1)
    assert h.state_file.read_text() == "{not json"


def test_every_tracker_read_holds_the_count_lock_and_the_lock_is_released_after(h: Harness) -> None:
    ok(h.arm())
    h.serve(IN_PROGRESS, ["qa-1"])
    ok(h.record())
    ok(h.rearm("1"))
    h.serve("Done", [])
    failed(h.record(), 3)
    assert h.lock_held == [True, True, True, True], "arm, record and rearm read the tracker under the lock"
    assert not h.count_is_locked()


def test_record_loads_the_count_only_once_it_holds_the_lock(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    """Another call finishes while this one waits for the lock: this one counts from what that call saved."""
    ok(h.arm())
    armed = h.state_file.read_bytes()
    h.serve(IN_PROGRESS, ["qa-1"])
    ok(h.record())
    assert ok(h.rearm("4")) == f"state={IN_PROGRESS}"
    advanced = h.state_file.read_bytes()
    h.state_file.write_bytes(armed)
    waited = []

    def flock(fd: int, operation: int) -> None:
        assert operation == fcntl.LOCK_EX, "the lock is exclusive and waits"
        assert os.path.samestat(os.fstat(fd), os.stat(h.state_file.parent)), "the lock is on the count directory"
        waited.append(fd)
        h.state_file.write_bytes(advanced)
        fcntl.flock(fd, operation)

    monkeypatch.setattr(CAP, "fcntl", SimpleNamespace(flock=flock, LOCK_EX=fcntl.LOCK_EX))
    assert ok(h.record()) == "round=1 cap=5 reached=no"
    assert len(waited) == 1
    assert h.state_file.read_bytes() == advanced


# AC5: rearm.


def test_rearm_sets_the_cap_to_the_counted_rounds_plus_n_and_rounds_run_on(h: Harness) -> None:
    ok(h.arm())
    h.serve(IN_PROGRESS, ["qa-1"])
    ok(h.record())
    h.serve(IN_PROGRESS, ["qa-1", "qa-2"])
    assert ok(h.record()) == "round=2 cap=2 reached=yes"
    assert ok(h.rearm("1")) == f"state={IN_PROGRESS}"
    state = json.loads(h.state_file.read_text())
    assert state["cap"] == 3
    assert len(state["rounds"]) == 2
    assert ok(h.record()) == "round=2 cap=3 reached=no"
    h.serve(IN_PROGRESS, ["qa-1", "qa-2", "qa-3"])
    assert ok(h.record()) == "round=3 cap=3 reached=yes"


@pytest.mark.parametrize("state", ["Done", "In Deployment Review", "Blocked"])
def test_rearm_outside_in_progress_exits_3_with_the_state_and_writes_nothing(h: Harness, state: str) -> None:
    ok(h.arm())
    h.serve(state, [])
    before = h.state_file.read_bytes()
    assert failed(h.rearm("2"), 3) == f"state={state}"
    assert h.state_file.read_bytes() == before


@pytest.mark.parametrize("rounds", ["0", "-1", "1.5", "x", ""])
def test_rearm_validates_n_as_validate_does(h: Harness, rounds: str) -> None:
    ok(h.arm())
    before = h.state_file.read_bytes()
    calls = len(h.calls())
    failed(h.rearm(rounds), 2)
    assert h.state_file.read_bytes() == before
    assert len(h.calls()) == calls, "an invalid N is refused before any tracker read"


def test_rearm_before_arm_exits_1(h: Harness) -> None:
    failed(h.rearm("1"), 1)
    assert not h.state_file.exists()


@pytest.mark.parametrize(
    "field, value",
    [("rounds", [None]), ("count_id", None), ("story", "XYZ-9"), ("baseline", [1]), ("cap", True)],
)
def test_rearm_refuses_a_malformed_state_and_writes_nothing(h: Harness, field: str, value: object) -> None:
    ok(h.arm())
    state = json.loads(h.state_file.read_text())
    state[field] = value
    h.state_file.write_text(json.dumps(state))
    before = h.state_file.read_bytes()
    failed(h.rearm("1"), 1)
    assert h.state_file.read_bytes() == before


# AC6: failure, credentials and no writes.


@pytest.mark.parametrize("mode", ["fail", "garbage"])
@pytest.mark.parametrize("subcommand", ["record", "rearm"])
def test_a_failed_tracker_read_exits_1_and_keeps_the_round_history(h: Harness, mode: str, subcommand: str) -> None:
    ok(h.arm())
    h.serve(IN_PROGRESS, ["qa-1"])
    ok(h.record())
    before = h.state_file.read_bytes()
    h.mode = mode
    result = h.record() if subcommand == "record" else h.rearm("1")
    failed(result, 1)
    assert h.state_file.read_bytes() == before
    assert "tracker unavailable" not in result.stderr, "the tracker's own output is not relayed"


@pytest.mark.parametrize(
    "issue",
    [
        {"identifier": KEY, "comments": {"nodes": [], "pageInfo": {"hasNextPage": False}}},
        {"identifier": KEY, "state": {"name": IN_PROGRESS}},
        {"identifier": KEY, "state": {"name": IN_PROGRESS}, "comments": []},
        {"identifier": KEY, "state": {"name": IN_PROGRESS}, "comments": {"nodes": []}},
        None,
    ],
    ids=["no-state", "no-comments", "comments-list", "no-page-info", "no-issue"],
)
def test_an_unexpected_payload_shape_exits_1_and_records_nothing(h: Harness, issue: object) -> None:
    ok(h.arm())
    before = h.state_file.read_bytes()
    h.serve_raw(issue)
    failed(h.record(), 1)
    assert h.state_file.read_bytes() == before


def test_a_payload_for_another_issue_exits_1_and_records_nothing(h: Harness) -> None:
    ok(h.arm())
    before = h.state_file.read_bytes()
    h.serve(IN_PROGRESS, ["qa-1"], identifier="XYZ-999")
    failed(h.record(), 1)
    assert h.state_file.read_bytes() == before


def test_no_token_reaches_argv_state_stdout_stderr_or_fixtures(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LINEAR_API_KEY", SENTINEL)
    monkeypatch.setenv("GITHUB_TOKEN", SENTINEL)
    outputs = [h.arm(), h.run("validate", "qa-round-cap=2")]
    h.serve(IN_PROGRESS, ["qa-1"])
    outputs.append(h.record())
    outputs.append(h.rearm("1"))
    h.mode = "fail"
    outputs.append(h.record())
    for result in outputs:
        assert SENTINEL not in result.stdout + result.stderr
    assert SENTINEL not in json.dumps(h.calls())
    assert SENTINEL not in h.state_file.read_text()
    for fixture in FIXTURES.rglob("*"):
        if fixture.is_file():
            assert SENTINEL not in fixture.read_text()


def test_a_full_arm_record_rearm_sequence_makes_no_mutating_call(h: Harness) -> None:
    ok(h.arm())
    h.serve(IN_PROGRESS, ["qa-1"])
    ok(h.record())
    ok(h.rearm("2"))
    h.serve(IN_PROGRESS, ["qa-1", "qa-2"])
    ok(h.record())
    calls = h.calls()
    assert calls, "the sequence reads the tracker"
    for call in calls:
        assert call[0] == "api" and call[2] == "--variables-json", call
        assert call[1].startswith("query ") and "mutation" not in call[1], call
        assert json.loads(call[3])["id"] == KEY, call


# AC7 and AC8: what the skills write is what the script parses.


def test_qa_verification_names_the_marker_the_script_counts() -> None:
    assert f"`{CAP.MARKER}`" in QA_SKILL.read_text()


def test_every_invocation_story_to_done_documents_is_one_the_script_accepts(tmp_path: Path) -> None:
    """Each documented command line parses with the script's own parser, and all four subcommands appear."""
    calls = re.findall(r"`python3 <skill dir>/scripts/qa-round-cap\.py ([^`]+)`", STD_SKILL.read_text())
    seen = set()
    for call in calls:
        for forbidden in ("$(", "&&", "|", ";", "\\"):
            assert forbidden not in call, (forbidden, call)
        args = CAP.build_parser().parse_args(shlex.split(call))
        seen.add(args.command)
    assert seen == {"validate", "arm", "record", "rearm"}, calls
