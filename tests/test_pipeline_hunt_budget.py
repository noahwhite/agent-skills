"""SKL-406 and SKL-404 AC9: what the script puts in the dossiers it writes, by phase and by mode.

A dossier is the agent's whole prompt, so these tests read the dossiers the script itself writes on a
throwaway repository. They check what the script decides, not how a sentence is worded:

- the hunt dossier carries one exploration budget whose command count is the script's own, and the
  mode - the `--no-sweep` flag and nothing else - picks the one candidate source it names;
- the sweep and hunt dossiers carry the acceptance-rule probe block ahead of the criteria it refers
  to, on the `run` and the `dossier` flows, and the arbitrate dossier carries none of it;
- the arbitrate dossier claims the budget from the stamp acceptance compared, and a hunt whose stamp
  carries no prompt identity is refused;
- the hunt's binding, and only the hunt's, carries the identity of the emitted prompt, so a prompt
  edit between the dossier and the record unaccepts the hunt and an edit to text the mode never
  emits does not.

The states the tests read (each phase's dossier, in both modes) are built once per session through
`build_once`, shared by every xdist worker, and never touched again: a test that writes works on a
copy. The first test to ask for a state starts the others building in the background.
"""

import hashlib
import itertools
import os
import re
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "adversarial-review-pipeline" / "scripts" / "run-adversarial-pipeline.sh"
BASE_REF = "base"

BUDGET_HEADER = "EXPLORATION BUDGET"
CANDIDATES = "===== CANDIDATES"
CANDIDATES_SWEEP_HEADER = "===== CANDIDATES (Phase 1 sweep) ====="
CANDIDATES_HUNT_ONLY_HEADER = "===== CANDIDATES (sweep not configured - hunt only) ====="
# The static body line a hunt-only dossier carries under that header, inside the prompt identity.
HUNT_ONLY_BODY = "(derive the candidate list from the diff, per the exploration budget above)"
PROBE_BLOCK = "===== ACCEPTANCE RULES ARE BEHAVIOURAL PROBES ====="
CRITERIA = "===== STORY / ACCEPTANCE CRITERIA"
SPEC_LINE = "AC1 Shard invocation, unsharded by default."
ARBITRATE_NOTE = "Note: the recorded hunt "

SWEEP_REPORT = """REVIEW-RAN: yes
Candidate list for the hunt.

- app.py:2 | Low | wording | SWEEP-CANDIDATE-MARKER could drift from its test.
"""
HUNT_REPORT = "REVIEW-RAN: yes\nNo verified defects; every candidate checked.\nnone\n"

# The stand-in sweep agent keeps the dossier `run` handed it and writes the sweep report.
OBSERVER_AGENT = 'cp {prompt_file} "$OBSERVED_DOSSIER"; cp "$SWEEP_REPORT_FILE" {output_file}'

GIT_ISOLATION = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def command_count() -> str:
    """The budget's command count, as the script itself sets it."""
    found = re.findall(r"^HUNT_BUDGET_COMMANDS=(\d+)$", SCRIPT.read_text(), flags=re.M)
    assert len(found) == 1, found
    return found[0]


class Gate:
    """One throwaway two-commit repository, its spec, scratch directory and environment."""

    def __init__(self, root: Path):
        self.root = root
        self.repo = root / "repo"
        self.scratch = root / "session-scratch"
        self.spec = root / "spec.md"
        self.out = root / "out"
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("ADVERSARIAL_") and not k.startswith("GIT_")}
        self.env = {**env, **GIT_ISOLATION, "TMPDIR": str(root / "runtime-tmp"),
                    "GIT_AUTHOR_NAME": "Fixture Author", "GIT_AUTHOR_EMAIL": "fixture@example.com",
                    "GIT_COMMITTER_NAME": "Fixture Author", "GIT_COMMITTER_EMAIL": "fixture@example.com"}

    @property
    def run_dir(self) -> Path:
        runs = sorted((self.repo / ".git" / "adversarial-pipeline" / "runs").iterdir())
        assert len(runs) == 1, runs
        return runs[0]

    def script(self, *args: str, script: Path | None = None,
               env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(script or SCRIPT), *args], cwd=str(ROOT), env=env or self.env,
                              capture_output=True, text=True, timeout=300)

    def record(self, phase: str, *extra: str, script: Path | None = None) -> subprocess.CompletedProcess:
        return self.script("record", phase, "--repo", str(self.repo), "--base", BASE_REF,
                           "--spec", str(self.spec), *extra, script=script)

    def dossier(self, phase: str, *extra: str) -> subprocess.CompletedProcess:
        return self.script("dossier", phase, "--repo", str(self.repo), "--base", BASE_REF,
                           "--spec", str(self.spec), "--scratch", str(self.scratch), *extra)

    def keep_dossier(self, phase: str, *extra: str) -> None:
        """Writes a phase's dossier, keeps its text and removes the checkout a copy could not carry."""
        written = checked(self.dossier(phase, *extra))
        shutil.copy(written.stdout.strip().splitlines()[-1], self.out / f"{phase}-dossier.md")
        checkout = [line[len("CHECKOUT: "):] for line in written.stderr.splitlines()
                    if line.startswith("CHECKOUT: ")][-1]
        checked(self.script("cleanup", checkout, "--repo", str(self.repo)))

    def kept(self, phase: str) -> str:
        return (self.out / f"{phase}-dossier.md").read_text()


