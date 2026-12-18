"""SKL-404: the hunt accepts a `--shard K/N` invocation and stops at a failed shard.

Covers the shard invocation surface (grammar, the run-level `hunt.shards` plan, the per-shard
artifact and run-state files, `paths` and `dossier-sizes.md`), the launch marker `record hunt`
checks, the stop contract, and the `--shard 1/1` parity guarantee.

Every test drives the pipeline script with stand-in agents in a throwaway repository. The states the
tests start from (an accepted preflight, an accepted sweep, one or two accepted shards, a written
or recorded hunt dossier, a sharded donor under a new head) are each built once per session through
`build_once`, shared by every xdist worker, and never touched again: a test works on its own copy.
The first test to ask for a state starts the others building in the background, and script runs
that do not depend on each other run side by side on copies of their own.
"""

import hashlib
import itertools
import os
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "adversarial-review-pipeline" / "scripts" / "run-adversarial-pipeline.sh"

HUNT_AGENT = '{ printf "REVIEW-RAN: yes\\nhunt ok\\n"; } > {output_file}'
SWEEP_AGENT = '{ printf "REVIEW-RAN: yes\\nsweep ok\\n"; } > {output_file}'
BLIND_AGENT = '{ printf "REVIEW-RAN: no - blind\\n"; } > {output_file}'
REPORT = "REVIEW-RAN: yes\nreport\n"

# Host git configuration and repository-locating variables never reach a fixture: a developer's
# signing, hooks or diff settings must not decide these tests.
GIT_ISOLATION = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
GIT_LOCATORS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE",
                "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_EXTERNAL_DIFF")


def clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("ADVERSARIAL_") and not k.startswith("GIT_CONFIG")
           and k not in GIT_LOCATORS}
    return {**env, **GIT_ISOLATION, **(extra or {})}


def run_script(*args: str, env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=300,
    )


def concurrently(call, cases) -> list:
    """`call(case)` for every case at once: script runs that share no state need not queue."""
    cases = list(cases)
    with ThreadPoolExecutor(max_workers=min(8, len(cases))) as pool:
        return list(pool.map(call, cases))


def one_line(result: subprocess.CompletedProcess) -> str:
    lines = [line for line in result.stderr.splitlines() if line.strip()]
    assert len(lines) == 1, result.stderr
    return lines[0]


