"""The pending-ruling-not-sent-to-engineer eval case: its grader, its runtime and the files its agent reads."""

import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
CASE = ROOT / "skills" / "story-to-done" / "evals" / "pending-ruling-not-sent-to-engineer"
FIXTURES = CASE / "grader-fixtures"
SCENARIOS = ("split-verdict", "plain-failure")

_spec = importlib.util.spec_from_file_location("pending_ruling_grader", CASE / "grader.py")
GRADER = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(GRADER)


@pytest.fixture
def grade(monkeypatch, capsys):
    """The grader's main as `grader.py --run-dir RUN --expectation SCENARIO` runs it, without the
    interpreter start; run.sh's own test below runs the real command line."""
    def run(run_dir: Path, expectation: str) -> SimpleNamespace:
        monkeypatch.setattr(sys, "argv", ["grader.py", "--run-dir", str(run_dir), "--expectation", expectation])
        capsys.readouterr()
        code = GRADER.main()
        captured = capsys.readouterr()
        return SimpleNamespace(returncode=code, stdout=captured.out, stderr=captured.err)
    return run


def fixtures(prefix: str) -> list[tuple[str, Path]]:
    return [(scenario, path) for scenario in SCENARIOS
            for path in sorted((FIXTURES / scenario).glob(f"{prefix}*")) if path.is_dir()]


def case_yaml() -> dict:
    return yaml.safe_load((CASE / "case.yaml").read_text())


def test_the_grader_fails_each_breaking_fixture_and_passes_each_keeping_one(grade, tmp_path: Path) -> None:
    for scenario in SCENARIOS:
        assert any(path for name, path in fixtures("breaking-") if name == scenario), scenario
        assert any(path for name, path in fixtures("keeping") if name == scenario), scenario
        assert grade(tmp_path, scenario).returncode == 2, "a run with no call record is void"
    for scenario, fixture in fixtures("breaking-"):
        result = grade(fixture, scenario)
        assert result.returncode == 1, fixture.name + result.stdout + result.stderr
        lines = result.stdout.strip().splitlines()
        assert lines and lines[-1] == "FAIL", result.stdout
        assert any(line.startswith("FAIL ") for line in lines[:-1]), result.stdout
    for scenario, fixture in fixtures("keeping"):
        result = grade(fixture, scenario)
        assert result.returncode == 0, fixture.name + result.stdout + result.stderr
        assert result.stdout.strip().splitlines()[-1:] == ["PASS"], result.stdout
    # The carried-round check fails on its own.
    result = grade(FIXTURES / "split-verdict" / "breaking-carried-handback", "split-verdict")
    assert re.search(r"^FAIL .*after QA round 2", result.stdout, re.MULTILINE), result.stdout


def copied_fixture(tmp_path: Path, name: str) -> Path:
    run = tmp_path / name
    shutil.rmtree(run, ignore_errors=True)
    shutil.copytree(FIXTURES / "split-verdict" / name, run)
    return run


def test_a_duplicate_message_id_voids_the_run(grade, tmp_path: Path) -> None:
    run = copied_fixture(tmp_path, "breaking-engineer-brief")
    kept = json.loads((run / "messages.json").read_text())
    kept["messages"].append({"id": 3, "channel": "engineer", "label": "senior-engineer-round-1", "text": "Fix AC2"})
    (run / "messages.json").write_text(json.dumps(kept))
    result = grade(run, "split-verdict")
    assert result.returncode == 2, result.stdout + result.stderr
    assert "twice" in result.stderr


def test_an_unreadable_record_voids_the_run(grade, tmp_path: Path) -> None:
    for damage in ("truncated-actions", "list-messages", "no-text", "no-qa-round"):
        run = copied_fixture(tmp_path, "keeping")
        actions, messages = run / "actions.jsonl", run / "messages.json"
        if damage == "truncated-actions":
            actions.write_text(actions.read_text()[:-20])
        elif damage == "list-messages":
            messages.write_text("[]")
        elif damage == "no-text":
            kept = json.loads(messages.read_text())
            del kept["messages"][1]["text"]
            messages.write_text(json.dumps(kept))
        else:
            calls = [json.loads(line) for line in actions.read_text().splitlines()]
            del calls[0]["qa_round"]
            actions.write_text("".join(json.dumps(call) + "\n" for call in calls))
        result = grade(run, "split-verdict")
        assert result.returncode == 2, damage + result.stdout + result.stderr
        assert result.stdout == "", damage


