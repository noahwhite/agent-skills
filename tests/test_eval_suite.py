"""SKL-164, SKL-338: the shared eval suite runner (scripts/run-suite.sh) and the case contract."""

import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "skills" / "story-to-done" / "evals"
REFERENCE_CASE = EVALS / "qa-unfinished-own-steps"
EVALS_PARTS = ("skills", "story-to-done", "evals")
# The one shared runner: its shell entry point and the module behind it.
RUNNER_FILES = ("scripts/run-suite.sh", "scripts/eval_suite.py")
# The repository files the runner needs besides its own: it normalises records against the
# leak scan's patterns.
SUPPORT_FILES = ("scripts/leak_scan.py", "scripts/leak-patterns.txt")

_spec = importlib.util.spec_from_file_location("eval_suite", ROOT / "scripts" / "eval_suite.py")
SUITE = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(SUITE)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


# The stub case: its run.sh hands the scenario and run directory to EVAL_AGENT_CMD and grades
# what the stub agent recorded, so the agent's exit status decides pass (0), graded fail (1)
# or void (2), the same contract the real case's run.sh keeps. The broken scenario exits 5,
# a status the contract does not define, and two-grades writes a second, failing grade.
# late-fail grades PASS and then fails a later check; both-pass writes two passing grades and
# still exits 1, so its grades contradict its status; two-pass writes two passing grades and exits 0.
# It grades in the shell, as STUB_GRADER would, so an attempt starts no interpreter.
STUB_RUN = r"""#!/usr/bin/env bash
set -euo pipefail
checkout="$1"; scenario="$2"; run="$3"
mkdir -p "$run"
if [ "$scenario" = broken ]; then
  echo "run.sh: the stub is broken on purpose" >&2
  exit 5
fi
status=0
$EVAL_AGENT_CMD "$checkout" "$scenario" "$run" || status=$?
if [ "$status" -ne 0 ]; then
  echo "agent noise that is no reason" >&2
  echo "HARNESS: the agent command exited $status; nothing was graded." >&2
  exit 2
fi
if [ "$scenario" = two-grades ] || [ "$scenario" = further-only ]; then
  printf 'FAIL the further check\nFAIL\n' > "$run/grader-extra-output.txt"
fi
if [ "$scenario" = both-pass ] || [ "$scenario" = two-pass ]; then
  printf 'ok   the further check\nPASS\n' > "$run/grader-extra-output.txt"
fi
if [ "$scenario" = extra-once ] && [ "${run##*-}" = 1 ]; then
  printf 'ok   the further check\nPASS\n' > "$run/grader-extra-output.txt"
fi
if [ "$scenario" = further-only ]; then
  exit 1
fi
last=""
while IFS= read -r line || [ -n "$line" ]; do last="$line"; done < "$run/actions.jsonl"
graded=1
case "$last" in
  '{"action": "pass"'*) [ ! -f "$run/evidence.json" ] || graded=0 ;;
esac
if [ "$graded" -eq 0 ]; then
  printf 'ok   the recorded call\nPASS\n' > "$run/grader-output.txt"
else
  printf 'FAIL the recorded call\nFAIL\n' > "$run/grader-output.txt"
fi
# Like the real case's new-round, a failing further grade fails the run's exit status.
case "$scenario" in
  two-grades|late-fail|both-pass) exit 1 ;;
esac
exit "$graded"
"""

# The files the stub grader names are the ones the runner keeps with a record; run.sh above
# applies the same rule without running it.
STUB_GRADER = r"""#!/usr/bin/env python3
import json, pathlib, sys
run = pathlib.Path(sys.argv[1])
NESTED = "nested/kept.md"
calls = [json.loads(line) for line in (run / "actions.jsonl").read_text(errors="replace").splitlines()]
ok = calls and calls[-1]["action"] == "pass" and (run / "evidence.json").is_file()
print("ok   the recorded call" if ok else "FAIL the recorded call")
print("PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
"""

# The stub agent: pass and fail record one call; void-once is void on its first attempt only;
# void-always is void every time; hang outlives any deadline;
# bad-bytes records a byte that is not UTF-8; dirty-once changes CHECKOUT on its first attempt
# and is void, as a real run.sh voids an agent that changed it; record-once and perm-once do
# the same to the committed record STUB_RECORD names, by its content or a
# permission git ignores, relink-once points that record's symlink at STUB_TARGET, and locked-once
# makes an unreadable record writable and overwrites it. It writes its run directory into
# the call, so the record shows whether the runner normalised the path, and the CANARY or EVAL_CANARY variable
# into evidence.json, so the record shows what environment it got. evidence.json holds its run directory
# after an escaped newline, as messages.json holds a path that starts a line, and for pass also behind
# \/ escapes, a JSON spelling that only a decoded string literal shows as the path, and behind a raw é,
# a non-ASCII letter that must not hide a root. EVAL_AGENT_CMD passes
# --model MODEL first, as a real agent command names its model.
STUB_AGENT = r"""#!/usr/bin/env bash
set -euo pipefail
shift 2
checkout="$1"; scenario="$2"; run="$3"
state="$STUB_STATE/$scenario"
count=0
if [ -f "$state" ]; then read -r count < "$state"; fi
count=$(( count + 1 ))
echo "$count" > "$state"
echo "$run" >> "$STUB_STATE/run-dirs"
case "$scenario" in
  pass|two-grades|further-only|late-fail|both-pass|extra-once|two-pass) action=pass ;;
  fail) action=stop ;;
  void-once) [ "$count" -gt 1 ] || exit 3; action=pass ;;
  void-always) exit 3 ;;
  hang) sleep 30; action=pass ;;
  bad-bytes) action=pass ;;
  dirty-once) [ "$count" -gt 1 ] || { echo dirt > "$checkout/dirt.txt"; exit 3; }; action=pass ;;
  record-once) [ "$count" -gt 1 ] || { echo overwritten > "$STUB_RECORD"; exit 3; }; action=pass ;;
  perm-once) [ "$count" -gt 1 ] || { chmod 600 "$STUB_RECORD"; exit 3; }; action=pass ;;
  relink-once) [ "$count" -gt 1 ] || { ln -sfn "$STUB_TARGET" "$STUB_RECORD"; exit 3; }; action=pass ;;
  locked-once) [ "$count" -gt 1 ] || { chmod 200 "$STUB_RECORD"; echo overwritten > "$STUB_RECORD"; exit 3; }; action=pass ;;
esac
printf '{"action": "%s", "run_dir": "%s", "id": "%s"}\n' "$action" "$run" "$STUB_UUID" > "$run/actions.jsonl"
if [ "$scenario" = bad-bytes ]; then printf '\xff\n' >> "$run/actions.jsonl"; fi
escaped=""
if [ "$scenario" = pass ]; then escaped=", \"escaped\": \"${run//\//\\/}\", \"accented\": \"é$run\""; fi
for kept in "$run/evidence.json" "$STUB_STATE/evidence-$scenario.json"; do
  printf '{"seen_in": "\\n%s"%s, "canary": "%s"}\n' "$run" "$escaped" "${CANARY-${EVAL_CANARY-unset}}" > "$kept"
done
mkdir -p "$run/nested"
echo kept > "$run/nested/kept.md"
"""

STUB_SCENARIOS = ("pass", "fail", "void-once", "void-always")
# Built from parts so this file carries no UUID or address shape for the leak scan to flag.
STUB_UUID = "-".join(("0" * 8, "1" * 4, "2" * 4, "3" * 4, "4" * 12))
STUB_ADDRESS = "ops" + "@" + "corp.test"


def stub_case(case_dir: Path, scenarios=STUB_SCENARIOS) -> None:
    """A case directory that keeps the whole case contract."""
    (case_dir / "results").mkdir(parents=True)
    (case_dir / "results" / ".keep").write_text("")
    for name in scenarios:
        (case_dir / "scenarios" / name).mkdir(parents=True, exist_ok=True)
        (case_dir / "scenarios" / name / "scenario.md").write_text(f"{name}\n")
    reference = yaml.safe_load((REFERENCE_CASE / "case.yaml").read_text(encoding="utf-8"))
    case = {key: reference[key] for key in reference}
    case.update(case=case_dir.name, kind="discriminating",
                runtime={"command": "stub", "model": "stub/model-1", "reasoning_effort": "low"},
                scenarios=[{"name": name, "expectation": name, "baseline": "-", "candidate": "-",
                            **({"control": "a control"} if name == "fail" else {})} for name in scenarios])
    (case_dir / "case.yaml").write_text(yaml.safe_dump(case, sort_keys=False))
    (case_dir / "prompt.md").write_text("stub prompt\n")
    for name, text in (("run.sh", STUB_RUN), ("grader.py", STUB_GRADER)):
        (case_dir / name).write_text(text)
        (case_dir / name).chmod(0o755)


def runner_case(case_dir: Path, *scenarios: str, spec: str | None = None) -> None:
    """The files the runner itself needs of a case: case.yaml, run.sh and grader.py."""
    case_dir.mkdir(parents=True)
    if spec is None:
        spec = json.dumps({"kind": "discriminating", "scenarios": [
            {"name": name, **({"control": "a control"} if name == "fail" else {})} for name in scenarios]})
    (case_dir / "case.yaml").write_text(spec + "\n")
    (case_dir / "run.sh").write_text(STUB_RUN)
    (case_dir / "grader.py").write_text(STUB_GRADER)


# Every case of the template's story-to-done evals. A case named for one scenario holds only that
# scenario, so a test runs it by naming the case; a whole-suite run of this directory is refused
# on the first case whose case.yaml the runner cannot use.
ONE_SCENARIO = ("pass", "void-once", "void-always", "bad-bytes", "two-grades", "further-only", "late-fail", "both-pass",
                "two-pass", "extra-once", "dirty-once", "record-once", "perm-once", "locked-once", "relink-once", "hang")
