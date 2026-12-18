"""The pruning-candidates script lists retire or keep proposals and never changes the repository.

Two kinds of test. What depends on git history runs the script file against fixture repositories
with dated commits, because a shallow CI checkout has no history to measure "untouched since"
against (SKL-345): one repository carries every history case, the script runs over it a handful of
times, once for the whole test session, and each test reads its own rows from the stored results.
What depends only on the text of a file (which list items are rules, what cites a rule or a
reference file) calls the script's own functions in this process, with the two git readers they use
(`show` and `last_change`) replaced.
"""

import argparse
import fcntl
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "prune_candidates.py"

OLD = "2024-01-15T12:00:00+00:00"
NEW = "2025-06-15T12:00:00+00:00"
AT_CUTOFF = "2025-01-01T00:00:00+00:00"
SINCE = "2025-01-01"
LATER = "2025-01-02"

STALE_RULE = (
    "- ⛔ Never frobnicate the widget before the sprocket assembly is calibrated.\n"
    "  Calibrate it first, or the widget drifts out of tolerance.\n"
)
PINNED_RULE = "- ⛔ Always label the gearbox with its owner and the date it was last oiled.\n"
PIN = "label the gearbox with its owner and the date it was last oiled"
FRESH_RULE = "- ⛔ Never paint the flywheel while it spins at full speed in the workshop.\n"
CONTINUED_RULE = (
    "- ⛔ Never grease the conveyor belt while the intake hopper is still loading.\n"
    "  The belt slips off its rollers.\n"
)

TESTS = f"tests untouched since {SINCE}"
REFERENCES = "reference files uncited at this commit"
RULES = f"rules uncited at this commit, unchanged since {SINCE}"

# An outer git environment (GIT_DIR, GIT_INDEX_FILE) or global configuration (excludes, hooks,
# templates, signing) must not leak into the fixtures.
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
ENV.update(
    GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
    GIT_AUTHOR_NAME="agent-skills", GIT_AUTHOR_EMAIL="agent-skills@example.com",
    GIT_COMMITTER_NAME="agent-skills", GIT_COMMITTER_EMAIL="agent-skills@example.com",
)


def load_script():
    spec = importlib.util.spec_from_file_location("prune_candidates_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PC = load_script()


def git(repo: Path, *args: str, date: str | None = None) -> str:
    env = dict(ENV)
    if date:
        env["GIT_AUTHOR_DATE"] = date
        env["GIT_COMMITTER_DATE"] = date
    result = subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True, env=env)
    return result.stdout


