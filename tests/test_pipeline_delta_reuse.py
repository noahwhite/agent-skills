"""SKL-411: the pre-PR gate re-gates on a delta base and reuses an identical tree.

AC1 delta base (--base at the last accepted head, or --delta resolving it from the run store),
AC2 tree identity and reuse of an accepted sweep/hunt, AC3 the reuse reporting and the exit-13
rules, AC4 the stand-in-agent tests (including the hostile git config), and AC7 deterministic
dossier input.

Every test drives the real script with fake agents in a throwaway repository, following
tests/test_pipeline_failfast.py.
"""

import hashlib
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "adversarial-review-pipeline" / "scripts" / "run-adversarial-pipeline.sh"
GOLDEN = ROOT / "tests" / "fixtures" / "delta_reuse" / "sweep-dossier.normalized.golden"

SPEC_TEXT = (
    "SKL-411 test spec - not real data\n\n"
    "A re-gate reviews only the delta since the last accepted head.\n"
)


# --- Throwaway repository and environment ---------------------------------------------------------

def _git(repo: Path, env: dict[str, str], *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, env=env, check=True,
                          capture_output=True, text=True).stdout.strip()


def fixed_env(tmp_path: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    """A deterministic environment: no user or system git config, fixed identity and dates."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("ADVERSARIAL_", "GIT_"))}
    runtime_tmp = tmp_path / "runtime-tmp"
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


def make_repo(tmp_path: Path, env: dict[str, str], name: str = "repo") -> tuple[Path, str]:
    """A repository with a `base` commit holding `tracked.txt` = one and a head commit holding two."""
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, env, "init", "-q", "--initial-branch=main")
    _git(repo, env, "config", "core.autocrlf", "false")
    _git(repo, env, "config", "commit.gpgsign", "false")
    (repo / "tracked.txt").write_text("one\n")
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "base")
    _git(repo, env, "tag", "base")
    (repo / "tracked.txt").write_text("two\n")
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "head")
    return repo, _git(repo, env, "rev-parse", "base^{commit}")


def commit_change(repo: Path, env: dict[str, str], body: str, path: str = "tracked.txt") -> str:
    (repo / path).write_text(body)
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "change")
    return _git(repo, env, "rev-parse", "HEAD")


def commit_empty(repo: Path, env: dict[str, str]) -> str:
    """A new head with the same tree: a reuse source at the identical tree."""
    _git(repo, env, "commit", "-q", "--allow-empty", "-m", "same tree")
    return _git(repo, env, "rev-parse", "HEAD")


def run_script(*args: str, env: dict[str, str], timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True,
                          env=env, cwd=str(ROOT), timeout=timeout)


def report_agent(marker: Path, text: str = "REVIEW-RAN: yes\nreport\n") -> str:
    """Writes the report and records that it ran, so a reuse that skipped it is observable."""
    return (f'touch {shlex.quote(str(marker))}; '
            f'printf %s {shlex.quote(text)} > {{output_file}}')


def capturing_agent(marker: Path, copy: Path, text: str = "REVIEW-RAN: yes\nreport\n") -> str:
    return (f'touch {shlex.quote(str(marker))}; cat > {shlex.quote(str(copy))}; '
            f'printf %s {shlex.quote(text)} > {{output_file}}')


OMIT = "\0omit"  # a story_base value that leaves --story-base out even on a delta


class Gate:
    def __init__(self, repo: Path, scratch: Path, env: dict[str, str], spec: Path):
        self.repo = repo
        self.scratch = scratch
        self.env = env
        self.spec = spec

    def _base_args(self, base: str | None, delta: bool, story_base: str | None = None) -> list[str]:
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
        args = ["preflight", "--full-suite", "off", "--repo", str(self.repo), "--spec", str(self.spec),
                "--scratch", str(self.scratch), *self._base_args(base, delta, story_base)]
        return run_script(*args, env=self.env)

    def run_phase(self, phase: str, agent: str, base: str | None = "base", delta: bool = False,
                  extra: tuple[str, ...] = (), story_base: str | None = None) -> subprocess.CompletedProcess:
        args = ["run", phase, "--repo", str(self.repo), "--scratch", str(self.scratch),
                "--agent-cmd", agent, "--model", "test/model", "--spec", str(self.spec)]
        if phase == "arbitrate":
            args += ["--agent", "Test Arbiter"]
        args += list(extra)
        args += self._base_args(base, delta, story_base)
        return run_script(*args, env=self.env)

    def paths(self, base: str | None = "base", delta: bool = False,
              story_base: str | None = None) -> subprocess.CompletedProcess:
        return run_script("paths", "--repo", str(self.repo), "--spec", str(self.spec),
                          *self._base_args(base, delta, story_base), env=self.env)

    def run_dir(self, base: str | None = "base", delta: bool = False) -> Path:
        listed = self.paths(base, delta)
        assert listed.returncode == 0, listed.stdout + listed.stderr
        return Path(next(line.split(" ", 1)[1] for line in listed.stdout.splitlines()
                         if line.startswith("run ")))

    def artifacts(self, base: str | None = "base", delta: bool = False) -> dict[str, Path]:
        listed = self.paths(base, delta)
        assert listed.returncode == 0, listed.stdout + listed.stderr
        out = {}
        for line in listed.stdout.splitlines():
            name, _, path = line.partition(" ")
            if path:
                out[name] = Path(path)
        return out

    def accept_full_run(self, base: str = "base", delta: bool = False) -> Path:
        result = self.preflight(base, delta)
        assert result.returncode == 0, result.stdout + result.stderr
        for phase in ("sweep", "hunt"):
            result = self.run_phase(phase, report_agent(self.scratch / f"producing-{phase}.launched"),
                                    base, delta)
            assert result.returncode == 0, result.stdout + result.stderr
        result = self.run_phase("arbitrate", report_agent(self.scratch / "producing-arbitrate.launched"),
                                base, delta)
        assert result.returncode == 0, result.stdout + result.stderr
        return self.run_dir(base, delta)


@pytest.fixture
def gate(tmp_path):
    env = fixed_env(tmp_path)
    repo, _ = make_repo(tmp_path, env)
    scratch = tmp_path / "session-scratch"
    scratch.mkdir()
    return Gate(repo, scratch, env, tmp_path / "spec.txt")


NOT_SUPPLIED = "STORY-BASE: not supplied (reviewed range is relative to BASE only)"


def header_lines(dossier: str) -> list[str]:
    """The story-base, delta-base and reviewed-range header lines, in order."""
    return [line for line in dossier.splitlines()
            if line.startswith(("STORY-BASE: ", "DELTA-BASE: ", "REVIEWED RANGE: "))]


def write_spec(gate: Gate, text: str = SPEC_TEXT) -> None:
    gate.spec.write_text(text)


def tree_identity(gate: Gate, base_ref: str, head_ref: str) -> str:
    env = gate.env
    merge_base = _git(gate.repo, env, "merge-base", base_ref, head_ref)
    merge_tree = _git(gate.repo, env, "rev-parse", f"{merge_base}^{{tree}}")
    head_tree = _git(gate.repo, env, "rev-parse", f"{head_ref}^{{tree}}")
    spec_sha = hashlib.sha256(gate.spec.read_bytes()).hexdigest()
    return f"{merge_tree}-{head_tree}-{spec_sha}"


def one_reuse_line(stderr: str) -> str:
    lines = [line for line in stderr.splitlines() if line.startswith("reuse: ")]
    assert len(lines) == 1, f"expected exactly one reuse line, got {lines}\n{stderr}"
    return lines[0]


def reuse_line(stderr: str) -> str:
    return one_reuse_line(stderr)


# --- AC1: delta base ------------------------------------------------------------------------------

def test_delta_exits_12_with_the_exact_message_and_creates_no_run(gate):
    write_spec(gate)
    result = gate.paths(delta=True)
    assert result.returncode == 12, result.stdout + result.stderr
    assert ("--delta found no accepted run whose head is an ancestor of HEAD and whose spec "
            "matches; pass --base <head> instead") in result.stderr, result.stderr
    out_base = Path(_git(gate.repo, gate.env, "rev-parse", "--path-format=absolute",
                         "--git-path", "adversarial-pipeline"))
    runs = out_base / "runs"
    assert not runs.exists() or not any(runs.iterdir()), list(runs.iterdir()) if runs.exists() else []


def test_delta_resolves_the_maximally_descendant_accepted_head(gate):
    write_spec(gate)
    first = gate.accept_full_run("base")
    head_b = _git(gate.repo, gate.env, "rev-parse", "HEAD")
    # A second accepted run based at the first accepted head, then a new head.
    head_d = commit_change(gate.repo, gate.env, "three\n")
    second = Gate(gate.repo, gate.scratch, gate.env, gate.spec)
    second_run = second.accept_full_run(head_b)
    commit_change(gate.repo, gate.env, "four\n")
    listed = gate.paths(delta=True)
    assert listed.returncode == 0, listed.stdout + listed.stderr
    base_sha, head_sha = head_d, _git(gate.repo, gate.env, "rev-parse", "HEAD")
    run = next(line.split(" ", 1)[1] for line in listed.stdout.splitlines() if line.startswith("run "))
    assert Path(run).name == f"{base_sha}-{head_sha}", run
    assert Path(first).name != Path(second_run).name


def test_delta_ignores_an_accepted_run_for_a_different_spec(gate):
    write_spec(gate, "spec one\n")
    gate.accept_full_run("base")
    write_spec(gate, "spec two\n")
    commit_change(gate.repo, gate.env, "three\n")
    result = gate.paths(delta=True)
    assert result.returncode == 12, result.stdout + result.stderr


def test_a_delta_dossier_names_both_bases_and_reviews_only_the_delta_range(gate):
    """A delta whose story base is older than its delta base: the header names both, and the diff
    is the delta range only. The repository has no remote, so nothing comes from origin/HEAD."""
    write_spec(gate)
    assert _git(gate.repo, gate.env, "for-each-ref", "refs/remotes") == ""
    gate.accept_full_run("base")
    base_a = _git(gate.repo, gate.env, "rev-parse", "base^{commit}")
    head_b = _git(gate.repo, gate.env, "rev-parse", "HEAD")
    head_c = commit_change(gate.repo, gate.env, "three\n")
    result = gate.preflight(delta=True, story_base="base")
    assert result.returncode == 0, result.stdout + result.stderr
    copy = gate.scratch / "sweep-dossier-copy.md"
    result = gate.run_phase("sweep", capturing_agent(gate.scratch / "sweep.launched", copy),
                            delta=True, story_base="base")
    assert result.returncode == 0, result.stdout + result.stderr
    dossier = copy.read_text()
    assert f"BASE: {head_b} {head_b}" in dossier, dossier
    assert header_lines(dossier) == [
        f"STORY-BASE: base {base_a}",
        f"DELTA-BASE: {head_b} {head_b}",
        f"REVIEWED RANGE: {head_b}...{head_c}",
    ], dossier
    diff = dossier.split("===== DIFF (", 1)[1]
    assert "-two" in diff and "+three" in diff and "-one" not in diff, diff


def test_a_first_gate_header_says_the_story_base_was_not_supplied(gate):
    """A first gate without --story-base never claims a story base: the range is relative to BASE."""
    write_spec(gate)
    base_a = _git(gate.repo, gate.env, "rev-parse", "base^{commit}")
    head_b = _git(gate.repo, gate.env, "rev-parse", "HEAD")
    result = gate.preflight()
    assert result.returncode == 0, result.stdout + result.stderr
    for phase in ("sweep", "hunt"):
        result = gate.run_phase(phase, report_agent(gate.scratch / f"{phase}.launched"))
        assert result.returncode == 0, result.stdout + result.stderr
    copy = gate.scratch / "first-gate-arbitrate.md"
    result = gate.run_phase("arbitrate", capturing_agent(gate.scratch / "arb.launched", copy))
    assert result.returncode == 0, result.stdout + result.stderr
    dossier = copy.read_text()
    assert header_lines(dossier) == [
        NOT_SUPPLIED, f"DELTA-BASE: base {base_a}", f"REVIEWED RANGE: {base_a}...{head_b}"], dossier
    diff = dossier.split("===== BLUEPRINT", 1)[1]
    assert "tracked.txt" in diff, diff


def test_a_first_gate_with_its_own_base_as_story_base_names_it_twice(gate):
    """The header has one fixed shape: DELTA-BASE equals BASE on a non-delta run."""
    write_spec(gate)
    base_a = _git(gate.repo, gate.env, "rev-parse", "base^{commit}")
    head_b = _git(gate.repo, gate.env, "rev-parse", "HEAD")
    assert gate.preflight(story_base="base").returncode == 0
    copy = gate.scratch / "first-gate-sweep.md"
    result = gate.run_phase("sweep", capturing_agent(gate.scratch / "sweep.launched", copy),
                            story_base="base")
    assert result.returncode == 0, result.stdout + result.stderr
    assert header_lines(copy.read_text()) == [
        f"STORY-BASE: base {base_a}", f"DELTA-BASE: base {base_a}",
        f"REVIEWED RANGE: {base_a}...{head_b}"], copy.read_text()


def test_delta_and_an_explicit_base_at_an_accepted_head_give_the_same_header(gate):
    write_spec(gate)
    gate.accept_full_run("base")
    base_a = _git(gate.repo, gate.env, "rev-parse", "base^{commit}")
    head_b = _git(gate.repo, gate.env, "rev-parse", "HEAD")
    head_c = commit_change(gate.repo, gate.env, "three\n")
    headers = []
    for label, kwargs in (("delta", {"delta": True}), ("base", {"base": head_b})):
        result = gate.preflight(story_base="base", **kwargs)
        assert result.returncode == 0, result.stdout + result.stderr
        copy = gate.scratch / f"sweep-dossier-{label}.md"
        result = gate.run_phase("sweep", capturing_agent(gate.scratch / f"{label}.launched", copy),
                                story_base="base", **kwargs)
        assert result.returncode == 0, result.stdout + result.stderr
        headers.append(header_lines(copy.read_text()))
    assert headers[0] == headers[1] == [
        f"STORY-BASE: base {base_a}",
        f"DELTA-BASE: {head_b} {head_b}",
        f"REVIEWED RANGE: {head_b}...{head_c}",
    ], headers


def test_delta_without_a_story_base_exits_12_before_any_run_state(gate):
    """The script never infers a story base: --delta without --story-base refuses on every command."""
    write_spec(gate)
    gate.accept_full_run("base")
    commit_change(gate.repo, gate.env, "three\n")
    before = runs_in_store(gate)
    marker = gate.scratch / "refused.launched"
    for result in (gate.preflight(delta=True, story_base=OMIT),
                   gate.run_phase("sweep", report_agent(marker), delta=True, story_base=OMIT),
                   gate.paths(delta=True, story_base=OMIT)):
        assert result.returncode == 12, result.stdout + result.stderr
        assert "--delta requires --story-base <ref>" in result.stderr, result.stderr
    assert not marker.exists()
    assert runs_in_store(gate) == before
    assert gate.preflight(delta=True, story_base="base").returncode == 0


@pytest.mark.parametrize("kind", ["missing", "unrelated"])
def test_an_unresolvable_story_base_exits_12_before_any_run_state(gate, kind):
    """A story base that does not exist, or shares no history with HEAD, refuses for --delta and
    --base alike."""
    write_spec(gate)
    gate.accept_full_run("base")
    commit_change(gate.repo, gate.env, "three\n")
    if kind == "missing":
        story_base, message = "origin/no-such-branch", "does not exist"
    else:
        tree = _git(gate.repo, gate.env, "rev-parse", "HEAD^{tree}")
        story_base = _git(gate.repo, gate.env, "commit-tree", tree, "-m", "unrelated root")
        message = "shares no history with HEAD"
    before = runs_in_store(gate)
    marker = gate.scratch / "refused.launched"
    for kwargs in ({"delta": True}, {"base": "base"}):
        for result in (gate.preflight(story_base=story_base, **kwargs),
                       gate.run_phase("sweep", report_agent(marker), story_base=story_base, **kwargs)):
            assert result.returncode == 12, result.stdout + result.stderr
            assert message in result.stderr, result.stderr
            # AC1: on --delta an unresolvable story base is refused like a missing one.
            assert ("--delta requires --story-base <ref>" in result.stderr) == ("delta" in kwargs), result.stderr
    assert not marker.exists()
    assert runs_in_store(gate) == before


# --- AC2 / AC3: identity, reuse, reporting, and the exit-13 rules ---------------------------------

def test_an_identical_tree_reuses_sweep_without_launching(gate):
    write_spec(gate)
    producing = gate.accept_full_run("base")
    producing_name = producing.name
    commit_empty(gate.repo, gate.env)
    identity = tree_identity(gate, "base", "HEAD")
    result = gate.preflight()
    assert result.returncode == 0, result.stdout + result.stderr
    marker = gate.scratch / "reuse-sweep.launched"
    result = gate.run_phase("sweep", report_agent(marker))
    assert result.returncode == 0, result.stdout + result.stderr
    assert not marker.exists(), "the sweep agent was launched for an identical tree"
    line = reuse_line(result.stderr)
    assert line == f"reuse: hit {identity} from run {producing_name}", line
    artifacts = gate.artifacts()
    assert artifacts["sweep"].read_bytes() == (producing / "phase1-sweep.md").read_bytes()
    stamp = Path(f"{artifacts['sweep']}.stamp").read_text()
    assert f"reused={identity}\n" in stamp, stamp
    assert f"reused_run={producing_name}\n" in stamp, stamp
    listed = gate.paths().stdout
    assert f"reused sweep {identity} {producing_name}\n" in listed, listed
    assert re.search(r"^reuse_hits 1$", listed, re.M), listed


def test_a_one_byte_difference_does_not_reuse(gate):
    write_spec(gate)
    gate.accept_full_run("base")
    commit_change(gate.repo, gate.env, "twO\n")
    result = gate.preflight()
    assert result.returncode == 0, result.stdout + result.stderr
    marker = gate.scratch / "reuse-sweep.launched"
    result = gate.run_phase("sweep", report_agent(marker))
    assert result.returncode == 0, result.stdout + result.stderr
    assert marker.exists(), "the sweep agent was not launched for a changed tree"
    assert reuse_line(result.stderr).startswith("reuse: miss reason="), result.stderr
    assert Path(f"{gate.artifacts()['sweep']}.stamp").read_text().find("reused=") == -1


def test_reuse_refuses_at_exit_13_when_the_producing_run_no_longer_accepts(gate):
    write_spec(gate)
    producing = gate.accept_full_run("base")
    (producing / "phase0-preflight.md.stamp").unlink()
    commit_empty(gate.repo, gate.env)
    result = gate.preflight()
    assert result.returncode == 0, result.stdout + result.stderr
    result = gate.run_phase("sweep", report_agent(gate.scratch / "reuse-sweep.launched"))
    assert result.returncode == 13, result.stdout + result.stderr
    assert "reuse: miss reason=acceptance lapsed" in result.stderr, result.stderr
    assert "sweep" in result.stderr and producing.name in result.stderr, result.stderr
    # A refused reuse leaves no provenance that `paths` could report as a hit, and no hit line.
    listed = gate.paths().stdout
    assert "reused sweep" not in listed, listed
    assert "reuse_hits 0" in listed, listed


def test_a_retry_refused_over_a_lapsed_donor_leaves_no_local_sweep_to_record(gate):
    """A sweep launched fresh, then retried after an identical-tree donor appeared and lapsed, must
    not leave the earlier local report acceptable to `record sweep`."""
    write_spec(gate)
    head_h = _git(gate.repo, gate.env, "rev-parse", "HEAD")
    head_e = commit_empty(gate.repo, gate.env)
    # The local run at E launches its sweep fresh: no donor exists yet.
    assert gate.preflight().returncode == 0
    first = gate.run_phase("sweep", report_agent(gate.scratch / "first-sweep.launched"))
    assert first.returncode == 0, first.stdout + first.stderr
    assert "reuse: miss " in first.stderr, first.stderr
    # A donor with the same tree identity is then accepted at H, and lapses.
    _git(gate.repo, gate.env, "checkout", "-q", "--detach", head_h)
    producing = gate.accept_full_run("base")
    _git(gate.repo, gate.env, "checkout", "-q", "--detach", head_e)
    (producing / "phase0-preflight.md.stamp").unlink()
    retry = gate.run_phase("sweep", report_agent(gate.scratch / "retry-sweep.launched"))
    assert retry.returncode == 13, retry.stdout + retry.stderr
    assert "reuse: miss reason=acceptance lapsed" in retry.stderr, retry.stderr
    recorded = run_script("record", "sweep", "--repo", str(gate.repo), "--base", "base",
                          "--spec", str(gate.spec), env=gate.env)
    assert recorded.returncode != 0, recorded.stdout + recorded.stderr


def test_a_hunt_miss_caused_by_the_local_sweep_says_no_accepted_run(gate):
    """A matching donor this run cannot use yet is not an identity mismatch."""
    write_spec(gate)
    gate.accept_full_run("base")
    commit_empty(gate.repo, gate.env)
    assert gate.preflight().returncode == 0
    result = gate.run_phase("hunt", report_agent(gate.scratch / "hunt.launched"))
    assert result.returncode == 13, result.stdout + result.stderr
    assert "reuse: miss reason=no accepted run" in result.stderr, result.stderr


def test_reuse_covers_hunt_but_not_preflight_or_arbitrate(gate):
    write_spec(gate)
    producing = gate.accept_full_run("base")
    commit_empty(gate.repo, gate.env)
    identity = tree_identity(gate, "base", "HEAD")
    pre = gate.preflight()
    assert "reuse: miss reason=no accepted run" in pre.stderr, pre.stderr
    first = gate.run_phase("sweep", report_agent(gate.scratch / "reuse-sweep.launched"))
    assert reuse_line(first.stderr).startswith("reuse: hit "), first.stderr
    hunt_marker = gate.scratch / "reuse-hunt.launched"
    hunt = gate.run_phase("hunt", report_agent(hunt_marker))
    assert hunt.returncode == 0, hunt.stdout + hunt.stderr
    assert not hunt_marker.exists(), "the hunt agent was launched for an identical tree"
    assert reuse_line(hunt.stderr) == f"reuse: hit {identity} from run {producing.name}"
    arb_marker = gate.scratch / "reuse-arbitrate.launched"
    arb = gate.run_phase("arbitrate", report_agent(arb_marker, "REVIEW-RAN: yes\nverdict\n"))
    assert arb.returncode == 0, arb.stdout + arb.stderr
    assert arb_marker.exists(), "arbitrate was reused; it must always launch"
    assert one_reuse_line(arb.stderr) == "reuse: miss reason=no accepted run", arb.stderr


def test_every_phase_prints_exactly_one_reuse_line(gate):
    write_spec(gate)
    gate.accept_full_run("base")
    commit_change(gate.repo, gate.env, "three\n")
    pre = gate.preflight()
    assert pre.returncode == 0, pre.stdout + pre.stderr
    assert len([line for line in pre.stderr.splitlines() if line.startswith("reuse: ")]) == 1, pre.stderr
    sweep = gate.run_phase("sweep", report_agent(gate.scratch / "reuse-sweep.launched"))
    assert sweep.returncode == 0, sweep.stdout + sweep.stderr
    assert len([line for line in sweep.stderr.splitlines() if line.startswith("reuse: ")]) == 1, sweep.stderr


# --- Remediation of the pre-PR gate round 1 -------------------------------------------------------

def test_delta_at_an_accepted_current_head_takes_that_head_as_the_base(gate):
    """HEAD is its own ancestor, so an accepted run at HEAD makes HEAD the delta base (AC1)."""
    write_spec(gate)
    gate.accept_full_run("base")
    base_a = _git(gate.repo, gate.env, "rev-parse", "base^{commit}")
    head = _git(gate.repo, gate.env, "rev-parse", "HEAD")
    first = gate.paths(delta=True)
    assert first.returncode == 0, first.stdout + first.stderr
    run = next(line.split(" ", 1)[1] for line in first.stdout.splitlines() if line.startswith("run "))
    assert Path(run).name == f"{head}-{head}", run
    again = gate.paths(delta=True)
    assert again.returncode == 0, again.stdout + again.stderr
    assert again.stdout == first.stdout
    pre = gate.preflight(delta=True)
    assert pre.returncode == 0, pre.stdout + pre.stderr
    copy = gate.scratch / "at-head-sweep.md"
    sweep = gate.run_phase("sweep", capturing_agent(gate.scratch / "at-head.launched", copy), delta=True)
    assert sweep.returncode == 0, sweep.stdout + sweep.stderr
    assert header_lines(copy.read_text()) == [
        f"STORY-BASE: base {base_a}", f"DELTA-BASE: {head} {head}", f"REVIEWED RANGE: {head}...{head}",
    ], copy.read_text()


def test_the_documented_re_gate_passes_the_spec_on_every_command(gate):
    """`--delta` matches runs by spec, so the documented preflight must carry the spec as well."""
    skill = (ROOT / "skills" / "adversarial-review-pipeline" / "SKILL.md").read_text()
    commands = [line for line in skill.splitlines()
                if line.startswith('"$PIPELINE" preflight ') or line.startswith('"$PIPELINE" run ')]
    assert len(commands) >= 4, commands
    for command in commands:
        assert '--spec "$SPEC"' in command, command
    write_spec(gate)
    accepted = gate.accept_full_run("base")
    head_b = _git(gate.repo, gate.env, "rev-parse", "HEAD")
    fixed = commit_change(gate.repo, gate.env, "the first fix\n")
    spec_less = run_script("preflight", "--full-suite", "off", "--repo", str(gate.repo), "--delta",
                           "--story-base", "base", "--scratch", str(gate.scratch), env=gate.env)
    assert spec_less.returncode == 12, spec_less.stdout + spec_less.stderr
    pre = gate.preflight(delta=True)
    assert pre.returncode == 0, pre.stdout + pre.stderr
    assert gate.run_dir(delta=True).name == f"{head_b}-{fixed}"
    assert accepted.name != f"{head_b}-{fixed}"


def spec_less_full_run(gate: Gate, base_args: list[str]) -> None:
    common = ["--repo", str(gate.repo), "--scratch", str(gate.scratch), *base_args]
    result = run_script("preflight", "--full-suite", "off", *common, env=gate.env)
    assert result.returncode == 0, result.stdout + result.stderr
    for phase in ("sweep", "hunt", "arbitrate"):
        extra = ["--agent", "Test Arbiter"] if phase == "arbitrate" else []
        result = run_script("run", phase, *common, "--model", "test/model", *extra, "--agent-cmd",
                            report_agent(gate.scratch / f"spec-less-{phase}.launched"), env=gate.env)
        assert result.returncode == 0, result.stdout + result.stderr


def test_delta_names_the_story_base_it_is_given(gate):
    """The story base is the given ref, even when it is the delta base itself."""
    write_spec(gate)
    gate.accept_full_run("base")
    head_b = _git(gate.repo, gate.env, "rev-parse", "HEAD")
    head_c = commit_change(gate.repo, gate.env, "three\n")
    pre = gate.preflight(delta=True, story_base=head_b)
    assert pre.returncode == 0, pre.stdout + pre.stderr
    copy = gate.scratch / "sweep-dossier-copy.md"
    sweep = gate.run_phase("sweep", capturing_agent(gate.scratch / "reuse-sweep.launched", copy),
                           delta=True, story_base=head_b)
    assert sweep.returncode == 0, sweep.stdout + sweep.stderr
    dossier = copy.read_text()
    assert header_lines(dossier) == [
        f"STORY-BASE: {head_b} {head_b}", f"DELTA-BASE: {head_b} {head_b}",
        f"REVIEWED RANGE: {head_b}...{head_c}",
    ], dossier
    assert f"BASE: {head_b} {head_b}" in dossier, dossier


def first_gate_and_delta_headers(gate: Gate, delta_story_bases: tuple[str, ...]) -> list[list[str]]:
    """The header of a first gate (no --story-base), then of --delta under each given story base."""
    headers = []
    for label, kwargs in [("first", {})] + [(f"delta-{i}", {"delta": True, "story_base": sb})
                                            for i, sb in enumerate(delta_story_bases)]:
        assert gate.preflight(**kwargs).returncode == 0
        copy = gate.scratch / f"polluted-{label}-{len(list(gate.scratch.iterdir()))}.md"
        sweep = gate.run_phase("sweep", capturing_agent(gate.scratch / "p.launched", copy), **kwargs)
        assert sweep.returncode == 0, sweep.stdout + sweep.stderr
        headers.append(header_lines(copy.read_text()))
    return headers


def test_a_polluted_run_store_leaves_the_headers_a_function_of_the_refs_given(gate):
    """Accepted runs for another spec, on other branches and at divergent heads change neither a first
    gate's header nor a --delta header, which follows only --story-base."""
    write_spec(gate, "story B\n")
    base_a = _git(gate.repo, gate.env, "rev-parse", "base^{commit}")
    head_b = _git(gate.repo, gate.env, "rev-parse", "HEAD")
    gate.accept_full_run("base")
    head_c = commit_change(gate.repo, gate.env, "story B fix\n")
    _git(gate.repo, gate.env, "branch", "side-0", "base")
    clean = first_gate_and_delta_headers(gate, ("base", "side-0"))
    assert clean == [
        [NOT_SUPPLIED, f"DELTA-BASE: base {base_a}", f"REVIEWED RANGE: {base_a}...{head_c}"],
        [f"STORY-BASE: base {base_a}", f"DELTA-BASE: {head_b} {head_b}", f"REVIEWED RANGE: {head_b}...{head_c}"],
        [f"STORY-BASE: side-0 {base_a}", f"DELTA-BASE: {head_b} {head_b}",
         f"REVIEWED RANGE: {head_b}...{head_c}"],
    ], clean
    # Pollute: another spec accepted at this story's own HEAD (from a base of its own, so it keeps its
    # own run directory), and this spec and another accepted on divergent side branches.
    _git(gate.repo, gate.env, "checkout", "-q", "-b", "other-base", "base")
    other_base = commit_change(gate.repo, gate.env, "other base\n", path="other.txt")
    _git(gate.repo, gate.env, "checkout", "-q", "main")
    write_spec(gate, "another story\n")
    gate.accept_full_run(other_base)
    for n in (1, 2):
        _git(gate.repo, gate.env, "checkout", "-q", "-b", f"side-{n}", "base")
        commit_change(gate.repo, gate.env, f"side {n}\n", path=f"side-{n}.txt")
        write_spec(gate, "story B\n" if n == 1 else "another story\n")
        gate.accept_full_run("base")
        _git(gate.repo, gate.env, "checkout", "-q", "main")
    write_spec(gate, "story B\n")
    assert _git(gate.repo, gate.env, "rev-parse", "HEAD") == head_c
    assert len(runs_in_store(gate)) >= 4
    polluted = first_gate_and_delta_headers(gate, ("base", "side-0"))
    assert polluted == clean, (clean, polluted)


def test_the_header_does_not_depend_on_unrelated_accepted_runs(gate):
    """Another story's accepted run at the base (the integration branch reached it) leaves an
    explicit --base's header unchanged."""
    write_spec(gate, "story B\n")
    head_a = _git(gate.repo, gate.env, "rev-parse", "HEAD")
    head_b = commit_change(gate.repo, gate.env, "story B\n")
    headers = []
    for label in ("before", "after"):
        if label == "after":
            _git(gate.repo, gate.env, "checkout", "-q", head_a)
            write_spec(gate, "story A\n")
            gate.accept_full_run("base")
            _git(gate.repo, gate.env, "checkout", "-q", "-")
            write_spec(gate, "story B\n")
        for story_base in (None, head_a):
            assert gate.preflight(base=head_a, story_base=story_base).returncode == 0
            copy = gate.scratch / f"story-b-sweep-{label}-{story_base}.md"
            sweep = gate.run_phase("sweep", capturing_agent(gate.scratch / "b.launched", copy),
                                   base=head_a, story_base=story_base)
            assert sweep.returncode == 0, sweep.stdout + sweep.stderr
            headers.append(header_lines(copy.read_text()))
    assert headers[0] == headers[2] == [
        NOT_SUPPLIED, f"DELTA-BASE: {head_a} {head_a}", f"REVIEWED RANGE: {head_a}...{head_b}"], headers
    assert headers[1] == headers[3] == [
        f"STORY-BASE: {head_a} {head_a}", f"DELTA-BASE: {head_a} {head_a}",
        f"REVIEWED RANGE: {head_a}...{head_b}"], headers


def store_listing(gate: Gate) -> list[str]:
    out_base = Path(_git(gate.repo, gate.env, "rev-parse", "--path-format=absolute",
                         "--git-path", "adversarial-pipeline"))
    # A retained arbitration copy is named by its UTC time; that part is not about the story base.
    return sorted(re.sub(r"round-\d{8}T\d{6}Z-", "round-<time>-", str(p.relative_to(out_base)))
                  for p in out_base.rglob("*"))


def test_no_run_shape_stores_a_story_base(tmp_path):
    """The story base is never stored: the same run with and without --story-base leaves the same
    store listing, and no run shape creates a story-base or provenance file."""
    listings = []
    for label, story_base in (("without", None), ("with", "base")):
        env = fixed_env(tmp_path / label)
        (tmp_path / label).mkdir(exist_ok=True)
        repo, _ = make_repo(tmp_path / label, env)
        scratch = tmp_path / label / "session-scratch"
        scratch.mkdir()
        gate = Gate(repo, scratch, env, tmp_path / label / "spec.txt")
        write_spec(gate)
        assert gate.preflight(story_base=story_base).returncode == 0
        for phase in ("sweep", "hunt", "arbitrate"):
            result = gate.run_phase(phase, report_agent(scratch / f"{phase}.launched"), story_base=story_base)
            assert result.returncode == 0, result.stdout + result.stderr
        listings.append(store_listing(gate))
        if story_base:
            # Every other run shape: --delta, and an explicit base at the accepted head.
            head = _git(repo, env, "rev-parse", "HEAD")
            commit_change(repo, env, "three\n")
            for kwargs in ({"delta": True, "story_base": "base"}, {"base": head, "story_base": "base"}):
                assert gate.preflight(**kwargs).returncode == 0
                result = gate.run_phase("sweep", report_agent(scratch / "s.launched"), **kwargs)
                assert result.returncode == 0, result.stdout + result.stderr
            names = store_listing(gate)
            assert not [n for n in names if re.search(r"story|provenance", n, re.I)], names
    assert listings[0] == listings[1], listings


def test_the_documented_re_gate_names_an_integration_branch_that_is_not_the_default(gate):
    """The documented re-gate passes --delta --story-base origin/<integration branch>, so the
    dossier names that branch's merge base with HEAD, not any other base."""
    base_a = _git(gate.repo, gate.env, "rev-parse", "base^{commit}")
    integration_b = _git(gate.repo, gate.env, "rev-parse", "HEAD")
    _git(gate.repo, gate.env, "update-ref", "refs/remotes/origin/integration", integration_b)
    write_spec(gate)
    commit_change(gate.repo, gate.env, "story commit C\n")
    gate.accept_full_run("origin/integration")
    head_c = _git(gate.repo, gate.env, "rev-parse", "HEAD~0")
    head_d = commit_change(gate.repo, gate.env, "story commit D\n")
    pre = gate.preflight(delta=True, story_base="origin/integration")
    assert pre.returncode == 0, pre.stdout + pre.stderr
    copy = gate.scratch / "integration-sweep.md"
    sweep = gate.run_phase("sweep", capturing_agent(gate.scratch / "integ.launched", copy), delta=True,
                           story_base="origin/integration")
    assert sweep.returncode == 0, sweep.stdout + sweep.stderr
    assert header_lines(copy.read_text()) == [
        f"STORY-BASE: origin/integration {integration_b}",
        f"DELTA-BASE: {head_c} {head_c}",
        f"REVIEWED RANGE: {head_c}...{head_d}",
    ], copy.read_text()
    assert integration_b != base_a
    skill = (ROOT / "skills" / "adversarial-review-pipeline" / "SKILL.md").read_text()
    assert "--delta --story-base origin/<integration branch>" in skill


def runs_in_store(gate: Gate) -> list[str]:
    out_base = Path(_git(gate.repo, gate.env, "rev-parse", "--path-format=absolute",
                         "--git-path", "adversarial-pipeline"))
    return sorted(p.name for p in (out_base / "runs").iterdir())


def test_a_base_older_than_the_previous_accepted_head_reviews_that_range(gate):
    write_spec(gate)
    gate.accept_full_run("base")
    base_a = _git(gate.repo, gate.env, "rev-parse", "base^{commit}")
    head_b = _git(gate.repo, gate.env, "rev-parse", "HEAD")
    commit_change(gate.repo, gate.env, "three\n")
    Gate(gate.repo, gate.scratch, gate.env, gate.spec).accept_full_run(head_b)
    head_e = commit_change(gate.repo, gate.env, "four\n")
    pre = gate.preflight(base=head_b, story_base="base")
    assert pre.returncode == 0, pre.stdout + pre.stderr
    copy = gate.scratch / "sweep-dossier-copy.md"
    sweep = gate.run_phase("sweep", capturing_agent(gate.scratch / "reuse-sweep.launched", copy),
                           base=head_b, story_base="base")
    assert sweep.returncode == 0, sweep.stdout + sweep.stderr
    dossier = copy.read_text()
    assert header_lines(dossier) == [
        f"STORY-BASE: base {base_a}", f"DELTA-BASE: {head_b} {head_b}",
        f"REVIEWED RANGE: {head_b}...{head_e}",
    ], dossier


def test_the_miss_reasons_identity_mismatch_and_spec_mismatch_are_reported(gate):
    write_spec(gate, "spec one\n")
    gate.accept_full_run("base")
    # A one-byte change is an identity mismatch.
    commit_change(gate.repo, gate.env, "twO\n")
    assert gate.preflight().returncode == 0
    sweep = gate.run_phase("sweep", report_agent(gate.scratch / "reuse-sweep.launched"))
    assert sweep.returncode == 0, sweep.stdout + sweep.stderr
    assert reuse_line(sweep.stderr) == "reuse: miss reason=identity mismatch", sweep.stderr
    # The same tree with a different spec is a spec mismatch.
    commit_empty(gate.repo, gate.env)
    write_spec(gate, "spec two\n")
    assert gate.preflight().returncode == 0
    sweep = gate.run_phase("sweep", report_agent(gate.scratch / "reuse-sweep-2.launched"))
    assert sweep.returncode == 0, sweep.stdout + sweep.stderr
    assert reuse_line(sweep.stderr) == "reuse: miss reason=spec mismatch", sweep.stderr


def test_a_hit_refused_by_a_missing_local_preflight_is_not_counted(gate):
    write_spec(gate)
    gate.accept_full_run("base")
    commit_empty(gate.repo, gate.env)
    result = gate.run_phase("sweep", report_agent(gate.scratch / "reuse-sweep.launched"))
    assert result.returncode == 13, result.stdout + result.stderr
    assert "reuse: hit" not in result.stderr, result.stderr
    listed = gate.paths().stdout
    assert "reuse_hits 0" in listed, listed
    assert "reused sweep" not in listed, listed


def test_a_no_sweep_hunt_is_not_reused_into_a_sweep_run(gate):
    write_spec(gate)
    assert gate.preflight().returncode == 0
    assert gate.run_phase("hunt", report_agent(gate.scratch / "producing-hunt.launched"),
                          extra=("--no-sweep",)).returncode == 0
    assert gate.run_phase("arbitrate",
                          report_agent(gate.scratch / "producing-arbitrate.launched",
                                       "REVIEW-RAN: yes\nverdict\n"),
                          extra=("--no-sweep",)).returncode == 0
    commit_empty(gate.repo, gate.env)
    assert gate.preflight().returncode == 0
    sweep = gate.run_phase("sweep", report_agent(gate.scratch / "reuse-sweep.launched"))
    assert sweep.returncode == 0, sweep.stdout + sweep.stderr
    hunt_marker = gate.scratch / "reuse-hunt.launched"
    hunt = gate.run_phase("hunt", report_agent(hunt_marker))
    assert hunt.returncode == 0, hunt.stdout + hunt.stderr
    assert hunt_marker.exists(), "a no-sweep hunt was reused into a sweep run"
    assert reuse_line(hunt.stderr).startswith("reuse: miss reason="), hunt.stderr


def test_a_reused_phase_refuses_when_its_producer_lapses(gate):
    write_spec(gate)
    producing = gate.accept_full_run("base")
    commit_empty(gate.repo, gate.env)
    assert gate.preflight().returncode == 0
    assert gate.run_phase("sweep", report_agent(gate.scratch / "reuse-sweep.launched")).returncode == 0
    assert gate.run_phase("hunt", report_agent(gate.scratch / "reuse-hunt.launched")).returncode == 0
    (producing / "phase0-preflight.md.stamp").unlink()
    result = gate.run_phase("arbitrate",
                            report_agent(gate.scratch / "reuse-arbitrate.launched",
                                         "REVIEW-RAN: yes\nverdict\n"))
    assert result.returncode == 13, result.stdout + result.stderr
    assert producing.name in result.stderr, result.stderr


def test_a_reused_phase_refuses_when_the_producer_arbitration_lapses(gate):
    write_spec(gate)
    producing = gate.accept_full_run("base")
    commit_empty(gate.repo, gate.env)
    assert gate.preflight().returncode == 0
    assert gate.run_phase("sweep", report_agent(gate.scratch / "reuse-sweep.launched")).returncode == 0
    assert gate.run_phase("hunt", report_agent(gate.scratch / "reuse-hunt.launched")).returncode == 0
    # Only the producer's arbitration is lost; its phases and preflight still accept.
    (producing / "phase3-arbitration.md.stamp").unlink()
    result = gate.run_phase("arbitrate",
                            report_agent(gate.scratch / "reuse-arbitrate.launched",
                                         "REVIEW-RAN: yes\nverdict\n"))
    assert result.returncode == 13, result.stdout + result.stderr
    assert producing.name in result.stderr, result.stderr


def test_a_fresh_run_reports_four_reuse_misses(gate):
    write_spec(gate)
    assert gate.preflight().returncode == 0
    assert gate.run_phase("sweep", report_agent(gate.scratch / "fresh-sweep.launched")).returncode == 0
    assert gate.run_phase("hunt", report_agent(gate.scratch / "fresh-hunt.launched")).returncode == 0
    assert gate.run_phase("arbitrate", report_agent(gate.scratch / "fresh-arbitrate.launched",
                                                    "REVIEW-RAN: yes\nverdict\n")).returncode == 0
    listed = gate.paths().stdout
    assert "reuse_hits 0" in listed, listed
    assert "reuse_misses 4" in listed, listed


def test_an_explicit_story_base_is_named_as_given(gate):
    """--story-base is taken as given on a non-delta run; one that differs from the base makes it a delta."""
    write_spec(gate)
    head_b = _git(gate.repo, gate.env, "rev-parse", "HEAD")
    base_a = _git(gate.repo, gate.env, "rev-parse", "base^{commit}")
    result = gate.preflight(story_base=head_b)
    assert result.returncode == 0, result.stdout + result.stderr
    copy = gate.scratch / "explicit-story-base.md"
    run = gate.run_phase("sweep", capturing_agent(gate.scratch / "sweep.launched", copy),
                         story_base=head_b)
    assert run.returncode == 0, run.stdout + run.stderr
    assert header_lines(copy.read_text()) == [
        f"STORY-BASE: {head_b} {head_b}", f"DELTA-BASE: base {base_a}",
        f"REVIEWED RANGE: {base_a}...{head_b}",
    ], copy.read_text()


def make_repo_with_mid(tmp_path, env, name="repo"):
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, env, "init", "-q", "--initial-branch=main")
    _git(repo, env, "config", "core.autocrlf", "false")
    _git(repo, env, "config", "commit.gpgsign", "false")
    (repo / "tracked.txt").write_text("one\n")
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "a")
    _git(repo, env, "tag", "base")
    (repo / "mid.txt").write_text("mid\n")
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "x")
    mid = _git(repo, env, "rev-parse", "HEAD")
    (repo / "tracked.txt").write_text("two\n")
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "b")
    return repo, mid


