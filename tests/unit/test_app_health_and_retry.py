"""The application health check, the retry it gates, and defects only after a rerun.

30 Oct 2026, the nightly run on main: 17 of 17 tests failed - the forms, lists and
fields the tests looked for never appeared, on
four pages that were SERVED (no HTTP error, no timeout) without their content.
The next night all 17 passed with no change. Nothing told "the application was
not itself" from "17 tests are broken": more than ten failures switched the
retry off, and the triage raised ten defects from the first run alone, plus
one alert for the other seven.

Now (agent4_runner.yml): after a run with failures Agent 4 checks the
application directly (core/app_probe.py, scripts/app_probe.py), waiting for it
to come back. Not up - every failure is an outage (not judged, never a defect)
and the alert says what was served instead. Up - every failed test is run
again, and only a test that fails again can become a defect
(defects.only_after_retry); a failure that was not run again is listed in one
health alert. Generic names only.
"""
import http.server
import json
import os
import socketserver
import threading
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape

import pytest
import yaml

from core import app_probe
from core import junit_marks as jm
from scripts import finalise_junit as fj
from scripts import triage_failures as tf
from tests.unit.test_defects_after_rerun import _alerts, _bugs, _run, world  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
INVENTORY = {"pages": {
    "home": {"url": "/", "elements": {"logo": "#logo", "box": "input#box"}},
    "login": {"url": "/login", "elements": {"email": "#email"}},
    "item": {"url": "/item/{id}", "elements": {"name": "h1"}},
}}


# ── which checks: from config, against the inventory ────────────────────────

def test_the_configured_pages_and_elements_are_resolved_from_the_inventory():
    plan = app_probe.checks({"health_check": [{"page": "home", "elements": ["logo", "box"]},
                                              {"page": "login", "elements": ["email"]}]},
                            INVENTORY)
    assert [(c.page, c.url, c.elements) for c in plan] == [
        ("home", "/", {"logo": "#logo", "box": "input#box"}),
        ("login", "/login", {"email": "#email"})]


def test_nothing_configured_checks_the_base_url_only():
    (only,) = app_probe.checks({}, INVENTORY)
    assert (only.url, only.elements) == ("/", {})


@pytest.mark.parametrize("entry, says", [
    ({"page": "nowhere", "elements": []}, "not in the app inventory"),
    ({"page": "home", "elements": ["logo", "ghost"]}, "no element(s) ghost"),
    ({"page": "item", "elements": ["name"]}, "needs a value"),
    ({"elements": ["logo"]}, "has no `page`"),
])
def test_a_wrong_setting_is_refused_never_checked_less(entry, says):
    with pytest.raises(ValueError, match=r"(?s).*" + says.replace("(", r"\(").replace(")", r"\)")):
        app_probe.checks({"health_check": [entry]}, INVENTORY)


def test_the_shipped_setting_matches_the_shipped_inventory():
    plan = app_probe.checks()
    assert plan and all(c.elements for c in plan), \
        "this application's check looks for content, not only a status"
    app = yaml.safe_load((ROOT / "config" / "config.yaml").read_text())["app_under_test"]
    inv = json.loads((ROOT / app["inventory_file"]).read_text())
    for c in plan:
        page = inv["pages"][c.page]
        for key in c.elements:
            assert key not in (page.get("conditional") or []), f"{c.page}.{key} is conditional"


# ── the wait loop ───────────────────────────────────────────────────────────

class _Clock:
    def __init__(self):
        self.t = 0.0
        self.sleeps = []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


def test_a_short_outage_is_waited_out(monkeypatch):
    answers = iter([{"available": False, "problem": "home was served without logo",
                     "checked": [], "served": {}},
                    {"available": True, "problem": None, "checked": ["home: logo"],
                     "served": None}])
    monkeypatch.setattr(app_probe, "probe_once", lambda *a: next(answers))
    clock = _Clock()
    out = app_probe.probe(lambda: object(), "https://a.example", [], 1000, 600, 60,
                          sleep=clock.sleep, clock=clock)
    assert out["available"] and out["attempts"] == 2 and clock.sleeps == [60]
    assert "after 2 checks" in app_probe.summary(out)


