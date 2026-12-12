"""Which tests a pull request runs (backlog item X1): a pull request runs the scenarios its change can affect plus
the smoke set; anything read by every test runs the whole suite.

Generic names only.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from core import test_selection as ts

ON = {**ts.DEFAULTS, "enabled": True}


def _node(file, title, steps=(), methods=()):
    return SimpleNamespace(file=file, title=title,
                           step_definitions=tuple(SimpleNamespace(file=f) for f in steps),
                           methods=frozenset(methods), shared_methods=frozenset())


class Graph:
    """The two lookups the selection reads from Agent 0's impact graph."""

    def __init__(self, scenarios, page_methods, bases=None):
        self.scenarios, self.page_methods, self.bases = scenarios, page_methods, bases or {}

    def _mro(self, cls):
        return [cls] + self.bases.get(cls, [])


GRAPH = Graph(
    [_node("features/cart.feature", "Add an item", ["tests/step_defs/test_cart.py"],
           [("ShelfPage", "add")]),
     _node("features/cart.feature", "Remove an item", ["tests/step_defs/test_cart.py"],
           [("ShelfPage", "remove")]),
     _node("features/login.feature", "Log in", ["tests/step_defs/test_login.py"],
           [("LoginPage", "log_in"), ("LoginPage", "banner")])],
    {("ShelfPage", "add"): SimpleNamespace(file="pages/shelf_page.py"),
     ("ShelfPage", "remove"): SimpleNamespace(file="pages/shelf_page.py"),
     ("LoginPage", "log_in"): SimpleNamespace(file="pages/login_page.py"),
     ("SitePage", "banner"): SimpleNamespace(file="pages/site_page.py")},
    bases={"LoginPage": ["SitePage"]})


def _sel(*changed, labels=(), s=ON):
    return ts.select(list(changed), Path("."), s, labels=labels, graph=GRAPH)


def test_a_feature_file_runs_its_own_scenarios():
    out = _sel("features/cart.feature")
    assert out["mode"] == "selected" and out["smoke_tag"] == "smoke"
    assert out["scenarios"] == [["features/cart.feature", "Add an item"],
                                ["features/cart.feature", "Remove an item"]]


def test_a_step_module_runs_the_scenarios_using_it():
    assert _sel("tests/step_defs/test_login.py")["scenarios"] == [["features/login.feature",
                                                                  "Log in"]]


def test_a_page_object_runs_the_scenarios_calling_its_methods_inherited_too():
    assert _sel("pages/site_page.py")["scenarios"] == [["features/login.feature", "Log in"]]
    assert len(_sel("pages/shelf_page.py", "docs/notes.md")["scenarios"]) == 2


@pytest.mark.parametrize("path", ["app_inventory/app.json", "config/config.yaml",
                                  "pages/base_page.py", "tests/conftest.py",
                                  "tests/step_defs/conftest.py", "core/defects.py",
                                  "requirements.txt", ".github/workflows/agent4_runner.yml"])
def test_what_every_test_reads_runs_the_whole_suite(path):
    out = _sel("features/cart.feature", path)
    assert out["mode"] == "full" and path in out["why"]


def test_the_label_off_switch_no_list_and_no_trace_run_everything():
    assert _sel("features/cart.feature", labels=["full-suite"])["mode"] == "full"
    assert _sel("features/cart.feature", s={**ON, "enabled": False})["mode"] == "full"
    assert ts.select([], Path("."), ON, graph=GRAPH)["mode"] == "full"
    assert _sel("features/gone.feature")["mode"] == "full", "nothing traced: never an empty run"


def test_an_error_runs_the_whole_suite():
    class Broken:
        scenarios = property(lambda self: (_ for _ in ()).throw(RuntimeError("x")))
    out = ts.select(["features/cart.feature"], Path("."), ON, graph=Broken())
    assert out["mode"] == "full" and "RuntimeError" in out["why"]


def test_the_choice_round_trips_and_keeps_the_smoke_set(tmp_path):
    choice = _sel("features/cart.feature")
    path = ts.write(choice, tmp_path / "r" / ts.FILE)
    loaded = ts.load(path)
    assert ts.keeps(loaded, "features/cart.feature", "Add an item", set())
    assert not ts.keeps(loaded, "features/login.feature", "Log in", set())
    assert ts.keeps(loaded, "features/login.feature", "Log in", {"smoke"})
    assert ts.load(ts.write(ts.full("x"), tmp_path / "f.json")) is None, "full: all run"
    assert ts.load(tmp_path / "missing.json") is None


