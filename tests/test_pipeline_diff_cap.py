"""The sweep and hunt dossiers embed a per-file capped `--unified=1` diff with an exact marker.

SKL-87. Each file's diff section (the `diff --git` header, the hunk headers and every hunk) is
capped at 4096 bytes. A section over the cap loses whole hunks from the end, and its remainder is
replaced by exactly one marker line naming the file and its byte counts and pointing at the
phase checkout the dossier's `CHECKOUT: ` line names, never at a per-run path. A section at or
below the cap is the byte-identical `git diff --no-ext-diff --unified=1` output. The tests exercise sweep and hunt on the `run` and the
`dossier` flows over a real two-commit repository (never `--base HEAD`, whose empty diff would pass
vacuously), and compare every dossier section with the sections git itself produced.

The cap is decided per file, so one repository carries every case as its own file. It is built and
preflighted once per test run (shared between xdist workers), each of the six dossiers is written
once on its own copy of it, and each test reads the stored bytes of the dossiers it names.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "adversarial-review-pipeline" / "scripts" / "run-adversarial-pipeline.sh"
BASE_REF = "base"
CAP = 4096
FLOWS = ("run", "dossier")
PHASES = ("sweep", "hunt")

MARKER_RE = re.compile(
    rb"<!-- TRUNCATED: (?P<path>.*) \((?P<shown>\d+)/(?P<total>\d+) bytes\)"
    rb" - the full diff of this file is in your checkout \(the CHECKOUT: line\) -->\n"
)


def neutral_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """The host environment without ADVERSARIAL_* and GIT_* variables and without global or system
    git config, so a host's diff settings (renames, color, prefixes, submodule format) shape neither
    the fixtures, the oracle nor the script under test."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ADVERSARIAL_", "GIT_"))}
    return {**env, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", **(extra or {})}


NEUTRAL_GIT = neutral_env()


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True, env=NEUTRAL_GIT,
    ).stdout.strip()


def git_bytes(repo: Path, *args: str, env: dict[str, str] | None = None) -> bytes:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True,
                          env=env or NEUTRAL_GIT).stdout


def run_script(*args: str, env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=600,
    )


def lines_of(data: bytes) -> list[bytes]:
    """Lines split on b"\\n" only; bytes.splitlines would also split on a bare CR."""
    return re.findall(rb"[^\n]*\n|[^\n]+", data)


# --- the oracle: git's own sections and the cap rules of the story ---------------------------------

def header_and_hunks(section: bytes) -> tuple[bytes, list[bytes]]:
    header, hunks = b"", []
    for line in lines_of(section):
        if line.startswith(b"@@"):
            hunks.append(b"")
        if hunks:
            hunks[-1] += line
        else:
            header += line
    return header, hunks


def longest_line_prefix(data: bytes, room: int) -> bytes:
    kept = b""
    for line in lines_of(data):
        if len(kept) + len(line) > room:
            break
        kept += line
    return kept


def expected_emission(section: bytes) -> bytes:
    """What the story says a section emits: itself at or below the cap, else whole hunks from the
    start, else the first hunk clipped at a line boundary, else a line-boundary prefix of the header."""
    if len(section) <= CAP:
        return section
    header, hunks = header_and_hunks(section)
    if len(header) > CAP:
        return longest_line_prefix(header, CAP)
    kept = header
    for i, hunk in enumerate(hunks):
        if len(kept) + len(hunk) <= CAP:
            kept += hunk
        elif i == 0:
            return kept + longest_line_prefix(hunk, CAP - len(kept))
        else:
            break
    return kept


def parse_diff_region(dossier: bytes) -> list[tuple[bytes, re.Match | None]]:
    """The dossier's DIFF section as (emitted section text, its marker match or None) in order."""
    header = re.search(rb"===== DIFF \([^\n]*\) =====\n", dossier)
    assert header, "the dossier carries no DIFF section"
    parsed: list[tuple[bytes, re.Match | None]] = []
    current = b""
    for line in lines_of(dossier[header.end():]):
        marker = MARKER_RE.fullmatch(line)
        if marker:
            if len(current) == int(marker["shown"]):
                parsed.append((current, marker))
            else:  # the marker belongs to a section of which zero bytes were emitted
                if current:
                    parsed.append((current, None))
                parsed.append((b"", marker))
            current = b""
        elif line.startswith(b"diff --git "):
            if current:
                parsed.append((current, None))
            current = line
        else:
            current += line
    if current:
        parsed.append((current, None))
    return parsed