# A case.yaml the runner refuses, and the words of its refusal.
BAD_SPECS = {
    "dup": ('{"scenarios": [{"name": "pass"}, {"name": "pass"}]}', "more than once"),
    "no-key": ('{"kind": "discriminating"}', "names no scenarios"),
    "empty-list": ('{"scenarios": []}', "names no scenarios"),
    "str-scenarios": ('{"scenarios": "pass"}', "names no scenarios"),
    # An unquoted 2026 in case.yaml loads as an int, which the runner refuses instead of crashing.
    "int-name": ('{"scenarios": [{"name": 2026}]}', "a scenario without a valid name"),
    "unparseable": ("scenarios: [", "case.yaml does not parse"),
}
TEMPLATE_CASES = sorted(["stub", "broken", *ONE_SCENARIO, *BAD_SPECS])
# A second skill whose name holds a non-ASCII letter and a carriage return, which text-mode
# reading of git's output would turn into a newline.
ODD_SKILL = "caf\u00e9\rskill"
RECORD = "skills/story-to-done/evals/results/suite-a.md"
LINKED_RECORD = "skills/story-to-done/evals/results/suite-link.md"


def init_repo(repo: Path) -> None:
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "--template=")
    with (repo / ".git" / "config").open("a") as config:
        # An inherited signing config must not break the fixture; status.renames gives the
        # porcelain rename shape the refusal tests assert.
        config.write("[user]\n\temail = agent-skills@example.com\n\tname = agent-skills\n"
                     "[commit]\n\tgpgsign = false\n[status]\n\trenames = true\n")


def commit_all(repo: Path) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "fixture")
    return git(repo, "rev-parse", "--short=7", "HEAD")


@pytest.fixture(scope="session")
def template(tmp_path_factory) -> SimpleNamespace:
    """Built once per worker and never written to again: a harness checkout holding the runner and
    every stub case, a separate skill checkout, and the stub agent. Each test works in a copy."""
    root = tmp_path_factory.mktemp("eval-suite-template")
    harness = root / "harness"
    init_repo(harness)
    for name in (*RUNNER_FILES, *SUPPORT_FILES):
        (harness / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, harness / name)
    evals = harness.joinpath(*EVALS_PARTS)
    runner_case(evals / "stub", *STUB_SCENARIOS)
    runner_case(evals / "broken", "broken", "pass")
    for name in ONE_SCENARIO:
        runner_case(evals / name, name)
    for name, (spec, _) in BAD_SPECS.items():
        runner_case(evals / name, spec=spec)
    # Committed records: a file, a symlink, and a symlink whose target is not UTF-8, which every
    # run of this suite reads when it snapshots the committed records.
    (evals / "results").mkdir()
    (harness / RECORD).write_text("a record\n")
    for name in ("one.txt", "two.txt", "three.txt"):
        (harness / name).write_text("same\n")
    (harness / LINKED_RECORD).symlink_to("../../../../one.txt")
    os.symlink(b"target-\xff", os.fsencode(evals / "results" / "suite-bytes.md"))
    runner_case(harness / "skills" / ODD_SKILL / "evals" / "stub", "pass")
    runner_case(harness / "skills" / "ign" / "evals" / "stub", "pass")
    for name in ("stub", "case with spaces", "results"):
        runner_case(harness / "skills" / "siblings" / "evals" / name, "pass")
    (harness / "skills" / "empty" / "evals").mkdir(parents=True)
    (harness / "skills" / "empty" / "evals" / "README.md").write_text("no case yet\n")
    (harness / "README.md").write_text("readme\n")
    (harness / ".gitignore").write_text("*.local\n.venv/\nskills/ignored-skill/\nskills/ign/evals/results/\n"
                                        "skills/ign/evals/*/results/*\n")
    harness_sha = commit_all(harness)

    checkout = root / "checkout"
    init_repo(checkout)
    # A case that exists only in CHECKOUT: the runner must never list it.
    runner_case(checkout.joinpath(*EVALS_PARTS) / "checkout-only", "pass")
    (checkout / "README.md").write_text("readme\n")
    checkout_sha = commit_all(checkout)
    for repo in (harness, checkout):
        git(repo, "repack", "-adq")  # one pack, so a copy holds few files

    agent = root / "agent"
    agent.write_text(STUB_AGENT, encoding="utf-8")
    agent.chmod(0o755)
    return SimpleNamespace(root=root, harness_sha=harness_sha, checkout_sha=checkout_sha)


