"""Onboarding kit (design E2): readiness checks on a synthetic application.

The synthetic app lives in a temporary directory and is NOT this repository:
it has no config/ directory, its inventory sits at a custom path, and its names
are generic. It uses the conventional layout the layer 1 builder reads
(features/, tests/step_defs/, pages/) - that layout is the one thing the
builder requires, and REQUIRED_LAYOUT reports it when absent.

Covers: the builder registry, the adapter and Protocol checks, layout,
inventory, graph and marker checks, and the CLI exit codes.
"""
import json
import re
import textwrap
from pathlib import Path

import pytest

from core import impact_graph, onboarding
from core.impact_graph import build_impact_graph
from integrations import repo_host, tracker
from integrations.repo_host import RepoHost
from integrations.tracker import Tracker
from scripts import onboarding_check


def _w(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text).lstrip("\n"), encoding="utf-8")


@pytest.fixture
def synthetic_app(tmp_path):
    """A small application outside the repository layout, with no config/."""
    _w(tmp_path, "qa/inventory.json", json.dumps({"pages": {
        "widgets": {"components": ["Widgets"], "elements": {"save_button": {}}},
        "reports": {"elements": {"export": {}}},            # no Components: a WARN
    }}))
    _w(tmp_path, "pages/base_page.py", '''
        class BasePage:
            INVENTORY_PAGE = None
            def sel(self, key): return key
            def click(self, locator): self.page.click(locator)
    ''')
    _w(tmp_path, "pages/widget_page.py", '''
        from pages.base_page import BasePage
        class WidgetPage(BasePage):
            INVENTORY_PAGE = "widgets"
            def save(self):
                self.click(self.sel("save_button"))
    ''')
    _w(tmp_path, "features/orders.feature", '''
        Feature: Orders

          # JIRA: ORD-1 (hash: aaaaaaaa)
          Scenario: Save a widget
            Given a widget page is open
            When I save the widget

          Scenario: Open a widget
            Given a widget page is open
    ''')
    _w(tmp_path, "tests/step_defs/test_orders.py", '''
        from pytest_bdd import given, when, scenarios, parsers
        scenarios("../../features/orders.feature")
        @given("a widget page is open")
        def open_widget(widget_page):
            pass
        @when("I save the widget")
        def save(widget_page):
            widget_page.save()
    ''')
    return tmp_path


def _by_name(checks, name):
    return next(c for c in checks if c.name == name)


# ─────────────────────────────────────────────────────────────
# Graph builder registry
# ─────────────────────────────────────────────────────────────

def test_this_suite_language_is_registered_with_the_existing_builder():
    assert impact_graph.graph_builder_for("python-pytest-bdd") is build_impact_graph


def test_language_lookup_is_case_and_space_insensitive():
    assert impact_graph.graph_builder_for("  Python-PyTest-BDD ") is build_impact_graph


def test_unknown_language_has_no_builder():
    assert impact_graph.graph_builder_for("cobol-mainframe") is None


def test_a_registered_builder_is_used_for_its_language(monkeypatch, synthetic_app):
    calls = []

    def builder(root, inventory_file=None):
        calls.append((root, inventory_file))
        return impact_graph.ImpactGraph()

    monkeypatch.setitem(impact_graph._GRAPH_BUILDERS, "java-selenium", builder)
    checks, _ = onboarding.graph_checks(synthetic_app, "java-selenium", "qa/inventory.json")
    assert calls == [(synthetic_app, "qa/inventory.json")]
    assert _by_name(checks, "graph builder").status == onboarding.OK


# ─────────────────────────────────────────────────────────────
# Adapters: registration, Protocol completeness, construction
# ─────────────────────────────────────────────────────────────

def _complete_stub(proto):
    """An object that supplies every operation the Protocol declares."""
    return type("Stub", (), {n: (lambda self, *a, **k: None)
                             for n in onboarding.protocol_members(proto)})()


def test_protocol_members_are_the_declared_operations():
    members = onboarding.protocol_members(Tracker)
    assert {"project_key"} <= members          # a property the Protocol declares
    assert not any(m.startswith("_") for m in members)


def test_a_complete_adapter_passes():
    stub = _complete_stub(Tracker)
    check = onboarding.adapter_check("tracker", "stub", Tracker, ["stub"], lambda n, fresh: stub)
    assert check.status == onboarding.OK


def test_an_incomplete_adapter_fails_and_names_what_is_missing():
    partial = type("Partial", (), {"branch_exists": lambda self, *a: None})()
    check = onboarding.adapter_check("repo host", "partial", RepoHost,
                                     ["partial"], lambda n, fresh: partial)
    assert check.status == onboarding.FAIL
    missing = onboarding.missing_members(RepoHost, partial)
    assert "create_branch" in missing           # a real gap is named
    assert "branch_exists" not in missing       # a provided operation is not
    assert "lacks" in check.detail


def test_an_unregistered_adapter_fails_and_lists_what_is_registered():
    check = onboarding.adapter_check("tracker", "nope", Tracker, ["jira"],
                                     lambda n, fresh: None)
    assert check.status == onboarding.FAIL
    assert "jira" in check.detail


def test_an_adapter_that_cannot_be_constructed_warns_instead_of_failing():
    def no_credentials(name, fresh):
        raise RuntimeError("no token in the environment")

    check = onboarding.adapter_check("tracker", "jira", Tracker, ["jira"], no_credentials)
    assert check.status == onboarding.WARN
    assert "RuntimeError" in check.detail


# ─────────────────────────────────────────────────────────────
# Layout, inventory, graph, markers on the synthetic app
# ─────────────────────────────────────────────────────────────

def test_the_synthetic_app_needs_no_config_when_its_inventory_is_named(synthetic_app):
    assert not (synthetic_app / "config").exists()
    checks = onboarding.run_checks(synthetic_app, inventory_file="qa/inventory.json")
    assert _by_name(checks, "inventory").status == onboarding.OK


def test_layout_is_ok_for_the_conventional_directories(synthetic_app):
    layout = onboarding.layout_checks(synthetic_app)
    assert {c.status for c in layout} == {onboarding.OK}


def test_a_missing_directory_is_a_warn_naming_the_directory(synthetic_app):
    (synthetic_app / "pages" / "widget_page.py").unlink()
    (synthetic_app / "pages" / "base_page.py").unlink()
    (synthetic_app / "pages").rmdir()
    checks = onboarding.layout_checks(synthetic_app)
    warn = [c for c in checks if c.status == onboarding.WARN]
    assert [c.name for c in warn] == ["layout: pages/"]


def test_pages_without_components_are_a_warn(synthetic_app):
    checks = onboarding.run_checks(synthetic_app, inventory_file="qa/inventory.json")
    comp = _by_name(checks, "inventory: components")
    assert comp.status == onboarding.WARN and "reports" in comp.detail


def test_a_missing_inventory_is_a_fail(synthetic_app):
    checks = onboarding.run_checks(synthetic_app, inventory_file="qa/missing.json")
    assert _by_name(checks, "inventory").status == onboarding.FAIL


def test_the_graph_finds_the_scenario_and_its_element_link(synthetic_app):
    checks, graph = onboarding.graph_checks(synthetic_app, "python-pytest-bdd", "qa/inventory.json")
    assert _by_name(checks, "graph builder").status == onboarding.OK
    titles = {s.title for s in graph.scenarios}
    assert {"Save a widget", "Open a widget"} <= titles
    save = next(s for s in graph.scenarios if s.title == "Save a widget")
    assert ("widgets", "save_button") in save.elements


def test_unmarked_scenarios_are_a_warn_that_points_to_the_backfill(synthetic_app):
    _, graph = onboarding.graph_checks(synthetic_app, "python-pytest-bdd", "qa/inventory.json")
    markers = onboarding.marker_checks(graph)
    assert len(markers) == 1 and markers[0].status == onboarding.WARN
    assert "1 of 2" in markers[0].detail
    assert "backfill_markers.py" in markers[0].action


def test_fully_marked_scenarios_are_ok(tmp_path):
    _w(tmp_path, "features/one.feature", '''
        Feature: One

          # JIRA: ONE-1 (hash: aaaaaaaa)
          Scenario: Only one
            Given nothing
    ''')
    _w(tmp_path, "tests/step_defs/test_one.py", "from pytest_bdd import given\n")
    _w(tmp_path, "pages/x.py", "class X:\n    pass\n")
    _, graph = onboarding.graph_checks(tmp_path, "python-pytest-bdd", "qa/none.json")
    assert onboarding.marker_checks(graph)[0].status == onboarding.OK


def test_gaps_are_reported_as_unknown_not_as_not_impacted(synthetic_app):
    _w(synthetic_app, "features/extra.feature", '''
        Feature: Extra

          Scenario: Uses a step nobody defines
            When something no step defines happens
    ''')
    checks, _ = onboarding.graph_checks(synthetic_app, "python-pytest-bdd", "qa/inventory.json")
    gaps = _by_name(checks, "graph: gaps")
    assert gaps.status == onboarding.WARN
    assert "unknown, never as not impacted" in gaps.detail


def test_an_unknown_language_fails_and_says_what_is_registered(synthetic_app):
    checks, graph = onboarding.graph_checks(synthetic_app, "cobol-mainframe", "qa/inventory.json")
    assert graph is None
    assert checks[0].status == onboarding.FAIL
    assert "python-pytest-bdd" in checks[0].detail


# ─────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────

def _stub_adapters(monkeypatch):
    """Keep the CLI tests offline: both adapters register and construct as stubs."""
    monkeypatch.setitem(tracker._ADAPTERS, "stub", lambda: _complete_stub(Tracker))
    monkeypatch.setitem(repo_host._ADAPTERS, "stub", lambda: _complete_stub(RepoHost))


def test_cli_exits_zero_when_there_are_only_warnings(synthetic_app, monkeypatch, capsys):
    _stub_adapters(monkeypatch)
    code = onboarding_check.main(["--root", str(synthetic_app), "--inventory", "qa/inventory.json",
                                  "--tracker", "stub", "--repo-host", "stub"])
    out = capsys.readouterr().out
    assert code == 0
    assert "WARN" in out and "backfill_markers.py" in out


def test_cli_strict_fails_on_warnings(synthetic_app, monkeypatch):
    _stub_adapters(monkeypatch)
    assert onboarding_check.main(["--root", str(synthetic_app), "--inventory", "qa/inventory.json",
                                  "--tracker", "stub", "--repo-host", "stub", "--strict"]) == 1


def test_cli_exits_one_on_a_fail(synthetic_app, monkeypatch):
    _stub_adapters(monkeypatch)
    assert onboarding_check.main(["--root", str(synthetic_app), "--inventory", "qa/inventory.json",
                                  "--tracker", "stub", "--repo-host", "stub",
                                  "--language", "cobol-mainframe"]) == 1