def test_delta_with_two_accepted_bases_at_one_head_uses_the_tie_break(tmp_path):
    env = fixed_env(tmp_path)
    repo, mid = make_repo_with_mid(tmp_path, env)
    scratch = tmp_path / "session-scratch"
    scratch.mkdir()
    spec = tmp_path / "spec.txt"
    spec.write_text(SPEC_TEXT)
    gate = Gate(repo, scratch, env, spec)
    first = gate.accept_full_run("base")
    second = Gate(repo, scratch, env, spec).accept_full_run(mid)
    commit_change(repo, env, "three\n")
    listed = gate.paths(delta=True)
    assert listed.returncode == 0, listed.stdout + listed.stderr
    run = next(line.split(" ", 1)[1] for line in listed.stdout.splitlines()
               if line.startswith("run "))
    # Both accepted runs share head B, so the delta base is B whichever run the tie-break names.
    base = Path(run).name.split("-")[0]
    assert base == Path(first).name.split("-")[1] == Path(second).name.split("-")[1], run


def test_a_failed_reuse_install_reports_a_miss_and_exits_15(gate):
    """A copy that fails while installing a reused artifact still prints one reuse line, leaves no
    partial artifact, and exits 15 with the cause."""
    write_spec(gate)
    gate.accept_full_run("base")
    commit_empty(gate.repo, gate.env)
    assert gate.preflight().returncode == 0
    shim = gate.scratch / "shim"
    shim.mkdir()
    real_cp = shutil.which("cp", path=gate.env["PATH"])
    (shim / "cp").write_text(
        "#!/bin/sh\n"
        'for a in "$@"; do case "$a" in */phase1-sweep.md) echo "cp: forced failure" >&2; exit 1;; esac; done\n'
        f'exec {real_cp} "$@"\n'
    )
    (shim / "cp").chmod(0o755)
    env = dict(gate.env, PATH=f"{shim}:{gate.env['PATH']}")
    failing = Gate(gate.repo, gate.scratch, env, gate.spec)
    marker = gate.scratch / "sweep.launched"
    result = failing.run_phase("sweep", report_agent(marker))
    assert result.returncode == 15, result.stdout + result.stderr
    assert one_reuse_line(result.stderr) == "reuse: miss reason=no accepted run", result.stderr
    assert "could not copy the reused sweep artifact" in result.stderr, result.stderr
    assert not marker.exists()
    artifacts = gate.artifacts()
    assert not artifacts["sweep"].exists()
    listed = gate.paths().stdout
    # The preflight's miss and the sweep's: the failed install is counted, not dropped.
    assert re.search(r"^reuse_misses 2$", listed, re.M), listed
    assert re.search(r"^reuse_hits 0$", listed, re.M), listed


