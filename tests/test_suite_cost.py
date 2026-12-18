"""The suite's own cost guard: a test phase over the time ceiling fails, in tests/conftest.py."""

import os
import subprocess
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent


def test_a_test_over_the_time_ceiling_fails_and_a_fast_one_passes(tmp_path):
    (tmp_path / "test_sample.py").write_text(
        "import time\n"
        "def test_fast():\n    pass\n"
        "def test_slow():\n    time.sleep(0.3)\n"
    )
    env = dict(os.environ, TEST_SECONDS_CEILING="0.1", PYTHONPATH=str(TESTS))
    env.pop("PYTEST_ADDOPTS", None)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "conftest", "-p", "no:cacheprovider", "-rf", str(tmp_path)],
        cwd=tmp_path, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "1 failed, 1 passed" in result.stdout, result.stdout
    assert "FAILED test_sample.py::test_slow" in result.stdout, result.stdout