# --- repositories ---------------------------------------------------------------------------------

def seed(tmp_path: Path, base: dict[str, bytes], head: dict[str, bytes | None],
         head_ops=None) -> Path:
    """A base commit tagged `base` holding `base`, then a head commit applying `head` (None
    deletes) and `head_ops(repo)` (renames, mode changes)."""
    repo = tmp_path / "repo"
    git(tmp_path, "init", "-q", str(repo))
    with open(repo / ".git" / "config", "a") as config:
        # an inherited signing config must not break the fixture
        config.write("[user]\n\temail = agent-skills@example.com\n\tname = agent-skills\n"
                     "[commit]\n\tgpgsign = false\n[tag]\n\tgpgsign = false\n"
                     "[core]\n\tquotepath = true\n")
    (repo / "README.md").write_bytes(b"seed\n")
    for name, data in base.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "tag", BASE_REF)
    if head_ops is not None:
        head_ops(repo)
    for name, data in head.items():
        path = repo / name
        if data is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "head")
    return repo


def gate_at(home: Path, env_extra: dict[str, str] | None = None) -> dict:
    """The gate in `home`: the repository `seed` put there, the session scratch, TMPDIR and the spec."""
    env = neutral_env({"TMPDIR": str(home / "runtime-tmp"), **(env_extra or {})})
    return {"repo": home / "repo", "scratch": home / "session-scratch", "env": env,
            "spec": home / "spec.md", "tmp": home}


def make_gate(home: Path, env_extra: dict[str, str] | None = None, preflight: bool = True) -> dict:
    g = gate_at(home, env_extra)
    g["scratch"].mkdir()
    (home / "runtime-tmp").mkdir()
    g["spec"].write_text("Story SKL-87: cap the embedded diff.\n")
    if preflight:
        result = run_script(*preflight_args(g), env=g["env"])
        assert result.returncode == 0, result.stdout + result.stderr
    return g


def copy_of(prepared: Path, home: Path, env_extra: dict[str, str] | None = None) -> dict:
    """A copy of a prepared gate; the script accepts the copied state as its own."""
    shutil.copytree(prepared, home, symlinks=True)
    return gate_at(home, env_extra)


def preflight_args(g: dict) -> list[str]:
    return ["preflight", "--full-suite", "on", "--repo", str(g["repo"]), "--base", BASE_REF,
            "--test-cmd", "true", "--scratch", str(g["scratch"])]


def common(g: dict, phase: str) -> list[str]:
    args = ["--repo", str(g["repo"]), "--base", BASE_REF, "--spec", str(g["spec"]),
            "--scratch", str(g["scratch"])]
    return args + ([] if phase == "sweep" else ["--no-sweep"])


COPY_AGENT = (
    'cp {prompt_file} "$ADVERSARIAL_SESSION_SCRATCH/seen-dossier.md"; '
    'printf "REVIEW-RAN: yes\\n" > {output_file}'
)


def dossier_bytes(g: dict, phase: str, flow: str) -> bytes:
    """The phase's dossier as the `run` agent receives it, or as the `dossier` command writes it."""
    if flow == "run":
        result = run_script("run", phase, *common(g, phase), "--agent-cmd", COPY_AGENT, env=g["env"])
        assert result.returncode == 0, result.stdout + result.stderr
        return (g["scratch"] / "seen-dossier.md").read_bytes()
    result = run_script("dossier", phase, *common(g, phase), env=g["env"])
    assert result.returncode == 0, result.stdout + result.stderr
    return Path(result.stdout.strip().splitlines()[-1]).read_bytes()


def numbered(prefix: str, count: int, changed=None) -> bytes:
    return b"".join(
        f"{prefix} {i:04d}{' CHANGED' if changed and changed(i) else ''}\n".encode()
        for i in range(1, count + 1)
    )


