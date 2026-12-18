"""Tests for skills/story-to-done/scripts/render-brief.py and its brief templates (SKL-324).

The renderer's `main` is called in this process; one test runs the script as a program. What a
brief says is the templates' business and is not pinned here: these tests check what the renderer
does with them (which templates it assembles, the tokens and reference paths it resolves, the
citations that must resolve to their source lines, where it writes, and every refusal).
"""

import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = ROOT / "skills" / "story-to-done"
SCRIPT = SKILL_DIR / "scripts" / "render-brief.py"
ASSETS = SKILL_DIR / "assets"

SHA = "0123456789abcdef0123456789abcdef01234567"
LINKS = ["https://example.com/spike/report.md", "https://example.com/spike/notes?x=1&y=$W"]

# The AC5 list: the parser accepts exactly these options and nothing else.
ARGUMENTS = {"--role", "--story", "--path", "--scratch", "--worktree", "--round", "--environment", "--commit", "--link"}

CANARY = "CANARY-7f3a-brief-text"
OLD = b"existing brief, untouched\n"


def load_module(script: Path = SCRIPT) -> types.ModuleType:
    """The script as a module; its skill directory is the one the file sits in."""
    module = types.ModuleType("render_brief")
    module.__file__ = str(script)
    exec(compile(script.read_text(encoding="utf-8"), str(script), "exec"), module.__dict__)
    return module


MODULE = load_module()


def run(*args: str, module=MODULE) -> tuple[int, str, str]:
    """(exit code, stdout, stderr) of one call of the renderer's main."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = module.main(list(args))
    return code, out.getvalue(), err.getvalue()


def render(*args: str, module=MODULE) -> tuple[Path, str]:
    code, out, err = run(*args, module=module)
    assert (code, err) == (0, ""), err
    assert out.endswith("\n") and out.count("\n") == 1, out
    path = Path(out[:-1])
    assert path.is_absolute()
    return path, path.read_text(encoding="utf-8")


def worktree_of(scratch: str) -> str:
    """The engineer's worktree for a scratch directory: an existing realpath directory beside it."""
    return scratch + "-wt"


def new_scratch(base: Path, prefix: str = "scratch") -> str:
    """A realpath scratch directory with both kinds of role subdirectory, under a pattern-safe base."""
    scratch = os.path.realpath(tempfile.mkdtemp(prefix=prefix, dir=base))
    for sub in ("senior-engineer", "qa-agent-round-1", "qa-agent-round-2"):
        os.mkdir(os.path.join(scratch, sub))
    os.mkdir(worktree_of(scratch))
    return scratch


@pytest.fixture
def scratch(tmp_path_factory) -> str:
    return new_scratch(tmp_path_factory.getbasetemp())


def engineer_args(scratch: str, path: str = "deployed") -> list[str]:
    return ["--role", "engineer", "--story", "ABC-123", "--path", path, "--scratch", scratch,
            "--worktree", worktree_of(scratch)]


def qa_args(scratch: str, path: str = "deployed", *extra: str, round_: str = "1") -> list[str]:
    return ["--role", "qa", "--story", "ABC-123", "--path", path, "--scratch", scratch, "--round", round_, *extra]


def render_arguments(scratch: str) -> dict[str, list[str]]:
    return {
        "engineer-deployed": engineer_args(scratch, "deployed"),
        "engineer-no-deployment": engineer_args(scratch, "no-deployment"),
        "engineer-spike": engineer_args(scratch, "spike"),
        "qa-deployed": qa_args(scratch, "deployed", "--environment", "dev"),
        "qa-deployed-default": qa_args(scratch, "deployed", round_="2"),
        "qa-no-deployment": qa_args(scratch, "no-deployment", "--commit", SHA),
        "qa-spike": qa_args(scratch, "spike", "--link", LINKS[0], "--link", LINKS[1]),
    }


