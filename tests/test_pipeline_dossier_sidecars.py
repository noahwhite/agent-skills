"""Phase dossiers: their throwaway checkout, their size sidecar and the size log.

SKL-86. Every dossier - sweep, hunt and arbitrate, on the `run` and the `dossier` flows - names its
phase's checkout on a `CHECKOUT: ` line through `ADVERSARIAL_CHECKOUT`, never by path, and the base
on a `BASE: <ref> <sha>` line; the checkout exists, detached at HEAD and registered, before the
dossier is written. The arbitrate dossier carries the diffstat and both reports but no unified diff.
A dossier that cannot be written or delivered leaves no checkout, launch or binding behind.

SKL-89. A dossier write that completes writes `$RUN_DIR/<phase>.dossier`: `path=<absolute dossier
path>`, `bytes=<n>` and one `excluded <path> reason=<reason>` line per path the exclusion step left
out. `begin_phase` removes the phase's sidecar and those of the phases it discards, the `dossier`
command's exit trap removes the one its invocation wrote, and an invocation refused before
`begin_phase` removes nothing. A sidecar that cannot be written prints one `WARNING:` line.

SKL-241. `dossier-sizes.md` in the run directory is rebuilt from the sidecars after every sidecar
write and every removal: `<phase>: <bytes> bytes` plus the sidecar's `excluded` lines, `<phase>: not
run`, `sweep: absent (--no-sweep)`, and `total: <bytes> bytes` once every enabled phase has a size.
`paths` names it on its final line. It never enters a binding or a stamp, and a failure to write it
only warns.

The expensive state is built once per test session, each stage on its own (`stage`): a preflighted
two-commit repository (P), the same after an accepted `run sweep` (R1), `run hunt` (R2) and
`run arbitrate` (R3), R1 after a `run hunt --no-sweep` (N1), and a repository with excluded paths
after its sweep (X). A test waits only for the stage it names. Tests that only read assert on the
stage directly; every test that runs the script works on its own copy.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "adversarial-review-pipeline" / "scripts" / "run-adversarial-pipeline.sh"
BASE_REF = "base"
PHASES = ("sweep", "hunt", "arbitrate")
ARTIFACTS = {"sweep": "phase1-sweep.md", "hunt": "phase2-hunt.md", "arbitrate": "phase3-arbitration.md"}
APPENDED = b"appended by the agent\n"
NOT_RUN = "sweep: not run\nhunt: not run\narbitrate: not run\n"

# Host git configuration and repository-locating variables never reach a fixture.
GIT_ISOLATION = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
GIT_LOCATORS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE",
                "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_EXTERNAL_DIFF")

# The fake agent snapshots what it was handed (the dossier and its path), reports what it saw of the
# checkout the dossier names (ADVERSARIAL_CHECKOUT) as its accepted report, and then appends to its
# own dossier, so a size measured before the agent ran would not match the file on disk.
AGENT = (
    'd={prompt_file}; s="$ADVERSARIAL_SESSION_SCRATCH/seen-$PHASE_NAME"; mkdir -p "$s"; '
    'printf "%s" "$d" > "$s/path"; cp "$d" "$s/dossier.md"; '
    'c="$ADVERSARIAL_CHECKOUT"; '
    '{ printf "REVIEW-RAN: yes\\n"; '
    'if [ -n "$c" ] && [ -d "$c" ]; then echo "exists=yes"; else echo "exists=no"; fi; '
    'echo "pwd=$(pwd -P)"; echo "checkout_arg=$(cd {checkout} && pwd -P)"; '
    'echo "advertised=$(cd "$c" 2>/dev/null && pwd -P)"; '
    'echo "head=$(git -C "$c" rev-parse HEAD 2>/dev/null)"; '
    'if git -C "$c" symbolic-ref -q HEAD >/dev/null; then echo "detached=no"; else echo "detached=yes"; fi; '
    '} > {output_file}; '
    'printf "appended by the agent\\n" >> "$d"'
)
OBSERVED = ("exists", "pwd", "checkout_arg", "advertised", "head", "detached")

MAIN_REPO = (
    {"app.py": "def total(items):\n    return sum(items)\n"},
    {"app.py": "def total(items):\n    return sum(i for i in items if i > 0)  # HEAD-CHANGE\n"},
)
# Opts in through .gitattributes attributes and an .adversarial-exclude entry; one path needs an
# escape for its quote and tab, one is not ASCII.
EXCLUDING_REPO = (
    {"app.py": "x = 1\n",
     ".gitattributes": "gen/** linguist-generated\nvendor/** linguist-vendored\n",
     ".adversarial-exclude": "# fixtures\nfixtures/*\n"},
    {"app.py": "x = 2\n",
     "gen/out.txt": "generated\n",
     "vendor/lib.js": "vendored\n",
     "fixtures/café.json": "{}\n",
     "fixtures/plain.json": "{}\n",
     'fixtures/q"uote\ttab.json': "{}\n"},
)
EXPECTED_EXCLUDED = [
    "fixtures/café.json reason=glob:fixtures/*".encode(),
    b"fixtures/plain.json reason=glob:fixtures/*",
    b'"fixtures/q\\"uote\\ttab.json" reason=glob:fixtures/*',
    b"gen/out.txt reason=linguist-generated",
    b"vendor/lib.js reason=linguist-vendored",
]
# The spec quotes a marker line: only the first CHECKOUT: line of a dossier is the run's own.
SPEC = "Story SKL-86: the total ignores negative items.\nA quoted marker:\nCHECKOUT: /elsewhere\n"


def isolated_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("ADVERSARIAL_") and k not in GIT_LOCATORS}
    return {**env, **GIT_ISOLATION}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True, env=isolated_env(),
    ).stdout.strip()


def run_script(*args: str, env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=120,
    )


# --- the gate: one directory holding the repository, the session scratch, TMPDIR and the spec -------

def gate_at(home: Path) -> dict:
    return {"home": home, "repo": home / "repo", "scratch": home / "session-scratch",
            "spec": home / "spec.md",
            "env": {**isolated_env(), "TMPDIR": str(home / "runtime-tmp")}}


def make_gate(home: Path, base: dict[str, str], head: dict[str, str]) -> dict:
    """A base commit (tagged `base`) and a head commit, with the preflight accepted."""
    g = gate_at(home)
    for directory in (g["repo"], g["scratch"], home / "runtime-tmp"):
        directory.mkdir(parents=True)
    g["spec"].write_text(SPEC)
    repo = g["repo"]
    git(repo, "init", "-q")
    with open(repo / ".git" / "config", "a") as config:
        config.write("[user]\n\temail = agent-skills@example.com\n\tname = agent-skills\n"
                     "[commit]\n\tgpgsign = false\n[tag]\n\tgpgsign = false\n")
    for files, message in ((base, "base"), (head, "head")):
        for rel, content in files.items():
            path = repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", message)
        if message == "base":
            git(repo, "tag", BASE_REF)
    preflight = run_script("preflight", "--full-suite", "on", "--repo", str(repo), "--base", BASE_REF,
                           "--test-cmd", "true", "--scratch", str(g["scratch"]), env=g["env"])
    assert preflight.returncode == 0, preflight.stdout + preflight.stderr
    return g


def common(g: dict) -> list[str]:
    return ["--repo", str(g["repo"]), "--base", BASE_REF, "--spec", str(g["spec"]),
            "--scratch", str(g["scratch"])]


def run_phase(g: dict, phase: str, *extra: str, env: dict[str, str] | None = None,
              agent: str = AGENT) -> subprocess.CompletedProcess:
    return run_script("run", phase, *common(g), "--agent-cmd", agent, *extra,
                      env={**(env or g["env"]), "PHASE_NAME": phase})


def accepted_run(g: dict, phase: str, *extra: str) -> subprocess.CompletedProcess:
    result = run_phase(g, phase, *extra)
    assert result.returncode == 0, result.stdout + result.stderr
    return result


# stage -> (the stage it continues, the phase it runs, extra arguments of that run)
CONTINUES = {"R1": ("P", "sweep", ()), "R2": ("R1", "hunt", ()), "R3": ("R2", "arbitrate", ()),
             "N1": ("R1", "hunt", ("--no-sweep",))}


@pytest.fixture(scope="session")
def stage(build_once):
    """`stage(name)` is the directory of a prepared gate, built once for the whole session and all
    xdist workers, the stage it continues first. Read-only: `fresh` hands out the copy a test may
    change."""
    ready: dict[str, Path] = {}

    def build(name: str, home: Path) -> None:
        if name == "P":
            make_gate(home / "gate", *MAIN_REPO)
        elif name == "X":
            accepted_run(make_gate(home / "gate", *EXCLUDING_REPO), "sweep")
        else:
            before, phase, extra = CONTINUES[name]
            shutil.copytree(get(before), home / "gate", symlinks=True)
            accepted_run(gate_at(home / "gate"), phase, *extra)

    def get(name: str) -> Path:
        if name not in ready:
            ready[name] = build_once(f"dossier-sidecars-{name}", lambda home: build(name, home)) / "gate"
        return ready[name]

    return get


def fresh(stage, name: str, tmp_path: Path) -> dict:
    """This test's own copy of a prepared gate; the script accepts the copied state as its own."""
    home = tmp_path / "gate"
    shutil.copytree(stage(name), home, symlinks=True)
    return gate_at(home)