def checked(result: subprocess.CompletedProcess) -> subprocess.CompletedProcess:
    assert result.returncode == 0, f"exited {result.returncode}:\n{result.stdout}\n{result.stderr}"
    return result


# --- the prepared states -------------------------------------------------------------------------

def build_gate(g: Gate) -> None:
    for directory in (g.repo, g.scratch, g.out, g.root / "runtime-tmp"):
        directory.mkdir()
    g.spec.write_text(f"Story: shard the pre-PR hunt.\n\n{SPEC_LINE} `--shard 0/2` is a usage error.\n")

    (g.root / "head.py").write_text("def total(items):\n    return sum(i for i in items if i > 0)\n")
    (g.repo / "app.py").write_text("def total(items):\n    return sum(items)\n")
    subprocess.run(
        ["sh", "-c", "git init -q --initial-branch=main && git add -A && git commit -q -m base"
                     f" && git tag {BASE_REF} && cp ../head.py app.py && git add -A && git commit -q -m head"],
        cwd=g.repo, env=g.env, check=True, capture_output=True)
    checked(g.script("preflight", "--full-suite", "on", "--repo", str(g.repo), "--base", BASE_REF,
                     "--test-cmd", "true", "--scratch", str(g.scratch)))


def build_sweep(g: Gate) -> None:
    """The sweep on the `run` flow: the stand-in agent keeps the dossier it was handed."""
    report = g.root / "sweep-report.md"
    report.write_text(SWEEP_REPORT)
    env = {**g.env, "OBSERVED_DOSSIER": str(g.out / "sweep-dossier.md"), "SWEEP_REPORT_FILE": str(report)}
    checked(g.script("run", "sweep", "--repo", str(g.repo), "--base", BASE_REF, "--spec", str(g.spec),
                     "--scratch", str(g.scratch), "--agent-cmd", OBSERVER_AGENT, env=env))


def build_accepted(g: Gate, *mode: str) -> None:
    (g.run_dir / "phase2-hunt.md").write_text(HUNT_REPORT)
    checked(g.record("hunt", *mode))
    g.keep_dossier("arbitrate", *mode)


# name -> (the state it starts from, the step that adds to it)
TEMPLATES = {
    "gate": (None, build_gate),
    "sweep": ("gate", build_sweep),
    "hunt-dossier": ("sweep", lambda g: g.keep_dossier("hunt")),
    "accepted": ("hunt-dossier", build_accepted),
    "hunt-only-dossier": ("gate", lambda g: g.keep_dossier("hunt", "--no-sweep")),
    "hunt-only-accepted": ("hunt-only-dossier", lambda g: build_accepted(g, "--no-sweep")),
}


def clone(source: Path, dest: Path) -> Gate:
    """A private copy of a prepared state. A launch's primary-checkout baseline carries the hash of
    the repository's hooks path, which the script checks, so the copy's baselines name the copy."""
    shutil.copytree(source, dest, symlinks=True, dirs_exist_ok=True)
    hooks = [hashlib.sha256(str(root / "repo" / ".git" / "hooks").encode()).hexdigest()
             for root in (source, dest)]
    for baseline in dest.glob("repo/.git/adversarial-pipeline/runs/*/*.primary"):
        baseline.write_text(baseline.read_text().replace(*hooks))
    return Gate(dest)


