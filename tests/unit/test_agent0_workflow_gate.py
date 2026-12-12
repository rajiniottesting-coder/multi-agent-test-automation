"""
The agent0_impact workflow's gate job installs only pyyaml, so it can read
agents.agent0_impact.enabled in seconds on every scheduled run, including the
many runs where Agent 0 is off. That holds only while the code it runs imports
nothing beyond pyyaml and the standard library. These tests run the gate's own
snippet, taken from the workflow file, with every other third-party import
blocked: a future import that would break the gate fails here, in CI, rather
than on the schedule.
"""
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "agent0_impact.yml"

_BLOCK_THIRD_PARTY = '''
import sys
ALLOWED = {"yaml", "core", "config"}
class _Block:
    def find_spec(self, name, path=None, target=None):
        top = name.split(".")[0]
        if top in sys.stdlib_module_names or top in ALLOWED or top.startswith("_"):
            return None
        raise ImportError(f"the gate job does not install {top!r} (imported as {name!r})")
sys.meta_path.insert(0, _Block())
'''


def _gate_run() -> str:
    jobs = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]
    return "\n".join(step.get("run", "") for step in jobs["gate"]["steps"])


def _gate_snippet(run: str) -> str:
    """The gate runs `qa job agent0-gate`: the framework's own command."""
    assert "python -m scripts.qa job agent0-gate" in run, "the gate's step changed - update this test"
    return ("import os, runpy\nsys.argv = ['scripts.qa', 'job', 'agent0-gate']\n"
            "try:\n    runpy.run_module('scripts.qa', run_name='__main__')\n"
            "except SystemExit as e:\n    assert not e.code, e.code\n"
            "print(open(os.environ['QA_OUTPUT_FILE']).read(), end='')")


def test_gate_installs_only_pyyaml():
    installs = re.findall(r"pip install ([^\n]+)", _gate_run())
    packages = {w for line in installs for w in line.split() if not w.startswith("-")}
    assert packages == {"pyyaml"}


def test_gate_snippet_runs_with_only_pyyaml_and_the_stdlib(tmp_path):
    """The gate job installs pyyaml only: `qa job agent0-gate` and the
    setting it reads import nothing else (the framework's own packages
    aside)."""
    import os
    code = _BLOCK_THIRD_PARTY.replace('ALLOWED = {"yaml", "core", "config"}',
                                      'ALLOWED = {"yaml", "core", "config", "scripts", '
                                      '"integrations"}') + _gate_snippet(_gate_run())
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("GITHUB_", "GITLAB_", "QA_")) and k not in ("TF_BUILD", "JENKINS_URL")}
    env["QA_OUTPUT_FILE"] = str(tmp_path / "out.env")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                         text=True, timeout=60, check=False, env=env)
    assert out.returncode == 0, out.stderr
    assert re.search(r"(^|\n)enabled=(true|false)\n$", out.stdout), out.stdout


def test_reconcile_has_one_ungated_job():
    """C7 must run while Agent 0 is off or in shadow mode (a person can hand
    over in phase C), and in exactly one place, so two concurrent runs can
    never count as the two scans that trigger an undo."""
    from core import job_runner as jr
    from scripts.qa_job import JOBS
    jobs = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]

    def runs(job):
        return "\n".join(step.get("run", "") for step in job["steps"])

    reconciling = {name for name, job in JOBS.items()
                   if any(argv and "scripts.impact_reconcile" in argv
                          for _, argv in jr.plan(job, "manual", {"story_key": "S-1"}))}
    assert reconciling == {"agent0-reconcile"}
    with_reconcile = [name for name, job in jobs.items() if "qa job agent0-reconcile" in runs(job)]
    assert with_reconcile == ["reconcile"]
    assert "needs" not in jobs["reconcile"] and "gate" not in jobs["reconcile"].get("if", "")
