"""SKL-142: the profile names the commit signing key and a vendored preflight checks it.

C1 is the schema key, C2 the preflight script and its vendoring.
Every script test runs in a hermetic environment: a temporary HOME, no global or system git config,
generated keys and, where a key can only sign through an agent, a test-owned ssh-agent; never the
runner's keys or git config. The keys are generated once for the whole session and only read. Git
config reaches the script through GIT_CONFIG_COUNT, which git reads as it reads a config file.

The script parses no key itself: git resolves user.signingkey and gpg.ssh.defaultKeyCommand. So the
tests cover each outcome the script reports (match, mismatch with the signer git used, unresolved)
through one of each way git can reach a key (private-key file, public-key file, literal and command
through the agent), not every key type and file format git supports. One key is not ed25519: the
script reads the signer from ssh-keygen's verdict line, which names the key type.
"""

import contextlib
import copy
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import jsonschema
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "profile" / "schema.json").read_text())
EXAMPLE = yaml.safe_load((ROOT / "profile" / "example.yaml").read_text())
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA)
SOURCE = ROOT / "shared" / "check-signing-key.sh"
VENDORED = ROOT / "skills" / "engineering-workflow" / "scripts" / "check-signing-key.sh"
MANIFEST = json.loads((ROOT / "skills.json").read_text())
VALID = "SHA256:Kj2Cb8r6b1YQ5hksGDH0FeiivWj1DZ8puXI8+IlN9l0"


# --- C1: the schema key --------------------------------------------------------------------


def with_key(value):
    profile = copy.deepcopy(EXAMPLE)
    profile["git"]["signing_key"] = value
    return profile


def test_the_schema_accepts_a_valid_fingerprint_and_a_profile_without_the_key():
    assert not list(VALIDATOR.iter_errors(EXAMPLE))
    assert not list(VALIDATOR.iter_errors(with_key(VALID)))
    profile = copy.deepcopy(EXAMPLE)
    del profile["git"]["signing_key"]
    assert not list(VALIDATOR.iter_errors(profile))


MALFORMED = {
    "empty": "",
    "whitespace": " ",
    "null": None,
    "prefix-only": "SHA256:",
    "short": VALID[:-1],
    "long": VALID + "A",
    "padded": VALID + "=",
    "leading-space": " " + VALID,
    "trailing-space": VALID + " ",
    "wrong-algorithm": "MD5:" + VALID[7:],
    "lowercase-prefix": "sha256:" + VALID[7:],
    "url-safe-alphabet": VALID.replace("Kj2C", "Kj2_"),
    "number": 42,
}


def test_the_schema_rejects_a_malformed_fingerprint():
    for name, value in MALFORMED.items():
        assert list(VALIDATOR.iter_errors(with_key(value))), name


def test_the_schema_and_the_script_accept_the_same_fingerprints():
    pattern = SCHEMA["properties"]["git"]["properties"]["signing_key"]["pattern"]
    assert f"pattern='{pattern}'" in SOURCE.read_text().splitlines()
    assert re.fullmatch(pattern, EXAMPLE["git"]["signing_key"])


# --- C2: the preflight script --------------------------------------------------------------


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60, **kw)


def keygen(path: Path, passphrase: str = "", kind: str = "ed25519") -> str:
    # One KDF round: the passphrase only has to make git unable to sign without asking.
    res = run(["ssh-keygen", "-q", "-t", kind, "-a", "1", "-N", passphrase, "-C", path.name, "-f", str(path)])
    assert res.returncode == 0, res.stderr
    return run(["ssh-keygen", "-E", "sha256", "-lf", str(path) + ".pub"]).stdout.split()[1]