def deep_path(depth: int, leaf: str) -> str:
    return "/".join(["d" * 124] * depth + [leaf])


def edge_file(pad: int, changed: dict[int, bytes]) -> tuple[bytes, bytes]:
    lines = numbered("row", 60).splitlines(keepends=True)
    for i, text in changed.items():
        lines[i] = text.replace(b"PAD", b"p" * pad)
    return numbered("row", 60), b"".join(lines)


def lookalike(edit: bytes) -> bytes:  # lines 2 and 4 change, so lines 1, 3 and 5 are context
    return (b"diff --git a/x b/x\n@@ -1 +1 @@" + edit + b"\n<!-- TRUNCATED: fake (1/2 bytes) - nothing -->\n"
            b"\\ No newline at end of file" + edit + b"\n")


# a bare CR ends no line: what follows it is never a section's first line, even over the cap
CR_LOOKALIKE = b"a\rdiff --git a/y b/y\n"

FAR_TOO_LONG = deep_path(20, "far-too-long.txt")  # the `diff --git` line alone is over 4096 bytes
LONG_HEADER = deep_path(11, "long-header.txt")    # header lines total over 4096 bytes; the first fit
LONG_BINARY = deep_path(11, "blob.bin")
# `diff --git` ends at 4067 bytes, `old mode` fits, `new mode` does not
LONG_MODE = deep_path(16, "f" * 25)

# name on disk -> the marker's path: re-escaped only when it must be
ESCAPED = {
    "esc/my file.txt": "esc/my file.txt",                # spaces need no quoting
    "esc/café.txt": "esc/café.txt",                      # git quotes it in the header; the marker does not
    'esc/we"ird\\name.txt': '"esc/we\\"ird\\\\name.txt"',  # a double quote and a backslash
    'esc/quo"te.txt': '"esc/quo\\"te.txt"',              # a double quote alone
    "esc/back\\slash.txt": '"esc/back\\\\slash.txt"',    # a backslash alone
    "esc/tab\there.txt": '"esc/tab\\there.txt"',         # a control byte
}

# The edge files: (base, head) for a pad, and the span of the section that must total exactly CAP.
EDGES = {
    # the whole section is exactly the cap
    "edge-exact.txt": (lambda pad: edge_file(pad, {1: b"row 0002 PAD\n"}), len),
    # three hunks: the pad sits in the second, so header + hunks 1-2 is exactly the cap
    "edge-hunks.txt": (
        lambda pad: edge_file(pad, {1: b"row 0002 CHANGED\n", 20: b"row 0021 PAD\n",
                                    49: b"row 0050 CHANGED\n"}),
        lambda section: len(header_and_hunks(section)[0]) + sum(
            len(h) for h in header_and_hunks(section)[1][:2])),
    # one long hunk; the pad grows its second removed line so a line boundary falls on the cap
    "edge-clip.txt": (
        lambda pad: (b"old 0001\nold 0002 " + b"p" * pad + b"\n" + numbered("old", 300)[18:],
                     numbered("new", 300)),
        lambda section: len(longest_line_prefix(section, CAP))),
}


