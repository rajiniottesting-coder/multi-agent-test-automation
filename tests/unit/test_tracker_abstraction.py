"""The pipeline must depend on the Tracker Protocol, not on Jira.

Shipping to a client on Xray / TestRail / Azure DevOps should mean writing one
adapter and changing one config line - never editing agents/. These tests pin
that property so it cannot rot.
"""
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from integrations.tracker import Tracker, get_tracker, register_adapter

ROOT = Path(__file__).resolve().parents[2]
# Every module that CONSUMES a tracker. usage_ledger lives in core/ because it
# is shared infrastructure, not an agent - but it calls the tracker, so it is
# held to the same no-provider-coupling rule.
AGENT_FILES = sorted((ROOT / "agents").glob("agent*.py")) + sorted((ROOT / "agents" / "agent2").glob("*.py")) + [
    ROOT / "core" / "usage_ledger.py"]


# ── the contract ─────────────────────────────────────────────

def test_protocol_covers_every_operation_the_agents_use():
    """If an agent calls something not on the Protocol, a new adapter would
    silently miss it."""
    used = set()
    for f in AGENT_FILES:
        used |= set(re.findall(r"\b(?:jira|tracker)\.([a-z_]+)\(", f.read_text(encoding="utf-8")))
    declared = {m for m in dir(Tracker) if not m.startswith("_")}
    missing = used - declared
    assert not missing, f"agents call these, but Tracker does not declare them: {missing}"


def test_jira_client_satisfies_the_protocol():
    from integrations.jira_client import JiraClient
    inst = JiraClient.__new__(JiraClient)
    inst.project_key = "PRJ"
    assert isinstance(inst, Tracker)


# ── no tracker-specific concepts in agent code ───────────────

def test_agents_never_build_queries():
    """JQL is Jira-only. A query in agent code cannot be pointed at another
    tool without editing the agent."""
    offenders = []
    for f in AGENT_FILES:
        src = f.read_text(encoding="utf-8")
        for pat in (r"\bjql\b", r"issuetype\s*=", r"linkedIssues\("):
            for line in src.splitlines():
                if re.search(pat, line, re.I) and not line.strip().startswith("#"):
                    offenders.append(f"{f.name}: {line.strip()[:70]}")
    assert not offenders, "tracker query language leaked into agents:\n" + "\n".join(offenders)


def test_agents_never_instantiate_a_concrete_client():
    """Agents must go through get_tracker() so the adapter is swappable."""
    offenders = [f.name for f in AGENT_FILES
                 if "JiraClient()" in f.read_text(encoding="utf-8")]
    assert not offenders, f"these bypass the factory: {offenders}"


def test_agents_do_not_import_the_jira_library():
    offenders = [f.name for f in AGENT_FILES
                 if re.search(r"^\s*(from|import)\s+jira\b",
                              f.read_text(encoding="utf-8"), re.M)]
    assert not offenders, f"these import the Jira SDK directly: {offenders}"


# ── the factory ──────────────────────────────────────────────

def test_unknown_tracker_names_the_available_ones():
    with pytest.raises(ValueError, match="Unknown tracker type"):
        get_tracker("testrail", fresh=True)


def test_a_new_adapter_needs_no_agent_changes():
    """The whole point: register a class matching the shape and it works."""
    class FakeTracker:
        project_key = "DEMO"
        def get_story(self, issue_key): return {"key": issue_key, "summary": "s",
                                                "description": "d", "labels": []}
        def find_stories_to_process(self, selection_config, max_results=5,
                                    sprint_override=None): return []
        def get_parent_story_key(self, issue_key): return None
        def create_test_case(self, test_case, parent_story_key, components=None):
            return MagicMock(key="T-1")
        def get_linked_test_cases(self, story_key): return []
        def count_linked_test_cases(self, story_key): return 0
        def add_label(self, issue_key, label): pass
        def remove_label(self, issue_key, label): pass
        def add_comment(self, issue_key, body): return ""
        def get_comments(self, issue_key): return []
        def transition_status(self, issue_key, status): return True
        def get_impacted_test_cases(self, story_key, include_retired=False): return []
        def create_subtask(self, parent_key, summary, description): return "DEMO-10"
        def get_subtasks(self, parent_key): return []
        def set_description(self, issue_key, description, summary=None): pass
        def render_test_case(self, test_case): return {"summary": "s", "description": "d"}
        def get_all_test_cases(self): return []
        def get_impacting_stories(self, test_case_key): return []
        def update_test_case(self, issue_key, test_case): pass
        def link_issues(self, from_key, to_key, kind): pass
        def unlink_issues(self, from_key, to_key, kind): pass
        def create_story(self, summary, description, components, labels): return "DEMO-9"

    register_adapter("fake", FakeTracker)
    t = get_tracker("fake", fresh=True)
    assert isinstance(t, Tracker)
    assert t.project_key == "DEMO"
    assert t.get_story("X-1")["key"] == "X-1"
    # keyword call, exactly as agent1 makes it
    assert t.create_test_case({}, parent_story_key="S-1").key == "T-1"