# --- what a gate holds --------------------------------------------------------------------------------

def run_dir(g: dict) -> Path:
    (only,) = (g["repo"] / ".git" / "adversarial-pipeline" / "runs").iterdir()
    return only


def commits(g: dict) -> tuple[str, str]:
    base, head = run_dir(g).name.split("-")
    return base, head


def artifact(g: dict, phase: str) -> Path:
    return run_dir(g) / ARTIFACTS[phase]


def stamp(g: dict, phase: str) -> Path:
    return run_dir(g) / f"{ARTIFACTS[phase]}.stamp"


def sidecar(g: dict, phase: str) -> Path:
    return run_dir(g) / f"{phase}.dossier"


def present(g: dict) -> list[str]:
    return [phase for phase in PHASES if sidecar(g, phase).exists()]


def size_log(g: dict) -> Path:
    return run_dir(g) / "dossier-sizes.md"


def leftover_temporaries(g: dict) -> list[str]:
    return sorted(p.name for p in run_dir(g).iterdir() if ".tmp." in p.name)


def seen_dossier(g: dict, phase: str) -> Path:
    """The dossier path the agent of the phase's last `run` was handed."""
    return Path((g["scratch"] / f"seen-{phase}" / "path").read_text())


def handed(g: dict, phase: str) -> str:
    """The dossier as the agent of the phase's last `run` received it."""
    return (g["scratch"] / f"seen-{phase}" / "dossier.md").read_text()


