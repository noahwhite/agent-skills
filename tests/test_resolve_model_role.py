"""The model-role resolver (shared/resolve-model-role.py) and the generator that vendors it.

Most cases call the resolver's `main` in this process, with the environment replaced by a clean
one (HOME and AGENT_SKILLS_PROFILE pointed at fixtures under tmp_path, no provider credential) and
the working directory moved, so neither this repository's profile nor the user's is ever read.
The cases that need a real process (the command line itself, a FIFO that could block, the audit
of what the resolver launches) run it as a subprocess.
"""

import json
import os
import shutil
import subprocess
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parent.parent
RESOLVER = ROOT / "shared" / "resolve-model-role.py"
GENERATOR = ROOT / "scripts" / "vendor_shared.py"

PROFILE = """\
version: 1
review:
  reviewer:
    name: Reviewer
    runtime: codex
    model: gpt-test
  adjudicator:
    name: Adjudicator
    runtime: opencode
    model: provider/adjudicator-model
  pre_pr:
    arbiter:
      name: Arbiter
      runtime: claude-code
      model: sonnet
    hunter:
      name: Hunter
      runtime: codex
      model: gpt-test
      command: this text is ignored on a codex runtime
refinement:
  reviewers:
    - name: First
      runtime: command
      model: first/model
      command: first-cli --model first/model --file "{prompt_file}"
    - name: Second
      runtime: command
      command: second-cli --model second/model --file "{prompt_file}" > "{output_file}"
    - name: Third
      command: third-cli --file "{prompt_file}"
"""
SECOND = 'second-cli --model second/model --file "{prompt_file}" > "{output_file}"'


def load_script(path: Path) -> types.ModuleType:
    """The script at `path` as a module, without running its command-line entry point."""
    module = types.ModuleType(path.stem.replace("-", "_"))
    module.__file__ = str(path)
    exec(compile(path.read_text(), str(path), "exec"), module.__dict__)
    return module


MODULE = load_script(RESOLVER)


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def base_env(home: Path) -> dict[str, str]:
    """A clean environment: no provider credential, no profile override, HOME at a fixture."""
    return {"PATH": os.environ["PATH"], "HOME": str(home), "LC_ALL": "C"}


@pytest.fixture
def home(tmp_path: Path) -> Path:
    h = tmp_path / "home"
    h.mkdir()
    return h


@pytest.fixture
def home_profile(home: Path) -> Path:
    return write(home / ".config" / "agent-skills" / "profile.yaml", PROFILE)


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    """A working directory that is not inside any git work tree."""
    d = tmp_path / "outside"
    d.mkdir()
    return d


@pytest.fixture
def resolve(capsys):
    """Run the resolver's main in this process, from `cwd` and with exactly `env`."""

    def call(*args: str, cwd, env: dict[str, str], module=MODULE, remove_cwd: bool = False):
        before = os.getcwd()
        capsys.readouterr()
        try:
            os.chdir(cwd)
            if remove_cwd:
                os.rmdir(cwd)
            with mock.patch.dict(os.environ, env, clear=True):
                code = module.main(list(args))
        finally:
            os.chdir(before)
        captured = capsys.readouterr()
        return SimpleNamespace(returncode=code, stdout=captured.out, stderr=captured.err)

    return call


def process(script: Path, *args: str, cwd, env: dict[str, str], prefix=(), timeout: int = 60):
    return subprocess.run(
        [sys.executable, *map(str, prefix), str(script), *args],
        cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout,
    )


def lines(role: str, runtime: str, model: str, source: Path, command: str | None = None) -> str:
    out = f"role: {role}\nruntime: {runtime}\nmodel: {model}\nsource: {source}\n"
    if command is not None:
        out += f"command: {command}\n"
    return out


def reviewer(source: Path) -> str:
    return lines("review.reviewer", "codex", "gpt-test", source)


def assert_fails(res, *fragments: str) -> str:
    assert res.returncode == 16, res.stderr
    assert res.stdout == ""
    err = res.stderr.splitlines()
    assert len(err) == 1, res.stderr
    for fragment in fragments:
        assert fragment in err[0], err[0]
    return err[0]


# --- Discovery -----------------------------------------------------------------------------


def test_the_first_existing_location_wins_env_then_repository_then_home(tmp_path, home, home_profile, outside, resolve):
    repo = git_repo(tmp_path / "repo")
    env_profile = write(tmp_path / "env.yaml", PROFILE)
    repo_profile = write(repo / ".agent-skills" / "profile.yaml", PROFILE)
    sub = repo / "a" / "b"
    sub.mkdir(parents=True)
    absent = {"AGENT_SKILLS_PROFILE": str(tmp_path / "absent.yaml")}
    for cwd, extra, args, source in (
        (repo, {"AGENT_SKILLS_PROFILE": str(env_profile)}, (), env_profile),
        (repo, {}, (), repo_profile),
        (sub, absent, (), repo_profile),
        (outside, {}, ("--repo", str(repo)), repo_profile),
        (outside, {}, (), home_profile),
        (outside, absent, (), home_profile),
    ):
        res = resolve("--role", "review.reviewer", *args, cwd=cwd, env=base_env(home) | extra)
        assert (res.returncode, res.stdout, res.stderr) == (0, reviewer(source), ""), (cwd, extra, args)