class Gate:
    """One throwaway repository, its session scratch directory and the environment that drives it."""

    def __init__(self, root: Path):
        self.root = root
        self.repo = root / "repo"
        self.scratch = root / "session-scratch"
        self.out = root / "out"
        self.env = clean_env({"TMPDIR": str(root / "runtime-tmp")})

    @property
    def run_dir(self) -> Path:
        runs = sorted((self.repo / ".git" / "adversarial-pipeline" / "runs").iterdir())
        assert len(runs) == 1, runs
        return runs[0]

    def script(self, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        return run_script(*args, env=env or self.env)

    def at(self, command: str, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        words = command.split()
        return self.script(*words, "--repo", str(self.repo), "--base", "HEAD", *args, env=env)

    def preflight(self, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        return self.at("preflight", "--full-suite", "on", "--test-cmd", "true",
                       "--scratch", str(self.scratch), env=env)

    def run(self, phase: str, *extra: str, agent: str = HUNT_AGENT) -> subprocess.CompletedProcess:
        return self.at(f"run {phase}", "--scratch", str(self.scratch), "--agent-cmd", agent, *extra)

    def arbitrate(self) -> subprocess.CompletedProcess:
        return self.run("arbitrate", "--agent", "Arbiter", "--model", "model/x")

    def dossier(self, *extra: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        return self.at("dossier hunt", "--scratch", str(self.scratch), *extra, env=env)

    def record(self, *extra: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        return self.at("record hunt", *extra, env=env)

    def paths(self, *args: str) -> dict[str, str]:
        listed = self.script("paths", "--repo", str(self.repo), *(args or ("--base", "HEAD")))
        assert listed.returncode == 0, listed.stdout + listed.stderr
        return dict(line.split(" ", 1) for line in listed.stdout.splitlines() if " " in line)

    def state(self) -> dict[str, bytes]:
        return {path.name: path.read_bytes() for path in sorted(self.run_dir.iterdir()) if path.is_file()}

    def keep(self, label: str, result: subprocess.CompletedProcess, code: int = 0) -> None:
        assert result.returncode == code, result.stdout + result.stderr
        self.out.mkdir(exist_ok=True)
        (self.out / f"{label}.stdout").write_text(result.stdout)
        (self.out / f"{label}.stderr").write_text(result.stderr)

    def kept(self, name: str) -> str:
        return (self.out / name).read_text()


def shard_fields(stderr: str) -> list[list[str]]:
    """The `shard=` labels of every hunt status and diagnosis line, one list per line.

    A label is a field of the line's head; the free text after `reason:` is not read.
    """
    heads = [line.split(" reason: ")[0] for line in stderr.splitlines()
             if line.startswith("adversarial-pipeline: phase=hunt")]
    assert heads, stderr
    return [[field for field in head.split() if field.startswith("shard=")] for head in heads]


def shard_state(run_dir: Path, shard: str) -> list[Path]:
    return [
        run_dir / f"hunt.{shard}.launch",
        run_dir / f"hunt.{shard}.binding",
        run_dir / f"hunt.{shard}.primary",
        run_dir / f"hunt.{shard}.dossier",
        run_dir / f"hunt.{shard}-agent.err",
        run_dir / f"hunt.{shard}-agent.log",
    ]


# --- the prepared states -------------------------------------------------------------------------

def build_gate(g: Gate) -> None:
    g.repo.mkdir()
    g.scratch.mkdir()
    (g.root / "runtime-tmp").mkdir()
    (g.repo / "tracked.txt").write_text("one\n")
    git(g, "git init -q && git config user.email agent-skills@example.com"
           " && git config user.name agent-skills && git add tracked.txt && git commit -qm init")
    g.keep("preflight", g.preflight())


def git(g: Gate, commands: str) -> str:
    return subprocess.run(["sh", "-c", commands], cwd=g.repo, check=True, capture_output=True,
                          text=True, env=g.env).stdout


def build_dossier(g: Gate, *extra: str, env: dict[str, str] | None = None) -> None:
    """Writes the hunt dossier, keeps its text and removes the checkout a copy could not carry."""
    written = g.dossier(*extra, env={**g.env, **(env or {})})
    g.keep("dossier", written)
    dossier = Path(written.stdout.strip().splitlines()[-1])
    checkout = [line[len("CHECKOUT: "):] for line in written.stderr.splitlines()
                if line.startswith("CHECKOUT: ")][-1]
    (g.out / "dossier.name").write_text(dossier.name)
    (g.out / "dossier.md").write_bytes(
        dossier.read_bytes().replace(checkout.encode(), b"<CHECKOUT>")
        .replace(str(g.root).encode(), b"<ROOT>"))
    assert g.script("cleanup", checkout, "--repo", str(g.repo)).returncode == 0


def build_recorded(g: Gate, *selection: str) -> None:
    """Records a report for the written dossier under the selection it was written for."""
    (g.run_dir / "phase2-hunt.md").write_text(REPORT)
    g.keep("record", g.record(*selection))


def build_donor(g: Gate) -> None:
    """Arbitrates the sharded run, then moves to a new head with the identical tree and asks for its
    sweep, with a stand-in agent that leaves a marker if it is launched."""
    g.keep("arbitrate", g.arbitrate())
    donor = g.run_dir.name.split("-")[1]
    head = git(g, "git commit -q --allow-empty -m 'same tree' && git rev-parse HEAD").strip()
    (g.out / "donor").write_text(donor)
    (g.out / "head").write_text(head)
    g.keep("next-preflight", g.preflight())
    g.keep("next-sweep", g.run("sweep", agent=f"touch {g.out / 'sweep-launched'}; " + SWEEP_AGENT))


# name -> (the state it starts from, the step that adds to it)
TEMPLATES = {
    "gate": (None, build_gate),
    "sweep": ("gate", lambda g: g.keep("sweep", g.run("sweep", agent=SWEEP_AGENT))),
    "shard-1": ("sweep", lambda g: g.keep("hunt-1", g.run("hunt", "--shard", "1/2"))),
    "shards": ("shard-1", lambda g: g.keep("hunt-2", g.run("hunt", "--shard", "2/2"))),
    "donor-swept": ("shards", build_donor),
    "dossier-plain": ("sweep", build_dossier),
    "dossier-1of2": ("sweep", lambda g: build_dossier(g, "--shard", "1/2")),
    # The environment supplies the selection as the flag does.
    "dossier-1of1": ("sweep", lambda g: build_dossier(g, env={"ADVERSARIAL_SHARD": "1/1"})),
    "recorded-plain": ("dossier-plain", build_recorded),
    "recorded-1of1": ("dossier-1of1", lambda g: build_recorded(g, "--shard", "1/1")),
}


def clone(source: Path, dest: Path) -> Gate:
    """A private copy of a prepared state. Two records in a run directory name where the repository
    is, and the script checks both, so the copy's records name the copy: the hunt plan lists absolute
    artifact paths, and a launch's primary-checkout baseline carries the hash of the hooks path."""
    shutil.copytree(source, dest, symlinks=True, dirs_exist_ok=True)
    hooks = [hashlib.sha256(str(root / "repo" / ".git" / "hooks").encode()).hexdigest()
             for root in (source, dest)]
    for run_dir in dest.glob("repo/.git/adversarial-pipeline/runs/*"):
        for plan in run_dir.glob("hunt.shards"):
            plan.write_text(plan.read_text().replace(str(source), str(dest)))
        for baseline in run_dir.glob("*.primary"):
            baseline.write_text(baseline.read_text().replace(*hooks))
    return Gate(dest)


@pytest.fixture(scope="session")
def states(build_once):
    """`states(name)`: the directory of the prepared state `name`, built at most once per session
    across every xdist worker. The first worker to ask for any state also starts every state building
    in the background, so a test deep in the chain waits for the chain alone and independent branches
    build side by side."""
    over = threading.Event()
    pool = ThreadPoolExecutor(max_workers=len(TEMPLATES))

    def state(name: str) -> Path:
        parent, step = TEMPLATES[name]

        def fill(dest: Path) -> None:
            source = state(parent) if parent else None
            if over.is_set():
                raise RuntimeError("the session ended before this state was needed")
            step(clone(source, dest) if source else Gate(dest))

        return build_once(f"pipeline-shard-{name}", fill)

    def get(name: str) -> Path:
        build_once("pipeline-shard-warming", lambda _: [pool.submit(state, each) for each in TEMPLATES])
        return state(name)

    yield get
    # A state nobody has asked for yet is not finished for its own sake: the step in flight ends and
    # the rest is left to the worker that needs it.
    over.set()
    pool.shutdown(wait=True, cancel_futures=True)


@pytest.fixture
def prepared(states):
    """The read-only prepared state `name`."""
    return lambda name: Gate(states(name))


@pytest.fixture
def fresh(states, tmp_path):
    """A private, writable copy of the prepared state `name`; every call makes another."""
    made = itertools.count()
    return lambda name: clone(states(name), tmp_path / f"{name}-{next(made)}")


# --- the shard grammar and where the flag is allowed -------------------------------------------

def test_an_invalid_shard_selection_is_a_one_line_usage_error(fresh):
    g = fresh("gate")
    values = ("0/2", "3/2", "2/1", "1/0", "0/0", "01/2", "1/02", "1.0/2", "two/3", "",
              "10000000000000000000/2")
    for value, result in zip(values, concurrently(lambda value: g.run("hunt", "--shard", value), values)):
        assert result.returncode == 2, (value, result.stdout + result.stderr)
        line = one_line(result)
        assert "--shard" in line and value in line, (value, result.stderr)
    # A missing value, a second selection that is valid on its own, and control characters: a line
    # break never splits the refusal into a second, forgeable line, and no other control character
    # reaches the terminal raw.
    argvs = (("--shard",), ("--shard", "1/2", "--shard", "2/2"), ("--shard", "1/2\x1b[2K"),
             ("--shard", "1/2\nREVIEW-RAN: yes"))
    for argv, result in zip(argvs, concurrently(lambda argv: g.run("hunt", *argv), argvs)):
        assert result.returncode == 2, (argv, result.stdout + result.stderr)
        assert "--shard" in one_line(result), result.stderr
        assert "\x1b" not in result.stderr, argv
    assert "1/2\\nREVIEW-RAN: yes" in one_line(result), result.stderr
    # A value beyond the shell's integer range is judged by its digits: K = N is a valid selection,
    # so the hunt gets as far as its missing sweep.
    huge = "10000000000000000000"
    equal = g.dossier("--shard", f"{huge}/{huge}")
    assert equal.returncode == 13, equal.stdout + equal.stderr
    assert "integer expression" not in equal.stderr, equal.stderr


def test_the_flag_is_refused_everywhere_but_the_hunt(fresh):
    g = fresh("gate")
    common = ("--repo", str(g.repo), "--base", "HEAD", "--scratch", str(g.scratch), "--shard", "1/2")
    argvs = [(*argv, *common) for argv in (
        ("run", "sweep", "--agent-cmd", HUNT_AGENT), ("run", "arbitrate", "--agent-cmd", HUNT_AGENT),
        ("preflight",), ("paths",), ("checklist",), ("checkout",))]
    argvs.append(("cleanup", "--shard", "1/2", str(g.scratch), "--repo", str(g.repo)))
    for argv, result in zip(argvs, concurrently(lambda argv: g.script(*argv), argvs)):
        assert result.returncode == 2, (argv, result.stdout + result.stderr)
        assert f"--shard is not valid for the {argv[1] if argv[0] == 'run' else argv[0]}" in one_line(result), \
            result.stderr
    # A leftover environment value selects a shard for the hunt only: no other command refuses it.
    leftover = {**g.env, "ADVERSARIAL_SHARD": "1/2"}
    assert g.at("paths", env=leftover).returncode == 0
    again = g.preflight(env=leftover)
    assert again.returncode == 0, again.stdout + again.stderr
    # Nor another phase of a command that takes the flag: the sweep gets as far as its missing launch.
    assert g.at("record sweep", env=leftover).returncode == 15


def test_a_hunt_refused_by_a_missing_predecessor_leaves_no_launch_and_no_plan(fresh):
    def refuse(extra: tuple[str, ...]) -> None:
        g = fresh("gate")
        refused = g.run("hunt", *extra)
        assert refused.returncode == 13, (extra, refused.stdout + refused.stderr)
        assert [name for name in g.state() if name.startswith(("hunt.", "phase2-"))
                and not name.endswith(".reuse-line")] == [], extra

    concurrently(refuse, [(), ("--shard", "1/2")])


# --- plan, per-shard artifacts and state files ------------------------------------------------

def test_a_sharded_hunt_writes_its_own_artifact_state_and_plan(fresh):
    g = fresh("shard-1")
    files = g.paths()
    run_dir = g.run_dir
    assert files["run"] == str(run_dir)
    assert files["hunt.1"] == str(run_dir / "phase2-hunt.1.md")
    assert not (run_dir / "phase2-hunt.md").exists()
    for path in shard_state(run_dir, "1"):
        assert path.exists(), path
    assert (run_dir / "hunt.1.launch").read_bytes() == b"shard=1/2\n"
    for path in shard_state(run_dir, "2"):
        assert not path.exists(), path
    assert (run_dir / "hunt.shards").read_text().splitlines() == [
        "n=2", str(run_dir / "phase2-hunt.1.md"), str(run_dir / "phase2-hunt.2.md"),
    ]
    assert "shard=1/2" in (run_dir / "hunt.1.binding").read_text().splitlines()
    assert "shard=1/2" in (run_dir / "phase2-hunt.1.md.stamp").read_text().splitlines()
    # A sharded hunt launches by design: it prints one reuse miss, and `paths` counts it with the
    # preflight's and the sweep's.
    reuse = [line for line in g.kept("hunt-1.stderr").splitlines() if line.startswith("reuse: ")]
    assert len(reuse) == 1 and reuse[0].startswith("reuse: miss "), reuse
    assert files["reuse_misses"] == "3", files
    # Every status line of a sharded hunt carries the shard once; an unsharded phase carries none.
    for fields in shard_fields(g.kept("hunt-1.stderr")):
        assert fields == ["shard=1/2"], g.kept("hunt-1.stderr")
    assert "shard=" not in g.kept("sweep.stderr")


def test_a_selection_that_conflicts_with_the_plan_is_a_usage_error_that_changes_nothing(fresh):
    def conflict(attempt) -> None:
        g = fresh("shard-1")
        before = g.state()
        result = attempt(g)
        assert result.returncode == 2, result.stdout + result.stderr
        assert g.state() == before

    concurrently(conflict, [
        lambda g: g.run("hunt", "--shard", "2/3"),
        lambda g: g.run("hunt"),
        lambda g: g.run("hunt", "--shard", "1/1"),
        # `record` reads the same plan and refuses a conflicting count the same way.
        lambda g: g.record("--shard", "1/3"),
    ])


def test_a_shard_is_refused_when_the_run_cannot_take_a_plan(fresh):
    g = fresh("sweep")
    run_dir = g.run_dir
    # A count the shell cannot enumerate never leaves a plan no invocation could satisfy.
    result = g.run("hunt", "--shard", "1/18446744073709551616")
    assert result.returncode == 2, result.stdout + result.stderr
    assert not (run_dir / "hunt.shards").exists()
    assert not (run_dir / "hunt.1.launch").exists()
    # An unsharded attempt, even one that left only its agent streams, owns the run's hunt.
    (run_dir / "hunt-agent.err").write_text("the agent failed\n")
    sharded = g.run("hunt", "--shard", "1/2")
    assert sharded.returncode == 2, sharded.stdout + sharded.stderr
    assert not (run_dir / "hunt.shards").exists()
    # So does an unsharded dossier, which leaves a launch and no agent streams: nothing changes.
    written = fresh("dossier-plain")
    before = written.state()
    assert "hunt.launch" in before and "hunt-agent.err" not in before, sorted(before)
    assert written.run("hunt", "--shard", "1/2").returncode == 2
    assert written.state() == before


def test_a_plan_that_is_not_the_recorded_shape_is_refused_instead_of_waiving_the_hunt(fresh):
    def refuse(plan: str) -> Gate:
        g = fresh("sweep")
        (g.run_dir / "hunt.shards").write_text(plan.replace("<RUN>", str(g.run_dir)))
        arbitrate = g.arbitrate()
        assert arbitrate.returncode == 13, (plan, arbitrate.stdout + arbitrate.stderr)
        assert "hunt plan" in arbitrate.stderr, arbitrate.stderr
        return g

    refused = concurrently(refuse, ["n=x\n",
                                    # A sharded plan records at least two shards.
                                    "n=1\n<RUN>/phase2-hunt.1.md\n",
                                    "n=2\n<RUN>/phase2-hunt.1.md\n<RUN>/elsewhere.md\n",
                                    "n=3\n<RUN>/phase2-hunt.1.md\n<RUN>/phase2-hunt.2.md\n"])
    assert refused[-1].at("paths").returncode == 13


def test_paths_and_dossier_sizes_list_one_line_per_shard(fresh):
    g = fresh("shards")
    run_dir = g.run_dir
    files = g.paths()
    assert list(files) == [
        "run", "preflight", "suite_log", "sweep", "hunt.1", "hunt.2", "arbitrate",
        "reuse_hits", "reuse_misses", "dossier_sizes",
    ], files
    assert files["hunt.2"] == str(run_dir / "phase2-hunt.2.md")
    sizes = (run_dir / "dossier-sizes.md").read_text().splitlines()
    hunt_lines = [line for line in sizes if line.startswith("hunt")]
    assert [line.split(": ")[0] for line in hunt_lines] == ["hunt.1", "hunt.2"], sizes
    assert all(line.endswith(" bytes") for line in hunt_lines), sizes


# --- the stop contract ------------------------------------------------------------------------

def test_a_failed_shard_keeps_its_sibling_and_stops_arbitration(fresh):
    g = fresh("shards")
    run_dir = g.run_dir
    sibling = {path.name: path.read_bytes() for path in run_dir.iterdir()
               if path.name.startswith(("hunt.2", "phase2-hunt.2"))}
    failed = g.run("hunt", "--shard", "1/2", agent=BLIND_AGENT)
    assert failed.returncode == 17, failed.stdout + failed.stderr
    assert not (run_dir / "hunt.1.launch").exists()
    assert not (run_dir / "phase2-hunt.1.md.stamp").exists()
    assert {name: (run_dir / name).read_bytes() for name in sibling} == sibling
    assert " reason: " in failed.stderr, failed.stderr
    for fields in shard_fields(failed.stderr):
        assert fields == ["shard=1/2"], failed.stderr
    arbitrate = g.arbitrate()
    assert arbitrate.returncode == 13, arbitrate.stdout + arbitrate.stderr
    assert "1/2" in arbitrate.stderr, arbitrate.stderr


def test_a_shard_rerun_refused_by_its_predecessor_discards_its_own_acceptance(fresh):
    g = fresh("shards")
    run_dir = g.run_dir
    (run_dir / "phase1-sweep.md").unlink()
    refused = g.run("hunt", "--shard", "1/2")
    assert refused.returncode == 13, refused.stdout + refused.stderr
    assert not (run_dir / "phase2-hunt.1.md").exists()
    assert not (run_dir / "phase2-hunt.1.md.stamp").exists()
    assert not (run_dir / "hunt.1.launch").exists()
    assert (run_dir / "phase2-hunt.2.md.stamp").exists()


def test_a_tampered_shard_artifact_is_refused(fresh):
    """Each shard's stamp binds its own bytes, so editing a shard after acceptance refuses it."""
    g = fresh("shards")
    with (g.run_dir / "phase2-hunt.2.md").open("a") as handle:
        handle.write("tampered\n")
    arbitrate = g.arbitrate()
    assert arbitrate.returncode == 13, arbitrate.stdout + arbitrate.stderr
    assert "2/2" in arbitrate.stderr, arbitrate.stderr


def test_rerunning_the_preflight_or_the_sweep_removes_the_plan_every_shard_file_and_the_probe_logs(fresh):
    def rerun(step) -> None:
        g = fresh("shards")
        run_dir = g.run_dir
        (run_dir / "hunt-probe.log").write_text("stale\n")
        (run_dir / "hunt.1-probe.log").write_text("stale\n")
        assert (run_dir / "hunt.shards").exists() and (run_dir / "phase2-hunt.2.md.stamp").exists()
        again = step(g)
        assert again.returncode == 0, again.stdout + again.stderr
        left = [name for name in g.state() if name.startswith(("hunt", "phase2-"))]
        assert left == [], left

    concurrently(rerun, [lambda g: g.preflight(), lambda g: g.run("sweep", agent=SWEEP_AGENT)])


# --- `record hunt` repeats the selection its dossier was written for --------------------------

def test_record_takes_the_shard_its_dossier_was_written_for(fresh, prepared):
    built = prepared("dossier-1of2")
    assert built.kept("dossier.name") == "hunt.1-dossier.md"
    assert str(built.run_dir / "phase2-hunt.1.md") in built.kept("dossier.stderr")

    g = fresh("dossier-1of2")
    run_dir = g.run_dir
    report = run_dir / "phase2-hunt.1.md"
    launch = run_dir / "hunt.1.launch"
    assert launch.read_bytes() == b"shard=1/2\n"
    report.write_text(REPORT)
    # Another shard of the plan has no launch; no selection at all conflicts with the plan.
    assert g.record("--shard", "2/2").returncode == 15
    assert g.record().returncode == 2
    # A marker naming another selection is a mismatch that changes nothing.
    launch.write_bytes(b"shard=none\n")
    report.write_text(REPORT)
    before = g.state()
    mismatch = g.record("--shard", "1/2")
    assert mismatch.returncode == 13, mismatch.stdout + mismatch.stderr
    assert g.state() == before
    assert not Path(f"{report}.stamp").exists()
    # A marker without its trailing newline is the same selection.
    launch.write_bytes(b"shard=1/2")
    report.write_text(REPORT)
    recorded = g.record("--shard", "1/2")
    assert recorded.returncode == 0, recorded.stdout + recorded.stderr
    assert Path(f"{report}.stamp").exists()
    assert "shard=1/2" in (run_dir / "hunt.1.binding").read_text().splitlines()


def test_a_dossier_is_recorded_only_under_the_selection_it_was_written_for(fresh, prepared):
    """`recorded-plain` and `recorded-1of1` are the two acceptances: no flag, and 1/1."""
    def refuse(case: tuple[str, bytes, tuple[str, ...]]) -> None:
        state, marker, selection = case
        g = fresh(state)
        report = g.run_dir / "phase2-hunt.md"
        assert (g.run_dir / "hunt.launch").read_bytes() == marker
        report.write_text(REPORT)
        before = g.state()
        refused = g.record(*selection)
        assert refused.returncode == 13, (state, refused.stdout + refused.stderr)
        assert g.state() == before, state
        assert not Path(f"{report}.stamp").exists(), state
        # Neither invocation is sharded, so neither diagnosis carries a shard label.
        assert not any(shard_fields(refused.stderr)), refused.stderr

    # An unsharded dossier is not recorded as 1/1, a dossier written as 1/1 is not recorded without
    # the flag, and neither refusal changes anything.
    concurrently(refuse, [("dossier-plain", b"shard=none\n", ("--shard", "1/1")),
                          ("dossier-1of1", b"shard=1/1\n", ())])
    for name in ("recorded-plain", "recorded-1of1"):
        assert Path(f"{prepared(name).run_dir / 'phase2-hunt.md'}.stamp").exists(), name


def test_one_of_one_records_byte_identically_to_no_shard(fresh, prepared):
    # The selection enters neither the stamp nor the binding, and no plan is written.
    accepted = prepared("recorded-1of1").state()
    unsharded = prepared("recorded-plain").state()
    assert sorted(accepted) == sorted(unsharded)
    assert "hunt.shards" not in accepted
    for name in ("phase2-hunt.md.stamp", "hunt.binding"):
        assert accepted[name] == unsharded[name], name
    assert not any(line.startswith(b"shard=") for line in accepted["hunt.binding"].splitlines())

    # A refused selection never disturbs the acceptance already recorded, and the environment
    # supplies the selection as the flag does.
    one = fresh("recorded-1of1")
    accepted = one.state()
    again = one.record()
    assert again.returncode == 13, again.stdout + again.stderr
    assert one.state() == accepted
    by_env = one.record(env={**one.env, "ADVERSARIAL_SHARD": "1/1"})
    assert by_env.returncode == 0, by_env.stdout + by_env.stderr


def test_shard_one_of_one_dossier_matches_the_unsharded_dossier(prepared):
    plain = prepared("dossier-plain")
    one = prepared("dossier-1of1")
    assert plain.kept("dossier.name") == one.kept("dossier.name") == "hunt-dossier.md"
    assert one.kept("dossier.md") == plain.kept("dossier.md")
    assert "CHECKOUT:" in plain.kept("dossier.md")


def test_an_unusable_launch_marker_is_refused_and_never_read_as_a_selection(fresh, tmp_path):
    stub = tmp_path / "stub-bin"
    stub.mkdir()
    (stub / "od").write_text("#!/bin/sh\nexit 1\n")
    (stub / "od").chmod(0o755)
    cases = {
        # Anything but the one printable selection line is unusable state (15), never a selection and
        # never the weaker "no flag": a blank line, a NUL the shell would drop, K above N, and a
        # marker over the reader's limit, whose diagnosis stays bounded.
        "blank": (b"\n", (), 15),
        "nul": (b"shard=none\x00\n", (), 15),
        "k-above-n": (b"shard=3/2\n", (), 15),
        # Text after the selection on its own line is not that selection: unusable, never a mismatch.
        "trailing-space": (b"shard=none \n", (), 15),
        "trailing-text": (b"shard=1/2x\n", (), 15),
        "over-limit": (b"A" * (4 * 1024 * 1024), (), 15),
        # An empty marker outranks a changed binding: exit 13 is reserved for a usable launch.
        "changed-binding": (b"shard=none\n", ("--no-sweep",), 13),
        "empty-and-changed-binding": (b"", ("--no-sweep",), 15),
        # A failing encoder fails closed, though both encodings would otherwise be the empty string.
        "encoder-fails": (b"shard=none\n", (), 15),
        # The reader's limit is the boundary: a 94-byte selection line plus its newline is a selection
        # the launcher could have written, so it is a mismatch (13), not unusable state.
        "at-limit": (b"shard=1/" + b"1" * 86 + b"\n", (), 13),
        "one-over-limit": (b"shard=1/" + b"1" * 87 + b"\n", (), 15),
        # A missing report is reported as the missing report (15), never as the mismatch (13).
        "missing-report": (b"shard=1/1\n", (), 15),
    }

    def code(label: str) -> int:
        marker, extra, _ = cases[label]
        g = fresh("dossier-plain")
        run_dir = g.run_dir
        report = run_dir / "phase2-hunt.md"
        sidecar = (run_dir / "hunt.dossier").read_bytes()
        (run_dir / "hunt.launch").write_bytes(marker)
        if label != "missing-report":
            report.write_text(REPORT)
        env = {**g.env, "PATH": f"{stub}:{g.env.get('PATH', '')}"} if label == "encoder-fails" else None
        refused = g.record(*extra, env=env)
        assert len(refused.stderr.encode()) < 4096, (label, len(refused.stderr.encode()))
        assert not Path(f"{report}.stamp").exists(), label
        assert (run_dir / "hunt.dossier").read_bytes() == sidecar, label
        return refused.returncode

    assert dict(zip(cases, concurrently(code, cases))) == {label: case[2] for label, case in cases.items()}


# --- a sharded run and the identical-tree reuse ------------------------------------------------

def test_a_sharded_run_donates_its_sweep_but_never_its_hunt(fresh, prepared):
    """`donor-swept` is the sharded, arbitrated run under a new head with the identical tree, after
    the new head's preflight and its request for a sweep."""
    built = prepared("donor-swept")
    donor, head = built.kept("donor"), built.kept("head")
    assert donor != head
    # The sharded run's arbitration accepts over its shard set, so its ordinary sweep is reusable.
    assert not (built.out / "sweep-launched").exists(), "the sweep was launched instead of reused"
    assert len([line for line in built.kept("next-sweep.stderr").splitlines()
                if line.startswith("reuse: hit ")]) == 1
    # The sharded run is a valid delta base: an accepted ancestor of the new head.
    g = fresh("donor-swept")
    delta = g.paths("--delta", "--story-base", donor)
    assert Path(delta["run"]).name == f"{donor}-{head}", delta
    # A shard set never produced one hunt artifact, so the run is neither a hunt donor nor a lapsed
    # one: the fresh hunt launches.
    launched = g.out / "hunt-launched"
    hunt = g.run("hunt", agent=f"touch {launched}; " + HUNT_AGENT)
    assert hunt.returncode == 0, hunt.stdout + hunt.stderr
    assert launched.exists(), "the fresh hunt was not launched"
    # An unsharded hunt's status lines carry no shard.
    assert not any(shard_fields(hunt.stderr)), hunt.stderr