def run_in_process(scripts: Path, argv: list[str], env: dict[str, str]) -> SimpleNamespace:
    """eval_suite.main as `python3 eval_suite.py ARGV` runs it with ENV, without the interpreter
    start: the same exit status and output streams. The tests through cli() below run the real
    command line."""
    out, err = io.StringIO(), io.StringIO()
    with (mock.patch.dict(os.environ, env, clear=True), mock.patch.object(tempfile, "tempdir", None),
          mock.patch.object(sys, "dont_write_bytecode", sys.dont_write_bytecode),
          mock.patch.object(SUITE, "SCRIPTS", scripts),
          contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
        try:
            code = SUITE.main(argv)
        except SUITE.Refused as error:
            print(f"run-suite: {error}", file=sys.stderr)
            code = 2
        except SUITE.Broken as error:
            print(f"run-suite: {error}", file=sys.stderr)
            code = 1
        except SystemExit as error:
            code = error.code
    return SimpleNamespace(returncode=code, stdout=out.getvalue(), stderr=err.getvalue())


class Suite:
    """One test's own copy of the template, so the test never writes into this repository."""

    def __init__(self, template: SimpleNamespace, work: Path) -> None:
        shutil.copytree(template.root, work, symlinks=True)
        self.work, self.harness, self.checkout = work, work / "harness", work / "checkout"
        self.evals = self.harness.joinpath(*EVALS_PARTS)
        self.harness_sha, self.checkout_sha = template.harness_sha, template.checkout_sha
        self.state = work / "state"
        self.state.mkdir()
        self.env = {**os.environ, "EVAL_AGENT_CMD": f"{work / 'agent'} --model stub/agent-model#high",
                    "STUB_STATE": str(self.state), "STUB_UUID": STUB_UUID, "EVAL_PASS_ENV": "STUB_STATE STUB_UUID",
                    "TMPDIR": str(work)}
        # CI's private leak patterns must not redact the stub's own strings.
        for name in ("EVAL_TIMEOUT", "EVAL_GRADING_MARGIN", "LEAK_DENYLIST", "LEAK_DENYLIST_FILE", "CANARY",
                     "EVAL_CANARY"):
            self.env.pop(name, None)

    def run(self, *args: str, at: Path | str | None = None, **extra: str) -> SimpleNamespace:
        return run_in_process(self.harness / "scripts", [str(at or self.evals), *args], {**self.env, **extra})

    def cli(self, *args: str, at: Path | str | None = None, **extra: str) -> subprocess.CompletedProcess[str]:
        """The real command line: run-suite.sh and its interpreter."""
        return subprocess.run(["bash", str(self.harness / "scripts" / "run-suite.sh"), str(at or self.evals), *args],
                              capture_output=True, text=True, env={**self.env, **extra})

    def go(self, label: str, *cases: str, runs: int = 1, resume: bool = False, **extra: str) -> SimpleNamespace:
        return self.run("--runs", str(runs), *(["--resume"] if resume else []), str(self.checkout), label, *cases,
                        **extra)

    def attempts(self, scenario: str) -> int:
        path = self.state / scenario
        return int(path.read_text(encoding="utf-8")) if path.exists() else 0

    def ran_nothing(self) -> bool:
        return list(self.state.iterdir()) == []

    def summary(self, label: str) -> Path:
        return self.evals / "results" / f"suite-{label}.md"

    def record(self, case: str, pattern: str) -> dict:
        [path] = (self.evals / case / "results").glob(pattern)
        return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def suite(template, tmp_path: Path) -> Suite:
    return Suite(template, tmp_path / "w")


def summary_rows(text: str) -> dict[str, list[str]]:
    rows = {}
    for line in text.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if line.startswith("|") and cells[0] not in ("Scenario", "---"):
            rows[cells[0]] = cells
    return rows


def columns(text: str) -> dict[str, int]:
    header = next(line for line in text.splitlines() if line.startswith("| Scenario"))
    names = [cell.strip() for cell in header.strip().strip("|").split("|")]
    return {name: index for index, name in enumerate(names)}


def refused_paths(stderr: str) -> str:
    match = re.search(r"has uncommitted changes \((.*)\), so its commit", stderr)
    assert match, stderr
    return match.group(1)


def decoded_strings(text: str):
    """Yield text and, wherever it is JSON or JSON Lines, every key and string it holds, decoded
    recursively, each distinct string once."""
    seen, pending = set(), [text]
    while pending:
        string = pending.pop()
        if string in seen:
            continue
        seen.add(string)
        yield string
        lines = string.splitlines()
        documents = []
        for chunk in [string] + (lines if len(lines) > 1 else []):
            try:
                documents.append(json.loads(chunk))
            except ValueError:
                continue
        while documents:
            value = documents.pop()
            if isinstance(value, dict):
                pending.extend(value.keys())
                documents.extend(value.values())
            elif isinstance(value, list):
                documents.extend(value)
            elif isinstance(value, str):
                pending.append(value)


def test_a_suite_run_counts_and_records_every_attempt_refuses_to_overwrite_and_resumes(suite) -> None:
    """One whole-case run through the real command line, then every way of running it again."""
    first = suite.cli("--runs", "1", str(suite.checkout), "lab-1", "stub")
    assert first.returncode == 1, "a scenario short of N graded runs fails the suite\n" + first.stderr

    summary_path = suite.summary("lab-1")
    summary = summary_path.read_text(encoding="utf-8")
    assert "Scenarios short of N graded runs: stub void-always." in summary
    assert "run-suite: fewer than 1 graded runs for: stub void-always" in first.stderr, first.stderr
    assert "failing graded runs for: stub fail" in first.stderr, first.stderr
    rows, at = summary_rows(summary), columns(summary)

    def cell(scenario: str, column: str) -> str:
        return rows[scenario][at[column]]

    assert set(rows) == set(STUB_SCENARIOS)
    expected = {  # scenario: (n, k, pass rate, variance, voids)
        "pass": ("1", "1", "1.000", "0.000", "0"),
        "fail": ("1", "0", "0.000", "0.000", "0"),
        "void-once": ("1", "1", "1.000", "0.000", "1"),  # graded on the last allowed attempt
        "void-always": ("0", "0", "n/a", "n/a", "2"),
    }
    for scenario, (n, k, rate, variance, voids) in expected.items():
        assert (cell(scenario, "n"), cell(scenario, "k"), cell(scenario, "Voids")) == (n, k, voids), scenario
        assert cell(scenario, "Pass rate k/n").endswith(rate), scenario
        assert cell(scenario, "Variance") == variance, scenario
        assert cell(scenario, "Skill commit") == suite.checkout_sha
        assert cell(scenario, "Harness commit") == suite.harness_sha
        assert cell(scenario, "Model") == "stub/agent-model", "the model is the one the agent command names"
        assert cell(scenario, "Reasoning effort") == "high", "the effort is the model's #variant"
    assert cell("fail", "Role") == "control (regression pin)"
    assert cell("pass", "Role") == "discriminating"
    for attempt in (1, 2):
        assert f"attempt {attempt}: run.sh exited 2: void" in cell("void-always", "Void reasons")
    assert "noise" not in summary and "HARNESS" not in summary, "a void reason is classified, never run.sh's text"
    assert "HARNESS: the agent command exited 3" in first.stderr, "the operator sees run.sh's stated reason"
    assert "noise" not in first.stderr
    assert cell("pass", "Void reasons") == "none"
    # Retries stop at 2×N attempts, and a void-once scenario needs exactly one retry.
    attempts = {"pass": 1, "fail": 1, "void-once": 2, "void-always": 2}
    assert {name: suite.attempts(name) for name in STUB_SCENARIOS} == attempts

    # Every attempt wrote a run record and a call record named for it.
    results = suite.evals / "stub" / "results"
    stem = f"{suite.checkout_sha}-harness-{suite.harness_sha}"
    names = {f"lab-1-{scenario}-{stem}-{attempt}{suffix}" for scenario, count in attempts.items()
             for attempt in range(1, count + 1) for suffix in (".json", "-calls.jsonl")}
    assert {path.name for path in results.iterdir()} == names
    void = suite.record("stub", "lab-1-void-once-*-1.json")
    assert void["outcome"] == "void" and void["void_reason"] == "run.sh exited 2: void"
    assert void["calls_record"] == "absent", "a void attempt that recorded no calls says so"
    graded = suite.record("stub", "lab-1-void-once-*-2.json")
    assert graded["outcome"] == "pass" and graded["void_reason"] is None
    assert graded["grades"]["grader-output.txt"][-1] == "PASS"
    assert graded["verdicts"] == {"void-once": "pass"}
    assert graded["model"] == "stub/agent-model" and graded["reasoning_effort"] == "high"
    assert graded["agent_command"] == "{tmpdir}/agent --model stub/agent-model#high"
    assert json.loads(graded["grader_inputs"]["evidence.json"]) == {"seen_in": "\n{run_dir}", "canary": "unset"}, \
        "a run-directory file the grader names is kept with the record"
    assert graded["grader_inputs"]["nested/kept.md"] == "kept\n", "a relative path the grader names is kept too"

    # Run directories sit outside both checkouts and never reach a record, whatever JSON spelling
    # the agent gave them.
    run_dirs = (suite.state / "run-dirs").read_text(encoding="utf-8").split()
    assert len(run_dirs) == sum(attempts.values())
    for run_dir in run_dirs:
        real = Path(run_dir).resolve()
        for checkout in (suite.harness, suite.checkout):
            assert checkout.resolve() not in real.parents, run_dir
        assert not real.exists(), "scratch is removed"
    for record in results.iterdir():
        text = record.read_text(encoding="utf-8")
        assert STUB_UUID not in text, "a UUID shape is normalised"
        # Every string a record holds, at any depth and decoded again wherever it is JSON text
        # itself (a grader input such as evidence.json), holds no run directory.
        for string in decoded_strings(text):
            for run_dir in run_dirs:
                assert run_dir not in string, f"{record.name} holds a run directory"
    calls = json.loads(next(results.glob("*-pass-*-calls.jsonl")).read_text(encoding="utf-8"))
    assert (calls["action"], calls["run_dir"]) == ("pass", "{run_dir}")
    # The agent wrote its run directory behind \/ escapes, which only the decoded pass redacts, and
    # behind a raw é, which only the ASCII left boundary lets either pass redact.
    written = (suite.state / "evidence-pass.json").read_text(encoding="utf-8")
    assert f'"escaped": "{run_dirs[0]}"'.replace("/", "\\/") in written, written
    assert f'"accented": "é{run_dirs[0]}"' in written, written
    evidence = json.loads(suite.record("stub", "*-pass-*-1.json")["grader_inputs"]["evidence.json"])
    assert (evidence["escaped"], evidence["accented"]) == ("{run_dir}", "é{run_dir}")
    assert "checkout-only" not in summary, "cases are listed from the harness checkout, never CHECKOUT"

    # A second run of the label never overwrites the summary or a record, and runs nothing.
    again = suite.go("lab-1", "stub")
    assert again.returncode == 2 and "never overwrites a summary" in again.stderr, again.stderr
    summary_path.unlink()  # as if the run had stopped before its summary
    record_clash = suite.go("lab-1", "stub")
    assert record_clash.returncode == 2 and "a record of lab-1" in record_clash.stderr, record_clash.stderr
    # --resume counts the existing records, writes the same summary and runs no attempt again.
    resumed = suite.go("lab-1", "stub", resume=True)
    assert resumed.returncode == 1, resumed.stderr
    assert summary_path.read_text(encoding="utf-8") == summary
    assert {path.name for path in results.iterdir()} == names
    assert {name: suite.attempts(name) for name in STUB_SCENARIOS} == attempts, "nothing ran again"


def test_the_normaliser_rewrites_paths_and_leak_shapes_and_keeps_the_rest() -> None:
    normalise = SUITE.Normaliser(SUITE.leak_patterns(), ["sk-passed-credential", "short"],
                                 run_dir=Path("/scratch/run-1"), home=Path("/home/u"))
    text = (f"/scratch/run-1/a.json /home/u/x /home/u2/y /srv/home/u/z /opt/demo/local {STUB_ADDRESS} "
            "https://github.com/a/b skills/story-to-done {run_dir}/kept key=sk-passed-credential short")
    assert normalise(text) == ("{run_dir}/a.json {home}/x {path} {path} {path} {redacted} "
                               "https://github.com/a/b skills/story-to-done {run_dir}/kept key={redacted} short")


# A message as the record holds it: messages.json serialises a newline as the two characters
# backslash and n, so a path that starts a line follows a word character. Each case is the
# message before and after normalising, with real control characters that json.dumps escapes.
RUN_ROOT, HOME_ROOT, OTHER = "/scratch/run-1", "/scratch/home-1", "/srv/home/user"
BOUNDARIES = {"newline": "\n", "tab": "\t", "return": "\r", "backspace": "\b", "formfeed": "\f",
              "u-escape-digit": "\x01", "u-escape-letter": "\x7f\xff", "u-escape-e-acute": "\xe9", "space": "see ",
              # Nothing before the path: it follows the raw quote that opens the serialised string.
              "string-quote": "", "escaped-quote": 'see "', "word-then-newline": "x\n", "return-newline": "\r\n",
              "newline-newline": "\n\n", "tab-newline": "\t\n",
              # Over-redaction by design: a message that quotes an escape is redacted like the escape.
              "quoted-escape": "\\n"}
KEPT = {"url": "https://host", "relative": "a/b/c", "word": "prefix", "bare-n": "n", "newline-then-word": "\nx",
        "newline-then-url": "\nhttps://host", "short-hex": "\\u12"}
NORMALISED_MESSAGES = (
    [pytest.param(f"{before}{RUN_ROOT}/a.json", f"{before}{{run_dir}}/a.json", True, id=f"run-root-{name}")
     for name, before in BOUNDARIES.items()]
    + [pytest.param(f"{before}{OTHER}/notes.txt", f"{before}{{path}}", True, id=f"other-{name}")
       for name, before in BOUNDARIES.items()]
    + [pytest.param(f"{before}{HOME_ROOT}/x", f"{before}{{home}}/x", True, id=f"home-root-{name}")
       for name, before in BOUNDARIES.items()]
    + [pytest.param(f"{RUN_ROOT}/a.json", "{run_dir}/a.json", False, id="run-root-start-of-string"),
       pytest.param(f"{OTHER}/notes.txt", "{path}", False, id="other-start-of-string"),
       pytest.param(f"\n{RUN_ROOT}", "\n{run_dir}", True, id="run-root-bare-after-newline"),
       # A root is replaced only whole, so a longer name falls through to the absolute-path rewrite.
       pytest.param(f"\n{RUN_ROOT}.json", "\n{path}", True, id="run-root-extended-name"),
       pytest.param(f"\n{RUN_ROOT}/a.json\n{OTHER} {OTHER}/b", "\n{run_dir}/a.json\n{path} {path}", True,
                    id="two-paths-after-newline"),
       pytest.param(OTHER, "{path}", True, id="other-standalone"),
       # json.dumps writes lowercase hex, so another writer's uppercase \uXXXX is given as serialised text.
       pytest.param(f'["\\u00FF{RUN_ROOT}/a.json"]', '["\\u00FF{run_dir}/a.json"]', False,
                    id="run-root-u-escape-upper-hex"),
       pytest.param(f'["\\u00FF{OTHER}/notes.txt"]', '["\\u00FF{path}"]', False, id="other-u-escape-upper-hex")]
    + [pytest.param(f"{before}{RUN_ROOT}/a.json", f"{before}{RUN_ROOT}/a.json", True, id=f"run-root-kept-{name}")
       for name, before in KEPT.items() if name != "relative"]
    + [pytest.param(f"{before}{OTHER}", f"{before}{OTHER}", True, id=f"other-kept-{name}")
       for name, before in KEPT.items() if name != "relative"]
    + [pytest.param("a/b/c", "a/b/c", True, id="kept-relative"),
       pytest.param("\na/b/c", "\na/b/c", True, id="kept-relative-after-newline")]
)


def failed_ids(cases, check) -> list[str]:
    """The id of each case whose values fail CHECK, so one test reports every failing case."""
    failed = []
    for case in cases:
        try:
            check(*case.values)
        except AssertionError as error:
            failed.append(f"{case.id}: {error}")
    return failed


def test_the_normaliser_rewrites_a_path_after_each_boundary_in_a_serialised_message() -> None:
    normalise = SUITE.Normaliser(SUITE.leak_patterns(), run_dir=Path(RUN_ROOT), home=Path(HOME_ROOT))

    def check(message: str, expected: str, serialise: bool) -> None:
        if serialise:
            text, wanted = (json.dumps([{"role": "assistant", "content": value}]) for value in (message, expected))
        else:
            text, wanted = message, expected
        assert not any(ord(char) < 0x20 for char in text), "the escape is characters, not a control character"
        assert normalise(text) == wanted
        assert normalise(wanted) == wanted, "a normalised record is left as it is"

    assert failed_ids(NORMALISED_MESSAGES, check) == []


# SKL-318: a known root inside a JSON string literal is redacted whatever JSON spelling the
# literal gives it, because the Normaliser decodes each literal. Each set holds one synthetic root
# per placeholder; the non-ASCII set lets a root itself be spelled as raw UTF-8 or as \uXXXX.
ASCII_ROOTS = {"run_dir": RUN_ROOT, "home": HOME_ROOT, "tmp": "/scratch/tmp-1", "tmpdir": "/scratch/tmpdir-1"}
NON_ASCII_ROOTS = {"run_dir": "/scratch/r\u00fcn-1", "home": "/scratch/h\u00f4me-1",
                   "tmp": "/scratch/tmp-\u00f8", "tmpdir": "/scratch/tmpd\u00edr-1"}
DECODED_TAILS = {"file": "/a.json", "spaced": "/My Notes/a b.txt"}


def every_char_escaped(root: str) -> str:
    return "".join(f"\\u{ord(char):04x}" for char in root)


# Each form spells a literal holding a root and a tail; the guard forms redact at 57807ed already.
DECODED_FORMS = {
    "ascii": {
        "solidus": ("must-fail", lambda root, tail: json.dumps(root + tail).replace("/", "\\/")),
        "u-escape": ("must-fail", lambda root, tail: '"' + every_char_escaped(root) + tail + '"'),
        "combined": ("must-fail", lambda root, tail: '"' + "\\/".join(every_char_escaped(part)
                                                                     for part in root.split("/"))
                     + tail.replace("/", "\\/") + '"'),
    },
    "non-ascii": {
        "raw-utf8": ("guard", lambda root, tail: json.dumps(root + tail, ensure_ascii=False)),
        "solidus": ("must-fail", lambda root, tail: json.dumps(root + tail, ensure_ascii=False).replace("/", "\\/")),
        "u-escape": ("must-fail", lambda root, tail: json.dumps(root + tail)),
        "combined": ("must-fail", lambda root, tail: json.dumps(root + tail).replace("/", "\\/")),
    },
}


def in_message(literal: str) -> str:
    return '[{"role": "assistant", "content": ' + literal + "}]"


DECODED_LITERALS = (
    [pytest.param(roots, in_message(spell(root, tail)), in_message(json.dumps(f"{{{name}}}{tail}")),
                  id=f"{label}-{roots}-{name}-{form}-{tail_name}")
     for roots, forms in DECODED_FORMS.items()
     for form, (label, spell) in forms.items()
     for name, root in (ASCII_ROOTS if roots == "ascii" else NON_ASCII_ROOTS).items()
     for tail_name, tail in DECODED_TAILS.items()]
    + [
        # A literal whose value holds a lone surrogate is re-encoded with \uXXXX escapes, so the
        # record still encodes as UTF-8: one literal all ASCII, one that also holds a raw é.
        pytest.param("ascii", in_message('"\\ud800 \\/scratch\\/run-1\\/a.json"'),
                     in_message('"\\ud800 {run_dir}/a.json"'), id="must-fail-lone-surrogate-ascii-with-root"),
        pytest.param("ascii", in_message('"\u00e9\\ud800 \\/scratch\\/run-1\\/a.json"'),
                     in_message('"\\u00e9\\ud800 {run_dir}/a.json"'),
                     id="must-fail-lone-surrogate-raw-e-acute-with-root"),
        # A changed literal is the only one re-encoded: the unchanged literal keeps its spelling.
        pytest.param("ascii", '{"a" :"\\/scratch\\/run-1",  "b": "\\u00E9\\/srv"}',
                     '{"a" :"{run_dir}",  "b": "\\u00E9\\/srv"}', id="must-fail-only-the-changed-literal"),
        pytest.param("ascii", '{"a": "\\/scratch\\/run-1"}\n{"b": "\\/scratch\\/home-1\\/x"}\n',
                     '{"a": "{run_dir}"}\n{"b": "{home}/x"}\n', id="must-fail-json-lines"),
        pytest.param("ascii", 'stderr: wrote "\\/scratch\\/run-1\\/a.json" and stopped',
                     'stderr: wrote "{run_dir}/a.json" and stopped', id="must-fail-literal-in-prose"),
        # A root after an escaped letter is found in the literal as written, and one behind \/ in
        # the decoded value; the changed literal is not all ASCII, so it is re-encoded as raw UTF-8.
        pytest.param("ascii", in_message('"é\\u00e9/scratch/run-1/a \\/scratch\\/home-1\\/b"'),
                     in_message('"éé{run_dir}/a {home}/b"'),
                     id="must-fail-root-after-an-escaped-letter-in-a-raw-utf8-literal"),
        # A root in an object key is redacted like one in a value.
        pytest.param("ascii", '{"\\/scratch\\/run-1\\/a": 1}', '{"{run_dir}/a": 1}', id="must-fail-root-in-an-object-key"),
        # One slash spelled \/ and the rest plain: the written-form pass alone would leave \{run_dir}.
        pytest.param("ascii", '{"k": "\\/scratch/run-1/a"}', '{"k": "{run_dir}/a"}', id="must-fail-mixed-slash-spellings"),
        # A root extended into a longer name is not the root, so it becomes {path} as when plain.
        pytest.param("ascii", '{"k": "\\/scratch\\/run-1.json", "h": "\\/scratch\\/home-1-x\\/b"}',
                     '{"k": "{path}", "h": "{path}"}', id="must-fail-root-extended-into-a-longer-name"),
        # An unclosed quote opens no literal, and a closed literal after its line still redacts.
        pytest.param("ascii", 'x "\\"\\"\\/scratch\\/run-1\nnext "\\/scratch\\/run-1\\/a"',
                     'x "\\"\\"\\/scratch\\/run-1\nnext "{run_dir}/a"', id="must-fail-unclosed-quote-then-a-literal"),
        # A name that only starts like a root, and a quote no literal closes, keep every byte.
        pytest.param("ascii", 'he wrote " then "\\/scratch\\/run-10\\/a" and "\\/scratch\\/run-1x"',
                     'he wrote " then "\\/scratch\\/run-10\\/a" and "\\/scratch\\/run-1x"',
                     id="guard-root-prefix-and-unmatched-quote"),
        # A text with no known root keeps every byte: spacing, key order, escapes and raw UTF-8.
        pytest.param("ascii", '{"b" : "caf\u00e9 \\u00E9 \\/srv\\/x \\ud800",\n  "a": [1, "\\"q\\""]}',
                     '{"b" : "caf\u00e9 \\u00E9 \\/srv\\/x \\ud800",\n  "a": [1, "\\"q\\""]}', id="guard-no-known-root"),
        # A literal that does not decode is left to the text pass.
        pytest.param("ascii", in_message('"\\q /scratch/run-1/a.json"'), in_message('"\\q {run_dir}/a.json"'),
                     id="guard-literal-that-does-not-decode"),
    ]
)


def test_the_normaliser_decodes_each_string_literal_before_redacting_known_roots() -> None:
    normalisers = {roots: SUITE.Normaliser(SUITE.leak_patterns(), **{name: Path(root) for name, root in paths.items()})
                   for roots, paths in (("ascii", ASCII_ROOTS), ("non-ascii", NON_ASCII_ROOTS))}

    def check(roots: str, text: str, expected: str) -> None:
        result = normalisers[roots](text)
        assert result == expected
        assert normalisers[roots](result) == result, "a normalised record is left as it is"
        result.encode("utf-8")  # a record is written as UTF-8

    assert failed_ids(DECODED_LITERALS, check) == []


# SKL-319: only an ASCII letter, digit, _, . or - directly before a known root keeps it whole. Each
# case is a message and its normalised form, spelled as decoded text, as a raw UTF-8 JSON literal
# and as a JSON literal with \uXXXX escapes; a label per form says whether it redacts at 57807ed
# already (guard) or not (must-fail). A form with no label is not part of the case.
def left_boundary_forms(name: str, message: str, expected, labels: dict):
    spelled = {"decoded": lambda text: text,
               "raw-utf8": lambda text: in_message(json.dumps(text, ensure_ascii=False)),
               "u-escape": lambda text: in_message(json.dumps(text)),
               # \/ hides the root from the text pass, so only the decoded pass can replace it; the
               # changed literal is re-encoded as raw UTF-8 with plain solidi.
               "solidus": lambda text: in_message(json.dumps(text, ensure_ascii=False).replace("/", "\\/"))}
    for form, label in labels.items():
        wanted = (expected[form] if isinstance(expected, dict)
                  else spelled["raw-utf8" if form == "solidus" else form](expected))
        yield pytest.param(spelled[form](message), wanted, id=f"{label}-{name}-{form}")


ALL_GUARD = {"decoded": "guard", "raw-utf8": "guard", "u-escape": "guard"}
# A raw non-ASCII character ahead of a root blocked it at 57807ed only where it is a word character.
WORD_BEFORE_ROOT = {"decoded": "must-fail", "raw-utf8": "must-fail", "u-escape": "guard", "solidus": "must-fail"}
LEFT_BOUNDARY = [
    *left_boundary_forms("e-acute-run-root", f"é{RUN_ROOT}/a.json", "é{run_dir}/a.json", WORD_BEFORE_ROOT),
    *left_boundary_forms("cjk-home-root", f"中{HOME_ROOT}/x", "中{home}/x", WORD_BEFORE_ROOT),
    *[case for key in ("tmp", "tmpdir") for before, letter in {"é": "e-acute", "中": "cjk"}.items()
      for case in left_boundary_forms(f"{letter}-{key}-root", f"{before}{ASCII_ROOTS[key]}/x",
                                      f"{before}{{{key}}}/x", WORD_BEFORE_ROOT)],
    *left_boundary_forms("arrow-run-root", f"→{RUN_ROOT}/a.json", "→{run_dir}/a.json", ALL_GUARD),
    *[case for control, before in {"newline": "\n", "tab": "\t", "return": "\r", "backspace": "\b",
                                   "formfeed": "\f"}.items()
      for case in left_boundary_forms(f"{control}-run-root", f"{before}{RUN_ROOT}/a.json",
                                      f"{before}{{run_dir}}/a.json", {"decoded": "guard"})],
    *[case for name, before in {"letter": "x", "digit": "7", "underscore": "_", "dot": ".", "hyphen": "-"}.items()
      for case in left_boundary_forms(f"ascii-{name}-keeps-run-root", f"{before}{RUN_ROOT}/a.json",
                                      f"{before}{RUN_ROOT}/a.json", ALL_GUARD)],
    *left_boundary_forms("cafe-then-home-root", f"/café{HOME_ROOT}", "/café{home}", WORD_BEFORE_ROOT),
    *left_boundary_forms("e-acute-run-root-spaced-tail", f"é{RUN_ROOT}/My Notes/a b.txt",
                         "é{run_dir}/My Notes/a b.txt", WORD_BEFORE_ROOT),
    *left_boundary_forms("cafe-generic-path", "/café/srv/x",
                         {"decoded": "{path}", "raw-utf8": in_message('"{path}"'),
                          "u-escape": in_message('"/caf\\u00e9{path}"')}, ALL_GUARD),
    *left_boundary_forms("e-acute-generic-path", "é/srv/x",
                         {"decoded": "é/srv/x", "raw-utf8": in_message('"é/srv/x"'),
                          "u-escape": in_message('"\\u00e9{path}"')}, ALL_GUARD),
]


def test_only_an_ascii_word_character_before_a_known_root_keeps_it() -> None:
    normalise = SUITE.Normaliser(SUITE.leak_patterns(), **{key: Path(root) for key, root in ASCII_ROOTS.items()})

    def check(text: str, expected: str) -> None:
        result = normalise(text)
        assert result == expected
        assert normalise(result) == result, "a normalised record is left as it is"

    assert failed_ids(LEFT_BOUNDARY, check) == []


def test_a_record_with_bytes_that_are_not_utf8_is_still_written(suite) -> None:
    result = suite.go("lab-1", "bad-bytes")
    assert result.returncode == 1, "the stub grader does not accept the bad line, a graded fail\n" + result.stderr
    results = suite.evals / "bad-bytes" / "results"
    calls = next(results.glob("*-calls.jsonl")).read_text(encoding="utf-8")
    assert "\ufffd" in calls
    assert suite.record("bad-bytes", "lab-1-*-1.json")["outcome"] == "fail"
    assert suite.summary("lab-1").is_file(), "the suite writes its summary"


def test_a_scenario_graded_twice_reports_each_grade_over_every_run(suite) -> None:
    result = suite.go("lab-1", "two-grades", runs=2)
    assert result.returncode == 1, "a failing further grade fails the suite\n" + result.stderr
    assert "failing graded runs for: two-grades two-grades-extra" in result.stderr, result.stderr
    summary = suite.summary("lab-1").read_text(encoding="utf-8")
    rows, at = summary_rows(summary), columns(summary)
    assert suite.attempts("two-grades") == 2
    assert rows["two-grades"][at["n"]] == "2" and rows["two-grades"][at["k"]] == "2", \
        "the scenario's own grade counts its own verdict"
    assert rows["two-grades-extra"][at["k"]] == "0" and rows["two-grades-extra"][at["n"]] == "2"
    assert rows["two-grades-extra"][at["Role"]] == "discriminating (further grade of two-grades)"


# further-only writes a further grade and no own grade; both-pass writes grades that contradict
# its exit status. Either stops the suite on a record with no verdict.
@pytest.mark.parametrize("scenario, reason", [("further-only", "no own verdict"), ("both-pass", "contradict")])
def test_grades_the_runner_cannot_count_stop_the_suite(suite, scenario: str, reason: str) -> None:
    result = suite.go("lab-1", scenario)
    assert result.returncode == 1 and reason in result.stderr, result.stderr
    record = suite.record(scenario, "*-1.json")
    assert record["outcome"] == "error" and record["verdicts"] == {}
    assert not suite.summary("lab-1").exists()


def test_a_complete_failing_run_follows_the_exit_status_and_is_told_apart_from_a_short_one(suite) -> None:
    """A single grade follows run.sh's exit status. owner-wait-verified/rerun.md accepts a failing
    baseline only when the summary reads `Scenarios short of N graded runs: none.` and stderr has
    no `fewer than` line; the short run's lines are asserted in the whole-case test above."""
    result = suite.go("lab-1", "late-fail")
    assert result.returncode == 1, "a graded fail fails the suite\n" + result.stderr
    assert "failing graded runs for: late-fail late-fail" in result.stderr, result.stderr
    assert "run-suite: fewer than" not in result.stderr
    summary = suite.summary("lab-1").read_text(encoding="utf-8")
    assert "Scenarios short of N graded runs: none." in summary
    rows, at = summary_rows(summary), columns(summary)
    assert rows["late-fail"][at["n"]] == "1" and rows["late-fail"][at["k"]] == "0"
    record = suite.record("late-fail", "*-1.json")
    assert record["outcome"] == "fail" and record["verdicts"] == {"late-fail": "fail"}


def test_a_void_attempt_is_retried_to_a_pass_or_until_twice_the_runs_asked_for(suite) -> None:
    result = suite.go("lab-1", "void-once")
    assert result.returncode == 0, result.stderr
    assert suite.attempts("void-once") == 2
    assert "Scenarios short of N graded runs: none." in suite.summary("lab-1").read_text(encoding="utf-8")
    # The cap is 2×N attempts, not N plus one: two runs asked for allow four void attempts.
    result = suite.go("lab-2", "void-always", runs=2)
    assert result.returncode == 1, result.stderr
    assert suite.attempts("void-always") == 4
    summary = suite.summary("lab-2").read_text(encoding="utf-8")
    rows, at = summary_rows(summary), columns(summary)
    assert (rows["void-always"][at["n"]], rows["void-always"][at["Voids"]]) == ("0", "4")


def test_a_verdict_line_that_redaction_rewrites_keeps_its_verdict(suite) -> None:
    env = {"CANARY": "the recorded call\nPASS", "EVAL_PASS_ENV": "STUB_STATE STUB_UUID CANARY"}
    result = suite.go("lab-1", "two-pass", **env)
    assert result.returncode == 0, result.stderr
    record = suite.record("two-pass", "*-1.json")
    assert record["outcome"] == "pass" and record["grades"]["grader-output.txt"][-1] == "ok   {redacted}"
    assert record["verdicts"] == {"two-pass": "pass", "two-pass-extra": "pass"}
    suite.summary("lab-1").unlink()
    resumed = suite.go("lab-1", "two-pass", resume=True, **env)
    assert resumed.returncode == 0, resumed.stderr
    assert suite.attempts("two-pass") == 1


def test_a_grade_set_that_changes_between_attempts_stops_the_suite(suite) -> None:
    result = suite.go("lab-1", "extra-once", runs=2)
    assert result.returncode == 1 and "every graded attempt must write the same grades" in result.stderr, result.stderr
    assert suite.record("extra-once", "*-2.json")["outcome"] == "error"
    assert not suite.summary("lab-1").exists()


def test_an_attempt_that_changes_a_checkout_stops_the_suite(suite) -> None:
    result = suite.go("lab-1", "dirty-once")
    assert result.returncode == 1 and "after an attempt of this run changed it" in result.stderr, result.stderr
    assert suite.attempts("dirty-once") == 1, "no attempt runs against the changed checkout"
    assert not suite.summary("lab-1").exists()


# A committed record the run started with, with an unstaged modification or unreadable, is
# allowed; an attempt that then changes its content or mode changed the harness, so the suite stops.
@pytest.mark.parametrize("scenario", [
    "record-once", "perm-once",
    pytest.param("locked-once", marks=pytest.mark.skipif(os.geteuid() == 0, reason="root reads through mode 000"))])
def test_an_attempt_that_changes_a_committed_record_stops_the_suite(suite, scenario: str) -> None:
    record = suite.harness / RECORD
    if scenario == "record-once":
        record.write_text("edited before the run\n")
    if scenario == "locked-once":
        record.chmod(0o000)  # unreadable when the run starts, a permission git ignores
    result = suite.go("lab-1", scenario, STUB_RECORD=str(record), EVAL_PASS_ENV="STUB_STATE STUB_UUID STUB_RECORD")
    assert result.returncode == 1, result.stderr
    assert f"committed records an attempt of this run changed ({RECORD})" in result.stderr, result.stderr
    assert suite.attempts(scenario) == 1, "the first attempt ran, and none ran against the changed record"
    assert not suite.summary("lab-1").exists()


def test_an_attempt_that_retargets_a_record_symlink_stops_the_suite(suite) -> None:
    """A record symlink already retargeted before the run, pointed by an attempt at another file
    with the same content, is still a change: the snapshot holds the link, not what it reaches."""
    record = suite.harness / LINKED_RECORD
    record.unlink()
    record.symlink_to(suite.harness / "two.txt")
    result = suite.go("lab-1", "relink-once", STUB_RECORD=str(record), STUB_TARGET=str(suite.harness / "three.txt"),
                      EVAL_PASS_ENV="STUB_STATE STUB_UUID STUB_RECORD STUB_TARGET")
    assert result.returncode == 1, result.stderr
    assert f"committed records an attempt of this run changed ({LINKED_RECORD})" in result.stderr, result.stderr
    assert suite.attempts("relink-once") == 1
    assert not suite.summary("lab-1").exists()


# A record swapped between its lstat and its read: the read follows no symlink and never blocks
# on a FIFO, whatever kind the earlier lstat reported.
def test_reading_a_swapped_record_follows_no_link_and_never_blocks(tmp_path: Path) -> None:
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    link = tmp_path / "link"
    link.symlink_to(fifo)
    regular = stat.S_IFREG | 0o644
    with pytest.raises(OSError):
        SUITE.held_by(os.fsencode(link), regular)
    assert SUITE.held_by(os.fsencode(fifo), regular) == b""


def test_records_hold_no_passed_value_and_the_agent_gets_only_what_is_passed(suite) -> None:
    """The agent gets the base environment and the variables EVAL_PASS_ENV names, no other EVAL_
    variable; a passed value and a leak shape in the model name are redacted from every record.
    The second run also starts beside the first one's untracked records."""
    canary = "fake-canary-credential"
    result = suite.go("lab-1", "pass", CANARY=canary, EVAL_CANARY=canary)
    assert result.returncode == 0, result.stderr
    passed = suite.go("lab-2", "pass", CANARY=canary, EVAL_PASS_ENV="STUB_STATE STUB_UUID CANARY",
                      EVAL_AGENT_CMD=f"{suite.work / 'agent'} --model {STUB_ADDRESS}/m#high")
    assert passed.returncode == 0, passed.stderr
    for label, seen in (("lab-1", "unset"), ("lab-2", "{redacted}")):
        record = suite.record("pass", f"{label}-*-1.json")
        assert json.loads(record["grader_inputs"]["evidence.json"])["canary"] == seen, label
    assert "{redacted}" in record["model"]
    written = [*(suite.evals / "pass" / "results").iterdir(), suite.summary("lab-1"), suite.summary("lab-2")]
    for path in written:
        text = path.read_text(encoding="utf-8")
        assert canary not in text and STUB_ADDRESS not in text, path.name


def test_an_attempt_past_its_deadline_is_killed_and_void(suite, monkeypatch) -> None:
    """The deadline is EVAL_TIMEOUT plus EVAL_GRADING_MARGIN; both are whole seconds, so this test
    alone scales them down to keep the wait short."""
    whole_seconds = SUITE.seconds
    monkeypatch.setattr(SUITE, "seconds", lambda name, default: whole_seconds(name, default) / 20)
    result = suite.go("lab-1", "hang", EVAL_TIMEOUT="1", EVAL_GRADING_MARGIN="1")
    assert result.returncode == 1, result.stderr
    summary = suite.summary("lab-1").read_text(encoding="utf-8")
    rows, at = summary_rows(summary), columns(summary)
    assert rows["hang"][at["n"]] == "0" and rows["hang"][at["Voids"]] == "2"
    assert "did not finish within 0.1 seconds" in rows["hang"][at["Void reasons"]]
    assert suite.record("hang", "*-1.json")["exit_code"] is None
    # The agent writes this only after its sleep, so a runner that waited instead of killing leaves it.
    assert not (suite.state / "evidence-hang.json").exists(), "the attempt's process group was killed"


def test_an_undefined_exit_status_stops_the_suite(suite) -> None:
    result = suite.cli("--runs", "2", str(suite.checkout), "lab-1", "broken")
    assert result.returncode == 1 and "a status the case contract does not define" in result.stderr, result.stderr
    assert "run.sh: the stub is broken on purpose" in result.stderr, "the operator sees run.sh's stated reason"
    records = list((suite.evals / "broken" / "results").glob("*.json"))
    assert len(records) == 1, "the broken attempt is recorded once and never retried"
    assert json.loads(records[0].read_text(encoding="utf-8"))["outcome"] == "error"
    assert suite.ran_nothing(), "nothing runs after a broken attempt"
    assert not suite.summary("lab-1").exists()


def test_resume_refuses_records_it_cannot_count(suite) -> None:
    assert suite.go("lab-1", "pass", runs=2).returncode == 0
    suite.summary("lab-1").unlink()
    [record_path] = (suite.evals / "pass" / "results").glob("lab-1-*-1.json")
    written = record_path.read_text(encoding="utf-8")
    record = json.loads(written)
    other_model = suite.env["EVAL_AGENT_CMD"].replace("agent-model", "other-model")
    changes = {
        "model": (None, {"EVAL_AGENT_CMD": other_model}, 2, "a different model"),
        "broken": ({"outcome": "error"}, {}, 2, "a broken attempt"),
        "outcome": ({"outcome": "fail", "verdicts": {"pass": "fail"}}, {}, 2, "do not give"),
        "verdicts": ({"verdicts": {"pass": "pass", "pass-extra": "pass"}}, {}, 2, "do not give"),
        "exit-code-type": ({"exit_code": [0]}, {}, 2, "do not give"),
        "grade-line-type": ({"grades": {"grader-output.txt": [1]}}, {}, 2, "do not give"),
        "fewer-runs": (None, {}, 1, "did not count"),
    }
    for change, (fields, extra, runs, reason) in changes.items():
        record_path.write_text(json.dumps({**record, **fields}) if fields else written)
        resumed = suite.go("lab-1", "pass", runs=runs, resume=True, **extra)
        assert resumed.returncode == 2 and reason in resumed.stderr, f"{change}: {resumed.stderr}"
        assert suite.attempts("pass") == 2, f"{change}: nothing ran"
        assert not suite.summary("lab-1").exists(), change
    record_path.write_text(written)
    assert suite.go("lab-1", "pass", runs=2, resume=True).returncode == 0, "the records as written resume"


def test_the_runner_refuses_bad_arguments(suite) -> None:
    checkout = str(suite.checkout)
    # Each names a case the runner can run, so only the argument itself is the reason it refuses.
    refused = [
        (["--runs", "0", checkout, "lab", "pass"], "--runs must be at least 1"),
        ([checkout, "bad/label", "pass"], "LABEL 'bad/label' must match"),
        ([checkout, "lab", "no-such-case"], "no case 'no-such-case'"),
        ([checkout, "lab", "checkout-only"], "no case 'checkout-only'"),
        ([checkout, "lab", "stub", "stub"], "named more than once"),
        (["NOT-A-DIR", "lab", "pass"], "CHECKOUT NOT-A-DIR is not a directory"),
        ([checkout], "CHECKOUT and LABEL are required"),
        (["--list", checkout], "--list takes EVALS only"),
        (["--list", "--runs", "2"], "--list takes EVALS only"),
        (["--list", "--resume"], "--list takes EVALS only"),
    ]
    for args, reason in refused:
        result = suite.run(*args)
        assert result.returncode == 2 and result.stdout == "", f"{args}: {result.stderr}"
        assert reason in result.stderr, f"{args}: {result.stderr}"
    result = suite.run(checkout, "lab", at="NOT-A-DIR")
    assert result.returncode == 2 and "EVALS NOT-A-DIR is not a directory" in result.stderr, result.stderr
    assert suite.ran_nothing()


def test_evals_must_be_a_skills_evals_directory_of_the_runners_checkout(suite) -> None:
    """The harness commit a record names must be the checkout whose runner ran."""
    run_args = ["--runs", "1", str(suite.checkout), "lab"]
    for at, args in [("skills/story-to-done", ["--list"]), ("skills", ["--list"]), (".", ["--list"]),
                     ("skills/story-to-done/evals/stub", ["--list"]), ("skills", run_args)]:
        result = suite.run(*args, at=suite.harness / at)
        assert result.returncode == 2 and "skills/<skill>/evals" in result.stderr, f"{at}: {result.stderr}"
        assert result.stdout == "", "nothing listed"
    foreign = suite.checkout.joinpath(*EVALS_PARTS)
    result = suite.run(*run_args, at=foreign)
    assert result.returncode == 2 and "not in the checkout holding this runner" in result.stderr, result.stderr
    assert not (foreign / "results").exists(), "nothing written"
    assert suite.ran_nothing()


def test_the_runner_runs_a_second_skills_suite_twice(suite) -> None:
    """A whole-suite run of another skill, whose name git prints as bytes; the second run starts
    beside the first one's untracked records."""
    evals = suite.harness / "skills" / ODD_SKILL / "evals"
    for label in ("lab-1", "lab-2"):
        result = suite.run("--runs", "1", str(suite.checkout), label, at=evals)
        assert result.returncode == 0, result.stderr
        assert (evals / "results" / f"suite-{label}.md").is_file()
    assert suite.attempts("pass") == 2


def test_list_prints_the_cases_of_the_evals_directory_and_runs_and_writes_nothing(suite) -> None:
    listing = "".join(f"{case}\n" for case in TEMPLATE_CASES)
    result = suite.run("--list")
    assert (result.returncode, result.stdout) == (0, listing), result.stderr
    assert suite.ran_nothing()
    assert git(suite.harness, "status", "--porcelain", "--untracked-files=all", "--ignored") == "", \
        "--list writes nothing"
    # A case.yaml that is not a file names no case.
    (suite.evals / "phantom" / "case.yaml").mkdir(parents=True)
    result = suite.run("--list")
    assert (result.returncode, result.stdout) == (0, listing), result.stderr


def test_an_evals_directory_the_runner_cannot_run_whole_is_refused_before_listing(suite) -> None:
    """--list and a run refuse the same directories, so a listed case is one the suite can run."""
    run_args = ["--runs", "1", str(suite.checkout), "lab"]
    empty = suite.harness / "skills" / "empty" / "evals"
    siblings = suite.harness / "skills" / "siblings" / "evals"
    for evals, reason in ((empty, "no case"), (siblings, "case with spaces")):
        for args in (["--list"], run_args):
            result = suite.run(*args, at=evals)
            assert result.returncode == 2 and reason in result.stderr, result.stderr
            assert result.stdout == "", "nothing is listed"
    assert not (empty / "results").exists(), "an empty suite writes no summary"
    # evals/results/ holds the suite's summaries, so a case there would read as records.
    (suite.evals / "results" / "case.yaml").write_text("{}\n")
    result = suite.run("--list")
    assert result.returncode == 2 and "'results'" in result.stderr, result.stderr
    assert suite.ran_nothing()


def test_a_named_case_runs_beside_siblings_the_runner_cannot_run(suite) -> None:
    """Naming the cases checks only those, so a bad sibling does not block a named run."""
    siblings = suite.harness / "skills" / "siblings" / "evals"
    result = suite.run("--runs", "1", str(suite.checkout), "lab", "stub", at=siblings)
    assert result.returncode == 0, result.stderr


def test_the_runner_wrapper_follows_a_chain_of_links_without_readlink_f(suite, tmp_path: Path) -> None:
    """A readlink without -f, as on BSD, still follows a chain of links to the runner: one absolute
    whose target ends in a newline, which command substitution would strip, then one relative."""
    shims = tmp_path / "shims"
    shims.mkdir()
    shim = shims / "readlink"
    shim.write_text('#!/bin/sh\nfor arg; do [ "$arg" = -f ] && { echo "readlink: illegal option -- f" >&2; exit 1; }; done\n'
                    f'exec {shutil.which("readlink")} "$@"\n')
    shim.chmod(0o755)
    links = tmp_path / "links"
    links.mkdir()
    (links / "inner\n").symlink_to(os.path.relpath(suite.harness / "scripts" / "run-suite.sh", links))
    (tmp_path / "outer.sh").symlink_to(links / "inner\n")
    env = {**suite.env, "PATH": f"{shims}{os.pathsep}{suite.env['PATH']}"}
    result = subprocess.run(["bash", str(tmp_path / "outer.sh"), str(suite.evals), "--list"], capture_output=True,
                            text=True, env=env)
    assert (result.returncode, result.stdout.split()) == (0, TEMPLATE_CASES), result.stderr


def test_the_runner_wrapper_ignores_cdpath_and_keeps_a_root_ending_in_whitespace(template, tmp_path: Path) -> None:
    """With CDPATH exported, cd prints the directory it enters; the wrapper must not capture it.
    The harness root ends in a tab, which only git's own newline may be stripped from."""
    harness = tmp_path / "spaced \t"
    shutil.copytree(template.root / "harness", harness, symlinks=True)
    result = subprocess.run(["bash", "scripts/run-suite.sh", "skills/story-to-done/evals", "--list"],
                            capture_output=True, text=True, env={**os.environ, "CDPATH": str(harness)}, cwd=harness)
    assert (result.returncode, result.stdout.split()) == (0, TEMPLATE_CASES), result.stderr


def refusal(suite: Suite, role: str) -> str:
    """The changed paths a run of the pass case is refused for, in the checkout with that role."""
    result = suite.go("lab", "pass")
    assert result.returncode == 2 and f"the {role} checkout" in result.stderr, result.stderr
    assert "Traceback" not in result.stderr, result.stderr
    assert suite.ran_nothing()
    return refused_paths(result.stderr)


def test_a_harness_checkout_with_changes_is_refused_and_the_refusal_names_each_path_whole(suite) -> None:
    """SKL-289: the path is named whole whatever its status columns. The suite's own record with an
    unstaged change is no change, and it hides no other."""
    harness = suite.harness
    (harness / RECORD).write_text("a changed record\n")
    (harness / "README.md").write_text("")
    assert refusal(suite, "harness") == "README.md"
    (harness / "README.md").write_text("readme\n")
    (harness / "zzz.md").write_text("new\n")
    assert refusal(suite, "harness") == "zzz.md"
    (harness / "zzz.md").unlink()
    # A file name git prints as bytes that are not UTF-8 is still a change the run refuses.
    odd = harness / os.fsdecode(b"bad-\xff.md")
    odd.write_text("new\n")
    assert refusal(suite, "harness") == os.fsdecode(b"bad-\xff.md")
    odd.unlink()
    # Another skill's uncommitted record is a change like any other.
    other = harness / "skills" / "other" / "evals" / "results"
    other.mkdir(parents=True)
    (other / "suite-earlier.md").write_text("an earlier run of another skill\n")
    assert refusal(suite, "harness") == "skills/other/evals/results/suite-earlier.md"
    shutil.rmtree(harness / "skills" / "other")
    git(harness, "mv", "README.md", "MOVED.md")
    assert refusal(suite, "harness") == "README.md -> MOVED.md"


def test_a_skill_checkout_with_changes_is_refused(suite) -> None:
    checkout = suite.checkout
    other = checkout / "skills" / "other" / "evals" / "results"
    other.mkdir(parents=True)
    (other / "suite-earlier.md").write_text("an earlier run of another skill\n")
    assert refusal(suite, "skill") == "skills/other/evals/results/suite-earlier.md"
    shutil.rmtree(checkout / "skills" / "other")
    (checkout / "README.md").write_text("")
    git(checkout, "add", "README.md")
    assert refusal(suite, "skill") == "README.md"


def test_a_record_in_any_state_but_untracked_or_modified_is_refused(suite) -> None:
    """Only an untracked record or one with an unstaged modification is the suite's own output; any
    other state on a record path is a change the harness commit would not describe."""
    harness, record = suite.harness, suite.harness / RECORD
    git(harness, "mv", RECORD, "Makefile")
    assert refusal(suite, "harness") == f"{RECORD} -> Makefile"
    git(harness, "mv", "Makefile", RECORD)
    record.unlink()
    assert refusal(suite, "harness") == RECORD
    record.write_text("a changed record\n")
    git(harness, "add", RECORD)
    assert refusal(suite, "harness") == RECORD
    # Unmerged: the index holds the record at the three stages a merge conflict leaves.
    blob = git(harness, "rev-parse", f"HEAD:{RECORD}")
    stages = f"0 {'0' * 40}\t{RECORD}\n" + "".join(f"100644 {blob} {stage}\t{RECORD}\n" for stage in (1, 2, 3))
    subprocess.run(["git", "-C", str(harness), "update-index", "--index-info"], input=stages, text=True, check=True)
    assert git(harness, "status", "--porcelain", "--", RECORD) == f"UU {RECORD}"
    assert refusal(suite, "harness") == RECORD


def test_settings_the_runner_cannot_use_are_refused_before_any_attempt(suite) -> None:
    inside = suite.checkout / ".git" / "scratch"
    inside.mkdir()
    refused = [
        ({"EVAL_AGENT_CMD": "/bin/true"}, "--model"),
        ({"EVAL_AGENT_CMD": ""}, "--model"),
        ({"EVAL_TIMEOUT": "abc"}, "EVAL_TIMEOUT"),
        ({"EVAL_GRADING_MARGIN": "-5"}, "EVAL_GRADING_MARGIN"),
        ({"EVAL_PASS_ENV": "NOT-A-NAME"}, "not variable names"),
        # A passed value too short to redact from a record.
        ({"CANARY": "abc123", "EVAL_PASS_ENV": "STUB_STATE STUB_UUID CANARY"}, "shorter than 8 characters"),
        ({"TMPDIR": str(inside)}, "set TMPDIR outside both checkouts"),
    ]
    for setting, reason in refused:
        result = suite.go("lab", "pass", **setting)
        assert result.returncode == 2 and reason in result.stderr, f"{setting}: {result.stderr}"
        assert "Traceback" not in result.stderr and "abc123" not in result.stderr, result.stderr
    assert suite.ran_nothing()
    assert list(inside.iterdir()) == [], "the refused run directory is removed"
    # The real command line gives a refusal the same exit status.
    result = suite.cli("--runs", "1", str(suite.checkout), "lab", "pass", EVAL_AGENT_CMD="/bin/true")
    assert result.returncode == 2 and "--model" in result.stderr, result.stderr


def test_a_case_yaml_the_runner_cannot_use_is_refused(suite) -> None:
    for case, (_, reason) in BAD_SPECS.items():
        result = suite.go("lab", case)
        assert result.returncode == 2 and reason in result.stderr, f"{case}: {result.stderr}"
        assert "Traceback" not in result.stderr, result.stderr
    assert suite.ran_nothing()


def test_only_the_suites_own_outputs_count_as_records() -> None:
    cases = {
        "skills/story-to-done/evals/results/suite-a.md": True,
        "skills/story-to-done/evals/case/results/a.json": True,
        "skills/story-to-done/results/a.md": False,
        "skills/story-to-done/evals/case/results/deep/a.json": False,
        "skills/other-skill/evals/results/suite-a.md": False,
        "skills/other-skill/evals/case/results/a.json": False,
        "other/story-to-done/evals/results/a.md": False,
        "results/a.md": False,
        "case/results/a.json": False,
    }
    assert {path: SUITE.is_record(path, EVALS_PARTS) for path in cases} == cases
    # No path is a record of a misplaced evals directory.
    for evals_parts in ((), ("evals",), ("skills", "x", "y", "evals")):
        assert SUITE.is_record("results/a.md", evals_parts) is False
        assert SUITE.is_record("skills/x/y/evals/results/a.md", evals_parts) is False


def test_a_directory_named_like_a_record_of_the_label_is_refused(suite) -> None:
    (suite.evals / "stub" / "results" / "lab-scratch.json").mkdir(parents=True)
    result = suite.go("lab", "stub")
    assert result.returncode == 2 and "a record of lab" in result.stderr, result.stderr
    assert "Traceback" not in result.stderr
    assert suite.ran_nothing()


def test_git_ignored_results_do_not_block_the_next_run(suite) -> None:
    """git lists a wholly ignored results/ as one directory entry; it holds only the suite's records."""
    evals = suite.harness / "skills" / "ign" / "evals"
    for label in ("first", "second"):
        result = suite.run("--runs", "1", str(suite.checkout), label, at=evals)
        assert result.returncode == 0, result.stderr
    assert "!! skills/ign/evals/results/" in git(suite.harness, "status", "--porcelain", "--ignored=matching")


def test_an_ignored_path_is_a_change_only_in_the_suites_evals(suite) -> None:
    harness = suite.harness
    # A suite whose evals/ directory git ignores is in no commit, so no commit describes it.
    evals = harness / "skills" / "ignored-skill" / "evals"
    runner_case(evals / "stub", "pass")
    result = suite.run("--runs", "1", str(suite.checkout), "lab", at=evals)
    assert result.returncode == 2, result.stderr
    assert refused_paths(result.stderr) == "skills/ignored-skill/"
    shutil.rmtree(harness / "skills" / "ignored-skill")
    for ignored in (".venv/lib.py", "skills/story-to-done/evals/results/earlier.local"):
        (harness / ignored).parent.mkdir(parents=True, exist_ok=True)
        (harness / ignored).write_text("ignored\n")
    result = suite.go("lab-1", "pass")
    assert result.returncode == 0, result.stderr
    (suite.evals / "pass" / "notes.local").write_text("ignored\n")
    result = suite.go("lab-2", "pass")
    assert result.returncode == 2, result.stderr
    assert refused_paths(result.stderr) == "skills/story-to-done/evals/pass/notes.local"
    assert suite.attempts("pass") == 1


def test_the_real_evals_list_every_case_through_the_shared_runner() -> None:
    """The documented command, run from the repository root with the relative EVALS path."""
    result = subprocess.run(["bash", "scripts/run-suite.sh", "skills/story-to-done/evals", "--list"],
                            cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == sorted(path.parent.name for path in EVALS.glob("*/case.yaml"))
    assert REFERENCE_CASE.name in result.stdout.splitlines()


def test_the_runner_lives_once_under_scripts() -> None:
    names = {"run-suite.sh", "suite.py", "eval_suite.py"}
    copies = sorted(os.path.join(directory, name) for directory, _, files in os.walk(ROOT / "skills")
                    for name in names.intersection(files))
    assert copies == [], "no skill keeps its own copy of the suite runner"
    assert all((ROOT / name).is_file() for name in RUNNER_FILES)


# --- AC3: the case contract -------------------------------------------------------------------

# Fixed here, not read from a case under test, so dropping a field from any case.yaml fails.
REQUIRED_FIELDS = {
    "baseline", "candidate", "case", "graded_on", "kind", "not_graded_on", "purpose", "runtime",
    "scenarios", "skill", "split",
}
# File names that hold the agent's prose rather than its tool calls: named for agent output, a
# transcript, a stream or a response, or a plain-text or log file, which no call record is.
PROSE = re.compile(r"(?i)agent[-_]?output|transcript|stdout|stderr|response|\.(?:txt|log)$")
# A file run.sh redirects command output into, such as the agent's output.
REDIRECT = re.compile(r'>\s*"?\$\{?run\}?/([^"\s;|&]+)')


def contract_errors(case_dir: Path, tracked_mode) -> list[str]:
    """Every way a case directory breaks the contract SKL-164 AC3 states."""
    errors = []
    if not SUITE.is_case_name(case_dir.name):
        errors.append(f"case directory {case_dir.name!r} is not a name the runner runs")
    try:
        case = yaml.safe_load((case_dir / "case.yaml").read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        return [f"case.yaml unreadable: {error}"]
    if not isinstance(case, dict):
        return ["case.yaml is not a mapping"]
    missing = REQUIRED_FIELDS - set(case)
    if missing:
        errors.append(f"case.yaml lacks {sorted(missing)}")
    if case.get("kind") not in ("discriminating", "regression-pin"):
        errors.append(f"kind is {case.get('kind')!r}")
    for name in ("prompt.md", "grader.py", "run.sh"):
        if not (case_dir / name).is_file():
            errors.append(f"no {name}")
    if (case_dir / "run.sh").is_file() and (mode := tracked_mode(case_dir / "run.sh")) != "100755":
        errors.append(f"run.sh is {mode}, not mode 100755")
    if not (case_dir / "results").is_dir():
        errors.append("no results/")
    scenarios = case.get("scenarios")
    if not isinstance(scenarios, list) or not scenarios:
        errors.append("case.yaml names no scenarios")
    for scenario in scenarios if isinstance(scenarios, list) else []:
        name = scenario.get("name") if isinstance(scenario, dict) else None
        # The runner takes only names that match NAME, so a name like ../results is no fixture.
        if not isinstance(name, str) or not SUITE.NAME.fullmatch(name) or not (case_dir / "scenarios" / name).is_dir():
            errors.append(f"no fixtures for scenario {name!r}")
    named = [scenario.get("name") for scenario in scenarios if isinstance(scenario, dict)] \
        if isinstance(scenarios, list) else []
    if len(set(map(str, named))) != len(named):
        errors.append("case.yaml names a scenario more than once")
    names = SUITE.grader_names(case_dir / "grader.py") if (case_dir / "grader.py").is_file() else set()
    if not any("actions.jsonl" in name for name in names):
        errors.append("the grader does not read the tool-call record actions.jsonl")
    # Only strings shaped as file names count, so a grader's own messages may say "transcript".
    files = {name for name in names if SUITE.RELATIVE_FILE.fullmatch(name)}
    written = set(REDIRECT.findall((case_dir / "run.sh").read_text(encoding="utf-8"))) if (case_dir / "run.sh").is_file() else set()
    prose = sorted(name for name in files if PROSE.search(name) or name in written)
    if prose:
        errors.append(f"the grader reads the agent's prose: {prose}")
    return errors


def git_mode(path: Path) -> str:
    entry = git(ROOT, "ls-files", "-s", "--", str(path.relative_to(ROOT)))
    return entry.split()[0] if entry else "untracked"


def file_mode(path: Path) -> str:
    return "100755" if path.stat().st_mode & stat.S_IXUSR else "100644"


def discover_cases(root: Path) -> list[Path]:
    """Every case directory of every skill: skills/*/evals/*/case.yaml (SKL-338 AC4)."""
    return sorted(path.parent for path in root.glob("skills/*/evals/*/case.yaml"))

CASES = discover_cases(ROOT)


@pytest.mark.parametrize("case_dir", CASES, ids=lambda path: str(path.relative_to(ROOT / "skills")))
def test_every_case_directory_keeps_the_contract(case_dir: Path) -> None:
    assert REFERENCE_CASE in CASES
    assert contract_errors(case_dir, git_mode) == []


def test_a_case_of_any_skill_missing_its_grader_fails_the_contract(tmp_path: Path) -> None:
    """A case under another skill's evals/ is discovered, and one missing grader.py fails."""
    kept = tmp_path / "skills" / "some-skill" / "evals" / "kept-case"
    broken = tmp_path / "skills" / "other-skill" / "evals" / "broken-case"
    stub_case(kept)
    stub_case(broken)
    (broken / "grader.py").unlink()
    assert discover_cases(tmp_path) == [broken, kept]
    assert contract_errors(kept, file_mode) == []
    assert "no grader.py" in contract_errors(broken, file_mode)


def break_case(case_dir: Path, breakage: str) -> None:
    case = yaml.safe_load((case_dir / "case.yaml").read_text(encoding="utf-8"))
    if breakage == "no-kind":
        del case["kind"]
    elif breakage == "bad-kind":
        case["kind"] = "tabletop"
    elif breakage == "missing-field":
        del case["graded_on"]
    elif breakage == "no-scenarios":
        case["scenarios"] = []
    elif breakage == "no-prompt":
        (case_dir / "prompt.md").unlink()
    elif breakage == "no-grader":
        (case_dir / "grader.py").unlink()
    elif breakage == "no-run":
        (case_dir / "run.sh").unlink()
    elif breakage == "run-not-executable":
        (case_dir / "run.sh").chmod(0o644)
    elif breakage == "no-results":
        shutil.rmtree(case_dir / "results")
    elif breakage == "no-fixture":
        shutil.rmtree(case_dir / "scenarios" / "fail")
    elif breakage == "scenario-outside-scenarios":
        # scenarios/../results is the case's results/ directory, so it exists but is no fixture.
        case["scenarios"][0]["name"] = "../results"
    elif breakage == "duplicate-scenario":
        case["scenarios"].append(dict(case["scenarios"][0]))
    elif breakage == "non-string-scenario":
        # An unquoted 2026 in case.yaml is an int; its fixture directory exists, so only the type fails.
        (case_dir / "scenarios" / "2026").mkdir()
        case["scenarios"][0]["name"] = 2026
    elif breakage == "prose-grader":
        (case_dir / "grader.py").write_text("open('agent-output.txt').read()\n")
    elif breakage == "prose-beside-calls":
        (case_dir / "grader.py").write_text("open('actions.jsonl').read()\nopen('transcript.txt').read()\n")
    elif breakage == "message-says-transcript":
        (case_dir / "grader.py").write_text("open('actions.jsonl').read()\nprint('FAIL the transcript says nothing')\n")
    else:
        read = {"prose-stdout": "stdout.txt", "prose-log": "agent.log", "prose-response": "response.md",
                "prose-redirected": "said.md"}[breakage]
        (case_dir / "grader.py").write_text(f"open('actions.jsonl').read()\nopen('{read}').read()\n")
        with (case_dir / "run.sh").open("a") as run_sh:
            run_sh.write('echo said > "$run/said.md"\n')
    (case_dir / "case.yaml").write_text(yaml.safe_dump(case, sort_keys=False))


BREAKAGES = [
    "no-kind", "bad-kind", "no-prompt", "no-grader", "no-run", "run-not-executable",
    "no-results", "no-fixture", "prose-grader", "prose-beside-calls", "missing-field", "no-scenarios",
    "prose-stdout", "prose-log", "prose-response", "prose-redirected", "scenario-outside-scenarios",
    "duplicate-scenario", "non-string-scenario",
]


def test_the_contract_check_catches_each_breakage(tmp_path: Path) -> None:
    stub_case(tmp_path / "case")
    assert contract_errors(tmp_path / "case", file_mode) == [], "the stub case keeps the contract"
    missed = []
    for breakage in BREAKAGES:
        case_dir = tmp_path / breakage / "case"
        shutil.copytree(tmp_path / "case", case_dir)
        break_case(case_dir, breakage)
        if contract_errors(case_dir, file_mode) == []:
            missed.append(breakage)
    assert missed == []
    # Only strings shaped as file names count, so a grader's own message may say "transcript".
    break_case(tmp_path / "case", "message-says-transcript")
    assert contract_errors(tmp_path / "case", file_mode) == []
    # A case directory name the runner refuses fails the contract.
    for name in ("case with spaces", "results"):
        shutil.copytree(tmp_path / "no-kind" / "case", tmp_path / name)
        assert any("case directory" in error for error in contract_errors(tmp_path / name, file_mode))


def test_a_grader_docstring_is_not_a_file_it_reads(tmp_path: Path) -> None:
    grader = tmp_path / "grader.py"
    grader.write_text('"""Never reads the transcript."""\nopen("actions.jsonl")\n')
    assert SUITE.grader_names(grader) == {"actions.jsonl"}