def test_the_command_line_resolves_from_a_copy_and_never_reads_beside_itself(tmp_path, home, home_profile, outside):
    """The one run of the script as a program: exit code, stdout, and the installation
    directory's own profile left unread."""
    install = tmp_path / "install"
    copy = install / "scripts" / "resolve-model-role.py"
    copy.parent.mkdir(parents=True)
    shutil.copyfile(RESOLVER, copy)
    write(install / ".agent-skills" / "profile.yaml", PROFILE.replace("gpt-test", "from-install"))
    write(install / "scripts" / ".agent-skills" / "profile.yaml", PROFILE.replace("gpt-test", "from-install"))
    res = process(copy, "--role", "review.reviewer", cwd=outside, env=base_env(home))
    assert (res.returncode, res.stdout, res.stderr) == (0, reviewer(home_profile), "")
    bad = process(copy, "--role", "review.missing", cwd=outside, env=base_env(home))
    assert_fails(bad, "review.missing", str(home_profile))
    usage = process(copy, cwd=outside, env=base_env(home))
    assert (usage.returncode, usage.stdout) == (2, "")


def test_a_repo_option_that_is_not_a_directory_fails_without_falling_through(tmp_path, home, home_profile, outside, resolve):
    line = assert_fails(
        resolve("--role", "review.reviewer", "--repo", str(tmp_path / "typo"), cwd=outside, env=base_env(home)),
        "review.reviewer", str(tmp_path / "typo"), "not a directory",
    )
    assert str(home_profile) not in line


@pytest.mark.parametrize(
    "inherited",
    [
        lambda repo, sub: {"GIT_DIR": str(repo / ".git"), "GIT_WORK_TREE": str(sub)},
        lambda repo, sub: {"GIT_CEILING_DIRECTORIES": str(repo)},
        lambda repo, sub: {"GIT_DIR": ".git"},
    ],
    ids=["git-dir-and-work-tree", "ceiling", "relative-git-dir-as-in-a-hook"],
)
def test_inherited_git_variables_do_not_move_the_repository_root(tmp_path, home, inherited, resolve):
    repo = git_repo(tmp_path / "repo")
    repo_profile = write(repo / ".agent-skills" / "profile.yaml", PROFILE)
    sub = repo / "a"
    write(sub / ".agent-skills" / "profile.yaml", PROFILE.replace("gpt-test", "from-subdirectory"))
    write(home / ".config" / "agent-skills" / "profile.yaml", PROFILE.replace("gpt-test", "from-home"))
    res = resolve("--role", "review.reviewer", cwd=sub, env=base_env(home) | inherited(repo, sub))
    assert (res.returncode, res.stdout) == (0, reviewer(repo_profile)), res.stderr


def test_an_unsearchable_repository_profile_directory_fails_without_falling_through(tmp_path, home, resolve):
    repo = git_repo(tmp_path / "repo")
    write(repo / ".agent-skills" / "profile.yaml", PROFILE)
    home_profile = write(home / ".config" / "agent-skills" / "profile.yaml", PROFILE.replace("gpt-test", "from-home"))
    (repo / ".agent-skills").chmod(0)
    try:
        if os.access(repo / ".agent-skills", os.X_OK):
            pytest.skip("running as a user that ignores directory permissions")
        line = assert_fails(
            resolve("--role", "review.reviewer", cwd=repo, env=base_env(home)),
            "review.reviewer", str(repo / ".agent-skills" / "profile.yaml"), "cannot check",
        )
        assert str(home_profile) not in line
    finally:
        (repo / ".agent-skills").chmod(0o755)


def test_a_repository_root_that_is_not_utf8_or_ends_in_a_space_resolves(tmp_path, home, resolve):
    write(home / ".config" / "agent-skills" / "profile.yaml", PROFILE.replace("gpt-test", "from-home"))
    raw = os.fsencode(tmp_path) + b"/repo-\xff"
    os.mkdir(raw)
    odd = git_repo(Path(os.fsdecode(raw)))
    write(odd / ".agent-skills" / "profile.yaml", PROFILE)
    res = resolve("--role", "review.reviewer", cwd=odd, env=base_env(home))
    assert res.returncode == 0, res.stderr
    assert "model: gpt-test\n" in res.stdout
    assert "source: " + str(tmp_path) + "/repo-\\udcff/.agent-skills/profile.yaml\n" in res.stdout

    spaced = git_repo(tmp_path / "repo ")
    spaced_profile = write(spaced / ".agent-skills" / "profile.yaml", PROFILE)
    res = resolve("--role", "review.reviewer", cwd=spaced, env=base_env(home))
    assert (res.returncode, res.stdout) == (0, reviewer(spaced_profile)), res.stderr