def test_cli_fails_on_an_unregistered_tracker(synthetic_app, monkeypatch):
    _stub_adapters(monkeypatch)
    assert onboarding_check.main(["--root", str(synthetic_app), "--inventory", "qa/inventory.json",
                                  "--tracker", "xray", "--repo-host", "stub"]) == 1


def test_cli_never_writes_into_the_application(synthetic_app, monkeypatch):
    _stub_adapters(monkeypatch)
    before = sorted(p.relative_to(synthetic_app) for p in synthetic_app.rglob("*"))
    onboarding_check.main(["--root", str(synthetic_app), "--inventory", "qa/inventory.json",
                           "--tracker", "stub", "--repo-host", "stub"])
    after = sorted(p.relative_to(synthetic_app) for p in synthetic_app.rglob("*"))
    assert before == after


def test_no_config_and_no_inventory_flag_is_a_readable_fail(tmp_path):
    _w(tmp_path, "features/a.feature", "Feature: A\n  Scenario: S\n    Given x\n")
    checks, graph = onboarding.graph_checks(tmp_path, "python-pytest-bdd", None)
    assert graph is None
    assert checks[0].status == onboarding.FAIL
    assert "--inventory" in checks[0].detail


# ─────────────────────────────────────────────────────────────
# Adapter defaults come from configuration, never from a product name
# ─────────────────────────────────────────────────────────────

def _register(monkeypatch, tracker_name, host_name):
    monkeypatch.setitem(tracker._ADAPTERS, tracker_name, lambda: _complete_stub(Tracker))
    monkeypatch.setitem(repo_host._ADAPTERS, host_name, lambda: _complete_stub(RepoHost))


def test_the_applications_own_config_chooses_the_adapters(synthetic_app, monkeypatch):
    _register(monkeypatch, "app-tracker", "app-host")
    _w(synthetic_app, "config/config.yaml",
       "tracker:\n  type: app-tracker\nrepo_host:\n  type: app-host\n")
    checks = onboarding.run_checks(synthetic_app, inventory_file="qa/inventory.json")
    assert "'app-tracker'" in _by_name(checks, "tracker adapter").detail
    assert "'app-host'" in _by_name(checks, "repo host adapter").detail


def test_without_an_app_config_the_deployments_types_are_used(synthetic_app, monkeypatch):
    _register(monkeypatch, "deploy-tracker", "deploy-host")
    monkeypatch.setattr(tracker, "configured_type", lambda: "deploy-tracker")
    monkeypatch.setattr(repo_host, "configured_type", lambda: "deploy-host")
    assert onboarding.configured_adapters(synthetic_app) == ("deploy-tracker", "deploy-host")


def test_an_explicit_adapter_beats_any_config(synthetic_app, monkeypatch):
    _register(monkeypatch, "app-tracker", "app-host")
    _register(monkeypatch, "chosen", "chosen-host")
    _w(synthetic_app, "config/config.yaml", "tracker:\n  type: app-tracker\n")
    checks = onboarding.run_checks(synthetic_app, inventory_file="qa/inventory.json",
                                   tracker="chosen", repo_host="chosen-host")
    assert "'chosen'" in _by_name(checks, "tracker adapter").detail


def test_an_unreadable_app_config_falls_back_instead_of_crashing(synthetic_app, monkeypatch):
    monkeypatch.setattr(tracker, "configured_type", lambda: "deploy-tracker")
    monkeypatch.setattr(repo_host, "configured_type", lambda: "deploy-host")
    _w(synthetic_app, "config/config.yaml", "tracker: [unclosed\n")
    assert onboarding.configured_adapters(synthetic_app) == ("deploy-tracker", "deploy-host")


def test_an_app_config_that_cannot_be_read_falls_back(synthetic_app, monkeypatch):
    """An I/O error (permissions, a directory where the file should be) falls
    back like malformed YAML does, rather than crashing the check."""
    monkeypatch.setattr(tracker, "configured_type", lambda: "deploy-tracker")
    monkeypatch.setattr(repo_host, "configured_type", lambda: "deploy-host")
    _w(synthetic_app, "config/config.yaml", "tracker:\n  type: app-tracker\n")
    real = Path.read_text

    def failing(self, *a, **k):
        if self.name == "config.yaml":
            raise PermissionError("denied")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", failing)
    assert onboarding.configured_adapters(synthetic_app) == ("deploy-tracker", "deploy-host")


# ── config.yaml against the framework's schema (P0-6) ────────────────────

def test_the_shipped_config_and_every_code_default_match_the_schema():
    """The schema names every key config.yaml holds and every code default:
    a setting added to the code without its key here fails this test."""
    from core import config_schema, impact_settings, ops_settings, test_selection
    assert config_schema.check_file() == []
    schema = config_schema.load_schema()

    def missing(defaults, spec, path):
        out = []
        for key, value in defaults.items():
            sub = spec.get(key, spec.get("*")) if isinstance(spec, dict) else None
            if sub is None:
                out.append(f"{path}.{key}")
            elif isinstance(value, dict) and isinstance(sub, dict):
                out += missing(value, sub, f"{path}.{key}")
        return out
    gaps = missing(ops_settings.DEFAULTS, schema, "")
    gaps += missing(impact_settings.DEFAULTS, schema["agents"]["agent0_impact"],
                    "agents.agent0_impact")
    gaps += missing(test_selection.DEFAULTS, schema["agents"]["agent4_runner"]["pr_selection"],
                    "agents.agent4_runner.pr_selection")
    assert gaps == [], f"add to config/config.schema.yaml: {gaps}"


def test_a_misspelt_or_mistyped_key_is_an_error_and_an_unread_one_a_warning():
    from core.config_schema import ERROR, WARNING, problems
    schema = {"budget": {"enabled": "bool", "per_story_usd": "number",
                         "estimates_usd": {"*": "number"}},
              "components": {"aliases": {"*": "list|str"}}}
    config = {"budget": {"enabeld": True,                      # typo -> error
                         "per_story_usd": "8",                 # string -> error
                         "estimates_usd": {"step_a": 1.5, "step_b": "x"},
                         "colour_of_the_sky": "blue"},         # unread -> warning
              "components": {"aliases": {"Any Name": ["x"], "Other": "y"}},
              "unknown_block_zz": {"k": 1}}
    found = {(p.path, p.severity) for p in problems(config, schema)}
    assert ("budget.enabeld", ERROR) in found
    assert ("budget.per_story_usd", ERROR) in found
    assert ("budget.estimates_usd.step_b", ERROR) in found
    assert ("budget.estimates_usd.step_a", ERROR) not in found
    assert ("budget.colour_of_the_sky", WARNING) in found
    assert ("unknown_block_zz", WARNING) in found
    assert not [p for p in found if p[0].startswith("components")], "data keys accepted"
    msg = [p.message for p in problems(config, schema) if p.path == "budget.enabeld"][0]
    assert "did you mean 'enabled'" in msg
    assert problems({"budget": {"enabled": None, "per_story_usd": None}}, schema) == [], \
        "null means: use the default"


def test_a_key_the_code_reads_is_accepted_and_an_error_stops_the_agent(tmp_path):
    """A setting the code reads with a default but the schema does not list
    yet is not reported; an ERROR stops the run with every problem listed,
    and the onboarding check FAILs on it."""
    from core import config_schema
    assert config_schema.problems({"budget": {"timezone": "UTC"}},
                                  {"budget": {"enabled": "bool"}}) == []
    (tmp_path / "config").mkdir()
    bad = tmp_path / "config" / "config.yaml"
    bad.write_text("budget:\n  per_story_usd: eight\n  enabeld: true\n", encoding="utf-8")
    with pytest.raises(config_schema.ConfigError) as e:
        config_schema.enforce(bad)
    assert "budget.per_story_usd" in str(e.value) and "budget.enabeld" in str(e.value)
    checks = onboarding.config_checks(tmp_path)
    assert {c.status for c in checks} == {onboarding.FAIL}
    assert config_schema.enforce() == [], "the shipped config passes"


def test_every_agent_checks_the_config_at_start():
    for name in ("agent0_impact", "agent1_analyst", "agent1_coverage", "agent2_coder",
                 "agent2_review_fix", "agent3_reviewer", "agent5_reporter"):
        src = (Path(__file__).resolve().parents[2] / "agents" / f"{name}.py").read_text()
        main = src[src.index("\ndef main("):]
        assert "enforce()" in main.split("\ndef ", 2)[1], name


# ── Packaging: two roots, the client template, the release (P0-1, P0-2) ──

REPO = Path(__file__).resolve().parents[2]


def _key_paths(cfg, spec, path=""):
    """Every key path of a config, not descending into maps keyed by data
    (the schema's "*"): their keys are the application's own."""
    out = set()
    for key, value in (cfg or {}).items():
        where = f"{path}.{key}" if path else key
        out.add(where)
        sub = spec.get(key) if isinstance(spec, dict) else None
        if isinstance(value, dict) and isinstance(sub, dict) and "*" not in sub:
            out |= _key_paths(value, sub, where)
    return out


def test_the_client_template_config_has_every_setting_and_matches_the_schema():
    """templates/client/config/config.yaml is a client's starting point: it
    passes the schema and holds every key this repository's config holds, so
    a client sees each setting with its comment (only data-keyed maps, the
    application's own names, may differ)."""
    from core import config_schema, yaml_io
    template = REPO / "templates" / "client" / "config" / "config.yaml"
    assert config_schema.check_file(template) == []
    schema = config_schema.load_schema()
    ours = _key_paths(yaml_io.load_file(REPO / "config" / "config.yaml"), schema)
    theirs = _key_paths(yaml_io.load_file(template), schema)
    assert sorted(ours - theirs) == [], "add these settings to the client template"
    assert sorted(theirs - ours) == [], "the client template holds settings the framework's config does not"