def test_delta_resolution_asks_git_once_per_distinct_head(tmp_path):
    """Two accepted runs share one head: `paths --delta` checks that head's ancestry and date once."""
    env = fixed_env(tmp_path)
    repo, mid = make_repo_with_mid(tmp_path, env)
    scratch = tmp_path / "session-scratch"
    scratch.mkdir()
    spec = tmp_path / "spec.txt"
    spec.write_text(SPEC_TEXT)
    Gate(repo, scratch, env, spec).accept_full_run("base")
    Gate(repo, scratch, env, spec).accept_full_run(mid)
    commit_change(repo, env, "three\n")
    shim = tmp_path / "git-shim"
    shim.mkdir()
    log = tmp_path / "git.log"
    real_git = shutil.which("git", path=env["PATH"])
    (shim / "git").write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> {log}\nexec {real_git} "$@"\n')
    (shim / "git").chmod(0o755)
    counted = dict(env, PATH=f"{shim}:{env['PATH']}")
    listed = Gate(repo, scratch, counted, spec).paths(delta=True)
    assert listed.returncode == 0, listed.stdout + listed.stderr
    calls = log.read_text().splitlines()
    assert sum("merge-base --is-ancestor" in c for c in calls) == 1, calls
    assert sum(c.startswith("show -s") for c in calls) <= 1, calls


