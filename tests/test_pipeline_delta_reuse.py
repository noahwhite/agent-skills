"""SKL-411: the pre-PR gate re-gates on a delta base and reuses an identical tree.

AC1 delta base (--base at the last accepted head, or --delta resolving it from the run store),
AC2 tree identity and reuse of an accepted sweep/hunt, AC3 the reuse reporting and the exit-13
rules, AC4 the stand-in-agent tests (including the hostile git config), and AC7 deterministic
dossier input.

Every test drives the real script with fake agents in a throwaway repository.

Speed: the expensive states (a repository, an accepted run, a run that reused it) are built once
per session as templates through conftest's `build_once`, shared by every xdist worker. A test that
runs the script works on its own copy of a template; a template is only ever read. The script keeps
no absolute path that a copy invalidates: the run store lives under the repository's git directory
and is keyed by commit ids, which the fixed dates make the same in every copy. For the same reason a
run built in one copy can be grafted into another copy's store.
"""

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "adversarial-review-pipeline" / "scripts" / "run-adversarial-pipeline.sh"
GOLDEN = ROOT / "tests" / "fixtures" / "delta_reuse" / "sweep-dossier.normalized.golden"

SPEC_TEXT = (
    "SKL-411 test spec - not real data\n\n"
    "A re-gate reviews only the delta since the last accepted head.\n"
)
REPORT = "REVIEW-RAN: yes\nreport\n"
NOT_A_REVIEW = "not a review\n"
NOT_SUPPLIED = "STORY-BASE: not supplied (reviewed range is relative to BASE only)"
MISS_NONE = "reuse: miss reason=no accepted run"
LAPSED = "reuse: miss reason=acceptance lapsed"
OMIT = "\0omit"  # a story_base value that leaves --story-base out even on a delta


# --- Throwaway repository and environment ---------------------------------------------------------

def _git(repo: Path, env: dict[str, str], *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, env=env, check=True,
                          capture_output=True, text=True).stdout.strip()


