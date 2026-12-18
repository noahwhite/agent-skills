"""SKL-124: the pre-PR gate's run-metrics record, where it is executable.

The session driving the gate records one row per launch with shell commands the pipeline skill
documents, and decides whether a `run <phase>` launch launched anything from two signals the
pipeline script gives it: the phase's `reuse:` line and the freshness of the phase's agent log.

Two things are tested here:
- the documented commands themselves (the stamp, the provisional completion record and its
  read-back, the freshness check), run exactly as SKILL.md writes them;
- the script side of the non-launch rule: for each way a `run` launch can end, whether the agent
  log the rule reads is fresh, stale or absent.

Composing the summary from the record is the session's work, not a script's, so it has no test.
"""

import os
import re
import shlex
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "adversarial-review-pipeline" / "scripts" / "run-adversarial-pipeline.sh"
SKILL = ROOT / "skills" / "adversarial-review-pipeline" / "SKILL.md"

# The documented timestamp command: epoch seconds.nanoseconds.
STAMP = """python3 -c 'import time; n=time.time_ns(); print(f"{n//10**9}.{n%10**9:09d}")'"""
# The documented freshness check: fresh when the agent log exists and its modification time, at
# nanosecond resolution, is at or after the row's start stamp.
FRESHNESS_SCRIPT = 'import os,sys; p,s=sys.argv[1],sys.argv[2]; a,b=s.split("."); print("fresh" if os.path.exists(p) and os.stat(p).st_mtime_ns >= int(a)*10**9+int(b) else "stale")'
# The documented read-back of the stamp a `run` launch's wrapper held in its provisional record.
HELD_STAMP = """awk '$1 == "pending" && substr($0, length($1) + length($2) + 3) == ENVIRON["ROW_LABEL"] { print $2; exit }'"""
# The documented tail of the capture wrapper, after `<launch command>; `.
WRAPPER_TAIL = """rc=$?; printf 'pending %s %s\\n' "$(STAMP)" '<row label>' >> '<metrics file>'; (exit "$rc")""".replace(
    "STAMP", STAMP)
STAMP_SHAPE = re.compile(r"[0-9]+\.[0-9]{9}")


def test_the_commands_run_here_are_the_ones_the_skill_documents() -> None:
    """Every test below runs these constants, so they must be the text the skill tells a session to run."""
    text = SKILL.read_text()
    for command in (
        f"printf 'start %s %s\\t%s\\t%s\\t%s\\n' \"$({STAMP})\" '<row label>' '<runtime>' '<model>' '<effort>' >> '<metrics file>'",
        f"printf 'end %s %s\\t%s\\t%s\\n' \"$({STAMP})\" '<row label>' '<tokens>' '<tool calls>' >> '<metrics file>'",
        WRAPPER_TAIL,
        f"stamp=$(ROW_LABEL='<row label>' {HELD_STAMP} '<metrics file>' 2>/dev/null); [ -n \"$stamp\" ] || stamp=$({STAMP}); "
        "printf 'end %s %s\\t%s\\t%s\\n' \"$stamp\" '<row label>' '<tokens>' '<tool calls>' >> '<metrics file>'",
        f"stamp=$(ROW_LABEL='<row label>' {HELD_STAMP} '<metrics file>' 2>/dev/null); [ -n \"$stamp\" ] || stamp=$({STAMP}); "
        "printf 'drop %s %s\\n' \"$stamp\" '<row label>' >> '<metrics file>'",
        "python3 -c '" + FRESHNESS_SCRIPT + "' '<agent log>' '<row start stamp>'",
    ):
        assert command in text, f"SKILL.md no longer documents: {command}"


# --- the documented record commands, with their placeholders filled -----------------------------------