# The documented assembly: the role's base template, the shared rules, the role's permissions, the
# role's state move for the path, then the role's per-path fragment.
TEMPLATES = {
    "engineer-deployed": ["brief-engineer.md", "brief-rules.md", "brief-engineer-permissions.md",
                          "brief-engineer-state-move-deployed.md", "brief-engineer-deployed.md"],
    "engineer-no-deployment": ["brief-engineer.md", "brief-rules.md", "brief-engineer-permissions.md",
                               "brief-engineer-state-move-handoff.md", "brief-engineer-no-deployment.md"],
    "engineer-spike": ["brief-engineer.md", "brief-rules.md", "brief-engineer-permissions.md",
                       "brief-engineer-state-move-handoff.md", "brief-engineer-spike.md"],
    "qa-deployed": ["brief-qa.md", "brief-rules.md", "brief-qa-permissions.md", "brief-qa-state-move.md",
                    "brief-qa-deployed.md"],
    "qa-deployed-default": ["brief-qa.md", "brief-rules.md", "brief-qa-permissions.md", "brief-qa-state-move.md",
                            "brief-qa-deployed-default.md"],
    "qa-no-deployment": ["brief-qa.md", "brief-rules.md", "brief-qa-permissions.md", "brief-qa-state-move.md",
                         "brief-qa-no-deployment.md"],
    "qa-spike": ["brief-qa.md", "brief-rules.md", "brief-qa-permissions.md", "brief-qa-state-move.md",
                 "brief-qa-spike.md"],
}


@pytest.fixture(scope="module")
def renders(tmp_path_factory) -> dict[str, str]:
    """The seven role/path renders of the real templates, produced once for the read-only assertions."""
    base = new_scratch(tmp_path_factory.getbasetemp(), "renders")
    return {name: render(*args)[1] for name, args in render_arguments(base).items()}


def copy_skill(base: Path) -> Path:
    """A copy of the skill whose every template opens with a canary line naming the template."""
    copy = Path(os.path.realpath(tempfile.mkdtemp(prefix="skill", dir=base))) / "story-to-done"
    for sub in ("scripts", "assets", "references"):
        shutil.copytree(SKILL_DIR / sub, copy / sub, ignore=shutil.ignore_patterns("__pycache__"))
    for template in (copy / "assets").glob("*.md"):
        template.write_text(f"{CANARY} {template.name}\n" + template.read_text(encoding="utf-8"), encoding="utf-8")
    return copy


@pytest.fixture(scope="module")
def canary(tmp_path_factory):
    """The renderer of a canary copy of the skill. Shared, so no test changes the copy."""
    return load_module(copy_skill(tmp_path_factory.getbasetemp()) / "scripts" / "render-brief.py")


@pytest.fixture
def skill_copy(tmp_path_factory) -> Path:
    """A canary copy of the skill that the test may change."""
    return copy_skill(tmp_path_factory.getbasetemp())


# AC1 Render


def test_each_render_writes_only_its_derived_file(scratch):
    listing = {sub: lambda sub=sub: sorted(os.listdir(os.path.join(scratch, sub)))
               for sub in ("senior-engineer", "qa-agent-round-1", "qa-agent-round-2")}
    out, text = render(*qa_args(scratch, "deployed", "--environment", "dev", round_="2"))
    assert str(out) == f"{scratch}/qa-agent-round-2/qa-agent-round-2-brief.md"
    assert listing["qa-agent-round-2"]() == ["qa-agent-round-2-brief.md"]
    assert listing["qa-agent-round-1"]() == [] and listing["senior-engineer"]() == []
    # Each token is filled: the story, the round and the scratch path with it.
    assert "ABC-123" in text and "QA round 2" in text
    assert f"{scratch}/qa-agent-round-2/" in text

    out, text = render(*engineer_args(scratch, "spike"))
    assert str(out) == f"{scratch}/senior-engineer/senior-engineer-brief.md"
    assert listing["senior-engineer"]() == ["senior-engineer-brief.md"]
    assert listing["qa-agent-round-1"]() == []
    assert "ABC-123" in text and "\npath: spike\n" in text
    assert f"\nworktree: {worktree_of(scratch)}\n" in text
    assert f"{scratch}/senior-engineer/" in text


