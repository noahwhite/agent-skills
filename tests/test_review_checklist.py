"""SKL-342: the diff-triggered review checklist.

`.agent-skills/review-checklist.txt` maps diff paths to review items, one `<bash glob> | <review item>`
per line. `run-adversarial-pipeline.sh checklist --base REF` prints the items, read from REF, whose
glob matches a path changed between REF and HEAD, and the sweep dossier carries them under a
`Review checklist` heading. The checks here read only the working tree and fixture repositories,
never this repository's git history.

Each script run costs far more than the fixture repository it reads, so one run answers as many
questions as its checklist and diff can carry.
"""

import fnmatch
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHECKLIST = ROOT / ".agent-skills" / "review-checklist.txt"
SCRIPT = ROOT / "skills" / "adversarial-review-pipeline" / "scripts" / "run-adversarial-pipeline.sh"
CHECKLIST_REL = ".agent-skills/review-checklist.txt"
BASE_REF = "base"
HEADING = re.compile(r"^===== Review checklist\b.*$", re.M)

FIXTURE_CHECKLIST = (
    "# fixture checklist\n"
    "# src/*.py | A commented-out item that must never print.\n"
    "\n"
    "src/*.py | Check the error path of every changed function.\n"
    "docs/* | Check every changed doc link resolves.\n"
    "src/*.py | Check the new code has a test.\n"
)


def clean_env(tmp_path: Path) -> dict[str, str]:
    """No ADVERSARIAL_* or GIT_* from the caller, no global or system git config (hooks, signing)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ADVERSARIAL_", "GIT_"))}
    runtime_tmp = tmp_path / "runtime-tmp"
    runtime_tmp.mkdir(exist_ok=True)
    empty_config = tmp_path / "empty-gitconfig"
    empty_config.touch()
    return {
        **env,
        "TMPDIR": str(runtime_tmp),
        "GIT_CONFIG_GLOBAL": str(empty_config),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "agent-skills",
        "GIT_AUTHOR_EMAIL": "agent-skills@example.com",
        "GIT_COMMITTER_NAME": "agent-skills",
        "GIT_COMMITTER_EMAIL": "agent-skills@example.com",
    }


def git(repo: Path, env: dict[str, str], *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True,
    ).stdout.strip()


def write(repo: Path, rel: str, text: str | bytes) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text)


def commit(repo: Path, env: dict[str, str], message: str, tag: str | None = None) -> None:
    git(repo, env, "add", "-A")
    git(repo, env, "commit", "-qm", message)
    if tag:
        git(repo, env, "tag", tag)


def make_repo(
    tmp_path: Path,
    changes: list[str],
    checklist: str | bytes | None = FIXTURE_CHECKLIST,
    head_checklist: str | None = None,
) -> Path:
    """A base commit (tagged `base`) holding `checklist`, then a head commit touching `changes`
    and, when `head_checklist` is given, writing that text to the checklist."""
    env = clean_env(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, env, "init", "-q")
    write(repo, "README", "fixture\n")
    if checklist is not None:
        write(repo, CHECKLIST_REL, checklist)
    commit(repo, env, "base", BASE_REF)
    for rel in changes:
        write(repo, rel, f"changed {rel}\n")
    if head_checklist is not None:
        write(repo, CHECKLIST_REL, head_checklist)
    commit(repo, env, "head")
    return repo


def run_script(*args: str, env: dict[str, str], cwd: Path = ROOT) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(SCRIPT), *args], capture_output=True, text=True, env=env, cwd=str(cwd), timeout=120,
    )


def read_checklist(tmp_path: Path, repo: Path) -> subprocess.CompletedProcess:
    return run_script("checklist", "--repo", str(repo), "--base", BASE_REF, env=clean_env(tmp_path))


def drop_checklist_blob(tmp_path: Path, repo: Path, ref: str = BASE_REF) -> None:
    """Delete the checklist's loose object at `ref`, so reading it fails while the tree still names it."""
    blob = git(repo, clean_env(tmp_path), "rev-parse", f"{ref}:{CHECKLIST_REL}")
    (repo / ".git" / "objects" / blob[:2] / blob[2:]).unlink()


# --- The reader -----------------------------------------------------------------------------------

def test_the_reader_prints_each_matched_item_of_the_base_checklist_once_in_file_order(tmp_path):
    """One run: comments and blank lines are skipped, two paths matching one rule and two rules
    sharing one item print it once, items keep file order, a rule matching no changed path prints
    nothing, a malformed line and a line holding a NUL are skipped with one warning each naming the
    line, a comment holding a NUL is not warned about, and neither the head's checklist nor an
    uncommitted edit is read. The reader runs from inside the repository, without --repo."""
    base = (
        FIXTURE_CHECKLIST.encode()                             # lines 1-6
        + b"tests/* | An item for a path the diff does not touch.\n"
        + b"docs/*|No spaces around the bar.\n"                # line 8
        + b"docs/\0* | NUL inside the glob.\n"                 # line 9
        + b"  # a comment with \0 and \1 bytes\n"
        + b"docs/a.* | Check the new code has a test.\n"       # the item of line 6 again
    )
    repo = make_repo(
        tmp_path, ["docs/a.md", "docs/b.md", "src/app.py"], base,
        head_checklist="* | Injected by the change under review.\n",
    )
    write(repo, CHECKLIST_REL, "* | Uncommitted item.\n")
    result = run_script("checklist", "--base", BASE_REF, env=clean_env(tmp_path), cwd=repo)
    assert result.returncode == 0, result.stderr
    assert result.stdout == (
        "Check the error path of every changed function.\n"
        "Check every changed doc link resolves.\n"
        "Check the new code has a test.\n"
    )
    warnings = result.stderr.splitlines()
    assert len(warnings) == 2, result.stderr
    assert "line 8 " in warnings[0] and "line 9 " in warnings[1], result.stderr
    assert "NUL" in warnings[1] and "NUL" not in warnings[0], result.stderr