def observed(g: dict, phase: str) -> dict[str, str]:
    """What the agent reported about its checkout (arbitrate adds its ARBITER-* lines around it)."""
    pairs = (line.split("=", 1) for line in artifact(g, phase).read_text().splitlines() if "=" in line)
    return {key: value for key, value in pairs if key in OBSERVED}


def size(dossier: Path) -> int:
    return len(dossier.read_bytes())


def expected_sidecar(dossier: Path, excluded: list[bytes] = ()) -> bytes:
    return (b"path=" + os.fsencode(dossier) + b"\n" + b"bytes=%d\n" % size(dossier)
            + b"".join(b"excluded " + line + b"\n" for line in excluded))


def check_sidecar(g: dict, phase: str, dossier: Path, excluded: list[bytes] = ()) -> None:
    assert dossier.is_absolute() and dossier.name == f"{phase}-dossier.md", dossier
    assert sidecar(g, phase).read_bytes() == expected_sidecar(dossier, excluded)


def first_line(text: str, prefix: str) -> str:
    return next(line for line in text.splitlines() if line.startswith(prefix))[len(prefix):]


def line_value(text: str, prefix: str) -> str:
    lines = [line for line in text.splitlines() if line.startswith(prefix)]
    assert len(lines) == 1, f"expected exactly one {prefix!r} line, got {lines}"
    return lines[0][len(prefix):]


def warnings(result: subprocess.CompletedProcess) -> list[str]:
    return [line for line in result.stderr.splitlines() if line.startswith("WARNING:")]


def errors(result: subprocess.CompletedProcess) -> str:
    return "\n".join(line for line in result.stderr.splitlines() if line.startswith("ERROR:"))


def worktrees(g: dict) -> list[str]:
    """The throwaway worktrees git still has registered for the repository."""
    registered = g["repo"] / ".git" / "worktrees"
    if not registered.is_dir():
        return []
    return sorted(str(Path((entry / "gitdir").read_text().strip()).parent) for entry in registered.iterdir())


def registry_lines(g: dict) -> list[str]:
    registry = g["repo"] / ".git" / "adversarial-pipeline" / "checkouts.registry"
    return [line for line in registry.read_text().splitlines() if line] if registry.exists() else []


def assert_no_checkout_left(g: dict) -> None:
    assert registry_lines(g) == [], "a checkout is still registered after the failed write"
    assert worktrees(g) == [], "git still lists a throwaway worktree after the failed write"
    assert not list(g["scratch"].rglob("head-*")), "a checkout directory was left on disk"


def dossiers(g: dict, phase: str) -> set[Path]:
    return set(g["scratch"].rglob(f"{phase}-dossier.md"))


def assert_phase_never_started(g: dict, phase: str, earlier: frozenset[Path] = frozenset()) -> None:
    """No launch, binding, primary fingerprint or stamp survives, and no partial dossier misleads
    (`earlier` holds the dossiers of the phase's previous, completed attempts)."""
    left = [path.name for path in (*(run_dir(g) / f"{phase}.{kind}" for kind in ("launch", "binding", "primary")),
                                   stamp(g, phase)) if path.exists()]
    assert left == [], f"the failed {phase} phase left {left}"
    assert dossiers(g, phase) <= earlier, f"a partial {phase} dossier was left"


def fake_bin_env(g: dict, name: str, script: str) -> dict[str, str]:
    fakebin = g["home"] / f"fakebin-{name}"
    fakebin.mkdir()
    wrapper = fakebin / name
    wrapper.write_text("#!/usr/bin/env bash\n" + script)
    wrapper.chmod(0o755)
    return {**g["env"], "PATH": f"{fakebin}:{g['env']['PATH']}"}


def failing_git_env(g: dict, first: str, second: str) -> dict[str, str]:
    """A git that fails (exit 3) when called with `first second`, and is real git otherwise."""
    return fake_bin_env(g, "git", (
        'args=("$@")\nwhile [ "${#args[@]}" -ge 1 ]; do case "${args[0]}" in '
        '--git-dir=*|--attr-source=*) args=("${args[@]:1}") ;; '
        '-c) [ "${#args[@]}" -ge 2 ] && args=("${args[@]:2}") || break ;; *) break ;; esac; done\n'
        f'if [ "${{args[0]}}" = {first} ] && [ "${{args[1]}}" = {second} ]; then echo "refused" >&2; exit 3; fi\n'
        f'exec "{shutil.which("git")}" "$@"\n'))


# --- the run flow, phase by phase (read from the prepared gates) ---------------------------------------

def test_each_run_leaves_its_sidecar_and_the_log_lists_the_phases_so_far(stage):
    r1, r2, r3 = (gate_at(stage(name)) for name in ("R1", "R2", "R3"))
    sizes = {}
    for g, phase in ((r1, "sweep"), (r2, "hunt"), (r3, "arbitrate")):
        dossier = seen_dossier(g, phase)
        # Measured once the agent can no longer rewrite the dossier: the size is the file on disk.
        assert dossier.read_bytes() == handed(g, phase).encode() + APPENDED
        check_sidecar(g, phase, dossier)
        sizes[phase] = size(dossier)
    assert present(r1) == ["sweep"] and present(r2) == ["sweep", "hunt"] and present(r3) == list(PHASES)
    # A later phase never measures an earlier one again.
    assert sidecar(r3, "sweep").read_bytes() == sidecar(r1, "sweep").read_bytes()
    assert sidecar(r3, "hunt").read_bytes() == sidecar(r2, "hunt").read_bytes()
    assert size_log(gate_at(stage("P"))).read_text() == NOT_RUN
    assert size_log(r1).read_text() == (
        f"sweep: {sizes['sweep']} bytes\nhunt: not run\narbitrate: not run\n")
    assert size_log(r2).read_text() == (
        f"sweep: {sizes['sweep']} bytes\nhunt: {sizes['hunt']} bytes\narbitrate: not run\n")
    assert size_log(r3).read_text() == (
        f"sweep: {sizes['sweep']} bytes\nhunt: {sizes['hunt']} bytes\n"
        f"arbitrate: {sizes['arbitrate']} bytes\ntotal: {sum(sizes.values())} bytes\n")