def test_render_is_byte_identical_replaces_an_existing_file_and_sets_its_mode(scratch):
    umask = os.umask(0)
    os.umask(umask)
    out, first = render(*engineer_args(scratch))
    assert os.stat(out).st_mode & 0o7777 == 0o666 & ~umask, "a new brief gets the mode a plain create gives"
    out.write_text("stale brief\n", encoding="utf-8")
    os.chmod(out, 0o640)
    again, second = render(*engineer_args(scratch))
    assert again == out and second == first
    assert os.stat(out).st_mode & 0o7777 == 0o640, "a replaced brief keeps its mode"
    assert sorted(os.listdir(out.parent)) == ["senior-engineer-brief.md"], "the temp file must not survive"


def test_the_script_runs_as_a_program_and_ignores_the_environment(scratch, tmp_path_factory):
    args = render_arguments(scratch)["qa-deployed"]
    env = {"PATH": os.environ.get("PATH", ""), "LANG": "C", "LC_ALL": "C", "TMPDIR": "/nonexistent",
           "PYTHONIOENCODING": "latin-1", "HOME": "/nonexistent"}
    result = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, stdin=subprocess.DEVNULL,
                            env=env, timeout=60)
    target = f"{scratch}/qa-agent-round-1/qa-agent-round-1-brief.md"
    assert (result.returncode, result.stdout, result.stderr) == (0, (target + "\n").encode(), b"")
    other = new_scratch(tmp_path_factory.getbasetemp(), "inprocess")
    _, in_process = render(*render_arguments(other)["qa-deployed"])
    assert Path(target).read_text(encoding="utf-8") == in_process.replace(other, scratch), (
        "the program renders what main renders")
    refused = subprocess.run([sys.executable, str(SCRIPT), *args, "--model", "x"], capture_output=True,
                             stdin=subprocess.DEVNULL, env=env, timeout=60)
    assert (refused.returncode, refused.stdout) == (2, b"")
    assert refused.stderr.count(b"\n") == 1


# AC2 Content


@pytest.mark.parametrize("name", sorted(TEMPLATES))
def test_each_role_and_path_assembles_its_templates_in_order(name, canary, tmp_path_factory):
    """Every template of the canary copy opens with a line naming it, so the render lists what was
    assembled. The same line proves the failure tests would see template text if it leaked."""
    base = new_scratch(tmp_path_factory.getbasetemp(), "canary")
    code, out, err = run(*render_arguments(base)[name], module=canary)
    assert (code, err) == (0, ""), err
    assert CANARY not in out
    text = Path(out[:-1]).read_text(encoding="utf-8")
    assert re.findall(re.escape(CANARY) + r" (\S+)\n", text) == TEMPLATES[name]


@pytest.mark.parametrize("name", sorted(TEMPLATES))
def test_a_render_copies_everything_that_is_not_a_token_or_a_reference(name, renders):
    """Only `{{token}}` and a backticked references/ mention are template syntax: every other line
    of the assembled templates, placeholders such as `<n>` or `$W` included, is copied as written."""
    text = renders[name]
    assert "{{" not in text and "}}" not in text
    rendered = set(text.splitlines())
    copied = 0
    for template in TEMPLATES[name]:
        for line in (ASSETS / template).read_text(encoding="utf-8").splitlines():
            if "{{" in line or "`references/" in line:
                continue
            assert line in rendered, (template, line)
            copied += 1
    assert copied > 10, "the templates hold lines this check reads"


def test_a_qa_brief_names_its_target(renders):
    assert "`dev`" in renders["qa-deployed"]
    assert "`dev`" not in renders["qa-deployed-default"]
    assert f"`{SHA}`" in renders["qa-no-deployment"]
    assert renders["qa-spike"].endswith("\n\n" + LINKS[0] + "\n" + LINKS[1] + "\n"), "one link per line"


def test_any_whitespace_free_https_url_with_a_host_renders_and_is_not_expanded_again(scratch):
    for link in ("https://[::1]/report", "https://user@example.com/x", "https://example.com",
                 "https://example.com:8443/a?b=c#d", "https://example.com/{{story}}/{{round}}"):
        _, text = render(*qa_args(scratch, "spike", "--link", link))
        assert text.endswith("\n\n" + link + "\n"), link