def fixture_files(pads: dict[str, int]) -> tuple[dict, dict]:
    """Every case as its own file of one repository: (base, head)."""
    base = {
        # at or below the cap
        "below/app.py": b"def total(items):\n    return sum(items)\n",
        "below/crlf.txt": b"one\r\ntwo\r\nthree",
        "below/plain.txt": numbered("row", 40),
        "below/blob.bin": bytes(range(256)),
        "below/run.sh": b"#!/bin/sh\n",
        "below/a.txt": numbered("same", 30),
        # over the cap
        "big.txt": numbered("line", 800),
        "one-hunk.txt": numbered("old", 300),
        "wide.txt": b"before\n" + b"z" * 10000 + b"\nafter\n",
        "two.txt": numbered("row", 600),
        "crlf-clip.txt": b"".join(f"old {i:04d}\r\n".encode() for i in range(1, 301))[:-2],
        FAR_TOO_LONG: b"a\nb\nc\n",
        LONG_HEADER: b"a\nb\nc\n",
        LONG_BINARY: bytes(range(256)) * 4,
        LONG_MODE: b"#!/bin/sh\n",
        "src/old name.txt": numbered("keep", 400),
        "gone/deleted.txt": numbered("bye", 400),
        "patch.txt": lookalike(b"") + numbered("body", 600),
        **{name: numbered("old", 200) for name in ESCAPED},
    }
    head = {
        "below/app.py": b"def total(items):\n    return sum(i for i in items if i > 0)\n",
        "below/crlf.txt": b"one\r\nTWO\r\nthree",  # CRLF endings and no newline at the end of the file
        "below/plain.txt": numbered("row", 40, lambda i: i in (5, 30)),
        "below/blob.bin": bytes(range(255, -1, -1)),
        "big.txt": numbered("line", 800, lambda i: i % 8 == 0),
        "one-hunk.txt": numbered("new", 300),
        "wide.txt": b"before\n" + b"y" * 10000 + b"\nafter\n",
        # a small first hunk leaves room for several lines of the large second one, which still goes
        "two.txt": numbered("row", 600, lambda i: i == 3 or 100 <= i <= 400),
        "crlf-clip.txt": b"".join(f"new {i:04d}\n".encode() for i in range(1, 301)),
        FAR_TOO_LONG: b"a\nB\nc\n",
        LONG_HEADER: b"a\nB\nc\n",
        LONG_BINARY: bytes(range(255, -1, -1)) * 4,
        "gone/deleted.txt": None,
        "moved/new name.txt": numbered("keep", 400, lambda i: i % 8 == 0),
        "added.txt": numbered("fresh", 200) + CR_LOOKALIKE + numbered("more", 400),
        "patch.txt": lookalike(b" edited") + numbered("body", 600, lambda i: i % 8 == 0),
        **{name: numbered("new", 200) for name in ESCAPED},
    }
    for name, (make, _) in EDGES.items():
        base[name], head[name] = make(pads[name])
    return base, head


def head_ops(repo: Path) -> None:
    (repo / "moved").mkdir()
    git(repo, "mv", "src/old name.txt", "moved/new name.txt")
    git(repo, "mv", "below/a.txt", "below/b.txt")  # a pure rename
    (repo / "below/run.sh").chmod(0o755)
    (repo / LONG_MODE).chmod(0o755)
    sub = repo / "sub"
    sub.mkdir()
    git(sub, "init", "-q")
    git(sub, "config", "commit.gpgsign", "false")
    git(sub, "-c", "user.name=s", "-c", "user.email=s@example.com", "commit", "-q",
        "--allow-empty", "-m", "s")


UNIFIED = ("diff", "--no-ext-diff", "--unified=1", f"{BASE_REF}...HEAD")
DOSSIERS = [(phase, flow) for phase in PHASES for flow in FLOWS]


def hostile_config(base: Path) -> dict[str, str]:
    """The hostile user config, and a terminal width that would widen an unpinned diffstat."""
    return {"GIT_CONFIG_GLOBAL": str(base / "hostile.gitconfig"), "GIT_CONFIG_NOSYSTEM": "1",
            "COLUMNS": "200"}