def build_keys(home: Path) -> dict:
    ssh = home / ".ssh"
    ssh.mkdir(parents=True)
    fingerprints = {
        "a": keygen(ssh / "registered"),
        "b": keygen(ssh / "other"),
        "locked": keygen(ssh / "locked", "secret"),
        "ecdsa": keygen(ssh / "ecdsa", kind="ecdsa"),
    }
    # A public key with no private key beside it, and a private key whose .pub holds another key.
    lone = home / "lone"
    lone.mkdir()
    shutil.copyfile(ssh / "registered.pub", lone / "registered.pub")
    shutil.copyfile(ssh / "other.pub", lone / "other.pub")
    foreign = home / "foreign"
    foreign.mkdir()
    shutil.copyfile(ssh / "other", foreign / "priv")
    (foreign / "priv").chmod(0o600)
    shutil.copyfile(ssh / "registered.pub", foreign / "priv.pub")
    return fingerprints


@pytest.fixture(scope="session")
def keys(tmp_path_factory) -> SimpleNamespace:
    """Generated keys under a HOME no test writes to, built by the first xdist worker that asks."""
    if os.environ.get("PYTEST_XDIST_WORKER"):
        shared = tmp_path_factory.getbasetemp().parent / "signing-key"
    else:
        shared = tmp_path_factory.mktemp("signing-key")
    shared.mkdir(exist_ok=True)
    home, stored = shared / "home", shared / "fingerprints.json"
    with (shared / "lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not stored.exists():
            partial = shared / "fingerprints.json.tmp"
            partial.write_text(json.dumps(build_keys(home)))
            partial.replace(stored)
    fingerprints = json.loads(stored.read_text())
    ssh = home / ".ssh"
    return SimpleNamespace(
        home=home, a=ssh / "registered", b=ssh / "other", locked=ssh / "locked", lone=home / "lone",
        foreign=home / "foreign" / "priv", fp_a=fingerprints["a"], fp_b=fingerprints["b"],
        fp_locked=fingerprints["locked"], ecdsa=ssh / "ecdsa", fp_ecdsa=fingerprints["ecdsa"],
        pub_a=(ssh / "registered.pub").read_text().strip(), pub_b=(ssh / "other.pub").read_text().strip(),
    )


class Rig:
    """A repository of this test's own, the shared keys, and no agent until a test starts one."""

    def __init__(self, keys: SimpleNamespace, tmp_path: Path):
        self.keys, self.root = keys, tmp_path
        self.repo = tmp_path / "repo"
        self.tmp = tmp_path / "tmp"
        self.tmp.mkdir()
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(keys.home),
            "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "SSH_AUTH_SOCK": str(tmp_path / "no-agent.sock"),
            "TMPDIR": str(self.tmp),
            "LANG": "C",
        }
        res = run(["git", "init", "-q", "--template=", str(self.repo)], env=self.env)
        assert res.returncode == 0, res.stderr

    def configured(self, config: dict) -> dict:
        """The environment with config as git configuration; gpg.format is ssh unless config says otherwise."""
        config = {"gpg.format": "ssh", **config}
        pairs = [(key, value) for key, value in config.items() if value is not None]
        env = dict(self.env, GIT_CONFIG_COUNT=str(len(pairs)))
        for i, (key, value) in enumerate(pairs):
            env[f"GIT_CONFIG_KEY_{i}"] = key
            env[f"GIT_CONFIG_VALUE_{i}"] = value
        return env

    def check(self, *args, script=SOURCE, cwd=None, leaves_tmp_empty=True, env=None, **config):
        res = run(["bash", str(script), *args], env={**self.configured(config), **(env or {})}, cwd=cwd or self.repo)
        if leaves_tmp_empty:
            assert list(self.tmp.iterdir()) == [], "the script left something in TMPDIR"
        return res

    def git(self, *args):
        res = run(["git", "-C", str(self.repo), *args], env=self.env)
        assert res.returncode == 0, res.stderr
        return res.stdout

    def executable(self, name: str, body: str) -> str:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)
        return str(path)

    @contextlib.contextmanager
    def agent(self, *loaded: Path):
        """A test-owned ssh-agent holding the given keys, for as long as the block runs."""
        # A short path: unix socket names are limited to about 100 bytes.
        short = Path(tempfile.mkdtemp(prefix="skl142-"))
        sock = short / "agent.sock"
        agent = subprocess.Popen(["ssh-agent", "-D", "-a", str(sock)], env=self.env, stdout=subprocess.DEVNULL)
        try:
            wait_for(sock.exists, "the test ssh-agent did not start")
            self.env["SSH_AUTH_SOCK"] = str(sock)
            for key in loaded:
                res = run(["ssh-add", "-q", str(key)], env=self.env, stdin=subprocess.DEVNULL)
                assert res.returncode == 0, res.stderr
            yield
        finally:
            self.env["SSH_AUTH_SOCK"] = str(self.root / "no-agent.sock")
            agent.terminate()
            agent.wait(timeout=10)
            shutil.rmtree(short, ignore_errors=True)