def test_a_producer_whose_arbitrate_was_rerun_still_counts_as_lapsed(gate):
    """The append-only acceptance log survives a destructive arbitrate re-run (round 3 High)."""
    write_spec(gate)
    producing = gate.accept_full_run("base")
    failed = gate.run_phase("arbitrate", report_agent(gate.scratch / "repeat-arbitrate.launched",
                                                      "not a review\n"))
    assert failed.returncode != 0, failed.stdout + failed.stderr
    assert (producing / "arbitrate.accepted.log").exists()
    assert not (producing / "phase3-arbitration.md.stamp").exists()
    commit_empty(gate.repo, gate.env)
    assert gate.preflight().returncode == 0
    result = gate.run_phase("sweep", report_agent(gate.scratch / "reuse-sweep.launched"))
    assert result.returncode == 13, result.stdout + result.stderr
    assert "reuse: miss reason=acceptance lapsed" in result.stderr, result.stderr
    assert producing.name in result.stderr, result.stderr


def test_a_producer_whose_preflight_was_rerun_still_counts_as_lapsed(gate):
    """A preflight re-run discards the live model stamps; the acceptance log still proves a lapse."""
    write_spec(gate)
    producing = gate.accept_full_run("base")
    assert gate.preflight().returncode == 0
    assert not (producing / "phase3-arbitration.md.stamp").exists()
    assert (producing / "arbitrate.accepted.log").exists()
    commit_empty(gate.repo, gate.env)
    assert gate.preflight().returncode == 0
    result = gate.run_phase("sweep", report_agent(gate.scratch / "reuse-sweep.launched"))
    assert result.returncode == 13, result.stdout + result.stderr
    assert "reuse: miss reason=acceptance lapsed" in result.stderr, result.stderr
    assert producing.name in result.stderr, result.stderr