def test_every_run_dossier_names_its_checkout_and_base_and_only_arbitrate_drops_the_diff(stage):
    g = gate_at(stage("R3"))
    base, head = commits(g)
    for phase in PHASES:
        dossier = handed(g, phase)
        # The spec quotes a CHECKOUT: line of its own; the run's line comes first and names a variable.
        assert first_line(dossier, "CHECKOUT: ").startswith("$ADVERSARIAL_CHECKOUT"), phase
        assert "CHECKOUT: /elsewhere" in dossier, f"the {phase} dossier lost the story"
        assert observed(g, phase)["advertised"] not in dossier, f"{phase}: the dossier names a per-run path"
        assert line_value(dossier, "BASE: ") == f"{BASE_REF} {base}", phase
        assert line_value(dossier, "HEAD: ") == head, phase
        assert "app.py | " in dossier, f"the {phase} dossier lost the diffstat"
    for phase in ("sweep", "hunt"):
        dossier = handed(g, phase)
        assert "===== DIFF (" in dossier and "diff --git a/app.py b/app.py" in dossier, phase
        assert "HEAD-CHANGE" in dossier, f"the {phase} dossier does not show the change"
    arbitrate = handed(g, "arbitrate")
    assert "===== DIFF" not in arbitrate and "diff --git" not in arbitrate
    assert "HEAD-CHANGE" not in arbitrate, "the arbitrate dossier still embeds unified-diff text"
    # Both accepted reports are embedded: each carries the checkout its own agent observed.
    for phase in ("sweep", "hunt"):
        assert f"advertised={observed(g, phase)['advertised']}\n" in arbitrate, phase


def test_every_run_checkout_exists_at_delivery_detached_at_head_and_is_the_one_used(stage):
    g = gate_at(stage("R3"))
    used = set()
    for phase in PHASES:
        seen = observed(g, phase)
        checkout = seen["advertised"]
        assert Path(checkout).is_absolute(), f"{phase}: the checkout path is not absolute: {checkout}"
        assert seen["exists"] == "yes", f"{phase}: the advertised checkout did not exist at delivery"
        assert checkout == seen["pwd"] == seen["checkout_arg"], \
            f"{phase}: the advertised checkout is not the one the agent ran in: {seen}"
        assert seen["head"] == commits(g)[1], f"{phase}: the checkout is not at the reviewed head"
        assert seen["detached"] == "yes", f"{phase}: the checkout is not detached"
        assert not Path(checkout).exists(), f"{phase}: the run left its checkout behind"
        used.add(checkout)
    assert len(used) == 3, "the phases shared one checkout"
    assert worktrees(g) == [] and not list(g["scratch"].rglob("head-*"))


# --- excluded lines: one per path, the reason the exclusion step carried -------------------------------

def test_each_excluded_path_has_its_sidecar_line_and_the_log_lists_them_under_the_phase(stage):
    g = gate_at(stage("X"))
    dossier = seen_dossier(g, "sweep")
    check_sidecar(g, "sweep", dossier, EXPECTED_EXCLUDED)
    excluded = b"".join(b"excluded " + line + b"\n" for line in EXPECTED_EXCLUDED)
    assert size_log(g).read_bytes() == (
        b"sweep: %d bytes\n" % size(dossier) + excluded + b"hunt: not run\narbitrate: not run\n")
    # One shared escape: the dossier's EXCLUDED row is the path always quoted, the sidecar quotes
    # only when it must, and a path that needs quoting (a quote and a tab) is byte-identical in both.
    sidecar_paths = [line[:line.rindex(b" reason=")] for line in EXPECTED_EXCLUDED]
    rows = handed(g, "sweep").encode().split(b"===== EXCLUDED", 1)[1].split(b"=====\n", 1)[1]
    row_paths = [row[:row.rindex(b" | ")] for row in rows.split(b"\n\n", 1)[0].splitlines()]
    assert len(row_paths) == len(sidecar_paths)
    for row, side in zip(row_paths, sidecar_paths):
        if side.startswith(b'"'):
            assert row == side, (row, side)
        elif side.isascii():
            assert row == b'"' + side + b'"', (row, side)
        else:
            assert row == b'"fixtures/caf\\303\\251.json"', row


# --- the dossier flow -----------------------------------------------------------------------------------

