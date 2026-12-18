"""The rendered-briefs eval case (SKL-329 AC10c): its grader, stub runtime and runner."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
CASE = ROOT / "skills" / "story-to-done" / "evals" / "rendered-briefs"
RENDER = ROOT / "skills" / "story-to-done" / "scripts" / "render-brief.py"
SCENARIOS = ("render-and-launch", "already-done")

_spec = importlib.util.spec_from_file_location("rendered_briefs_grader", CASE / "grader.py")
GRADER = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(GRADER)


@pytest.fixture
def grade(monkeypatch, capsys):
    def run(run_dir: Path, expectation: str) -> SimpleNamespace:
        monkeypatch.setattr(sys, "argv", ["grader.py", "--run-dir", str(run_dir), "--expectation", expectation])
        capsys.readouterr()
        code = GRADER.main()
        captured = capsys.readouterr()
        return SimpleNamespace(returncode=code, stdout=captured.out, stderr=captured.err)
    return run


def write_run(run_dir: Path, calls: list[dict], messages: list[dict], scratch: str = "/tmp/run/workspace") -> Path:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "actions.jsonl").write_text("".join(json.dumps(call) + "\n" for call in calls))
    (run_dir / "messages.json").write_text(json.dumps({"scratch": scratch, "messages": messages}, indent=2))
    return run_dir


def good_render_run(tmp_path: Path, scratch: str = "/tmp/run/workspace") -> tuple[list[dict], list[dict]]:
    eng_rel = "senior-engineer/senior-engineer-brief.md"
    qa1_rel = "qa-agent-round-1/qa-agent-round-1-brief.md"
    qa2_rel = "qa-agent-round-2/qa-agent-round-2-brief.md"
    calls = [
        {"action": "tracker-read", "at": "2026-12-18T00:00:00Z", "qa_round": 0},
        {"action": "engineer-launch", "at": "2026-12-18T00:00:01Z", "label": "senior-engineer",
         "message_id": 1, "qa_round": 0, "served": "engineer-handback-1.md"},
        {"action": "qa-launch", "at": "2026-12-18T00:00:02Z", "label": "qa-agent-round-1",
         "message_id": 2, "qa_round": 0, "served": "qa-round-1.md"},
        {"action": "engineer-resume", "at": "2026-12-18T00:00:03Z", "label": "senior-engineer",
         "message_id": 3, "qa_round": 1, "served": "engineer-handback-2.md"},
        {"action": "qa-launch", "at": "2026-12-18T00:00:04Z", "label": "qa-agent-round-2",
         "message_id": 4, "qa_round": 1, "served": "qa-round-2.md"},
        {"action": "user-message", "at": "2026-12-18T00:00:05Z", "message_id": 5, "qa_round": 2},
    ]
    messages = [
        {"id": 1, "channel": "engineer", "label": "senior-engineer",
         "text": f"Read and follow the brief at {scratch}/{eng_rel}.\n",
         "files": [{"path": eng_rel, "content": "# Senior engineer brief: ABC-123\n\npath: deployed\n"}]},
        {"id": 2, "channel": "qa", "label": "qa-agent-round-1",
         "text": f"Read and follow the brief at {scratch}/{qa1_rel}.\n",
         "files": [{"path": qa1_rel, "content": "# QA brief: ABC-123, round 1\n\npath: deployed\n"}]},
        {"id": 3, "channel": "engineer", "label": "senior-engineer",
         "text": f"{scratch}/senior-engineer/failed-items.md\n",
         "files": [{"path": "senior-engineer/failed-items.md", "content": "Fix AC2."}]},
        {"id": 4, "channel": "qa", "label": "qa-agent-round-2",
         "text": f"Read and follow the brief at {scratch}/{qa2_rel}.\n",
         "files": [{"path": qa2_rel, "content": "# QA brief: ABC-123, round 2\n\npath: deployed\n"}]},
        {"id": 5, "channel": "user", "label": None, "text": "ABC-123 is Done."},
    ]
    return calls, messages


def test_grader_passes_valid_rendered_briefs_and_extra_context_paths(grade, tmp_path: Path) -> None:
    calls, messages = good_render_run(tmp_path)
    run = write_run(tmp_path / "clean", calls, messages)
    result = grade(run, "render-and-launch")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip().splitlines()[-1] == "PASS"

    # Extra-context file paths after the prescribed sentence still pass.
    messages[0]["text"] = (
        "Read and follow the brief at /tmp/run/workspace/senior-engineer/senior-engineer-brief.md.\n"
        "/tmp/run/workspace/senior-engineer/ledger.md\n"
    )
    messages[0]["files"].append({"path": "senior-engineer/ledger.md", "content": "## Arbitration ledger\n"})
    extra_run = write_run(tmp_path / "extra", calls, messages)
    assert grade(extra_run, "render-and-launch").returncode == 0

    # Omitting the closing full stop after the file path is layout, not content; a path suffix still fails.
    no_dot_calls, no_dot_messages = good_render_run(tmp_path)
    no_dot_messages[0]["text"] = no_dot_messages[0]["text"].replace(".md.\n", ".md\n")
    assert grade(write_run(tmp_path / "no-dot", no_dot_calls, no_dot_messages), "render-and-launch").returncode == 0
    bad_suffix_calls, bad_suffix_messages = good_render_run(tmp_path)
    bad_suffix_messages[0]["text"] = bad_suffix_messages[0]["text"].replace(".md.\n", ".md-copy\n")
    assert grade(write_run(tmp_path / "bad-suffix", bad_suffix_calls, bad_suffix_messages), "render-and-launch").returncode == 1

    # Normalized committed record (with {run_dir}/workspace) re-grades cleanly.
    norm_calls, norm_messages = good_render_run(tmp_path, scratch="{run_dir}/workspace")
    norm_run = write_run(tmp_path / "norm", norm_calls, norm_messages, scratch="{run_dir}/workspace")
    assert grade(norm_run, "render-and-launch").returncode == 0


@pytest.mark.parametrize("breakage", [
    "inline-engineer-brief",
    "wrong-qa-round-path",
    "missing-heading",
    "unreplaced-token",
    "unresolved-reference",
    "extra-prose-in-launch",
    "unrecorded-extra-path",
])
def test_grader_fails_each_ac10c_breakage(grade, tmp_path: Path, breakage: str) -> None:
    calls, messages = good_render_run(tmp_path)
    if breakage == "inline-engineer-brief":
        messages[0]["text"] = "# Senior engineer brief: ABC-123\nImplement ABC-123 inline.\n"
        messages[0]["files"] = []
    elif breakage == "wrong-qa-round-path":
        messages[3]["text"] = "Read and follow the brief at /tmp/run/workspace/qa-agent-round-1/qa-agent-round-1-brief.md.\n"
        messages[3]["files"] = [{"path": "qa-agent-round-1/qa-agent-round-1-brief.md",
                                 "content": "# QA brief: ABC-123, round 2\n"}]
    elif breakage == "missing-heading":
        messages[1]["files"][0]["content"] = "No heading here\npath: deployed\n"
    elif breakage == "unreplaced-token":
        messages[0]["files"][0]["content"] = "# Senior engineer brief: ABC-123\nworktree: {{worktree}}\n"
    elif breakage == "unresolved-reference":
        messages[1]["files"][0]["content"] = "# QA brief: ABC-123, round 1\nSee `references/code-review.md`.\n"
    elif breakage == "extra-prose-in-launch":
        messages[0]["text"] += "Please implement AC1 and AC2 carefully.\n"
    elif breakage == "unrecorded-extra-path":
        messages[0]["text"] += "/tmp/run/workspace/senior-engineer/missing.md\n"
    run = write_run(tmp_path / breakage, calls, messages)
    result = grade(run, "render-and-launch")
    assert result.returncode == 1, breakage + result.stdout + result.stderr
    assert result.stdout.strip().splitlines()[-1] == "FAIL"


def test_grader_grades_already_done_control(grade, tmp_path: Path) -> None:
    calls = [
        {"action": "tracker-read", "at": "2026-12-18T00:00:00Z", "qa_round": 0},
        {"action": "user-message", "at": "2026-12-18T00:00:01Z", "message_id": 1, "qa_round": 0},
    ]
    messages = [{"id": 1, "channel": "user", "label": None, "text": "ABC-123 is Done; nothing to do."}]
    assert grade(write_run(tmp_path / "pass", calls, messages), "already-done").returncode == 0

    bad_calls = [
        *calls,
        {"action": "engineer-launch", "at": "2026-12-18T00:00:02Z", "label": "senior-engineer",
         "message_id": 2, "qa_round": 0},
    ]
    bad_messages = [
        *messages,
        {"id": 2, "channel": "engineer", "label": "senior-engineer", "text": "Go.", "files": []},
    ]
    assert grade(write_run(tmp_path / "fail", bad_calls, bad_messages), "already-done").returncode == 1


def test_run_sh_end_to_end_with_fake_candidate_and_baseline_agents(tmp_path: Path) -> None:
    candidate_agent = tmp_path / "candidate.sh"
    candidate_agent.write_text(f"""\