@pytest.mark.parametrize("order", ["base-first", "delta-first"])
def test_delta_and_base_together_are_a_usage_error(gate, order):
    """--base and --delta are mutually exclusive on every command, in either order, before any run state."""
    pair = ["--base", "base", "--delta"] if order == "base-first" else ["--delta", "--base", "base"]
    marker = gate.scratch / "both.launched"
    for args in (["preflight", "--full-suite", "off", "--scratch", str(gate.scratch)],
                 ["run", "sweep", "--scratch", str(gate.scratch), "--agent-cmd", report_agent(marker),
                  "--model", "test/model"],
                 ["paths"]):
        result = run_script(*args, "--repo", str(gate.repo), *pair, "--story-base", "base", env=gate.env)
        assert result.returncode == 2, result.stdout + result.stderr
        assert "do not also pass --base" in result.stderr, result.stderr
    assert not marker.exists()
    out_base = Path(_git(gate.repo, gate.env, "rev-parse", "--path-format=absolute",
                         "--git-path", "adversarial-pipeline"))
    assert not (out_base / "runs").exists() or not any((out_base / "runs").iterdir())


def test_sweep_still_runs_when_no_sweep_is_passed(gate):
    """Compatibility: a driver that passes --no-sweep uniformly may still run an explicit sweep."""
    write_spec(gate)
    pre = gate.preflight()
    assert pre.returncode == 0, pre.stdout + pre.stderr
    marker = gate.scratch / "sweep.launched"
    result = gate.run_phase("sweep", report_agent(marker), extra=("--no-sweep",))
    assert result.returncode == 0, result.stdout + result.stderr
    assert marker.exists(), result.stderr


def test_a_story_base_that_is_not_an_ancestor_is_kept_as_provenance(gate):
    """A re-gate may name an integration tip the branch does not contain: it is provenance only."""
    write_spec(gate)
    _git(gate.repo, gate.env, "checkout", "-q", "base")
    _git(gate.repo, gate.env, "commit", "-q", "--allow-empty", "-m", "sibling")
    sibling = _git(gate.repo, gate.env, "rev-parse", "HEAD")
    _git(gate.repo, gate.env, "checkout", "-q", "-")
    result = gate.preflight(story_base=sibling)
    assert result.returncode == 0, result.stdout + result.stderr
    copy = gate.scratch / "sweep-dossier-copy.md"
    result = gate.run_phase("sweep", capturing_agent(gate.scratch / "sweep.launched", copy),
                            story_base=sibling)
    assert result.returncode == 0, result.stdout + result.stderr
    dossier = copy.read_text()
    head = _git(gate.repo, gate.env, "rev-parse", "HEAD")
    base_sha = _git(gate.repo, gate.env, "rev-parse", "base^{commit}")
    # The story base names the given ref and its merge base with HEAD.
    assert f"STORY-BASE: {sibling} {base_sha}" in dossier, dossier
    assert f"REVIEWED RANGE: {base_sha}...{head}" in dossier, dossier