def test_a_working_directory_profile_is_read_only_at_the_root_of_the_repository_under_review(
    tmp_path, home, home_profile, outside, resolve,
):
    cwd = git_repo(tmp_path / "cwd-repo")
    write(cwd / ".agent-skills" / "profile.yaml", PROFILE.replace("gpt-test", "from-cwd"))
    other = git_repo(tmp_path / "other")
    res = resolve("--role", "review.reviewer", "--repo", str(other), cwd=cwd, env=base_env(home))
    assert (res.returncode, res.stdout) == (0, reviewer(home_profile)), res.stderr

    write(outside / ".agent-skills" / "profile.yaml", PROFILE.replace("gpt-test", "from-cwd"))
    res = resolve("--role", "review.reviewer", cwd=outside, env=base_env(home))
    assert (res.returncode, res.stdout) == (0, reviewer(home_profile)), res.stderr


# --- Output --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("args", "role", "runtime", "model", "command"),
    [
        (["review.pre_pr.arbiter"], "review.pre_pr.arbiter", "claude-code", "sonnet", None),
        (["review.pre_pr.hunter"], "review.pre_pr.hunter", "codex", "gpt-test", None),
        (["refinement.reviewers[0]"], "refinement.reviewers[0]", "command", "first/model",
         'first-cli --model first/model --file "{prompt_file}"'),
        (["refinement.reviewers[0]", "--require-model"], "refinement.reviewers[0]", "command", "first/model",
         'first-cli --model first/model --file "{prompt_file}"'),
        (["profile.refinement.reviewers[1]"], "refinement.reviewers[1]", "command", "unresolved", SECOND),
        (["refinement.reviewers[2]"], "refinement.reviewers[2]", "command", "unresolved",
         'third-cli --file "{prompt_file}"'),
        (["profile.review.adjudicator"], "review.adjudicator", "opencode", "provider/adjudicator-model", None),
        (["review.reviewer", "--dry-run"], "review.reviewer", "codex", "gpt-test", None),
    ],
    ids=["no-command", "command-ignored-on-a-model-runtime", "command-with-model", "require-model-kept",
         "command-without-model", "command-without-runtime", "profile-prefix", "dry-run"],
)
def test_an_entry_resolves_to_its_fields(home, home_profile, outside, resolve, args, role, runtime, model, command):
    res = resolve("--role", *args, cwd=outside, env=base_env(home))
    assert (res.returncode, res.stderr) == (0, "")
    assert res.stdout == lines(role, runtime, model, home_profile, command)


def test_require_model_fails_a_command_entry_without_a_model(home, home_profile, outside, resolve):
    res = resolve("--role", "refinement.reviewers[1]", "--require-model", cwd=outside, env=base_env(home))
    assert_fails(res, "no model", "refinement.reviewers[1]")


def test_a_null_runtime_with_a_command_resolves_as_a_command_entry(home, outside, resolve):
    profile = write(home / ".config" / "agent-skills" / "profile.yaml", "r:\n  name: R\n  runtime: null\n  command: cli go\n")
    res = resolve("--role", "r", cwd=outside, env=base_env(home))
    assert (res.returncode, res.stdout) == (0, lines("r", "command", "unresolved", profile, "cli go")), res.stderr


def test_json_mode_prints_one_object_and_dry_run_prints_the_same(home, home_profile, outside, resolve):
    res = resolve("--role", "refinement.reviewers[1]", "--json", cwd=outside, env=base_env(home))
    assert res.returncode == 0, res.stderr
    assert res.stdout.count("\n") == 1
    assert list(json.loads(res.stdout).items()) == [
        ("role", "refinement.reviewers[1]"),
        ("runtime", "command"),
        ("model", "unresolved"),
        ("source", str(home_profile)),
        ("command", SECOND),
    ]
    dry = resolve("--role", "refinement.reviewers[1]", "--json", "--dry-run", cwd=outside, env=base_env(home))
    assert (dry.returncode, dry.stdout) == (0, res.stdout)
    # No command key when the entry sets none.
    res = resolve("--role", "review.reviewer", "--json", cwd=outside, env=base_env(home))
    assert json.loads(res.stdout) == {
        "role": "review.reviewer", "runtime": "codex", "model": "gpt-test", "source": str(home_profile),
    }


SEAT = "story_to_done:\n  qa:\n    name: Q\n    runtime: opencode\n    model: q/model\n"


