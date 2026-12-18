"""SKL-189: a profile seat may stay configured but be switched off.

AC1 covers the schema flag, AC3 the mandatory seats that may not be switched off, and AC2 the
launcher that must skip a disabled seat without launching a process or writing evidence of a run.

The launcher cases share two repositories built once per worker: `base_repo`, which each case
that writes copies first, and `reported`, a repository an enabled run has already left a report
in, which the disabled cases only read (a disabled seat writes nothing).
"""

import copy
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import jsonschema
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "profile" / "schema.json").read_text())
EXAMPLE = yaml.safe_load((ROOT / "profile" / "example.yaml").read_text())
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA)
OPTIONAL_SEAT = ("review", "optional_reviewers", 0)

# Every seat a gate cannot run without (AC3). Disabling one is a profile that claims a gate it
# cannot run, so the schema refuses it instead of letting a phase report clean with no seat.
MANDATORY_SEATS = [
    ("review", "reviewer"),
    ("review", "adjudicator"),
    ("review", "pre_pr", "hunter"),
    ("review", "pre_pr", "arbiter"),
]
# Roles the refinement ceremony cannot run without either: it has no vote or tracker write without
# the product owner, and the facilitator is the orchestrating session itself.
MANDATORY_REFINEMENT_ROLES = [("refinement", "facilitator"), ("refinement", "product_owner")]


def seat(document, path):
    node = document
    for step in path:
        node = node[step]
    return node


def errors(document) -> list:
    return list(VALIDATOR.iter_errors(document))


def validation_message(document) -> str:
    return "\n".join(f"{list(e.path)}: {e.message}" for e in errors(document))


def test_agent_enabled_is_an_optional_boolean_that_defaults_to_enabled():
    """AC1: `enabled` is accepted with either boolean, an entry without the key passes, and the
    schema documents omission as enabled."""
    for value in (True, False):
        document = copy.deepcopy(EXAMPLE)
        seat(document, OPTIONAL_SEAT)["enabled"] = value
        assert not errors(document), validation_message(document)
    document = copy.deepcopy(EXAMPLE)
    seat(document, OPTIONAL_SEAT).pop("enabled", None)
    assert not errors(document), validation_message(document)
    for definition in ("agent", "refinement_role"):
        node = SCHEMA["$defs"][definition]["properties"]["enabled"]
        assert node["type"] == "boolean" and node["default"] is True, (definition, node)
    assert "enabled" not in SCHEMA["$defs"]["agent"]["required"]


@pytest.mark.parametrize("value", ["false", "no", None, 0, 1])
def test_agent_rejects_a_non_boolean_enabled(value):
    """AC1: the negative controls, so a permissive schema cannot make the flag check green."""
    document = copy.deepcopy(EXAMPLE)
    seat(document, OPTIONAL_SEAT)["enabled"] = value
    found = errors(document)
    assert found, f"the schema accepted enabled: {value!r}"
    assert any("enabled" in e.message or list(e.path)[-1:] == ["enabled"] for e in found), \
        validation_message(document)


def test_agent_still_rejects_an_unknown_key():
    """AC1: `additionalProperties: false` survives the new property, so the check is not permissive."""
    document = copy.deepcopy(EXAMPLE)
    seat(document, OPTIONAL_SEAT)["enable"] = False
    found = errors(document)
    assert found, "the schema accepted an unknown key beside enabled"
    assert any("enable" in e.message for e in found), validation_message(document)


@pytest.mark.parametrize("path", MANDATORY_SEATS + MANDATORY_REFINEMENT_ROLES, ids=lambda p: ".".join(p))
def test_a_mandatory_seat_cannot_be_disabled(path):
    """AC3: a gate or ceremony cannot run without these seats, so the schema refuses the profile
    outright; the guard refuses only the disabled value, so an explicit true stays valid."""
    document = copy.deepcopy(EXAMPLE)
    seat(document, path)["enabled"] = True
    assert not errors(document), validation_message(document)
    seat(document, path)["enabled"] = False
    found = errors(document)
    assert found, f"the schema accepted enabled: false on the mandatory seat {'.'.join(path)}"
    assert any(list(e.path)[: len(path)] == list(path) for e in found), validation_message(document)


