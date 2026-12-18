"""SKL-387: the CI checks job is a green signal for a PR head only while it runs the locked suite.

The skills credit a head's passing CI test step as full-suite evidence; here that is the "Repository
tests" step of the `checks` job, which must run unconditionally on every pull request.
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CI = ROOT / ".github" / "workflows" / "ci.yml"
SUITE_COMMAND = "uv run --locked pytest"
# Keys that can skip a job or a step, or let it fail without failing the run.
SKIPPING_KEYS = ("if", "continue-on-error")


def test_checks_job_runs_the_locked_suite_on_every_pull_request() -> None:
    workflow = yaml.safe_load(CI.read_text())
    triggers = workflow.get("on", workflow.get(True)) or {}
    assert "pull_request" in triggers and triggers["pull_request"] is None, triggers
    job = workflow["jobs"]["checks"]
    steps = job["steps"]
    assert any(str(step.get("uses", "")).startswith("actions/checkout") for step in steps)
    suite = [step for step in steps if step.get("name") == "Repository tests"]
    assert len(suite) == 1, suite
    # One simple command: the locked suite and its options, with nothing after it that could swallow
    # the exit status (`|| true`, a pipe) or run something else in its place.
    command = suite[0]["run"].strip()
    assert command.startswith(SUITE_COMMAND + " ") and not set(command) & set("|&;\n`$()<>"), suite[0]
    for key in SKIPPING_KEYS:
        assert key not in job, f"the checks job sets {key}"
        assert key not in suite[0], f"the Repository tests step sets {key}"