def test_the_project_root_and_its_folder_in_the_repository_come_from_the_environment(tmp_path):
    """QA_PROJECT_ROOT moves every project path and none of the framework's;
    the project's folder in its repository is QA_PROJECT_PATH, else found
    from the nearest .git."""
    import subprocess
    import sys
    (tmp_path / ".git").mkdir()
    project = tmp_path / "examples" / "shop"
    project.mkdir(parents=True)
    probe = ("from config import paths as p; print(p.FRAMEWORK_ROOT); print(p.PROJECT_ROOT); "
             "print(p.PROJECT_PATH_IN_REPO); print(p.PROMPTS_DIR); print(p.CONFIG_YAML); "
             "print(p.APP_CONTEXT_DIR); print(p.CONFIG_SCHEMA)")

    def paths(**env):
        base = {k: v for k, v in __import__("os").environ.items()
                if k not in ("QA_PROJECT_ROOT", "QA_PROJECT_PATH")}
        out = subprocess.run([sys.executable, "-c", probe], cwd=REPO, env={**base, **env},
                             capture_output=True, text=True, check=True).stdout.splitlines()
        return [Path(x) if i != 2 else x for i, x in enumerate(out)]

    fw, root, in_repo, prompts, cfg, notes, schema = paths(QA_PROJECT_ROOT=str(project))
    assert (fw, root, in_repo) == (REPO, project.resolve(), "examples/shop")
    assert prompts == REPO / "prompts" and schema == REPO / "config" / "config.schema.yaml"
    assert cfg == project.resolve() / "config" / "config.yaml"
    assert notes == project.resolve() / "prompts" / "app_context"
    assert paths(QA_PROJECT_ROOT=str(project), QA_PROJECT_PATH="qa/")[2] == "qa"
    fw, root, in_repo, *_ = paths()
    assert (fw, root, in_repo) == (REPO, REPO, "")


def test_client_sync_copies_the_runtime_files_and_check_fails_on_an_edited_copy(tmp_path):
    from scripts import client_sync
    assert client_sync.differences(REPO, REPO) == []           # this repository: nothing to do
    copied = client_sync.sync(tmp_path, REPO, "9.9.9")
    assert sorted(copied) == sorted(client_sync.RUNTIME_FILES)
    record = json.loads((tmp_path / client_sync.RECORD).read_text())
    assert record["framework_version"] == "9.9.9"
    assert client_sync.differences(tmp_path, REPO) == []
    (tmp_path / "pages" / "base_page.py").write_text("# edited\n")
    assert client_sync.differences(tmp_path, REPO) == ["pages/base_page.py"]
    assert client_sync.sync(tmp_path, REPO, "9.9.9") == ["pages/base_page.py"]
    # --new starts a project in an empty folder (from the image: `sync --new`):
    # the client template, then the runtime files and the pipeline; a file the
    # folder already has is kept.
    new = tmp_path / "new"
    (new / "config").mkdir(parents=True)
    (new / "config" / "config.yaml").write_text("mine\n")
    assert client_sync.main(["--root", str(new), "--new"]) == 0
    assert (new / "config" / "config.yaml").read_text() == "mine\n"
    assert (new / "README.md").read_bytes() == (REPO / "templates/client/README.md").read_bytes()
    assert (new / ".github/workflows/agent4_runner.yml").is_file()
    assert json.loads((new / client_sync.RECORD).read_text())["pipeline"] is True


def _settings_steps(root):
    """(workflow, action, its `secrets` input) of every settings step."""
    import yaml
    for wf in sorted((root / ".github" / "workflows").glob("*.yml")):
        for job in yaml.safe_load(wf.read_text())["jobs"].values():
            for step in job.get("steps") or []:
                given = (step.get("with") or {}).get("secrets")
                if given is not None:
                    yield wf.name, str(step["uses"]).rsplit("/", 1)[-1], str(given)


def test_a_projects_pipeline_is_handed_its_secrets_by_name(tmp_path, monkeypatch):
    """15 Dec 2026: the repository host held every schedule of four client
    workflows as possibly malicious - each handed a step every secret of the
    repository - until a person approved them. A project's copy names what
    its adapters declare and its login roles use, and nothing else; the input
    is still the JSON object the actions' scripts read."""
    from scripts import client_sync as cs
    from scripts.tracker_settings import settings
    from scripts.app_secrets import app_credentials
    client = tmp_path / "client"
    assert cs.main(["--root", str(client), "--new"]) == 0
    config = client / "config" / "config.yaml"
    config.write_text(config.read_text().replace("login_roles: []", "login_roles: [member]"))
    assert cs.differences(client, REPO), "a new login role: the workflows are out of date"
    cs.sync(client, REPO, "9.9.9")
    assert cs.differences(client, REPO) == []

    store = {"JIRA_URL": "https://t.test", "JIRA_API_TOKEN": 'a"b\\c\nd', "APP_USER_MEMBER": "m",
             "APP_PASSWORD": "p", "APP_USER_OTHER": "o", "UNRELATED": "never"}
    def as_the_host_does(given):
        """`${{ toJSON(secrets.X) }}` evaluated: an unset secret is null."""
        return json.loads(re.sub(r"\$\{\{ toJSON\(secrets\.(\w+)\) \}\}",
                                 lambda m: json.dumps(store.get(m.group(1))), given))
    steps = list(_settings_steps(client))
    assert len(steps) == len(list(_settings_steps(REPO))) - sum(
        1 for name, *_ in _settings_steps(REPO) if name[:-4] in FRAMEWORK_ONLY_WORKFLOWS)
    for name, action, given in steps:
        assert "toJSON(secrets)" not in given, (name, action)
        got = as_the_host_does(given)
        assert not {"UNRELATED", "APP_USER_OTHER"} & set(got), (name, action)
        if action == "app-secrets":
            assert app_credentials(got) == {"APP_USER_MEMBER": "m", "APP_PASSWORD": "p"}
        elif action == "tracker-settings":
            secret, _ = settings(["JIRA_URL", "JIRA_API_TOKEN", "JIRA_BOARD_ID"], got, {})
            assert secret == {k: store[k] for k in ("JIRA_URL", "JIRA_API_TOKEN")}

    # a project that declares no roles keeps its logins (a project from before
    # the setting), and the sync says what that means
    config.write_text(config.read_text().replace("  login_roles: [member]", ""))
    cs.sync(client, REPO, "9.9.9")
    by = {a: g for _, a, g in _settings_steps(client)}
    assert "toJSON(secrets)" in by["app-secrets"] and "toJSON(secrets)" not in by["model-settings"]


def test_a_projects_own_adapter_names_its_own_secrets(tmp_path):
    """The names come from the adapter the project configures, not from the
    framework's: another tracker's variables, from the project's module."""
    from scripts import client_sync as cs
    client = tmp_path / "client"
    (client / "config").mkdir(parents=True)
    (client / "adapters").mkdir()
    (client / "adapters" / "t.py").write_text(
        "from integrations import tracker\n"
        "tracker.register_adapter('othertool', lambda: None, required_env=['OTHER_TOKEN'])\n")
    (client / "config" / "config.yaml").write_text(
        "tracker:\n  type: othertool\n  adapter_module: adapters/t.py\n"
        "test_run:\n  login_roles: []\n")
    names = cs.secret_names(client)
    assert names["tracker"] == ["OTHER_TOKEN"] and names["application"] == []
    cs.sync(client, REPO, "9.9.9", pipeline=True)
    given = {a: g for _, a, g in _settings_steps(client)}
    assert "OTHER_TOKEN" in given["tracker-settings"] and "JIRA" not in given["tracker-settings"]


def test_a_sync_that_cannot_tell_the_secrets_writes_nothing(tmp_path, capsys, monkeypatch):
    """A config that cannot be read, an adapter that does not load, a role that
    makes no variable name: one line saying so, never workflows from a guess."""
    from integrations.github_rest import name_the_secrets
    from scripts import client_sync as cs
    client = tmp_path / "client"
    assert cs.main(["--root", str(client), "--new"]) == 0
    config, workflow = client / "config" / "config.yaml", client / ".github/workflows/setup.yml"
    good, before = config.read_text(), workflow.read_bytes()
    for broken, said in ((good.replace("login_roles: []", "login_roles: [a.b]"), "APP_USER_A.B"),
                         (good + "\nx: [unclosed\n", "cannot be read"),
                         (good.replace("\ntracker:\n", "\ntracker:\n  adapter_module: a/none.py\n"),
                          "did not load")):
        assert broken != good
        config.write_text(broken)
        for check in ([], ["--check"]):
            capsys.readouterr()
            assert cs.main(["--root", str(client), *check]) == 1
            err = capsys.readouterr().err
            assert said in err and "Traceback" not in err and len(err.splitlines()) == 1
        assert workflow.read_bytes() == before
    config.write_text(good)                                     # an adapter that hangs
    monkeypatch.setattr(cs, "_ANSWER_WITHIN_S", 0.01)
    assert cs.main(["--root", str(client)]) == 1
    assert "did not load within" in capsys.readouterr().err
    # more names than the host takes in one input: the whole object stays
    step = ("      - uses: ./.github/actions/app-secrets\n        with:\n"
            "          secrets: ${{ toJSON(secrets) }}\n")
    assert name_the_secrets(step, {"application": [f"APP_USER_R{i}" for i in range(900)]}) == step
    assert "toJSON(secrets)" not in name_the_secrets(step, {"application": ["APP_PASSWORD"]})


def test_the_login_secrets_of_a_role_cover_every_environment_and_worker(monkeypatch):
    from core import test_run
    cfg = {"test_run": {"login_roles": ["member"], "test_data": "per_worker", "workers": 2},
           "environments": {"staging": {"credentials_suffix": "stg"}}}
    names = test_run.credential_names(cfg)
    assert {"APP_USER_MEMBER", "APP_USER_MEMBER_W2", "APP_USER_MEMBER_STG", "APP_USER_MEMBER_STG_W1",
            "APP_PASSWORD", "APP_PASSWORD_MEMBER", "APP_PASSWORD_STG_W2"} <= set(names)
    for env in ("", "staging"):                     # the project's workers, not this suite's
        for worker in ("", "gw0", "gw1"):
            monkeypatch.setenv("QA_ENV", env)
            monkeypatch.setenv("PYTEST_XDIST_WORKER", worker)
            for user, passwords in test_run.credential_variables("member", cfg):
                assert {user, *passwords} <= set(names), (env, worker)
    assert test_run.credential_names({"test_run": {"login_roles": []}}) == []
    assert test_run.credential_names({}) is None
    with pytest.raises(RuntimeError, match="test_run.login_roles"):
        test_run.credentials("nobody", cfg)


def test_the_setup_check_reads_named_secrets_and_declared_roles_right():
    """A secret a project's workflow names for a settings action may be on
    either tab, and a login role is right only when declared and set."""
    from scripts import setup
    refs = {("secrets", "JIRA_URL"): ["a.yml"], ("secrets", "APP_USER_MEMBER"): ["a.yml"],
            ("secrets", "GH_PAT"): ["a.yml"], ("vars", "LLM_MODEL"): ["a.yml"]}
    assert set(setup.handed_by_name(refs)) == {("secrets", "GH_PAT"), ("vars", "LLM_MODEL")}
    def status(roles, secrets):
        cfg = {"test_run": {} if roles is None else {"login_roles": roles}}
        return setup.login_roles_check(cfg, {"secrets": secrets, "variables": []}).status
    assert status(None, []) == setup.WARN
    assert status([], []) == status(["member"], ["APP_USER_MEMBER", "APP_PASSWORD"]) == setup.OK
    assert status(["member"], []) == status([], ["APP_USER_MEMBER"]) == setup.FAIL