# A cited quotation span: only the quoted sentence and its citation are exempt from reference resolution.
QUOTATION = re.compile(r'"[^"]*" at `[^`]+\.md:\d+`')
PAIR = re.compile(r'"([^"]+)" at `([^`]+\.md):(\d+)`')


def test_reference_mentions_are_absolute_and_exist(renders):
    """Navigational mentions are absolutized; a cited quotation span keeps its source's literal mention.

    Only each line's cited span is masked, so a quote that opens and closes on different lines cannot
    hide a navigational mention from this assertion.
    """
    skill_dir = str(SKILL_DIR.resolve())
    for name, text in renders.items():
        navigational = "\n".join(QUOTATION.sub("", line) for line in text.splitlines())
        mentions = re.findall(r"`([^`\s]*references/[a-z0-9-]+\.md)`", navigational)
        assert mentions, name
        for mention in mentions:
            assert mention.startswith(skill_dir + "/references/"), (name, mention)
            assert Path(mention).is_file(), mention
        assert "`references/" not in navigational, name


def test_every_rendered_citation_names_the_line_that_carries_its_quote(renders):
    """SKL-410: each brief quotes the permissions its skill grants with `path:line`, and every
    citation resolves against the line it names, so a moved or reworded source line fails here."""
    sources: dict[str, list[str]] = {}
    for name, text in renders.items():
        pairs = PAIR.findall(text)
        assert pairs, name
        for quote, path, number in pairs:
            if path not in sources:
                sources[path] = (ROOT / path).read_text(encoding="utf-8").splitlines()
            assert quote in sources[path][int(number) - 1], f"{name}: {path}:{number} does not state {quote!r}"


def test_a_stray_quote_cannot_suppress_a_navigational_reference(skill_copy, scratch):
    """An unrelated literal quote in one template must not stop a reference resolving."""
    rules = skill_copy / "assets" / "brief-rules.md"
    rules.write_text('" an unrelated literal quote\n' + rules.read_text(encoding="utf-8"), encoding="utf-8")
    _, text = render(*engineer_args(scratch), module=load_module(skill_copy / "scripts" / "render-brief.py"))
    assert "`references/" not in "\n".join(QUOTATION.sub("", line) for line in text.splitlines())
    assert str(skill_copy.resolve()) + "/references/code-review.md" in text


MIXED_CITATION = '"Tick the boxes you verified." at `skills/qa-verification/SKILL.md:170`'
SECOND_CITATION = '"First confirm the only unticked boxes." at `skills/engineering-workflow/references/linear.md:49`'


def mixed_line(position: str, reference: str) -> str:
    link = f"`references/{reference}`"
    return {
        "before": f"- Review {link} then {MIXED_CITATION}.",
        "between": f"- Review {MIXED_CITATION} then {link} then {SECOND_CITATION}.",
        "after": f"- Review {MIXED_CITATION} then {link}.",
    }[position]


def append_mixed_line(skill_copy: Path, position: str, reference: str) -> types.ModuleType:
    template = skill_copy / "assets" / "brief-engineer.md"
    template.write_text(
        template.read_text(encoding="utf-8") + mixed_line(position, reference) + "\n", encoding="utf-8"
    )
    return load_module(skill_copy / "scripts" / "render-brief.py")


@pytest.mark.parametrize("position", ["before", "between", "after"])
def test_a_navigation_beside_a_cited_quotation_resolves_and_a_missing_one_fails(position, skill_copy, scratch):
    """Only the cited span is exempt: a reference before, between or after a citation becomes
    absolute, and a missing one there is still refused with nothing written."""
    module = append_mixed_line(skill_copy, position, "code-review.md")
    _, text = render(*engineer_args(scratch), module=module)
    expected = mixed_line(position, "code-review.md").replace(
        "`references/code-review.md`", f"`{skill_copy.resolve()}/references/code-review.md`"
    )
    assert expected + "\n" in text

    brief = Path(scratch, "senior-engineer", "senior-engineer-brief.md")
    brief.unlink()
    module = append_mixed_line(skill_copy, position, "no-such-file.md")
    code, out, err = run(*engineer_args(scratch), module=module)
    assert (code, out) == (1, "")
    assert err.endswith("\n") and err.count("\n") == 1, err
    assert "no-such-file.md" in err
    assert not brief.exists()