def build_base(work: Path) -> None:
    """The preflighted gate (`work/g`), and in `work/out` git's own diff (`oracle`), the same call
    under the hostile config (`hostile`) and the pinned diffstat (`stat`)."""
    # the pad that brings each edge file's measured span to exactly the cap, from an unpadded probe
    probe = work / "probe"
    probe.mkdir()
    base, head = {}, {}
    for name, (make, _) in EDGES.items():
        base[name], head[name] = make(0)
    unpadded = git_bytes(seed(probe, base, head), *UNIFIED)
    pads = {}
    for section in split_sections(unpadded):
        name = lines_of(section)[0].split(b" b/")[1].strip().decode()
        measured = EDGES[name][1](section)
        assert measured < CAP
        pads[name] = CAP - measured
    shutil.rmtree(probe)

    # color, no or mnemonic prefixes and submodule logs in the user's config change git's output;
    # the dossier's sections must still be git's plain --unified=1 sections, capped
    (work / "hostile.gitconfig").write_text(
        "[color]\n\tui = always\n\tdiff = always\n"
        "[diff]\n\tnoprefix = true\n\tmnemonicPrefix = true\n\tsubmodule = log\n"
    )
    home = work / "g"
    home.mkdir()
    repo = seed(home, *fixture_files(pads), head_ops)
    g = make_gate(home, hostile_config(work))
    out = work / "out"
    out.mkdir()
    (out / "oracle").write_bytes(git_bytes(repo, *UNIFIED))
    (out / "hostile").write_bytes(git_bytes(repo, *UNIFIED, env=g["env"]))
    # the diffstat is git's own `git diff --stat` under the options the script pins for determinism
    # (AC7 of SKL-411), so a hostile user config cannot change what the arbiter reads
    (out / "stat").write_bytes(git_bytes(
        repo, "-c", "core.quotePath=true", "-c", "core.abbrev=7",
        "-c", "diff.renameLimit=1000", "-c", "diff.suppressBlankEmpty=false",
        "-c", "diff.orderFile=/dev/null", "diff", "--stat", "--no-ext-diff", "--no-color",
        "--src-prefix=a/", "--dst-prefix=b/", "--no-textconv", "--find-renames",
        "--submodule=short", "--inter-hunk-context=0", "--diff-algorithm=myers",
        "--no-indent-heuristic", "--stat-width=80", f"{BASE_REF}...HEAD", env=g["env"]))


class Gate:
    """`gate[name]` is the stored bytes of `oracle`, `hostile`, `stat` or the `<phase>-<flow>`
    dossier. Each is built once per test run, on first use: a dossier on its own copy of the
    preflighted gate, the arbitrate dossiers on a copy of the gate the hunt `run` accepted."""

    def __init__(self, build_once):
        self.build_once = build_once
        self.read: dict[str, bytes] = {}

    def stage(self, name: str) -> Path:
        build = build_base if name == "base" else lambda work: self.write_dossier(name, work)
        return self.build_once(f"diff-cap-{name}", build)

    def write_dossier(self, name: str, work: Path) -> None:
        phase, flow = name.split("-")
        base = self.stage("base")
        before = self.stage("hunt-run") if phase == "arbitrate" else base
        g = copy_of(before / "g", work / "g", hostile_config(base))
        (work / "dossier").write_bytes(dossier_bytes(g, phase, flow))

    def __getitem__(self, name: str) -> bytes:
        if name not in self.read:
            if name in ("oracle", "hostile", "stat"):
                self.read[name] = (self.stage("base") / "out" / name).read_bytes()
            else:
                self.read[name] = (self.stage(name) / "dossier").read_bytes()
        return self.read[name]


@pytest.fixture(scope="module")
def gate(build_once) -> Gate:
    return Gate(build_once)


def split_sections(full: bytes) -> list[bytes]:
    sections: list[bytes] = []
    for line in lines_of(full):
        if line.startswith(b"diff --git "):
            sections.append(b"")
        sections[-1] += line
    return sections


def blueprint_of(dossier: bytes) -> bytes:
    start = dossier.index(b"===== BLUEPRINT")
    start = dossier.index(b"\n", start) + 1
    return dossier[start:dossier.index(b"\n===== DIFF (")]  # the blank line before it is not diffstat


def case(gate: Gate, token: str) -> tuple[bytes, bytes, re.Match | None]:
    """(git's section, the section the sweep dossier emitted, its marker or None) of the one file
    whose `diff --git` line holds `token`. The `dossier` flow's: every flow's sections are held to
    the same rules in the test of every section, and this one is the cheapest to write."""
    sections = split_sections(gate["oracle"])
    parsed = parse_diff_region(gate["sweep-dossier"])
    assert len(parsed) == len(sections)
    found = [(full, *emitted) for full, emitted in zip(sections, parsed)
             if token.encode() in lines_of(full)[0]]
    assert len(found) == 1, f"{token!r} names {len(found)} sections"
    return found[0]