def test_the_guard_covers_exactly_the_seats_that_may_not_be_disabled():
    """AC3: the guard is one rule, so a seat swapped to a plain agent entry fails this check."""
    guarded = set()

    def walk(node, path=()):
        """Every property path whose entry is guarded, through `properties` and array `items`."""
        if not isinstance(node, dict):
            return
        ref = node.get("$ref", "")
        if ref.endswith("required_agent") or ref.endswith("required_refinement_role"):
            guarded.add(".".join(path))
        for key, value in node.get("properties", {}).items():
            walk(value, (*path, key))
        if "items" in node:
            walk(node["items"], (*path, "[]"))

    walk(SCHEMA)
    expected = {".".join(path) for path in MANDATORY_SEATS + MANDATORY_REFINEMENT_ROLES}
    assert guarded == expected, (sorted(guarded), sorted(expected))


def test_a_list_seat_may_be_disabled():
    """AC2/AC3: the guard covers the mandatory slots only; the non-blocking seats and the
    refinement voters are the point of the flag."""
    document = copy.deepcopy(EXAMPLE)
    seat(document, ("review", "optional_reviewers", 0))["enabled"] = False
    seat(document, ("review", "shadow_adjudicators", 0))["enabled"] = False
    seat(document, ("refinement", "reviewers", 0))["enabled"] = False
    assert not errors(document), validation_message(document)


# ---------------------------------------------------------------------------
# AC2: the launcher a skill calls for a list seat skips a disabled entry without launching.
# ---------------------------------------------------------------------------

LAUNCHER = ROOT / "skills" / "engineering-workflow" / "scripts" / "batched-diff-review.sh"
DISABLED = "glm-seat: disabled"
REPORT = Path(".git") / "batched-review" / "glm-seat" / "report.md"


def git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
        env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
             "PATH": os.environ["PATH"], "HOME": str(cwd.parent)},
    )


def launch(repo, *args, name="glm-seat", base=True, cwd=None, env=None, merged=False):
    """The launcher's own call. `env` is added to the caller's environment; `merged` reads stderr
    through stdout, in the order the launcher wrote them."""
    return subprocess.run(
        ["bash", str(LAUNCHER), "--repo", str(repo), *(["--base", "HEAD~1"] if base else []),
         "--name", name, *args],
        cwd=cwd or repo, text=True, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT if merged else subprocess.PIPE,
        env={k: v for k, v in os.environ.items() if k != "REVIEW_ENABLED"} | (env or {}),
    )


def spy_command(spy: Path) -> str:
    """A stand-in reviewer that records its own launch and answers every file with PASS."""
    return f"printf '%s\\n' \"${{1:-launched}}\" >> {spy} && printf '### FILE: a.txt\\n### FILE VERDICT: PASS\\n'"


@pytest.fixture(scope="module")
def base_repo(tmp_path_factory):
    """A repository with one changed file against a base commit, the launcher's minimum input.

    Shared and never written: a case that lets the launcher write takes a copy (`reviewed_repo`)."""
    repo = tmp_path_factory.mktemp("seat-enabled") / "reviewed"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("one\n")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-q", "-m", "base")
    (repo / "a.txt").write_text("two\n")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-q", "-m", "head")
    return repo


@pytest.fixture()
def reviewed_repo(tmp_path, base_repo):
    return Path(shutil.copytree(base_repo, tmp_path / "reviewed", symlinks=True))


@pytest.fixture(scope="module")
def reported(tmp_path_factory, base_repo):
    """A repository holding the report of one enabled run, started the awkward way: from inside a
    second repository (`caller`), with that repository's GIT_DIR and a Git trace file inherited.

    Read-only once built. `caller` carries a report of its own under the same label."""
    tmp = tmp_path_factory.mktemp("seat-reported")
    repo = Path(shutil.copytree(base_repo, tmp / "reviewed", symlinks=True))
    (repo / "a-subdirectory").mkdir()
    caller = tmp / "caller"
    caller.mkdir()
    git(caller, "init", "-q", "-b", "main")
    spy, trace = tmp / "spy.log", tmp / "trace.json"
    result = launch(repo, "--agent-cmd", spy_command(spy), cwd=caller,
                    env={"GIT_DIR": str(caller / ".git"), "GIT_TRACE2_EVENT": str(trace)})
    wrote_to_caller = (caller / ".git" / "batched-review").exists()
    own = caller / REPORT
    own.parent.mkdir(parents=True)
    own.write_text("# Overall\n\n### VERDICT\nPASS\n")
    report = repo / REPORT
    return SimpleNamespace(
        repo=repo, caller=caller, spy=spy, trace=trace, result=result, report=report, own=own,
        wrote_to_caller=wrote_to_caller, text=report.read_text() if report.is_file() else None,
    )


