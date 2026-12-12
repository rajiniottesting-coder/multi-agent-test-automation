"""Unit-test isolation from a project's own gates (Group B).

A project turns on gates in config.yaml that decide whether a story may be
worked on at all: R1 readiness (`agents.agent1_analyst.readiness`) and R5
approvers (`agents.agent2_coder.approver_groups` / `approvers`). Those are the
project's choices, read from the shipped config - and the sandbox stories the
other unit tests drive (no acceptance-criteria list, no approval history)
would be refused by them, so tests of drafting, coding and budgets would be
testing the project's gates instead. The same holds for X4's deployment
signal (`deployment.enabled`): on, a hand-over labels the story and the
triage asks which stories wait - the other tests would be testing that. And
S1's navigation guard (the project's base URL host): the navigate() tests use
stand-in hosts. And D3's bug flow: stand-in trackers know stories only.

So every unit test runs with those gates off, unless it is marked
`gates_on`; the gates' own tests call them with the settings they need.
"""
from __future__ import annotations

import pytest

_GATE_KEYS = {"agent1_analyst": ("readiness",),
              "agent2_coder": ("approver_groups", "approvers")}


@pytest.fixture(autouse=True)
def _never_the_live_browser_suite(monkeypatch):
    """A unit test must never start the project's real browser suite
    (pytest over tests/step_defs in this repository) - it drives the live
    application for minutes. 10 Dec 2026: a test patched subprocess.run after
    the function under test had already bound it, and every unit gate since
    ran the whole E2E inside it (23 minutes in Firefox and WebKit). Collecting
    (--collect-only) or a copy in a temporary folder is fine."""
    import subprocess
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    real = subprocess.Popen.__init__

    def guarded(self, args, *a, **k):
        cmd = [str(x) for x in (args if isinstance(args, (list, tuple)) else [args])]
        cwd = Path(k.get("cwd") or Path.cwd()).resolve()
        if ("pytest" in " ".join(cmd) and any(c.rstrip("/").endswith("tests/step_defs") for c in cmd)
                and "--collect-only" not in cmd and cwd == root):
            raise AssertionError(f"a unit test started the live browser suite: {' '.join(cmd)}")
        real(self, args, *a, **k)
    monkeypatch.setattr(subprocess.Popen, "__init__", guarded)