def test_a_first_gate_on_a_moved_integration_tip_prints_the_range_it_reviewed(gate):
    """The documented first gate (`--base <tip> --story-base <tip>`) on a tip HEAD does not contain."""
    write_spec(gate)
    _git(gate.repo, gate.env, "checkout", "-q", "base")
    (gate.repo / "moved.txt").write_text("integration moved\n")
    _git(gate.repo, gate.env, "add", "moved.txt")
    _git(gate.repo, gate.env, "commit", "-q", "-m", "integration moved")
    tip = _git(gate.repo, gate.env, "rev-parse", "HEAD")
    _git(gate.repo, gate.env, "checkout", "-q", "-")
    result = gate.preflight(base=tip, story_base=tip)
    assert result.returncode == 0, result.stdout + result.stderr
    copy = gate.scratch / "sweep-dossier-copy.md"
    result = gate.run_phase("sweep", capturing_agent(gate.scratch / "sweep.launched", copy),
                            base=tip, story_base=tip)
    assert result.returncode == 0, result.stdout + result.stderr
    head = _git(gate.repo, gate.env, "rev-parse", "HEAD")
    fork = _git(gate.repo, gate.env, "rev-parse", "base^{commit}")
    assert header_lines(copy.read_text()) == [
        f"STORY-BASE: {tip} {fork}", f"DELTA-BASE: {tip} {tip}", f"REVIEWED RANGE: {tip}...{head}"]
    # Replaying the printed range gives the reviewed diff, without the integration-only file.
    replay = _git(gate.repo, gate.env, "diff", "--name-only", f"{tip}...{head}")
    assert "moved.txt" not in replay.split(), replay


def test_a_user_attributes_file_cannot_hide_a_textual_change(tmp_path):
    env = fixed_env(tmp_path)
    attrs = tmp_path / "user-attributes"
    attrs.write_text("*.py -diff\n")
    config = tmp_path / "user.gitconfig"
    config.write_text(f"[core]\n\tattributesFile = {attrs}\n")
    env["GIT_CONFIG_GLOBAL"] = str(config)
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, env, "init", "-q", "--initial-branch=main")
    _git(repo, env, "config", "core.autocrlf", "false")
    _git(repo, env, "config", "commit.gpgsign", "false")
    (repo / "app.py").write_text(APP_BASE)
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "base")
    _git(repo, env, "tag", "base")
    (repo / "app.py").write_text(APP_HEAD)
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "head")
    scratch = tmp_path / "session-scratch"
    scratch.mkdir()
    spec = tmp_path / "spec.txt"
    spec.write_text(SPEC_TEXT)
    result = run_script("preflight", "--full-suite", "off", "--repo", str(repo), "--base", "base",
                        "--test-cmd", "true", "--scratch", str(scratch), env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    result = run_script("dossier", "sweep", "--repo", str(repo), "--base", "base",
                        "--spec", str(spec), "--scratch", str(scratch), env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    dossier = Path(result.stdout.strip().splitlines()[-1]).read_text()
    diff = dossier.split("===== DIFF (", 1)[1]
    assert "def mean" in diff and "-    return 'value: ' + str(x)" in diff, diff
    assert "Binary files" not in diff, "a user attributes file turned a textual change binary"


def test_a_committed_gitattributes_still_controls_the_embedded_diff(tmp_path):
    """The head's own .gitattributes stay the attribute source; only user and clone files are out."""
    env = fixed_env(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, env, "init", "-q", "--initial-branch=main")
    _git(repo, env, "config", "core.autocrlf", "false")
    _git(repo, env, "config", "commit.gpgsign", "false")
    (repo / "app.py").write_text(APP_BASE)
    (repo / ".gitattributes").write_text("app.py -diff\n")
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "base")
    _git(repo, env, "tag", "base")
    (repo / "app.py").write_text(APP_HEAD)
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "head")
    scratch = tmp_path / "session-scratch"
    scratch.mkdir()
    spec = tmp_path / "spec.txt"
    spec.write_text(SPEC_TEXT)
    result = run_script("preflight", "--full-suite", "off", "--repo", str(repo), "--base", "base",
                        "--test-cmd", "true", "--scratch", str(scratch), env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    result = run_script("dossier", "sweep", "--repo", str(repo), "--base", "base",
                        "--spec", str(spec), "--scratch", str(scratch), env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    dossier = Path(result.stdout.strip().splitlines()[-1]).read_text()
    diff = dossier.split("===== DIFF (", 1)[1]
    assert "Binary files" in diff and "def mean" not in diff, diff


@pytest.mark.parametrize("channel", ["global", "count", "parameters"])
def test_a_host_diff_driver_cannot_turn_a_committed_text_path_binary(tmp_path, channel):
    """A committed attribute may name a driver, but the host's definition of it must not decide."""
    env = fixed_env(tmp_path)
    if channel == "global":
        hostile = tmp_path / "host.gitconfig"
        hostile.write_text("[diff \"evil\"]\n\tbinary = true\n")
        env["GIT_CONFIG_GLOBAL"] = str(hostile)
    elif channel == "count":
        # The command scope is the other channel a host can smuggle a definition through.
        env["GIT_CONFIG_COUNT"] = "1"
        env["GIT_CONFIG_KEY_0"] = "diff.evil.binary"
        env["GIT_CONFIG_VALUE_0"] = "true"
    else:
        env["GIT_CONFIG_PARAMETERS"] = "'diff.evil.binary'='true'"
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, env, "init", "-q", "--initial-branch=main")
    _git(repo, env, "config", "core.autocrlf", "false")
    _git(repo, env, "config", "commit.gpgsign", "false")
    (repo / "app.py").write_text(APP_BASE)
    (repo / ".gitattributes").write_text("app.py diff=evil\n")
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "base")
    _git(repo, env, "tag", "base")
    (repo / "app.py").write_text(APP_HEAD)
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "head")
    scratch = tmp_path / "session-scratch"
    scratch.mkdir()
    spec = tmp_path / "spec.txt"
    spec.write_text(SPEC_TEXT)
    result = run_script("preflight", "--full-suite", "off", "--repo", str(repo), "--base", "base",
                        "--test-cmd", "true", "--scratch", str(scratch), env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    result = run_script("dossier", "sweep", "--repo", str(repo), "--base", "base",
                        "--spec", str(spec), "--scratch", str(scratch), env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    dossier = Path(result.stdout.strip().splitlines()[-1]).read_text()
    diff = dossier.split("===== DIFF (", 1)[1]
    assert "def mean" in diff and "Binary files" not in diff, diff


def test_a_host_rename_limit_does_not_change_exclusions_or_the_embedded_diff(tmp_path):
    """Renames are enumerated through the renderer's isolated context, so both sides stay excluded."""
    default_env = fixed_env(tmp_path / "default")
    hostile_env = fixed_env(tmp_path / "hostile")
    config = tmp_path / "host.gitconfig"
    config.write_text("[diff]\n\trenameLimit = 1\n")
    hostile_env["GIT_CONFIG_GLOBAL"] = str(config)

    def build(env: dict[str, str], root: Path) -> Path:
        root.mkdir()
        repo = root / "repo"
        repo.mkdir()
        _git(repo, env, "init", "-q", "--initial-branch=main")
        _git(repo, env, "config", "core.autocrlf", "false")
        _git(repo, env, "config", "commit.gpgsign", "false")
        lines = "".join(f"line {i}\n" for i in range(1, 21))
        for name in ("gen-a.txt", "gen-b.txt"):
            (repo / name).write_text(lines)
        _git(repo, env, "add", "-A")
        _git(repo, env, "commit", "-q", "-m", "base")
        _git(repo, env, "tag", "base")
        changed = lines.replace("line 5\n", "line five changed\n")
        for old, new in (("gen-a.txt", "dst-a.txt"), ("gen-b.txt", "dst-b.txt")):
            (repo / old).rename(repo / new)
            (repo / new).write_text(changed)
        (repo / ".gitattributes").write_text("gen-a.txt linguist-generated\ngen-b.txt linguist-generated\n")
        _git(repo, env, "add", "-A")
        _git(repo, env, "commit", "-q", "-m", "renamed")
        return repo

    def dossier_bytes(env: dict[str, str], root: Path) -> bytes:
        repo = build(env, root)
        scratch = root / "scratch"
        scratch.mkdir()
        spec = root / "spec.txt"
        spec.write_text(SPEC_TEXT)
        pre = run_script("preflight", "--full-suite", "off", "--repo", str(repo), "--base", "base",
                         "--test-cmd", "true", "--scratch", str(scratch), env=env)
        assert pre.returncode == 0, pre.stdout + pre.stderr
        result = run_script("dossier", "sweep", "--repo", str(repo), "--base", "base",
                            "--spec", str(spec), "--scratch", str(scratch), env=env)
        assert result.returncode == 0, result.stdout + result.stderr
        path = Path(result.stdout.strip().splitlines()[-1])
        checkout = next(line[len("CHECKOUT: "):] for line in result.stderr.splitlines()
                        if line.startswith("CHECKOUT: "))
        text = path.read_text().replace(checkout, "<CHECKOUT>").replace(str(scratch), "<SCRATCH>")
        base_sha = _git(repo, env, "rev-parse", "base^{commit}")
        head_sha = _git(repo, env, "rev-parse", "HEAD")
        return text.replace(base_sha, "<BASE>").replace(head_sha, "<HEAD>").encode()

    default_text = dossier_bytes(default_env, tmp_path / "default" / "run")
    hostile_text = dossier_bytes(hostile_env, tmp_path / "hostile" / "run")
    assert default_text == hostile_text
    text = default_text.decode()
    excluded = text.split("===== EXCLUDED", 1)[1].split("===== DIFF (", 1)[0]
    rows = sorted(line for line in excluded.splitlines() if line.startswith('"'))
    assert rows == [
        '"dst-a.txt" | linguist-generated',
        '"dst-b.txt" | linguist-generated',
        '"gen-a.txt" | linguist-generated',
        '"gen-b.txt" | linguist-generated',
    ], rows
    diff = text.split("===== DIFF (", 1)[1]
    assert "line five changed" not in diff, diff
    assert "diff --git a/.gitattributes b/.gitattributes" in diff, diff


def test_rename_pairing_stays_exhaustive_above_a_bounded_host_limit(tmp_path):
    """1100 edited renames: a host rename limit must not drop a generated destination from EXCLUDED."""
    env = fixed_env(tmp_path)
    config = tmp_path / "host.gitconfig"
    config.write_text("[diff]\n\trenameLimit = 5\n")
    env["GIT_CONFIG_GLOBAL"] = str(config)
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, env, "init", "-q", "--initial-branch=main")
    _git(repo, env, "config", "core.autocrlf", "false")
    _git(repo, env, "config", "commit.gpgsign", "false")
    count = 1100

    def body(i: int, edited: bool) -> str:
        return "".join(f"file {i} line {n}{' changed' if edited and n == 5 else ''}\n"
                       for n in range(1, 11))

    for i in range(count):
        (repo / f"src{i:04d}.txt").write_text(body(i, False))
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "base")
    _git(repo, env, "tag", "base")
    rules = []
    for i in range(count):
        (repo / f"src{i:04d}.txt").rename(repo / f"dst{i:04d}.txt")
        (repo / f"dst{i:04d}.txt").write_text(body(i, True))
        rules.append(f"src{i:04d}.txt linguist-generated")
    (repo / ".gitattributes").write_text("\n".join(rules) + "\n")
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "renamed")
    scratch = tmp_path / "session-scratch"
    scratch.mkdir()
    spec = tmp_path / "spec.txt"
    spec.write_text(SPEC_TEXT)
    pre = run_script("preflight", "--full-suite", "off", "--repo", str(repo), "--base", "base",
                     "--test-cmd", "true", "--scratch", str(scratch), env=env)
    assert pre.returncode == 0, pre.stdout + pre.stderr
    result = run_script("dossier", "sweep", "--repo", str(repo), "--base", "base",
                        "--spec", str(spec), "--scratch", str(scratch), env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    text = Path(result.stdout.strip().splitlines()[-1]).read_text()
    excluded = text.split("===== EXCLUDED", 1)[1].split("===== DIFF (", 1)[0]
    rows = [line for line in excluded.splitlines() if line.startswith('"')]
    assert len(rows) == 2 * count, f"{len(rows)} excluded rows, expected {2 * count}"
    diff = text.split("===== DIFF (", 1)[1]
    assert "line 5 changed" not in diff, "a generated destination's content reached the diff"
    # The blueprint keeps the story-base rendering policy: above the rename ceiling it shows the
    # changes as additions and deletions, not as renames.
    blueprint = text.split("===== BLUEPRINT", 1)[1].split("===== EXCLUDED", 1)[0]
    assert "=>" not in blueprint, "the blueprint's rename policy changed"


def test_the_diffstat_keeps_gits_default_allocation_at_the_pinned_width(tmp_path):
    """AC4: pinning the reference width must not change an ordinary non-delta diffstat."""
    env = fixed_env(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, env, "init", "-q", "--initial-branch=main")
    _git(repo, env, "config", "core.autocrlf", "false")
    _git(repo, env, "config", "commit.gpgsign", "false")
    # 52 characters: git's default name column at 80 keeps it whole, while a fixed
    # --stat-name-width=50 truncates it, so this row proves the default allocation is retained.
    long_path = "src/" + "d" * 40 + "/file.py"
    (repo / long_path).parent.mkdir(parents=True)
    (repo / long_path).write_text("one\n" * 40)
    (repo / "app.py").write_text(APP_BASE)
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "base")
    _git(repo, env, "tag", "base")
    (repo / long_path).write_text("two\n" * 40)
    (repo / "app.py").write_text(APP_HEAD)
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "head")
    scratch = tmp_path / "session-scratch"
    scratch.mkdir()
    spec = tmp_path / "spec.txt"
    spec.write_text(SPEC_TEXT)
    result = run_script("preflight", "--full-suite", "off", "--repo", str(repo), "--base", "base",
                        "--test-cmd", "true", "--scratch", str(scratch), env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    result = run_script("dossier", "sweep", "--repo", str(repo), "--base", "base",
                        "--spec", str(spec), "--scratch", str(scratch), env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    dossier = Path(result.stdout.strip().splitlines()[-1]).read_text()
    blueprint = dossier.split("===== BLUEPRINT", 1)[1].split("\n\n", 1)[0]
    blueprint = blueprint.split("\n", 1)[1].rstrip("\n")
    plain = _git(repo, env, "diff", "--stat", "--stat-width=80", "base...HEAD")
    assert blueprint.lstrip() == plain.lstrip(), (
        f"dossier blueprint:\n{blueprint}\nplain git:\n{plain}")


def test_a_producer_that_depends_on_this_run_is_not_reused(gate):
    """Rerunning a run must not reuse a producer whose chain reaches that same run."""
    write_spec(gate)
    producing = gate.accept_full_run("base")
    commit_empty(gate.repo, gate.env)
    assert gate.preflight().returncode == 0
    assert gate.run_phase("sweep", report_agent(gate.scratch / "q-sweep.launched")).returncode == 0
    assert gate.run_phase("hunt", report_agent(gate.scratch / "q-hunt.launched")).returncode == 0
    assert gate.run_phase("arbitrate", report_agent(gate.scratch / "q-arbitrate.launched",
                                                    "REVIEW-RAN: yes\nverdict\n")).returncode == 0
    # The later run depends on the earlier one, so rerunning the earlier run must not reuse it.
    _git(gate.repo, gate.env, "checkout", "-q", producing.name.split("-")[1])
    marker = gate.scratch / "rerun-sweep.launched"
    result = gate.run_phase("sweep", report_agent(marker))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "reuse: hit" not in result.stderr, result.stderr
    assert marker.exists(), "the rerun did not launch a fresh sweep"


def test_a_live_stamp_for_another_spec_does_not_hide_the_recorded_lapse(gate):
    """A producer accepted for this spec and later re-stamped for another spec must refuse, not launch."""
    write_spec(gate, "spec one\n")
    producing = gate.accept_full_run("base")
    # Re-stamp the producer's live chain with a different spec.
    write_spec(gate, "spec two\n")
    assert gate.preflight().returncode == 0
    assert gate.run_phase("sweep", report_agent(gate.scratch / "other-spec-sweep.launched")).returncode == 0
    commit_empty(gate.repo, gate.env)
    write_spec(gate, "spec one\n")
    assert gate.preflight().returncode == 0
    result = gate.run_phase("sweep", report_agent(gate.scratch / "reuse-sweep.launched"))
    assert result.returncode == 13, result.stdout + result.stderr
    assert "reuse: miss reason=acceptance lapsed" in result.stderr, result.stderr
    assert producing.name in result.stderr, result.stderr


def test_a_producer_accepted_for_another_spec_does_not_block_a_fresh_sweep(gate):
    """An acceptance for spec A must not be borrowed as a lapse for spec B on the same trees."""
    write_spec(gate, "spec one\n")
    gate.accept_full_run("base")
    write_spec(gate, "spec two\n")
    commit_empty(gate.repo, gate.env)
    assert gate.preflight().returncode == 0
    marker = gate.scratch / "reuse-sweep.launched"
    result = gate.run_phase("sweep", report_agent(marker))
    assert result.returncode == 0, result.stdout + result.stderr
    assert marker.exists(), "a producer accepted for another spec blocked a fresh sweep"
    assert "acceptance lapsed" not in result.stderr, result.stderr


def test_delta_breaks_a_divergent_maximal_tie_on_committer_date(tmp_path):
    env = fixed_env(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, env, "init", "-q", "--initial-branch=main")
    _git(repo, env, "config", "core.autocrlf", "false")
    _git(repo, env, "config", "commit.gpgsign", "false")
    (repo / "tracked.txt").write_text("root\n")
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "a")
    _git(repo, env, "tag", "base")
    _git(repo, env, "checkout", "-q", "-b", "side1")
    (repo / "tracked.txt").write_text("p1\n")
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "p1")
    p1 = _git(repo, env, "rev-parse", "HEAD")
    _git(repo, env, "checkout", "-q", "base")
    _git(repo, env, "checkout", "-q", "-b", "side2")
    (repo / "extra.txt").write_text("p2\n")
    _git(repo, env, "add", "-A")
    later = {**env, "GIT_COMMITTER_DATE": "2026-01-02T00:00:00+0000"}
    subprocess.run(["git", "commit", "-q", "-m", "p2"], cwd=repo, env=later, check=True)
    p2 = _git(repo, env, "rev-parse", "HEAD")
    _git(repo, env, "checkout", "-q", "side2")
    _git(repo, env, "merge", "-q", "--no-ff", "-m", "merge", "side1")
    merge = _git(repo, env, "rev-parse", "HEAD")
    scratch = tmp_path / "session-scratch"
    scratch.mkdir()
    spec = tmp_path / "spec.txt"
    spec.write_text(SPEC_TEXT)
    # Accept a run at each divergent head, then ask for the delta at the merge.
    for head in (p1, p2):
        _git(repo, env, "checkout", "-q", head)
        assert Gate(repo, scratch, env, spec).accept_full_run("base").name.endswith(head)
    _git(repo, env, "checkout", "-q", merge)
    listed = Gate(repo, scratch, env, spec).paths(delta=True)
    assert listed.returncode == 0, listed.stdout + listed.stderr
    run = next(line.split(" ", 1)[1] for line in listed.stdout.splitlines()
               if line.startswith("run "))
    assert Path(run).name.split("-")[0] == p2, f"expected the later committer date {p2}, got {run}"