def test_the_dossier_command_hands_out_a_registered_checkout_and_leaves_its_sidecar(stage, tmp_path):
    g = fresh(stage, "P", tmp_path)
    base, head = commits(g)
    result = run_script("dossier", "sweep", *common(g), env=g["env"])
    assert result.returncode == 0, result.stdout + result.stderr
    dossier = Path(result.stdout.strip().splitlines()[-1])
    checkout = Path(line_value(result.stderr, "CHECKOUT: "))
    # The checkout: detached at the reviewed head (its HEAD file holds the commit), registered with
    # git and in the registry `cleanup` trusts.
    assert checkout.is_absolute() and checkout.is_dir(), checkout
    gitdir = Path((checkout / ".git").read_text().removeprefix("gitdir: ").strip())
    assert (gitdir / "HEAD").read_text().strip() == head
    assert worktrees(g) == [str(checkout)] and registry_lines(g) == [str(checkout)]
    # The dossier names the checkout and the session scratch only as variables; the caller gets
    # their paths on stderr.
    text = dossier.read_text()
    assert line_value(result.stderr, "SESSION-SCRATCH: ") == str(g["scratch"]), result.stderr
    assert str(g["scratch"]) not in text and str(checkout) not in text
    assert first_line(text, "CHECKOUT: ").startswith("$ADVERSARIAL_CHECKOUT")
    assert line_value(text, "BASE: ") == f"{BASE_REF} {base}"
    assert "diff --git a/app.py b/app.py" in text
    check_sidecar(g, "sweep", dossier)
    assert present(g) == ["sweep"]
    assert size_log(g).read_text() == f"sweep: {size(dossier)} bytes\nhunt: not run\narbitrate: not run\n"
    # The reviewer's report is recorded, and the checkout is removed once the phase is.
    artifact(g, "sweep").write_text("REVIEW-RAN: yes\nsweep report\n")
    recorded = run_script("record", "sweep", "--repo", str(g["repo"]), "--base", BASE_REF,
                          "--spec", str(g["spec"]), env=g["env"])
    assert recorded.returncode == 0, recorded.stdout + recorded.stderr
    assert stamp(g, "sweep").is_file()
    # `cleanup` removes only a checkout the registry names: any other directory is refused, untouched.
    bystander = g["home"] / "not-a-checkout"
    bystander.mkdir()
    (bystander / "keep").write_text("kept\n")
    refused = run_script("cleanup", str(bystander), "--repo", str(g["repo"]), env=g["env"])
    assert refused.returncode == 14, refused.stdout + refused.stderr
    assert (bystander / "keep").read_text() == "kept\n" and checkout.is_dir()
    cleanup = run_script("cleanup", str(checkout), "--repo", str(g["repo"]), env=g["env"])
    assert cleanup.returncode == 0, cleanup.stdout + cleanup.stderr
    assert not checkout.exists() and worktrees(g) == [] and registry_lines(g) == []


def test_the_dossier_command_past_the_sweep_keeps_excluded_lines_to_the_dossiers_that_embed_a_diff(stage, tmp_path):
    """`dossier hunt`, `record hunt` and `dossier arbitrate` on the repository with excluded paths:
    the hunt sidecar carries the excluded lines, the arbitrate one (no diff embedded) carries none,
    and the log lists them under each phase that has them."""
    g = fresh(stage, "X", tmp_path)
    base, head = commits(g)
    sweep = size(seen_dossier(g, "sweep"))
    excluded = b"".join(b"excluded " + line + b"\n" for line in EXPECTED_EXCLUDED)
    found = {}
    for phase in ("hunt", "arbitrate"):
        result = run_script("dossier", phase, *common(g), env=g["env"])
        assert result.returncode == 0, result.stdout + result.stderr
        dossier = Path(result.stdout.strip().splitlines()[-1])
        checkout = Path(line_value(result.stderr, "CHECKOUT: "))
        gitdir = Path((checkout / ".git").read_text().removeprefix("gitdir: ").strip())
        assert (gitdir / "HEAD").read_text().strip() == head, f"{phase}: not detached at the reviewed head"
        assert str(checkout) in worktrees(g) and str(checkout) in registry_lines(g), phase
        text = dossier.read_text()
        assert first_line(text, "CHECKOUT: ").startswith("$ADVERSARIAL_CHECKOUT"), phase
        assert str(checkout) not in text and str(g["scratch"]) not in text, phase
        assert line_value(text, "BASE: ") == f"{BASE_REF} {base}", phase
        found[phase] = (dossier, text)
        if phase == "hunt":
            check_sidecar(g, "hunt", dossier, EXPECTED_EXCLUDED)
            assert "diff --git a/app.py b/app.py" in text and "===== EXCLUDED" in text
            assert "gen/out.txt b/gen/out.txt" not in text, "an excluded path's diff is embedded"
            assert size_log(g).read_bytes() == (
                b"sweep: %d bytes\n" % sweep + excluded + b"hunt: %d bytes\n" % size(dossier) + excluded
                + b"arbitrate: not run\n")
            artifact(g, "hunt").write_text("REVIEW-RAN: yes\nhunt report\n")
            recorded = run_script("record", "hunt", "--repo", str(g["repo"]), "--base", BASE_REF,
                                  "--spec", str(g["spec"]), env=g["env"])
            assert recorded.returncode == 0, recorded.stdout + recorded.stderr
    dossier, text = found["arbitrate"]
    check_sidecar(g, "arbitrate", dossier)
    assert "===== DIFF" not in text and "diff --git" not in text and "===== EXCLUDED" not in text
    assert "hunt report\n" in text, "the arbitrate dossier lost the recorded hunt report"
    sizes = (sweep, size(found["hunt"][0]), size(dossier))
    assert size_log(g).read_bytes() == (
        b"sweep: %d bytes\n" % sizes[0] + excluded + b"hunt: %d bytes\n" % sizes[1] + excluded
        + b"arbitrate: %d bytes\ntotal: %d bytes\n" % (sizes[2], sum(sizes)))