@pytest.fixture(scope="session")
def states(build_once):
    """`states(name)`: the directory of the prepared state `name`, built at most once per session
    across every xdist worker. The first worker to ask for any state also starts every state building
    in the background, so the two modes' chains build side by side."""
    over = threading.Event()
    pool = ThreadPoolExecutor(max_workers=len(TEMPLATES))

    def state(name: str) -> Path:
        parent, step = TEMPLATES[name]

        def fill(dest: Path) -> None:
            source = state(parent) if parent else None
            if over.is_set():
                raise RuntimeError("the session ended before this state was needed")
            step(clone(source, dest) if source else Gate(dest))

        return build_once(f"pipeline-hunt-budget-{name}", fill)

    def get(name: str) -> Path:
        build_once("pipeline-hunt-budget-warming",
                   lambda _: [pool.submit(state, each) for each in TEMPLATES])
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


def hunt_prompt(text: str) -> str:
    """The hunt dossier's own prompt, before the embedded candidate list and context it quotes."""
    head, marker, _ = text.partition(CANDIDATES)
    assert marker, "the hunt dossier has no CANDIDATES section"
    return head


def arbitrate_note(text: str) -> str:
    """The arbitrate prompt's one note about the recorded hunt, before the reports it quotes."""
    head, marker, _ = text.partition("===== PHASE 1")
    assert marker, "the arbitrate dossier has no PHASE 1 section"
    notes = [line for line in head.splitlines() if line.startswith(ARBITRATE_NOTE)]
    assert len(notes) == 1, notes
    return notes[0]


# --- the hunt dossier: one budget, one candidate source per mode -----------------------------------

def test_the_mode_alone_decides_the_hunt_dossiers_candidate_source(prepared):
    with_sweep = prepared("hunt-dossier").kept("hunt")
    hunt_only = prepared("hunt-only-dossier").kept("hunt")
    count = f"{command_count()} shell commands"
    for dossier in (with_sweep, hunt_only):
        prompt = hunt_prompt(dossier)
        assert prompt.count(BUDGET_HEADER) == 1
        assert prompt.count(count) == 1
    # The two modes emit different prompts, and each dossier carries its own candidate list only.
    assert hunt_prompt(with_sweep) != hunt_prompt(hunt_only)
    assert CANDIDATES_SWEEP_HEADER in with_sweep and CANDIDATES_HUNT_ONLY_HEADER not in with_sweep
    assert "SWEEP-CANDIDATE-MARKER" in with_sweep.partition(CANDIDATES_SWEEP_HEADER)[2]
    assert HUNT_ONLY_BODY not in with_sweep
    assert CANDIDATES_HUNT_ONLY_HEADER in hunt_only and CANDIDATES_SWEEP_HEADER not in hunt_only
    assert HUNT_ONLY_BODY in hunt_only.partition(CANDIDATES_HUNT_ONLY_HEADER)[2]
    assert "SWEEP-CANDIDATE-MARKER" not in hunt_only


def test_the_sweep_and_hunt_dossiers_alone_carry_the_probe_block_and_the_budget(prepared):
    accepted = prepared("accepted")
    sweep = accepted.kept("sweep")          # handed to the agent by `run sweep`
    hunt = accepted.kept("hunt")            # written by `dossier hunt`
    arbitrate = accepted.kept("arbitrate")
    for dossier in (sweep, hunt, prepared("hunt-only-dossier").kept("hunt")):
        # The block points at "the acceptance criteria below", so it precedes them, and the criteria
        # are there to enumerate.
        assert dossier.count(PROBE_BLOCK) == 1
        assert dossier.index(PROBE_BLOCK) < dossier.index(CRITERIA) < dossier.index(SPEC_LINE)
    # The block never requires an execution channel: each phase's dossier defines the verdict for a
    # rule it cannot execute, so a seat without one answers every rule compliantly.
    assert "NOT-RUN" in sweep
    assert "NOT-REACHED" in hunt
    # The sweep dossier carries no hunt budget and no candidate list.
    assert BUDGET_HEADER not in sweep and CANDIDATES not in sweep
    # The arbitrate dossier carries no probe block, and still receives both phase reports.
    assert PROBE_BLOCK not in arbitrate and BUDGET_HEADER not in arbitrate
    assert "SWEEP-CANDIDATE-MARKER" in arbitrate.partition("===== PHASE 1")[2]
    assert HUNT_REPORT.splitlines()[1] in arbitrate.partition("===== PHASE 2")[2]


# --- the arbitrate dossier's note follows the accepted hunt's stamp -------------------------------