# The sections over the cap: a token of the `diff --git` line -> the marker's path.
TRUNCATED = {
    "big.txt": "big.txt", "one-hunk.txt": "one-hunk.txt", "wide.txt": "wide.txt", "two.txt": "two.txt",
    "crlf-clip.txt": "crlf-clip.txt", "edge-hunks.txt": "edge-hunks.txt", "edge-clip.txt": "edge-clip.txt",
    "far-too-long.txt": FAR_TOO_LONG, "long-header.txt": LONG_HEADER, "d/blob.bin": LONG_BINARY,
    "f" * 25: LONG_MODE, "patch.txt": "patch.txt", "added.txt": "added.txt",
    # a renamed file names its destination and a deleted file its source
    "moved/new name.txt": "moved/new name.txt", "gone/deleted.txt": "gone/deleted.txt",
    "esc/my file.txt": ESCAPED["esc/my file.txt"], "esc/caf": ESCAPED["esc/café.txt"],
    "esc/we": ESCAPED['esc/we"ird\\name.txt'], "esc/tab": ESCAPED["esc/tab\there.txt"],
    "esc/quo": ESCAPED['esc/quo"te.txt'], "esc/back": ESCAPED["esc/back\\slash.txt"],
}


def test_the_fixture_holds_every_case(gate):
    """Guards the oracle's inputs: what git itself emits for the repository."""
    full, hostile = gate["oracle"], gate["hostile"]
    assert b"\x1b[" in hostile and b"Submodule sub" in hostile, "the hostile config did not apply"
    assert b"\x1b[" not in full and b"diff --git a/sub b/sub\n" in full
    assert b"\\ No newline at end of file\n" in full and b"\r\n" in full
    assert b"+fresh 0200\n+" + CR_LOOKALIKE + b"+more 0001\n" in case(gate, "added.txt")[1]
    assert b"@@ -4,3 +4,3 @@" in full  # one line of context each side, not three
    assert b'diff --git "a/esc/caf\\303\\251.txt"' in full, "fixture lost its quoting"
    assert b"rename from src/old name.txt\nrename to moved/new name.txt\n" in full
    assert b"similarity index 100%" in full
    assert b"deleted file mode" in full and b"+++ /dev/null" in full
    assert len(case(gate, "edge-exact.txt")[0]) == CAP
    assert b"Binary files" in case(gate, "below/blob.bin")[0]
    assert b"old mode 100644\nnew mode 100755\n" in case(gate, "below/run.sh")[0]
    over = [s for s in split_sections(full) if len(s) > CAP]
    assert len(over) == len(TRUNCATED) and all(len(case(gate, t)[0]) > CAP for t in TRUNCATED)
    assert len(split_sections(full)) > len(over) + 6


@pytest.mark.parametrize("phase,flow", DOSSIERS)
def test_every_section_is_git_s_own_or_its_prescribed_prefix_with_one_marker(gate, phase, flow):
    dossier = gate[f"{phase}-{flow}"]
    sections = split_sections(gate["oracle"])
    parsed = parse_diff_region(dossier)
    assert len(parsed) == len(sections), (len(parsed), len(sections))
    markers = 0
    for full, (text, marker) in zip(sections, parsed):
        if len(full) <= CAP:
            assert marker is None, f"an untruncated section carries a marker: {marker}"
            assert text == full, "a section at or below the cap is not byte-identical to git's output"
            continue
        markers += 1
        assert marker is not None, "an over-cap section carries no marker"
        assert text == expected_emission(full), "the truncated section is not what the story prescribes"
        assert len(text) <= CAP and (text == b"" or text.endswith(b"\n"))
        assert int(marker["shown"]) == len(text) and int(marker["total"]) == len(full)
    marker_lines = [line for line in lines_of(dossier) if line.startswith(b"<!-- TRUNCATED:")]
    # the look-alike marker inside patch.txt is a context line, so it starts with a space
    assert len(marker_lines) == markers == len(TRUNCATED), "not exactly one marker per section"
    assert blueprint_of(dossier) == gate["stat"], "the diffstat changed"
    text, marker = parsed[-1]
    assert dossier.endswith(text + (marker[0] if marker else b"")), "the diff is not the end of the dossier"