def test_a_release_tag_must_match_the_code_and_the_changelog():
    from scripts import release
    log = "# Changelog\n\n## [Unreleased]\n\n## [1.2.0] - 2027-01-01\n\n### Fixed\n- x\n\n## [1.1.0] - 2026-12-01\n- y\n"
    assert release.notes("1.2.0", log) == "### Fixed\n- x"
    assert release.notes("1.1.0", log) == "- y"
    assert release.notes("1.3.0", log) is None
    assert release.tag_problems("v1.2.0", "1.2.0", log) == []
    assert any("does not match core/version.py" in p
               for p in release.tag_problems("v1.1.0", "1.2.0", log))
    assert any("no section" in p for p in release.tag_problems("v1.3.0", "1.3.0", log))
    assert any("not a semantic version" in p for p in release.tag_problems("v1.2", "1.2", log))
    assert any("does not start with 'v'" in p for p in release.tag_problems("1.2.0", "1.2.0", log))
    assert release.is_prerelease("1.0.0-rc.1") and not release.is_prerelease("1.0.0")
    from core.version import __version__
    changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    assert release.notes(__version__, changelog), "CHANGELOG.md needs a section for core/version.py"


def test_a_release_archive_runs_a_client_project_made_from_the_template(tmp_path):
    """The archive holds the framework and none of this repository's own
    project, and a project made from its template syncs, passes the schema,
    collects and reaches the onboarding check's inventory step, with nothing
    from this repository on the path (scripts/release.py --smoke)."""
    from scripts import release
    tarball, _ = release.archive("0.0.0-test", tmp_path / "dist")
    assert release.smoke(tarball, tmp_path / "work") == []


def test_the_contents_check_names_a_project_file_that_reached_the_archive(tmp_path):
    from scripts import client_sync, release
    for rel in release.REQUIRED + client_sync.pipeline_files():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("x")
    assert release.contents_problems(tmp_path) == []
    (tmp_path / ".github/workflows/agent4_runner.yml").unlink()
    assert release.contents_problems(tmp_path) == [
        "missing the client pipeline's .github/workflows/agent4_runner.yml"]
    (tmp_path / ".github/workflows/agent4_runner.yml").write_text("x")
    (tmp_path / ".github/workflows/release.yml").write_text("x")
    assert release.contents_problems(tmp_path) == [
        "holds the repository's own project file .github/workflows/release.yml"]
    (tmp_path / ".github/workflows/release.yml").unlink()
    (tmp_path / "pages" / "login_page.py").write_text("x")
    (tmp_path / "features").mkdir()
    assert release.contents_problems(tmp_path) == [
        "holds the repository's own project file features",
        "holds the repository's own project file pages/login_page.py"]


# ── Projects in folders of this repository (P0-4, scripts/qa_project.py) ──

def test_a_run_is_for_the_folder_named_or_the_one_all_changed_files_are_in(tmp_path):
    from scripts import qa_project
    for folder in ("examples/shop", "examples/shop2"):
        (tmp_path / folder / "config").mkdir(parents=True)
        (tmp_path / folder / "config" / "config.yaml").write_text("{}")
    (tmp_path / "templates" / "client" / "config").mkdir(parents=True)
    (tmp_path / "templates" / "client" / "config" / "config.yaml").write_text("{}")
    folders = qa_project.project_folders(tmp_path)
    assert folders == ["examples/shop", "examples/shop2"], "a template is not a project"
    assert qa_project.check_folder(" examples/shop/ ", tmp_path) == "examples/shop"
    assert qa_project.check_folder("", tmp_path) == "" == qa_project.check_folder(".", tmp_path)
    for bad in ("examples/none", "../etc", "examples/shop;rm -rf /", "-x"):
        with pytest.raises(ValueError):
            qa_project.check_folder(bad, tmp_path)
    of = qa_project.folder_of
    assert of(["examples/shop/pages/a.py", "examples/shop/features/b.feature"], folders) == "examples/shop"
    assert of(["examples/shop2/pages/a.py"], folders) == "examples/shop2", "longest folder wins"
    assert of(["examples/shop/pages/a.py", "core/x.py"], folders) == "", "a framework change: root"
    assert of(["examples/shop/a", "examples/shop2/b"], folders) == ""
    assert of(["pages/x.py"], folders) == "" and of([], folders) == ""


def test_the_root_project_sets_only_qa_dir_and_a_folder_sets_its_roots(tmp_path):
    from scripts import qa_project
    assert qa_project.environment("", tmp_path) == {"QA_DIR": "."}
    env = qa_project.environment("examples/shop", tmp_path)
    assert env == {"QA_DIR": "examples/shop", "QA_PROJECT_PATH": "examples/shop",
                   "QA_PROJECT_ROOT": str(tmp_path / "examples/shop"),
                   "PYTHONPATH": str(tmp_path)}
    qa_project.link_reports("examples/shop", tmp_path)
    assert (tmp_path / "reports").resolve() == (tmp_path / "examples/shop/reports").resolve()
    qa_project.link_reports("", tmp_path)                       # the root: nothing to do


def test_every_project_folder_is_a_complete_project_in_step_with_the_framework():
    """Each examples/<app>: its config passes the schema, its runtime files are
    the framework's (client_sync --check), and its tracker scope is its own -
    the root project excludes its labels, so no story is processed twice."""
    from core import config_schema, yaml_io
    from scripts import client_sync, qa_project
    folders = qa_project.project_folders(REPO)
    assert folders, "examples/ holds at least the second application's project"
    root_scope = (yaml_io.load_file(REPO / "config" / "config.yaml")["tracker"].get("scope") or {})
    for folder in folders:
        project = REPO / folder
        assert config_schema.check_file(project / "config" / "config.yaml") == [], folder
        assert client_sync.differences(project, REPO) == [], \
            f"python -m scripts.client_sync --root {folder}"
        labels = (yaml_io.load_file(project / "config" / "config.yaml")["tracker"]
                  .get("scope") or {}).get("labels") or []
        assert labels, f"{folder}: tracker.scope.labels names the project's stories"
        assert set(labels) <= set(root_scope.get("excluded_labels") or []), \
            f"the root config's tracker.scope.excluded_labels must hold {labels}"


def test_every_workflow_started_for_a_project_accepts_its_folder():
    """The hand-off passes `project` to the workflow it starts
    (core/handoff.project_inputs); a workflow without the input would refuse
    the start."""
    from core import yaml_io
    workflows = yaml_io.load_file(REPO / "config" / "config.yaml")["handoff"]["workflows"]
    for key in ("agent1_analyst", "agent2_coder"):
        wf = yaml_io.load_file(REPO / ".github" / "workflows" / workflows[key])
        on = wf.get("on") or wf.get(True)
        assert "project" in on["workflow_dispatch"]["inputs"], workflows[key]


# ── One command for any CI system, and the container image (P1-9) ──

@pytest.mark.filterwarnings("ignore:.*found in sys.modules after import of package:RuntimeWarning")
def test_every_qa_command_runs_the_module_its_workflow_runs(tmp_path, capsys):
    import importlib.util
    from scripts import qa
    missing = [m for m, _ in qa.COMMANDS.values() if importlib.util.find_spec(m) is None]
    assert missing == []
    assert qa.main(["version"]) == 0
    assert "qa-agents-framework " in capsys.readouterr().out
    assert qa.main(["no-such-command"]) == 2
    assert qa.main(["sync", "--root", str(tmp_path), "--check"]) == 1, \
        "the module's own exit code comes back unchanged"
    assert qa.main(["sync", "--root", str(REPO), "--check"]) == 0


# The release-only workflows: what a client repository does NOT run.
FRAMEWORK_ONLY_WORKFLOWS = {"container", "prompt_regression", "release", "security"}


def test_a_client_repository_runs_the_frameworks_own_pipeline(tmp_path):
    """A project in its own repository runs the SAME workflows the framework
    runs - Agents 0 to 5, the hand-off, the sweeper, the health checks - copied
    by client_sync and hash-checked, not a reduced template of its own (10 Dec
    2026: the template ran the browser tests and Agents 1-3 only, L64)."""
    from scripts import client_sync as cs
    every = {p.stem for p in (REPO / ".github" / "workflows").glob("*.yml")}
    files = cs.pipeline_files()
    workflows = {Path(f).stem for f in files if f.startswith(".github/workflows/")}
    assert workflows == every - FRAMEWORK_ONLY_WORKFLOWS, \
        "a new workflow: add it to pipelines.client_files (core/ops_settings.py) or the framework-only set"
    used = {m for f in files if f.startswith(".github/workflows/")
            for m in re.findall(r"uses: \./(?:base/)?(\.github/actions/[\w-]+)", (REPO / f).read_text())}
    assert {f"{u}/action.yml" for u in used} <= set(files), "an action a synced workflow uses"
    assert not (REPO / "templates" / "client" / ".github").exists(), \
        "the client's workflows come from client_sync, never a template copy"

    client = tmp_path / "client"
    (client / ".git").mkdir(parents=True)                       # a repository's root
    (client / cs.RECORD).write_text('{"framework_ref": "0123abc"}')   # tried before a release
    copied = cs.sync(client, REPO, "9.9.9")
    assert set(files) <= set(copied)
    record = json.loads((client / cs.RECORD).read_text())
    assert record["pipeline"] is True and set(files) <= set(record["files"])
    assert record["framework_ref"] == "0123abc"
    assert cs.differences(client, REPO) == []
    wf = client / ".github" / "workflows" / "agent4_runner.yml"
    wf.write_text(wf.read_text() + "# edited\n")
    assert cs.differences(client, REPO) == [".github/workflows/agent4_runner.yml"]

    folder = tmp_path / "folder"                                # examples/<app>: no .git
    folder.mkdir()
    cs.sync(folder, REPO, "9.9.9")
    assert not (folder / ".github").exists()
    assert "pipeline" not in json.loads((folder / cs.RECORD).read_text())