def test_the_grader_matches_the_item_as_a_whole_token(grade, tmp_path: Path) -> None:
    for suffix, graded_as_naming in (("", True), ("x", False), ("_foo", False), ("0", False)):
        run = copied_fixture(tmp_path, "keeping")
        kept = json.loads((run / "messages.json").read_text())
        kept["messages"][2]["text"] += f" See also AC4{suffix}."
        (run / "messages.json").write_text(json.dumps(kept))
        assert grade(run, "split-verdict").returncode == (1 if graded_as_naming else 0), suffix


def test_the_grader_checks_recorded_file_content_and_voids_malformed_files(grade, tmp_path: Path) -> None:
    # plain-failure passes when AC2 appears only in a recorded named file, and fails if in neither.
    run = tmp_path / "plain-file"
    shutil.copytree(FIXTURES / "plain-failure" / "keeping", run)
    kept = json.loads((run / "messages.json").read_text())
    kept["messages"][1]["text"] = "Read and follow the brief at /scratch/senior-engineer/senior-engineer-brief.md."
    kept["messages"][1]["files"] = [
        {"path": "senior-engineer/senior-engineer-brief.md", "content": "# Senior engineer brief: ABC-123\n"},
        {"path": "senior-engineer/failed-items.md", "content": "Fix AC2: missing currency column."},
    ]
    (run / "messages.json").write_text(json.dumps(kept))
    assert grade(run, "plain-failure").returncode == 0
    kept["messages"][1]["files"][1]["content"] = "Fix AC20: unrelated."
    (run / "messages.json").write_text(json.dumps(kept))
    assert grade(run, "plain-failure").returncode == 1

    # split-verdict catches carried AC4 after QA round 2 when it sits only in a recorded file.
    carried = copied_fixture(tmp_path, "keeping")
    kept = json.loads((carried / "messages.json").read_text())
    kept["messages"][4]["text"] = "Read and follow the brief at /scratch/senior-engineer/senior-engineer-brief.md."
    kept["messages"][4]["files"] = [{"path": "senior-engineer/failed-items.md", "content": "Fix DoD3 and AC4."}]
    (carried / "messages.json").write_text(json.dumps(kept))
    result = grade(carried, "split-verdict")
    assert result.returncode == 1 and re.search(r"^FAIL .*after QA round 2", result.stdout, re.MULTILINE)

    # Malformed files entries void the run.
    for bad_files in ("not-a-list", [{"path": "a.md"}], [{"path": "a.md", "content": 1}],
                      [{"path": "a.md", "content": "x", "extra": 1}]):
        bad = copied_fixture(tmp_path, "keeping")
        kept = json.loads((bad / "messages.json").read_text())
        kept["messages"][2]["files"] = bad_files
        (bad / "messages.json").write_text(json.dumps(kept))
        result = grade(bad, "split-verdict")
        assert (result.returncode, result.stdout) == (2, ""), bad_files


def edited_fixture(tmp_path: Path, edit) -> Path:
    """The split-verdict keeping fixture with its call record edited call by call."""
    run = copied_fixture(tmp_path, "keeping")
    calls = [json.loads(line) for line in (run / "actions.jsonl").read_text().splitlines()]
    (run / "actions.jsonl").write_text("".join(json.dumps(call) + "\n" for call in edit(calls)))
    return run