def test_the_marker_names_the_destination_path_re_escaped_only_when_it_must_be(gate):
    for token, path in TRUNCATED.items():
        full, text, marker = case(gate, token)
        assert marker is not None and marker["path"].decode() == path, token
    full, text, marker = case(gate, "big.txt")
    assert marker[0] == (
        f"<!-- TRUNCATED: big.txt ({len(text)}/{len(full)} bytes) - the full diff of this file "
        "is in your checkout (the CHECKOUT: line) -->\n"
    ).encode()


def test_an_over_cap_section_loses_whole_hunks_from_the_end(gate):
    full, text, _ = case(gate, "big.txt")
    header, hunks = header_and_hunks(full)
    kept = header_and_hunks(text)[1]
    assert len(hunks) > 20
    assert 1 < len(kept) < len(hunks) and text == header + b"".join(hunks[:len(kept)])
    assert len(text) + len(hunks[len(kept)]) > CAP, "a further whole hunk would still have fit"
    # a later hunk that does not fit is dropped whole, though several of its lines had room
    full, text, _ = case(gate, "two.txt")
    header, hunks = header_and_hunks(full)
    assert len(hunks) == 2 and CAP - len(header + hunks[0]) > 1000
    assert text == header + hunks[0], "the second hunk was clipped instead of dropped"
    # whole hunks filling exactly the cap are kept
    full, text, marker = case(gate, "edge-hunks.txt")
    header, hunks = header_and_hunks(full)
    assert len(hunks) == 3 and text == header + hunks[0] + hunks[1] and int(marker["shown"]) == CAP


def test_a_first_hunk_over_the_cap_is_clipped_at_a_line_boundary_keeping_the_header(gate):
    full, text, _ = case(gate, "one-hunk.txt")
    header, hunks = header_and_hunks(full)
    assert len(hunks) == 1
    assert text.startswith(header + hunks[0].split(b"\n", 1)[0] + b"\n"), "the header or hunk header was lost"
    clipped = text[len(header):]
    assert hunks[0].startswith(clipped) and 1 < len(lines_of(clipped)) < len(lines_of(hunks[0]))
    assert len(text) + len(lines_of(hunks[0])[len(lines_of(clipped))]) > CAP, "a further line would have fit"
    # a single line over the cap is never cut in the middle
    full, text, _ = case(gate, "wide.txt")
    header, hunks = header_and_hunks(full)
    assert text == header + hunks[0].split(b"\n", 1)[0] + b"\n before\n", "only the complete lines that fit are kept"
    # a line ending exactly at the cap is kept
    full, text, marker = case(gate, "edge-clip.txt")
    assert len(text) == CAP and int(marker["shown"]) == CAP
    # CR bytes and the no-newline annotation survive
    full, text, _ = case(gate, "crlf-clip.txt")
    assert b"-old 0299\r\n-old 0300\n\\ No newline at end of file\n+new 0001\n" in text


def test_header_lines_over_the_cap_are_cut_at_a_line_boundary(gate):
    # no complete line fits: zero bytes of the section are emitted
    full, text, marker = case(gate, "far-too-long.txt")
    assert len(lines_of(full)[0]) > CAP
    assert text == b"" and int(marker["shown"]) == 0 and int(marker["total"]) == len(full)
    full, text, _ = case(gate, "long-header.txt")
    header, _ = header_and_hunks(full)
    assert len(header) > CAP and 0 < len(text) < len(header) and header.startswith(text)
    assert b"@@" not in text, "a hunk survived a header that alone exceeds the cap"
    # sections without text hunks follow the same rule
    full, text, _ = case(gate, "d/blob.bin")
    assert b"Binary files" in full and b"@@" not in full
    assert 0 < len(text) < len(full) and b"Binary files" not in text
    full, text, _ = case(gate, "f" * 25)
    assert b"old mode 100644\nnew mode 100755\n" in full and b"@@" not in full
    assert text.endswith(b"old mode 100644\n") and b"new mode" not in text


def test_diff_look_alike_content_does_not_split_a_section(gate):
    full, text, marker = case(gate, "patch.txt")
    assert b" diff --git a/x b/x\n" in full
    assert b" diff --git a/x b/x\n" in text, "the look-alike context line was lost"
    assert b" <!-- TRUNCATED: fake (1/2 bytes) - nothing -->\n" in text