def write(repo: Path, rel: str | bytes, text: str) -> None:
    path = repo / os.fsdecode(rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def commit(repo: Path, date: str, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", message, date=date)


def run(cwd: Path, *args: str, env: dict | None = None) -> dict:
    result = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd, capture_output=True, env=env or ENV)
    return {
        "returncode": result.returncode,
        "stdout": result.stdout.decode("utf-8"),
        "stderr": result.stderr.decode("utf-8", "replace"),
    }


def snapshot(repo: Path) -> dict[str, str]:
    """Hash every file in the repository, .git included."""
    return {
        os.fsencode(path.relative_to(repo)).hex(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(repo.rglob("*"))
        if path.is_file()
    }


def sections(output: str) -> dict[str, list[str]]:
    """Map each category heading to its count line and its rows; every block must be well formed."""
    blocks = output.split("\n\n")
    assert blocks[0].splitlines()[0].startswith("Pruning candidates")
    found = {}
    for block in blocks[1:]:
        lines = block.splitlines()
        heading, _, count = lines[0].rpartition(": ")
        assert count.isdigit(), lines[0]
        assert all(line.startswith("- ") for line in lines[1:]), block
        assert len(lines) - 1 == int(count), block
        found[heading] = lines
    assert len(found) == 3, output
    return found


def first_fields(rows: list[str]) -> list[str]:
    return sorted(row.split(" | ")[0] for row in rows)


# --- The history repository ------------------------------------------------------------------------

def build_history_repo(base: Path) -> Path:
    """One repository holding every history case. Its directory name ends in a space."""
    repo = base / "repo "
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main", "--template=")
    body = "def test_it():\n    assert True\n"
    for name in (
        "test_old.py", "test_new.py", "test_backdated.py", "test_side.py", "test_cutoff.py", "test_x.py",
        "test_[x].py", "test_é.py", "test_new\nline.py", "test_a\r.py", "test_\\xff.py",
        b"test_\xff.py", b"test_\xfe.py",
    ):
        write(repo / "tests", name, body)
    write(repo, "tests/helper.py", "HELPER = True\n")  # not a test file
    write(repo, "shared/README.md", "Sources.\n\n- ⛔ Never vendor a shared source by hand into a skill directory.\n")
    write(repo, "shared/cited.md", "# Cited\n")
    write(repo, "shared/orphan.md", "# Orphan\n")
    write(
        repo, "shared/rules.md",
        "# Rules\n\n" + STALE_RULE + PINNED_RULE + "- An ordinary bullet.\n" + CONTINUED_RULE,
    )
    write(
        repo, "shared/cr.md",
        "# Title\rstill line one\n\n- ⛔ Never let a carriage return shift this rule off its line.\n",
    )
    write(repo, "skills/alpha/SKILL.md", "Read references/cited.md, (references/rules.md) and `references/cr.md`.\n")
    # Only a SKILL.md cites: this file names the orphan and does not count.
    write(repo, "skills/alpha/references/notes.md", "See references/orphan.md.\n")
    write(repo, ".gitattributes", "*.md diff=strip\n")
    commit(repo, OLD, "old")

    write(repo, "tests/test_new.py", f"PIN = {PIN!r}\n\ndef test_new():\n    assert PIN\n")
    write(repo, "tests/test_backdated.py", "def test_it():\n    assert 1\n")
    write(repo, "tests/test_x.py", "def test_it():\n    assert 'x'\n")  # the path the pattern test_[x].py matches
    write(repo, "tests/test_source.py", body)
    rules = (repo / "shared/rules.md").read_text(encoding="utf-8")
    write(repo, "shared/rules.md", rules.replace("slips off its rollers", "slips off both rollers") + FRESH_RULE)
    commit(repo, NEW, "new")
    changed_the_continuation = git(repo, "rev-parse", "HEAD").strip()

    write(repo, "tests/test_cutoff.py", "def test_it():\n    assert 3\n")
    commit(repo, AT_CUTOFF, "a change at the cutoff")

    write(repo, "tests/test_backdated.py", "def test_it():\n    assert 2\n")
    git(repo, "mv", "tests/test_source.py", "tests/test_renamed.py")
    commit(repo, OLD, "a later commit with a backdated clock, and a backdated rename")

    git(repo, "checkout", "-qb", "side")
    write(repo, "tests/test_side.py", "def test_it():\n    assert 'side'\n")
    commit(repo, NEW, "change on side")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "-s", "ours", "--no-edit", "side", date=OLD)

    head = git(repo, "rev-parse", "HEAD").strip()
    (repo / "tests" / "submodule").mkdir()
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{head},tests/submodule")
    git(repo, "commit", "-qm", "a submodule entry", date=OLD)
    (base / "changed-the-continuation").write_text(changed_the_continuation)
    return repo


def make_config_hostile(base: Path, repo: Path) -> None:
    """Local configuration and refs that would each change what git reads, were they honoured."""
    driver = base / "strip-first-line.sh"
    driver.write_text(f"#!/bin/sh\ntouch {base / 'textconv-ran'}\nsed 1d \"$1\"\n")
    driver.chmod(0o755)
    (repo / ".git" / "config").open("a").write(
        "[log]\n\tfollow = true\n\tshowSignature = true\n"
        f"[diff \"strip\"]\n\ttextconv = {driver}\n\tcachetextconv = true\n"
        f"[blame]\n\tignoreRevsFile = {base / 'changed-the-continuation'}\n"
    )
    head = git(repo, "rev-parse", "HEAD").strip()
    tree = git(repo, "rev-parse", "HEAD~1^{tree}").strip()
    substitute = git(repo, "commit-tree", tree, "-m", "substitute", date=OLD).strip()
    git(repo, "replace", head, substitute)
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "grafts").write_text(f"{head}\n")