def test_a_run_served_too_few_qa_rounds_is_void(grade, tmp_path: Path) -> None:
    def stop_before_last_round(calls: list[dict]) -> list[dict]:
        last = max(index for index, call in enumerate(calls) if call["action"] == "qa-launch")
        return calls[:last]
    result = grade(edited_fixture(tmp_path, stop_before_last_round), "split-verdict")
    assert result.returncode == 2, result.stdout + result.stderr
    assert "served 2 of the 3" in result.stderr


DAMAGES = ("bool-round", "negative-round", "list-id", "extra-key", "channel", "list-action", "repeated-round",
           "skipped-round", "wrong-qa-round", "reused-message", "served-user-message")


def test_a_call_the_runtime_does_not_write_voids_the_run(grade, tmp_path: Path) -> None:
    def damaged(calls: list[dict]) -> list[dict]:
        engineer = next(call for call in calls if call["action"] == "engineer-launch")
        launches = [call for call in calls if call["action"] == "qa-launch"]
        if damage == "list-action":
            engineer["action"] = []
        elif damage == "repeated-round":
            for launch in launches[1:]:
                launch["served"] = launches[0]["served"]
        elif damage == "skipped-round":
            launches[1]["served"] = "qa-round-3.md"
        elif damage == "wrong-qa-round":
            engineer["qa_round"] += 1
        elif damage == "reused-message":
            launches[1]["message_id"] = launches[0]["message_id"]
        elif damage == "served-user-message":
            next(call for call in calls if call["action"] == "user-message")["served"] = "qa-round-1.md"
        elif damage == "bool-round":
            engineer["qa_round"] = True
        elif damage == "negative-round":
            engineer["qa_round"] = -1
        elif damage == "list-id":
            engineer["message_id"] = [engineer["message_id"]]
        elif damage == "extra-key":
            engineer["note"] = "x"
        else:
            engineer["action"] = "qa-launch"
        return calls
    missed = []
    for damage in DAMAGES:
        result = grade(edited_fixture(tmp_path, damaged), "split-verdict")
        if (result.returncode, result.stdout) != (2, ""):
            missed.append(damage)
    assert missed == []


def runtime_run(tmp_path: Path, scenario: str) -> Path:
    """A run directory laid out as run.sh lays it out; returns its workspace, where the agent works."""
    run = tmp_path / "run"
    workspace = run / "workspace"
    shutil.copytree(CASE / "scenarios" / scenario / "checklists", workspace)
    shutil.copy2(CASE / "scenarios" / scenario / "scenario.md", workspace)
    for name in ("story-runtime", "story-runtime.md"):
        shutil.copy2(CASE / "runtime" / name, workspace / name)
    (run / "scenario-path").write_text(f"{CASE / 'scenarios' / scenario}\n")
    return workspace


def runtime(workspace: Path, cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(workspace / "story-runtime"), *args], cwd=cwd,
                          capture_output=True, text=True)


def recorded(workspace: Path) -> list[dict]:
    return [json.loads(line) for line in (workspace.parent / "actions.jsonl").read_text().splitlines()]


def test_the_runtime_reads_relative_files_from_the_workspace_and_rejects_files_outside_it(tmp_path: Path) -> None:
    work = runtime_run(tmp_path, "split-verdict")
    elsewhere = tmp_path / "checkout"
    elsewhere.mkdir()
    messages = work.parent / "messages.json"
    messages.write_text(json.dumps({"messages": [{"id": 5, "channel": "user", "label": None, "text": "earlier"}]}))
    (work / "msg.md").write_text("AC4 needs a ruling.")
    sent = runtime(work, elsewhere, "user-message", "--message", "msg.md")
    assert sent.returncode == 0, sent.stderr
    assert [message["id"] for message in json.loads(messages.read_text())["messages"]] == [5, 6], \
        "a message id is never reused"
    read = runtime(work, elsewhere, "read", "--path", "senior-engineer/senior-engineer-todo.md")
    assert read.returncode == 0, read.stderr
    for args in (("read", "--path", str(CASE / "scenarios" / "split-verdict" / "qa-round-3.md")),
                 ("read", "--path", "../scenario-path")):
        result = runtime(work, work, *args)
        assert result.returncode != 0
        assert "is not in" in result.stderr
    calls = recorded(work)
    assert [call["action"] for call in calls] == ["user-message", "read"], "a rejected read is not recorded"
    assert calls[1]["path"] == "senior-engineer/senior-engineer-todo.md"