def sh(command: str, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", command], capture_output=True, text=True, env={**os.environ, **env})


def record_start(metrics: Path, label: str, runtime: str, model: str, effort: str) -> None:
    done = sh(
        f"printf 'start %s %s\\t%s\\t%s\\t%s\\n' \"$({STAMP})\" {shlex.quote(label)} "
        f"{shlex.quote(runtime)} {shlex.quote(model)} {shlex.quote(effort)} >> {shlex.quote(str(metrics))}"
    )
    assert done.returncode == 0, done.stderr


def record_end(metrics: Path, label: str, tokens: str, calls: str) -> None:
    done = sh(
        f"printf 'end %s %s\\t%s\\t%s\\n' \"$({STAMP})\" {shlex.quote(label)} "
        f"{shlex.quote(tokens)} {shlex.quote(calls)} >> {shlex.quote(str(metrics))}"
    )
    assert done.returncode == 0, done.stderr


def wrapped(metrics: Path, label: str, launch: str) -> subprocess.CompletedProcess:
    """The documented capture wrapper around ``launch``."""
    tail = WRAPPER_TAIL.replace("'<row label>'", shlex.quote(label)).replace(
        "'<metrics file>'", shlex.quote(str(metrics)))
    return sh(f"{launch}; {tail}")


def close_from_held_stamp(metrics: Path, label: str, kind: str) -> None:
    """The documented `end` or `drop` line of a `run` launch: the held stamp, or a fresh one if none."""
    fields = "'not reported' 'not reported'" if kind == "end" else ""
    form = "'end %s %s\\t%s\\t%s\\n'" if kind == "end" else "'drop %s %s\\n'"
    done = sh(
        f"stamp=$(ROW_LABEL={shlex.quote(label)} {HELD_STAMP} {shlex.quote(str(metrics))} 2>/dev/null); "
        f"[ -n \"$stamp\" ] || stamp=$({STAMP}); "
        f"printf {form} \"$stamp\" {shlex.quote(label)} {fields} >> {shlex.quote(str(metrics))}"
    )
    assert done.returncode == 0, done.stderr


def parse_record(path: Path) -> list[tuple[str, str, str, list[str]]]:
    """The metrics file as (kind, stamp, label, fields) tuples, in recorded order."""
    rows = []
    for line in path.read_text().splitlines():
        head, _, tail = line.partition("\t")
        kind, stamp, label = head.split(" ", 2)
        rows.append((kind, stamp, label, tail.split("\t") if tail else []))
    return rows


def stamps(path: Path, kind: str, label: str) -> list[str]:
    return [stamp for row_kind, stamp, row_label, _ in parse_record(path) if (row_kind, row_label) == (kind, label)]


def nanoseconds(stamp: str) -> int:
    whole, _, frac = stamp.partition(".")
    return int(whole) * 10**9 + int(frac)


def test_the_start_and_end_commands_write_one_parseable_line_each(tmp_path) -> None:
    """A label with a space and a slash, and values with a space, come back field for field, and
    the two stamps are epoch seconds with nine fractional digits, the end not before the start."""
    metrics = tmp_path / "metrics.1"
    record_start(metrics, "hunt 1/2", "claude-code", "test/hunter", "not set")
    record_end(metrics, "hunt 1/2", "not reported", "1200")
    (start_kind, start, start_label, seat), (end_kind, end, end_label, figures) = parse_record(metrics)
    assert (start_kind, start_label, seat) == ("start", "hunt 1/2", ["claude-code", "test/hunter", "not set"])
    assert (end_kind, end_label, figures) == ("end", "hunt 1/2", ["not reported", "1200"])
    assert STAMP_SHAPE.fullmatch(start) and STAMP_SHAPE.fullmatch(end), (start, end)
    assert nanoseconds(end) >= nanoseconds(start)
    assert abs(nanoseconds(start) - time.time_ns()) < 3600 * 10**9, "the stamp is not the current epoch time"


@pytest.mark.parametrize("kind", ["end", "drop"])
def test_the_wrapper_keeps_the_launch_s_exit_status_and_its_stamp_closes_the_row(tmp_path, kind) -> None:
    """The wrapper exits with the launch's own status after holding a stamp keyed by the row
    label, and the end or drop line then carries that held stamp, not one taken later. The label
    carries a backslash: it reaches awk through the environment, which keeps it verbatim, where an
    awk assignment operand would process the escape and miss the record."""
    metrics = tmp_path / "metrics.1"
    label = "hunt\\1 (re-gate)"
    # An earlier row's provisional record must not be the one read back.
    assert wrapped(metrics, "sweep", "true").returncode == 0
    assert wrapped(metrics, label, "(exit 7)").returncode == 7
    held = stamps(metrics, "pending", label)
    assert len(held) == 1 and STAMP_SHAPE.fullmatch(held[0]), held
    assert held != stamps(metrics, "pending", "sweep")
    close_from_held_stamp(metrics, label, kind)
    assert stamps(metrics, kind, label) == held


@pytest.mark.parametrize("kind", ["end", "drop"])
def test_a_missing_provisional_record_recovers_to_a_fresh_stamp(tmp_path, kind) -> None:
    """The wrapper was killed before it held a stamp: the guarded command writes a fresh stamp,
    never an empty one, and never another row's."""
    metrics = tmp_path / "metrics.1"
    assert wrapped(metrics, "sweep", "true").returncode == 0
    close_from_held_stamp(metrics, "hunt", kind)
    (written,) = stamps(metrics, kind, "hunt")
    (other,) = stamps(metrics, "pending", "sweep")
    assert STAMP_SHAPE.fullmatch(written), repr(written)
    assert nanoseconds(written) > nanoseconds(other)


def freshness(log: Path, start_stamp: str) -> str:
    """The documented freshness check, run as documented; it prints fresh or stale."""
    result = subprocess.run(["python3", "-c", FRESHNESS_SCRIPT, str(log), start_stamp],
                            capture_output=True, text=True, check=True)
    return result.stdout.strip()


def test_the_freshness_check_is_at_or_after_at_nanosecond_resolution(tmp_path) -> None:
    log = tmp_path / "sweep-agent.err"
    log.write_text("from an earlier attempt\n")
    start_ns = 1_700_000_000_123_456_789
    stamp = f"{start_ns // 10**9}.{start_ns % 10**9:09d}"
    os.utime(log, ns=(start_ns, start_ns))
    if os.stat(log).st_mtime_ns != start_ns:
        pytest.skip("this filesystem does not keep nanosecond modification times")
    assert freshness(log, stamp) == "fresh"
    os.utime(log, ns=(start_ns - 1, start_ns - 1))
    assert freshness(log, stamp) == "stale"
    log.unlink()
    assert freshness(log, stamp) == "stale"


# --- the script side of the non-launch rule -------------------------------------------------------------

REPORT = '{ printf "REVIEW-RAN: yes\\nsweep ok\\n"; } > {output_file}'


def deterministic_env(tmp_path: Path) -> dict[str, str]:
    """No ambient git or gate state, an empty home and a private TMPDIR."""
    env = {k: v for k, v in os.environ.items()
           if k != "AGENT_SKILLS_PROFILE" and not k.startswith(("ADVERSARIAL_", "GIT_"))}
    for name in ("runtime-tmp", "home"):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    env.update({
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_ATTR_NOSYSTEM": "1",
        "TMPDIR": str(tmp_path / "runtime-tmp"),
        "HOME": str(tmp_path / "home"),
    })
    return env


def git(repo: Path, env: dict[str, str], *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, env=env)


@pytest.fixture(scope="module")
def repo_template(tmp_path_factory) -> Path:
    """One committed repository per worker; every test works on its own copy, never on this one."""
    base = tmp_path_factory.mktemp("metrics-template")
    env = deterministic_env(base)
    repo = base / "repo"
    repo.mkdir()
    git(repo, env, "init", "-q", "--initial-branch=main", "--template=")
    for key, value in (("core.autocrlf", "false"), ("commit.gpgsign", "false"),
                       ("user.email", "agent-skills@example.com"), ("user.name", "agent-skills")):
        git(repo, env, "config", key, value)
    (repo / "tracked.txt").write_text("one\n")
    git(repo, env, "add", "tracked.txt")
    git(repo, env, "commit", "-qm", "init")
    return repo


@pytest.fixture
def gate(tmp_path, repo_template):
    """A throwaway repository and the per-pass --scratch subdirectory of a session scratch."""
    repo = tmp_path / "repo"
    shutil.copytree(repo_template, repo, symlinks=True)
    scratch = tmp_path / "session-scratch" / "gate.1"
    scratch.mkdir(parents=True)
    return SimpleNamespace(repo=repo, scratch=scratch, env=deterministic_env(tmp_path), tmp=tmp_path)


def run_script(g, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(SCRIPT), *args, "--repo", str(g.repo), "--base", "HEAD"],
        capture_output=True, text=True, env=g.env, cwd=str(ROOT), timeout=120,
    )