# AC5 No other content


def test_parser_argument_set_is_the_ac1_list():
    parser = MODULE.build_parser()
    options = {s for action in parser._actions for s in action.option_strings}
    assert options == ARGUMENTS
    assert all(action.option_strings for action in parser._actions), "no positional (free text) argument"


def test_script_reads_no_environment_stdin_subprocess_or_network():
    source = SCRIPT.read_text(encoding="utf-8")
    for forbidden in ["os.environ", "getenv", "sys.stdin", "input(", "subprocess", "os.system", "os.popen",
                      "socket", "urllib", "http.client", "yaml", "profile.yaml"]:
        assert forbidden not in source, forbidden
    imports = set(re.findall(r"^(?:from|import) ([a-z_.]+)", source, re.M))
    assert imports <= set(sys.stdlib_module_names) | {"__future__"}, imports


# AC4 Fail closed


def snapshot(root: str) -> dict:
    state = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            full = os.path.join(dirpath, name)
            st = os.lstat(full)
            body = open(full, "rb").read() if os.path.isfile(full) and not os.path.islink(full) else None
            state[full] = (st.st_mode, st.st_mtime_ns, body)
    return state


def seeded_scratch(base: Path) -> str:
    scratch = os.path.realpath(tempfile.mkdtemp(prefix="scratch", dir=base))
    for sub, name in (("senior-engineer", "senior-engineer-brief.md"), ("qa-agent-round-1", "qa-agent-round-1-brief.md")):
        os.mkdir(os.path.join(scratch, sub))
        with open(os.path.join(scratch, sub, name), "wb") as fh:
            fh.write(OLD)
    os.mkdir(worktree_of(scratch))
    return scratch


def ok_engineer(scratch: str) -> list[str]:
    return engineer_args(scratch)


def ok_qa(scratch: str, path: str = "deployed") -> list[str]:
    return qa_args(scratch, path)


def with_scratch(args: list[str], value: str) -> list[str]:
    args = list(args)
    args[args.index("--scratch") + 1] = value
    return args


def with_worktree(args: list[str], value: str) -> list[str]:
    args = list(args)
    args[args.index("--worktree") + 1] = value
    return args