@pytest.fixture
def rig(keys, tmp_path):
    return Rig(keys, tmp_path)


def wait_for(condition, message, seconds=20):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, message
        time.sleep(0.005)


def assert_ok(res):
    assert (res.returncode, res.stdout, res.stderr) == (0, "", ""), res


def assert_fails(res, expected, resolved, reason):
    """Exit 1, nothing on stdout, exactly one stderr line: the expected and resolved fingerprints and the reason."""
    assert (res.returncode, res.stdout) == (1, ""), res
    assert res.stderr.endswith("\n") and res.stderr.count("\n") == 1, res.stderr
    assert res.stderr.startswith(f"check-signing-key: expected {expected}, resolved {resolved}: "), res.stderr
    assert reason in res.stderr, res.stderr


def assert_leaks_nothing(rig, res):
    """No path, no private or public key body: fingerprints only."""
    keys = rig.keys
    assert str(rig.root) not in res.stderr and str(keys.home) not in res.stderr, res.stderr
    for key in (keys.a, keys.b, keys.locked):
        for line in key.read_text().splitlines():
            assert line.startswith("-----") or line not in res.stderr
    for pub in (keys.pub_a, keys.pub_b):
        assert pub.split()[1] not in res.stderr


def snapshot(rig):
    """Everything in the repository a preflight must leave alone: files, refs, index, objects."""
    files = {
        str(path.relative_to(rig.repo)): path.read_bytes() for path in sorted(rig.repo.rglob("*")) if path.is_file()
    }
    return files, rig.git("for-each-ref"), rig.git("count-objects", "-v"), rig.git("status", "--porcelain")


def test_a_private_key_file_signs_without_the_agent_and_the_repository_is_left_as_it_was(rig):
    """Match: exit 0 and silence. Mismatch: one line naming the key git signed with. The vendored copy
    does the same. Neither run leaves a commit, ref, object, index or work-tree change, nor a file in TMPDIR."""
    keys = rig.keys
    rig.git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "base")
    (rig.repo / "work").write_text("w")
    rig.git("add", "work")
    (rig.repo / "other").write_text("o")
    before = snapshot(rig)
    assert before[3] == "A  work\n?? other\n"
    config = {"user.signingkey": str(keys.a)}
    for script in (SOURCE, VENDORED):
        assert_ok(rig.check(keys.fp_a, script=script, **config))
        res = rig.check(keys.fp_b, script=script, **config)
        assert_fails(res, keys.fp_b, keys.fp_a, "mismatch")
        assert_leaks_nothing(rig, res)
    # A key of another type: the signer is read from the signature whatever the key type.
    assert_ok(rig.check(keys.fp_ecdsa, **{"user.signingkey": str(keys.ecdsa)}))
    assert snapshot(rig) == before
    assert rig.git("fsck", "--lost-found", "--no-dangling") == ""


def test_a_key_git_resolves_by_path_is_found_from_a_subdirectory(rig):
    """A public-key file with its private key beside it, a ~ path, and a path relative to the work-tree top."""
    keys = rig.keys
    sub = rig.repo / "deep" / "er"
    sub.mkdir(parents=True)
    shutil.copyfile(keys.b, rig.repo / "key")
    (rig.repo / "key").chmod(0o600)
    assert_ok(rig.check(keys.fp_a, **{"user.signingkey": str(keys.a) + ".pub"}))
    assert_ok(rig.check(keys.fp_a, cwd=sub, **{"user.signingkey": "~/.ssh/registered.pub"}))
    assert_ok(rig.check(keys.fp_b, cwd=sub, **{"user.signingkey": "key"}))
    assert_fails(rig.check(keys.fp_a, cwd=sub, **{"user.signingkey": "key"}), keys.fp_a, keys.fp_b, "mismatch")