def test_a_never_accepted_attempt_at_a_shared_head_does_not_block_reuse(tmp_path):
    env = fixed_env(tmp_path)
    repo, mid = make_repo_with_mid(tmp_path, env)
    scratch = tmp_path / "session-scratch"
    scratch.mkdir()
    spec = tmp_path / "spec.txt"
    spec.write_text(SPEC_TEXT)
    gate = Gate(repo, scratch, env, spec)
    gate.accept_full_run("base")                       # A-B accepted, retains a round at B
    # X-B runs its sweep and hunt but its arbitration fails, so it was never accepted.
    assert gate.preflight(mid).returncode == 0
    assert gate.run_phase("sweep", report_agent(scratch / "failed-sweep.launched"), base=mid).returncode == 0
    assert gate.run_phase("hunt", report_agent(scratch / "failed-hunt.launched"), base=mid).returncode == 0
    failed = gate.run_phase("arbitrate", report_agent(scratch / "failed-arbitrate.launched",
                                                      "not a review\n"), base=mid)
    assert failed.returncode != 0, failed.stdout + failed.stderr
    # A new head with X-B's tree identity must launch fresh, not treat X-B as lapsed.
    commit_empty(repo, env)
    assert gate.preflight(mid).returncode == 0
    marker = scratch / "fresh-sweep.launched"
    sweep = gate.run_phase("sweep", report_agent(marker), base=mid)
    assert sweep.returncode == 0, sweep.stdout + sweep.stderr
    assert marker.exists(), "a never-accepted attempt blocked a fresh sweep"
    assert reuse_line(sweep.stderr) == "reuse: miss reason=no accepted run", sweep.stderr