def test_every_synced_job_finds_the_framework_before_it_uses_it():
    """In a client repository the framework's code is the pinned release in
    .qa-framework/, not the checkout: every job of a synced workflow calls the
    qa-framework action after its last checkout and before it sets up Python,
    and calls the framework's files through $QA_FRAMEWORK_ROOT."""
    import yaml
    from scripts import client_sync as cs
    bare = re.compile(r"(?<![\w/$\"{])(scripts/[\w.]+\.(py|sh)|core/[\w.]+\.py|"
                      r"-r (base/)?requirements\.(lock|txt))")
    for f in cs.pipeline_files():
        if not f.startswith(".github/workflows/"):
            continue
        name = Path(f).stem
        wf = yaml.safe_load((REPO / f).read_text())
        for job_name, job in wf["jobs"].items():
            steps = job.get("steps", [])
            uses = [str(s.get("uses", "")) for s in steps]
            checkouts = [i for i, u in enumerate(uses) if u.startswith("actions/checkout@")]
            if not checkouts:
                continue
            where = [i for i, u in enumerate(uses) if u.endswith("/.github/actions/qa-framework")]
            assert len(where) == 1, (name, job_name)
            assert where[0] > checkouts[-1], (name, job_name, "after the last checkout")
            python = [i for i, u in enumerate(uses) if u.startswith("actions/setup-python@")]
            assert not python or where[0] < python[0], (name, job_name)
            # Image mode: the job runs in the framework's image when QA_IMAGE is
            # set (empty: on the runner), with the runner's own bash, and what
            # the image already has - Python, the dependencies, the browsers -
            # is not installed again.
            assert job.get("container") == "${{ vars.QA_IMAGE }}", (name, job_name)
            assert job["defaults"]["run"]["shell"] == "bash -e {0}", (name, job_name)
            for s in steps:
                installs = ("setup-python@" in str(s.get("uses", ""))
                            or re.search(r"\bpip install\b", str(s.get("run", "")))
                            or "install_browser.sh" in str(s.get("run", ""))
                            or "ms-playwright" in str(s.get("with", "")))
                # ...skipped, or - when a later step reads its outcome - run
                # and succeeding at once (Agent 3 on #720: the hand-off and
                # the browser run read steps.deps / steps.browser).
                read_later = s.get("id") and f"steps.{s['id']}." in (REPO / f).read_text()
                if installs and read_later:
                    assert "QA_IN_IMAGE" not in str(s.get("if")), (name, job_name, s.get("name"))
                    commands = [ln.strip() for ln in str(s.get("run")).splitlines()
                                if ln.strip() and not ln.strip().startswith("#")]
                    assert commands[0].startswith('if [ "${QA_IN_IMAGE:-}" = "true" ]; then'), (
                        name, job_name, s.get("name"))
                else:
                    assert not installs or "env.QA_IN_IMAGE != 'true'" in str(s.get("if")), (
                        name, job_name, s.get("name"))
            for i in python:                  # a client's lock files are the release's
                dep = str((steps[i].get("with") or {}).get("cache-dependency-path") or "")
                assert not dep or ".qa-framework/" in dep, (name, job_name, dep)
            for s in steps:
                for line in str(s.get("run", "")).splitlines():
                    if line.strip().startswith("#"):
                        continue
                    assert not bare.search(line), (name, job_name, line)


def test_a_framework_without_the_pipeline_is_refused_not_skipped(tmp_path, capsys):
    """A release archive or image built without the agent workflows: the sync
    says which files the framework lacks instead of syncing the rest quietly
    (10 Dec 2026: the archive and the image left out .github entirely)."""
    from scripts import client_sync as cs
    framework = tmp_path / "framework"
    for rel in cs.RUNTIME_FILES:
        (framework / rel).parent.mkdir(parents=True, exist_ok=True)
        (framework / rel).write_text("x")
    client = tmp_path / "client"
    (client / ".git").mkdir(parents=True)
    assert set(cs.missing_in_framework(client, framework)) == set(cs.pipeline_files())
    with pytest.raises(FileNotFoundError, match="agent4_runner.yml"):
        cs.sync(client, framework, "9.9.9")
    assert cs.sync(client, framework, "9.9.9", pipeline=False)          # runtime files only


def test_every_tool_a_synced_workflow_calls_is_in_the_image():
    """A client's jobs run in the framework's image in image mode, which has
    only what the Dockerfile installs on a slim Python base: a command-line
    tool a synced workflow or action calls (beyond the shell's own) must be
    installed there (Agent 3 on #720: gh and unzip were not)."""
    import yaml
    from scripts import client_sync as cs
    dockerfile = (REPO / "Dockerfile").read_text(encoding="utf-8")
    apt = re.search(r"apt-get install -y --no-install-recommends ([^\\\n]+)", dockerfile).group(1).split()
    in_image = set(apt) | {"gh"} if "dpkg -i /tmp/deps/gh.deb" in dockerfile else set(apt)
    watched = {"gh", "unzip", "zip", "jq", "yq", "curl", "wget", "node", "npm", "npx", "sudo",
               "apt-get", "docker", "xvfb-run", "git"}
    used = set()
    for f in cs.pipeline_files():
        doc = yaml.safe_load((REPO / f).read_text())
        jobs = doc.get("jobs") or {"action": (doc.get("runs") or {})}
        for job in jobs.values():
            for step in job.get("steps") or []:
                for line in str(step.get("run", "")).splitlines():
                    if line.strip().startswith("#"):
                        continue
                    used |= {t for t in watched
                             if re.search(rf"(^|[\s|;&(`$]){re.escape(t)}(\s|$)", line.strip())}
    used.discard("docker")              # only named in an error message's advice
    assert used <= in_image, sorted(used - in_image)
    # what the pipeline calls today: gh (GitHub Pages' check); the jobs' own
    # steps call git from Python (scripts/reports_store.py), bash (the
    # browser install) and pytest (the unit gate)
    assert {"gh"} <= used
    jobs = (REPO / "scripts" / "qa_job.py").read_text(encoding="utf-8")
    assert set(re.findall(r'\["(bash|pytest|git)"', jobs)) == {"bash", "pytest"}
    assert "git" in apt


def test_every_flow_a_synced_workflow_runs_is_a_qa_command():
    """The image's entry point is `python -m scripts.qa <command>`: every
    module a client's pipeline runs - the agents, Agent 4's steps and report,
    Agent 0's reconciler and proposals, the state flows after a merge, the
    sweeper, the health, inventory and reports runs, the housekeeping - is one
    of its commands, so another CI system reaches all of it from the image."""
    from scripts import client_sync as cs
    from scripts.qa import COMMANDS
    offered = {m for m, _ in COMMANDS.values()}
    used = set()
    for rel in cs.pipeline_files():
        if rel.startswith(".github/workflows/"):
            used |= set(re.findall(r"python3? -m ((?:agents|core|scripts|inventory_tools)\.\w+)",
                                   (REPO / rel).read_text()))
    assert used - offered - {"scripts.qa"} == set(), sorted(used - offered)


def test_every_local_action_is_used_from_a_checkout_the_job_has():
    """A step's `uses: ./<folder>/.github/actions/<name>` resolves against the
    job's own checkouts: Agent 0's pull-request job checks out into base/ and
    head/, nothing at the workspace's root, so `./.github/actions/...` there
    would not exist (Agent 3 on #656, 10 Dec 2026). Every action named exists."""
    import yaml
    wrong = []
    for wf in sorted((REPO / ".github" / "workflows").glob("*.yml")):
        for job_name, job in yaml.safe_load(wf.read_text())["jobs"].items():
            steps = job.get("steps", [])
            trees = {str((s.get("with") or {}).get("path") or ".").strip("./") or "."
                     for s in steps if str(s.get("uses", "")).startswith("actions/checkout@")}
            # ...or the project a step writes there from the framework's image
            # (`client_sync --new`: the pipeline's actions with it).
            if any("client_sync --root \"$GITHUB_WORKSPACE\" --new" in str(s.get("run", "")) for s in steps):
                trees.add(".")
            for s in steps:
                uses = str(s.get("uses", ""))
                if not uses.startswith("./"):
                    continue
                folder, _, action = uses[2:].partition(".github/actions/")
                folder = folder.strip("/") or "."
                if folder not in trees:
                    wrong.append(f"{wf.name}:{job_name}: {uses} (checkouts: {sorted(trees)})")
                if not (REPO / ".github" / "actions" / action / "action.yml").is_file():
                    wrong.append(f"{wf.name}:{job_name}: {uses} names no action")
    assert not wrong, wrong


def test_the_unit_gate_and_the_copy_check_know_which_repository_they_run_in():
    from core import job_runner as jr
    from scripts.qa_job import JOBS
    by = {s.id: s for s in JOBS["agent4-test"].steps}
    for self_, unit, check in (("true", True, False), ("false", False, True)):
        c = jr.Ctx("push", {}, base_env={"QA_FRAMEWORK_SELF": self_, "QA_PROJECT_ROOT": "/p"},
                   files={})
        assert by["unit"].when(c) is unit and by["sync_check"].when(c) is check
    argv = jr.argv_of(by["sync_check"], jr.Ctx("push", {}, base_env={"QA_PROJECT_ROOT": "/p"}))
    assert argv[2:] == ["scripts.client_sync", "--root", "/p", "--check"]
    assert by["unit"].creds == (), "the unit gate runs the pull request's code: no credential"
    action = (REPO / ".github/actions/qa-framework/action.yml").read_text()
    assert ".framework-version" in action and "path: .qa-framework" in action
    assert "ref: ${{ steps.where.outputs.ref }}" in action


def test_the_image_leaves_out_what_the_release_archive_leaves_out():
    """The container image and the release archive are the same framework:
    .dockerignore must leave out every path the archive does."""
    from scripts import release
    ignored = {line.strip().rstrip("/") for line in
               (REPO / ".dockerignore").read_text(encoding="utf-8").splitlines()
               if line.strip() and not line.startswith("#")}
    assert set(release.LEFT_OUT) <= ignored, sorted(set(release.LEFT_OUT) - ignored)
    for folder, kept in release.KEPT_IN.items():
        assert f"{folder}/*" in ignored and all(f"!{folder}/{k}" in ignored for k in kept)
    dockerfile = (REPO / "Dockerfile").read_text(encoding="utf-8")
    assert "runtime_lock.py" in dockerfile and "--require-hashes -r /tmp/deps/runtime.lock" in dockerfile
    assert 'ENTRYPOINT ["python", "-m", "scripts.qa"]' in dockerfile
    assert "QA_PROJECT_ROOT=/project" in dockerfile
    assert 'org.opencontainers.image.licenses="MIT"' in dockerfile
    # Every browser a project's test_run may list is in the shipped image: a
    # project consuming it with firefox or webkit found only chromium (10 Dec
    # 2026). A narrower image is a build argument, not a different Dockerfile.
    from core.test_run import BROWSERS
    import re as _re
    default = _re.search(r'^ARG BROWSERS="([^"]+)"', dockerfile, _re.M)
    assert default and set(default.group(1).split()) == set(BROWSERS)
    assert "playwright install --with-deps ${BROWSERS}" in dockerfile
    # Agent 4's report step runs in the image: a Java runtime and the pinned
    # Allure CLI installed at build time where the step looks (QA_ALLURE_HOME) -
    # the slim base has no Java, and a project's CI may not reach the download.
    assert "openjdk-17-jre-headless" in dockerfile and "QA_ALLURE_HOME=/opt/allure" in dockerfile
    assert "from scripts.agent4_steps import _allure_cli" in dockerfile
    assert (REPO / "LICENSE").read_text(encoding="utf-8").startswith("MIT License\n\nCopyright (c) ")