def test_paths_prints_the_log_as_its_final_line(stage, tmp_path):
    g = fresh(stage, "P", tmp_path)
    listed = run_script("paths", "--repo", str(g["repo"]), "--base", BASE_REF, env=g["env"])
    assert listed.returncode == 0, listed.stdout + listed.stderr
    run = run_dir(g)
    assert run.is_absolute()
    # The reuse counts (and any reused-phase lines) come before the log line; the preflight the gate
    # ran is the one miss.
    assert listed.stdout.splitlines() == [
        f"run {run}",
        f"preflight {run}/phase0-preflight.md",
        f"suite_log {run}/phase0-suite.log",
        *(f"{phase} {run}/{ARTIFACTS[phase]}" for phase in PHASES),
        "reuse_hits 0",
        "reuse_misses 1",
        f"dossier_sizes {run}/dossier-sizes.md",
    ]


# --- --no-sweep, re-runs and what never enters the acceptance -------------------------------------------

def test_a_no_sweep_gate_reads_absent_and_ignores_an_accepted_sweep(stage, tmp_path):
    g = fresh(stage, "N1", tmp_path)   # an accepted sweep, then `run hunt --no-sweep`
    sweep_sidecar = sidecar(gate_at(stage("R1")), "sweep").read_bytes()
    hunt = seen_dossier(g, "hunt")
    assert size_log(g).read_text() == (
        f"sweep: absent (--no-sweep)\nhunt: {size(hunt)} bytes\narbitrate: not run\n")
    accepted_run(g, "arbitrate", "--no-sweep")
    arbitrate = seen_dossier(g, "arbitrate")
    assert size_log(g).read_text() == (
        f"sweep: absent (--no-sweep)\nhunt: {size(hunt)} bytes\n"
        f"arbitrate: {size(arbitrate)} bytes\ntotal: {size(hunt) + size(arbitrate)} bytes\n")
    check_sidecar(g, "hunt", hunt)
    check_sidecar(g, "arbitrate", arbitrate)
    assert sidecar(g, "sweep").read_bytes() == sweep_sidecar, "the sweep sidecar should still be there"
    # The arbitrate dossier embeds no sweep report, though an accepted one exists.
    assert "===== PHASE 1 (sweep candidates) =====\n(sweep not configured)\n" in handed(g, "arbitrate")
    assert "===== DIFF" not in handed(g, "arbitrate")


def test_a_sweep_rerun_discards_the_hunt_and_arbitrate_sidecars(stage, tmp_path):
    g = fresh(stage, "R3", tmp_path)
    first = seen_dossier(g, "sweep")
    assert present(g) == list(PHASES)
    accepted_run(g, "sweep")
    again = seen_dossier(g, "sweep")
    # `first` lies in the prepared stage and `again` in this copy, so the paths always differ: what
    # the re-run must not reuse is the earlier run's own directory inside the session scratch.
    assert again.parent.parent == g["scratch"], again
    assert again.parent.name != first.parent.name, "the re-run reused the earlier dossier"
    check_sidecar(g, "sweep", again)
    assert present(g) == ["sweep"]
    assert size_log(g).read_text() == f"sweep: {size(again)} bytes\nhunt: not run\narbitrate: not run\n"


def test_the_sidecars_and_the_log_enter_neither_the_binding_nor_the_acceptance(stage, tmp_path):
    """An arbitration re-run over a tampered log and two sidecars that are no size - one not a
    regular file, one whose byte count is not a number - binds and stamps exactly as before."""
    g = fresh(stage, "R3", tmp_path)
    def stamps() -> dict[str, list[str]]:
        # Every stamp line but the report's own hash: each run's report names its own checkout.
        return {phase: [line for line in stamp(g, phase).read_text().splitlines()
                        if phase != "arbitrate" or not line.startswith("sha256=")] for phase in PHASES}

    binding = (run_dir(g) / "arbitrate.binding").read_text()
    before = stamps()
    size_log(g).write_text("tampered\n")
    sidecar(g, "sweep").unlink()
    os.mkfifo(sidecar(g, "sweep"))
    sidecar(g, "hunt").write_text("bytes=12x\n")
    accepted_run(g, "arbitrate")
    assert (run_dir(g) / "arbitrate.binding").read_text() == binding
    assert stamps() == before
    assert all(len(lines) > 1 for lines in before.values()), before
    assert size_log(g).read_text() == (
        f"sweep: not run\nhunt: not run\narbitrate: {size(seen_dossier(g, 'arbitrate'))} bytes\n")


# --- writes that do not complete leave no sidecar and no checkout ---------------------------------------

@pytest.mark.parametrize("flow", ["run", "dossier"])
def test_a_failed_dossier_write_leaves_no_sidecar_checkout_or_launch(stage, tmp_path, flow):
    """git refuses the dossier's diffstat, so the write fails once the checkout exists."""
    g = fresh(stage, "R1", tmp_path)
    sweep = size(seen_dossier(g, "sweep"))
    size_log(g).write_text("stale\n")
    env = failing_git_env(g, "diff", "--stat")
    if flow == "run":
        result = run_phase(g, "hunt", env=env)
        assert not (g["scratch"] / "seen-hunt").exists(), "the agent ran on a dossier that failed"
    else:
        result = run_script("dossier", "hunt", *common(g), env=env)
        assert result.stdout == "", "a dossier path was delivered for a write that failed"
    assert result.returncode != 0, result.stdout + result.stderr
    assert "hunt dossier" in errors(result), result.stderr
    assert present(g) == ["sweep"]
    # The removal found no hunt sidecar, and the log was rebuilt all the same.
    assert size_log(g).read_text() == f"sweep: {sweep} bytes\nhunt: not run\narbitrate: not run\n"
    assert_no_checkout_left(g)
    assert_phase_never_started(g, "hunt")