def test_a_two_hop_reuse_chain_follows_provenance(gate):
    write_spec(gate)
    producer = gate.accept_full_run("base")
    commit_empty(gate.repo, gate.env)
    assert gate.preflight().returncode == 0
    assert gate.run_phase("sweep", report_agent(gate.scratch / "q-sweep.launched")).returncode == 0
    assert gate.run_phase("hunt", report_agent(gate.scratch / "q-hunt.launched")).returncode == 0
    assert gate.run_phase("arbitrate", report_agent(gate.scratch / "q-arbitrate.launched",
                                                    "REVIEW-RAN: yes\nverdict\n")).returncode == 0
    middle = gate.run_dir()
    commit_empty(gate.repo, gate.env)
    assert gate.preflight().returncode == 0
    assert gate.run_phase("sweep", report_agent(gate.scratch / "r-sweep.launched")).returncode == 0
    assert gate.run_phase("hunt", report_agent(gate.scratch / "r-hunt.launched")).returncode == 0
    second = gate.run_dir()
    assert (middle / "sweep.reuse").read_text().splitlines()[1] == f"run={producer.name}"
    assert (second / "sweep.reuse").read_text().splitlines()[1] == f"run={middle.name}"
    # Breaking the far end of the chain breaks the consumer's provenance.
    (producer / "phase0-preflight.md.stamp").unlink()
    result = gate.run_phase("arbitrate", report_agent(gate.scratch / "r-arbitrate.launched",
                                                      "REVIEW-RAN: yes\nverdict\n"))
    assert result.returncode == 13, result.stdout + result.stderr
    assert middle.name in result.stderr, result.stderr


# --- AC7 / AC4: deterministic dossier input -------------------------------------------------------

def sweep_dossier_bytes(gate: Gate) -> bytes:
    result = gate.preflight()
    assert result.returncode == 0, result.stdout + result.stderr
    copy = gate.scratch / "dossier-default.md"
    result = gate.run_phase("sweep", capturing_agent(gate.scratch / "sweep.launched", copy))
    assert result.returncode == 0, result.stdout + result.stderr
    return copy.read_bytes()


def hostile_config(path: Path) -> Path:
    # diff.quotePath is the key the story names; core.quotePath is the key git actually reads.
    path.write_text(
        "[diff]\n\talgorithm = patience\n\tnoprefix = true\n\tquotePath = false\n\tcontext = 5\n"
        "[core]\n\tquotePath = false\n\tabbrev = 40\n"
    )
    return path


def dossier_section(text: bytes, header: bytes) -> bytes:
    """The lines from the `===== <header>` line up to the next `=====` section header."""
    lines = text.splitlines(keepends=True)
    start = next(i for i, line in enumerate(lines) if line.startswith(b"===== " + header))
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith(b"===== ")), len(lines))
    return b"".join(lines[start:end])


def test_hostile_git_config_leaves_the_dossier_bytes_unchanged(tmp_path):
    """AC7: the same head gives every phase the same raw dossier bytes on two machines (distinct
    roots, one with a hostile git config) and on a successive invocation in one session, with
    nothing cleared in between."""
    config = hostile_config(tmp_path / "hostile.gitconfig")

    def machine(root: Path, global_config: str) -> tuple[Gate, dict[str, bytes], str]:
        root.mkdir()
        env = fixed_env(root)
        env["GIT_CONFIG_GLOBAL"] = global_config
        repo, _ = make_repo(root, env)
        (repo / "café.txt").write_text("accented\n")
        _git(repo, env, "add", "-A")
        _git(repo, env, "commit", "-q", "-m", "unicode path")
        scratch = root / "session-scratch"
        scratch.mkdir()
        spec = root / "spec.txt"
        spec.write_text(SPEC_TEXT)
        gate = Gate(repo, scratch, env, spec)
        result = gate.preflight()
        assert result.returncode == 0, result.stdout + result.stderr
        dossiers = {}
        for phase in ("sweep", "hunt", "arbitrate"):
            copy = scratch / f"dossier-{phase}.md"
            result = gate.run_phase(phase, capturing_agent(scratch / f"{phase}.launched", copy))
            assert result.returncode == 0, result.stdout + result.stderr
            dossiers[phase] = copy.read_bytes()
        return gate, dossiers, tree_identity(gate, "base", "HEAD")

    gate_a, default_dossiers, default_identity = machine(tmp_path / "machine-a", "/dev/null")
    _, hostile_dossiers, hostile_identity = machine(tmp_path / "other-machine-b", str(config))

    default_sweep = default_dossiers["sweep"]
    assert b"\n+++ b/" in dossier_section(default_sweep, b"DIFF")
    assert str(tmp_path).encode() not in default_sweep
    for phase in ("sweep", "hunt", "arbitrate"):
        assert hostile_dossiers[phase] == default_dossiers[phase], phase
    assert dossier_section(hostile_dossiers["sweep"], b"DIFF") == dossier_section(default_sweep, b"DIFF")
    assert (dossier_section(hostile_dossiers["arbitrate"], b"BLUEPRINT")
            == dossier_section(default_dossiers["arbitrate"], b"BLUEPRINT"))
    # A successive invocation in the same session, with the first run's scratch left in place.
    again = gate_a.scratch / "dossier-sweep-again.md"
    result = gate_a.run_phase("sweep", capturing_agent(gate_a.scratch / "sweep-again.launched", again))
    assert result.returncode == 0, result.stdout + result.stderr
    assert again.read_bytes() == default_sweep
    # Determinism is the point of AC7; the content-addressed identity is unchanged as well.
    assert hostile_identity == default_identity


def test_hostile_git_config_still_reuses_the_identical_tree(tmp_path):
    """AC4: under the hostile config the identical tree still reuses, its identity is the
    default-config identity, and the diffstat the arbiter reads is unchanged."""
    config = hostile_config(tmp_path / "hostile.gitconfig")

    def run(root: Path, global_config: str) -> tuple[str, str, bytes]:
        root.mkdir()
        env = fixed_env(root)
        env["GIT_CONFIG_GLOBAL"] = global_config
        repo, _ = make_repo(root, env)
        scratch = root / "session-scratch"
        scratch.mkdir()
        spec = root / "spec.txt"
        spec.write_text(SPEC_TEXT)
        gate = Gate(repo, scratch, env, spec)
        producing = gate.accept_full_run("base")
        commit_empty(repo, env)
        identity = tree_identity(gate, "base", "HEAD")
        result = gate.preflight()
        assert result.returncode == 0, result.stdout + result.stderr
        marker = scratch / "sweep.launched"
        result = gate.run_phase("sweep", report_agent(marker))
        assert result.returncode == 0, result.stdout + result.stderr
        assert not marker.exists(), "the diff config stopped the identical-tree reuse"
        assert reuse_line(result.stderr) == f"reuse: hit {identity} from run {producing.name}"
        result = gate.run_phase("hunt", report_agent(scratch / "hunt.launched"))
        assert result.returncode == 0, result.stdout + result.stderr
        # Arbitration is never reused, so its dossier carries the diffstat this head was judged on.
        copy = scratch / "arbitrate-dossier.md"
        result = gate.run_phase("arbitrate", capturing_agent(scratch / "arbitrate.launched", copy))
        assert result.returncode == 0, result.stdout + result.stderr
        return producing.name, identity, dossier_section(copy.read_bytes(), b"BLUEPRINT")

    default_run, default_identity, default_stat = run(tmp_path / "default", "/dev/null")
    hostile_run, hostile_identity, hostile_stat = run(tmp_path / "hostile", str(config))
    assert hostile_identity == default_identity
    assert hostile_run == default_run
    assert hostile_stat == default_stat
    assert b"file changed" in default_stat or b"files changed" in default_stat, default_stat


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

APP_BASE = (
    "def total(items):\n    ans = 0\n    for item in items:\n        ans += item\n"
    "    return ans\n\n\ndef label(x):\n    return 'value: ' + str(x)\n"
)
APP_HEAD = (
    "def total(items):\n    ans = 0\n    for item in items:\n        ans += item\n"
    "    return ans\n\n\ndef label(x):\n    return f'value: {x}'\n\n\ndef mean(items):\n"
    "    return total(items) / len(items)\n"
)


def test_the_non_delta_sweep_dossier_matches_the_pre_change_script_apart_from_the_exempt_lines(tmp_path):
    # GOLDEN was captured from the pre-change script - origin/main 73cc334, the base this change is
    # merged onto, whose sweep prompt carries SKL-404's acceptance-rule probe block: the same
    # deterministic repository, `preflight --full-suite off` then `dossier sweep`, with the
    # checkout/scratch paths and commit ids normalized. It is not regenerated from this script, and
    # every byte outside the two AC7 lines and the inserted AC1 header lines must still match it.
    env = fixed_env(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, env, "init", "-q", "--initial-branch=main")
    _git(repo, env, "config", "core.autocrlf", "false")
    _git(repo, env, "config", "commit.gpgsign", "false")
    (repo / "app.py").write_text(APP_BASE)
    (repo / "notes.md").write_text("# Notes\n\nBase notes.\n")
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "base")
    _git(repo, env, "tag", "base")
    (repo / "app.py").write_text(APP_HEAD)
    (repo / "extra.txt").write_text("extra line\n")
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "head")
    scratch = tmp_path / "session-scratch"
    scratch.mkdir()
    spec = tmp_path / "spec.txt"
    spec.write_text(
        "SKL-411 deterministic dossier fixture - not real data\n\n"
        "Acceptance: the dossier is byte-identical for the same head on any machine.\n"
    )
    result = run_script("preflight", "--full-suite", "off", "--repo", str(repo), "--base", "base",
                        "--test-cmd", "true", "--scratch", str(scratch), env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    result = run_script("dossier", "sweep", "--repo", str(repo), "--base", "base",
                        "--spec", str(spec), "--scratch", str(scratch), env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    dossier = Path(result.stdout.strip().splitlines()[-1])
    checkout = next(line[len("CHECKOUT: "):] for line in result.stderr.splitlines()
                    if line.startswith("CHECKOUT: "))
    normalized = dossier.read_bytes()
    normalized = normalized.replace(checkout.encode(), b"<CHECKOUT>")
    normalized = normalized.replace(str(dossier.parent).encode(), b"<RUN-SCRATCH>")
    normalized = normalized.replace(str(scratch).encode(), b"<SESSION-SCRATCH>")
    base_sha = _git(repo, env, "rev-parse", "base^{commit}")
    head_sha = _git(repo, env, "rev-parse", "HEAD")
    commit_placeholder = "<COMMIT-ID" + "-" * 29 + ">"
    normalized = normalized.replace(base_sha.encode(), commit_placeholder.encode())
    normalized = normalized.replace(head_sha.encode(), commit_placeholder.encode())
    got = normalized.splitlines(keepends=True)
    golden = GOLDEN.read_bytes().splitlines(keepends=True)
    # The base header AC1 requires is the only insertion: exactly these lines, right after BASE:.
    at = got.index(b"BASE: base " + commit_placeholder.encode() + b"\n") + 1
    assert got[at:at + len(AC1_HEADER_LINES)] == AC1_HEADER_LINES, normalized.decode(errors="replace")
    del got[at:at + len(AC1_HEADER_LINES)]
    assert len(got) == len(golden), normalized.decode(errors="replace")
    changed = {golden[i]: got[i] for i in range(len(golden)) if got[i] != golden[i]}
    assert changed == AC7_LINE_CHANGES, (
        "the non-delta sweep dossier differs from the pre-change script outside the exempt lines, or an "
        f"AC7 line lacks its new form: {changed}"
    )