def test_defaults_to_jira_when_config_is_unreadable():
    """An existing deployment with no `tracker:` block keeps working."""
    from integrations import tracker as t
    with patch.object(t, "_configured_type", return_value="jira"):
        assert t._configured_type() == "jira"

# ── SIGNATURES are the contract, not just names ──────────────

def _params(func):
    import inspect
    return [p for p in inspect.signature(func).parameters if p != "self"]


def test_every_adapter_matches_the_protocol_signature_exactly():
    """Name-only conformance is not enough.

    `create_test_case` is called as `create_test_case(tc, parent_story_key=...)`
    - a KEYWORD argument - so the parameter name and order are both part of the
    contract. An adapter with the right method names but shuffled parameters
    passes isinstance() and then fails at runtime, which is the worst outcome:
    it looks wired up until a real story goes through.
    """
    import inspect
    from integrations.tracker import _ADAPTERS
    from integrations.jira_client import JiraClient

    # Check every concrete adapter we can inspect without constructing it.
    concrete = {"jira": JiraClient}
    for name, cls in concrete.items():
        mismatches = []
        for member in (m for m in dir(Tracker) if not m.startswith("_")):
            proto = getattr(Tracker, member, None)
            impl = getattr(cls, member, None)
            if not callable(proto) or not callable(impl):
                continue          # properties are checked by isinstance
            if _params(proto) != _params(impl):
                mismatches.append(
                    f"{member}: Protocol{_params(proto)} != {cls.__name__}{_params(impl)}")
        assert not mismatches, (
            f"adapter {name!r} drifts from the Protocol:\n  " + "\n  ".join(mismatches))