@pytest.mark.parametrize("flow", FLOWS)
def test_the_arbitrate_dossier_carries_neither_diff_nor_marker(gate, flow):
    seen = gate[f"arbitrate-{flow}"]
    assert b"===== DIFF" not in seen and b"<!-- TRUNCATED:" not in seen and b"diff --git" not in seen
    assert gate["stat"] in seen, "the arbitrate dossier lost the diffstat"


# --- a failing `git diff` still fails the dossier write --------------------------------------------

@pytest.fixture(scope="module")
def small(build_once):
    """`small(tmp_path, preflight)`: a test's own copy of a one-file gate, preflighted or not."""
    def build(work: Path) -> None:
        for name, preflight in (("seeded", False), ("preflighted", True)):
            (work / name).mkdir()
            seed(work / name, {"a.txt": b"a\n"}, {"a.txt": b"b\n"})
            make_gate(work / name, preflight=preflight)

    def copy(tmp_path: Path, preflight: bool = True) -> dict:
        prepared = build_once("diff-cap-small", build) / ("preflighted" if preflight else "seeded")
        return copy_of(prepared, tmp_path / "g")

    return copy


def fake_bin_env(g: dict, name: str, script: str) -> dict[str, str]:
    fakebin = g["tmp"] / "fakebin"
    fakebin.mkdir()
    (fakebin / name).write_text(script)
    (fakebin / name).chmod(0o755)
    return {**g["env"], "PATH": f"{fakebin}:{g['env']['PATH']}"}


def failing_unified_diff_env(g: dict) -> dict[str, str]:
    """A git that fails the capped diff call (and only it), after the checkout and diffstat succeed."""
    return fake_bin_env(g, "git", (
        "#!/usr/bin/env bash\n"
        'args=("$@")\n'
        'while [ "${#args[@]}" -ge 1 ]; do\n'
        '  case "${args[0]}" in\n'
        '    --git-dir=*|--attr-source=*) args=("${args[@]:1}") ;;\n'
        '    -c) [ "${#args[@]}" -ge 2 ] && args=("${args[@]:2}") || break ;;\n'
        '    *) break ;;\n'
        '  esac\n'
        'done\n'
        'if [ "${args[0]:-}" = diff ] && [ "${args[1]:-}" = --no-ext-diff ]; then echo "capped diff refused" >&2; exit 3; fi\n'
        f'exec "{shutil.which("git")}" "$@"\n'
    ))


@pytest.mark.parametrize("phase,flow", DOSSIERS)
def test_a_failing_diff_call_fails_the_dossier_write_and_leaves_nothing_behind(small, tmp_path, phase, flow):
    g = small(tmp_path)
    env = failing_unified_diff_env(g)
    if flow == "run":
        result = run_script("run", phase, *common(g, phase), "--agent-cmd", COPY_AGENT, env=env)
    else:
        result = run_script("dossier", phase, *common(g, phase), env=env)
    where = result.stdout + result.stderr
    assert result.returncode != 0, where
    assert f"could not write the {phase} dossier" in result.stderr, where
    assert not (g["scratch"] / "seen-dossier.md").exists(), f"the agent ran on a failed dossier: {where}"
    assert not list(g["scratch"].rglob(f"{phase}-dossier.md")), f"a partial dossier was left: {where}"
    registered = g["repo"] / ".git" / "worktrees"   # where git keeps every worktree but the main one
    assert not registered.exists() or not list(registered.iterdir()), f"a checkout was left registered: {where}"
    state = g["repo"] / ".git" / "adversarial-pipeline"
    left = [p.name for p in state.rglob("*") if p.name in (f"{phase}.launch", f"{phase}.binding")]
    assert left == [], f"the failed {phase} phase left {left}: {where}"


def test_the_preflight_fails_when_python3_cannot_run(small, tmp_path):
    g = small(tmp_path, preflight=False)
    result = run_script(*preflight_args(g), env=fake_bin_env(g, "python3", "#!/bin/sh\nexit 127\n"))
    assert result.returncode == 1, result.stdout + result.stderr
    assert "FAIL - python3 is not runnable" in result.stdout, result.stdout