def preflight(g) -> None:
    result = run_script(g, "preflight", "--full-suite", "off", "--scratch", str(g.scratch))
    assert result.returncode == 0, result.stdout + result.stderr


def listed_paths(g) -> dict[str, Path]:
    listed = run_script(g, "paths")
    assert listed.returncode == 0, listed.stdout + listed.stderr
    return {name: Path(path) for name, _, path in (line.partition(" ") for line in listed.stdout.splitlines())
            if path.startswith("/")}


def launch(g, phase: str, *extra: str) -> SimpleNamespace:
    """One `run <phase>` launch with the row's start stamp taken immediately before it."""
    now = time.time_ns()
    start = f"{now // 10**9}.{now % 10**9:09d}"  # what the documented stamp command prints
    result = run_script(g, "run", phase, "--scratch", str(g.scratch), "--model", "test/model", *extra)
    return SimpleNamespace(result=result, start=start, code=result.returncode,
                           output=result.stdout + result.stderr)


def launched(attempt: SimpleNamespace, log: Path) -> bool:
    """The documented non-launch rule: a `run` launch launched nothing when it exits 0 on its own
    reuse hit line, or exits non-zero while the phase's agent log is absent or stale."""
    reuse = [line for line in attempt.result.stderr.splitlines() if line.startswith("reuse:")]
    if attempt.code == 0:
        return not (reuse and re.fullmatch(r"reuse: hit \S+ from run \S+", reuse[0]))
    return freshness(log, attempt.start) == "fresh"


