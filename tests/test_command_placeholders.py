"""A `command` template's placeholders are filled so any path reaches the command as one literal word.

The pipeline and the batched reviewer fill {prompt_file}, {output_file}, {checkout} and the probe's
{model} with ${VAR+"${VAR}"}, a reference to an exported variable (shared/fill-command-placeholders.py).
That one replacement is right in every context bash expands it, so a template may write a placeholder
unquoted (`--file {prompt_file}`), inside double quotes (`< "{prompt_file}"`, `out="{output_file}"`),
inside $(...), backticks or an unquoted here-document, and a value holding a space, a quote, `$`, a backtick, a
backslash, `;` or a newline is never parsed as shell code.
"""

import contextlib
import importlib.util
import io
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
HELPER = ROOT / "shared" / "fill-command-placeholders.py"
PIPELINE = ROOT / "skills" / "adversarial-review-pipeline" / "scripts" / "run-adversarial-pipeline.sh"
BATCHED = ROOT / "skills" / "engineering-workflow" / "scripts" / "batched-diff-review.sh"

# A directory name no shell may reinterpret: whitespace, every quote, `$`, a backtick, a backslash, `;`,
# parentheses, an injection attempt through $PWN, a newline, and text that looks like a placeholder.
# `\t` and `\d` are escapes every awk rewrites in a -v value (mawk the first, gawk both).
NASTY = "s p$a`b\"c\\t\\d'e;f(g) $(touch $PWN) `touch $PWN` \";touch $PWN;\" {checkout}\nh"

QUOTED = (
    'cat "{prompt_file}" > /dev/null && '
    "printf 'REVIEW-RAN: yes\\nprompt=%s\\ncheckout=%s\\n' \"{prompt_file}\" \"{checkout}\" > \"{output_file}\""
)
ASSIGNED = (
    'out="{output_file}"; p="{prompt_file}"; cat "$p" > /dev/null && '
    "printf 'REVIEW-RAN: yes\\nprompt=%s\\ncheckout=%s\\n' \"$p\" \"$(cd \"{checkout}\" && pwd)\" > \"$out\""
)
UNQUOTED = (
    "cat {prompt_file} > /dev/null && "
    "printf 'REVIEW-RAN: yes\\nprompt=%s\\ncheckout=%s\\n' {prompt_file} {checkout} > {output_file}"
)
STDOUT = "cat < {prompt_file} > /dev/null && printf 'REVIEW-RAN: yes\\nprompt=%s\\ncheckout=%s\\n' \"{prompt_file}\" {checkout}"


REF_P = '${P+"${P}"}'