def test_keys_that_sign_only_through_the_agent(rig):
    keys = rig.keys
    literal, bare = "key::" + keys.pub_a, keys.pub_a
    emit_a = rig.executable("emit-a", f"printf 'key::%s\\n' \"$(cat {keys.a}.pub)\"")
    emit_b = rig.executable("emit-b", f"printf 'key::%s\\n' \"$(cat {keys.b}.pub)\"")
    with rig.agent(keys.a):
        # Every way git reaches the loaded key a.
        for config in (
            {"user.signingkey": literal},
            {"user.signingkey": bare},
            {"user.signingkey": str(keys.lone / "registered.pub")},
            {"gpg.ssh.defaultKeyCommand": emit_a},
            {"gpg.ssh.defaultKeyCommand": "ssh-add -L"},
            {"user.signingkey": literal, "gpg.ssh.defaultKeyCommand": emit_b},
            # git takes the key from the .pub beside a private-key file: the signer is a, not the file's key.
            {"user.signingkey": str(keys.foreign)},
        ):
            assert_ok(rig.check(keys.fp_a, **config))
        res = rig.check(keys.fp_b, **{"user.signingkey": literal})
        assert_fails(res, keys.fp_b, keys.fp_a, "mismatch")
        # Key b is not loaded: named any of these ways, git cannot sign with it.
        for config in (
            {"user.signingkey": "key::" + keys.pub_b},
            {"user.signingkey": str(keys.lone / "other.pub")},
            {"gpg.ssh.defaultKeyCommand": emit_b},
            # An unresolvable user.signingkey does not fall back to the command.
            {"user.signingkey": "/nonexistent/key.pub", "gpg.ssh.defaultKeyCommand": emit_a},
        ):
            res = rig.check(keys.fp_b, **config)
            assert_fails(res, keys.fp_b, "unresolved", "ssh agent")
            assert_leaks_nothing(rig, res)
    # The same literal, once no agent holds the key.
    assert_fails(rig.check(keys.fp_a, **{"user.signingkey": literal}), keys.fp_a, "unresolved", "ssh agent")


UNRESOLVABLE = {
    "no key configured": {},
    "empty": {"user.signingkey": ""},
    "missing file": {"user.signingkey": "/nonexistent/key.pub"},
    "malformed literal": {"user.signingkey": "key::not a key"},
    "a directory": {"user.signingkey": "{root}"},
    "a failing command": {"gpg.ssh.defaultKeyCommand": "false"},
    "a command printing no key": {"gpg.ssh.defaultKeyCommand": "echo not-a-key"},
}


def test_a_key_git_cannot_resolve_is_unresolved_and_the_line_names_no_path_or_key(rig):
    for name, config in UNRESOLVABLE.items():
        config = {key: value.format(root=rig.root) for key, value in config.items()}
        res = rig.check(rig.keys.fp_a, **config)
        assert_fails(res, rig.keys.fp_a, "unresolved", "git cannot sign"), name
        assert_leaks_nothing(rig, res)


def test_an_encrypted_private_key_that_no_agent_holds_fails_without_prompting(rig):
    """The script answers the passphrase prompt itself, with a failing askpass, whatever the caller set."""
    keys = rig.keys
    marker = rig.root / "asked"
    askpass = rig.executable("askpass", f": > {marker}\necho secret")
    res = rig.check(
        keys.fp_locked, env={"SSH_ASKPASS": askpass, "SSH_ASKPASS_REQUIRE": "force"},
        **{"user.signingkey": str(keys.locked)},
    )
    assert_fails(res, keys.fp_locked, "unresolved", "git cannot sign")
    assert not marker.exists()


def test_a_gpg_format_other_than_ssh_fails(rig):
    for fmt in ("openpgp", "x509", None):
        res = rig.check(rig.keys.fp_a, **{"gpg.format": fmt, "user.signingkey": str(rig.keys.a)})
        assert_fails(res, rig.keys.fp_a, "unresolved", "gpg.format")