def test_an_application_that_stays_down_is_reported_after_the_wait(monkeypatch):
    monkeypatch.setattr(app_probe, "probe_once", lambda *a: {
        "available": False, "problem": "login was served without email", "checked": [],
        "served": {"url": "https://a.example/login", "title": "Maintenance",
                   "text": "Back soon"}})
    clock = _Clock()
    out = app_probe.probe(lambda: object(), "https://a.example", [], 1000, 300, 60,
                          sleep=clock.sleep, clock=clock)
    assert not out["available"] and out["attempts"] == 6 and sum(clock.sleeps) == 300, \
        "a check every 60 s, the last one at the end of the wait"
    text = app_probe.summary(out)
    assert "NOT up after 6 check(s)" in text and "'Maintenance'" in text and "Back soon" in text


def test_a_page_that_cannot_open_is_a_finding_not_a_crash():
    def boom():
        raise RuntimeError("browser gone")
    out = app_probe.probe(boom, "https://a.example", [], 1000, 0, 60)
    assert out["available"] is False and "could not open a page" in out["problem"]


# ── in a real browser ───────────────────────────────────────────────────────

class _Site(http.server.BaseHTTPRequestHandler):
    mode = "up"

    def log_message(self, *a):
        pass

    def do_GET(self):
        if type(self).mode == "error":
            self.send_response(503)
            self.end_headers()
            return
        if type(self).mode == "up":
            body = ('<img id="logo" alt="logo"><input id="box">' if self.path == "/"
                    else '<input id="email">')
        else:                                    # served, but not the application
            body = "<title>Maintenance</title><p>We will be back soon.</p>"
        data = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture(scope="module")