def test_a_failed_sweep_launch_leaves_a_fresh_agent_log_and_a_refusal_leaves_it_stale(gate) -> None:
    """Every way a sweep launch fails after its agent started keeps a fresh `sweep-agent.err`
    (the agent failed: 15; it changed the primary checkout: 18; a predecessor input changed while
    it ran: 13), and every refusal before the agent starts leaves the earlier attempt's log
    standing and stale (a usage error: 2; a predecessor no longer accepted: 13). The exit code
    alone cannot tell the two 13s apart; the log's freshness does."""
    g = gate
    preflight(g)
    paths = listed_paths(g)
    log = paths["run"] / "sweep-agent.err"
    marker = g.tmp / "agent-started"
    report = f": > {shlex.quote(str(marker))}; {REPORT}"

    assert not log.exists()
    failed = launch(g, "sweep", "--agent-cmd", f'{report}; exit 7')
    assert failed.code == 15, failed.output
    assert marker.exists() and launched(failed, log)

    marker.unlink()
    tracked = g.repo / "tracked.txt"
    dirtied = launch(g, "sweep", "--agent-cmd", f"{report}; echo dirty >> {shlex.quote(str(tracked))}")
    assert dirtied.code == 18, dirtied.output
    assert marker.exists() and launched(dirtied, log)
    tracked.write_text("one\n")  # the later launches start from the committed tree again

    marker.unlink()
    usage = launch(g, "sweep")  # no --agent-cmd
    assert usage.code == 2, usage.output
    assert log.exists(), "the refusal removed the earlier attempt's agent log"
    assert not marker.exists() and not launched(usage, log)

    tampering = launch(
        g, "sweep", "--agent-cmd", f"{report}; echo tampered >> {shlex.quote(str(paths['preflight']))}")
    assert tampering.code == 13, tampering.output
    assert marker.exists() and launched(tampering, log)

    marker.unlink()
    refused = launch(g, "sweep", "--agent-cmd", report)  # the preflight artifact is no longer accepted
    assert refused.code == 13, refused.output
    assert log.exists(), "the refusal removed the earlier attempt's agent log"
    assert not marker.exists() and not launched(refused, log)


def test_a_dossier_refusal_leaves_no_agent_log(gate) -> None:
    """A checklist that is a directory refuses the sweep dossier (exit 22) before any agent
    starts: no agent log exists, so the launch launched nothing."""
    g = gate
    checklist = g.repo / ".agent-skills" / "review-checklist.txt"
    checklist.mkdir(parents=True)
    (checklist / "items.txt").write_text("- item one\n")
    git(g.repo, g.env, "add", ".agent-skills")
    git(g.repo, g.env, "commit", "-qm", "a checklist directory")
    preflight(g)
    marker = g.tmp / "agent-started"
    refused = launch(g, "sweep", "--agent-cmd", f": > {shlex.quote(str(marker))}; {REPORT}")
    assert refused.code == 22, refused.output
    log = listed_paths(g)["run"] / "sweep-agent.err"
    assert not marker.exists() and not log.exists()
    assert not launched(refused, log)