@pytest.fixture(autouse=True)
def _not_the_jobs_framework_location(monkeypatch):
    """The CI job that runs this suite exports where the framework's code is
    (.github/actions/qa-framework: QA_FRAMEWORK_ROOT, QA_FRAMEWORK_SELF); a
    unit test sets them itself when it needs them, so a run in CI and one on
    a laptop see the same (10 Dec 2026: qa_project's PYTHONPATH test failed in
    CI only)."""
    for name in ("QA_FRAMEWORK_ROOT", "QA_FRAMEWORK_SELF"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _not_a_step_of_the_jobs_runner(monkeypatch):
    """`qa job` runs this suite as one of its steps, so the step's output and
    environment files, the job's status and the role tokens are in its
    environment (core/job_runner.RUNNER_VARS). A test that checks what a script
    hands on reads its own channel (GITHUB_OUTPUT, QA_OUTPUT_FILE); left set,
    ci_env would write to the runner's file instead (12 Dec 2026: 17 tests
    failed in CI only, PR #721)."""
    try:
        from core.job_runner import RUNNER_VARS
    except Exception:                                              # noqa: BLE001
        return
    for name in RUNNER_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _project_gates_off(request, monkeypatch):
    if request.node.get_closest_marker("gates_on"):
        return
    import importlib
    for module, keys in (("agents.agent1_analyst", _GATE_KEYS["agent1_analyst"]),
                         ("agents.agent2_coder", _GATE_KEYS["agent2_coder"])):
        try:
            mod = importlib.import_module(module)
        except Exception:                                          # noqa: BLE001
            continue
        real = mod.load_agent_config

        def without(*args, _real=real, _keys=keys, **kwargs):
            cfg = _real(*args, **kwargs)
            return {k: v for k, v in cfg.items() if k not in _keys}
        monkeypatch.setattr(mod, "load_agent_config", without)


@pytest.fixture(autouse=True)
def _deployment_signal_off(request, monkeypatch):
    if request.node.get_closest_marker("gates_on"):
        return
    try:
        from core import deployment
    except Exception:                                              # noqa: BLE001
        return
    real = deployment.settings

    def off():
        return {**real(), "enabled": False}
    monkeypatch.setattr(deployment, "settings", off)


@pytest.fixture(autouse=True)
def _bug_flow_off(request, monkeypatch):
    """D3's bug flow widens every story selection to bugs and makes a bug own
    test cases: the other tests' stand-in trackers know stories only. Off,
    unless marked `gates_on`; its own tests pass the settings they need."""
    if request.node.get_closest_marker("gates_on"):
        return
    try:
        from core import bug_flow
    except Exception:                                              # noqa: BLE001
        return
    real = bug_flow.settings

    def off():
        return {**real(), "enabled": False}
    monkeypatch.setattr(bug_flow, "settings", off)


@pytest.fixture(autouse=True)
def _navigation_hosts_open(request, monkeypatch):
    """S1's navigation guard reads the project's base URL: the browser tests
    of navigate() use stand-in hosts (`https://app.test/...`), so they would be
    testing the project's host instead. Off, unless marked `gates_on`."""
    if request.node.get_closest_marker("gates_on"):
        return
    try:
        from pages.base_page import BasePage
    except Exception:                                              # noqa: BLE001
        return
    monkeypatch.setattr(BasePage, "_NAV_HOSTS_CACHE", ())


@pytest.hookimpl(tryfirst=True)
def pytest_pycollect_makeitem(collector, name, obj):
    """Only a class a test module DEFINES is a test class. A model imported
    into it whose name starts with Test (TestCase, TestStep, TestResult in
    core/schemas.py) is not one - pytest warned about each on every run - and
    a test class imported from another test module would run twice."""
    if isinstance(obj, type) and name.startswith("Test") and \
            getattr(obj, "__module__", None) != getattr(collector.obj, "__name__", None):
        return []
    return None


# ── no unexplained skip in CI ──────────────────────────────────────────────
#
# A test that skips in CI tests nothing, and a skip nobody reads stays for
# good: 14 Nov 2026, four PDF/chart tests and the workflow lint had never run
# in Agent 4's gate (their packages were installed by the Reports job only).
# With UNIT_TESTS_NO_SKIPS set (Agent 4's unit gate), the run fails on a skip
# unless it is:
#   - a project-state skip: what a fresh project has not got yet ("no page
#     objects committed yet", "... in this checkout") - the framework's own
#     tests of a project's content, deliberately skipped until it has some;
#   - a browser skip in a job that installed no browser on purpose
#     (UNIT_TESTS_BROWSER is not "true").
import os as _os
import re as _re

_PROJECT_STATE = _re.compile(
    r"in this checkout|committed yet|no inventory|configured yet|declares no|"
    r"this application declares|no GUIDE", _re.I)
_BROWSER = _re.compile(r"no browser", _re.I)
_SKIPS: list = []


def _skip_reason(report) -> str:
    longrepr = report.longrepr
    if isinstance(longrepr, tuple) and len(longrepr) == 3:
        return str(longrepr[2])
    return str(longrepr)


def unexplained_skips(skips, browser_installed: bool) -> list:
    """The (test, reason) pairs a CI unit run must not accept."""
    out = []
    for nodeid, reason in skips:
        if _PROJECT_STATE.search(reason):
            continue
        if _BROWSER.search(reason) and not browser_installed:
            continue
        out.append((nodeid, reason))
    return out


def pytest_runtest_logreport(report):
    if report.skipped:
        _SKIPS.append((report.nodeid, _skip_reason(report)))


def pytest_sessionfinish(session, exitstatus):
    if not _os.getenv("UNIT_TESTS_NO_SKIPS"):
        return
    bad = unexplained_skips(_SKIPS, _os.getenv("UNIT_TESTS_BROWSER", "").lower() == "true")
    if bad:
        print(f"\n[FAIL] {len(bad)} unit test(s) skipped in CI - a skipped test tests nothing. "
              "Install what they need (requirements.txt) or remove them:")
        for nodeid, reason in bad:
            print(f"  {nodeid}: {reason}")
        session.exitstatus = 1
