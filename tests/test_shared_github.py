"""The reverse-apply presence check that shared/github.md prescribes for a per-story promotion.

The four git commands are read out of the Promotion section and run as written, placeholders
filled, against a fixture repository, so a flag dropped from the prose fails here.
"""

import json
import os
import re
import shlex
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GITHUB = ROOT / "shared" / "github.md"

REVERSE_APPLY_PREFIXES = ("git worktree add ", "git diff-tree ", "git -C <worktree> apply ", "git worktree remove ")
# The fixture ignores the user's git environment and global and system config, so only the hostile config it sets applies.
GIT_ENV = {
    **{key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "LANG", "LC_"))},
    "LC_ALL": "C",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}


def promotion_code_spans() -> list[str]:
    text = GITHUB.read_text()
    match = re.search(r"^## Promotion\s*$", text, re.MULTILINE)
    assert match, "missing section: Promotion"
    body = text[match.end():]
    body = body[: m.start()] if (m := re.search(r"^## ", body, re.MULTILINE)) else body
    return re.findall(r"`([^`]+)`", body)


def test_every_promotion_and_merge_method_the_schema_allows_is_named_in_the_promotion_section() -> None:
    """A value added to either enum with no rule for it leaves a promotion under that value undefined."""
    git = json.loads((ROOT / "profile" / "schema.json").read_text())["properties"]["git"]["properties"]
    allowed = {*git["promotion"]["enum"], *git["merge_method"]["enum"]}
    assert allowed and allowed - set(promotion_code_spans()) == set()


def reverse_apply_commands() -> list[str]:
    """The four commands the presence check prescribes: the code spans that carry its placeholders."""
    commands = [
        span for span in promotion_code_spans()
        if span.startswith(REVERSE_APPLY_PREFIXES) and ("<worktree>" in span or "<patch>" in span)
    ]
    order = [next(prefix for prefix in REVERSE_APPLY_PREFIXES if command.startswith(prefix)) for command in commands]
    assert order == list(REVERSE_APPLY_PREFIXES), commands
    return commands


# The two commits the story moves the submodule pointer between. A gitlink is only an entry in a tree:
# the commands under test compare entries, so the commits themselves need not exist.
MODULE_OLD = "1" * 40
MODULE_NEW = "2" * 40
FILE, EXECUTABLE, GITLINK = "100644", "100755", "160000"
Snapshot = dict[str, tuple[str, bytes]]

FILLER = ["top"] + [f"filler {n}" for n in range(12)] + ["one", "old line", "two", "end"]


def doc(changes: dict[str, str]) -> tuple[str, bytes]:
    """docs/f.md with some of its lines replaced."""
    return FILE, ("\n".join(changes.get(line, line) for line in FILLER) + "\n").encode()


def snapshots() -> dict[str, Snapshot]:
    """The whole tree of every commit of the fixture, by name."""
    base: Snapshot = {
        "docs/f.md": doc({}),
        "tool.sh": (FILE, b"echo tool\n"),
        "docs/blob.bin": (FILE, b"\x00base\n"),
        ".gitattributes": (FILE, b"*.md diff=hostile\n"),
        ".gitmodules": (FILE, b'[submodule "mod"]\n\tpath = mod\n\turl = ./mod\n\tignore = all\n'),
        "mod": (GITLINK, MODULE_OLD.encode()),
        "docs/old name.md": (FILE, b"renamed by the story\n"),
        "docs/other.md": (FILE, b"other story\n"),
        "docs/gone.md": (FILE, b"deleted by the story\n"),
        "docs/no-newline.md": (FILE, b"no newline"),
        "docs/space.md": (FILE, b"trailing space \n"),
    }

    def change(parent: Snapshot, changes: dict[str, tuple[str, bytes] | None]) -> Snapshot:
        """A new tree: the parent's with each path replaced, or deleted where the change is None."""
        merged = {**parent, **changes}
        return {path: entry for path, entry in merged.items() if entry is not None}

    # First story commit: change a line, a binary file and a submodule pointer, add a file, rename a file
    # whose name has a space.
    first_changes = {
        "docs/f.md": doc({"old line": "new line"}),
        "mod": (GITLINK, MODULE_NEW.encode()),
        "docs/blob.bin": (FILE, b"\x00story\n"),
        "docs/added.md": (FILE, b"added by the story\n"),
        "docs/old name.md": None,
        "docs/new;name.md": base["docs/old name.md"],
    }
    first = change(base, first_changes)
    # Another story's commit lands between the two selected commits.
    other = change(first, {"docs/other.md": (FILE, b"other story, changed\n")})
    # Second story commit: another hunk of the same file, a mode change, a deleted file, a file without
    # a trailing newline, and a line that had trailing whitespace.
    story = {"old line": "new line", "filler 3": "filler 3, story"}
    second = change(other, {
        "docs/f.md": doc(story),
        "tool.sh": (EXECUTABLE, b"echo tool\n"),
        "docs/gone.md": None,
        "docs/no-newline.md": (FILE, b"no newline, story"),
        "docs/space.md": (FILE, b"trailing space removed by the story\n"),
    })
    # A later change far from the story's lines keeps the story's merged context intact.
    kept = {**story, "top": "top, later"}
    later = change(second, {"docs/f.md": doc(kept)})
    return {
        "base": base,
        "first": first,
        "other": other,
        "second": second,
        "present": later,
        # What `git revert` of each commit leaves on top of the later change.
        "other-reverted": change(later, {"docs/other.md": base["docs/other.md"]}),
        "first-reverted": change(later, {
            "docs/f.md": doc({"filler 3": "filler 3, story", "top": "top, later"}),
            "mod": base["mod"],
            "docs/blob.bin": base["docs/blob.bin"],
            "docs/added.md": None,
            "docs/new;name.md": None,
            "docs/old name.md": base["docs/old name.md"],
        }),
        "second-reverted": change(later, {
            "docs/f.md": doc({"old line": "new line", "top": "top, later"}),
            **{path: other[path] for path in ("tool.sh", "docs/gone.md", "docs/no-newline.md", "docs/space.md")},
        }),
        # One later change each, to the story's lines, their context, or what else the story touched.
        "substring": change(later, {"docs/f.md": doc({**kept, "old line": "new line, extended"})}),
        "context-changed": change(later, {"docs/f.md": doc({**kept, "filler 11": "filler 11, later"})}),
        "context-respaced": change(later, {"docs/f.md": doc({**kept, "filler 11": "filler  11"})}),
        "renamed-later": change(later, {"docs/f.md": None, "docs/g.md": later["docs/f.md"]}),
        "mode-reverted": change(later, {"tool.sh": other["tool.sh"]}),
        "binary-reverted": change(later, {"docs/blob.bin": base["docs/blob.bin"]}),
        "submodule-reverted": change(later, {"mod": base["mod"]}),
    }