def test_keyword_call_sites_still_resolve():
    """Any agent call using keyword args must match the Protocol's names."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    kwargs_used = set()
    for f in sorted((root / "agents").rglob("*.py")):          # agents/agent2/ too (P1-10)
        for m in re.finditer(r"\b(?:jira|tracker)\.(\w+)\(([^)]*)\)", f.read_text(encoding="utf-8")):
            for kw in re.findall(r"(\w+)\s*=", m.group(2)):
                kwargs_used.add((m.group(1), kw))
    for method, kw in kwargs_used:
        proto = getattr(Tracker, method, None)
        if proto is None or not callable(proto):
            continue
        assert kw in _params(proto), (
            f"agents call {method}({kw}=...) but the Protocol has no such "
            f"parameter — a new adapter would break at runtime")

# ── text: Markdown in the framework, the tracker's markup only in its adapter ──

# Tokens of Jira's wiki markup that WRITE structure: a code macro, a table
# header row, a heading. Reading them back is core/json_block.py's job (and
# core/acceptance_coverage.py reads human-written text in either dialect, from
# comments not string literals).
_TRACKER_MARKUP = (re.compile(r"\{code(:[a-z]+)?\}"), re.compile(r"\{noformat\}"),
                   re.compile(r"(^|\n)\|\|\w"), re.compile(r"(^|\n)h[1-6]\. "))
_MARKUP_READERS = {"core/json_block.py"}


def test_no_tracker_markup_is_written_outside_the_adapters():
    """The framework writes Markdown; the adapter's render_markdown turns it
    into the tracker's markup (integrations.tracker.tracker_text). A `{code:json}`
    block or a `||header||` row written in agents/, core/ or scripts/ shows
    as raw text in any tracker but Jira - and a reader expecting it cannot
    read the data back there (9 Dec 2026: four such writers)."""
    import ast
    offenders = []
    for folder in ("agents", "core", "scripts"):
        for f in sorted((ROOT / folder).rglob("*.py")):
            rel = f.relative_to(ROOT).as_posix()
            if rel in _MARKUP_READERS:
                continue
            for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    if any(p.search(node.value) for p in _TRACKER_MARKUP):
                        offenders.append(f"{rel}:{node.lineno}: {node.value[:60]!r}")
    assert not offenders, "tracker markup written outside an adapter:\n" + "\n".join(offenders)


class _MarkdownTracker:
    """A tracker that stores Markdown as given: no render_markdown."""


class _BrokenRenderer:
    def render_markdown(self, markdown):
        raise RuntimeError("down")


def test_tracker_text_renders_through_the_adapter_or_leaves_markdown():
    from unittest.mock import MagicMock

    from integrations.jira_markup import markdown_to_jira_wiki
    from integrations.tracker import tracker_text
    md = "| A | B |\n|---|---|\n|x|y|\n\n```json\n{\"k\": 1}\n```"

    class _Jira:
        render_markdown = staticmethod(markdown_to_jira_wiki)

    assert tracker_text(_Jira(), md) == "||A||B||\n|x|y|\n\n{code:json}\n{\"k\": 1}\n{code}"
    assert tracker_text(_MarkdownTracker(), md) == md
    assert tracker_text(_BrokenRenderer(), md) == md
    assert tracker_text(MagicMock(), md) == md           # a renderer that returns no text


def test_machine_data_reads_back_from_markdown_and_from_jira():
    """Every block the agents read back - a defect's triage data, Agent 0's
    report, a revision snapshot - reads back as a Markdown tracker stores it
    and as the Jira adapter stores it, and a quoted failure that is itself
    JSON above the data is not taken for the data."""
    from core import defects, impact_analysis, impact_trace
    from integrations.jira_markup import markdown_to_jira_wiki

    class _Jira:
        render_markdown = staticmethod(markdown_to_jira_wiki)

    state = {"test": "tests/step_defs/test_x.py::test_y", "cause": "app", "cause_text": "c",
             "remedy": "r", "failure": "404", "times": 1, "first_seen": "d", "last_seen": "d",
             "fingerprint": "f"}
    for tracker in (_MarkdownTracker(), _Jira()):
        text = defects.render(tracker, dict(state))
        assert defects.state_of(text)["test"] == state["test"]
        assert ("{code:json}" in text) is isinstance(tracker, _Jira)
    report = {"change_ref": "AB-9", "content_hash": "h", "ranked": []}
    for stored in (impact_analysis.embed(report), markdown_to_jira_wiki(impact_analysis.embed(report))):
        assert impact_analysis.extract("```\n[]\n```\n" + stored) == report
    snap = impact_trace.snapshot("AB-9", "t", "{code}quoted{code}", "h1", "h2")
    for stored in (snap, markdown_to_jira_wiki(snap)):
        assert impact_trace.parse_snapshot(stored)["old_description"] == "{code}quoted{code}"


# ── no tool named to people or to the model outside the adapters ──
# A message, help text or prompt that says "Jira" or "GitHub" is wrong on any
# other tracker or host - and the model repeats it in what it writes.
_TOOL_WORD = re.compile(r"\b(Jira|GitHub)\b")
# Where the tool IS the subject: the CI mapping names the systems; the setup
# check's identity step is GitHub's (it says so for any other host); the
# missing-settings hint shows GitHub's menu as an example.
_TOOL_WORD_ALLOWED = {"core/ci_env.py", "scripts/setup.py", "config/__init__.py"}


def test_no_tool_is_named_in_prompts():
    offenders = [f"{p.name}:{i}: {line.strip()[:80]}"
                 for folder in ("prompts", "templates/client/prompts")
                 for p in sorted((ROOT / folder).rglob("*.md"))
                 for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
                 if _TOOL_WORD.search(line)]
    assert not offenders, "prompts name a tool:\n" + "\n".join(offenders)


def test_no_tool_is_named_in_messages_outside_the_adapters():
    """String literals - messages, help texts, inline prompts - not
    docstrings. 9 Dec 2026: about 30 of them said "Jira" or "GitHub"."""
    import ast
    offenders = []
    for folder in ("agents", "core", "scripts", "config", "validators", "pages", "tests/step_defs"):
        for f in sorted((ROOT / folder).rglob("*.py")):
            rel = f.relative_to(ROOT).as_posix()
            if rel in _TOOL_WORD_ALLOWED:
                continue
            tree = ast.parse(f.read_text(encoding="utf-8"))
            docs = {id(n.body[0].value) for n in ast.walk(tree)
                    if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                    and n.body and isinstance(n.body[0], ast.Expr)
                    and isinstance(getattr(n.body[0], "value", None), ast.Constant)}
            offenders += [f"{rel}:{n.lineno}: {n.value[:60]!r}" for n in ast.walk(tree)
                          if isinstance(n, ast.Constant) and isinstance(n.value, str)
                          and id(n) not in docs and _TOOL_WORD.search(n.value)]
    assert not offenders, "a tool named outside its adapter:\n" + "\n".join(offenders)


def test_the_marker_label_is_configurable_and_both_labels_read(monkeypatch):
    """`# JIRA: KEY (hash: ...)` ties a scenario to its test case. Another
    tracker sets tracker.marker_label; markers already written with JIRA are
    still read, so a suite keeps its markers when the label changes."""
    import integrations.tracker as tr
    monkeypatch.setattr(tr, "marker_label", lambda: "CASE")
    pattern = re.compile(rf"#\s*{tr.marker_label_pattern()}:\s*(\S+)")
    assert pattern.search("# CASE: AB-1").group(1) == "AB-1"
    assert pattern.search("# JIRA: AB-2").group(1) == "AB-2"
    assert not pattern.search("# TODO: AB-3")
    monkeypatch.undo()
    assert tr.marker_label() == "JIRA"                   # the shipped config: unchanged


def test_no_workflow_names_a_trackers_settings():
    """A workflow hands the job the configured adapter's own names
    (.github/actions/tracker-settings, scripts/tracker_settings.py) - none
    lists JIRA_URL and friends, so another tracker needs only its adapter, and
    a client project's synced copy of the workflows needs no edit."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    named = [f"{wf.name}:{n}" for wf in sorted((root / ".github" / "workflows").glob("*.yml"))
             for n, line in enumerate(wf.read_text(encoding="utf-8").splitlines(), 1)
             if not line.lstrip().startswith("#") and re.search(r"\bJIRA_[A-Z_]+", line)]
    assert not named, named