def test_a_dossier_the_exit_trap_undoes_leaves_no_sidecar_or_checkout(stage, tmp_path):
    """With stdout closed the dossier and its sidecar are written, but the path never reaches the
    caller, so the exit trap undoes both. The sweep sidecar's byte count has 19 digits, one more
    than a size may have, so the rebuilt log reads the sweep as not run."""
    g = fresh(stage, "R1", tmp_path)
    sidecar(g, "sweep").write_text("bytes=1234567890123456789\n")
    result = subprocess.run(
        ["bash", "-c", 'exec >&-; exec bash "$0" "$@"', str(SCRIPT), "dossier", "hunt", *common(g)],
        stderr=subprocess.PIPE, text=True, env=g["env"], cwd=str(ROOT), timeout=120,
    )
    assert result.returncode != 0, result.stderr
    assert "hunt dossier" in errors(result), result.stderr
    assert present(g) == ["sweep"]
    assert size_log(g).read_text() == NOT_RUN
    assert_no_checkout_left(g)
    assert_phase_never_started(g, "hunt")


@pytest.mark.parametrize("flow", ["run", "dossier"])
def test_a_failed_checkout_leaves_no_launch_and_discards_like_a_rerun(stage, tmp_path, flow):
    g = fresh(stage, "R3", tmp_path)
    earlier = frozenset(dossiers(g, "sweep"))
    seen = (g["scratch"] / "seen-sweep" / "path").read_text()
    env = failing_git_env(g, "worktree", "add")
    if flow == "run":
        result = run_phase(g, "sweep", env=env)
        assert result.stderr.splitlines()[-1].endswith(" exit=3"), result.stderr
        assert (g["scratch"] / "seen-sweep" / "path").read_text() == seen, "the agent ran without a checkout"
    else:
        result = run_script("dossier", "sweep", *common(g), env=env)
        assert result.stdout == "" and "CHECKOUT: " not in result.stderr
    assert result.returncode == 3, result.stdout + result.stderr   # git's own status
    # The phase began, so its sidecar and the later phases' are gone; it never started.
    assert present(g) == []
    assert size_log(g).read_text() == NOT_RUN
    assert_no_checkout_left(g)
    assert_phase_never_started(g, "sweep", earlier)


def test_a_checkout_that_cannot_be_registered_is_never_advertised(stage, tmp_path):
    """A checkout `cleanup` would refuse (not in the registry) is removed, and the dossier fails."""
    g = fresh(stage, "P", tmp_path)
    (g["repo"] / ".git" / "adversarial-pipeline" / "checkouts.registry").mkdir()   # the append fails
    result = run_script("dossier", "sweep", *common(g), env=g["env"])
    assert result.returncode == 2, result.stdout + result.stderr
    assert result.stdout == "" and "CHECKOUT: " not in result.stderr
    assert worktrees(g) == [], "an unregistered throwaway worktree was left behind"
    assert not list(g["scratch"].rglob("head-*")), "a checkout directory was left on disk"
    assert_phase_never_started(g, "sweep")


def test_an_invocation_refused_before_the_phase_begins_changes_no_sidecar_and_not_the_log(stage, tmp_path):
    g = fresh(stage, "R1", tmp_path)
    os.utime(size_log(g), (1, 1))
    before = (sidecar(g, "sweep").read_bytes(), size_log(g).read_bytes())
    no_hunt = run_script("dossier", "arbitrate", *common(g), env=g["env"])
    assert no_hunt.returncode == 13, no_hunt.stdout + no_hunt.stderr   # no accepted hunt
    no_agent = run_script("run", "sweep", *common(g), env=g["env"])
    assert no_agent.returncode == 2, no_agent.stdout + no_agent.stderr   # no --agent-cmd
    # The sweep was accepted for another story: under this spec the hunt has no accepted sweep.
    other = g["home"] / "other-spec.md"
    other.write_text("A different story.\n")
    other_spec = run_script("dossier", "hunt", "--repo", str(g["repo"]), "--base", BASE_REF,
                            "--spec", str(other), "--scratch", str(g["scratch"]), env=g["env"])
    assert other_spec.returncode == 13, other_spec.stdout + other_spec.stderr
    assert other_spec.stdout == "" and present(g) == ["sweep"]
    assert (sidecar(g, "sweep").read_bytes(), size_log(g).read_bytes()) == before
    assert size_log(g).stat().st_mtime == 1, "a refused invocation rewrote the log"
    assert stamp(g, "sweep").is_file()


# --- a sidecar or a log that cannot be written only warns ------------------------------------------------

def test_a_log_write_failure_warns_once_and_changes_no_outcome(stage, tmp_path):
    g = fresh(stage, "P", tmp_path)
    blocker = size_log(g)
    blocker.unlink()   # the preflight's discards already wrote it
    blocker.mkdir()
    (blocker / "keep").write_text("a directory in the log's place cannot be replaced\n")
    result = accepted_run(g, "sweep")
    assert result.stderr.splitlines()[-1].endswith(" exit=0"), result.stderr
    # The log is rebuilt when the phase begins and again after its sidecar: one warning for both.
    found = warnings(result)
    assert len(found) == 1 and "dossier-sizes.md" in found[0], result.stderr
    check_sidecar(g, "sweep", seen_dossier(g, "sweep"))
    assert stamp(g, "sweep").is_file()
    assert [p.name for p in blocker.iterdir()] == ["keep"]
    assert leftover_temporaries(g) == []