# name: parents. The story's second commit is selected as its merge commit (merge_method merge), whose
# tree is the second commit's; every branch the check runs against descends from the later change.
HISTORY = {
    "base": (),
    "first": ("base",),
    "other": ("first",),
    "second": ("other",),
    "merge": ("other", "second"),
    "present": ("merge",),
}
BRANCHES = (
    "present", "other-reverted", "first-reverted", "second-reverted", "substring", "context-changed",
    "context-respaced", "renamed-later", "mode-reverted", "binary-reverted", "submodule-reverted",
)


def fast_import_stream(trees: dict[str, Snapshot]) -> tuple[bytes, dict[str, int]]:
    """A `git fast-import` stream that writes every commit, and the mark of each."""
    history = {**HISTORY, **{name: ("present",) for name in BRANCHES if name != "present"}}
    trees = {**trees, "merge": trees["second"]}
    marks = {name: number for number, name in enumerate(history, 1)}
    out = []
    for name, parents in history.items():
        ref = f"refs/remotes/origin/{name}" if name in BRANCHES else f"refs/fixture/{name}"
        out.append(f"commit {ref}\nmark :{marks[name]}\n".encode())
        out.append(b"committer agent-skills <agent-skills@example.com> 1700000000 +0000\n")
        out.append(f"data {len(name)}\n{name}\n".encode())
        for word, parent in zip(("from", "merge"), parents):
            out.append(f"{word} :{marks[parent]}\n".encode())
        out.append(b"deleteall\n")
        for path, (mode, data) in sorted(trees[name].items()):
            if mode == GITLINK:
                out.append(f"M {mode} {data.decode()} {path}\n".encode())
            else:
                out.append(f"M {mode} inline {path}\ndata {len(data)}\n".encode() + data + b"\n")
    return b"".join(out), marks


HOSTILE_CONFIG = """
[color]
\tui = always
\tdiff = always
[diff]
\tignoreSubmodules = all
\texternal = true
\tcontext = 0
\tnoprefix = true
\tmnemonicPrefix = true
\trelative = true
[diff "hostile"]
\ttextconv = tr a-z A-Z
[apply]
\twhitespace = error
\tignoreWhitespace = change
[core]
\tfileMode = false
"""