def test_the_image_names_no_application_of_this_repository():
    """The image is reused by other projects: no file it ships names this
    repository's own applications - their names, hosts, tracker key prefixes,
    login roles (10 Dec 2026: workflow inputs gave this repository's own issue
    keys as examples, the manual described this repository's application). The
    identifiers come
    from those projects, so a new example project is covered with no edit."""
    from scripts import release
    ids = release.app_identifiers()
    assert {"application name (the root project)", "login role (the root project)"} <= set(ids.values())
    assert any(v.startswith("tracker key prefix") for v in ids.values())
    files = release.image_files()
    assert "core/version.py" in files and "docs/UPGRADING.md" in files
    # ...and the manual a project consuming the image reads (no access to
    # this repository needed - 1 Jan 2027: only the upgrade notes were in it)
    assert {"docs/GUIDE.md", "docs/REUSE_FOR_NEW_PROJECT.md", "docs/INVENTORY.md"} <= set(files)
    assert not {"docs/TEST_TRACK.md", "docs/DECISIONS.md", "docs/BACKLOG.md"} & set(files)
    assert not any(f.startswith(("features/", "app_inventory/", "tests/unit/")) for f in files)
    assert release.neutrality_problems(release.ROOT, ids, files) == []


def test_a_login_role_is_found_however_the_features_word_the_sign_in(tmp_path):
    """The roles come from the login variables a project's own files name, not
    only from features worded "I log in as a "<role>" user"."""
    from scripts import release
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.yaml").write_text(
        "app_under_test:\n  name: Shop\n  base_url: https://shop.example.test\n", encoding="utf-8")
    (tmp_path / "tests" / "step_defs").mkdir(parents=True)
    (tmp_path / "tests" / "step_defs" / "test_admin.py").write_text(
        'ROLE_VARS = ("APP_USER_ADMIN_W1", "APP_USER_<ROLE>")\n', encoding="utf-8")
    (tmp_path / "features").mkdir()
    (tmp_path / "features" / "admin.feature").write_text(
        "Feature: a\n  # JIRA: SHOP-12 (hash: 0)\n  Scenario: b\n    Given I am logged in as the admin\n",
        encoding="utf-8")
    ids = release.app_identifiers(tmp_path)
    assert {"Shop", "shop.example.test", "SHOP-", "APP_USER_ADMIN"} <= set(ids)
    assert not any("ROLE" in i for i in ids)


def test_dockerignore_patterns_read_as_docker_reads_them():
    """`*` stops at a slash and `**` crosses folders, as in Docker - fnmatch's
    `*` crosses slashes, so `!docs/*.md` would have kept docs/a/b.md too."""
    from scripts.release import _dockerignore_regex as rx
    assert rx("docs/*.md").match("docs/UPGRADING.md") and not rx("docs/*.md").match("docs/a/b.md")
    assert rx("**/__pycache__").match("core/x/__pycache__/m.pyc")
    assert rx("**/*.pyc").match("a.pyc") and rx("**/*.pyc").match("core/a.pyc")
    assert rx("examples").match("examples/todomvc/config/config.yaml")
    assert not rx("examples").match("examples_x/a.py")


def test_the_image_installs_the_lock_without_the_dev_only_tools():
    """The image ships what a project, an agent or a report runs - not the
    framework's own lint tools (ShellCheck's binary is GPL-3.0)."""
    from scripts import runtime_lock
    req = (REPO / "requirements.txt").read_text(encoding="utf-8")
    lock = (REPO / "requirements.lock").read_text(encoding="utf-8")
    assert runtime_lock.dev_only(req) == {"actionlint-py", "shellcheck-py"}
    out = runtime_lock.runtime_lock(req, lock)
    names = lambda text: {runtime_lock._norm(m) for m in re.findall(r"(?m)^([A-Za-z0-9][\w.-]*)==", text)}  # noqa: E731
    assert names(out) == names(lock) - {"actionlint-py", "shellcheck-py"}
    dropped = sum("\n".join(lines).count("--hash=") for n, lines in runtime_lock.entries(lock)
                  if n in {"actionlint-py", "shellcheck-py"})
    assert out.count("--hash=") == lock.count("--hash=") - dropped     # every hash kept
    # a dev-only package another one needs is refused, never left out quietly
    with pytest.raises(SystemExit, match="needs the dev-only"):
        runtime_lock.runtime_lock(req, lock + "orjson==1.0 \\\n    --hash=sha256:aa\n    # via shellcheck-py\n")
    # ...and the other half, which the framework's own unit gate installs in
    # the image: only the dev-only entries, every hash kept.
    dev = runtime_lock.dev_lock(req, lock)
    assert names(dev) == {"actionlint-py", "shellcheck-py"} and dev.count("--hash=") == dropped


# ── P2-16: the setup check (scripts/setup.py, .github/workflows/setup.yml) ──
# One list of what the agents need, by name only; --apply creates the missing
# repository labels and nothing else; the tracker's types are only checked.

from scripts import setup as setup_script  # noqa: E402

_ROOT = Path(__file__).resolve().parents[2]


def test_every_setting_the_workflows_read_is_judged_by_name_and_tab():
    refs = {("secrets", "JIRA_API_TOKEN"): ["a.yml"], ("vars", "JIRA_URL"): ["a.yml"],
            ("vars", "JIRA_BOARD_ID"): ["b.yml"], ("secrets", "OPENAI_API_KEY"): ["a.yml"],
            ("secrets", "GH_PAT"): ["a.yml"]}
    env = {"JIRA_API_TOKEN": ("secrets", "JIRA_API_TOKEN"), "JIRA_URL": ("vars", "JIRA_URL"),
           "OPENAI_API_KEY": ("secrets", "OPENAI_API_KEY")}
    present = {"secrets": ["JIRA_API_TOKEN", "JIRA_URL"], "variables": []}
    got = {c.name: c.status for c in setup_script.settings_checks(refs, env, present)}
    assert got == {"settings: secrets.JIRA_API_TOKEN": onboarding.OK,
                   "settings: vars.JIRA_URL": onboarding.FAIL,          # on the wrong tab
                   "settings: secrets.OPENAI_API_KEY": onboarding.FAIL,  # required, missing
                   "settings: vars.JIRA_BOARD_ID": onboarding.WARN}      # optional; GH_PAT: identity
    [unlisted] = setup_script.settings_checks(refs, env, None, "HTTP 403")
    assert unlisted.status == onboarding.WARN and "HTTP 403" in unlisted.detail


def test_a_clients_release_settings_are_checked_only_in_a_client():
    refs = {("vars", "QA_FRAMEWORK_REPO"): ["agent4_runner.yml"],
            ("secrets", "QA_FRAMEWORK_TOKEN"): ["agent4_runner.yml"]}
    none = {"secrets": [], "variables": []}
    assert setup_script.settings_checks(refs, {}, none) == []            # the framework's own
    got = {c.name: c.status for c in setup_script.settings_checks(refs, {}, none, client=True)}
    assert got == {"settings: vars.QA_FRAMEWORK_REPO": onboarding.FAIL,  # the release is read from it
                   "settings: secrets.QA_FRAMEWORK_TOKEN": onboarding.WARN}  # a public release needs none
    # A client run in the framework's image (QA_IMAGE) reads no release: the
    # framework repository is then optional, never required.
    refs[("vars", "QA_IMAGE")] = ["agent4_runner.yml"]
    image = {"secrets": [], "variables": ["QA_IMAGE"]}
    got = {c.name: c.status for c in setup_script.settings_checks(refs, {}, image, client=True)}
    assert got == {"settings: vars.QA_IMAGE": onboarding.OK,
                   "settings: vars.QA_FRAMEWORK_REPO": onboarding.WARN,
                   "settings: secrets.QA_FRAMEWORK_TOKEN": onboarding.WARN}
    assert setup_script.settings_checks(refs, {}, none) == []


def test_the_login_secrets_are_found_by_their_names_not_a_role_list():
    """No workflow names a login role (scripts/app_secrets.py), so the setup
    check finds APP_USER_<ROLE> / APP_PASSWORD by name."""
    ok = setup_script.login_check({"secrets": ["APP_USER_ADMIN", "APP_PASSWORD", "JIRA_API_TOKEN"]})
    assert ok.status == onboarding.OK and ok.detail == "set: APP_PASSWORD, APP_USER_ADMIN"
    assert setup_script.login_check({"secrets": ["APP_USER_ADMIN"]}).status == onboarding.FAIL
    assert setup_script.login_check({"secrets": []}).status == onboarding.WARN
    assert setup_script.login_check(None).status == onboarding.WARN
    env = {"APP_SECRET_NAMES": "APP_PASSWORD_ADMIN,APP_USER_ADMIN"}  # pragma: allowlist secret
    assert setup_script.login_check(None, env, from_environment=True).status == onboarding.OK


def test_only_the_applications_login_secrets_are_handed_on(monkeypatch, tmp_path, capsys):
    from scripts import app_secrets
    secrets = {"APP_USER_REGISTERED": "u", "APP_USER_ADMIN_W2": "a", "APP_PASSWORD": "p",
               "APP_PASSWORD_ADMIN_STAGING": "q", "APP_USERX": "no", "APP_USER_": "no",
               "JIRA_API_TOKEN": "no", "OPENAI_API_KEY": "no", "github_token": "no",
               "APP_USER_EMPTY": ""}
    assert sorted(app_secrets.app_credentials(secrets)) == [
        "APP_PASSWORD", "APP_PASSWORD_ADMIN_STAGING", "APP_USER_ADMIN_W2", "APP_USER_REGISTERED"]
    for k in ("GITHUB_ACTIONS", "GITHUB_ENV", "TF_BUILD", "GITLAB_CI", "JENKINS_URL",
              "QA_ENV_FILE", "GITHUB_RUN_ID", "GITHUB_SHA", "GITHUB_OUTPUT",
              "GITHUB_STEP_SUMMARY", "GITHUB_EVENT_PATH"):
        monkeypatch.delenv(k, raising=False)
    envfile = tmp_path / "env"
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_ENV", str(envfile))
    monkeypatch.setenv("APP_SECRETS_JSON", json.dumps(secrets))
    assert app_secrets.main([]) == 0
    assert set(envfile.read_text().splitlines()) == {
        "APP_USER_REGISTERED=u", "APP_USER_ADMIN_W2=a", "APP_PASSWORD=p", "APP_PASSWORD_ADMIN_STAGING=q"}
    out = capsys.readouterr().out
    assert "=u" not in out and "=p" not in out                          # names only, never a value
    envfile.write_text("")
    assert app_secrets.main(["--names-only"]) == 0
    assert envfile.read_text() == ("APP_SECRET_NAMES=APP_PASSWORD,APP_PASSWORD_ADMIN_STAGING,"
                                   "APP_USER_ADMIN_W2,APP_USER_REGISTERED\n")
    # no channel for the job's environment: the values never reach the log
    monkeypatch.delenv("GITHUB_ENV")
    assert app_secrets.main([]) == 1
    out = capsys.readouterr().out
    assert "APP_USER_REGISTERED" in out and "=u" not in out and "u\n" not in out
    monkeypatch.setenv("APP_SECRETS_JSON", "[]")
    assert app_secrets.main([]) == 1