FAILURES = {
    "unknown role": lambda s: ["--role", "boss", "--story", "ABC-123", "--path", "deployed", "--scratch", s],
    "unknown path": lambda s: ["--role", "engineer", "--story", "ABC-123", "--path", "staged", "--scratch", s],
    "unknown argument": lambda s: ok_engineer(s) + ["--model", "x"],
    "abbreviated argument": lambda s: ["--ro", "engineer", "--story", "ABC-123", "--path", "deployed", "--scratch", s],
    "help argument": lambda s: ok_engineer(s) + ["--help"],
    "free text": lambda s: ok_engineer(s) + ["do the work"],
    "repeated argument": lambda s: ok_engineer(s) + ["--story", "ABC-124"],
    "story pattern": lambda s: ["--role", "engineer", "--story", "abc-1", "--path", "deployed", "--scratch", s],
    "story with newline": lambda s: ["--role", "engineer", "--story", "ABC-1\nX", "--path", "deployed", "--scratch", s],
    "round pattern": lambda s: ["--role", "qa", "--story", "ABC-1", "--path", "deployed", "--scratch", s, "--round", "0"],
    "environment pattern": lambda s: ok_qa(s) + ["--environment", "Dev"],
    "environment too long": lambda s: ok_qa(s) + ["--environment", "a" * 64],
    "commit pattern": lambda s: ok_qa(s, "no-deployment") + ["--commit", SHA[:39]],
    "commit uppercase": lambda s: ok_qa(s, "no-deployment") + ["--commit", SHA.upper()],
    "link not https": lambda s: ok_qa(s, "spike") + ["--link", "http://example.com/x"],
    "link with whitespace": lambda s: ok_qa(s, "spike") + ["--link", "https://example.com/a b"],
    "link empty host": lambda s: ok_qa(s, "spike") + ["--link", "https://"],
    "link without host": lambda s: ok_qa(s, "spike") + ["--link", "https://#"],
    "link with userinfo and no host": lambda s: ok_qa(s, "spike") + ["--link", "https://user@/x"],
    "link with port and no host": lambda s: ok_qa(s, "spike") + ["--link", "https://:443/x"],
    "link with empty brackets": lambda s: ok_qa(s, "spike") + ["--link", "https://[]/x"],
    "missing role": lambda s: ["--story", "ABC-123", "--path", "deployed", "--scratch", s],
    "missing story": lambda s: ["--role", "engineer", "--path", "deployed", "--scratch", s],
    "missing path": lambda s: ["--role", "engineer", "--story", "ABC-123", "--scratch", s],
    "missing scratch": lambda s: ["--role", "engineer", "--story", "ABC-123", "--path", "deployed"],
    "qa without round": lambda s: ["--role", "qa", "--story", "ABC-123", "--path", "deployed", "--scratch", s],
    "no-deployment without commit": lambda s: ok_qa(s, "no-deployment"),
    "spike without link": lambda s: ok_qa(s, "spike"),
    "engineer with round": lambda s: ok_engineer(s) + ["--round", "1"],
    "engineer with environment": lambda s: ok_engineer(s) + ["--environment", "dev"],
    "engineer with commit": lambda s: ok_engineer(s) + ["--commit", SHA],
    "engineer with link": lambda s: ok_engineer(s) + ["--link", LINKS[0]],
    "deployed with commit": lambda s: ok_qa(s) + ["--commit", SHA],
    "deployed with link": lambda s: ok_qa(s) + ["--link", LINKS[0]],
    "spike with commit": lambda s: ok_qa(s, "spike") + ["--link", LINKS[0], "--commit", SHA],
    "spike with environment": lambda s: ok_qa(s, "spike") + ["--link", LINKS[0], "--environment", "dev"],
    "no-deployment with link": lambda s: ok_qa(s, "no-deployment") + ["--commit", SHA, "--link", LINKS[0]],
    "no-deployment with environment": lambda s: ok_qa(s, "no-deployment") + ["--commit", SHA, "--environment", "dev"],
    "engineer without worktree": lambda s: ok_engineer(s)[:-2],
    "qa with worktree": lambda s: ok_qa(s) + ["--worktree", worktree_of(s)],
    "relative worktree": lambda s: with_worktree(ok_engineer(s), os.path.relpath(worktree_of(s))),
    "worktree pattern": lambda s: with_worktree(ok_engineer(s), worktree_of(s) + "/sp ace"),
    "worktree dot component": lambda s: with_worktree(ok_engineer(s), worktree_of(s) + "/."),
    "worktree trailing slash": lambda s: with_worktree(ok_engineer(s), worktree_of(s) + "/"),
    "worktree symlink": lambda s: with_worktree(ok_engineer(s), worktree_of(s) + "-link"),
    "missing worktree directory": lambda s: with_worktree(ok_engineer(s), worktree_of(s) + "-absent"),
    "worktree is a file": lambda s: with_worktree(ok_engineer(s), worktree_of(s) + "-file"),
    "relative scratch": lambda s: with_scratch(ok_engineer(s), os.path.relpath(s)),
    "scratch pattern": lambda s: with_scratch(ok_engineer(s), s + "/sp ace"),
    "scratch dot component": lambda s: with_scratch(ok_engineer(s), s + "/."),
    "scratch dot-dot component": lambda s: with_scratch(ok_engineer(s), s + "/../" + os.path.basename(s)),
    "scratch trailing slash": lambda s: with_scratch(ok_engineer(s), s + "/"),
    "scratch symlink": lambda s: with_scratch(ok_engineer(s), s + "-link"),
    "role subdirectory symlink": lambda s: with_scratch(ok_engineer(s), s + "-linkedrole"),
    "missing role subdirectory": lambda s: ok_qa(s)[:-1] + ["2"],
    "role subdirectory is a file": lambda s: with_scratch(ok_engineer(s), s + "-filerole"),
    "missing template": lambda s: ok_engineer(s),
    "output path is a directory": lambda s: ok_engineer(s),
    "write failure": lambda s: ok_engineer(s),
}
# Exit 1 is a filesystem, template or write failure; every other refusal is an argument one, exit 2.
EXIT_1 = {"missing worktree directory", "worktree is a file", "role subdirectory symlink", "missing role subdirectory", "role subdirectory is a file",
          "missing template", "output path is a directory", "write failure"}