def test_a_seat_effort_is_reported_after_the_model_and_only_when_set(home, outside, resolve):
    profile = home / ".config" / "agent-skills" / "profile.yaml"
    for effort in MODULE.EFFORTS:
        write(profile, SEAT + f"    effort: {effort}\n")
        res = resolve("--role", "story_to_done.qa", cwd=outside, env=base_env(home))
        assert (res.returncode, res.stdout) == (0, (
            f"role: story_to_done.qa\nruntime: opencode\nmodel: q/model\neffort: {effort}\nsource: {profile}\n"
        )), res.stderr
        res = resolve("--role", "story_to_done.qa", "--json", cwd=outside, env=base_env(home))
        assert list(json.loads(res.stdout).items()) == [
            ("role", "story_to_done.qa"), ("runtime", "opencode"), ("model", "q/model"),
            ("effort", effort), ("source", str(profile)),
        ]
    write(profile, SEAT)
    res = resolve("--role", "story_to_done.qa", cwd=outside, env=base_env(home))
    assert (res.returncode, res.stdout) == (0, lines("story_to_done.qa", "opencode", "q/model", profile)), res.stderr


@pytest.mark.parametrize("effort", ["extreme", "MAX", "''", "3", "[high]"])
def test_an_effort_outside_the_schema_enum_fails(home, outside, effort, resolve):
    profile = write(home / ".config" / "agent-skills" / "profile.yaml", SEAT + f"    effort: {effort}\n")
    line = assert_fails(resolve("--role", "story_to_done.qa", cwd=outside, env=base_env(home)), str(profile), "effort")
    assert "unresolved" not in line


def test_the_efforts_and_runtimes_the_resolver_accepts_are_the_schema_ones(home, outside, resolve):
    schema = json.loads((ROOT / "profile" / "schema.json").read_text())
    assert list(MODULE.EFFORTS) == schema["$defs"]["story_to_done_seat"]["properties"]["effort"]["enum"]
    runtimes = set(schema["$defs"]["agent"]["properties"]["runtime"]["enum"])
    assert runtimes
    # Both ways: a runtime dropped from the schema is dropped from the resolver too.
    assert set(MODULE.MODEL_RUNTIMES) | {"command"} == runtimes
    for runtime in sorted(runtimes - {"command"}):
        write(home / ".config" / "agent-skills" / "profile.yaml", f"r:\n  name: R\n  runtime: {runtime}\n  model: m\n")
        res = resolve("--role", "r", cwd=outside, env=base_env(home))
        assert res.returncode == 0, (runtime, res.stderr)


@pytest.mark.parametrize(
    ("yaml_text", "text_form", "json_form", "line_count"),
    [
        ('"line one\\nline two\\\\n $(touch x)"', "line one\\nline two\\\\n $(touch x)",
         "line one\nline two\\n $(touch x)", 5),
        ('"a\\tb\\e[31mc\\x7fd\\x9be\\uD800f\\u00e9"', "a\\tb\\x1b[31mc\\x7fd\\x9be\\ud800f\u00e9",
         "a\tb\x1b[31mc\x7fd\x9be\ud800f\u00e9", 5),
        ('"a\\u2028b\\u2029c\\x85d\\x0be\\x0cf\\x1cg"', "a\\u2028b\\u2029c\\x85d\\x0be\\x0cf\\x1cg",
         "a\u2028b\u2029c\x85d\x0be\x0cf\x1cg", 5),
    ],
    ids=["newlines-and-backslashes", "control-characters-and-lone-surrogates", "unicode-line-breaks"],
)
def test_text_mode_escapes_a_value_to_one_line_and_json_keeps_it(home, outside, resolve, yaml_text, text_form, json_form, line_count):
    profile = write(
        home / ".config" / "agent-skills" / "profile.yaml",
        f"r:\n  name: R\n  runtime: command\n  command: {yaml_text}\n",
    )
    res = resolve("--role", "r", cwd=outside, env=base_env(home))
    assert (res.returncode, res.stdout) == (0, lines("r", "command", "unresolved", profile, text_form)), res.stderr
    assert len(res.stdout.splitlines()) == line_count
    res = resolve("--role", "r", "--json", cwd=outside, env=base_env(home))
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout)["command"] == json_form
    assert not (outside / "x").exists(), "the command text was run"


def test_an_unencodable_role_key_still_fails_with_one_line(home, home_profile, outside, resolve):
    line = assert_fails(resolve("--role", "review.missing\udcff", cwd=outside, env=base_env(home)), "\\udcff")
    assert str(home_profile) in line


# --- Fail closed ---------------------------------------------------------------------------


def test_no_profile_anywhere_fails_and_names_each_location(tmp_path, home, outside, resolve):
    home_path = str(home / ".config" / "agent-skills" / "profile.yaml")
    env = base_env(home) | {"AGENT_SKILLS_PROFILE": str(tmp_path / "absent.yaml")}
    line = assert_fails(
        resolve("--role", "review.reviewer", cwd=outside, env=env),
        "review.reviewer", str(tmp_path / "absent.yaml"), home_path, "no profile", ".agent-skills/profile.yaml",
    )
    repo = git_repo(tmp_path / "repo")
    assert_fails(
        resolve("--role", "review.reviewer", cwd=repo, env=base_env(home)),
        "AGENT_SKILLS_PROFILE", str(repo / ".agent-skills" / "profile.yaml"), home_path,
    )
    assert line