def test_pytest_deselects_what_the_selection_leaves_out(tmp_path, monkeypatch):
    from tests import conftest as root_conftest
    root = tmp_path
    path = ts.write(_sel("features/cart.feature"), root / "reports" / ts.FILE)
    monkeypatch.setenv(ts.ENV, str(path))

    def item(feature, title, tags=()):
        scen = SimpleNamespace(name=title, feature=SimpleNamespace(
            filename=str(root / "features" / feature)))
        return SimpleNamespace(obj=SimpleNamespace(__scenario__=scen),
                               iter_markers=lambda: [SimpleNamespace(name=t) for t in tags])
    items = [item("cart.feature", "Add an item"), item("login.feature", "Log in"),
             item("login.feature", "Smoke", ["smoke"]), SimpleNamespace(obj=object())]
    dropped = []
    config = SimpleNamespace(rootpath=root, hook=SimpleNamespace(
        pytest_deselected=lambda items: dropped.extend(items)))
    root_conftest.pytest_collection_modifyitems(config, items)
    assert [getattr(getattr(i.obj, "__scenario__", None), "name", None) for i in items] == \
        ["Add an item", "Smoke", None]
    assert len(dropped) == 1
    monkeypatch.delenv(ts.ENV)
    again = list(items)
    root_conftest.pytest_collection_modifyitems(config, again)
    assert again == items, "without the variable every test runs"


def test_agent3_reads_a_selected_green_run_scenario_by_scenario():
    from tests.unit.test_review_scenario_evidence import _issue, _report, apply
    from agents.agent3_reviewer import RunnerEvidence
    ran = {"borrowabookfromitscataloguecard": ["passed"]}
    not_run = _report(_issue("Return a book from the loan page"))
    assert apply(not_run, RunnerEvidence("success", ran, selected=True)).overall_verdict \
        == "request_changes", "a scenario the selection left out tells nothing"
    passed = _report(_issue("Borrow a book from its catalogue card"))
    assert apply(passed, RunnerEvidence("success", ran, selected=True)).overall_verdict \
        != "request_changes"
    assert apply(not_run, RunnerEvidence("success", ran)).overall_verdict != "request_changes", \
        "the whole suite green refutes it, as before"


def test_the_workflow_chooses_on_pull_requests_only_and_fails_open():
    from core import job_runner as jr
    from scripts.qa_job import JOBS
    job = JOBS["agent4-test"]
    select = next(s for s in job.steps if s.id == "select")
    assert select.allow_failure
    assert "select" in dict(jr.plan(job, "pull_request", {"pr_number": "3"}))
    for event in ("push", "schedule", "manual"):
        assert "select" not in dict(jr.plan(job, event))
    assert dict(jr.plan(job, "pull_request", {"pr_number": "3"}))["select"][2:5] == \
        ["scripts.agent4_steps", "select", "--pr"]
    from scripts import agent4_steps
    import inspect
    assert "pr_labels(pr)" in inspect.getsource(agent4_steps.select), "labels read live, for a re-run"
    chosen = {"select": {"outputs": {"file": "reports/selection.json"}}}
    for sid in ("e2e", "retry"):
        step = next(s for s in job.steps if s.id == sid)
        assert step.env(jr.Ctx("pull_request", {}, steps=chosen))["AGENT4_SELECTION"] == \
            "reports/selection.json"


def test_the_project_turns_it_on_with_its_smoke_tag():
    s = ts.settings()
    assert s["enabled"] is True and s["smoke_tag"] == "smoke" and s["full_label"]


def test_the_select_command_hands_on_the_file_only_when_it_selected(monkeypatch, tmp_path):
    from scripts import agent4_steps as a4
    import scripts.select_tests as st
    import json as _json
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(a4, "pr_files", lambda pr, without_removed=False: ["features/a.feature"])
    monkeypatch.setattr(a4, "pr_labels", lambda pr: ["x"])
    got = {}

    def fake(argv):
        got["argv"] = argv
        got["files"] = Path(argv[argv.index("--files") + 1]).read_text()
        Path(argv[argv.index("--out") + 1]).write_text(_json.dumps({"mode": got["mode"]}))
        return 0
    monkeypatch.setattr(st, "main", fake)
    got["mode"] = "selected"
    assert a4.select(1, "reports/selection.json") == "reports/selection.json"
    assert got["files"] == "features/a.feature\n" and got["argv"][got["argv"].index("--labels") + 1] == "x"
    got["mode"] = "full"
    assert a4.select(1, "reports/selection.json") == ""
