"""
Agent 4's unit gate runs the framework's unit tests on every CPU of the runner.

Run one after another, the suite had grown to over seven minutes locally and
nearly six in CI. Parallel workers (pytest-xdist) are only safe if two things
hold, and these tests hold them:
  - the gate's command really asks for workers, and the plugin is installed;
  - the no-skip gate (tests/unit/conftest.py) still fails the run when a
    worker skips a test - each worker is its own process, so a gate that only
    looked inside one process could see none of the skips.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from core import yaml_io

ROOT = Path(__file__).resolve().parents[2]


def _unit_step() -> dict:
    wf = yaml_io.load_file(ROOT / ".github" / "workflows" / "agent4_runner.yml")
    return next(s for s in wf["jobs"]["test"]["steps"]
                if s.get("name") == "Framework self-test (unit tests)")


def test_the_gate_runs_on_every_cpu_and_lists_its_slowest_tests():
    run = _unit_step()["run"]
    assert "-n auto" in run
    assert "--durations=" in run
    assert "--junit-xml=reports/junit-unit.xml" in run, "Agent 5 still reads this file"
    pins = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "pytest-xdist==" in pins


def test_the_no_skip_gate_holds_with_parallel_workers(tmp_path):
    """One run, two workers: an unexplained skip fails it, a project-state
    skip in the same run is still accepted."""
    pytest.importorskip("xdist", reason="pytest-xdist is in requirements.txt")
    shutil.copy(ROOT / "tests" / "unit" / "conftest.py", tmp_path / "conftest.py")
    (tmp_path / "test_sample.py").write_text(
        "import pytest\n"
        "def test_missing_tool():\n    pytest.skip('a tool this test needs is missing')\n"
        "def test_fresh_project():\n    pytest.skip('no page objects committed yet')\n"
        "def test_passes():\n    pass\n"
        "def test_also_passes():\n    pass\n",
        encoding="utf-8")
    env = {**os.environ, "UNIT_TESTS_NO_SKIPS": "1", "UNIT_TESTS_BROWSER": "true"}
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-n", "2", "-q", "-p", "no:cacheprovider",
         "--rootdir", str(tmp_path), str(tmp_path)],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    out = done.stdout + done.stderr
    assert done.returncode == 1, out[-3000:]
    gate = out[out.index("skipped in CI"):]
    assert "test_missing_tool" in gate
    assert "test_fresh_project" not in gate