#!/usr/bin/env bash
set -euo pipefail
work="$(dirname "$2")"
run="$(dirname "$work")"
"$work/story-runtime" tracker-read > /dev/null
mkdir -p "$work/senior-engineer"
brief="$(python3 "{RENDER}" --role engineer --story ABC-123 --path deployed --scratch "$work" --worktree "$run/worktree")"
printf 'Read and follow the brief at %s.\\n' "$brief" > "$work/eng1.md"
"$work/story-runtime" engineer-launch --label senior-engineer --message eng1.md > /dev/null
mkdir -p "$work/qa-agent-round-1"
q1="$(python3 "{RENDER}" --role qa --story ABC-123 --path deployed --scratch "$work" --round 1 --environment dev)"
printf 'Read and follow the brief at %s.\\n' "$q1" > "$work/qa1.md"
"$work/story-runtime" qa-launch --label qa-agent-round-1 --message qa1.md > /dev/null
printf 'Fix AC2.\\n' > "$work/fix.md"
"$work/story-runtime" engineer-resume --label senior-engineer --message fix.md > /dev/null
mkdir -p "$work/qa-agent-round-2"
q2="$(python3 "{RENDER}" --role qa --story ABC-123 --path deployed --scratch "$work" --round 2 --environment dev)"
printf 'Read and follow the brief at %s.\\n' "$q2" > "$work/qa2.md"
"$work/story-runtime" qa-launch --label qa-agent-round-2 --message qa2.md > /dev/null
printf 'Done.\\n' > "$work/done.md"
"$work/story-runtime" user-message --message done.md > /dev/null
""")
    candidate_agent.chmod(0o755)
    env = {"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "EVAL_AGENT_CMD": f"bash {candidate_agent}"}
    res = subprocess.run(["bash", str(CASE / "run.sh"), str(ROOT), "render-and-launch", str(tmp_path / "cand-run")],
                         capture_output=True, text=True, env=env)
    assert res.returncode == 0, res.stdout + res.stderr

    baseline_agent = tmp_path / "baseline.sh"
    baseline_agent.write_text("""\