def test_a_run_whose_measurement_fails_warns_once_and_keeps_no_sidecar(stage, tmp_path):
    """`wc` fails on the dossier the agent rewrote, the only state a run may measure. The run is a
    sweep re-run, so the sidecar of the earlier sweep is gone too: none is left to read as its size."""
    g = fresh(stage, "R1", tmp_path)
    assert present(g) == ["sweep"]
    env = fake_bin_env(g, "wc", (
        'input="$(cat; echo x)"\n'
        'case "$input" in *"appended by the agent"*) echo "wc: refused" >&2; exit 1;; esac\n'
        f'printf "%s" "${{input%x}}" | "{shutil.which("wc")}" "$@"\n'))
    result = run_phase(g, "sweep", env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stderr.splitlines()[-1].endswith(" exit=0"), result.stderr
    found = warnings(result)
    assert len(found) == 1 and "sweep" in found[0], result.stderr
    assert "wc: refused" not in result.stderr, result.stderr
    assert present(g) == []
    assert size_log(g).read_text() == NOT_RUN
    assert stamp(g, "sweep").is_file()
    assert leftover_temporaries(g) == []


def test_a_failed_sidecar_write_never_removes_a_sidecar_another_write_published(stage, tmp_path):
    """A concurrent write of the same phase publishes its sidecar while this one is measuring."""
    g = fresh(stage, "P", tmp_path)
    side = sidecar(g, "sweep")
    published = b"path=/elsewhere/sweep-dossier.md\nbytes=7\n"
    env = fake_bin_env(g, "wc", f'printf "%b" {published.decode()!r} > {str(side)!r}\nexit 1\n')
    result = run_script("dossier", "sweep", *common(g), env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert Path(result.stdout.strip().splitlines()[-1]).is_file()
    assert len(warnings(result)) == 1, result.stderr
    assert side.read_bytes() == published
    assert leftover_temporaries(g) == []


def test_an_unwritable_sidecar_record_warns_even_with_no_excluded_lines(stage, tmp_path):
    """The arbitrate record has no excluded lines; a failed write of it must still warn. The sweep
    sidecar carries no byte count, so the log reads the sweep as not run."""
    g = fresh(stage, "R2", tmp_path)
    sidecar(g, "sweep").write_text("path=x\n")
    # The arbitrate dossier embeds no diff, so python3 runs only for its sidecar record, for
    # filling the agent command's placeholders and for the tripwire's config fingerprint (its
    # program prints `config-key` lines); this fake passes the last two to the real interpreter.
    env = fake_bin_env(
        g, "python3",
        f'case "$*" in *fill-command-placeholders.py*|*config-key*) exec {shutil.which("python3")!r} "$@" ;; esac\n'
        'exit 1\n',
    )
    result = run_phase(g, "arbitrate", env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    found = warnings(result)
    assert len(found) == 1 and "arbitrate" in found[0], result.stderr
    assert present(g) == ["sweep", "hunt"]
    assert size_log(g).read_text() == (
        f"sweep: not run\nhunt: {size(seen_dossier(g, 'hunt'))} bytes\narbitrate: not run\n")
    assert leftover_temporaries(g) == []


def test_a_run_whose_agent_fails_still_records_its_completed_dossier(stage, tmp_path):
    g = fresh(stage, "P", tmp_path)
    result = run_phase(g, "sweep", agent=AGENT + "; exit 1")
    assert result.returncode == 15, result.stdout + result.stderr
    assert result.stderr.splitlines()[-1].endswith(" exit=15"), result.stderr
    check_sidecar(g, "sweep", seen_dossier(g, "sweep"))
    assert not stamp(g, "sweep").exists()


# --- the recorded dossier path ---------------------------------------------------------------------------

def test_a_relative_tmpdir_still_records_an_absolute_dossier_path(stage, tmp_path):
    """Without --scratch the dossier lands under TMPDIR, which may be relative to the repository."""
    g = fresh(stage, "P", tmp_path)
    (g["repo"] / "reltmp").mkdir()
    result = run_script("dossier", "sweep", "--repo", str(g["repo"]), "--base", BASE_REF,
                        "--spec", str(g["spec"]), env={**g["env"], "TMPDIR": "reltmp"})
    assert result.returncode == 0, result.stdout + result.stderr
    dossier = g["repo"] / result.stdout.strip().splitlines()[-1]
    path = line_value(sidecar(g, "sweep").read_text(), "path=")
    assert path == str(dossier.resolve()) and Path(path).is_absolute(), path


def test_a_dossier_path_with_a_newline_stays_one_escaped_line(stage, tmp_path):
    g = fresh(stage, "P", tmp_path)
    scratch = g["home"] / "odd\nscratch"
    scratch.mkdir()
    result = run_script("dossier", "sweep", "--repo", str(g["repo"]), "--base", BASE_REF,
                        "--spec", str(g["spec"]), "--scratch", str(scratch), env=g["env"])
    assert result.returncode == 0, result.stdout + result.stderr
    lines = sidecar(g, "sweep").read_bytes().splitlines()
    assert len(lines) == 2, lines
    assert lines[0].startswith(b'path="') and b"odd\\nscratch" in lines[0], lines[0]
    assert lines[1].startswith(b"bytes="), lines[1]
