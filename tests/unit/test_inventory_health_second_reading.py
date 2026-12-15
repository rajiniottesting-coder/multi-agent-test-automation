"""The nightly inventory health check verifies once more when the application
is up, and an application that is not up is an alert on the pipeline health
issue - not a red run.
"""

from __future__ import annotations

from pathlib import Path
import pytest
import yaml
from scripts import inventory_health_report as ihr


ROOT = Path(__file__).resolve().parents[2]
FIRST = ("  no password field appeared within 15000ms at https://app.example/login.\n"
         "  ERROR: login FAILED (still on the login page).\n")
SECOND = "  Verified 120 selectors: all as expected.\n"
UP = {"available": True}
DOWN = {"available": False, "summary": "home: the page showed 'Back soon'"}


def _files(tmp_path, first=FIRST, second=SECOND, probe=None):
    import json
    (tmp_path / "first.txt").write_text(first)
    (tmp_path / "second.txt").write_text(second)
    p = tmp_path / "probe.json"
    if probe is not None:
        p.write_text(json.dumps(probe))
    return ["--output", str(tmp_path / "first.txt"), "--retry-output", str(tmp_path / "second.txt"),
            "--app-probe", str(p)]


def test_a_second_reading_that_passes_is_healthy_and_says_so(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    code = ihr.main(["--code", "2", "--retry-code", "0", *_files(tmp_path, probe=UP)])
    out = capsys.readouterr().out
    assert code == 0 and out.startswith("## ✅ Inventory healthy")
    assert "The first reading did not pass (exit '2'): `ERROR: login FAILED" in out
    assert "Verified 120 selectors" in out


def test_a_second_reading_that_fails_is_reported_as_the_second(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    code = ihr.main(["--code", "2", "--retry-code", "2",
                     *_files(tmp_path, second=FIRST, probe=UP)])
    out = capsys.readouterr().out
    assert code == 1 and out.startswith("## ⚠️ Login failed")
    assert "verified once more" in out


def test_no_second_reading_reads_as_before(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert ihr.main(["--code", "1", "--retry-code", "", *_files(tmp_path, probe=UP)]) == 1
    assert "first reading" not in capsys.readouterr().out


def test_an_application_not_up_is_an_alert_not_a_red_run(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    seen = {}
    monkeypatch.setattr(ihr, "alert_app_down",
                        lambda probe, healthy, url: seen.update(probe=probe, url=url) or True)
    code = ihr.main(["--code", "2", *_files(tmp_path, probe=DOWN), "--alert",
                     "--run-url", "https://ci.example/run/1"])
    out = capsys.readouterr().out
    assert code == 0 and "The application is not up" in out and "not marked failed" in out
    assert seen == {"probe": DOWN, "url": "https://ci.example/run/1"}


@pytest.mark.parametrize("state", [None, False])
def test_an_alert_that_could_not_be_posted_keeps_the_run_red(tmp_path, monkeypatch, state):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(ihr, "alert_app_down", lambda *a: state)
    assert ihr.main(["--code", "2", *_files(tmp_path, probe=DOWN), "--alert"]) == 1


def test_without_alert_the_application_down_stays_red(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(ihr, "alert_app_down", lambda *a: pytest.fail("no alert asked for"))
    assert ihr.main(["--code", "2", *_files(tmp_path, probe=DOWN)]) == 1


class _Tracker:
    def __init__(self):
        self.comments = []

    def get_comments(self, key):
        return list(self.comments)

    def add_comment(self, key, body):
        self.comments.append(body)
        return "url"


def test_the_alert_opens_once_and_closes_when_the_application_is_up(monkeypatch):
    from core import pipeline_health as ph
    t = _Tracker()
    monkeypatch.setattr("integrations.tracker.get_tracker", lambda: t)
    monkeypatch.setattr(ph, "issue_key", lambda tracker, create=True: "OPS-1")
    monkeypatch.setattr(ph, "refresh_view", lambda tracker, now=None: True)
    assert ihr.alert_app_down(DOWN, False, "run1") is True
    assert ihr.alert_app_down(DOWN, False, "run2") is True
    assert len(t.comments) == 1 and "Back soon" in t.comments[0]
    assert ihr.alert_app_down(UP, False, "run3") is False
    assert len(t.comments) == 2 and ihr.APP_DOWN in t.comments[1]


def test_an_unreachable_tracker_is_none(monkeypatch):
    def boom():
        raise RuntimeError("401 refused")
    monkeypatch.setattr("integrations.tracker.get_tracker", boom)
    assert ihr.alert_app_down(DOWN, False, "run") is None


NOT_READ_BODY = ("signed in at /login.\n  [list] not read - HTTP 521\n"
                 "  stale selectors    : 0\nINCOMPLETE READING — not drift: 1 page(s)\n")


@pytest.mark.parametrize("state, exit_code", [(True, 0), (None, 1), (False, 1)])
def test_pages_not_read_are_an_alert_not_drift(tmp_path, monkeypatch, capsys, state, exit_code):
    """4 Dec 2026: pages answering HTTP 521 on an application that was up read
    as "Selector drift detected". An incomplete reading is its own headline,
    and an alert rather than a red run - red when the alert is not posted."""
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(ihr, "alert_app_down", lambda *a: False)
    monkeypatch.setattr(ihr, "alert_pages_not_read", lambda code, body, url: state)
    code = ihr.main(["--code", "4", "--retry-code", "4", "--alert",
                     *_files(tmp_path, first=NOT_READ_BODY, second=NOT_READ_BODY, probe=UP)])
    out = capsys.readouterr().out
    assert code == exit_code and out.startswith("## ⚠️ Some pages were not read — not drift")
    assert "Selector drift" not in out
    assert "(exit '4'): `[list] not read - HTTP 521`" in out
    assert ("not marked failed" in out) is (state is True)


def test_the_pages_not_read_alert_opens_once_and_closes_on_a_full_reading(monkeypatch):
    from core import pipeline_health as ph
    t = _Tracker()
    monkeypatch.setattr("integrations.tracker.get_tracker", lambda: t)
    monkeypatch.setattr(ph, "issue_key", lambda tracker, create=True: "OPS-1")
    monkeypatch.setattr(ph, "refresh_view", lambda tracker, now=None: True)
    assert ihr.alert_pages_not_read("4", NOT_READ_BODY, "run1") is True
    assert ihr.alert_pages_not_read("4", NOT_READ_BODY, "run2") is True
    assert len(t.comments) == 1 and "[list] not read - HTTP 521" in t.comments[0]
    assert ihr.alert_pages_not_read("1", "", "run3") is False and len(t.comments) == 1
    assert ihr.alert_pages_not_read("0", "", "run4") is False
    assert len(t.comments) == 2 and ihr.PAGES_NOT_READ in t.comments[1]


def _steps():
    wf = yaml.safe_load((ROOT / ".github/workflows/inventory_health.yml").read_text())
    return {s.get("id") or s.get("name"): s for s in wf["jobs"]["verify"]["steps"]}


def test_the_workflow_verifies_once_more_only_when_the_application_is_up():
    """Inventory Health runs `qa job inventory-health`: a second reading only
    after a failed first one and only when the probe found the application up;
    the first reading's report removed before it; the report step after,
    with the tracker's settings handed on before its phase."""
    from core import job_runner as jr
    from scripts.qa_job import JOBS
    job = JOBS["inventory-health"]
    by = {s.id: s for s in job.steps}
    probe_up = {"reports/app_probe.json": {"available": True}}
    failed = {"verify": {"outputs": {"code": "1"}}}
    retry = dict(jr.plan(job, "schedule", assume=failed, files=probe_up))["retry"]
    assert retry[2] == "scripts.check_inventory_staleness"
    assert by["retry"].remove == ("reports/drift.json",), \
        "the first reading's report is never handed on in place of the second"
    down = dict(jr.plan(job, "schedule", assume=failed,
                        files={"reports/app_probe.json": {"available": False}}))
    assert down["retry"] is None, "not known to be up: no second reading"
    passed = [i for i, _ in jr.plan(job, "schedule", assume={"verify": {"outputs": {"code": "0"}}})]
    assert "retry" not in passed and "probe" not in passed
    # 15 Dec 2026 (window run 49582907815): after an earlier failure verify is
    # skipped - no code - and the "second" reading was the run's only one.
    skipped = [i for i, _ in jr.plan(job, "schedule", assume={"verify": {"outcome": "skipped"}},
                                     files=probe_up)]
    assert "retry" not in skipped and "probe" not in skipped and "keep" in skipped
    ids = [s.id for s in job.steps]
    assert ids.index("probe") < ids.index("retry") < ids.index("report")
    report = dict(jr.plan(job, "schedule", assume={**failed, "retry": {"outputs": {"code": "0"}}},
                          files=probe_up))["report"]
    assert report[report.index("--retry-code") + 1] == "0" and "--alert" in report
    assert by["report"].phase == "report" and by["retry"].phase == "check"
    s = _steps()
    uses = [str(v.get("uses", "")) for v in s.values()]
    names = list(s)
    at = next(i for i, u in enumerate(uses) if u.endswith("/actions/tracker-settings"))
    report_step = next(i for i, n in enumerate(names) if "--phase report" in str(s[n].get("run")))
    check_step = names.index("check")
    assert check_step < at < report_step, "the tracker's settings reach the report"