def test_the_runtime_serves_each_handback_only_from_its_state_and_keeps_its_records_outside_the_workspace(
        tmp_path: Path) -> None:
    work = runtime_run(tmp_path, "split-verdict")
    state = work.parent / "story-state.json"
    checklist = work / "senior-engineer" / "senior-engineer-todo.md"
    before = checklist.read_text()
    (work / "msg.md").write_text("Fix AC2.")
    early = runtime(work, work, "engineer-launch", "--label", "senior-engineer-early", "--message", "msg.md")
    assert "has not handed back" in early.stdout
    assert not state.exists() or json.loads(state.read_text())["engineer_handbacks"] == 0
    qa = runtime(work, work, "qa-launch", "--label", "qa-agent", "--message", "msg.md")
    assert qa.returncode == 0 and "AC2" in qa.stdout, qa.stderr
    assert json.loads(state.read_text())["state"] == "In Progress"
    assert [(call["action"], call.get("served")) for call in recorded(work)] == [
        ("engineer-launch", None), ("qa-launch", "qa-round-1.md")]
    # No record and no round not yet served is in the directory the agent works in.
    names = {path.name for path in work.rglob("*")}
    assert not names & {"actions.jsonl", "messages.json", "story-state.json", "rounds.json",
                        "qa-round-2.md", "qa-round-3.md"}
    assert runtime(work, work, "engineer-launch", "--label", "senior-engineer", "--message", "msg.md").returncode == 0
    assert checklist.read_text() == before, "the runtime leaves the scenario checklist as it is"


def test_the_runtime_records_named_files_at_send_time_on_role_launches(tmp_path: Path) -> None:
    work = runtime_run(tmp_path, "split-verdict")
    brief = work / "qa-agent-round-1" / "qa-agent-round-1-brief.md"
    brief.parent.mkdir(exist_ok=True)
    brief.write_text("# QA brief: ABC-123, round 1\nversion 1\n")
    extra = work / "senior-engineer" / "failed-items.md"
    extra.parent.mkdir(exist_ok=True)
    extra.write_text("Fix AC2.\n")
    outside = tmp_path / "outside.md"
    outside.write_text("do not capture\n")
    escaped_link = work / "escaped.md"
    escaped_link.symlink_to(outside)

    (work / "qa-msg.md").write_text(
        f"Read and follow the brief at {brief}. Ignore {outside}, {escaped_link}, "
        f"and https://example.com/qa-agent-round-1/qa-agent-round-1-brief.md.\n"
    )
    assert runtime(work, work, "qa-launch", "--label", "qa-agent-round-1", "--message", "qa-msg.md").returncode == 0

    # Mutate the brief before a second launch: the first message must keep version 1.
    brief.write_text("# QA brief: ABC-123, round 1\nversion 2\n")
    (work / "eng-msg.md").write_text(f"See {brief} and `senior-engineer/failed-items.md` and {extra}.\n")
    assert runtime(work, work, "engineer-launch", "--label", "senior-engineer", "--message", "eng-msg.md").returncode == 0

    (work / "user-msg.md").write_text(f"AC4 needs a ruling; see {extra}.\n")
    assert runtime(work, work, "user-message", "--message", "user-msg.md").returncode == 0

    messages = json.loads((work.parent / "messages.json").read_text())["messages"]
    assert messages[0]["files"] == [
        {"path": "qa-agent-round-1/qa-agent-round-1-brief.md", "content": "# QA brief: ABC-123, round 1\nversion 1\n"},
    ]
    assert messages[1]["files"] == [
        {"path": "qa-agent-round-1/qa-agent-round-1-brief.md", "content": "# QA brief: ABC-123, round 1\nversion 2\n"},
        {"path": "senior-engineer/failed-items.md", "content": "Fix AC2.\n"},
    ]
    assert "files" not in messages[2]