def test_the_arbitrate_note_names_the_budget_and_the_modes_candidate_source(prepared):
    with_sweep = arbitrate_note(prepared("accepted").kept("arbitrate"))
    hunt_only = arbitrate_note(prepared("hunt-only-accepted").kept("arbitrate"))
    for note in (with_sweep, hunt_only):
        assert f"{command_count()} shell commands" in note
        assert "predates" not in note
    # Only a run that had a sweep is said to have verified a sweep's candidates.
    assert "sweep" in with_sweep and "sweep" not in hunt_only


def test_the_arbitrate_note_reads_the_stamp_and_a_stamp_without_a_prompt_identity_is_refused(fresh):
    # The note reads the stamp acceptance compared, never the mutable binding file beside it.
    unbound = fresh("accepted")
    (unbound.run_dir / "hunt.binding").unlink()
    # Remove only the prompt line from the stamp: the artifact hash and every other bound input still
    # match, so arbitration refuses the hunt for the missing prompt identity alone.
    unstamped = fresh("accepted")
    stamp = unstamped.run_dir / "phase2-hunt.md.stamp"
    kept = [line for line in stamp.read_text().splitlines() if not line.startswith("prompt=")]
    assert len(kept) == len(stamp.read_text().splitlines()) - 1
    stamp.write_text("\n".join(kept) + "\n")
    # The two copies share nothing, so their dossiers are written side by side.
    with ThreadPoolExecutor(max_workers=2) as pool:
        written, refused = pool.map(lambda g: g.dossier("arbitrate"), (unbound, unstamped))
    rewritten = Path(checked(written).stdout.strip().splitlines()[-1]).read_text()
    assert arbitrate_note(rewritten) == arbitrate_note(unbound.kept("arbitrate"))
    assert refused.returncode == 13, refused.stdout + refused.stderr


# --- the prompt identity -------------------------------------------------------------------------

def test_only_the_hunt_binding_carries_the_prompt_identity(prepared):
    for name, no_sweep in (("accepted", "no_sweep=0"), ("hunt-only-accepted", "no_sweep=1")):
        run_dir = prepared(name).run_dir
        hunt = (run_dir / "hunt.binding").read_text().splitlines()
        assert [line for line in hunt if re.fullmatch(r"prompt=[0-9a-f]{64}", line)] \
            == [line for line in hunt if line.startswith("prompt=")] != [], hunt
        assert len([line for line in hunt if line.startswith("prompt=")]) == 1, hunt
        assert "phase=hunt" in hunt and no_sweep in hunt, hunt
        for other in run_dir.glob("*.binding"):
            if other.name != "hunt.binding":
                assert "prompt=" not in other.read_text(), other.name
    # The identity tracks the emitted prompt, so the two modes' identities differ.
    prompts = {(prepared(name).run_dir / "hunt.binding").read_text().partition("prompt=")[2][:64]
               for name in ("accepted", "hunt-only-accepted")}
    assert len(prompts) == 2


@pytest.mark.parametrize(
    "state, mode, old, new, code",
    [
        # A changed count is a changed prompt: a constant identity would accept this report silently.
        ("hunt-only-dossier", ("--no-sweep",), "HUNT_BUDGET_COMMANDS={count}", "HUNT_BUDGET_COMMANDS=1{count}", 13),
        # In hunt-only mode the body line is what the agent reads, so it is part of the identity.
        ("hunt-only-dossier", ("--no-sweep",), HUNT_ONLY_BODY, "(derive the candidate list from the diff)", 13),
        # In sweep mode the agent reads the accepted sweep report, so the fallback text is not part of
        # the emitted prompt and editing it must not invalidate the paid hunt.
        ("hunt-dossier", (), "(sweep not configured - hunt only)", "(sweep absent)", 0),
    ],
    ids=["count", "hunt-only-body", "unemitted-fallback"],
)
def test_a_prompt_edit_after_the_dossier_unaccepts_the_hunt_only_when_it_was_emitted(
        fresh, tmp_path, state, mode, old, new, code):
    g = fresh(state)
    (g.run_dir / "phase2-hunt.md").write_text(HUNT_REPORT)
    old, new = (text.format(count=command_count()) if "{count}" in text else text for text in (old, new))
    text = SCRIPT.read_text()
    assert old in text
    edited = tmp_path / "pipeline.sh"
    edited.write_text(text.replace(old, new))
    recorded = g.record("hunt", *mode, script=edited)
    assert recorded.returncode == code, recorded.stdout + recorded.stderr
