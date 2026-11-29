"""A `command` template's placeholders are filled so any path reaches the command as one literal word.

The pipeline and the batched reviewer fill {prompt_file}, {output_file}, {checkout} and the probe's
{model} with a reference to an exported variable (shared/fill-command-placeholders.py), so a template
may write a placeholder unquoted (`--file {prompt_file}`) or inside double quotes
(`< "{prompt_file}"`, `out="{output_file}"`), and a value holding a space, a quote, `$`, a backtick, a
backslash, `;` or a newline is never parsed as shell code. A placeholder the shell would not expand
(single quotes, a ${...} expansion) or a template whose quoting never closes is refused, not guessed.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HELPER = ROOT / "shared" / "fill-command-placeholders.py"
PIPELINE = ROOT / "skills" / "adversarial-review-pipeline" / "scripts" / "run-adversarial-pipeline.sh"
BATCHED = ROOT / "skills" / "engineering-workflow" / "scripts" / "batched-diff-review.sh"

# A directory name no shell may reinterpret: whitespace, every quote, `$`, a backtick, a backslash, `;`,
# parentheses, an injection attempt through $PWN, a newline, and text that looks like a placeholder.
NASTY = "s p$a`b\"c\\d'e;f(g) $(touch $PWN) `touch $PWN` \";touch $PWN;\" {checkout}\nh"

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


def fill(template: str, *pairs: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-I", str(HELPER), *pairs], input=template, capture_output=True, text=True,
    )


# The helper itself.

@pytest.mark.parametrize(("template", "expected"), [
    ("cat {prompt_file}", 'cat "${P}"'),
    ('cat "{prompt_file}"', 'cat "${P}"'),
    ('out="{output_file}"', 'out="${O}"'),
    ('cd "$HOME/{prompt_file}.d"', 'cd "$HOME/${P}.d"'),
    ('x="$(dirname "{prompt_file}")"', 'x="$(dirname "${P}")"'),
    ('x="$(dirname {prompt_file})"', 'x="$(dirname "${P}")"'),
    ("x=$(cat {prompt_file})", 'x=$(cat "${P}")'),
    ("x=`cat {prompt_file}`", 'x=`cat "${P}"`'),
    ("""agy --settings '{"permissions":{}}' < "{prompt_file}\"""", """agy --settings '{"permissions":{}}' < "${P}\""""),
    ("echo ${HOME} {unknown}", "echo ${HOME} {unknown}"),
    ("run {prompt_file} # see {prompt_file}", 'run "${P}" # see {prompt_file}'),
    ("echo a#{prompt_file}", 'echo a#"${P}"'),
    ("echo \\'{prompt_file}", "echo \\'\"${P}\""),
    ("case x in a) cat {prompt_file} ;; esac", 'case x in a) cat "${P}" ;; esac'),
])
def test_each_placeholder_becomes_a_reference_quoted_for_its_context(template, expected):
    result = fill(template, "prompt_file=P", "output_file=O")
    assert result.returncode == 0, result.stderr
    assert result.stdout == expected


@pytest.mark.parametrize(("template", "reason"), [
    ("cat '{prompt_file}'", "single quotes"),
    ("cat $'x{prompt_file}'", "single quotes"),
    ("cat ${X:-{prompt_file}}", "${...} expansion"),
    ('cat "{prompt_file}', "never closed"),
    ("cat 'x {prompt_file}", "never closed"),
    ("x=$(cat {prompt_file}", "never closed"),
])
def test_a_placeholder_the_shell_would_not_expand_is_refused(template, reason):
    result = fill(template, "prompt_file=P")
    assert result.returncode == 2
    assert reason in result.stderr
    assert result.stdout == ""


@pytest.mark.parametrize("pairs", [[], ["prompt_file"], ["prompt_file=lower"], ["Bad=P"], ["a=P;x"]])
def test_the_helper_refuses_a_malformed_mapping(pairs):
    assert fill("cat {prompt_file}", *pairs).returncode == 2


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

def make_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    for command in (
        ["git", "init", "-q", "-b", "main"],
        ["git", "config", "user.email", "agent-skills@example.com"],
        ["git", "config", "user.name", "agent-skills"],
        ["git", "config", "commit.gpgsign", "false"],
    ):
        subprocess.run(command, cwd=path, check=True, capture_output=True)
    (path / "f.txt").write_text("one\n")
    subprocess.run(["git", "add", "f.txt"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "branch", "base"], cwd=path, check=True, capture_output=True)
    (path / "f.txt").write_text("two\n")
    subprocess.run(["git", "commit", "-qam", "head"], cwd=path, check=True, capture_output=True)
    return path


def env_for(tmp_path: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("ADVERSARIAL_", "REVIEW_", "BATCHED_REVIEW_"))}
    return {**env, "PWN": str(tmp_path / "pwned"), **extra}


def pipeline(repo: Path, *args: str, env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(PIPELINE), *args, "--repo", str(repo), "--base", "base"],
        capture_output=True, text=True, env=env, cwd=repo, timeout=180,
    )