def site():
    class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
    srv = S(("127.0.0.1", 0), _Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture(scope="module")
def browser():
    sync = pytest.importorskip("playwright.sync_api")
    pw = sync.sync_playwright().start()
    try:
        exe = os.environ.get("CHROMIUM_EXECUTABLE")
        b = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
    except Exception as exc:                                       # noqa: BLE001
        pw.stop()
        pytest.skip(f"no browser to launch here: {type(exc).__name__}")
    yield b
    b.close()
    pw.stop()


def _browser_probe(browser, site, monkeypatch, mode):
    from pages.base_page import BasePage
    monkeypatch.setattr(BasePage, "_navigation_retry_delays_ms", classmethod(lambda c: ()))
    _Site.mode = mode
    plan = app_probe.checks({"health_check": [{"page": "home", "elements": ["logo", "box"]},
                                              {"page": "login", "elements": ["email"]}]},
                            INVENTORY)
    context = browser.new_context()
    page = context.new_page()
    page.set_default_timeout(3000)
    try:
        return app_probe.probe_once(page, site, plan, 1500)
    finally:
        context.close()


def test_in_a_browser_an_application_serving_itself_is_up(browser, site, monkeypatch):
    out = _browser_probe(browser, site, monkeypatch, "up")
    assert out["available"] and out["checked"] == ["home: logo, box", "login: email"]


def test_in_a_browser_a_page_served_without_its_content_is_not_up(browser, site, monkeypatch):
    out = _browser_probe(browser, site, monkeypatch, "elsewhere")
    assert out["available"] is False
    assert "home" in out["problem"] and "without logo, box" in out["problem"]
    assert out["served"]["title"] == "Maintenance" and "back soon" in out["served"]["text"]


def test_in_a_browser_a_server_error_is_not_up(browser, site, monkeypatch):
    out = _browser_probe(browser, site, monkeypatch, "error")
    # Chromium refuses an error status with no body outright
    # (net::ERR_HTTP_RESPONSE_CODE_FAILURE) instead of returning the 503.
    assert out["available"] is False and "did not load" in out["problem"]


# ── the run's report: an application not up makes every failure an outage ──

LOGIN_TIMEOUT = ("playwright._impl._errors.TimeoutError: Locator.fill: Timeout 30000ms exceeded."
                 "\nCall log:\nwaiting for locator(\"[data-test='user-email']\")")
DOWN = {"available": False, "attempts": 9, "problem": "login (x) was served without email",
        "summary": "The application is NOT up after 9 check(s): login was served without email."}


def _junit(*cases):
    body = []
    for name, outcome, msg, props in cases:
        p = "".join(f'<property name="{k}" value="{v}"/>' for k, v in (props or {}).items())
        m = escape(msg, {'"': "&quot;"})
        fail = f'<failure message="{m}">{m}</failure>' if outcome == "failed" else ""
        body.append(f'<testcase classname="tests.step_defs.test_x" name="{name}">'
                    + (f"<properties>{p}</properties>" if p else "") + fail + "</testcase>")
    return ET.fromstring(f"<testsuites><testsuite>{''.join(body)}</testsuite></testsuites>")


def test_an_application_not_up_makes_every_failure_an_outage_with_the_reason():
    root = _junit(("test_a", "failed", "TimeoutError: x", None),
                  ("test_b", "failed", "AssertionError: No row", None),
                  ("test_c", "passed", "", None))
    out = fj.finalise(root, None, DOWN)
    assert out["app_down"] == ["tests.step_defs.test_x::test_a", "tests.step_defs.test_x::test_b"]
    case = jm.cases(root)[0]
    assert jm.is_outage(case) and "NOT up after 9" in jm.props(case)["outage_reason"]
    assert not jm.is_outage(jm.cases(root)[2])


@pytest.mark.parametrize("probe", [None, {"available": True}, {"available": "unknown"}, "junk"])
def test_an_application_found_up_or_not_checked_marks_nothing(probe):
    root = _junit(("test_a", "failed", "TimeoutError: x", None))
    assert fj.finalise(root, None, probe)["app_down"] == []
    assert not jm.is_outage(jm.cases(root)[0])


def test_an_outage_already_named_by_its_text_is_counted_once():
    nav = ("AssertionError: Navigation to https://a.example/ returned HTTP 503 (x) after 3 "
           "attempts. The page did not load")
    root = _junit(("test_a", "failed", nav, None), ("test_b", "failed", "TimeoutError: y", None))
    out = fj.finalise(root, None, DOWN)
    assert out["outage"] == ["tests.step_defs.test_x::test_a", "tests.step_defs.test_x::test_b"]


def test_the_cli_reads_the_check(tmp_path, capsys):
    junit = tmp_path / "junit.xml"
    ET.ElementTree(_junit(("test_a", "failed", "TimeoutError: x", None))).write(junit)
    (tmp_path / "app_probe.json").write_text(json.dumps(DOWN))
    assert fj.main([str(junit), "--app-probe", str(tmp_path / "app_probe.json")]) == 0
    assert "the application was not up" in capsys.readouterr().out
    code, reason = fj.verdict(junit, "1")
    assert code == 1 and "1 not judged (application unavailable)" in reason, \
        "nothing was tested, so the check is not green either"


# ── the night of 30 October, replayed ───────────────────────────────────────

def test_the_night_of_30_october_raises_no_defect_and_says_what_was_served(world, tmp_path):
    """17 of 17 failed on pages served without their content."""
    fake, *_ = world
    root = _junit(*[(f"test_{i}", "failed", LOGIN_TIMEOUT, None) for i in range(17)])
    fj.finalise(root, None, DOWN)
    out = _run(world, tmp_path, root, probe=DOWN)
    assert out["raised"] == [] and out["capped"] == [] and out["not_retried"] == []
    assert len(out["outages"]) == 17 and _bugs(fake) == []
    (alert,) = _alerts(fake)
    assert alert.startswith(f"[health:open] {tf.OUTAGE}")
    assert "The application health check found: The application is NOT up" in alert


# ── the workflow ────────────────────────────────────────────────────────────

def _steps():
    wf = yaml.safe_load((ROOT / ".github/workflows/agent4_runner.yml").read_text(encoding="utf-8"))
    return wf["jobs"]["test"]["steps"]


def _named(steps, fragment):
    return next(s for s in steps if fragment in (s.get("name") or ""))


def test_the_check_runs_after_the_first_run_and_gates_the_retry():
    from core import job_runner as jr
    from scripts.qa_job import JOBS
    job = JOBS["agent4-test"]
    by = {s.id: s for s in job.steps}
    ids = [s.id for s in job.steps]
    assert ids.index("collapse") < ids.index("probe") < ids.index("retry") < ids.index("mark")
    probe = by["probe"]
    assert probe.allow_failure and probe.creds == (), \
        "public pages only: the check holds no credential"
    failed = {"e2e": {"outputs": {"exit_code": "1"}}}
    assert "probe" in [i for i, _ in jr.plan(job, "push", assume=failed)]
    assert "probe" not in [i for i, _ in jr.plan(job, "push")]
    assert dict(jr.plan(job, "push", assume=failed))["probe"][2:] == [
        "scripts.app_probe", "--report", "reports/app_probe.json"]
    down = [i for i, _ in jr.plan(job, "push", assume={**failed, "probe": {
        "outputs": {"available": "false"}}})]
    unknown = [i for i, _ in jr.plan(job, "push", assume=failed)]
    assert "retry" not in down and "retry" in unknown, \
        "an unknown check retries as before; only a check that found it down skips"
    env = by["retry"].env(jr.Ctx("push", {}))
    assert int(env["MAX_RETRIED_TESTS"]) >= 50, "every failure is run again"
    assert "reports/app_probe.json" in dict(jr.plan(job, "push"))["mark"]


def test_the_script_says_unknown_and_never_fails_on_a_wrong_setting(tmp_path, monkeypatch, capsys):
    import scripts.app_probe as sp
    monkeypatch.setattr(app_probe, "checks", lambda *a, **k: (_ for _ in ()).throw(
        ValueError("health_check page 'x' is not in the app inventory")))
    out_file = tmp_path / "gh_out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out_file))
    report = tmp_path / "app_probe.json"
    assert sp.main(["--report", str(report)]) == 0
    assert out_file.read_text() == "available=unknown\n"
    data = json.loads(report.read_text())
    assert data["available"] == "unknown" and "not usable" in data["problem"]
    assert "::warning::" in capsys.readouterr().out


# ── F50: one base URL for the tests, the agents and the application check ──

def _resolver():
    import importlib.util
    spec = importlib.util.spec_from_file_location("_e2e_conftest", ROOT / "tests" / "conftest.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.resolve_base_url


@pytest.mark.parametrize("env, cfg, expected", [
    (None, {"app_under_test": {"base_url": "https://new.example"},
            "base_url": "https://old.example"}, "https://new.example"),
    (None, {"base_url": "https://old.example"}, "https://old.example"),
    ("https://staging.example", {"app_under_test": {"base_url": "https://new.example"}},
     "https://staging.example"),
    # P1-12: a QA_ENV profile's base_url, below BASE_URL and above the project's.
    ("qa_env", {"app_under_test": {"base_url": "https://new.example"},
                "environments": {"stage": {"base_url": "https://stage.example"}}},
     "https://stage.example"),
])
def test_the_tests_run_against_the_application_the_agents_and_the_check_use(
        monkeypatch, env, cfg, expected):
    """9 Nov 2026: the tests read a top-level base_url while the agents and the
    application check read app_under_test.base_url - a project setting only the
    documented one ran its tests against the previous application."""
    monkeypatch.delenv("QA_ENV", raising=False)
    if env == "qa_env":
        monkeypatch.setenv("QA_ENV", "stage")
        monkeypatch.delenv("BASE_URL", raising=False)
    elif env:
        monkeypatch.setenv("BASE_URL", env)
    else:
        monkeypatch.delenv("BASE_URL", raising=False)
    assert _resolver()(cfg) == expected


def test_the_shipped_config_has_one_base_url():
    config = yaml.safe_load((ROOT / "config" / "config.yaml").read_text())
    assert "base_url" not in config, "a second base URL can silently disagree"
    assert config["app_under_test"]["base_url"]


# ── P1-11, P1-12: parallel runs, browsers and environment profiles ──
# core/test_run.py: tests that share accounts run one at a time and take turns
# with other pull requests' runs (as before); tests that own their data run in
# parallel without waiting; each listed browser runs every test; QA_ENV picks a
# profile, and a name with no profile is refused, never silently ignored.

from core import test_run  # noqa: E402


@pytest.mark.parametrize("raw, expected", [
    ({}, {"test_data": "shared", "workers": 1, "browsers": ["chromium"], "takes_turns": True}),
    ({"test_data": "shared", "workers": 4}, {"workers": 1, "takes_turns": True}),
    ({"test_data": "test_owned", "workers": 3, "browsers": ["Firefox", "webkit", "firefox"]},
     {"workers": 3, "browsers": ["firefox", "webkit"], "takes_turns": False}),
    # per_worker: parallel inside the run, but worker n of every run is the
    # same account, so runs still take turns (10 Dec 2026).
    ({"test_data": "per_worker", "workers": 2}, {"workers": 2, "takes_turns": True}),
    ({"test_data": "mine", "workers": "x", "browsers": ["edge"]},
     {"test_data": "shared", "workers": 1, "browsers": ["chromium"]}),
])
def test_only_tests_that_share_no_account_run_in_parallel(raw, expected):
    got = test_run.settings({"test_run": raw})
    assert {k: got[k] for k in expected} == expected


def test_an_environment_profile_must_exist(monkeypatch):
    cfg = {"environments": {"stage": {"base_url": "https://stage.example"}}}
    monkeypatch.delenv("QA_ENV", raising=False)
    assert test_run.environment(cfg) == ("", {})
    monkeypatch.setenv("QA_ENV", "stage")
    assert test_run.environment(cfg)[1]["base_url"] == "https://stage.example"
    monkeypatch.setenv("QA_ENV", "prod")
    with pytest.raises(ValueError, match="names no profile"):
        test_run.environment(cfg)


def test_credentials_are_the_environments_and_the_workers_own(monkeypatch):
    for name in list(os.environ):
        if name.startswith(("APP_USER_", "APP_PASSWORD", "QA_ENV", "PYTEST_XDIST_WORKER")):
            monkeypatch.delenv(name)
    cfg = {"environments": {"stage": {"credentials_suffix": "stage"}}}
    monkeypatch.setenv("APP_USER_MEMBER", "plain")
    monkeypatch.setenv("APP_PASSWORD", "p")
    assert test_run.credentials("member", cfg) == ("plain", "p")       # as before
    monkeypatch.setenv("QA_ENV", "stage")
    monkeypatch.setenv("APP_USER_MEMBER_STAGE", "staged")
    monkeypatch.setenv("APP_PASSWORD_STAGE", "ps")
    assert test_run.credentials("member", cfg) == ("staged", "ps")
    cfg["test_run"] = {"test_data": "per_worker", "workers": 2}
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw1")
    assert [u for u, _ in test_run.credential_variables("member", cfg)] == [
        "APP_USER_MEMBER_STAGE_W2", "APP_USER_MEMBER_W2"]
    with pytest.raises(RuntimeError, match="APP_USER_MEMBER_STAGE_W2"):
        test_run.credentials("member", cfg)                  # never the shared account
    monkeypatch.setenv("APP_USER_MEMBER_W2", "second")
    assert test_run.credentials("member", cfg) == ("second", "p")   # its own password


def test_one_role_with_worker_and_environment_accounts_is_one_login(monkeypatch):
    """A tool that needs ONE sign-in (the inventory crawl) finds it when the
    role also has per-worker and environment accounts (10 Dec 2026: with
    APP_USER_REGISTERED, _W1 and _W2 set, the nightly crawl ran signed out
    and read the signed-in menu as drift)."""
    from inventory_tools.browser import crawl_credentials
    for name in list(os.environ):
        if name.startswith(("APP_USER_", "APP_PASSWORD", "QA_ENV", "PYTEST_XDIST_WORKER",
                            "INVENTORY_")):
            monkeypatch.delenv(name)
    cfg = {"environments": {"stage": {"credentials_suffix": "stage"}}}
    env = {"APP_USER_REGISTERED": "a", "APP_USER_REGISTERED_W1": "b",
           "APP_USER_REGISTERED_W2": "c", "APP_USER_REGISTERED_STAGE": "d", "OTHER": "x"}
    assert test_run.login_roles(env, cfg) == ["registered"]
    assert test_run.login_roles({**env, "APP_USER_ADMIN": "e"}, cfg) == ["admin", "registered"]
    assert test_run.login_roles({"APP_USER_PREMIUM_MEMBER_W1": "f"}, cfg) == ["premium_member"]
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("APP_PASSWORD", "p")
    monkeypatch.setattr(test_run, "_config", lambda config=None: {
        **cfg, "test_run": {"test_data": "per_worker", "workers": 2}})
    assert crawl_credentials() == ("a", "p")                 # the shared account, not a worker's
    monkeypatch.delenv("APP_USER_REGISTERED")
    monkeypatch.delenv("APP_USER_REGISTERED_STAGE")
    assert crawl_credentials() == ("b", "p")                 # only workers: the first one
    monkeypatch.setenv("APP_USER_ADMIN", "e")
    assert crawl_credentials() == (None, "p")                # two roles: INVENTORY_USER decides
    monkeypatch.setenv("INVENTORY_USER", "chosen")
    assert crawl_credentials() == ("chosen", "p")


def test_agent4_runs_the_settings_it_reads(monkeypatch):
    from core import job_runner as jr
    from scripts.qa_job import JOBS
    job = JOBS["agent4-test"]
    by = {s.id: s for s in job.steps}
    ids = [s.id for s in job.steps]
    assert dict(jr.plan(job, "push"))["test_run"][2:] == ["scripts.agent4_steps", "test-run"]
    from scripts import agent4_steps
    from core import test_run
    monkeypatch.setattr(test_run, "main", lambda argv=None: print("workers=2\nbrowsers=chromium firefox") or 0)
    assert agent4_steps.test_run_settings() == {"workers": "2", "browsers": "chromium firefox"}
    monkeypatch.setattr(test_run, "main", lambda argv=None: 2)
    assert agent4_steps.test_run_settings() is None, "a bad QA_ENV fails here"
    assert agent4_steps.main(["test-run"]) == 1
    read = {"test_run": {"outputs": {"browsers": "chromium firefox", "workers": "2",
                                     "takes_turns": "false"}}}
    planned = dict(jr.plan(job, "schedule", assume=read))
    assert planned["browser"][-2:] == ["chromium", "firefox"], "every browser test_run lists"
    assert "wait" not in planned, "takes_turns false: no turn"
    assert by["e2e"].env(jr.Ctx("push", {}, steps=read))["WORKERS"] == "2"
    assert planned["e2e"][2:] == ["scripts.agent4_steps", "run"]
    assert agent4_steps._parallel("2") == ["-n", "2"] and agent4_steps._parallel("1") == []
    wf = yaml.safe_load((ROOT / ".github/workflows/agent4_runner.yml").read_text(encoding="utf-8"))
    assert wf["jobs"]["test"]["env"]["QA_ENV"] == "${{ vars.QA_ENV }}"
    # every browser test_run may list installs there (L70: not on Ubuntu 26.04)
    assert wf["jobs"]["test"]["runs-on"] == "ubuntu-24.04"


def test_the_settings_reach_the_workflow_as_outputs(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")         # the GitHub Actions log format
    monkeypatch.setattr(test_run, "_config", lambda config=None: {
        "test_run": {"test_data": "test_owned", "workers": 2, "browsers": ["chromium", "firefox"]},
        "environments": {}})
    monkeypatch.delenv("QA_ENV", raising=False)
    assert test_run.main() == 0
    assert capsys.readouterr().out.splitlines() == [
        "workers=2", "browsers=chromium firefox", "takes_turns=false",
        "test_data=test_owned", "qa_env="]
    monkeypatch.setenv("QA_ENV", "nope")
    assert test_run.main() == 2 and "::error::" in capsys.readouterr().out


def test_each_scenario_runs_once_per_listed_browser_and_ids_stay_for_one(tmp_path):
    """pytest-bdd resolves fixtures while steps run, so a parametrised fixture
    the scenario does not name at collection never reaches it (caught while
    building P1-12): collect a real project in three browsers, then in one."""
    import shutil
    import subprocess
    import sys
    project = tmp_path / "todomvc"
    shutil.copytree(ROOT / "examples" / "todomvc", project,
                    ignore=shutil.ignore_patterns("reports", "__pycache__"))
    cfg = project / "config" / "config.yaml"
    text = cfg.read_text(encoding="utf-8")

    def collect(browsers):
        import re
        cfg.write_text(re.sub(r"browsers: \[[^\]]*\]", f"browsers: [{browsers}]", text, count=1),
                       encoding="utf-8")
        env = dict(os.environ, QA_PROJECT_ROOT=str(project), PYTHONPATH=str(ROOT))
        env.pop("QA_PROJECT_PATH", None)
        out = subprocess.run([sys.executable, "-m", "pytest", "tests/step_defs",
                              "--collect-only", "-q", "-o", "addopts=", "-p", "no:cacheprovider"],
                             cwd=project, env=env, capture_output=True, text=True, timeout=120)
        return [ln for ln in out.stdout.splitlines() if "::" in ln]

    three = collect("chromium, firefox, webkit")
    one = collect("chromium")
    assert one and not any("[" in t for t in one), "one browser: ids exactly as before"
    for b in ("chromium", "firefox", "webkit"):
        assert sorted(t.replace(f"[{b}]", "") for t in three if t.endswith(f"[{b}]")) == sorted(one)