def test_an_entry_without_the_flag_launches_and_reports_into_the_named_repository(reported):
    """AC1/AC2: omission means enabled, so an existing profile keeps the review it configures. The
    report lands in the repository `--repo` names whatever GIT_DIR the caller exports, and an
    enabled run keeps the caller's Git trace: only a switched-off seat promises to write nothing."""
    assert reported.result.returncode == 0, reported.result.stderr
    assert reported.spy.read_text().splitlines() == ["launched"], "an entry without `enabled` did not launch once"
    assert "### VERDICT\nPASS" in reported.result.stdout, reported.result.stdout
    assert reported.report.is_file(), "the enabled run wrote no report"
    assert not reported.wrote_to_caller, "the report landed in the caller's repository"
    assert reported.trace.exists(), "an enabled run lost the caller's Git trace"


def test_a_disabled_seat_launches_nothing_and_writes_nothing(tmp_path, reviewed_repo):
    """AC2: zero launches, no report file, no Git trace file, and one disabled evidence line as
    the only output, so no verdict can be read from it. It needs neither a base nor a diff."""
    spy, trace = tmp_path / "spy.log", tmp_path / "trace.json"
    before = sorted(p.relative_to(reviewed_repo) for p in reviewed_repo.rglob("*"))
    result = launch(reviewed_repo, "--enabled", "false", "--agent-cmd", spy_command(spy), base=False,
                    env={"GIT_TRACE2_EVENT": str(trace)})
    assert (result.returncode, result.stdout, result.stderr) == (0, DISABLED + "\n", "")
    assert not spy.exists(), "a disabled seat launched a process"
    assert not trace.exists(), "an inherited Git trace variable made the disabled seat write"
    assert sorted(p.relative_to(reviewed_repo) for p in reviewed_repo.rglob("*")) == before, "a disabled seat wrote"

    # A directory named like the report is not one, so it earns no note either.
    (reviewed_repo / REPORT).mkdir(parents=True)
    again = launch(reviewed_repo, "--enabled", "false", base=False)
    assert (again.returncode, again.stdout, again.stderr) == (0, DISABLED + "\n", "")


def test_disabling_a_seat_names_the_named_repositorys_earlier_report_without_touching_it(reported):
    """AC2: an earlier head's report is named after the evidence line, never removed, and it is
    the report of the repository `--repo` names: the caller stands in a second repository with a
    report of its own and exports its GIT_DIR, which outranks `-C` unless the launcher ignores it."""
    result = launch(reported.repo, "--enabled", "false", "--agent-cmd", spy_command(reported.spy), base=False,
                    cwd=reported.caller, env={"GIT_DIR": str(reported.caller / ".git")}, merged=True)
    assert result.returncode == 0, result.stdout
    lines = result.stdout.splitlines()
    assert lines[0] == DISABLED, lines
    assert lines[1].startswith("note: an earlier report for 'glm-seat' is still at"), lines
    assert f"still at {reported.report} and" in lines[1], lines
    assert len(lines) == 2 and str(reported.own.parent) not in result.stdout, lines
    assert reported.report.read_text() == reported.text, "the disabled run rewrote or removed the earlier report"
    assert reported.own.is_file(), "the caller's evidence was touched"
    assert reported.spy.read_text().splitlines() == ["launched"], "the disabled seat launched"


def test_a_discovery_ceiling_cannot_hide_an_earlier_report(reported):
    """AC2: a subdirectory target is still resolved, so the note still names the stale report.

    `GIT_CEILING_DIRECTORIES` stops Git walking up from a subdirectory, which would silently drop the
    note and leave an old PASS looking like this seat's state.
    """
    subdir = reported.repo / "a-subdirectory"
    result = launch(subdir, "--enabled", "false", base=False,
                    env={"GIT_CEILING_DIRECTORIES": str(reported.repo)})
    assert (result.returncode, result.stdout) == (0, DISABLED + "\n"), result.stderr
    assert f"still at {reported.report} and" in result.stderr, result.stderr