MALFORMED_ARGUMENTS = {
    "none": (),
    "empty": ("",),
    "space": (" ",),
    "short": ("SHA256:short",),
    "md5": ("MD5:" + "a" * 43,),
    "two": (VALID, VALID),
    "long": (VALID + "x",),
    "short-by-one": (VALID[:-1],),
}


def test_a_malformed_argument_fails_and_is_not_echoed(rig):
    for name, args in MALFORMED_ARGUMENTS.items():
        res = rig.check(*args, **{"user.signingkey": str(rig.keys.a)})
        assert_fails(res, "invalid", "unresolved", "argument"), name
        for arg in args:
            assert not arg.strip() or arg not in res.stderr, name


def test_setup_failures_print_one_line_each(rig):
    keys = rig.keys
    config = {"user.signingkey": str(keys.a)}
    outside = rig.check(keys.fp_a, cwd=rig.root, **config)
    assert_fails(outside, keys.fp_a, "unresolved", "git repository")
    no_tmp = rig.check(keys.fp_a, env={"TMPDIR": str(rig.root / "missing")}, **config)
    assert_fails(no_tmp, keys.fp_a, "unresolved", "temporary directory")
    assert_leaks_nothing(rig, no_tmp)


def test_a_failure_to_remove_the_temporary_directory_is_reported_once_never_as_success(rig):
    keys = rig.keys
    rig.executable("shim/rm", "exit 1")
    path = {"PATH": f"{rig.root / 'shim'}:{rig.env['PATH']}"}
    config = {"user.signingkey": str(keys.a)}
    matched = rig.check(keys.fp_a, env=path, leaves_tmp_empty=False, **config)
    assert_fails(matched, keys.fp_a, keys.fp_a, "temporary directory")
    mismatched = rig.check(keys.fp_b, env=path, leaves_tmp_empty=False, **config)
    assert_fails(mismatched, keys.fp_b, keys.fp_a, "temporary directory")


# bash cannot trap a signal that was ignored when it started, so a suite launched with SIGHUP, SIGINT or SIGTERM
# ignored (under nohup, or by a runner that ignores SIGHUP) would otherwise hang the interrupt tests until they time
# out. This launcher resets them, and SIGPIPE and SIGXFSZ, which Python itself ignores at startup, then execs its
# arguments in the same process, so the script keeps the launcher's pid and no Python runs between fork and exec.
WITH_DEFAULT_SIGNALS = [
    sys.executable,
    "-I",
    "-c",
    "import os, signal, sys\n"
    "for name in ('SIGHUP', 'SIGINT', 'SIGTERM', 'SIGPIPE', 'SIGXFSZ'):\n"
    "    signal.signal(getattr(signal, name), signal.SIG_DFL)\n"
    "os.execvp(sys.argv[1], sys.argv[1:])",
]
SIGNALS = [signal.SIGTERM, signal.SIGHUP, signal.SIGINT]


def start(rig, name, env, **config):
    """The script in its own session with its own TMPDIR, so several can run side by side."""
    tmp = rig.root / f"tmp-{name}"
    tmp.mkdir()
    proc = subprocess.Popen(
        [*WITH_DEFAULT_SIGNALS, "bash", str(SOURCE), rig.keys.fp_a],
        env={**rig.configured(config), **env, "TMPDIR": str(tmp)},
        cwd=rig.repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True,
    )
    return SimpleNamespace(name=name, proc=proc, tmp=tmp)


def send(run_, sig, to_group):
    if to_group:
        os.killpg(run_.proc.pid, sig)
    else:
        run_.proc.send_signal(sig)


def finish(runs):
    try:
        for run_ in runs:
            run_.out, run_.err = run_.proc.communicate(timeout=15)
    finally:
        for run_ in runs:
            if run_.proc.poll() is None:
                os.killpg(run_.proc.pid, signal.SIGKILL)