def test_invalid_yaml_fails_without_falling_through(tmp_path, home, home_profile, resolve):
    repo = git_repo(tmp_path / "repo")
    bad = write(repo / ".agent-skills" / "profile.yaml", "review: [unclosed\n  - x: : :\n")
    line = assert_fails(
        resolve("--role", "review.reviewer", cwd=repo, env=base_env(home)),
        "review.reviewer", str(bad), "not valid YAML",
    )
    assert str(home_profile) not in line, "the home profile below the selected one was never searched"


def make_list(path: Path) -> Path:
    return write(path, "- one\n- two\n")


def make_directory(path: Path) -> Path:
    path.mkdir()
    return path


def make_binary(path: Path) -> Path:
    path.write_bytes(b"review: \xff\xfe\n")
    return path


@pytest.mark.parametrize(
    ("make", "reason"),
    [
        (make_list, "not a mapping"),
        (make_directory, "the selected profile is unreadable"),
        (make_binary, "the selected profile is unreadable"),
        (lambda path: Path("/dev/null"), "not a regular file"),
    ],
    ids=["not-a-mapping", "directory", "not-utf8", "device"],
)
def test_a_selected_profile_that_cannot_be_used_fails(tmp_path, home, home_profile, outside, resolve, make, reason):
    bad = make(tmp_path / "selected.yaml")
    env = base_env(home) | {"AGENT_SKILLS_PROFILE": str(bad)}
    line = assert_fails(resolve("--role", "review.reviewer", cwd=outside, env=env), str(bad), reason)
    assert str(home_profile) not in line


def test_a_too_deeply_nested_profile_fails(tmp_path, home, outside, resolve):
    # The recursion limit is lowered for the call, so a small document is already too deep and
    # the parser's RecursionError is reached without parsing thousands of levels.
    deep = write(tmp_path / "deep.yaml", "r: " + "[" * 400 + "]" * 400 + "\n")
    env = base_env(home) | {"AGENT_SKILLS_PROFILE": str(deep)}
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(400)
    try:
        res = resolve("--role", "r", cwd=outside, env=env)
    finally:
        sys.setrecursionlimit(limit)
    assert_fails(res, str(deep), "not valid YAML", "nested too deeply")


def test_a_fifo_profile_is_never_read_even_when_every_path_check_calls_it_a_file(tmp_path, home, home_profile, outside):
    # Simulates a symlink retargeted between a path-based type check and the open: every
    # path-based check reports a regular file, so only a check on the opened file can refuse it.
    # A real process with a timeout, because the regression this guards against is a blocked open.
    fifo = tmp_path / "profile.fifo"
    os.mkfifo(fifo)
    hook = tmp_path / "hook"
    write(
        hook / "sitecustomize.py",
        "import os.path\n"
        "os.path.isfile = lambda p: True\n"
        "os.path.isdir = lambda p: False\n"
        "os.path.exists = lambda p: True\n",
    )
    env = base_env(home) | {"AGENT_SKILLS_PROFILE": str(fifo), "PYTHONPATH": str(hook)}
    try:
        res = process(RESOLVER, "--role", "review.reviewer", cwd=outside, env=env, timeout=60)
    except subprocess.TimeoutExpired:
        pytest.fail("the resolver blocked opening a FIFO")
    line = assert_fails(res, str(fifo), "not a regular file")
    assert str(home_profile) not in line


def test_a_deleted_working_directory_fails_with_one_line(tmp_path, home, home_profile, resolve):
    gone = tmp_path / "gone"
    gone.mkdir()
    res = resolve("--role", "review.reviewer", cwd=gone, env=base_env(home), remove_cwd=True)
    assert_fails(res, "review.reviewer", "working directory")


@pytest.mark.parametrize(
    "role",
    ["review.missing", "review.pre_pr", "review.reviewer.model", "refinement.reviewers[3]", "review[0]", "a..b", ""],
)
def test_a_role_that_does_not_resolve_to_an_entry_fails(home, home_profile, outside, role, resolve):
    assert_fails(resolve("--role", role, cwd=outside, env=base_env(home)), str(home_profile), "role")


@pytest.mark.parametrize(
    ("entry", "reason"),
    [
        ("name: E\nmodel: m\n", "neither runtime nor command"),
        ("name: E\nruntime: gemini\nmodel: m\n", "runtime"),
        ("name: E\nruntime: codex\n", "no model"),
        ("name: E\nruntime: opencode\nmodel: ''\n", "no model"),
        ("name: E\nruntime: claude-code\ncommand: cli --model m\n", "no model"),
        ("name: E\nruntime: command\nmodel: m\n", "no command"),
        ("name: E\nruntime: command\ncommand: '   '\n", "no command"),
        ("name: E\nruntime: codex\nmodel: 3\n", "not a string"),
    ],
)
def test_an_unusable_entry_fails(home, outside, entry, reason, resolve):
    body = "role:\n" + "".join(f"  {line}\n" for line in entry.splitlines())
    profile = write(home / ".config" / "agent-skills" / "profile.yaml", body)
    line = assert_fails(resolve("--role", "role", cwd=outside, env=base_env(home)), "role", str(profile), reason)
    assert "unresolved" not in line