@pytest.mark.parametrize("case", sorted(FAILURES))
def test_each_failure_exits_with_one_line_and_touches_nothing(case, canary, request, tmp_path_factory):
    base = Path(os.path.realpath(tempfile.mkdtemp(prefix="fail", dir=tmp_path_factory.getbasetemp())))
    scratch = seeded_scratch(base)
    module = canary
    if case == "scratch symlink":
        os.symlink(scratch, scratch + "-link")
    elif case == "worktree symlink":
        os.symlink(worktree_of(scratch), worktree_of(scratch) + "-link")
    elif case == "worktree is a file":
        Path(worktree_of(scratch) + "-file").write_bytes(OLD)
    elif case == "role subdirectory symlink":
        os.mkdir(scratch + "-linkedrole")
        os.symlink(os.path.join(scratch, "senior-engineer"), scratch + "-linkedrole/senior-engineer")
    elif case == "role subdirectory is a file":
        os.mkdir(scratch + "-filerole")
        Path(scratch + "-filerole/senior-engineer").write_bytes(OLD)
    elif case == "missing template":
        skill_copy = request.getfixturevalue("skill_copy")
        (skill_copy / "assets" / "brief-rules.md").unlink()
        module = load_module(skill_copy / "scripts" / "render-brief.py")
    elif case == "output path is a directory":
        target = Path(scratch, "senior-engineer", "senior-engineer-brief.md")
        target.unlink()
        target.mkdir()
    before = snapshot(str(base))
    role_dir = os.path.join(scratch, "senior-engineer")
    if case == "write failure":
        # A read-only role subdirectory: the temp file cannot be created (chmod leaves the mtime alone).
        os.chmod(role_dir, 0o555)
        if os.access(role_dir, os.W_OK):
            os.chmod(role_dir, 0o755)
            pytest.skip("running as a user that ignores directory permissions")
    try:
        code, out, err = run(*FAILURES[case](scratch), module=module)
    finally:
        os.chmod(role_dir, 0o755)
    assert code == (1 if case in EXIT_1 else 2), err
    assert out == ""
    assert err.endswith("\n") and err.count("\n") == 1, err
    assert "Traceback" not in err
    assert CANARY not in err
    assert snapshot(str(base)) == before


@pytest.mark.parametrize("step", ["write", "fsync", "replace"])
def test_a_failure_after_the_temp_file_exists_leaves_the_old_brief_and_no_temp(step, tmp_path_factory, monkeypatch):
    """The brief is written to a temp file and renamed: a failure at any later step removes the temp file and
    leaves the existing brief byte-identical, so an in-place overwrite or a missing cleanup fails this test."""
    base = Path(os.path.realpath(tempfile.mkdtemp(prefix="atomic", dir=tmp_path_factory.getbasetemp())))
    scratch = seeded_scratch(base)
    before = snapshot(str(base))
    module = load_module()

    def boom(*args, **kwargs):
        raise OSError("injected")

    if step == "write":
        real_fdopen = os.fdopen

        def fdopen(fd, *args, **kwargs):
            handle = real_fdopen(fd, *args, **kwargs)
            handle.write = boom
            return handle

        monkeypatch.setattr(module.os, "fdopen", fdopen)
    else:
        monkeypatch.setattr(module.os, step, boom)
    code, out, err = run(*ok_engineer(scratch), module=module)
    monkeypatch.undo()
    assert (code, out) == (1, "")
    assert err.endswith("\n") and err.count("\n") == 1, err

    # Creating and removing the temp file moves the role directory's own mtime; every entry and byte is unchanged.
    def entries(state: dict) -> dict:
        return {path: value if value[2] is not None else value[0] for path, value in state.items()}

    assert entries(snapshot(str(base))) == entries(before)