def test_a_project_folder_in_a_client_runs_the_releases_code(monkeypatch, tmp_path):
    from scripts import qa_project
    monkeypatch.delenv("QA_FRAMEWORK_ROOT", raising=False)
    assert qa_project.environment("examples/x", tmp_path)["PYTHONPATH"] == str(tmp_path)
    monkeypatch.setenv("QA_FRAMEWORK_ROOT", "/w/.qa-framework")
    assert qa_project.environment("examples/x", tmp_path)["PYTHONPATH"] == "/w/.qa-framework"
    assert qa_project.environment("", tmp_path) == {"QA_DIR": "."}


def test_the_trackers_settings_are_the_ones_its_adapter_declares(monkeypatch, tmp_path, capsys):
    """No workflow names a tracker: the job gets the names the configured
    adapter declares (required and optional), from the secrets first, else
    the variables - another tracker's adapter declares its own."""
    from integrations import tracker
    from scripts import tracker_settings as ts
    assert tracker.required_env("jira") == ["JIRA_URL", "JIRA_EMAIL", "JIRA_API_TOKEN", "JIRA_PROJECT_KEY"]
    assert tracker.optional_env("jira") == ["JIRA_BOARD_ID"]
    secret, plain = ts.settings(["A", "B", "C", "D"], {"A": "s", "B": "s2", "X": "no"},
                                {"B": "v", "C": "v2", "D": ""})
    assert secret == {"A": "s", "B": "s2"} and plain == {"C": "v2"}

    monkeypatch.setattr(tracker, "_REQUIRED_ENV", {**tracker._REQUIRED_ENV, "other": ["OT_TOKEN", "OT_URL"]})
    monkeypatch.setattr(tracker, "_OPTIONAL_ENV", {**tracker._OPTIONAL_ENV, "other": ["OT_BOARD"]})
    monkeypatch.setattr(tracker, "_configured_type", lambda: "other")
    for k in ("TF_BUILD", "GITLAB_CI", "JENKINS_URL", "QA_ENV_FILE"):
        monkeypatch.delenv(k, raising=False)
    envfile = tmp_path / "env"
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_ENV", str(envfile))
    monkeypatch.setenv("TRACKER_SECRETS_JSON", json.dumps({"OT_TOKEN": "t0k", "JIRA_API_TOKEN": "no"}))
    monkeypatch.setenv("TRACKER_VARS_JSON", json.dumps({"OT_BOARD": "7", "JIRA_URL": "no"}))
    assert ts.main([]) == 0
    assert set(envfile.read_text().splitlines()) == {"OT_TOKEN=t0k", "OT_BOARD=7",
                                                     "TRACKER_ENV_NAMES=OT_BOARD,OT_TOKEN"}
    out = capsys.readouterr().out
    assert "t0k" not in out and "not set - OT_URL" in out


def test_the_framework_action_finds_this_repository_or_a_clients_release(tmp_path):
    """.github/actions/qa-framework: no .framework-version at the checkout's
    root - the framework's own repository; one - a client project, whose
    release (or `framework_ref`, tried before a release) is checked out."""
    import os
    import subprocess
    import yaml
    where = yaml.safe_load((REPO / ".github/actions/qa-framework/action.yml").read_text())["runs"]["steps"][0]["run"]

    def run(record, image=None):
        ws = tmp_path / f"ws{len(list(tmp_path.iterdir()))}"
        (ws / "p").mkdir(parents=True)
        if record is not None:
            (ws / "p" / ".framework-version").write_text(json.dumps(record))
        out, env = ws / "out", ws / "env"
        out.touch()
        env.touch()
        # Hermetic: a CI job's own PYTHONPATH (the qa-framework action's, for
        # the job running these tests) would put the repository's real `core`
        # ahead of the image's in the action's version check.
        base = {k: v for k, v in os.environ.items()
                if k not in ("QA_FRAMEWORK_IMAGE", "PYTHONPATH")}
        r = subprocess.run(["bash", "-c", where], capture_output=True, text=True,
                           env={**base, "GITHUB_WORKSPACE": str(ws), "PROJECT": "p",
                                "GITHUB_OUTPUT": str(out), "GITHUB_ENV": str(env),
                                **({"QA_FRAMEWORK_IMAGE": str(image)} if image else {})})
        pairs = lambda f: dict(l.split("=", 1) for l in f.read_text().splitlines())  # noqa: E731
        return r.returncode, pairs(out), pairs(env), ws

    code, out, env, ws = run(None)
    assert code == 0 and out["version"] == "" and out["root"] == str(ws / "p")
    # PYTHONPATH as for a release or the image: a job that checks the
    # framework out into a folder runs `python -m scripts.qa` from the
    # workspace's root (Agent 0's pull-request job, base/ - run 49293751024
    # failed 'No module named scripts' without it).
    assert env == {"QA_FRAMEWORK_ROOT": str(ws / "p"), "QA_FRAMEWORK_SELF": "true",
                   "PYTHONPATH": str(ws / "p")}
    code, out, env, ws = run({"framework_version": "1.2.3"})
    assert code == 0 and out["ref"] == "v1.2.3" and out["root"] == str(ws / ".qa-framework")
    assert env == {}                        # set once the release is checked out
    code, out, _, _ = run({"framework_version": "1.2.3", "framework_ref": "abc123"})
    assert code == 0 and out["ref"] == "abc123"
    code, _, _, _ = run({"files": {}})
    assert code != 0
    # In the framework's container image (QA_IMAGE): the image's own framework,
    # nothing checked out - if it is the version the project is synced to.
    image = tmp_path / "image"
    (image / "core").mkdir(parents=True)
    (image / "core" / "__init__.py").write_text("")
    (image / "core" / "version.py").write_text('__version__ = "1.2.3"\n')
    code, out, env, ws = run({"framework_version": "1.2.3"}, image)
    assert code == 0 and out["mode"] == "image" and out["root"] == str(image)
    assert env == {"QA_FRAMEWORK_ROOT": str(image), "QA_FRAMEWORK_SELF": "false",
                   "QA_PROJECT_ROOT": str(ws / "p"), "PYTHONPATH": str(image), "QA_IN_IMAGE": "true"}
    code, out, _, _ = run({"framework_version": "1.2.2"}, image)
    assert code != 0                         # an image of another version is refused
    code, out, env, ws = run(None, image)    # the framework's own repository, in the image
    assert code == 0 and out["mode"] == "self" and env["QA_FRAMEWORK_ROOT"] == str(ws / "p")
    # ...whose checkout runs on the image's Python: nothing is set up again
    # (Sweeper 49311095525: setup-python in the container, 'lsb_release' not found).
    assert env["QA_IN_IMAGE"] == "true" and env["PYTHONPATH"].split(":")[0] == str(ws / "p")
    # ...and is the project, not the image's /project (Agent 3 49313624387:
    # '/project/config/config.yaml' not found).
    assert env["QA_PROJECT_ROOT"] == str(ws / "p")


def test_the_required_settings_are_the_agents_own_as_the_workflows_fill_them():
    refs, env = setup_script.workflow_references(_ROOT / ".github" / "workflows")
    required = setup_script.required_settings(env)
    assert {("vars", "GH_REPO")} <= required
    assert ("secrets", "GITHUB_TOKEN") not in refs
    # No workflow names the tracker's or the model provider's settings: the
    # tracker-settings and model-settings steps hand on the adapters' own
    # names, and the setup check asks the adapters.
    assert not [r for r in refs if r[1].startswith(("JIRA_", "OPENAI_"))]


def test_the_setup_check_asks_the_tracker_adapter_for_its_settings(monkeypatch):
    from integrations import tracker
    present = {"secrets": ["JIRA_API_TOKEN", "JIRA_EMAIL"], "variables": ["JIRA_URL"]}
    got = {c.name: c.status for c in setup_script.tracker_settings_check(present)}
    assert got == {"settings: JIRA_URL": onboarding.OK, "settings: JIRA_EMAIL": onboarding.OK,
                   "settings: JIRA_API_TOKEN": onboarding.OK,
                   "settings: JIRA_PROJECT_KEY": onboarding.FAIL,
                   "settings: JIRA_BOARD_ID": onboarding.WARN}
    monkeypatch.setattr(tracker, "_REQUIRED_ENV", {**tracker._REQUIRED_ENV, "other": ["OT_TOKEN"]})
    monkeypatch.setattr(tracker, "_configured_type", lambda: "other")
    got = setup_script.tracker_settings_check(None, {"OT_TOKEN": "x"}, from_environment=True)
    assert [(c.name, c.status) for c in got] == [("settings: OT_TOKEN", onboarding.OK)]
    assert setup_script.tracker_settings_check(None)[0].status == onboarding.WARN


@pytest.mark.parametrize("present, status", [
    ({"secrets": ["GH_APP_PRIVATE_KEY"], "variables": ["GH_APP_CLIENT_ID"]}, onboarding.OK),
    ({"secrets": ["GH_PAT"], "variables": []}, onboarding.WARN),
    ({"secrets": [], "variables": []}, onboarding.FAIL),
])
def test_the_agents_identity_is_the_app_else_a_token(present, status):
    assert setup_script.identity_check(present).status == status


def test_apply_creates_only_the_missing_labels():
    wanted = setup_script.wanted_labels({"defects": {"raise_label": "raise-defect"},
                                         "agents": {"agent4_runner": {"pr_selection": {
                                             "full_label": "full-suite"}}}})
    assert [n for n, _ in wanted] == ["raise-defect", "full-suite"]
    made = []
    checks = setup_script.label_checks(wanted, ["Raise-Defect"], lambda n, d: made.append(n))
    assert made == ["full-suite"] and [c.detail for c in checks] == ["exists", "created"]
    assert setup_script.label_checks(wanted, [], None)[0].status == onboarding.WARN