def load_helper():
    spec = importlib.util.spec_from_file_location("fill_command_placeholders_under_test", HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HELPER_MODULE = load_helper()


def fill(template: str, *pairs: str) -> SimpleNamespace:
    """The helper's main() on `template` as stdin, in this process; one test below runs the file itself."""
    out, err = io.StringIO(), io.StringIO()
    stdin = sys.stdin
    sys.stdin = io.StringIO(template)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = HELPER_MODULE.main(list(pairs))
    finally:
        sys.stdin = stdin
    return SimpleNamespace(returncode=code, stdout=out.getvalue(), stderr=err.getvalue())


def test_the_helper_file_fills_stdin_to_stdout_and_exits_2_on_a_refusal():
    def run(template: str, *pairs: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-I", str(HELPER), *pairs], input=template, capture_output=True, text=True,
        )

    filled = run("cat {prompt_file} {other}", "prompt_file=P")
    assert (filled.returncode, filled.stdout, filled.stderr) == (0, f"cat {REF_P} {{other}}", "")
    refused = run("cat a\\{prompt_file}", "prompt_file=P")
    assert (refused.returncode, refused.stdout) == (2, "")
    assert len(refused.stderr.splitlines()) == 1


# The helper itself.


@pytest.mark.parametrize(("template", "expected"), [
    ("cat {prompt_file}", f"cat {REF_P}"),
    ('cat "{prompt_file}" > {output_file}', f'cat "{REF_P}" > ${{O+"${{O}}"}}'),
    ("""agy --settings '{"permissions":{}}' < "{prompt_file}\"""", f"""agy --settings '{{"permissions":{{}}}}' < "{REF_P}\""""),
    ("echo ${HOME} {unknown} {Prompt_file}", "echo ${HOME} {unknown} {Prompt_file}"),
])
def test_each_listed_placeholder_becomes_the_same_reference_and_other_text_is_unchanged(template, expected):
    result = fill(template, "prompt_file=P", "output_file=O")
    assert result.returncode == 0, result.stderr
    assert result.stdout == expected


# Every context a template may put a placeholder in. Each prints the value it received as one
# argument per line, so a split, a glob, a lost character or an executed value shows. The value
# under test is NASTY plus a glob, so word splitting and pathname expansion would both change it;
# its newline becomes a space because the last two contexts cut each line (the newline itself is
# covered by the whole-template tests below, whose values are NASTY paths).
CONTEXTS = [
    "printf '%s\\n' {prompt_file}",
    "printf '%s\\n' \"{prompt_file}\"",
    "x={prompt_file}; printf '%s\\n' \"$x\"",
    "x=\"{prompt_file}\"; printf '%s\\n' \"$x\"",
    "printf '%s\\n' \"$(printf '%s' {prompt_file})\"",
    "printf '%s\\n' \"$(printf '%s' \"{prompt_file}\")\"",
    "a=/x; printf '%s\\n' \"$(case \"$a\" in /*) printf '%s' {prompt_file} ;; esac)\"",
    "printf '%s\\n' \"`printf '%s' \\\"{prompt_file}\\\"`\"",
    "x=`printf '%s' {prompt_file}`; printf '%s\\n' \"$x\"",
    "cat <<EOF\n{prompt_file}\nEOF",
    "cat <<EOF >/dev/null\n\"\nEOF\nprintf '%s\\n' {prompt_file}",
    "printf '%s\\n' \"${UNSET_X:-{prompt_file}}\"",
    "printf '%s\\n' ${UNSET_X:-{prompt_file}}",
    "printf '%s\\n' x$(printf '')#{prompt_file} | cut -c3-",
    "printf '%s\\n' pre{prompt_file} | cut -c4-",
]


@pytest.mark.parametrize("template", CONTEXTS)
def test_a_placeholder_in_any_expanding_context_arrives_as_the_exact_value_in_one_word(tmp_path, template):
    pwn = tmp_path / "pwned"
    (tmp_path / "glob-a").touch()
    (tmp_path / "glob-b").touch()
    value = NASTY.replace("\n", " ") + " glob-*"
    line = fill(template, "prompt_file=P")
    assert line.returncode == 0, line.stderr
    result = subprocess.run(
        ["bash", "-c", line.stdout], capture_output=True, text=True, cwd=tmp_path,
        env={**{k: v for k, v in os.environ.items() if k != "UNSET_X"}, "P": value, "PWN": str(pwn)},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == value + "\n", line.stdout
    assert not pwn.exists(), "a value was executed as shell code"


@pytest.mark.parametrize("template", [
    'printf "%s\\n" "a\\{prompt_file}"',
    "printf '%s\\n' a\\{prompt_file}",
    "cat <<EOF\na\\\\\\{prompt_file}\nEOF",
    # An even run is refused too: inside backticks bash strips one level before the inner parse.
    'printf "%s\\n" "a\\\\{prompt_file}"',
    'printf "%s\\n" "`printf "%s" \\"a\\\\{prompt_file}\\"`"',
    "printf '%s\\n' `printf '%s' a\\\\{prompt_file}`",
    # So is a backslash that a line continuation separates from the placeholder.
    'printf "%s\\n" "`printf "%s" \\"a\\\\\\\n{prompt_file}\\"`"',
])
def test_a_placeholder_right_after_a_backslash_is_refused(template):
    """The backslash can escape the reference's `$` and leave the value unquoted."""
    result = fill(template, "prompt_file=P")
    assert result.returncode == 2
    assert result.stdout == ""
    assert "backslash" in result.stderr


@pytest.mark.parametrize("template", [
    'printf "%s\\n" "a\\\\""{prompt_file}"',
    'printf "%s\\n" "`printf "%s" \\"a\\\\\\\\\\"\\"{prompt_file}\\"`"',
])
def test_a_literal_backslash_kept_apart_from_the_placeholder_precedes_the_exact_value(tmp_path, template):
    (tmp_path / "glob-a").touch()
    line = fill(template, "prompt_file=P")
    assert line.returncode == 0, line.stderr
    result = subprocess.run(["bash", "-c", line.stdout], capture_output=True, text=True, cwd=tmp_path,
                            env={**os.environ, "P": "x y glob-*"})
    assert result.returncode == 0, result.stderr
    assert result.stdout == "a\\x y glob-*\n", line.stdout


def test_a_backslash_before_an_unlisted_name_is_left_alone():
    result = fill("echo \\{other} {prompt_file}", "prompt_file=P")
    assert result.returncode == 0, result.stderr
    assert result.stdout == f"echo \\{{other}} {REF_P}"


@pytest.mark.parametrize("pairs", [[], ["prompt_file"], ["prompt_file=lower"], ["Bad=P"], ["a=P;x"]])
def test_the_helper_refuses_a_malformed_mapping(pairs):
    result = fill("cat {prompt_file}", *pairs)
    assert (result.returncode, result.stdout) == (2, "")


@pytest.mark.parametrize("template", [QUOTED, ASSIGNED, UNQUOTED, STDOUT])
def test_a_filled_template_passes_any_value_through_unchanged_and_runs_nothing_in_it(tmp_path, template):
    pwn = tmp_path / "pwned"
    value = tmp_path / NASTY
    value.mkdir()
    prompt = value / "brief.md"
    prompt.write_text("brief\n")
    out = value / "out.md"
    line = fill(template, "prompt_file=P", "output_file=O", "checkout=C")
    assert line.returncode == 0, line.stderr
    result = subprocess.run(
        ["bash", "-c", line.stdout], capture_output=True, text=True, cwd=tmp_path,
        env={**os.environ, "P": str(prompt), "O": str(out), "C": str(value), "PWN": str(pwn)},
    )
    assert result.returncode == 0, result.stderr
    text = out.read_text() if "{output_file}" in template else result.stdout
    assert text == f"REVIEW-RAN: yes\nprompt={prompt}\ncheckout={value}\n"
    assert not pwn.exists(), "a value was executed as shell code"


# The pipeline, end to end.

GIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "agent-skills", "GIT_AUTHOR_EMAIL": "agent-skills@example.com",
    "GIT_COMMITTER_NAME": "agent-skills", "GIT_COMMITTER_EMAIL": "agent-skills@example.com",
    "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "commit.gpgsign", "GIT_CONFIG_VALUE_0": "false",
}


def make_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    subprocess.run(
        ["sh", "-ec", "echo one > f.txt; git init -q -b main; git add f.txt; git commit -qm base; "
                      "git branch base; echo two > f.txt; git commit -qam head"],
        cwd=path, check=True, capture_output=True, env={**os.environ, **GIT_IDENTITY})
    return path


def env_for(tmp_path: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("ADVERSARIAL_", "REVIEW_", "BATCHED_REVIEW_"))}
    return {**env, **GIT_IDENTITY, "PWN": str(tmp_path / "pwned"), **extra}