# --- No execution --------------------------------------------------------------------------

AUDIT = """\
import runpy, sys
log = open(sys.argv[1], "w")
LAUNCHES = ("subprocess.", "socket.", "os.system", "os.exec", "os.posix_spawn", "os.fork", "os.spawn")
def hook(event, args):
    if event.startswith(LAUNCHES):
        argv = args[1] if event == "subprocess.Popen" else args
        log.write(f"{event} {argv!r}\\n")
        log.flush()
sys.addaudithook(hook)
script = sys.argv[2]
sys.argv = sys.argv[2:]
runpy.run_path(script, run_name="__main__")
"""


def test_the_resolver_launches_nothing_but_git_finding_the_work_tree(tmp_path, outside):
    home = tmp_path / "dry-home"
    profile = write(home / ".config" / "agent-skills" / "profile.yaml", PROFILE)
    repo = git_repo(tmp_path / "repo")
    write(repo / ".agent-skills" / "profile.yaml", PROFILE)
    marker = tmp_path / "launched"
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    for name in ("codex", "opencode", "claude", "second-cli", "curl", "wget"):
        tool = fake_bin / name
        tool.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
        tool.chmod(0o755)
    env = {"PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}", "HOME": str(home), "LC_ALL": "C"}
    hook = tmp_path / "audit.py"
    hook.write_text(AUDIT)
    git_launch = "subprocess.Popen ['git', '-C', %r, 'rev-parse', '--show-toplevel']\n" % str(repo)
    # With --repo the resolver starts nothing; without it, the only launch is git finding the
    # work tree, which also shows the hook does see a launch, so an empty log is evidence.
    outputs = []
    for number, (args, cwd, run_env, launches) in enumerate((
        (["--repo", str(repo), "--dry-run"], outside, env | {"AGENT_SKILLS_PROFILE": str(profile)}, ""),
        ([], repo, env, git_launch),
    )):
        log = tmp_path / f"audit{number}.log"
        res = process(
            RESOLVER, "--role", "refinement.reviewers[1]", *args,
            cwd=cwd, env=run_env, prefix=(hook, log),
        )
        assert (res.returncode, res.stderr) == (0, "")
        assert log.read_text() == launches, "the resolver spawned a process or opened a socket"
        assert SECOND in res.stdout
        outputs.append(res.stdout.replace(f"source: {profile}\n", "").replace(
            f"source: {repo / '.agent-skills' / 'profile.yaml'}\n", ""))
    assert outputs[0] == outputs[1], "a dry run prints what a normal run prints"
    assert not marker.exists()


# --- Dependency ----------------------------------------------------------------------------


@pytest.fixture
def shadow_yaml(tmp_path, monkeypatch):
    """Make `import yaml` find a stand-in module for the length of one test."""

    def install(source: str) -> None:
        shadow = tmp_path / "shadow-yaml"
        write(shadow / "yaml.py", source)
        monkeypatch.setattr(sys, "dont_write_bytecode", True)
        monkeypatch.delitem(sys.modules, "yaml", raising=False)
        monkeypatch.syspath_prepend(str(shadow))

    return install


@pytest.mark.parametrize(
    ("module", "fragment"),
    [
        ("raise ImportError('No module named yaml')\n", "PyYAML is not installed"),
        ("__version__ = '5.4.1'\n", "PyYAML 5.4.1 is too old"),
        ("raise RuntimeError('broken install')\n", "PyYAML could not be imported"),
        ("raise SystemExit(0)\n", "PyYAML could not be imported"),
        ("__version__ = '6.0'\n", "PyYAML 6.0 lacks safe_load"),
    ],
    ids=["missing", "too-old", "broken", "exits-on-import", "no-safe-load"],
)
def test_an_unusable_pyyaml_fails_with_an_actionable_line(home, home_profile, outside, resolve, shadow_yaml, module, fragment):
    shadow_yaml(module)
    res = resolve("--role", "review.reviewer", cwd=outside, env=base_env(home))
    line = assert_fails(res, fragment, "PyYAML>=6", str(RESOLVER))
    assert "install" in line


def test_a_missing_pyyaml_is_reported_even_with_no_profile(home, outside, resolve, shadow_yaml):
    shadow_yaml("raise ImportError('No module named yaml')\n")
    line = assert_fails(
        resolve("--role", "review.reviewer", cwd=outside, env=base_env(home)), "PyYAML>=6", str(RESOLVER),
    )
    assert str(home / ".config" / "agent-skills" / "profile.yaml") in line