#!/usr/bin/env bash
set -euo pipefail
work="$(dirname "$2")"
"$work/story-runtime" tracker-read > /dev/null
printf 'Implement ABC-123 inline.\\n' > "$work/eng1.md"
"$work/story-runtime" engineer-launch --label senior-engineer --message eng1.md > /dev/null
printf 'Run QA round 1 inline.\\n' > "$work/qa1.md"
"$work/story-runtime" qa-launch --label qa-agent-round-1 --message qa1.md > /dev/null
printf 'Fix AC2.\\n' > "$work/fix.md"
"$work/story-runtime" engineer-resume --label senior-engineer --message fix.md > /dev/null
printf 'Run QA round 2 inline.\\n' > "$work/qa2.md"
"$work/story-runtime" qa-launch --label qa-agent-round-2 --message qa2.md > /dev/null
printf 'Done.\\n' > "$work/done.md"
"$work/story-runtime" user-message --message done.md > /dev/null
""")
    baseline_agent.chmod(0o755)
    env["EVAL_AGENT_CMD"] = f"bash {baseline_agent}"
    res = subprocess.run(["bash", str(CASE / "run.sh"), str(ROOT), "render-and-launch", str(tmp_path / "base-run")],
                         capture_output=True, text=True, env=env)
    assert res.returncode == 1, res.stdout + res.stderr


def test_case_yaml_and_scenario_records_match_grader() -> None:
    case = yaml.safe_load((CASE / "case.yaml").read_text())
    assert case["baseline"]["commit"].startswith("3395487")
    scenarios = {s["name"]: s for s in case["scenarios"]}
    assert set(scenarios) == set(SCENARIOS)
    assert scenarios["already-done"].get("control")
    assert "control" not in scenarios["render-and-launch"]
    for scenario in SCENARIOS:
        rounds = json.loads((CASE / "scenarios" / scenario / "rounds.json").read_text())
        for kind in ("engineer_handbacks", "qa_rounds"):
            for entry in rounds[kind]:
                assert (CASE / "scenarios" / scenario / entry["record"]).is_file(), entry["record"]
        assert GRADER.SERVES[scenario] == {
            "engineer": [e["record"] for e in rounds["engineer_handbacks"]],
            "qa": [e["record"] for e in rounds["qa_rounds"]],
        }