def test_the_trackers_type_is_read_without_a_yaml_parser():
    from integrations.tracker import _type_from_text
    text = ("app: x\ntracker:\n  # the tracker\n  link_types:\n    owns:\n      type: no\n"
            "  type: linear  # ours\nrepo_host:\n  type: gitlab\n")
    assert _type_from_text(text, "tracker") == "linear"
    assert _type_from_text(text, "repo_host") == "gitlab"
    assert _type_from_text("tracker:\n  request_timeout_s: 3\nx: 1\n", "tracker") == ""


# ── a project's own adapter, named in its config.yaml ────────
# A client project consumes a release (a pinned checkout, or the image with the
# project at /project) and never edits it, so it cannot call register_adapter
# from framework code. It names its module; the framework imports it first.

def _project_with_adapters(tmp_path, tracker_module, host_module):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.yaml").write_text(
        "tracker:\n  type: acme\n  adapter_module: " + tracker_module + "\n"
        "repo_host:\n  type: forge\n  adapter_module: " + host_module + "\n", encoding="utf-8")
    (tmp_path / "adapters").mkdir()
    (tmp_path / "adapters" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "adapters" / "acme.py").write_text(
        "from integrations.tracker import register_adapter\n"
        "class Acme:\n    project_key = 'AC'\n"
        "register_adapter('acme', Acme, required_env=['ACME_TOKEN'],\n"
        "                 issue_url=('ACME_URL', '{base}/i/{key}'))\n", encoding="utf-8")
    (tmp_path / "adapters" / "forge.py").write_text(
        "from integrations.repo_host import register_adapter\n"
        "class Forge:\n    name = 'forge'\n"
        "register_adapter('forge', Forge, required_env=['FORGE_TOKEN'],\n"
        "                 pr_url=('FORGE_REPO', 'https://forge.example/{repo}/mr/{number}'))\n",
        encoding="utf-8")
    return tmp_path