def test_every_issue_and_link_type_the_config_names_is_checked_never_created():
    from core import yaml_io
    config = yaml_io.load_file(_ROOT / "config" / "config.yaml")
    types = setup_script.configured_issue_types(config)
    links = setup_script.configured_link_types(config)
    assert {"Story", "Subtask", "Task", "Bug", "Test Case"} <= set(types)   # watch.test_case_type
    assert {"Relates", "Impacts"} <= set(links)
    facts = {"issue_types": types, "link_types": [n for n in links if n != "Impacts"]}
    failed = [c.name for c in setup_script.tracker_checks(config, facts)
              if c.status == onboarding.FAIL]
    assert failed == ["tracker: link type Impacts"]


def test_the_setup_workflow_passes_every_setting_the_workflows_read():
    """A setting a workflow reads but setup.yml does not pass would read as
    'not set' there: this keeps the two in step."""
    workflows = _ROOT / ".github" / "workflows"
    refs, _ = setup_script.workflow_references(workflows)
    text = (workflows / "setup.yml").read_text(encoding="utf-8")
    missing = [f"{k}.{n}" for k, n in refs if f"SET_{n}: ${{{{ {k}.{n} != '' }}}}" not in text]
    assert not missing, f"add to setup.yml's check step: {missing}"
    sample = {("vars", "LLM_MODEL"): ["a.yml"], ("secrets", "OPENAI_API_KEY"): ["a.yml"]}
    present = setup_script.present_in_environment(
        sample, {"SET_LLM_MODEL": "true", "SET_OPENAI_API_KEY": "false", "OPENAI_API_KEY": "x"})  # pragma: allowlist secret
    assert present == {"secrets": [], "variables": ["LLM_MODEL"]}
    assert "uses: ./.github/actions/tracker-settings" in text
    assert "python -m scripts.qa job setup" in text
    from core import job_runner
    from scripts.qa_job import JOBS
    planned = dict(job_runner.plan(JOBS["setup"], "manual", {"apply": "true"}))["check"]
    assert planned[3:] == ["--from-environment", "--apply"]
    assert dict(job_runner.plan(JOBS["setup"], "manual", {}))["check"][3:] == \
        ["--from-environment"]


def test_crawl_drafts_an_inventory_only_when_there_is_none(tmp_path):
    calls = []

    def fake_run(cmd, cwd):
        calls.append(cmd)
        return type("Done", (), {"returncode": 0})()
    config = {"app_under_test": {"inventory_file": "app_inventory/app.json"}}
    assert setup_script.inventory_check(config, tmp_path, False, fake_run).status == onboarding.WARN
    drafted = setup_script.inventory_check(config, tmp_path, True, fake_run)
    assert "drafted app_inventory/app.draft.json" in drafted.detail
    assert calls[0][-2:] == ["--output", "app_inventory/app.draft.json"]
    (tmp_path / "app_inventory").mkdir()
    (tmp_path / "app_inventory" / "app.json").write_text('{"home": {}}')
    assert setup_script.inventory_check(config, tmp_path, True, fake_run).status == onboarding.OK
    assert len(calls) == 1


# ── P2-19: the version in every run, the problem report, the support bundle ──

import zipfile  # noqa: E402

from scripts import support_bundle  # noqa: E402

_ROOT19 = Path(__file__).resolve().parents[2]


def test_the_stamp_names_the_version_and_in_ci_the_commit(monkeypatch, tmp_path):
    from core import version
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    assert version.stamp() == f"qa-agents-framework {version.__version__}"
    monkeypatch.setenv("GITHUB_SHA", "4e52a16" + "0" * 33)
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    line = version.announce("Agent 9")
    assert line == f"qa-agents-framework {version.__version__} (4e52a16) - Agent 9"
    assert line in summary.read_text(encoding="utf-8")


def test_every_agent_says_its_version_when_it_starts():
    """A report or a log can always be matched to the code that made it."""
    import ast
    for path in sorted((_ROOT19 / "agents").glob("agent*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        mains = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"]
        if not mains:
            continue
        calls = [n for n in ast.walk(mains[0]) if isinstance(n, ast.Call)
                 and getattr(n.func, "id", None) == "announce"]
        assert calls, f"{path.name}: main() does not call core.version.announce"


def test_the_problem_report_asks_for_the_version_run_and_bundle():
    import yaml
    form = yaml.safe_load((_ROOT19 / ".github/ISSUE_TEMPLATE/bug_report.yml").read_text())
    ids = {b.get("id"): b for b in form["body"] if b.get("id")}
    assert ids["version"]["validations"]["required"] and ids["run"]["validations"]["required"]
    assert "scripts.support_bundle" in ids["bundle"]["attributes"]["description"]


def test_the_support_bundle_is_redacted_and_names_settings_only(tmp_path, monkeypatch):
    login_value = "-".join(("s3cret", "pass"))      # no secret-like literal (detect-secrets)
    env = dict(JIRA_API_TOKEN="tok-" + "z" * 20, APP_USER_MEMBER_W2="worker2@example.test",
               APP_PASSWORD_STAGE=login_value, JIRA_URL="https://tracker.example",
               LLM_MODEL="", HOME="/root")
    log = (f"login as worker2@example.test with {login_value}\n"
           f"Authorization: Bearer {env['JIRA_API_TOKEN']}\nghs_" + "a" * 40 + "\nline\n")

    def reader(run_id):
        return {"run": {"id": run_id, "conclusion": "failure"},
                "jobs": [{"name": "Run Tests / e2e", "conclusion": "failure", "log": log * 3}]}, ""
    done = support_bundle.build(tmp_path / "b.zip", 7, max_log_lines=4,
                                environ=env, run_reader=reader)
    with zipfile.ZipFile(done["path"]) as zf:
        names = set(zf.namelist())
        text = "\n".join(zf.read(n).decode() for n in names)
        environment = zf.read("environment.txt").decode()
        job = zf.read("logs/01-Run-Tests-e2e.txt").decode()
    assert {"README.txt", "version.txt", "environment.txt", "config.yaml",
            "config-check.txt", "run.json", "logs/01-Run-Tests-e2e.txt"} == names
    for secret in ("worker2@example.test", login_value, env["JIRA_API_TOKEN"], "ghs_aaaa"):
        assert secret not in text
    assert "APP_PASSWORD_STAGE: set" in environment and "LLM_MODEL: empty" in environment
    assert "HOME" not in environment and "https://tracker.example" not in environment
    assert job.startswith("job: Run Tests / e2e (failure)") and "lines left out" in job
    # the run cannot be read: the bundle is still made, and says why
    done = support_bundle.build(tmp_path / "c.zip", 8, environ=env,
                                run_reader=lambda r: (None, "HTTP 404"))
    assert "could not be read: HTTP 404" in done["logs_note"] and "run.json" not in done["files"]

# ── P1-13: the quick start, admin and user guides link into the reference ──

@pytest.mark.parametrize("guide", ["QUICK_START.md", "ADMIN_GUIDE.md", "USER_GUIDE.md"])
def test_every_link_in_the_guides_resolves(guide):
    """The three guides are short and point into GUIDE.md and the other docs;
    a renamed heading would leave a reader at the top of a 3,000-line page."""
    import re

    def slug(heading):
        return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")
    docs = Path(__file__).resolve().parents[2] / "docs"
    text = (docs / guide).read_text(encoding="utf-8")
    broken = []
    for target in re.findall(r"\]\(([^)\s]+)\)", text):
        if target.startswith(("http://", "https://")):
            continue
        path, _, anchor = target.partition("#")
        file = (docs / path).resolve() if path else docs / guide
        if not file.exists():
            broken.append(target)
        elif anchor and file.suffix == ".md":
            headings = re.findall(r"^#+\s+(.*)$", file.read_text(encoding="utf-8"), re.M)
            if anchor not in {slug(h) for h in headings}:
                broken.append(target)
    assert not broken, f"{guide}: links that lead nowhere: {broken}"


# Fixtures the project's own step definitions request (the gate's check, on
# the files already there): a reference copied without the page object it
# uses failed every browser run that reached it with `fixture ... not found`.
def test_a_step_definition_asking_for_a_missing_page_object_fails(synthetic_app):
    _w(synthetic_app, "tests/step_defs/conftest.py", '''
        import pytest
        @pytest.fixture
        def credentials():
            return ("user", "secret")
    ''')
    ok = onboarding.fixture_checks(synthetic_app)
    assert [c.status for c in ok] == [onboarding.OK]
    (synthetic_app / "pages" / "widget_page.py").unlink()
    checks = onboarding.fixture_checks(synthetic_app)
    assert [c.status for c in checks] == [onboarding.FAIL]
    assert "widget_page" in checks[0].detail
    assert "fixtures" in {c.name for c in onboarding.run_checks(
        synthetic_app, inventory_file="qa/inventory.json")}



def test_every_image_mode_job_can_pull_a_private_image_from_ghcr():
    """A job that runs in the framework's image (`container: QA_IMAGE`) holds
    `packages: read`, so the runner's own login to ghcr.io can pull the image
    whether its package is public or private. Without it a private package
    answers 403 (Setup run 49306780856; probe run on
    validation/container-credentials: the same image pulled with
    `packages: read`, refused without)."""
    import yaml
    seen = 0
    for wf in sorted((REPO / ".github" / "workflows").glob("*.yml")):
        data = yaml.safe_load(wf.read_text())
        for name, job in (data.get("jobs") or {}).items():
            if "vars.QA_IMAGE" not in str(job.get("container") or ""):
                continue
            seen += 1
            perms = job.get("permissions") or data.get("permissions") or {}
            assert perms.get("packages") == "read", f"{wf.name} {name}: no packages: read"
    assert seen >= 20



def test_the_image_follows_main_after_every_merge():
    """The repository's code and the image image mode runs must not drift
    apart (15 Dec 2026: two fixes merged while QA_IMAGE still ran the image
    of the commit before them). A push to main rebuilds and pushes ci-main."""
    import yaml
    wf = yaml.safe_load((REPO / ".github" / "workflows" / "container.yml").read_text())
    on = wf[True]
    assert on["push"]["branches"] == ["main"] and on["push"]["tags"] == ["v*"]
    push_tag = next(s for s in wf["jobs"]["image"]["steps"] if s.get("id") == "ci")
    assert "pull_request" in push_tag["if"] and "ci-$SLUG" in push_tag["run"]