def test_an_unmapped_diff_prints_nothing_and_exits_0(tmp_path):
    result = read_checklist(tmp_path, make_repo(tmp_path, ["other.txt"]))
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")


def test_a_checklist_absent_at_the_base_prints_nothing_even_when_the_head_adds_one(tmp_path):
    repo = make_repo(tmp_path, ["src/app.py"], None, head_checklist=FIXTURE_CHECKLIST)
    result = read_checklist(tmp_path, repo)
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")


def test_a_changed_submodule_matches_despite_diff_ignore_submodules(tmp_path):
    env = clean_env(tmp_path)
    repo = make_repo(tmp_path, ["other.txt"], "vendor/* | Review the dependency update.\n")
    git(repo, env, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},vendor/lib")
    git(repo, env, "commit", "-qm", "add a gitlink")
    git(repo, env, "config", "diff.ignoreSubmodules", "all")
    result = read_checklist(tmp_path, repo)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "Review the dependency update.\n"


def test_an_unreadable_checklist_exits_22(tmp_path):
    repo = make_repo(tmp_path, ["docs/guide.md"])
    drop_checklist_blob(tmp_path, repo)
    result = read_checklist(tmp_path, repo)
    assert (result.returncode, result.stdout) == (22, ""), result.stderr
    assert CHECKLIST_REL in result.stderr


VENDORING_PATHS = [
    "shared/runtimes.md",
    "skills.json",
    "scripts/vendor_shared.py",
    "skills/persona-scrum-master/references/github.md",
    "skills/cleanup/scripts/check-signing-key.sh",
]


def test_the_committed_checklist_maps_every_vendoring_input_and_output_to_its_item(tmp_path):
    """The committed globs are run through the script's own matcher: each rule's item is replaced
    by its glob, so the output names the globs bash matched against the changed paths."""
    rules = []
    for line in CHECKLIST.read_text().splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            glob, bar, item = line.partition(" | ")
            assert bar and glob.strip() and item.strip(), f"not '<bash glob> | <review item>': {line!r}"
            rules.append((glob.strip(), item.strip()))
    vendoring = {glob for glob, item in rules if "scripts/vendor_shared.py --check" in item}
    assert vendoring, "no committed rule asks for the vendoring check"
    by_glob = "".join(f"{glob} | {glob}\n" for glob, _ in rules)
    result = read_checklist(tmp_path, make_repo(tmp_path, VENDORING_PATHS, by_glob))
    assert result.returncode == 0, result.stderr
    assert result.stderr == "", "a committed line is not '<bash glob> | <review item>'"
    matched = set(result.stdout.splitlines()) & vendoring
    for path in VENDORING_PATHS:
        assert any(fnmatch.fnmatchcase(path, glob) for glob in matched), f"{path} maps to no vendoring rule"


# --- The sweep dossier ----------------------------------------------------------------------------

CAP = 8192


def test_the_sweep_dossier_ends_with_the_matched_items_capped_at_whole_items(tmp_path):
    """One repository, one head, three bases, each holding its own checklist.

    `capped`: an item over the cap is left out without hiding later ones, items are kept whole while
    the cap (items joined by newlines) holds, one landing exactly on the cap is kept, the next is
    dropped, and a truncation line follows. `quiet`: nothing matches, so there is no heading.
    `gone`: the checklist blob cannot be read, so the dossier fails with 22 and prints no path."""
    items = [f"Item {n:04d} {'x' * 90}" for n in range(80)]            # 100 characters each
    exact = "Exact " + "x" * (CAP - 80 * 101 - len("Exact "))           # lands exactly on the cap
    capped = (
        f"src/*.py | Huge {'x' * 9000}\n"
        + "".join(f"src/*.py | {item}\n" for item in items)
        + f"src/*.py | {exact}\n"
        + "src/*.py | Short item past the cap.\n"
    )
    env = clean_env(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, env, "init", "-q")
    write(repo, "README", "fixture\n")
    for tag, text in (("capped", capped), ("quiet", "docs/* | Never matched.\n"), ("gone", FIXTURE_CHECKLIST)):
        write(repo, CHECKLIST_REL, text)
        commit(repo, env, tag, tag)
    write(repo, "src/app.py", "changed\n")
    write(repo, CHECKLIST_REL, "# the head's checklist differs from every base\n")
    commit(repo, env, "head")
    drop_checklist_blob(tmp_path, repo, "gone")
    scratch = tmp_path / "scratch"
    scratch.mkdir()

    def dossier(base: str) -> subprocess.CompletedProcess:
        common = ["--repo", str(repo), "--base", base, "--scratch", str(scratch)]
        preflight = run_script("preflight", *common, "--full-suite", "off", env=env)
        assert preflight.returncode == 0, preflight.stdout + preflight.stderr
        return run_script("dossier", "sweep", *common, env=env)

    built = dossier("capped")
    assert built.returncode == 0, built.stdout + built.stderr
    text = Path(built.stdout.strip()).read_text()
    heading = HEADING.search(text)
    assert heading, text[-500:]
    block = text[heading.end():].strip("\n").splitlines()
    assert block[:-1] == [f"- {item}" for item in [*items, exact]]
    assert block[-1].startswith(f"[checklist truncated at {CAP} characters;"), block[-1]

    built = dossier("quiet")
    assert built.returncode == 0, built.stdout + built.stderr
    assert not HEADING.search(Path(built.stdout.strip()).read_text())

    built = dossier("gone")
    assert (built.returncode, built.stdout) == (22, ""), built.stderr