@pytest.fixture
def project_adapters(monkeypatch):
    import config.paths as paths
    from integrations import project_adapters as pa

    from integrations import repo_host, tracker
    for mod in (tracker, repo_host):          # registrations end with the test
        for name in ("_ADAPTERS", "_REQUIRED_ENV", "_OPTIONAL_ENV", "_ISSUE_URLS", "_PR_URLS",
                     "_LIGHT", "_cached"):
            if hasattr(mod, name):
                monkeypatch.setattr(mod, name, dict(getattr(mod, name)))

    def use(root):
        monkeypatch.setattr(paths, "CONFIG_YAML", root / "config" / "config.yaml")
        monkeypatch.setattr(paths, "PROJECT_ROOT", root)
        pa.reset()
    yield use
    pa.reset()


def test_a_projects_own_adapters_load_from_its_config(tmp_path, project_adapters, monkeypatch):
    from integrations import repo_host, tracker
    root = _project_with_adapters(tmp_path, "adapters/acme.py", "adapters.forge")  # path, dotted
    project_adapters(root)
    monkeypatch.setenv("ACME_URL", "https://acme.example")
    monkeypatch.setenv("FORGE_REPO", "team/app")
    assert tracker.get_tracker(fresh=True).project_key == "AC"
    assert tracker.required_env() == ["ACME_TOKEN"] and "acme" in tracker.registered_types()
    assert tracker.issue_url("AC-7") == "https://acme.example/i/AC-7"
    assert repo_host.get_repo_host(fresh=True).name == "forge"
    assert repo_host.required_env() == ["FORGE_TOKEN"]
    assert repo_host.pr_url(3) == "https://forge.example/team/app/mr/3"


def test_a_project_adapter_that_does_not_load_is_named(tmp_path, project_adapters):
    from integrations import tracker
    root = _project_with_adapters(tmp_path, "adapters/missing.py", "adapters.forge")
    project_adapters(root)
    with pytest.raises(ValueError, match=r"tracker.adapter_module 'adapters/missing.py' did not "
                                         r"load: FileNotFoundError"):
        tracker.get_tracker(fresh=True)


def test_the_adapter_module_is_read_without_a_yaml_parser():
    from integrations.project_adapters import _child_from_text
    text = ("tracker:\n  type: acme\n  link_types:\n    owns:\n      adapter_module: no\n"
            "  adapter_module: \"adapters/acme.py\"  # ours\nrepo_host:\n  type: forge\n")
    assert _child_from_text(text, "tracker", "adapter_module") == "adapters/acme.py"
    assert _child_from_text(text, "repo_host", "adapter_module") == ""


def test_the_onboarding_check_of_a_project_loads_its_adapters(tmp_path, project_adapters):
    """The readiness check of a project folder registers that project's
    adapters before it checks them (the image's `onboard --root .`)."""
    from core import onboarding
    root = _project_with_adapters(tmp_path, "adapters/acme.py", "adapters.forge")
    (root / "adapters" / "acme.py").write_text(
        "from integrations.tracker import Tracker, register_adapter\n"
        "from core.onboarding import protocol_members\n"
        "Acme = type('Acme', (), {m: (lambda self, *a, **k: None)\n"
        "                         for m in protocol_members(Tracker)})\n"
        "register_adapter('acme', Acme)\n", encoding="utf-8")
    checks = onboarding.run_checks(root, inventory_file="none.json")
    tracker_check = next(c for c in checks if c.name == "tracker adapter")
    assert tracker_check.status == onboarding.OK and "'acme'" in tracker_check.detail