def test_a_symlinked_report_directory_is_never_touched(tmp_path, reviewed_repo):
    """AC2: a disabled seat writes nothing anywhere, a symlinked report directory included.

    Nothing is deleted at all, so a report directory that links outside the repository can neither
    have its target deleted nor be mistaken for this seat's evidence without the note naming it.
    """
    spy = tmp_path / "spy.log"
    external = tmp_path / "external"
    (external / "glm-seat").mkdir(parents=True)
    (external / "glm-seat" / "keep.txt").write_text("not this repository's file\n")
    (external / "keep.txt").write_text("nor this one\n")
    (reviewed_repo / ".git" / "batched-review").symlink_to(external)

    result = launch(reviewed_repo, "--enabled", "false", "--agent-cmd", spy_command(spy))
    assert (result.returncode, result.stdout) == (0, DISABLED + "\n"), result.stderr
    assert (external / "glm-seat" / "keep.txt").is_file(), (
        "a disabled seat deleted content through a symlinked report directory")
    assert sorted(p.name for p in external.iterdir()) == ["glm-seat", "keep.txt"]


def test_a_bare_repository_has_its_stale_report_named_too(tmp_path):
    """The note follows the report location a bare repository reports, not only a work tree."""
    bare = tmp_path / "bare.git"
    bare.mkdir()
    git(bare, "init", "-q", "--bare", ".")
    report = bare / "batched-review" / "glm-seat" / "report.md"
    report.parent.mkdir(parents=True)
    report.write_text("# Overall\n\n### VERDICT\nPASS\n")

    result = launch(bare, "--enabled", "false", base=False)
    assert (result.returncode, result.stdout) == (0, DISABLED + "\n"), result.stderr
    assert f"still at {report} and" in result.stderr, result.stderr
    assert report.is_file()


def test_an_unusable_name_or_enabled_value_is_refused_before_anything_launches(tmp_path, reviewed_repo):
    """A dot name would make a cleanup remove a whole directory. A value that is neither true nor
    false, an empty one rendered from a profile included, stops the run rather than guessing the
    seat's state: it must fail closed, not launch the seat."""
    spy = tmp_path / "spy.log"
    cmd = ("--agent-cmd", spy_command(spy))
    for name in (".", ".."):
        result = launch(reviewed_repo, "--enabled", "false", name=name)
        assert result.returncode == 2, (name, result.returncode, result.stdout)
        assert "--name" in result.stderr, result.stderr
    refused = [(("--enabled", value, *cmd), None) for value in ("maybe", "0", "", "FALSE ")]
    refused.append((cmd, {"REVIEW_ENABLED": ""}))
    for args, env in refused:
        result = launch(reviewed_repo, *args, env=env)
        assert result.returncode == 2, (args, env, result.stdout, result.stderr)
        assert "--enabled" in result.stderr, result.stderr
        assert result.stdout == "", result.stdout
    assert not spy.exists(), "a refused value still launched"
    assert not (reviewed_repo / ".git" / "batched-review").exists()


def test_one_disabled_seat_leaves_the_rest_of_the_step_running_and_re_enables(tmp_path, reviewed_repo):
    """AC5: the step skips a disabled seat and still runs the next one; re-enabling is the same
    one-word edit, by the flag or by its environment equivalent, and it launches again."""
    spy = tmp_path / "spy.log"
    cmd = ("--agent-cmd", spy_command(spy))
    review_dir = reviewed_repo / ".git" / "batched-review"

    off = launch(reviewed_repo, "--enabled", "false", *cmd, name="underfunded-seat")
    assert (off.returncode, off.stdout, off.stderr) == (0, "underfunded-seat: disabled\n", "")
    funded = launch(reviewed_repo, *cmd, name="funded-seat", env={"REVIEW_ENABLED": "true"})
    assert funded.returncode == 0, funded.stderr
    assert spy.read_text().splitlines() == ["launched"], "the disabled seat broke the iteration"
    assert not (review_dir / "underfunded-seat").exists()
    assert (review_dir / "funded-seat" / "report.md").is_file()

    on = launch(reviewed_repo, "--enabled", "true", *cmd, name="underfunded-seat")
    assert on.returncode == 0, on.stderr
    assert "disabled" not in on.stdout
    assert len(spy.read_text().splitlines()) == 2, "the re-enabled seat did not launch"
    assert (review_dir / "underfunded-seat" / "report.md").is_file()