@pytest.fixture
def gated(tmp_path):
    """A repository whose path and session scratch directory both carry NASTY, preflight passed."""
    repo = make_repo(tmp_path / NASTY / "repo")
    scratch = tmp_path / NASTY / "scratch"
    scratch.mkdir()
    env = env_for(tmp_path)
    pre = pipeline(repo, "preflight", "--full-suite", "off", "--scratch", str(scratch), env=env)
    assert pre.returncode == 0, pre.stderr
    return repo, scratch, env


@pytest.mark.parametrize("template", [QUOTED, ASSIGNED, UNQUOTED, STDOUT])
def test_the_pipeline_fills_quoted_and_unquoted_templates_under_any_path(tmp_path, gated, template):
    repo, scratch, env = gated
    run = pipeline(repo, "run", "sweep", "--scratch", str(scratch), "--timeout", "120",
                   "--agent-cmd", template, env=env)
    assert run.returncode == 0, run.stderr
    [artifact] = (repo / ".git" / "adversarial-pipeline" / "runs").glob("*/phase1-sweep.md")
    text = artifact.read_text()
    # The agent saw the real dossier path and the real checkout path, byte for byte.
    head = f"REVIEW-RAN: yes\nprompt={scratch}/"
    assert text.startswith(head), text
    run_dir, sep, checkout = text[len(head):].partition("/sweep-dossier.md\ncheckout=")
    assert sep and run_dir.startswith("run.") and "/" not in run_dir, text
    assert checkout.startswith(f"{scratch}/{run_dir}/") and checkout.endswith("\n"), text
    assert not (tmp_path / "pwned").exists(), "a path was executed as shell code"


def test_the_pipeline_refuses_a_single_quoted_placeholder_before_any_agent_runs(tmp_path, gated):
    repo, scratch, env = gated
    marker = tmp_path / "ran"
    run = pipeline(repo, "run", "sweep", "--scratch", str(scratch), "--timeout", "60",
                   "--agent-cmd", f"touch {marker}; cat '{{prompt_file}}'", env=env)
    assert run.returncode == 2, run.stderr
    assert "single quotes" in run.stderr
    assert not marker.exists()
    assert not list(scratch.rglob("sweep-dossier.md")), "the template was refused only after the run began"


def test_the_probe_fills_a_quoted_model_placeholder_as_one_word(tmp_path, gated):
    repo, scratch, env = gated
    seen = tmp_path / "probe-saw"
    model = "vendor/m o$d`e\"l;x"
    run = pipeline(repo, "run", "sweep", "--scratch", str(scratch), "--timeout", "120",
                   "--model", model, "--probe-cmd", f'printf %s "{{model}}" > "{seen}"',
                   "--agent-cmd", STDOUT, env=env)
    assert run.returncode == 0, run.stderr
    assert seen.read_text() == model


# The batched reviewer, end to end.

BATCH_VERDICT = "printf '### FILE: f.txt\\nNo substantive findings.\\n### FILE VERDICT: PASS\\n'"


@pytest.mark.parametrize("template", [
    f'cat "{{prompt_file}}" > /dev/null && {BATCH_VERDICT} > "{{output_file}}"',
    f'out="{{output_file}}"; cat < "{{prompt_file}}" > /dev/null && {BATCH_VERDICT} > "$out"',
    f"cat {{prompt_file}} > /dev/null && {BATCH_VERDICT} > {{output_file}}",
    f'cat "{{prompt_file}}" > /dev/null && {BATCH_VERDICT}',
])
def test_the_batched_reviewer_fills_quoted_and_unquoted_templates_under_any_path(tmp_path, template):
    repo = make_repo(tmp_path / "repo")
    tmpdir = tmp_path / NASTY
    tmpdir.mkdir()
    run = subprocess.run(
        ["bash", str(BATCHED), "--base", "base", "--name", "seat", "--agent-cmd", template],
        capture_output=True, text=True, cwd=repo, timeout=120, env=env_for(tmp_path, TMPDIR=str(tmpdir)),
    )
    assert run.returncode == 0, run.stderr
    report = (repo / ".git" / "batched-review" / "seat" / "report.md").read_text()
    assert "### VERDICT\nPASS" in report, report + run.stderr
    assert not (tmp_path / "pwned").exists(), "a path was executed as shell code"


def test_the_batched_reviewer_refuses_a_single_quoted_placeholder(tmp_path):
    repo = make_repo(tmp_path / "repo")
    run = subprocess.run(
        ["bash", str(BATCHED), "--base", "base", "--name", "seat", "--agent-cmd", "cat '{prompt_file}'"],
        capture_output=True, text=True, cwd=repo, timeout=60, env=env_for(tmp_path),
    )
    assert run.returncode == 2
    assert "single quotes" in run.stderr
    assert not (repo / ".git" / "batched-review" / "seat").exists()