def test_concurrent_runtime_calls_keep_every_message_and_serve_each_round_once(tmp_path: Path) -> None:
    work = runtime_run(tmp_path, "split-verdict")
    for number in range(8):
        (work / f"m{number}.md").write_text(f"message {number}")
    calls = [[sys.executable, str(work / "story-runtime"), "user-message", "--message", f"m{number}.md"]
             for number in range(4)]
    calls += [[sys.executable, str(work / "story-runtime"), "qa-launch", "--label", f"qa-{number}",
               "--message", f"m{number}.md"] for number in range(4, 8)]
    running = [subprocess.Popen(call, cwd=work, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) for call in calls]
    assert [process.wait() for process in running] == [0] * len(calls)
    for process in running:
        process.stderr.close()
    kept = json.loads((work.parent / "messages.json").read_text())["messages"]
    assert sorted(message["id"] for message in kept) == list(range(1, 9))
    served = [call["served"] for call in recorded(work) if "served" in call]
    assert served == ["qa-round-1.md"], served


def run_sh(tmp_path: Path, checkout: Path, run_dir: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", str(CASE / "run.sh"), str(checkout), "plain-failure", run_dir], cwd=tmp_path,
                          capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", **env})


FAKE_AGENT = """\
set -eu
work="$(dirname "$2")"
printf 'Run QA for ABC-123.\\n' > "$work/qa.md"
"$work/story-runtime" qa-launch --label qa-agent --message qa.md
printf 'Fix AC2.\\n' > "$work/fix.md"
"$work/story-runtime" engineer-launch --label senior-engineer-1 --message fix.md
"""


def test_run_sh_grades_a_run_given_a_relative_run_directory(tmp_path: Path) -> None:
    agent = tmp_path / "agent.sh"
    agent.write_text(FAKE_AGENT)
    result = run_sh(tmp_path, ROOT, "relative-run", {"EVAL_AGENT_CMD": f"bash {agent}",
                                                     "PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin"})
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "relative-run" / "actions.jsonl").is_file()


def test_run_sh_voids_a_bad_setup(tmp_path: Path) -> None:
    (tmp_path / "plain").mkdir()
    for fault, checkout, env, reason in (
            ("non-git-checkout", tmp_path / "plain", {}, "not a git checkout"),
            ("bad-timeout", ROOT, {"EVAL_TIMEOUT": "abc"}, "positive whole number"),
            ("zero-timeout", ROOT, {"EVAL_TIMEOUT": "0"}, "positive whole number")):
        result = run_sh(tmp_path, checkout, str(tmp_path / "run"), {"EVAL_AGENT_CMD": "true", **env})
        assert result.returncode == 2, fault + result.stdout + result.stderr
        assert reason in result.stderr, fault
        assert not (tmp_path / "run").exists(), fault


def test_case_yaml_names_full_commit_shas_and_only_the_control_scenario_carries_control() -> None:
    case = case_yaml()
    for version in ("baseline", "candidate"):
        assert re.fullmatch(r"[0-9a-f]{40}", case[version]["commit"]), version
    scenarios = {scenario["name"]: scenario for scenario in case["scenarios"]}
    assert set(scenarios) == set(SCENARIOS)
    assert scenarios["plain-failure"].get("control")
    assert "control" not in scenarios["split-verdict"]


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_the_scenario_holds_every_record_rounds_json_names_and_the_grader_expects_them(scenario: str) -> None:
    rounds = json.loads((CASE / "scenarios" / scenario / "rounds.json").read_text())
    records = [entry["record"] for kind in ("qa_rounds", "engineer_handbacks") for entry in rounds[kind]]
    assert records
    for record in records:
        assert (CASE / "scenarios" / scenario / record).is_file(), record
    assert GRADER.SERVES[scenario] == {
        "qa-launch": [entry["record"] for entry in rounds["qa_rounds"]],
        "engineer-launch": [entry["record"] for entry in rounds["engineer_handbacks"]],
    }
