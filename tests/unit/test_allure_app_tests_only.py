"""The Allure report is the application tests' (13 Nov 2026).

Every Agent 4 run wrote its ~4,400 unit tests into reports/allure-results
beside the application tests: the published Allure report listed them all,
and Allure's history file - which keeps every test it ever saw - reached
11 MB on the results store branch. Now a unit-test session writes no Allure
results, and the history keeps only the tests the run reported.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.allure_meta import prune_history
from core.local_outputs import keep_unit_tests_out_of_allure, unit_only

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("args,expected", [
    (["tests/unit"], True),
    (["tests/unit/test_x.py::test_a", "tests/unit/sub"], True),
    (["tests/step_defs"], False),
    (["tests/unit", "tests/step_defs/test_y.py"], False),
    (["tests"], False),
    ([], False),                                  # the whole suite: app tests included
])
def test_unit_only(tmp_path, args, expected):
    assert unit_only(args, tmp_path) is expected


def test_relative_paths_are_read_from_where_pytest_started(tmp_path):
    assert unit_only(["unit"], tmp_path, base=tmp_path / "tests") is True
    assert unit_only(["step_defs"], tmp_path, base=tmp_path / "tests") is False


def _config(args, alluredir="reports/allure-results"):
    return SimpleNamespace(args=args, option=SimpleNamespace(allure_report_dir=alluredir),
                           invocation_params=SimpleNamespace(dir=ROOT))


def test_a_unit_session_writes_no_allure_results():
    config = _config(["tests/unit/"])
    assert keep_unit_tests_out_of_allure(config, ROOT) is True
    assert config.option.allure_report_dir is None


@pytest.mark.parametrize("args", [["tests/step_defs/"], []])
def test_an_app_session_keeps_allure(args):
    config = _config(args)
    assert keep_unit_tests_out_of_allure(config, ROOT) is False
    assert config.option.allure_report_dir == "reports/allure-results"


def test_it_runs_before_the_allure_plugin():
    src = (ROOT / "tests/conftest.py").read_text()
    i = src.index("def pytest_configure(config):")
    assert "@pytest.hookimpl(tryfirst=True)" in src[i - 60:i]
    assert "keep_unit_tests_out_of_allure(" in src[i:i + 3000]


def _results(tmp_path, history: dict, run_ids):
    res = tmp_path / "allure-results"
    (res / "history").mkdir(parents=True)
    (res / "history" / "history.json").write_text(json.dumps(history))
    (res / "history" / "history-trend.json").write_text("[1, 2]")
    for i, hid in enumerate(run_ids):
        (res / f"r{i}-result.json").write_text(json.dumps({"historyId": hid}))
    return res


def test_history_keeps_only_the_tests_this_run_reported(tmp_path):
    res = _results(tmp_path, {"app1": {"items": [1]}, "app2": {"items": [2]},
                              "unit1": {"items": [3]}, "gone": {"items": [4]}},
                   ["app1", "app2", "new"])
    assert prune_history(res) == (2, 2)
    assert set(json.loads((res / "history" / "history.json").read_text())) == {"app1", "app2"}
    assert (res / "history" / "history-trend.json").read_text() == "[1, 2]"   # left alone


def test_no_results_never_empty_the_history(tmp_path):
    res = _results(tmp_path, {"a": {}}, [])
    assert prune_history(res) == (0, 0)
    assert json.loads((res / "history" / "history.json").read_text()) == {"a": {}}
    assert prune_history(tmp_path / "missing") == (0, 0)


def test_agent4_prunes_before_generating():
    from scripts.qa_job import JOBS
    allure = next(s for s in JOBS["agent4-test"].steps if s.id == "allure")
    from core import job_runner as jr
    assert jr.argv_of(allure, jr.Ctx("push", {"run_id": "1"}, files={}))[2:4] == \
        ["scripts.agent4_steps", "allure"]
    import os
    import tempfile
    from types import SimpleNamespace as NS
    from scripts import agent4_steps as a4
    import scripts.prune_allure_history as pah
    order = []
    real = pah.main
    pah.main = lambda argv: order.append(("prune", argv)) or 0
    cwd = os.getcwd()
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        try:
            os.makedirs("reports/allure-results")
            a4.allure_report("a", run=lambda cmd, **k: order.append(("generate", cmd[-3:])) or NS(returncode=0),
                             cli="allure")
        finally:
            os.chdir(cwd)
            pah.main = real
    assert [o[0] for o in order] == ["prune", "generate", "generate"]
    assert order[1][1] == ["-o", "reports/allure-report", "--clean"]
    assert order[2][1][-1] == "--single-file"


def test_the_cli_prints_what_it_kept(tmp_path, capsys):
    from scripts.prune_allure_history import main
    res = _results(tmp_path, {"a": {}, "b": {}}, ["a"])
    assert main([str(res)]) == 0
    assert "1 test(s) kept, 1 no longer reported dropped" in capsys.readouterr().out
    assert main([]) == 0


# ── a local run of the application tests writes junit.xml ──────────────

def _jconfig(args, xmlpath=None, collectonly=False):
    return SimpleNamespace(args=args, invocation_params=SimpleNamespace(dir=ROOT),
                           option=SimpleNamespace(xmlpath=xmlpath, collectonly=collectonly))


def test_an_app_run_writes_junit_without_being_asked(tmp_path):
    from core.local_outputs import default_junit_for_app_runs
    config = _jconfig(["tests/step_defs/"])
    assert default_junit_for_app_runs(config, tmp_path) is True
    assert config.option.xmlpath == str(tmp_path / "reports" / "junit.xml")


@pytest.mark.parametrize("args,xmlpath,collectonly", [
    (["tests/step_defs/"], "reports/junit-retry.xml", False),   # CI names its own file
    (["tests/unit/"], None, False),                             # unit tests: none
    (["tests/step_defs/"], None, True),                         # collection only
])
def test_junit_left_alone(tmp_path, args, xmlpath, collectonly):
    from core.local_outputs import default_junit_for_app_runs
    config = _jconfig(args, xmlpath, collectonly)
    config.args = args
    assert default_junit_for_app_runs(config, ROOT) is False
    assert config.option.xmlpath == xmlpath


def test_a_local_run_records_the_application_tests_only(tmp_path, monkeypatch):
    from scripts import record_results as rr
    from core import results_store as rs
    monkeypatch.setattr(rr, "_tracer", lambda features: (lambda t: {}))
    junit = tmp_path / "junit.xml"
    junit.write_bytes(b"<testsuites><testsuite>"
                      b"<testcase classname='tests.step_defs.test_a' name='test_one' time='1'/>"
                      b"<testcase classname='tests.unit.test_b' name='test_two' time='1'/>"
                      b"</testsuite></testsuites>")
    assert rr.record_local(tmp_path / "h", junit, tmp_path)["recorded"] == 1
    assert [r["test"] for r in rs.read_results(tmp_path / "h")] == ["tests.step_defs.test_a::test_one"]


def test_the_allure_download_is_checked_against_its_pinned_digest(monkeypatch, tmp_path):
    """Like the Python dependencies (--require-hashes): an archive whose
    SHA-256 is not the pinned one is refused, never unpacked or run."""
    import tempfile
    import urllib.request
    from scripts import agent4_steps as a4
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    # Hermetic: the framework's image sets QA_ALLURE_HOME (its own CLI, no
    # download) - Agent 4 49312350303 ran this test there.
    monkeypatch.delenv("QA_ALLURE_HOME", raising=False)
    monkeypatch.setattr(urllib.request, "urlretrieve",
                        lambda url, path: Path(path).write_bytes(b"not the release"))
    import pytest as _pytest
    with _pytest.raises(RuntimeError, match="SHA-256"):
        a4._allure_cli(a4.ALLURE_VERSION)
    assert not (tmp_path / f"allure-{a4.ALLURE_VERSION}.tgz").exists()
    assert not (tmp_path / f"allure-{a4.ALLURE_VERSION}").exists()
    assert len(a4.ALLURE_SHA256[a4.ALLURE_VERSION]) == 64


def test_an_installed_allure_is_used_with_no_download(monkeypatch, tmp_path):
    """The image installs the CLI under QA_ALLURE_HOME at build time: a run
    there finds it and fetches nothing."""
    import urllib.request
    from scripts import agent4_steps as a4
    cli = tmp_path / f"allure-{a4.ALLURE_VERSION}" / "bin" / "allure"
    cli.parent.mkdir(parents=True)
    cli.write_text("#!/bin/sh\n")
    monkeypatch.setenv("QA_ALLURE_HOME", str(tmp_path))
    monkeypatch.setattr(urllib.request, "urlretrieve",
                        lambda *a: (_ for _ in ()).throw(AssertionError("downloaded")))
    assert a4._allure_cli() == cli