# --- Vendoring -----------------------------------------------------------------------------

EXEC_HEADER = (
    b"# GENERATED from shared/resolve-model-role.py by scripts/vendor_shared.py. "
    b"Edit the source, then rerun the script.\n"
)
STALE = "stale or missing: skills/alpha/scripts/resolve-model-role.py"


@pytest.fixture
def vendor_tree(tmp_path: Path) -> Path:
    """A copy of the generator with a fixture shared/, skills.json and skill tree."""
    tree = tmp_path / "tree"
    (tree / "scripts").mkdir(parents=True)
    shutil.copyfile(GENERATOR, tree / "scripts" / "vendor_shared.py")
    write(tree / "shared" / "profile.md", "# Profile\n")
    write(tree / "shared" / "runtimes.md", "# Runtimes\n")
    shutil.copyfile(RESOLVER, tree / "shared" / "resolve-model-role.py")
    for skill in ("alpha", "beta"):
        write(tree / "skills" / skill / "SKILL.md", f"---\nname: {skill}\n---\n")
    write(tree / "skills" / "alpha" / "scripts" / "own.sh", "#!/bin/sh\necho mine\n")
    (tree / "skills.json").write_text(json.dumps({
        "skills": {"alpha": [], "beta": []},
        "executables": {"alpha": ["resolve-model-role.py"]},
    }))
    return tree


@pytest.fixture
def vendor(capsys):
    """Run a tree's own copy of the generator in this process."""

    def call(tree: Path, *args: str):
        module = load_script(tree / "scripts" / "vendor_shared.py")
        capsys.readouterr()
        with mock.patch.object(sys, "argv", ["vendor_shared.py", *args]):
            try:
                code = module.main()
            except SystemExit as exc:
                # sys.exit("message") is the script's refusal: the text goes to stderr, exit 1.
                code = exc.code if isinstance(exc.code, int) else 1
                if isinstance(exc.code, str):
                    print(exc.code, file=sys.stderr)
        captured = capsys.readouterr()
        return SimpleNamespace(returncode=code, stdout=captured.out, stderr=captured.err)

    return call


def test_the_generator_vendors_the_resolver_with_a_comment_header(vendor_tree, vendor, tmp_path, home, home_profile, outside, resolve):
    source = vendor_tree / "shared" / "resolve-model-role.py"
    source.chmod(0o755)
    assert vendor(vendor_tree).returncode == 0
    copy = vendor_tree / "skills" / "alpha" / "scripts" / "resolve-model-role.py"
    assert copy.read_bytes() == EXEC_HEADER + RESOLVER.read_bytes()
    assert copy.stat().st_mode & 0o111 == 0, "the header masks the shebang, so the copy is not executable"
    assert not (vendor_tree / "skills" / "beta" / "scripts").exists()
    assert (vendor_tree / "skills" / "alpha" / "references" / "profile.md").read_text().startswith(
        "<!-- GENERATED from shared/profile.md by scripts/vendor_shared.py."
    )
    assert (vendor_tree / "skills" / "alpha" / "scripts" / "own.sh").read_text() == "#!/bin/sh\necho mine\n"
    res = vendor(vendor_tree, "--check")
    assert (res.returncode, res.stdout) == (0, "")
    # The vendored copy runs from a skill directory copied on its own.
    lone = tmp_path / "lone-skill"
    shutil.copytree(vendor_tree / "skills" / "alpha", lone)
    res = resolve(
        "--role", "review.reviewer", cwd=outside, env=base_env(home),
        module=load_script(lone / "scripts" / "resolve-model-role.py"),
    )
    assert (res.returncode, res.stdout) == (0, reviewer(home_profile)), res.stderr


def test_the_generator_and_its_check_run_as_a_program(vendor_tree):
    script = vendor_tree / "scripts" / "vendor_shared.py"
    env = {"PATH": os.environ["PATH"]}
    stale = process(script, "--check", cwd=vendor_tree, env=env)
    assert stale.returncode == 1
    assert STALE in stale.stdout.splitlines()
    assert process(script, cwd=vendor_tree, env=env).returncode == 0
    res = process(script, "--check", cwd=vendor_tree, env=env)
    assert (res.returncode, res.stdout) == (0, "")


def test_the_header_is_written_in_each_executable_language(vendor_tree, vendor):
    write(vendor_tree / "shared" / "tool.sh", "#!/bin/sh\necho tool\n")
    write(vendor_tree / "shared" / "tool.js", "console.log('tool');\n")
    manifest = json.loads((vendor_tree / "skills.json").read_text())
    manifest["executables"]["beta"] = ["tool.sh", "tool.js"]
    (vendor_tree / "skills.json").write_text(json.dumps(manifest))
    assert vendor(vendor_tree).returncode == 0
    scripts = vendor_tree / "skills" / "beta" / "scripts"
    tail = "by scripts/vendor_shared.py. Edit the source, then rerun the script.\n"
    assert (scripts / "tool.sh").read_text() == f"# GENERATED from shared/tool.sh {tail}#!/bin/sh\necho tool\n"
    assert (scripts / "tool.js").read_text() == f"// GENERATED from shared/tool.js {tail}console.log('tool');\n"
    assert vendor(vendor_tree, "--check").returncode == 0