def build_results(base: Path) -> dict:
    results: dict = {}
    repo = build_history_repo(base)
    results["head"] = git(repo, "rev-parse", "HEAD").strip()

    before = snapshot(repo)
    results["baseline"] = run(repo, "--since", SINCE)
    results["wrote_nothing"] = snapshot(repo) == before
    results["status"] = git(repo, "status", "--porcelain", "--untracked-files=all")
    results["later"] = run(repo, "--since", LATER)

    # An environment that selects another repository, stops the search for this one, traces every
    # git call and cannot print UTF-8, from a subdirectory.
    other = base / "other"
    other.mkdir()
    git(other, "init", "-q", "--template=")
    traces = base / "traces"
    traces.mkdir()
    trace_config = base / "trace-config"
    trace_config.write_text(
        f"[trace2]\n\teventTarget = {traces / 'event'}\n\tnormalTarget = {traces / 'normal'}\n"
        f"\tperfTarget = {traces / 'perf'}\n"
    )
    env = {k: v for k, v in ENV.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
    env.update(
        GIT_DIR=str(other / ".git"), GIT_WORK_TREE=str(other), GIT_INDEX_FILE=str(other / ".git" / "index"),
        GIT_CEILING_DIRECTORIES=str(repo), GIT_CONFIG_GLOBAL=str(trace_config),
        GIT_TRACE=str(traces / "trace"), GIT_TRACE2=str(traces / "trace2"),
        GIT_TRACE2_EVENT=str(traces / "event2"), GIT_TRACE_PERFORMANCE=str(traces / "performance"),
        LC_ALL="C", LANG="C", PYTHONUTF8="0",
    )
    results["hostile_env"] = run(repo / "tests", "--since", SINCE, env=env)
    results["traces"] = sorted(path.name for path in traces.iterdir())

    make_config_hostile(base, repo)
    results["hostile_config"] = run(repo, "--since", SINCE)
    results["textconv_ran"] = (base / "textconv-ran").exists()
    results["notes"] = git(repo, "for-each-ref", "refs/notes")

    # A small repository in which nothing is a candidate, and the clones and settings that are refused.
    small = base / "small"
    small.mkdir()
    git(small, "init", "-q", "--template=")
    write(small, "tests/test_only.py", "def test_only():\n    assert True\n")
    write(small, "shared/doc.md", "# Doc\n\n- ⛔ Never ship the small fixture without its one and only rule.\n")
    write(small, "skills/alpha/SKILL.md", "Read references/doc.md.\n")
    commit(small, OLD, "first")
    write(small, "tests/test_only.py", "def test_only():\n    assert 1\n")
    commit(small, NEW, "second")
    results["year_one"] = run(small, "--since", "0001-01-01")
    results["bad_since"] = {value: run(small, "--since", value) for value in ("last week", "2026-02-30", "2026-1-9")}
    results["no_since"] = run(small)

    shallow = base / "shallow"
    subprocess.run(
        ["git", "clone", "-q", "--depth", "1", f"file://{small}", str(shallow)], check=True, capture_output=True, env=ENV
    )
    results["shallow"] = run(shallow, "--since", SINCE)

    git(small, "config", "uploadpack.allowFilter", "true")
    partial = base / "partial"
    subprocess.run(
        ["git", "clone", "-q", "--no-checkout", "--filter=blob:none", f"file://{small}", str(partial)],
        check=True, capture_output=True, env=ENV,
    )
    # Only the remote marks the clone as partial, and git reads `yes` as true.
    results["partial_extension"] = "extensions.partialclone" in git(partial, "config", "--list").lower()
    git(partial, "config", "remote.origin.promisor", "yes")
    before = snapshot(partial)
    results["partial"] = run(partial, "--since", SINCE)
    results["partial_untouched"] = snapshot(partial) == before

    git(small, "config", "blame.ignoreRevsFile", "missing-ignore-revs.txt")
    results["missing_ignore_revs"] = run(small, "--since", SINCE)
    return results


@pytest.fixture(scope="session")
def history(tmp_path_factory: pytest.TempPathFactory) -> dict:
    """The stored results of every script run, built by the first xdist worker that asks."""
    if not os.environ.get("PYTEST_XDIST_WORKER"):
        return build_results(tmp_path_factory.mktemp("prune-candidates"))
    shared = tmp_path_factory.getbasetemp().parent / "prune-candidates"
    shared.mkdir(exist_ok=True)
    stored = shared / "results.json"
    with (shared / "lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not stored.exists():
            work = shared / "work"
            work.mkdir()
            partial = shared / "results.json.tmp"
            partial.write_text(json.dumps(build_results(work)))
            partial.replace(stored)
    return json.loads(stored.read_text())


def category(result: dict, heading: str) -> list[str]:
    assert result["returncode"] == 0, result["stderr"]
    return sections(result["stdout"])[heading][1:]


def refused(result: dict) -> str:
    assert (result["returncode"], result["stdout"]) == (2, ""), result
    return result["stderr"]


def test_header_names_commit_and_since(history: dict) -> None:
    lines = history["baseline"]["stdout"].splitlines()
    assert lines[0].startswith("Pruning candidates")
    assert lines[1:3] == [f"commit: {history['head']}", f"since: {SINCE}"]


def test_the_untouched_tests_are_exactly_those_whose_path_last_changed_before_the_cutoff(history: dict) -> None:
    """Listed: tests whose newest commit, by committer date, is before the cutoff, each path printed
    literally, unquoted and on one row, with control characters, non-UTF-8 bytes and backslashes escaped.

    test_[x].py is listed although test_x.py, which it matches as a pattern, changed since.

    Not listed: a test changed since (test_new, test_x), one whose later commit has a backdated clock
    (test_backdated), one changed only on a merged side branch (test_side), one changed at exactly
    the cutoff (test_cutoff), a file that is no test (helper.py) and a submodule entry. The renamed
    test is measured by its path, not its rename history, so the backdated rename is its last change."""
    rows = category(history["baseline"], TESTS)
    assert first_fields(rows) == sorted([
        "- tests/test_[x].py",
        "- tests/test_\\\\xff.py",
        "- tests/test_\\xfe.py",
        "- tests/test_\\xff.py",
        "- tests/test_a\\x0d.py",
        "- tests/test_new\\x0aline.py",
        "- tests/test_old.py",
        "- tests/test_renamed.py",
        "- tests/test_é.py",
    ])
    [old] = [row for row in rows if row.startswith("- tests/test_old.py |")]
    assert old.split(" | ")[1] == "last change 2024-01-15"
    assert old.split(" | ")[2].startswith("proposal: keep")


def test_a_change_at_exactly_the_cutoff_is_not_before_it(history: dict) -> None:
    later = category(history["later"], f"tests untouched since {LATER}")
    assert set(first_fields(later)) - set(first_fields(category(history["baseline"], TESTS))) == {
        "- tests/test_cutoff.py"
    }
    assert history["later"]["stdout"].splitlines()[2] == f"since: {LATER}"


def test_reference_files_uncited_by_any_skill_md_at_the_commit(history: dict) -> None:
    [row] = category(history["baseline"], REFERENCES)  # the README is no reference file
    fields = row.split(" | ")
    assert fields[0] == "- shared/orphan.md"
    assert "references/orphan.md" in fields[1]
    assert fields[2] == "proposal: retire"


def test_rules_uncited_at_commit_and_unchanged_since_date(history: dict) -> None:
    """Listed: the stale rule, with its line, date and whole text, the rule in the shared README and
    the rule after a carriage return, numbered by line feeds alone. Not listed: the rule a test
    quotes, the rule added since, and the rule whose continuation line changed since."""
    rows = category(history["baseline"], RULES)
    assert first_fields(rows) == ["- shared/README.md:3", "- shared/cr.md:3", "- shared/rules.md:3"]
    [stale] = [row for row in rows if row.startswith("- shared/rules.md:3 |")]
    fields = stale.split(" | ")
    assert fields[1] == "last change 2024-01-15"
    assert fields[2] == (
        '"Never frobnicate the widget before the sprocket assembly is calibrated. '
        'Calibrate it first, or the widget drifts out of tolerance."'
    )
    assert fields[3].startswith("proposal: retire")


def test_run_writes_nothing(history: dict) -> None:
    assert history["baseline"]["returncode"] == 0
    assert history["wrote_nothing"]
    assert history["status"] == ""


def test_an_outer_git_environment_changes_nothing_and_writes_no_trace(history: dict) -> None:
    """GIT_DIR, GIT_WORK_TREE and GIT_INDEX_FILE naming another repository, a ceiling directory above
    the subdirectory the run starts in, every trace target (environment and configuration) and a
    locale that cannot encode the paths: the report is the one from the repository root."""
    assert history["hostile_env"] == history["baseline"]
    assert history["traces"] == []


def test_local_configuration_and_substituted_history_change_nothing(history: dict) -> None:
    """log.follow, log.showSignature, a textconv driver, blame.ignoreRevsFile naming the commit that
    changed a rule, a replace ref and a graft for HEAD: none is honoured, and the driver never runs."""
    assert history["hostile_config"] == history["baseline"]
    assert not history["textconv_ran"]
    assert history["notes"] == ""


def test_zero_counts_are_explicit_and_year_one_is_a_date(history: dict) -> None:
    result = history["year_one"]
    assert result["returncode"] == 0, result["stderr"]
    assert result["stdout"].splitlines()[2:] == [
        "since: 0001-01-01",
        "",
        "tests untouched since 0001-01-01: 0",
        "",
        f"{REFERENCES}: 0",
        "",
        "rules uncited at this commit, unchanged since 0001-01-01: 0",
    ]


def test_shallow_clone_is_refused(history: dict) -> None:
    assert "shallow" in refused(history["shallow"])


def test_partial_clone_is_refused_without_fetching(history: dict) -> None:
    assert not history["partial_extension"]
    assert "partial clone" in refused(history["partial"])
    assert history["partial_untouched"]


def test_a_missing_ignore_revs_file_is_refused_before_the_report(history: dict) -> None:
    stderr = refused(history["missing_ignore_revs"])
    assert "blame.ignoreRevsFile" in stderr and "missing-ignore-revs.txt" in stderr


def test_since_is_required_and_must_be_a_canonical_date(history: dict) -> None:
    assert "--since" in refused(history["no_since"])
    for value, result in history["bad_since"].items():
        assert "YYYY-MM-DD" in refused(result), value
    with pytest.raises(argparse.ArgumentTypeError):
        PC.parse_since("2026-1-9")
    assert PC.parse_since("0001-01-01") == datetime(1, 1, 1, tzinfo=timezone.utc)


# --- Which text is a rule, and what cites it -------------------------------------------------------

# Line 7 is an ordinary bullet, so appended text starts on line 8.
RULES_MD = "# Rules\n\n" + STALE_RULE + PINNED_RULE + "- An ordinary bullet.\n- Another ordinary bullet.\n"
PIN_TEST = f"PIN = {PIN!r}\n"


class Rules:
    """rule_candidates() over files given as text: every rule is old, and each blamed range is kept."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.files: dict[str, str] = {}
        self.blamed: list[tuple[str, int, int]] = []
        monkeypatch.setattr(PC, "show", lambda head, path: self.files[path])
        monkeypatch.setattr(PC, "last_change", self.last_change)

    def last_change(self, head: str, path: str, first: int, last: int) -> int:
        self.blamed.append((path, first, last))
        return int(datetime.fromisoformat(OLD).timestamp())

    def rows(self, appended: str = "", rules_md: str = RULES_MD, skills: tuple[str, ...] = (), **tests: str) -> list[str]:
        self.files = {"shared/rules.md": rules_md + appended, "tests/test_new.py": PIN_TEST}
        self.files.update({f"tests/test_{name}.py": text for name, text in tests.items()})
        self.blamed = []
        cutoff = int(PC.parse_since(SINCE).timestamp())
        return PC.rule_candidates("HEAD", list(self.files), list(skills), cutoff)


@pytest.fixture
def rules(monkeypatch: pytest.MonkeyPatch) -> Rules:
    return Rules(monkeypatch)


def test_a_rule_is_blamed_over_its_continuation_lines(rules: Rules) -> None:
    [row] = rules.rows()
    assert row.startswith("- shared/rules.md:3 |")
    assert rules.blamed == [("shared/rules.md", 3, 4)]


def test_a_rule_a_skill_md_quotes_is_cited(rules: Rules) -> None:
    quote = "Never frobnicate the widget before the sprocket assembly is calibrated."
    assert rules.rows(skills=(f"The rule: {quote.upper()}\n",)) == []


def test_a_list_item_in_a_code_fence_is_not_a_rule(rules: Rules) -> None:
    rows = rules.rows("\n```markdown\n- ⛔ Example only: a rule written inside a fenced code block.\n```\n")
    assert first_fields(rows) == ["- shared/rules.md:3"]


def test_nested_items_belong_to_their_rule(rules: Rules) -> None:
    child = "  - Check the sprocket gauge twice before you start.\n"
    [row] = rules.rows(rules_md=RULES_MD.replace(STALE_RULE, STALE_RULE + child))
    assert "sprocket gauge twice" in row
    assert rules.blamed == [("shared/rules.md", 3, 5)], "a change to the nested item is a change to the rule"


@pytest.mark.parametrize(
    "rule",
    [
        "- ⛔ Lazy rule opening line.\nthe lazily continued tail of this rule carries the pinned words.\n",
        "- ⛔ Loose rule opening line.\n\n  the loosely continued tail of this rule carries the pinned words.\n",
    ],
)
def test_a_pin_on_any_continuation_line_counts(rules: Rules, rule: str) -> None:
    tail = rule.splitlines()[-1].strip()
    assert len(rules.rows("\n" + rule)) == 2, "unpinned, the continued rule is a candidate"
    assert first_fields(rules.rows("\n" + rule, pins=f"PIN = {tail!r}\n")) == ["- shared/rules.md:3"]


def test_window_is_exactly_forty_characters(rules: Rules) -> None:
    forty = "abcdefghij klmnopqrst uvwxyzabcd efghijk"  # 40 characters of the first rule
    thirty_nine = "zyxwvutsrq ponmlkjihg fedcbazyxw vutsrq"  # 39 characters of the second
    assert (len(forty), len(thirty_nine)) == (40, 39)
    rows = rules.rows(
        f"\n- ⛔ Start {forty} end.\n- ⛔ Start {thirty_nine} end.\n", window=f"A = {forty!r}\nB = {thirty_nine!r}\n"
    )
    assert len(rows) == 2
    assert "zyxwvutsrq" in rows[1]


def test_short_and_empty_rules_are_never_cited(rules: Rules) -> None:
    # A rule with no 40-character run cannot share one with a test or a skill, so even a test that
    # quotes it whole does not cite it.
    rows = rules.rows("\n- ⛔ Oil it.\n- ⛔\n", short="NOTE = 'Oil it.'\n")
    assert len(rows) == 3
    assert any('"Oil it."' in row for row in rows)
    assert any('""' in row for row in rows)


def test_a_rule_shorter_than_the_window_is_never_cited(rules: Rules) -> None:
    forty = "Exactly forty characters in this rule!!."
    short = "Only thirty-nine characters in a rule!."
    assert (len(forty), len(short)) == (40, 39)
    rows = rules.rows(f"\n- ⛔ {forty}\n- ⛔ {short}\n", forty=f"A = 'x{forty}x'\nB = 'x{short}x'\n")
    assert len(rows) == 2  # the 40-character rule is a 40-character run of the test
    assert not any('"Exactly forty' in row for row in rows)
    assert any('"Only thirty-nine' in row for row in rows)


def test_a_rule_that_lowercases_to_forty_characters_is_still_short(rules: Rules) -> None:
    short = "İ" * 20
    assert len(short.lower()) == 40
    rows = rules.rows(f"\n- ⛔ {short}\n", dotted=f"A = {short!r}\n")
    assert len(rows) == 2
    assert any(short in row for row in rows)


def test_lowercasing_never_lengthens_a_window(rules: Rules) -> None:
    rule = "İ" * 20 + "X" * 20
    rows = rules.rows(f"\n- ⛔ {rule}\n", dotted=f"A = {'İ' * 20!r}\n")
    assert len(rows) == 2
    assert any(rule in row for row in rows)
    # Quoted whole, with the letters that keep their length in lower case.
    assert len(rules.rows(f"\n- ⛔ {rule}\n", dotted=f"A = {'İ' * 20 + 'x' * 20!r}\n")) == 1


def test_a_fence_closes_only_on_its_own_delimiter(rules: Rules) -> None:
    rows = rules.rows("\n~~~markdown\n```\n- ⛔ Example only: still inside the tilde fence here.\n```\n~~~\n")
    assert len(rows) == 1


def test_an_unclosed_fence_ends_with_its_list_item(rules: Rules) -> None:
    rows = rules.rows(
        "\n- A plain item with code:\n\n    ```\n    unclosed\n\n- ⛔ A top-level rule after the item that holds the fence.\n"
    )
    assert len(rows) == 2
    assert any("A top-level rule after the item" in row for row in rows)


def test_a_stop_sign_after_a_nested_item_is_not_lost(rules: Rules) -> None:
    rows = rules.rows(
        "\n- Parent opening line with no marker.\n  - A plain child item.\n\n"
        "  ⛔ The parent's own continuation after the child carries the marker.\n"
    )
    assert len(rows) == 2
    # The blank line ends the child, so the rule is the parent's and starts on the parent's line.
    assert any(
        row.startswith("- shared/rules.md:9 |") and '| "Parent opening line' in row
        and "continuation after the child carries the marker" in row
        for row in rows
    )


def test_a_nested_rule_under_a_plain_parent_is_its_own_rule(rules: Rules) -> None:
    rows = rules.rows(
        "\n- A plain parent item about the gearbox.\n  - ⛔ Never open the nested gearbox cover while powered.\n"
    )
    assert len(rows) == 2
    assert any(row.startswith("- shared/rules.md:10 |") and '| "Never open the nested' in row for row in rows)


def test_a_unicode_line_separator_does_not_shift_line_numbers(rules: Rules) -> None:
    rows = rules.rows("\n- ⛔ A rule with a line\u2028separator inside it, written long ago.\n- ⛔ The rule after it.\n")
    assert len(rows) == 3
    assert any(row.startswith("- shared/rules.md:10 |") and "The rule after it." in row for row in rows)


def test_a_hash_without_a_space_is_a_continuation_not_a_heading(rules: Rules) -> None:
    rows = rules.rows("\n- ⛔ Never deploy the gearbox firmware without a signed release tag.\n#ops owns it\n")
    assert len(rows) == 2
    assert ("shared/rules.md", 9, 10) in rules.blamed, "a change to the continuation is a change to the rule"
    rules.rows("\n- ⛔ Never deploy the gearbox firmware without a signed release tag.\n# Ops\n")
    assert ("shared/rules.md", 9, 9) in rules.blamed, "a heading ends the rule"


def test_the_rule_parser_reads_every_shared_source_of_this_repository() -> None:
    for source in sorted((ROOT / "shared").glob("*.md")):
        lines = source.read_text(encoding="utf-8").split("\n")
        for first, last, body in PC.rule_items("\n".join(lines)):
            assert 1 <= first <= last <= len(lines), (source.name, first, last)
            assert body == "\n".join(lines[first - 1:last]) and PC.STOP in body, (source.name, first)


SOURCES = ["shared/README.md", "shared/cited.md", "shared/orphan.md", "shared/rules.md"]


def uncited(skill_md: str) -> list[str]:
    return first_fields(PC.reference_candidates(SOURCES, [skill_md]))


def test_a_citation_must_name_the_whole_path() -> None:
    assert uncited(
        "Read references/cited.md and (./references/rules.md).\n"
        "See ../beta/references/orphan.md and references/orphan.md.bak.\n"
        "Not citations: references/orphan.md/other, orphan.md, skills/alpha/references/orphan.md.\n"
    ) == ["- shared/orphan.md"]


def test_a_citation_ends_at_a_delimiter() -> None:
    assert uncited(
        "Read references/cited.md: and references/rules.md#rules.\n"
        "Not citations: references/orphan.md+backup, references/orphan.md~, x+references/orphan.md.\n"
    ) == ["- shared/orphan.md"]


@pytest.mark.parametrize(
    "form",
    [
        '"Read references/cited.md."',
        "(see references/cited.md.)",
        "[the rules](references/cited.md#merge).",
        "`references/cited.md`,",
        "'references/cited.md'.",
        "**references/cited.md**:",
        "| references/cited.md |",
        "<references/cited.md>",
        "references/cited.md?)",
    ],
)
def test_common_citation_forms_count(form: str) -> None:
    assert uncited(f"Rules: {form} Also (references/rules.md).\n") == ["- shared/orphan.md"]


def test_a_closing_backtick_or_bracket_ends_a_citation_before_prose() -> None:
    assert uncited(
        "Follow `references/cited.md`’s merge rules and [the rules](references/rules.md)'s list.\n"
    ) == ["- shared/orphan.md"]


def test_punctuation_inside_a_file_name_ends_no_citation() -> None:
    assert uncited(
        "Read references/cited.md, then (references/rules.md).\n"
        "Not citations: references/orphan.md:backup.md, references/orphan.md,v2 and references/orphan.md!x.\n"
        "Nor: references/orphan.md::backup.md, archive/old.references/orphan.md and x:references/orphan.md.\n"
        "Nor: `references/orphan.md(backup).md` and references/orphan.md'v2.\n"
    ) == ["- shared/orphan.md"]