def pipeline(repo: Path, *args: str, env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(PIPELINE), *args, "--repo", str(repo), "--base", "base"],
        capture_output=True, text=True, env=env, cwd=repo, timeout=180,
    )


@pytest.fixture
def nasty_gate(build_once, tmp_path):
    """This test's own copy of a repository whose path and session scratch directory both carry
    NASTY, with the preflight passed. The preflighted original is built once per test run."""
    def build(home: Path) -> None:
        repo = make_repo(home / NASTY / "repo")
        (home / NASTY / "scratch").mkdir()
        pre = pipeline(repo, "preflight", "--full-suite", "off", "--scratch", str(home / NASTY / "scratch"),
                       env=env_for(home))
        assert pre.returncode == 0, pre.stderr
        assert not (home / "pwned").exists(), "a path was executed as shell code"

    shutil.copytree(build_once("command-placeholders-gate", build) / NASTY, tmp_path / NASTY, symlinks=True)
    return SimpleNamespace(repo=tmp_path / NASTY / "repo", scratch=tmp_path / NASTY / "scratch",
                           env=env_for(tmp_path), pwned=tmp_path / "pwned")


def sweep(gate: SimpleNamespace, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return pipeline(gate.repo, "run", "sweep", "--scratch", str(gate.scratch), "--timeout", "120", *args,
                    env=env or gate.env)


def assert_the_report_names_the_real_paths(gate: SimpleNamespace) -> None:
    """The agent saw the real dossier path and the real checkout path, byte for byte."""
    [report] = (gate.repo / ".git" / "adversarial-pipeline" / "runs").glob("*/phase1-sweep.md")
    text = report.read_text()
    head = f"REVIEW-RAN: yes\nprompt={gate.scratch}/"
    assert text.startswith(head), text
    run_dir, sep, checkout = text[len(head):].partition("/sweep-dossier.md\ncheckout=")
    assert sep and run_dir.startswith("run.") and "/" not in run_dir, text
    assert checkout.startswith(f"{gate.scratch}/{run_dir}/") and checkout.endswith("\n"), text
    assert not gate.pwned.exists(), "a path was executed as shell code"


def test_the_pipeline_fills_an_unquoted_template_that_writes_its_own_output_under_any_path(nasty_gate):
    run = sweep(nasty_gate, "--agent-cmd", UNQUOTED)
    assert run.returncode == 0, run.stderr
    assert_the_report_names_the_real_paths(nasty_gate)


def test_the_pipeline_fills_a_stdout_template_and_a_probe_template_under_any_path(nasty_gate, tmp_path):
    seen = tmp_path / "probe-saw"
    model = "vendor/m o$d`e\"l;x"
    run = sweep(nasty_gate, "--model", model, "--probe-cmd", f'printf %s "{{model}}" > "{seen}"',
                "--agent-cmd", STDOUT)
    assert run.returncode == 0, run.stderr
    assert seen.read_text() == model
    assert_the_report_names_the_real_paths(nasty_gate)


def test_a_template_never_runs_on_after_its_cd_into_the_checkout_fails(nasty_gate, tmp_path):
    """The cd stands alone: a template that is a ;-list must not run its tail outside the checkout.
    A bash shim on PATH makes the agent command's cd into the checkout fail, and records that it did."""
    marker = tmp_path / "ran-outside"
    hit = tmp_path / "shim-hit"
    real_bash = shutil.which("bash")
    shim = tmp_path / "shim"
    shim.mkdir()
    (shim / "bash").write_text(
        f"#!{real_bash}\n"
        'if [ "$1" = "-c" ] && [[ "$2" == *ADVERSARIAL_CHECKOUT* ]]; then\n'
        f'  : > {shlex.quote(str(hit))}; set -- -c "cd() {{ return 1; }}; $2"\n'
        "fi\n"
        f'exec {real_bash} "$@"\n'
    )
    (shim / "bash").chmod(0o755)
    run = sweep(nasty_gate, "--agent-cmd", f"set -o pipefail; touch {shlex.quote(str(marker))}",
                env={**nasty_gate.env, "PATH": f"{shim}:{nasty_gate.env['PATH']}"})
    assert hit.exists(), "the shim never saw the agent command, so the cd failure was not exercised"
    assert run.returncode == 15, run.stderr
    assert not marker.exists(), "the template ran on after its cd into the checkout failed"


def test_the_pipeline_refuses_a_template_it_cannot_fill_and_runs_none_of_it(nasty_gate, tmp_path):
    marker = tmp_path / "ran"
    touch = f"touch {shlex.quote(str(marker))}"
    refused = [
        ("--agent-cmd", f"{touch}; cat a\\{{prompt_file}}"),
        ("--agent-cmd", STDOUT, "--model", "m", "--probe-cmd", f"{touch}; echo a\\{{model}}"),
    ]
    for args in refused:
        run = sweep(nasty_gate, *args)
        assert run.returncode == 2, run.stderr
        assert not marker.exists(), "part of a refused template ran"
    assert not list((nasty_gate.repo / ".git" / "adversarial-pipeline" / "runs").glob("*/phase1-sweep.md"))
    assert not nasty_gate.pwned.exists(), "a path was executed as shell code"


# The batched reviewer, end to end.

BATCH_VERDICT = "printf '### FILE: f.txt\\nNo substantive findings.\\n### FILE VERDICT: PASS\\n'"


def test_the_batched_reviewer_fills_unquoted_and_stdout_templates_under_any_path(tmp_path):
    repo = make_repo(tmp_path / "repo")
    tmpdir = tmp_path / NASTY
    tmpdir.mkdir()
    templates = {
        "to-file": f"cat {{prompt_file}} > /dev/null && {BATCH_VERDICT} > {{output_file}}",
        "to-stdout": f'cat "{{prompt_file}}" > /dev/null && {BATCH_VERDICT}',
    }
    for name, template in templates.items():
        run = subprocess.run(
            ["bash", str(BATCHED), "--base", "base", "--name", name, "--agent-cmd", template],
            capture_output=True, text=True, cwd=repo, timeout=120, env=env_for(tmp_path, TMPDIR=str(tmpdir)),
        )
        assert run.returncode == 0, run.stderr
        report = (repo / ".git" / "batched-review" / name / "report.md").read_text()
        assert "### VERDICT\nPASS" in report, report + run.stderr
    assert not (tmp_path / "pwned").exists(), "a path was executed as shell code"


def test_the_batched_reviewer_refuses_a_template_it_cannot_fill_before_running_it(tmp_path):
    repo = make_repo(tmp_path / "repo")
    marker = tmp_path / "ran"
    run = subprocess.run(
        ["bash", str(BATCHED), "--base", "base", "--name", "refused",
         "--agent-cmd", f"touch {shlex.quote(str(marker))}; cat a\\{{prompt_file}}"],
        capture_output=True, text=True, cwd=repo, timeout=120, env=env_for(tmp_path),
    )
    assert run.returncode == 2, run.stderr
    assert not marker.exists(), "part of a refused template ran"
    assert not (repo / ".git" / "batched-review").exists(), "a refused template left a report"