class PromotionRepo:
    """A fixture repository whose story is two selected commits with another story's commit between them."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.repo = root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        stream, marks = fast_import_stream(snapshots())
        exported = root / "marks"
        subprocess.run(
            ["git", "-C", str(self.repo), "fast-import", "--quiet", f"--export-marks={exported}"],
            input=stream, check=True, capture_output=True, env=GIT_ENV,
        )
        sha = dict(line.split() for line in exported.read_text().splitlines())
        self.selection = [sha[f":{marks['first']}"], sha[f":{marks['merge']}"]]
        self.git("checkout", "-q", "--detach", "origin/present")
        # Hostile config the prescribed commands must ignore: an external diff driver, a textconv driver,
        # zero context lines, no or relative path prefixes (the commands run from a subdirectory), forced
        # color, hidden submodules, whitespace errors, whitespace-tolerant context matching, and no file modes.
        with open(self.repo / ".git" / "config", "a") as config:
            config.write(HOSTILE_CONFIG)

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(self.repo), *args], check=True, capture_output=True, text=True, env=GIT_ENV
        ).stdout.strip()

    def run(self, command: str, branch: str, name: str, commit: str = "", patch: str = "") -> subprocess.CompletedProcess:
        """Run one prescribed command, placeholders filled, from a subdirectory of the repository.

        `<worktree>` and `<patch>` sit outside the repository; the command runs as argv, not through a shell,
        and a trailing `>> <patch>` appends its output to the patch (`> <patch>` overwrites it).
        """
        command = command.replace("origin/<profile.git.integration_branch>", branch).replace("<commit>", commit)
        command = command.replace("<worktree>", str(self.root / f"wt-{name}"))
        command = command.replace("<patch>", str(self.root / f"{patch or name}.patch"))
        assert not re.search(r"<[a-z]", command), command
        argv, redirect, target = re.split(r" (>>?) ", command) if " >" in command else (command, "", "")
        cwd = self.repo / "docs"
        if redirect:
            with open(target, "a" if redirect == ">>" else "w") as out:
                return subprocess.run(shlex.split(argv), cwd=cwd, stdout=out, stderr=subprocess.PIPE, text=True, env=GIT_ENV)
        return subprocess.run(shlex.split(argv), cwd=cwd, capture_output=True, text=True, env=GIT_ENV)

    def save_patch(self, name: str) -> None:
        """Append the diff of each selected commit, in order, to a new `<patch>`."""
        diff = reverse_apply_commands()[1]
        for commit in self.selection:
            saved = self.run(diff, "", name, commit)
            assert saved.returncode == 0, saved.stderr

    def presence(self, name: str, patch: str = "story") -> subprocess.CompletedProcess:
        """The check's result against `origin/<name>`, in a throwaway worktree that is removed again."""
        add, _, check, remove = reverse_apply_commands()
        branch = f"origin/{name}"
        added = self.run(add, branch, name, patch=patch)
        assert added.returncode == 0, added.stderr
        result = self.run(check, branch, name, patch=patch)
        removed = self.run(remove, branch, name, patch=patch)
        assert removed.returncode == 0, removed.stderr
        return result


def confirmed(result: subprocess.CompletedProcess) -> bool:
    """The prescribed verdict: confirmed only on exit 0 with no output; not confirmed on exit 1 or any output."""
    output = result.stdout + result.stderr
    assert result.returncode in (0, 1), output
    return result.returncode == 0 and not output


# Each variant is the integration branch after one later change; only the first two leave the story's
# change present with its merged context.
PRESENT = {
    "present": True,
    "other-reverted": True,
    "first-reverted": False,
    "second-reverted": False,
    "substring": False,
    "context-changed": False,
    "context-respaced": False,
    "renamed-later": False,
    "mode-reverted": False,
    "binary-reverted": False,
    "submodule-reverted": False,
}


def test_prescribed_reverse_apply_check(tmp_path: Path) -> None:
    """One repository serves every case: building it is most of the cost, and each check is read-only on it."""
    repo = PromotionRepo(tmp_path)
    status_before = repo.git("status", "--porcelain", "--untracked-files=all")
    repo.save_patch("story")
    results = {name: repo.presence(name) for name in PRESENT}
    verdicts = {name: confirmed(result) for name, result in results.items()}
    assert verdicts == PRESENT, {n: r.stdout + r.stderr for n, r in results.items() if verdicts[n] != PRESENT[n]}
    # The output branch of the verdict: a reverted mode exits 0, and only its printed warning makes it not confirmed.
    mode = results["mode-reverted"]
    assert mode.returncode == 0 and mode.stderr and not mode.stdout, mode.stdout + mode.stderr
    # Every throwaway worktree is gone and the repository's own tree is untouched.
    worktrees = [
        line.removeprefix("worktree ")
        for line in repo.git("worktree", "list", "--porcelain").splitlines()
        if line.startswith("worktree ")
    ]
    assert worktrees == [str(repo.repo)]
    assert repo.git("status", "--porcelain", "--untracked-files=all") == status_before
    # A patch git cannot read is neither confirmed nor not confirmed: the check fails with another status,
    # and the worktree is still removed.
    (repo.root / "unreadable.patch").write_text("not a patch\n")
    failed = repo.presence("present", patch="unreadable")
    assert failed.returncode not in (0, 1), failed.stderr
    # A missing integration ref fails the worktree step instead of passing the check.
    add = reverse_apply_commands()[0]
    assert repo.run(add, "origin/missing", "missing").returncode != 0