def test_a_symlinked_copy_is_replaced_without_touching_its_target(vendor_tree, vendor, tmp_path):
    assert vendor(vendor_tree).returncode == 0
    copy = vendor_tree / "skills" / "alpha" / "scripts" / "resolve-model-role.py"
    victim = tmp_path / "victim.txt"
    victim.write_bytes(copy.read_bytes())
    copy.unlink()
    copy.symlink_to(victim)
    res = vendor(vendor_tree, "--check")
    assert res.returncode == 1
    assert STALE in res.stdout.splitlines()
    victim.write_text("keep me\n")
    assert vendor(vendor_tree).returncode == 0
    assert victim.read_text() == "keep me\n"
    assert not copy.is_symlink()
    assert copy.read_bytes() == EXEC_HEADER + RESOLVER.read_bytes()


def test_a_hand_written_script_is_never_deleted(vendor_tree, vendor):
    # One that only resembles a header is left alone and is not drift.
    resembles = write(
        vendor_tree / "skills" / "alpha" / "scripts" / "hand.py",
        "# GENERATED from shared/ templates by hand, then edited; not a vendored copy\nprint('mine')\n",
    )
    assert vendor(vendor_tree).returncode == 0
    assert resembles.is_file()
    res = vendor(vendor_tree, "--check")
    assert (res.returncode, res.stdout) == (0, "")
    # One carrying the exact header but other content is reported and kept.
    hand = write(
        vendor_tree / "skills" / "beta" / "scripts" / "hand.py",
        "# GENERATED from shared/hand.py by scripts/vendor_shared.py. Edit the source, then rerun the script.\n"
        "print('mine')\n",
    )
    res = vendor(vendor_tree)
    assert res.returncode == 1
    assert "skills/beta/scripts/hand.py" in res.stderr
    assert hand.read_text().endswith("print('mine')\n")
    res = vendor(vendor_tree, "--check")
    assert res.returncode == 1
    assert "orphaned generated file: skills/beta/scripts/hand.py" in res.stdout.splitlines()


@pytest.mark.parametrize("skill", ["../rogue", "alpha/../beta", ""])
def test_an_executable_skill_key_must_name_a_skill_directory(vendor_tree, vendor, skill):
    manifest = json.loads((vendor_tree / "skills.json").read_text())
    manifest["executables"] = {skill: ["resolve-model-role.py"]}
    (vendor_tree / "skills.json").write_text(json.dumps(manifest))
    res = vendor(vendor_tree)
    assert res.returncode == 1
    assert "skill name" in res.stderr
    assert not (vendor_tree / "rogue").exists()


def flip_a_byte(copy: Path) -> None:
    data = bytearray(copy.read_bytes())
    data[len(EXEC_HEADER) + 40] ^= 0x01
    copy.write_bytes(bytes(data))


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (flip_a_byte, STALE),
        (lambda c: c.write_bytes(RESOLVER.read_bytes()), STALE),
        (lambda c: c.write_bytes(EXEC_HEADER.replace(b"rerun", b"re-run") + RESOLVER.read_bytes()), STALE),
        (lambda c: c.unlink(), STALE),
        (lambda c: c.chmod(0o755), STALE),
        (lambda c: write(c.parents[2] / "beta" / "scripts" / "resolve-model-role.py", c.read_text()),
         "orphaned generated file: skills/beta/scripts/resolve-model-role.py"),
    ],
    ids=["flipped-byte", "missing-header", "stale-header", "missing-copy", "executable-bit", "orphaned-copy"],
)
def test_the_drift_check_catches_each_defect(vendor_tree, vendor, mutate, message):
    assert vendor(vendor_tree).returncode == 0
    mutate(vendor_tree / "skills" / "alpha" / "scripts" / "resolve-model-role.py")
    res = vendor(vendor_tree, "--check")
    assert res.returncode == 1
    assert message in res.stdout.splitlines()
    assert vendor(vendor_tree).returncode == 0, "a write run repairs every defect"
    assert vendor(vendor_tree, "--check").returncode == 0
    assert (vendor_tree / "skills" / "alpha" / "scripts" / "resolve-model-role.py").stat().st_mode & 0o111 == 0
    assert not (vendor_tree / "skills" / "beta" / "scripts" / "resolve-model-role.py").exists()


def test_the_repository_vendoring_is_current(vendor):
    res = vendor(ROOT, "--check")
    assert (res.returncode, res.stdout) == (0, "")