def test_an_interrupted_run_stops_the_signer_removes_its_temporary_directory_and_prints_one_line(rig):
    """Each signal to the shell, and SIGINT to the whole process group, while the signing program
    git was told to use (gpg.ssh.program) hangs."""
    variants = [(sig, False) for sig in SIGNALS] + [(signal.SIGINT, True)]
    runs = []
    for i, (sig, to_group) in enumerate(variants):
        started, pidfile = rig.root / f"started-{i}", rig.root / f"signer-{i}.pid"
        program = rig.executable(f"slow-sign-{i}", f"echo $$ > {pidfile}\n: > {started}\nexec sleep 300")
        run_ = start(rig, str(i), {}, **{"gpg.ssh.program": program, "user.signingkey": str(rig.keys.a)})
        run_.started, run_.pidfile, run_.sig, run_.to_group = started, pidfile, sig, to_group
        runs.append(run_)
    try:
        for run_ in runs:
            wait_for(run_.started.exists, "the signing program never started")
            send(run_, run_.sig, run_.to_group)
    finally:
        finish(runs)
    for run_ in runs:
        assert (run_.proc.returncode, run_.out) == (1, ""), run_.name
        assert run_.err.count("\n") == 1, run_.err
        assert run_.err.startswith(f"check-signing-key: expected {rig.keys.fp_a}, resolved unresolved: "), run_.err
        assert list(run_.tmp.iterdir()) == [], run_.name
        signer = int(run_.pidfile.read_text())

        def signer_is_gone(pid=signer):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            return False

        wait_for(signer_is_gone, "the signer is still running")


def test_a_signal_during_cleanup_cannot_skip_the_removal_or_the_single_line(rig):
    """The rm of each run waits until the test has sent the signal, so the signal always arrives
    during cleanup; the run had already succeeded, so cleanup finishes silently with exit 0."""
    runs = []
    for i, (sig, to_group) in enumerate([(sig, to_group) for sig in SIGNALS for to_group in (False, True)]):
        marker, go = rig.root / f"rm-started-{i}", rig.root / f"go-{i}"
        rig.executable(
            f"shim-{i}/rm", f": > {marker}\nwhile [ ! -e {go} ]; do sleep 0.01; done\nexec /bin/rm \"$@\""
        )
        path = {"PATH": f"{rig.root / f'shim-{i}'}:{rig.env['PATH']}"}
        run_ = start(rig, str(i), path, **{"user.signingkey": str(rig.keys.a)})
        run_.marker, run_.go, run_.sig, run_.to_group = marker, go, sig, to_group
        runs.append(run_)
    try:
        for run_ in runs:
            wait_for(run_.marker.exists, "cleanup never started")
            send(run_, run_.sig, run_.to_group)
            run_.go.write_text("")
    finally:
        for run_ in runs:
            run_.go.write_text("")
        finish(runs)
    for run_ in runs:
        assert (run_.proc.returncode, run_.out, run_.err) == (0, "", ""), run_.name
        assert list(run_.tmp.iterdir()) == [], run_.name


# --- C2: vendoring ---------------------------------------------------------------------------


def receivers():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import vendor_shared
    finally:
        sys.path.pop(0)
    return sorted(
        skill
        for skill, caps in MANIFEST["skills"].items()
        if "github" in vendor_shared.closure(vendor_shared.ALWAYS + caps)
    )


def test_exactly_the_skills_that_receive_github_receive_the_script():
    with_script = sorted(skill for skill, names in MANIFEST["executables"].items() if "check-signing-key.sh" in names)
    assert with_script == receivers() and with_script
    for skill in with_script:
        assert (ROOT / "skills" / skill / "references" / "github.md").is_file()


def test_each_vendored_copy_is_the_header_plus_the_source_and_not_executable():
    header = (
        b"# GENERATED from shared/check-signing-key.sh by scripts/vendor_shared.py. "
        b"Edit the source, then rerun the script.\n"
    )
    assert VENDORED.parent.parent.name in receivers()
    for skill in receivers():
        copy_path = ROOT / "skills" / skill / "scripts" / "check-signing-key.sh"
        assert copy_path.read_bytes() == header + SOURCE.read_bytes(), skill
        assert not copy_path.stat().st_mode & 0o111, skill