def fixed_env(root: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    """A deterministic environment: no user or system git config, fixed identity and dates."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("ADVERSARIAL_", "GIT_"))}
    runtime_tmp = root / "runtime-tmp"
    runtime_tmp.mkdir(parents=True, exist_ok=True)
    env.update({
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Fixture Author",
        "GIT_AUTHOR_EMAIL": "fixture@example.com",
        "GIT_AUTHOR_DATE": "2026-01-01T00:00:00+0000",
        "GIT_COMMITTER_NAME": "Fixture Author",
        "GIT_COMMITTER_EMAIL": "fixture@example.com",
        "GIT_COMMITTER_DATE": "2026-01-01T00:00:00+0000",
        "COLUMNS": "80",
        "LC_ALL": "C",
        "TZ": "UTC",
        "TMPDIR": str(runtime_tmp),
    })
    env.update(extra or {})
    return env


def init_repo(repo: Path, env: dict[str, str]) -> None:
    repo.mkdir()
    _git(repo, env, "init", "-q", "--initial-branch=main")
    _git(repo, env, "config", "core.autocrlf", "false")
    _git(repo, env, "config", "commit.gpgsign", "false")


def commit_all(repo: Path, env: dict[str, str], message: str) -> str:
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", message)
    return _git(repo, env, "rev-parse", "HEAD")


def run_script(*args: str, env: dict[str, str], timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True,
                          env=env, cwd=str(ROOT), timeout=timeout)


def ok(result: subprocess.CompletedProcess) -> subprocess.CompletedProcess:
    assert result.returncode == 0, result.stdout + result.stderr
    return result


class Gate:
    """One throwaway root: `repo`, `session-scratch`, `spec.txt`, and the script run against them."""

    def __init__(self, root: Path, env: dict[str, str] | None = None):
        self.root = root
        self.repo = root / "repo"
        self.scratch = root / "session-scratch"
        self.spec = root / "spec.txt"
        self.env = env if env is not None else fixed_env(root)
        self.store = self.repo / ".git" / "adversarial-pipeline"

    def with_env(self, **extra: str) -> "Gate":
        return Gate(self.root, dict(self.env, **extra))

    # git
    def git(self, *args: str) -> str:
        return _git(self.repo, self.env, *args)

    def sha(self, ref: str = "HEAD") -> str:
        return self.git("rev-parse", f"{ref}^{{commit}}")

    def commit_change(self, body: str, path: str = "tracked.txt") -> str:
        (self.repo / path).write_text(body)
        return commit_all(self.repo, self.env, "change")

    def commit_empty(self, date: str = "2026-01-02T00:00:00+0000") -> str:
        """A new head with the same tree: a reuse source at the identical tree. Its committer date
        is later than the fixture's, so the newest of several identical-tree donors is well defined."""
        _git(self.repo, dict(self.env, GIT_COMMITTER_DATE=date),
             "commit", "-q", "--allow-empty", "-m", "same tree")
        return self.sha()

    def write_spec(self, text: str = SPEC_TEXT) -> None:
        self.spec.write_text(text)

    # the run store
    def run_dir(self, base: str = "base", head: str = "HEAD") -> Path:
        return self.store / "runs" / f"{self.sha(base)}-{self.sha(head)}"

    def runs(self) -> list[str]:
        runs = self.store / "runs"
        return sorted(p.name for p in runs.iterdir()) if runs.exists() else []

    def store_listing(self) -> list[str]:
        # A retained arbitration copy is named by its UTC time; that part is not about the run.
        return sorted(re.sub(r"round-\d{8}T\d{6}Z-", "round-<time>-", str(p.relative_to(self.store)))
                      for p in self.store.rglob("*"))

    def identity(self, base_ref: str = "base", head_ref: str = "HEAD") -> str:
        merge_base = self.git("merge-base", base_ref, head_ref)
        merge_tree = self.git("rev-parse", f"{merge_base}^{{tree}}")
        head_tree = self.git("rev-parse", f"{head_ref}^{{tree}}")
        return f"{merge_tree}-{head_tree}-{hashlib.sha256(self.spec.read_bytes()).hexdigest()}"

    # agents
    def marker(self, name: str) -> Path:
        return self.scratch / f"{name}.launched"

    def dossier_copy(self, name: str) -> Path:
        return self.root / "dossiers" / f"{name}.md"

    def agent(self, name: str, text: str = REPORT, capture: bool = False) -> str:
        """Writes the report and records that it ran, so a reuse that skipped it is observable.
        With `capture`, it also keeps the dossier it was given on stdin."""
        keep = ""
        if capture:
            self.dossier_copy(name).parent.mkdir(exist_ok=True)
            keep = f"cat > {shlex.quote(str(self.dossier_copy(name)))}; "
        return (f"touch {shlex.quote(str(self.marker(name)))}; {keep}"
                f"printf %s {shlex.quote(text)} > {{output_file}}")

    # the script
    @staticmethod
    def _base_args(base: str | None, delta: bool, story_base: str | None) -> list[str]:
        """--delta requires --story-base, so a delta defaults it to `base`; OMIT leaves it out."""
        if delta:
            args, story_base = ["--delta"], ("base" if story_base is None else story_base)
        else:
            args = ["--base", base]
        if story_base is not None and story_base is not OMIT:
            args += ["--story-base", story_base]
        return args

    def preflight(self, base: str | None = "base", delta: bool = False,
                  story_base: str | None = None) -> subprocess.CompletedProcess:
        return run_script("preflight", "--full-suite", "off", "--repo", str(self.repo),
                          "--spec", str(self.spec), "--scratch", str(self.scratch),
                          *self._base_args(base, delta, story_base), env=self.env)

    def run_phase(self, phase: str, name: str, base: str | None = "base", delta: bool = False,
                  story_base: str | None = None, no_sweep: bool = False, text: str = REPORT,
                  capture: bool = False) -> subprocess.CompletedProcess:
        """`run <phase>` with the stand-in agent named `name` (its marker is `marker(name)`)."""
        args = ["run", phase, "--repo", str(self.repo), "--scratch", str(self.scratch),
                "--agent-cmd", self.agent(name, text, capture), "--model", "test/model",
                "--spec", str(self.spec)]
        if phase == "arbitrate":
            args += ["--agent", "Test Arbiter"]
        if no_sweep:
            args += ["--no-sweep"]
        return run_script(*args, *self._base_args(base, delta, story_base), env=self.env)

    def dossier(self, base: str | None = "base", delta: bool = False,
                story_base: str | None = None, phase: str = "sweep") -> str:
        """The dossier `dossier <phase>` writes for that phase's agent, without launching it."""
        result = ok(run_script("dossier", phase, "--repo", str(self.repo), "--spec", str(self.spec),
                               "--scratch", str(self.scratch),
                               *self._base_args(base, delta, story_base), env=self.env))
        return Path(result.stdout.strip().splitlines()[-1]).read_text()

    def paths(self, base: str | None = "base", delta: bool = False,
              story_base: str | None = None) -> subprocess.CompletedProcess:
        return run_script("paths", "--repo", str(self.repo), "--spec", str(self.spec),
                          *self._base_args(base, delta, story_base), env=self.env)

    def accept_without_sweep(self, base: str, tag: str) -> Path:
        """An accepted run at HEAD in the --no-sweep mode: preflight, hunt, arbitrate."""
        ok(self.preflight(base))
        ok(self.run_phase("hunt", f"{tag}-hunt", base, no_sweep=True))
        ok(self.run_phase("arbitrate", f"{tag}-arbitrate", base, no_sweep=True))
        return self.run_dir(base)

    def graft(self, donor: "Gate") -> None:
        """Adds the donor's runs and retained arbitration rounds to this store. The donor was built
        from the same commits, so its runs name commits this repository has."""
        for part in ("runs", "arbitration-rounds"):
            if (donor.store / part).exists():
                shutil.copytree(donor.store / part, self.store / part, dirs_exist_ok=True)

    # what a template's own script runs printed, kept for the tests that assert on them
    def keep(self, name: str, result: subprocess.CompletedProcess) -> subprocess.CompletedProcess:
        path = self.root / "kept.json"
        kept = json.loads(path.read_text()) if path.exists() else {}
        kept[name] = {"returncode": result.returncode, "stdout": result.stdout, "stderr": result.stderr}
        path.write_text(json.dumps(kept))
        return result

    def kept(self, name: str) -> SimpleNamespace:
        return SimpleNamespace(**json.loads((self.root / "kept.json").read_text())[name])


def header_lines(dossier: str) -> list[str]:
    """The story-base, delta-base and reviewed-range header lines, in order."""
    return [line for line in dossier.splitlines()
            if line.startswith(("STORY-BASE: ", "DELTA-BASE: ", "REVIEWED RANGE: "))]


def one_reuse_line(stderr: str) -> str:
    lines = [line for line in stderr.splitlines() if line.startswith("reuse: ")]
    assert len(lines) == 1, f"expected exactly one reuse line, got {lines}\n{stderr}"
    return lines[0]


def paths_fields(stdout: str) -> dict[str, str]:
    """`paths` output as {first word: rest of the line} for its one-per-name lines."""
    return dict(line.split(" ", 1) for line in stdout.splitlines()
                if " " in line and not line.startswith("reused "))


def delta_run_name(gate: Gate) -> str:
    """The run directory `paths --delta` resolves, named <delta base>-<head>."""
    listed = ok(gate.paths(delta=True))
    return Path(paths_fields(listed.stdout)["run"]).name


# --- Templates: each state is built once per session and copied per test ---------------------------
#
#   fresh     base A (tag `base`) -> M (tag `mid`) -> head B, and the spec
#   pre       fresh + a PASS preflight for A..B
#   swept     pre + the sweep
#   accepted  swept + hunt + arbitrate: the accepted run A-B (every phase's dossier is kept)
#   regate    accepted + an empty commit E + the preflight for A..E
#   reused    regate + sweep and hunt, both reused from A-B
#   chained   reused + arbitrate: the accepted run A-E, whose sweep and hunt came from A-B
#   attempt   fresh + a run M-B in the --no-sweep mode that got as far as a failed arbitration
#   second    attempt + a passing arbitration: the accepted run M-B, and no run A-B
#
# `attempt` and `second` hold only the run M-B, so they build beside the A-B chain, not after it;
# a test grafts that run into its copy of `accepted` to get both runs at the one head B.

def _build_fresh(g: Gate) -> None:
    init_repo(g.repo, g.env)
    g.scratch.mkdir()
    (g.repo / "tracked.txt").write_text("one\n")
    commit_all(g.repo, g.env, "base")
    g.git("tag", "base")
    (g.repo / "mid.txt").write_text("mid\n")
    commit_all(g.repo, g.env, "mid")
    g.git("tag", "mid")
    (g.repo / "tracked.txt").write_text("two\n")
    (g.repo / "café.txt").write_text("accented\n")   # a path core.quotePath would quote
    commit_all(g.repo, g.env, "head")
    g.write_spec()


def _build_pre(g: Gate) -> None:
    ok(g.keep("preflight", g.preflight()))


def _build_swept(g: Gate) -> None:
    ok(g.keep("sweep", g.run_phase("sweep", "producing-sweep", capture=True)))


def _build_accepted(g: Gate) -> None:
    ok(g.keep("hunt", g.run_phase("hunt", "producing-hunt", capture=True)))
    ok(g.keep("arbitrate", g.run_phase("arbitrate", "producing-arbitrate", capture=True)))


def _build_regate(g: Gate) -> None:
    g.commit_empty()
    ok(g.keep("regate-preflight", g.preflight()))


def _build_reused(g: Gate) -> None:
    ok(g.keep("regate-sweep", g.run_phase("sweep", "regate-sweep")))
    ok(g.keep("regate-hunt", g.run_phase("hunt", "regate-hunt")))


def _build_chained(g: Gate) -> None:
    ok(g.keep("regate-arbitrate", g.run_phase("arbitrate", "regate-arbitrate")))


def _build_attempt(g: Gate) -> None:
    ok(g.preflight("mid"))
    ok(g.run_phase("hunt", "second-hunt", base="mid", no_sweep=True))
    failed = g.run_phase("arbitrate", "failed-arbitrate", base="mid", no_sweep=True, text=NOT_A_REVIEW)
    assert failed.returncode != 0, failed.stdout + failed.stderr


def _build_second(g: Gate) -> None:
    ok(g.run_phase("arbitrate", "second-arbitrate", base="mid", no_sweep=True))


TEMPLATES = {
    "fresh": (None, _build_fresh),
    "pre": ("fresh", _build_pre),
    "swept": ("pre", _build_swept),
    "accepted": ("swept", _build_accepted),
    "regate": ("accepted", _build_regate),
    "reused": ("regate", _build_reused),
    "chained": ("reused", _build_chained),
    "attempt": ("fresh", _build_attempt),
    "second": ("attempt", _build_second),
}


def build_template(build_once, name: str) -> Path:
    """The template's root, built at most once per session, on a copy of its parent template."""
    parent, builder = TEMPLATES[name]

    def build(root: Path) -> None:
        if parent is not None:
            shutil.copytree(build_template(build_once, parent), root, symlinks=True,
                            dirs_exist_ok=True)
        builder(Gate(root))

    return build_once(f"delta-reuse-{name}", build)


@pytest.fixture
def template(build_once):
    """template(name) -> a Gate on the shared template itself. Read its files; never run on it."""
    return lambda name: Gate(build_template(build_once, name))


@pytest.fixture
def gate_from(build_once, tmp_path):
    """gate_from(name) -> a Gate on this test's own copy of the template; with `graft`, the copy's
    store also holds the runs of that other template."""
    def make(name: str, graft: str | None = None) -> Gate:
        gate = Gate(shutil.copytree(build_template(build_once, name), tmp_path / name, symlinks=True))
        if graft is not None:
            gate.graft(Gate(build_template(build_once, graft)))
        return gate
    return make


# --- AC1: delta base ------------------------------------------------------------------------------

def test_delta_without_an_accepted_run_exits_12_and_creates_no_run(gate_from):
    gate = gate_from("fresh")
    result = gate.paths(delta=True)
    assert result.returncode == 12, result.stdout + result.stderr
    assert "--delta" in result.stderr and "--story-base" not in result.stderr, result.stderr
    assert gate.runs() == []


def test_delta_skips_a_run_that_is_not_accepted_now(gate_from):
    """A run stamped for this spec is a delta base only while its arbitration is accepted. A gate in
    progress at HEAD (sweep and hunt done, no arbitration) is passed over for the accepted run
    behind it, and a store whose only run lost its acceptance exits 12."""
    in_progress = gate_from("reused")
    head_b, head_e = in_progress.sha("HEAD~1"), in_progress.sha()
    assert (in_progress.run_dir() / "phase2-hunt.md.stamp").exists()
    assert delta_run_name(in_progress) == f"{head_b}-{head_e}"
    lapsed = gate_from("accepted")
    (lapsed.run_dir() / "phase0-preflight.md.stamp").unlink()
    before = lapsed.store_listing()
    result = lapsed.paths(delta=True)
    assert result.returncode == 12, result.stdout + result.stderr
    assert lapsed.store_listing() == before


def test_delta_and_base_together_are_a_usage_error(gate_from):
    """--base and --delta are mutually exclusive on every command, in either order, before any run state."""
    gate = gate_from("fresh")
    agent = gate.agent("both")
    for pair in (["--base", "base", "--delta"], ["--delta", "--base", "base"]):
        for args in (["preflight", "--full-suite", "off", "--scratch", str(gate.scratch)],
                     ["run", "sweep", "--scratch", str(gate.scratch), "--agent-cmd", agent,
                      "--model", "test/model"],
                     ["paths"]):
            result = run_script(*args, "--repo", str(gate.repo), *pair, "--story-base", "base",
                                env=gate.env)
            assert result.returncode == 2, result.stdout + result.stderr
            assert "--base" in result.stderr and "--delta" in result.stderr, result.stderr
    assert not gate.marker("both").exists()
    assert gate.runs() == []


def test_delta_refuses_a_missing_or_unresolvable_story_base_before_any_run_state(gate_from):
    """The script never infers a story base. --delta without one refuses on every command, and a
    story base that does not exist, or shares no history with HEAD, refuses for --delta and --base
    alike. An accepted run exists at HEAD, so the delta base itself would resolve."""
    gate = gate_from("accepted")
    before = gate.store_listing()
    for result in (gate.preflight(delta=True, story_base=OMIT),
                   gate.run_phase("sweep", "refused", delta=True, story_base=OMIT),
                   gate.paths(delta=True, story_base=OMIT)):
        assert result.returncode == 12, result.stdout + result.stderr
        assert "--story-base" in result.stderr, result.stderr
    unrelated = gate.git("commit-tree", gate.git("rev-parse", "HEAD^{tree}"), "-m", "unrelated root")
    for story_base in ("origin/no-such-branch", unrelated):
        for mode in ({"delta": True}, {"base": "base"}):
            for result in (gate.preflight(story_base=story_base, **mode),
                           gate.run_phase("sweep", "refused", story_base=story_base, **mode)):
                assert result.returncode == 12, result.stdout + result.stderr
                assert story_base in result.stderr, result.stderr
    assert not gate.marker("refused").exists()
    assert gate.store_listing() == before


def test_delta_takes_the_most_descendant_accepted_ancestor_of_head(gate_from):
    """Two accepted runs, A-B and A-E, E a descendant of B. From a head on E the delta base is E; an
    explicit older base is still honoured; from a head that leaves E aside, E is not an ancestor and
    B is the base."""
    gate = gate_from("chained")
    base_a, head_b, head_e = gate.sha("base"), gate.sha("HEAD~1"), gate.sha()
    assert gate.runs() == sorted([f"{base_a}-{head_b}", f"{base_a}-{head_e}"])
    head_f = gate.commit_change("four\n")
    assert delta_run_name(gate) == f"{head_e}-{head_f}"
    # --base at the older accepted head reviews that range, whatever the store's newest run is.
    ok(gate.preflight(base=head_b, story_base="base"))
    assert header_lines(gate.dossier(base=head_b, story_base="base")) == [
        f"STORY-BASE: base {base_a}", f"DELTA-BASE: {head_b} {head_b}",
        f"REVIEWED RANGE: {head_b}...{head_f}"]
    gate.git("checkout", "-q", "--detach", head_b)
    head_x = gate.commit_change("beside E\n", path="side.txt")
    assert delta_run_name(gate) == f"{head_b}-{head_x}"


def test_another_storys_accepted_run_gives_neither_a_delta_base_nor_a_story_base(gate_from):
    """--delta matches runs by spec, so another spec (or none) finds no run; and a first gate whose
    base is another story's accepted head still says no story base was supplied."""
    gate = gate_from("accepted")
    head_b = gate.sha()
    gate.write_spec("another story\n")
    head_c = gate.commit_change("three\n")
    before = gate.store_listing()
    assert gate.paths(delta=True).returncode == 12
    spec_less = run_script("preflight", "--full-suite", "off", "--repo", str(gate.repo), "--delta",
                           "--story-base", "base", "--scratch", str(gate.scratch), env=gate.env)
    assert spec_less.returncode == 12, spec_less.stdout + spec_less.stderr
    assert gate.store_listing() == before
    ok(gate.preflight(base=head_b))
    assert header_lines(gate.dossier(base=head_b)) == [
        NOT_SUPPLIED, f"DELTA-BASE: {head_b} {head_b}", f"REVIEWED RANGE: {head_b}...{head_c}"]


def test_a_delta_dossier_names_both_bases_and_reviews_only_the_delta_range(gate_from):
    """A delta whose story base (a remote-tracking branch at M) is older than its delta base: the
    header names both and the diff is the delta range only. --delta and an explicit --base at the
    accepted head give the same header."""
    gate = gate_from("accepted")
    mid, head_b = gate.sha("mid"), gate.sha()
    gate.git("update-ref", "refs/remotes/origin/integration", mid)
    head_c = gate.commit_change("three\n")
    ok(gate.preflight(delta=True, story_base="origin/integration"))
    expected = [f"STORY-BASE: origin/integration {mid}", f"DELTA-BASE: {head_b} {head_b}",
                f"REVIEWED RANGE: {head_b}...{head_c}"]
    dossier = gate.dossier(delta=True, story_base="origin/integration")
    assert header_lines(dossier) == expected, dossier
    assert f"BASE: {head_b} {head_b}" in dossier, dossier
    diff = dossier.split("===== DIFF (", 1)[1]
    assert "-two" in diff and "+three" in diff and "-one" not in diff and "+mid" not in diff, diff
    assert header_lines(gate.dossier(base=head_b, story_base="origin/integration")) == expected
    # The story base is never stored: no run shape leaves a file about it.
    assert not [n for n in gate.store_listing() if re.search(r"story|provenance", n, re.I)]


def test_delta_at_an_accepted_current_head_takes_that_head_as_the_base(gate_from):
    """HEAD is its own ancestor, so an accepted run at HEAD makes HEAD the delta base (AC1)."""
    gate = gate_from("accepted")
    base_a, head = gate.sha("base"), gate.sha()
    assert delta_run_name(gate) == gate.run_dir(head).name
    ok(gate.preflight(delta=True))
    assert header_lines(gate.dossier(delta=True)) == [
        f"STORY-BASE: base {base_a}", f"DELTA-BASE: {head} {head}", f"REVIEWED RANGE: {head}...{head}"]


def test_a_first_gate_header_says_the_story_base_was_not_supplied(template):
    """A first gate without --story-base never claims a story base, in the sweep's dossier or the
    arbiter's: the range is relative to BASE."""
    gate = template("accepted")
    base_a, head_b = gate.sha("base"), gate.sha()
    for phase in ("sweep", "arbitrate"):
        dossier = gate.dossier_copy(f"producing-{phase}").read_text()
        assert header_lines(dossier) == [
            NOT_SUPPLIED, f"DELTA-BASE: base {base_a}", f"REVIEWED RANGE: {base_a}...{head_b}"], dossier
        assert "tracked.txt" in dossier.split("===== BLUEPRINT", 1)[1], dossier


def test_a_story_base_is_named_as_given_with_its_merge_base(gate_from):
    """--story-base is provenance: the header names the ref as given and its merge base with HEAD,
    the reviewed range stays BASE...HEAD, and the run store holds nothing about it."""
    gate = gate_from("fresh")
    base_a, head_b = gate.sha("base"), gate.sha()
    # A ref HEAD does not contain: an integration tip that moved on after the branch forked.
    tip = gate.git("commit-tree", gate.git("rev-parse", "base^{tree}"), "-p", base_a, "-m", "moved on")
    shapes = {
        # name: (--base, --story-base, the story base's merge base with HEAD)
        "the run's own base": ("base", "base", base_a),
        "a commit other than the base": ("base", head_b, head_b),
        "a ref HEAD does not contain": ("base", tip, base_a),
        # the documented first gate: --base <tip> --story-base <tip>
        "the moved tip as both bases": (tip, tip, base_a),
    }
    for shape, (base, story_base, fork) in shapes.items():
        ok(gate.preflight(base=base, story_base=story_base))
        delta_base, range_base = (f"{tip} {tip}", tip) if base == tip else (f"base {base_a}", base_a)
        assert header_lines(gate.dossier(base=base, story_base=story_base)) == [
            f"STORY-BASE: {story_base} {fork}", f"DELTA-BASE: {delta_base}",
            f"REVIEWED RANGE: {range_base}...{head_b}"], shape
    assert len(gate.runs()) == 2
    assert not [n for n in gate.store_listing() if re.search(r"story|provenance", n, re.I)]


def test_delta_with_two_accepted_runs_at_one_head_asks_git_once_for_that_head(gate_from):
    """A-B and M-B share head B: the delta base is B whichever run the tie-break names, and
    `paths --delta` checks that head's ancestry and date once, not once per run."""
    gate = gate_from("accepted", graft="second")
    head_b = gate.sha()
    head_c = gate.commit_change("three\n")
    assert gate.runs() == sorted(f"{gate.sha(base)}-{head_b}" for base in ("base", "mid"))
    shim = gate.root / "git-shim"
    shim.mkdir()
    log = gate.root / "git.log"
    real_git = shutil.which("git", path=gate.env["PATH"])
    (shim / "git").write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> {log}\nexec {real_git} "$@"\n')
    (shim / "git").chmod(0o755)
    counted = gate.with_env(PATH=f"{shim}:{gate.env['PATH']}")
    assert delta_run_name(counted) == f"{head_b}-{head_c}"
    calls = log.read_text().splitlines()
    assert sum("merge-base --is-ancestor" in c for c in calls) == 1, calls
    assert sum(c.startswith("show -s") for c in calls) <= 1, calls


def test_delta_breaks_a_divergent_maximal_tie_on_committer_date(gate_from):
    """Accepted heads B then E on one line, and P beside them: committed between the two, accepted
    last, its run directory sorting before both or after both. HEAD merges P with B, then with E.
    The later committer date wins both times, once with the name order and once against it, so
    neither the name order nor its reverse nor the earlier date gives both answers."""
    gate = gate_from("chained")
    head_b, head_e = gate.sha("HEAD~1"), gate.sha()
    low, high = sorted((head_b, head_e))
    tree = gate.git("rev-parse", "base^{tree}")
    between = dict(gate.env, GIT_COMMITTER_DATE="2026-01-01T12:00:00+0000")
    side = next(sha for sha in (_git(gate.repo, between, "commit-tree", tree, "-p", "base", "-m", f"p{n}")
                                for n in range(256)) if not low < sha < high)
    gate.git("checkout", "-q", "--detach", side)
    assert gate.accept_without_sweep("base", "side").name.endswith(side)
    for other, later in ((head_b, side), (head_e, head_e)):
        merge = gate.git("commit-tree", f"{other}^{{tree}}", "-p", other, "-p", side, "-m", "merge")
        gate.git("checkout", "-q", "--detach", merge)
        assert delta_run_name(gate) == f"{later}-{merge}"


# --- AC2 / AC3: identity, reuse, reporting, and the exit-13 rules ---------------------------------

def test_an_identical_tree_reuses_sweep_and_hunt_but_not_preflight_or_arbitrate(gate_from):
    """The re-gate at E (same tree as B): sweep and hunt are accepted from run A-B without
    launching an agent, the preflight and the arbitration always run, and each phase prints
    exactly one reuse line that `paths` then counts."""
    gate = gate_from("chained")
    producing, local = gate.run_dir("base", "HEAD~1"), gate.run_dir()
    identity = gate.identity()
    hit = f"reuse: hit {identity} from run {producing.name}"
    assert one_reuse_line(gate.kept("regate-preflight").stderr) == MISS_NONE
    for phase, artifact in (("sweep", "phase1-sweep.md"), ("hunt", "phase2-hunt.md")):
        assert one_reuse_line(gate.kept(f"regate-{phase}").stderr) == hit
        assert not gate.marker(f"regate-{phase}").exists(), f"the {phase} agent was launched"
        assert (local / artifact).read_bytes() == (producing / artifact).read_bytes()
        stamp = (local / f"{artifact}.stamp").read_text()
        assert f"reused={identity}\n" in stamp and f"reused_run={producing.name}\n" in stamp, stamp
    assert gate.marker("regate-arbitrate").exists(), "arbitrate was reused; it must always launch"
    assert one_reuse_line(gate.kept("regate-arbitrate").stderr) == MISS_NONE
    listed = ok(gate.paths()).stdout
    fields = paths_fields(listed)
    assert Path(fields["sweep"]) == local / "phase1-sweep.md", listed
    assert f"reused sweep {identity} {producing.name}\n" in listed, listed
    assert f"reused hunt {identity} {producing.name}\n" in listed, listed
    assert (fields["reuse_hits"], fields["reuse_misses"]) == ("2", "2"), listed
    # The stamp of a launched phase carries no reuse provenance.
    assert "reused=" not in (producing / "phase1-sweep.md.stamp").read_text()


def test_a_fresh_run_reports_four_reuse_misses(gate_from):
    gate = gate_from("accepted")
    for phase in ("preflight", "sweep", "hunt", "arbitrate"):
        assert one_reuse_line(gate.kept(phase).stderr) == MISS_NONE
    fields = paths_fields(ok(gate.paths()).stdout)
    assert (fields["reuse_hits"], fields["reuse_misses"]) == ("0", "4"), fields


def test_a_one_byte_difference_does_not_reuse(gate_from):
    gate = gate_from("accepted")
    gate.commit_change("twO\n")
    pre = ok(gate.preflight())
    assert one_reuse_line(pre.stderr) == MISS_NONE
    sweep = ok(gate.run_phase("sweep", "changed"))
    assert gate.marker("changed").exists(), "the sweep agent was not launched for a changed tree"
    assert one_reuse_line(sweep.stderr) == "reuse: miss reason=identity mismatch"
    assert "reused=" not in (gate.run_dir() / "phase1-sweep.md.stamp").read_text()


def test_a_producer_accepted_for_another_spec_is_a_spec_mismatch_not_a_lapse(gate_from):
    """An acceptance for spec A is neither reused nor borrowed as a lapse for spec B on the same trees."""
    gate = gate_from("accepted")
    gate.write_spec("spec two\n")
    gate.commit_empty()
    ok(gate.preflight())
    sweep = ok(gate.run_phase("sweep", "other-spec"))
    assert gate.marker("other-spec").exists(), "a producer accepted for another spec blocked a fresh sweep"
    assert one_reuse_line(sweep.stderr) == "reuse: miss reason=spec mismatch"


def lapse_by_losing_the_preflight_stamp(gate: Gate, producing: Path) -> None:
    (producing / "phase0-preflight.md.stamp").unlink()


def lapse_by_losing_the_preflight_stamp_and_the_acceptance_log(gate: Gate, producing: Path) -> None:
    """A run from before the acceptance log: its retained arbitration round still proves it was accepted."""
    (producing / "phase0-preflight.md.stamp").unlink()
    (producing / "arbitrate.accepted.log").unlink()


def lapse_by_a_failed_arbitrate_rerun(gate: Gate, producing: Path) -> None:
    """The append-only acceptance log survives a destructive arbitrate re-run."""
    failed = gate.run_phase("arbitrate", "repeat-arbitrate", text=NOT_A_REVIEW)
    assert failed.returncode != 0, failed.stdout + failed.stderr
    assert not (producing / "phase3-arbitration.md.stamp").exists()
    assert (producing / "arbitrate.accepted.log").exists()


def lapse_by_a_preflight_rerun(gate: Gate, producing: Path) -> None:
    """A preflight re-run discards the live model stamps; the acceptance log still proves a lapse."""
    ok(gate.preflight())
    assert not (producing / "phase3-arbitration.md.stamp").exists()
    assert (producing / "arbitrate.accepted.log").exists()


def lapse_by_a_restamp_for_another_spec(gate: Gate, producing: Path) -> None:
    """Live stamps for another spec must not hide this spec's recorded acceptance."""
    gate.write_spec("spec two\n")
    ok(gate.preflight())
    ok(gate.run_phase("sweep", "other-spec-sweep"))
    gate.write_spec()


@pytest.mark.parametrize("lapse", [
    lapse_by_losing_the_preflight_stamp,
    lapse_by_losing_the_preflight_stamp_and_the_acceptance_log,
    lapse_by_a_failed_arbitrate_rerun,
    lapse_by_a_preflight_rerun,
    lapse_by_a_restamp_for_another_spec,
], ids=lambda f: f.__name__.removeprefix("lapse_by_"))
def test_reuse_refuses_at_exit_13_when_the_producing_run_no_longer_accepts(gate_from, lapse):
    """A producer that was accepted once and no longer is must refuse the re-gate, not launch."""
    gate = gate_from("regate")
    producing, regate_head = gate.run_dir("base", "HEAD~1"), gate.sha()
    gate.git("checkout", "-q", "--detach", "HEAD~1")
    lapse(gate, producing)
    gate.git("checkout", "-q", "--detach", regate_head)
    result = gate.run_phase("sweep", "regate-sweep")
    assert result.returncode == 13, result.stdout + result.stderr
    assert one_reuse_line(result.stderr) == LAPSED
    assert producing.name in result.stderr, result.stderr
    assert not gate.marker("regate-sweep").exists()
    # A refused reuse leaves no provenance that `paths` could report as a hit.
    listed = ok(gate.paths()).stdout
    assert "reused sweep" not in listed and paths_fields(listed)["reuse_hits"] == "0", listed


def test_a_retry_refused_over_a_lapsed_donor_leaves_no_local_sweep_to_record(gate_from):
    """A sweep launched fresh, with a report of its own, before an identical-tree donor appeared. The
    donor's hunt verified the donor's sweep report, not this one, so the hunt launches. Once the
    donor lapses, a sweep retry is refused and must not leave the earlier local report acceptable
    to `record sweep`."""
    gate = gate_from("regate")
    donor = gate.run_dir("base", "HEAD~1")
    aside = gate.root / "donor-not-there-yet"
    donor.rename(aside)
    first = ok(gate.run_phase("sweep", "first-sweep", text=REPORT + "another reading\n"))
    assert gate.marker("first-sweep").exists() and one_reuse_line(first.stderr) == MISS_NONE
    # The donor with the same tree identity appears, accepted.
    aside.rename(donor)
    hunt = ok(gate.run_phase("hunt", "own-hunt"))
    assert gate.marker("own-hunt").exists(), "a hunt that read another sweep report was reused"
    assert one_reuse_line(hunt.stderr) == MISS_NONE
    (donor / "phase0-preflight.md.stamp").unlink()
    retry = gate.run_phase("sweep", "retry-sweep")
    assert retry.returncode == 13, retry.stdout + retry.stderr
    assert one_reuse_line(retry.stderr) == LAPSED
    recorded = run_script("record", "sweep", "--repo", str(gate.repo), "--base", "base",
                          "--spec", str(gate.spec), env=gate.env)
    assert recorded.returncode == 15, recorded.stdout + recorded.stderr


def test_a_hit_blocked_by_this_runs_own_predecessor_is_a_miss_at_exit_13(gate_from):
    """A matching donor this run cannot use yet is refused without counting a hit: a sweep with no
    local preflight, and a hunt with no local sweep."""
    gate = gate_from("accepted")
    gate.commit_empty()
    sweep = gate.run_phase("sweep", "blocked-sweep")
    assert sweep.returncode == 13, sweep.stdout + sweep.stderr
    assert one_reuse_line(sweep.stderr) == MISS_NONE
    ok(gate.preflight())
    hunt = gate.run_phase("hunt", "blocked-hunt")
    assert hunt.returncode == 13, hunt.stdout + hunt.stderr
    assert one_reuse_line(hunt.stderr) == MISS_NONE
    assert not gate.marker("blocked-sweep").exists() and not gate.marker("blocked-hunt").exists()
    listed = ok(gate.paths()).stdout
    assert "reused " not in listed and paths_fields(listed)["reuse_hits"] == "0", listed


def test_a_no_sweep_hunt_is_not_reused_into_a_sweep_run(gate_from):
    """Run M-B was accepted in the --no-sweep mode. A re-gate at B's tree with the sweep enabled
    launches both phases: that run has no sweep to give, and its hunt read no sweep report."""
    gate = gate_from("accepted", graft="second")
    assert (gate.run_dir("mid") / "arbitrate.accepted.log").exists()
    gate.commit_empty()
    ok(gate.preflight(base="mid"))
    for phase in ("sweep", "hunt"):
        result = ok(gate.run_phase(phase, f"regate-{phase}", base="mid"))
        assert gate.marker(f"regate-{phase}").exists(), f"a no-sweep run's {phase} was reused"
        assert one_reuse_line(result.stderr).startswith("reuse: miss reason="), result.stderr


def test_a_sweep_backed_hunt_is_not_reused_into_a_no_sweep_run(gate_from):
    """The converse: run A-B's hunt read a sweep report, so a --no-sweep re-gate launches its own."""
    gate = gate_from("regate")
    result = ok(gate.run_phase("hunt", "own-hunt", no_sweep=True))
    assert gate.marker("own-hunt").exists(), "a sweep-backed hunt was reused into a --no-sweep run"
    assert one_reuse_line(result.stderr) == MISS_NONE


def break_by_losing_the_producers_preflight_stamp(local: Path, producing: Path) -> None:
    (producing / "phase0-preflight.md.stamp").unlink()


def break_by_losing_the_producers_arbitration_stamp(local: Path, producing: Path) -> None:
    (producing / "phase3-arbitration.md.stamp").unlink()


def break_by_losing_the_producing_run(local: Path, producing: Path) -> None:
    producing.rename(producing.with_name("gone"))


def break_by_recording_another_identity(local: Path, producing: Path) -> None:
    """The provenance file and the stamp are edited together, so the stamp still matches it; the
    identity is checked against the producer's own trees and spec."""
    for name in ("sweep.reuse", "phase1-sweep.md.stamp"):
        text = (local / name).read_text()
        forged = re.sub(r"^((?:identity|reused)=.*-)[0-9a-f]{64}$", r"\g<1>" + "0" * 64, text, flags=re.M)
        assert forged != text, text
        (local / name).write_text(forged)


@pytest.mark.parametrize("break_it", [
    break_by_losing_the_producers_preflight_stamp,
    break_by_losing_the_producers_arbitration_stamp,
    break_by_losing_the_producing_run,
    break_by_recording_another_identity,
], ids=lambda f: f.__name__.removeprefix("break_by_"))
def test_a_reused_phase_refuses_when_its_producer_no_longer_backs_it(gate_from, break_it):
    """Losing the producer's preflight, only its arbitration, or the whole producing run, or
    recording an identity the producer does not have, un-accepts the phases copied from it."""
    gate = gate_from("reused")
    producing = gate.run_dir("base", "HEAD~1")
    break_it(gate.run_dir(), producing)
    result = gate.run_phase("arbitrate", "regate-arbitrate")
    assert result.returncode == 13, result.stdout + result.stderr
    assert producing.name in result.stderr, result.stderr
    assert not gate.marker("regate-arbitrate").exists()


def test_a_failed_reuse_install_reports_a_miss_and_exits_15(gate_from):
    """A copy that fails while installing a reused artifact still prints one reuse line, leaves no
    partial artifact, and exits 15."""
    gate = gate_from("regate")
    shim = gate.root / "shim"
    shim.mkdir()
    real_cp = shutil.which("cp", path=gate.env["PATH"])
    (shim / "cp").write_text(
        "#!/bin/sh\n"
        'for a in "$@"; do case "$a" in */phase1-sweep.md) echo "cp: forced failure" >&2; exit 1;; esac; done\n'
        f'exec {real_cp} "$@"\n'
    )
    (shim / "cp").chmod(0o755)
    result = gate.with_env(PATH=f"{shim}:{gate.env['PATH']}").run_phase("sweep", "sweep")
    assert result.returncode == 15, result.stdout + result.stderr
    assert one_reuse_line(result.stderr) == MISS_NONE
    assert not gate.marker("sweep").exists()
    assert not (gate.run_dir() / "phase1-sweep.md").exists()
    fields = paths_fields(ok(gate.paths()).stdout)
    # The preflight's miss and the sweep's: the failed install is counted, not dropped.
    assert (fields["reuse_hits"], fields["reuse_misses"]) == ("0", "2"), fields


def test_a_producer_that_depends_on_this_run_is_not_reused(gate_from, template):
    """Run A-E reused its sweep and hunt from A-B, so rerunning A-B must launch, not reuse A-E. The
    sweep it launches reads the bytes the first sweep read: a later invocation, in another root,
    with the session scratch already populated, gets the same dossier (AC7)."""
    gate = gate_from("chained")
    gate.git("checkout", "-q", "--detach", "HEAD~1")
    result = ok(gate.run_phase("sweep", "rerun-sweep", capture=True))
    assert gate.marker("rerun-sweep").exists(), "the rerun did not launch a fresh sweep"
    assert one_reuse_line(result.stderr).startswith("reuse: miss "), result.stderr
    first = template("accepted").dossier_copy("producing-sweep").read_bytes()
    assert gate.dossier_copy("rerun-sweep").read_bytes() == first


def test_a_two_hop_reuse_chain_follows_provenance(gate_from):
    """A third head reuses from the middle run A-E, which reused from A-B; breaking the far end of
    the chain un-accepts the consumer's copied sweep."""
    gate = gate_from("chained")
    producer, middle = gate.run_dir("base", "HEAD~1"), gate.run_dir()
    gate.commit_empty(date="2026-01-03T00:00:00+0000")
    ok(gate.preflight())
    ok(gate.run_phase("sweep", "third-sweep"))
    assert not gate.marker("third-sweep").exists()
    assert (middle / "sweep.reuse").read_text().splitlines()[1] == f"run={producer.name}"
    assert (gate.run_dir() / "sweep.reuse").read_text().splitlines()[1] == f"run={middle.name}"
    (producer / "phase0-preflight.md.stamp").unlink()
    result = gate.run_phase("hunt", "third-hunt")
    assert result.returncode == 13, result.stdout + result.stderr
    assert middle.name in result.stderr, result.stderr
    assert not gate.marker("third-hunt").exists()


def test_a_never_accepted_attempt_at_the_same_tree_does_not_block_a_fresh_phase(gate_from):
    """Run M-B gets as far as a failed arbitration while A-B, accepted, retains a round at B. A new
    head with M-B's tree identity must launch fresh, not treat M-B as lapsed."""
    gate = gate_from("accepted", graft="attempt")
    attempt = gate.run_dir("mid")
    assert (attempt / "phase2-hunt.md.stamp").exists()
    assert not (attempt / "arbitrate.accepted.log").exists()
    assert (gate.run_dir() / "arbitrate.accepted.log").exists()
    gate.commit_empty()
    ok(gate.preflight("mid"))
    hunt = ok(gate.run_phase("hunt", "fresh-hunt", base="mid", no_sweep=True))
    assert gate.marker("fresh-hunt").exists(), "a never-accepted attempt blocked a fresh hunt"
    assert one_reuse_line(hunt.stderr) == MISS_NONE


def test_sweep_still_runs_when_no_sweep_is_passed(gate_from):
    """Compatibility: a driver that passes --no-sweep uniformly may still run an explicit sweep."""
    gate = gate_from("pre")
    ok(gate.run_phase("sweep", "sweep", no_sweep=True))
    assert gate.marker("sweep").exists()


# --- AC7 / AC4: deterministic dossier input -------------------------------------------------------

def hostile_config(path: Path) -> Path:
    # diff.quotePath is the key the story names; core.quotePath is the key git actually reads.
    path.write_text(
        "[diff]\n\talgorithm = patience\n\tnoprefix = true\n\tquotePath = false\n\tcontext = 5\n"
        "[core]\n\tquotePath = false\n\tabbrev = 40\n"
    )
    return path


def test_hostile_git_config_leaves_every_dossier_unchanged(gate_from, template):
    """AC7: the same head gives every phase the same raw dossier bytes on two machines: distinct
    roots, one of them with a hostile git config."""
    default = template("accepted")
    gate = gate_from("accepted")
    gate = gate.with_env(GIT_CONFIG_GLOBAL=str(hostile_config(gate.root / "hostile.gitconfig")))
    # Writing a phase's dossier again discards the phases after it, so the last phase goes first.
    for phase in ("arbitrate", "hunt", "sweep"):
        expected = default.dossier_copy(f"producing-{phase}").read_text()
        assert gate.dossier(phase=phase) == expected, phase
        for root in (gate.root, default.root):
            assert str(root) not in expected, phase
    sweep = default.dossier_copy("producing-sweep").read_text()
    assert "\n+++ b/" in sweep.split("===== DIFF (", 1)[1]


def test_hostile_git_config_still_reuses_the_identical_tree(gate_from):
    """AC4: under the hostile config the identical tree still reuses, at the default-config identity."""
    gate = gate_from("regate")
    hit = f"reuse: hit {gate.identity()} from run {gate.run_dir('base', 'HEAD~1').name}"
    hostile = gate.with_env(GIT_CONFIG_GLOBAL=str(hostile_config(gate.root / "hostile.gitconfig")))
    result = ok(hostile.run_phase("sweep", "sweep"))
    assert not gate.marker("sweep").exists(), "the diff config stopped the identical-tree reuse"
    assert one_reuse_line(result.stderr) == hit


APP_BASE = (
    "def total(items):\n    ans = 0\n    for item in items:\n        ans += item\n"
    "    return ans\n\n\ndef label(x):\n    return 'value: ' + str(x)\n"
)
APP_HEAD = (
    "def total(items):\n    ans = 0\n    for item in items:\n        ans += item\n"
    "    return ans\n\n\ndef label(x):\n    return f'value: {x}'\n\n\ndef mean(items):\n"
    "    return total(items) / len(items)\n"
)


def sweep_dossier(repo: Path, root: Path, env: dict[str, str], spec_text: str = SPEC_TEXT):
    """`preflight` then `dossier sweep` for base...HEAD: the dossier path, and the dossier command's stderr."""
    scratch = root / "session-scratch"
    scratch.mkdir()
    spec = root / "spec.txt"
    spec.write_text(spec_text)
    ok(run_script("preflight", "--full-suite", "off", "--repo", str(repo), "--base", "base",
                  "--test-cmd", "true", "--scratch", str(scratch), env=env))
    result = ok(run_script("dossier", "sweep", "--repo", str(repo), "--base", "base",
                           "--spec", str(spec), "--scratch", str(scratch), env=env))
    return Path(result.stdout.strip().splitlines()[-1]), result.stderr


def test_only_committed_attributes_decide_how_the_embedded_diff_renders(tmp_path):
    """The head's own .gitattributes stay the attribute source. A user attributes file cannot hide
    a textual change, and the host's definition of a committed driver name cannot turn a text path
    binary, through the global config or either command-scope channel."""
    env = fixed_env(tmp_path)
    repo = tmp_path / "repo"
    init_repo(repo, env)
    (repo / "app.py").write_text(APP_BASE)       # committed: diff=evil, a driver only the host defines
    (repo / "plain.py").write_text("PLAIN = 1\n")  # no committed attribute
    (repo / "blob.txt").write_text("blob one\n")  # committed: -diff
    (repo / ".gitattributes").write_text("app.py diff=evil\nblob.txt -diff\n")
    commit_all(repo, env, "base")
    _git(repo, env, "tag", "base")
    (repo / "app.py").write_text(APP_HEAD)
    (repo / "plain.py").write_text("PLAIN = 2\n")
    (repo / "blob.txt").write_text("blob two\n")
    commit_all(repo, env, "head")
    # A user attributes file that would render the change binary, or leave it out as generated.
    user_attributes = "*.py -diff\nplain.py linguist-generated\n"
    attrs = tmp_path / "user-attributes"
    attrs.write_text(user_attributes)
    config = tmp_path / "host.gitconfig"
    config.write_text(f"[core]\n\tattributesFile = {attrs}\n[diff \"evil\"]\n\tbinary = true\n")
    # The same file where git reads it by default, with no config naming it.
    (tmp_path / "xdg" / "git").mkdir(parents=True)
    (tmp_path / "xdg" / "git" / "attributes").write_text(user_attributes)
    hostile = dict(env, XDG_CONFIG_HOME=str(tmp_path / "xdg"),
                   GIT_CONFIG_GLOBAL=str(config), GIT_CONFIG_COUNT="1",
                   GIT_CONFIG_KEY_0="diff.evil.binary", GIT_CONFIG_VALUE_0="true",
                   GIT_CONFIG_PARAMETERS="'diff.evil.binary'='true'")
    diff = sweep_dossier(repo, tmp_path, hostile)[0].read_text().split("===== DIFF (", 1)[1]
    assert "def mean" in diff and "-    return 'value: ' + str(x)" in diff, diff
    assert "+PLAIN = 2" in diff, "a user attributes file hid a textual change"
    assert [line for line in diff.splitlines() if line.startswith("Binary files ")] == [
        "Binary files a/blob.txt and b/blob.txt differ"], diff
    assert "blob two" not in diff, diff


def test_the_diffstat_keeps_gits_default_allocation_at_the_pinned_width(tmp_path):
    """AC4: pinning the reference width must not change an ordinary non-delta diffstat."""
    env = fixed_env(tmp_path)
    repo = tmp_path / "repo"
    init_repo(repo, env)
    # A 52-character name is wider than the name column, so how git splits the 80 columns between
    # the name and the graph shows in this row: it must be git's own default split.
    long_path = "src/" + "d" * 40 + "/file.py"
    (repo / long_path).parent.mkdir(parents=True)
    (repo / long_path).write_text("one\n" * 40)
    (repo / "app.py").write_text(APP_BASE)
    commit_all(repo, env, "base")
    _git(repo, env, "tag", "base")
    (repo / long_path).write_text("two\n" * 40)
    (repo / "app.py").write_text(APP_HEAD)
    commit_all(repo, env, "head")
    dossier = sweep_dossier(repo, tmp_path, env)[0].read_text()
    blueprint = dossier.split("===== BLUEPRINT", 1)[1].split("\n\n", 1)[0]
    blueprint = blueprint.split("\n", 1)[1].rstrip("\n")
    plain = _git(repo, env, "diff", "--stat", "--stat-width=80", "base...HEAD")
    assert ".../file.py" in plain, plain
    assert blueprint.lstrip() == plain.lstrip(), f"dossier blueprint:\n{blueprint}\nplain git:\n{plain}"


def test_rename_pairing_stays_exhaustive_above_a_bounded_host_limit(tmp_path):
    """1100 edited renames, more than git's default rename limit and far more than the host's:
    renames are enumerated through the renderer's isolated context, so both sides of every one
    stay in EXCLUDED and no generated destination reaches the diff."""
    env = fixed_env(tmp_path)
    config = tmp_path / "host.gitconfig"
    config.write_text("[diff]\n\trenameLimit = 5\n")
    env["GIT_CONFIG_GLOBAL"] = str(config)
    repo = tmp_path / "repo"
    init_repo(repo, env)
    count = 1100

    def body(i: int, edited: bool) -> str:
        return "".join(f"file {i} line {n}{' changed' if edited and n == 5 else ''}\n"
                       for n in range(1, 11))

    for i in range(count):
        (repo / f"src{i:04d}.txt").write_text(body(i, False))
    commit_all(repo, env, "base")
    _git(repo, env, "tag", "base")
    rules = []
    for i in range(count):
        (repo / f"src{i:04d}.txt").rename(repo / f"dst{i:04d}.txt")
        (repo / f"dst{i:04d}.txt").write_text(body(i, True))
        rules.append(f"src{i:04d}.txt linguist-generated")
    (repo / ".gitattributes").write_text("\n".join(rules) + "\n")
    commit_all(repo, env, "renamed")
    text = sweep_dossier(repo, tmp_path, env)[0].read_text()
    excluded = text.split("===== EXCLUDED", 1)[1].split("===== DIFF (", 1)[0]
    rows = [line for line in excluded.splitlines() if line.startswith('"')]
    assert len(rows) == 2 * count, f"{len(rows)} excluded rows, expected {2 * count}"
    assert '"dst0000.txt" | linguist-generated' in rows and '"src0000.txt" | linguist-generated' in rows
    diff = text.split("===== DIFF (", 1)[1]
    assert "line 5 changed" not in diff, "a generated destination's content reached the diff"
    assert "diff --git a/.gitattributes b/.gitattributes" in diff, diff[:2000]
    # The blueprint keeps the story-base rendering policy: above the rename ceiling it shows the
    # changes as additions and deletions, not as renames.
    blueprint = text.split("===== BLUEPRINT", 1)[1].split("===== EXCLUDED", 1)[0]
    assert "=>" not in blueprint, "the blueprint's rename policy changed"


# --- AC4: the non-delta path is byte-identical to the pre-change script, apart from exempt lines ---

# AC4 (amended 2026-12-02) exempts exactly the dossier's checkout and session-scratch path lines,
# which AC7 makes machine-independent: each historical line maps to the one line that replaces it.
AC7_LINE_CHANGES = {
    b"The session's scratch directory is <SESSION-SCRATCH>; keep any artifact you create there.\n":
        b"The session's scratch directory is $ADVERSARIAL_SESSION_SCRATCH (otherwise the path your "
        b"brief names); keep any artifact you create there.\n",
    b"CHECKOUT: <CHECKOUT>\n":
        b"CHECKOUT: $ADVERSARIAL_CHECKOUT (the throwaway checkout of HEAD: your working directory "
        b"when the gate launched you, otherwise the path your brief names)\n",
}

# The same amendment exempts the story-base, delta-base and reviewed-range header lines. A first gate
# without --story-base prints all three: no story base supplied, the base, and the range base..HEAD.
_C = b"<COMMIT-ID" + b"-" * 29 + b">"
AC1_HEADER_LINES = [
    b"STORY-BASE: not supplied (reviewed range is relative to BASE only)\n",
    b"DELTA-BASE: base " + _C + b"\n",
    b"REVIEWED RANGE: " + _C + b"..." + _C + b"\n",
]

# The "probes never require an execution channel" change's own dossier edits, reverted from the
# generated dossier so the golden comparison stays against the pre-change script: the shared probe
# block's inserted sentence is dropped (anchored to the line before it), and the sweep's RULE format
# and phase sentence are put back as their pre-change blocks. Every byte outside these edits, the
# AC7 lines and the AC1 header lines must still match the golden.
PROBE_NEVER_REQUIRES_TOOLS_ANCHOR = (
    b"observed. Never pass a rule from reading the diff or the documentation alone.\n"
)
PROBE_NEVER_REQUIRES_TOOLS_INSERTED = [
    b"The block never requires an execution channel: a rule you cannot execute - this seat has none,\n",
    b"or the command cannot run here - is never a PASS and never a failed review; report it under the\n",
    b"unexercised verdict your phase's instructions define, with the static reading you can give and\n",
    b"the reason it needs execution.\n",
]
PROBE_NEVER_REQUIRES_TOOLS_REVERTS = [
    (
        [
            b"RULE <n> | PASSED, FAILED or NOT-RUN | the rule in one line | the command you ran, or the\n",
            b"command the rule names when NOT-RUN | what you observed, or the static reading and why the\n",
            b"rule needs execution\n",
        ],
        [b"RULE <n> | PASSED or FAILED | the rule in one line | the command you ran | what you observed\n"],
    ),
    (
        [
            b"Your checkout is read-only: change no file in it. Run every rule's command where you have an\n",
            b"execution channel: a rule whose command writes a file is exercised against a copy of the\n",
            b"reviewed checkout you make in your own directory under the session scratch directory, never\n",
            b"against the checkout itself. A seat with no execution channel at all reports every rule\n",
            b"NOT-RUN with its static reading - that is a complete, compliant probe table, the review\n",
            b"still ran, and the diff is embedded below for exactly that reading. Report FAILED only for\n",
            b"a rule the reviewed head fails, with the command and what you observed; repeat every\n",
            b"NOT-RUN rule as a candidate for the hunt, which exercises rules in its own throwaway\n",
            b"checkout.\n",
        ],
        [
            b"Your checkout is read-only: change no file in it, but run every rule's command. A rule whose command\n",
            b"writes a file is exercised against a copy of the reviewed checkout you make in your own directory\n",
            b"under the session scratch directory, never against the checkout itself. Report FAILED only for a\n",
            b"rule the reviewed head fails, with the command and what you observed; when a rule cannot be\n",
            b"exercised at all, say that separately with the reason and repeat it as a candidate for the hunt.\n",
        ],
    ),
]


def _drop_insertion_after_exact_once(lines, anchor, inserted):
    hits = [i for i, line in enumerate(lines) if line == anchor]
    assert len(hits) == 1, f"expected exactly one anchor line, found {len(hits)}"
    i = hits[0]
    assert lines[i + 1 : i + 1 + len(inserted)] == inserted, (
        "the inserted probe-block sentence is not where the anchor says it is"
    )
    return lines[: i + 1] + lines[i + 1 + len(inserted) :]


def _replace_block_exact_once(lines, found, replaced_with):
    n = len(found)
    hits = [i for i in range(len(lines) - n + 1) if lines[i : i + n] == found]
    assert len(hits) == 1, f"expected exactly one occurrence of the block, found {len(hits)}"
    i = hits[0]
    return lines[:i] + replaced_with + lines[i + n :]


def test_the_non_delta_sweep_dossier_matches_the_pre_change_script_apart_from_the_exempt_lines(tmp_path):
    # GOLDEN was captured from the pre-change script - origin/main 73cc334, the base this change is
    # merged onto, whose sweep prompt carries SKL-404's acceptance-rule probe block: the same
    # deterministic repository, `preflight --full-suite off` then `dossier sweep`, with the
    # checkout/scratch paths and commit ids normalized. It is not regenerated from this script, and
    # every byte outside the two AC7 lines, the inserted AC1 header lines and the enumerated
    # never-requires-an-execution-channel probe edits must still match it.
    env = fixed_env(tmp_path)
    repo = tmp_path / "repo"
    init_repo(repo, env)
    (repo / "app.py").write_text(APP_BASE)
    (repo / "notes.md").write_text("# Notes\n\nBase notes.\n")
    base_sha = commit_all(repo, env, "base")
    _git(repo, env, "tag", "base")
    (repo / "app.py").write_text(APP_HEAD)
    (repo / "extra.txt").write_text("extra line\n")
    head_sha = commit_all(repo, env, "head")
    dossier, stderr = sweep_dossier(repo, tmp_path, env, (
        "SKL-411 deterministic dossier fixture - not real data\n\n"
        "Acceptance: the dossier is byte-identical for the same head on any machine.\n"
    ))
    checkout = next(line[len("CHECKOUT: "):] for line in stderr.splitlines()
                    if line.startswith("CHECKOUT: "))
    normalized = dossier.read_bytes()
    normalized = normalized.replace(checkout.encode(), b"<CHECKOUT>")
    normalized = normalized.replace(str(dossier.parent).encode(), b"<RUN-SCRATCH>")
    normalized = normalized.replace(str(tmp_path / "session-scratch").encode(), b"<SESSION-SCRATCH>")
    normalized = normalized.replace(base_sha.encode(), _C).replace(head_sha.encode(), _C)
    got = normalized.splitlines(keepends=True)
    golden = GOLDEN.read_bytes().splitlines(keepends=True)
    got = _drop_insertion_after_exact_once(
        got, PROBE_NEVER_REQUIRES_TOOLS_ANCHOR, PROBE_NEVER_REQUIRES_TOOLS_INSERTED
    )
    for found, reverted in PROBE_NEVER_REQUIRES_TOOLS_REVERTS:
        got = _replace_block_exact_once(got, found, reverted)
    # The base header AC1 requires is the only insertion: exactly these lines, right after BASE:.
    at = got.index(b"BASE: base " + _C + b"\n") + 1
    assert got[at:at + len(AC1_HEADER_LINES)] == AC1_HEADER_LINES, normalized.decode(errors="replace")
    del got[at:at + len(AC1_HEADER_LINES)]
    assert len(got) == len(golden), normalized.decode(errors="replace")
    changed = {golden[i]: got[i] for i in range(len(golden)) if got[i] != golden[i]}
    assert changed == AC7_LINE_CHANGES, (
        "the non-delta sweep dossier differs from the pre-change script outside the exempt lines, or an "
        f"AC7 line lacks its new form: {changed}"
    )
