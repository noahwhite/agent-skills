"""Shared test support: expensive read-only state is built once per test session, not once per worker."""

import fcntl
import os
import shutil
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def build_once(tmp_path_factory, worker_id):
    """Return `build_once(name, build)`: the directory `build(directory)` filled, built at most once.

    Under pytest-xdist every worker has its own session, so a session-scoped fixture is built once
    per worker. This builds under the directory the workers share, behind a file lock, so the first
    worker to ask builds and the rest reuse. The directory is shared: treat it as read-only and give
    each test its own copy.
    """
    base = tmp_path_factory.getbasetemp()
    root = base if worker_id == "master" else base.parent
    shared = root / "build-once"
    shared.mkdir(exist_ok=True)

    def get(name: str, build) -> Path:
        target = shared / name
        done = shared / f"{name}.done"
        with open(shared / f"{name}.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not done.exists():
                if target.exists():
                    shutil.rmtree(target)
                target.mkdir()
                build(target)
                done.touch()
        return target

    return get


def pytest_collection_modifyitems(items):
    """Interleave the modules, so each xdist worker starts on a different module's tests.

    Workers receive consecutive runs of the collected order. In file order one worker gets all of a
    slow module and the others must steal from it; round-robin across modules spreads the slow tests
    from the start. The order is a pure function of the collected tests, so every worker agrees.
    """
    position: dict[str, int] = {}
    keyed = []
    for index, item in enumerate(items):
        module = item.nodeid.split("::", 1)[0]
        position[module] = position.get(module, -1) + 1
        keyed.append((position[module], index, item))
    keyed.sort(key=lambda entry: entry[:2])
    items[:] = [item for _, _, item in keyed]


# A test phase that runs longer than this fails: the suite stays fast only while no single test is slow.
# It is far above what any test needs here, so machine load does not trip it.
TEST_SECONDS_CEILING = float(os.environ.get("TEST_SECONDS_CEILING", "30"))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if call.when in ("setup", "call") and report.passed and call.duration > TEST_SECONDS_CEILING:
        report.outcome = "failed"
        report.longrepr = (
            f"{item.nodeid}: {call.when} took {call.duration:.1f} s, over the {TEST_SECONDS_CEILING:g} s ceiling. "
            "Share expensive setup, cover one behaviour per run, and never wait on real time "
            "(shared/engineering-practice.md, Test-driven development)."
        )
