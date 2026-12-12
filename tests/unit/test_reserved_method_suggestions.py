"""A refusal for a method a reserved page object lacks carries a drafted method (E289).

The final gate refuses a story whose steps call a method a RESERVED page
object does not define; Agent 2 may not edit that file, so a person adds it.
The blocked comment named the method and nothing more. Now one light model
call drafts each such method (agents/agent2_reserved_methods.py): text only,
in the comment and the run log, never committed, and shown only when it passes
the page-object checks. Paid only when the comment is posted.

Generic names only; no network, no model. The checks against the real
page-object validators use whatever app the repository is configured for.
"""
import os

for v in ("OPENAI_API_KEY", "JIRA_URL", "JIRA_EMAIL", "JIRA_API_TOKEN",
          "JIRA_PROJECT_KEY", "GITHUB_TOKEN", "GITHUB_REPO"):
    os.environ.setdefault(v, "stub")

import ast
import textwrap
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from agents import agent2_reserved_methods as rm
from core import blocked
from core.schemas import ReservedMethodDraft, ReservedMethodDrafts

ROOT = Path(__file__).resolve().parents[2]


def _err(method="read_status", cls="WidgetPage", path="pages/widget_page.py",
         step="tests/step_defs/test_widgets.py", line=9, var="widget_page"):
    """The method-resolution validator's own wording for a reserved method."""
    return (f"Method resolution error in '{step}': line {line} calls `{var}.{method}()`, "
            f"but `{cls}` does not define `{method}`. `{path}` is a RESERVED file - "
            "Agent 2 must not modify it, so no repair can add the method.")


RESERVED = textwrap.dedent('''\
    from pages.base_page import BasePage


    class WidgetPage(BasePage):
        """Widgets."""

        INVENTORY_PAGE = "widgets"

        def open_widgets(self, base_url: str) -> None:
            """Open the page."""
            self.navigate(base_url)
    ''')

STEP_FILE = textwrap.dedent('''\
    from pytest_bdd import given, then, parsers


    @given("the widgets page is open")
    def open_page(widget_page, base_url):
        widget_page.open_widgets(base_url)


    @then(parsers.parse('the status reads "{text}"'))
    def status_reads(widget_page, text):
        assert widget_page.read_status() == text
    ''')

GOOD = '''    def read_status(self) -> str:
        """The status line's text."""
        return self.get_text(self.sel("status_line"))
'''


class Tracker:
    def __init__(self, comments=()):
        self.comments = list(comments)

    def get_comments(self, key):
        return list(self.comments)

    def add_comment(self, key, body):
        self.comments.append(body)


class FakeLLM:
    def __init__(self, drafts):
        self.drafts, self.calls = drafts, []

    def invoke_structured(self, system_prompt, user_prompt, output_schema):
        self.calls.append((system_prompt, user_prompt, output_schema))
        return ReservedMethodDrafts(drafts=self.drafts)


def _files():
    return [NS(file_path="tests/step_defs/test_widgets.py", content=STEP_FILE)]


def _no_new_errors(files):
    return []


# ─────────────────────────────────────────────────────────────
# Reading the refusal
# ─────────────────────────────────────────────────────────────
def test_the_refusal_is_read_into_class_method_file_and_call_site():
    other = _err("open_more", line=12)
    got = blocked.reserved_methods([_err(), _err(), other, "Method resolution error in 'y': x"])
    assert got == [
        {"class": "WidgetPage", "method": "read_status", "file": "pages/widget_page.py",
         "step_file": "tests/step_defs/test_widgets.py", "line": 9, "var": "widget_page"},
        {"class": "WidgetPage", "method": "open_more", "file": "pages/widget_page.py",
         "step_file": "tests/step_defs/test_widgets.py", "line": 12, "var": "widget_page"}]
    # the short list the comment shows is unchanged
    assert blocked.reserved_capabilities([_err()]) == ["`WidgetPage.read_status` (pages/widget_page.py)"]


def test_a_reserved_method_is_the_cause_only_when_no_inventory_gap_comes_first():
    assert blocked.cause([_err()]) == "reserved_method"
    missing_key = ("Selector inventory error in 'pages/x_page.py': class XPage calls "
                   "self.sel('gone_key'), but 'gone_key' is not an element on inventory page "
                   "'widgets', nor on any other page in the inventory.")
    assert blocked.cause([_err(), missing_key]) == "element"
    assert blocked.cause(["Skipped: AB-2 -- the badge is not in the app inventory", _err()]) \
        == "not_in_inventory"
    assert blocked.cause(["Action step error in 'f.feature': ...", _err()]) == "reserved_method"
    assert blocked.cause(["Action step error in 'f.feature': ..."]) == "stand_in"
    assert blocked.cause(["Step fidelity error in 't.py': ..."]) == "step_fidelity"
    assert blocked.cause(["anything else"]) == "other"


@pytest.mark.parametrize("errors, advice", [
    ([_err()], "A person adds the method"),
    (["Action step error in 'f.feature': x"], "no page-object call clicks it"),
    (["Step fidelity error in 't.py': x"], "a different element than the step names"),
    (["anything else"], "cannot show as written"),
])
def test_the_comment_s_advice_follows_the_one_cause(errors, advice):
    assert advice in blocked.blocked_comment("AB-1", "0" * 16, errors)


# ─────────────────────────────────────────────────────────────
# When a draft is paid for
# ─────────────────────────────────────────────────────────────
def test_the_draft_goes_under_the_advice_and_the_head_line_keeps_its_fields():
    tracker, asked = Tracker(), []

    def suggest(errors):
        asked.append(list(errors))
        return "**Suggested method(s)** ...\n\n```python\n    def read_status(self): ...\n```"
    fp = "a" * 16
    assert blocked.post_blocked_once(tracker, "AB-1", fp, [_err()], suggest=suggest)
    body = tracker.comments[0]
    # inputs and reasons as before; the remedy (where on main the fix lives) after them
    assert body.splitlines()[0] == (f"{blocked.BLOCKED_MARKER} inputs: {fp} "
                                    f"reasons: {blocked._reasons_digest([_err()])} "
                                    f"remedy: {blocked.remedy_token([_err()])}")
    assert blocked.remedy_token([_err()]).startswith("methods:pages/widget_page.py=")
    assert body.index("A person adds the method") < body.index("**Suggested method(s)**")
    assert asked == [[_err()]]
    assert blocked.blocked_on(tracker.comments, fp)


def test_a_refusal_already_said_is_not_drafted_again():
    tracker, asked = Tracker(), []
    blocked.post_blocked_once(tracker, "AB-1", "b" * 16, [_err()], suggest=lambda e: "x")
    assert not blocked.post_blocked_once(tracker, "AB-1", "b" * 16, [_err()],
                                         suggest=lambda e: asked.append(e) or "y")
    assert asked == [], "no model call for a comment that is not posted"


def test_no_draft_when_the_cause_is_something_else():
    tracker, asked = Tracker(), []
    missing_key = ("Selector inventory error in 'pages/x_page.py': class XPage calls "
                   "self.sel('gone_key'), but 'gone_key' is not an element on inventory page "
                   "'widgets', nor on any other page in the inventory.")
    for errors in (["anything else"], [missing_key, _err()]):
        assert blocked.post_blocked_once(tracker, "AB-1", "c" * 16, errors,
                                         suggest=lambda e: asked.append(e) or "x")
    assert asked == []


def test_a_failed_draft_still_posts_the_refusal_and_says_so():
    """2 Dec 2026: a call cut at its output cap left the section out of the
    comment without a word; the person expected a draft."""
    tracker = Tracker()

    def broken(errors):
        raise RuntimeError("the model is down")
    assert blocked.post_blocked_once(tracker, "AB-1", "d" * 16, [_err()], suggest=broken)
    assert tracker.comments == [blocked.blocked_comment(
        "AB-1", "d" * 16, [_err()],
        "No method was drafted: the drafting call failed (RuntimeError); the Agent 2 run "
        "log has the details.", remedy=blocked.remedy_token([_err()]))]


def test_a_budget_stop_in_the_draft_still_posts_the_refusal():
    """The budget stop derives from BaseException (it must not be retried as an
    ordinary error), so it used to skip the posting: the whole comment was lost."""
    from core.spend_budget import BudgetExceeded
    tracker = Tracker()

    def over_budget(errors):
        raise BudgetExceeded("story", "story over its budget", story="AB-1")
    assert blocked.post_blocked_once(tracker, "AB-1", "e" * 16, [_err()], suggest=over_budget)
    body = tracker.comments[0]
    assert body.startswith(f"{blocked.BLOCKED_MARKER} inputs: {'e' * 16}")
    assert "A person adds the method" in body
    assert "No method was drafted: the model budget is used up" in body


# ─────────────────────────────────────────────────────────────
# The step that needed it
# ─────────────────────────────────────────────────────────────
def test_the_call_site_is_the_whole_step_function_with_its_call_shape():
    line = STEP_FILE.splitlines().index("    assert widget_page.read_status() == text") + 1
    need = blocked.reserved_methods([_err(line=line)])[0]
    site = rm.call_site(_files(), need)
    assert site["code"].splitlines()[0] == "@then(parsers.parse('the status reads \"{text}\"'))"
    assert "assert widget_page.read_status() == text" in site["code"]
    assert "open_widgets" not in site["code"]
    assert site["shape"] == (0, [])
    # a line that no longer holds the call (a repair rewrote it) gives nothing
    assert rm.call_site(_files(), dict(need, line=2))["code"] == ""
    assert rm.call_site([], need)["code"] == ""


def test_the_step_is_kept_as_it_was_when_the_repair_first_saw_it():
    line = STEP_FILE.splitlines().index("    assert widget_page.read_status() == text") + 1
    sites = {}
    rm.record_sites(sites, _files(), [_err(line=line)])
    # the repair rewrote the step around the same call: the first one stays
    rewritten = [NS(file_path="tests/step_defs/test_widgets.py",
                    content=STEP_FILE.replace("def status_reads(", "def status_rewritten("))]
    assert rm.call_site(rewritten, blocked.reserved_methods([_err(line=line)])[0])["code"]
    rm.record_sites(sites, rewritten, [_err(line=line)])
    assert "def status_reads(" in sites["WidgetPage.read_status"]["code"]
    rm.record_sites(None, _files(), [_err(line=line)])          # no dict: nothing to do


# ─────────────────────────────────────────────────────────────
# The checks a draft passes before anyone sees it
# ─────────────────────────────────────────────────────────────
NEED = {"class": "WidgetPage", "method": "read_status", "file": "pages/widget_page.py",
        "step_file": "", "line": 0, "var": "widget_page"}


def test_a_draft_that_passes_is_shown_indented_as_inside_its_class():
    code, problem = rm.check(GOOD, NEED, {"shape": (0, [])}, RESERVED, _no_new_errors)
    assert problem == "" and code.splitlines()[0] == "    def read_status(self) -> str:"
    spliced = rm.splice(RESERVED, "WidgetPage", GOOD)
    cls = next(n for n in ast.walk(ast.parse(spliced)) if isinstance(n, ast.ClassDef))
    assert [f.name for f in cls.body if isinstance(f, ast.FunctionDef)] == \
        ["open_widgets", "read_status"]


def test_a_draft_whose_first_line_lost_its_indent_shows_as_inside_the_class():
    lost = ("def read_status(self) -> str:\n        \"\"\"The status line's text.\"\"\"\n"
            "        return self.get_text(self.sel(\"status_line\"))\n")
    code, problem = rm.check(lost, NEED, None, RESERVED, _no_new_errors)
    assert problem == "" and code == GOOD.rstrip("\n")
    flat = GOOD.replace("\n    ", "\n").lstrip()                 # all at column 0
    assert rm.check(flat, NEED, None, RESERVED, _no_new_errors)[0] == GOOD.rstrip("\n")


@pytest.mark.parametrize("draft, why", [
    ("", "no code was drafted"),
    ("    def read_status(self):\n        return '```'\n", "fence"),
    ("    def read_state(self):\n        return 1\n", "defines `read_state`"),
    ("    def read_status(self):\n        return 1\n\n    def more(self):\n        return 2\n",
     "not exactly one method"),
    ("    @property\n    def read_status(self):\n        return 1\n", "decorator"),
    ("    def read_status(cls):\n        return 1\n", "first parameter"),
    ("    def read_status(self):\n        return eval('1')\n", "code-safety"),
    ("    def read_status(self) ->:\n        pass\n", "does not parse"),
    ("    def read_status(self, flag):\n        return flag\n", "do not take the call"),
    ("    def read_status(self):\n" + "        x = 1\n" * 70, "longer than"),
])
def test_a_draft_that_breaks_a_rule_is_not_shown(draft, why):
    code, problem = rm.check(draft, NEED, {"shape": (0, [])}, RESERVED, _no_new_errors)
    assert code == "" and why in problem


def test_a_draft_the_page_object_checks_refuse_is_not_shown():
    seen = []

    def collect(files):
        seen.append(files[0].content)
        return ["Selector inventory error in 'pages/widget_page.py' line 14: bad key"] \
            if "read_status" in files[0].content else []
    code, problem = rm.check(GOOD, NEED, None, RESERVED, collect)
    assert code == "" and "Selector inventory error" in problem
    assert seen[0] == RESERVED and "def read_status" in seen[1], "before and after the draft"


def test_an_error_the_file_already_had_is_not_blamed_on_the_draft():
    def collect(files):
        line = 3 if "read_status" not in files[0].content else 30
        return [f"Some error in 'pages/widget_page.py' line {line}: old"]
    assert rm.check(GOOD, NEED, None, RESERVED, collect)[1] == ""


def _configured_reserved_page():
    """The configured reference page object, its class and one inventory key."""
    import json
    import yaml
    cfg = yaml.safe_load((ROOT / "config" / "config.yaml").read_text(encoding="utf-8"))
    aut = cfg.get("app_under_test") or {}
    path = (aut.get("reference_files") or {}).get("page_object")
    if not path or path not in (aut.get("reserved_paths") or []):
        pytest.skip("no reserved reference page object configured")
    source = (ROOT / path).read_text(encoding="utf-8")
    cls = next(n for n in ast.parse(source).body if isinstance(n, ast.ClassDef)
               and rm._inventory_page(n))
    from core.app_context import AppContext
    inventory = json.loads(AppContext.load().inventory_path().read_text(encoding="utf-8"))
    key = next(iter(inventory["pages"][rm._inventory_page(cls)]["elements"]))
    return path, cls.name, key, source


def test_the_real_page_object_checks_judge_a_draft_against_the_configured_app():
    from agents.agent2_coder import _collect_repairable_errors
    path, cls, key, source = _configured_reserved_page()
    need = dict(NEED, **{"class": cls, "file": path, "method": "read_suggested_value"})
    good = (f"    def read_suggested_value(self) -> str:\n        \"\"\"The text.\"\"\"\n"
            f"        return self.get_text(self.sel(\"{key}\"))\n")
    assert rm.check(good, need, None, source, _collect_repairable_errors)[1] == ""
    unknown_key = good.replace(f'"{key}"', '"no_such_key_for_this_test"')
    assert "Selector inventory error" in rm.check(unknown_key, need, None, source,
                                                  _collect_repairable_errors)[1]
    no_helper = good.replace("self.get_text(", "self.no_such_helper_for_this_test(")
    assert "Method resolution error" in rm.check(no_helper, need, None, source,
                                                 _collect_repairable_errors)[1]


# ─────────────────────────────────────────────────────────────
# One call, the comment's section and the run log
# ─────────────────────────────────────────────────────────────
def _suggest(llm, errors, tmp_path, limit=3, sites=None):
    (tmp_path / "pages").mkdir(exist_ok=True)
    (tmp_path / "pages" / "widget_page.py").write_text(RESERVED, encoding="utf-8")
    out = []
    inventory = {"pages": {"widgets": {"elements": {"status_line": "#status"},
                                       "conditional": ["status_line"]}}}
    text = rm.suggest(errors, _files(), sites=sites, project_root=tmp_path,
                      inventory=inventory, prompt="RULES", helpers="## Helpers\nself.get_text()",
                      collect=_no_new_errors, llm_factory=lambda: llm, limit=limit,
                      out=out.append)
    return text, out


def test_one_call_drafts_every_method_and_says_why_any_is_not_shown(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")         # the GitHub Actions log format
    line = STEP_FILE.splitlines().index("    assert widget_page.read_status() == text") + 1
    llm = FakeLLM([
        ReservedMethodDraft(class_name="WidgetPage", method_name="read_status", code=GOOD,
                            note="Reads the status line."),
        ReservedMethodDraft(class_name="WidgetPage", method_name="open_more",
                            missing_elements=["the 'more' toggle under the list"]),
    ])
    errors = [_err(line=line), _err("open_more", line=line), _err("close_all", line=line)]
    text, out = _suggest(llm, errors, tmp_path)
    assert len(llm.calls) == 1
    system, user, schema = llm.calls[0]
    assert system == "RULES" and schema is ReservedMethodDrafts
    assert user.count("## Reserved file `pages/widget_page.py`") == 1
    assert "`status_line`: `#status` [conditional: shown only after an interaction]" in user
    assert "assert widget_page.read_status() == text" in user and "## Helpers" in user
    assert "never committed" in text
    assert "`WidgetPage.read_status` (pages/widget_page.py) - Reads the status line." in text
    assert ("```python\n# in class WidgetPage (pages/widget_page.py)\n"
            "    def read_status(self) -> str:") in text
    assert "`WidgetPage.open_more` (pages/widget_page.py) - not drafted" in text
    assert "the 'more' toggle under the list" in text and "plan_inventory element" in text
    assert "`WidgetPage.close_all` (pages/widget_page.py) - no draft shown: the model's " \
           "answer did not include it. The Agent 2 run log has the model's answer." in text
    groups = [line for line in out if line.startswith("::group::")]
    assert groups == ["::group::Suggested method (not committed, shown on the story): "
                      "WidgetPage.read_status",
                      "::group::Suggested method (not committed, not shown): WidgetPage.open_more",
                      "::group::Suggested method (not committed, not shown): WidgetPage.close_all"]
    token = out[1].split("::stop-commands::")[1]
    assert f"::{token}::" in out, "workflow commands are off while the draft prints"


def test_at_most_the_configured_number_is_drafted_and_none_costs_nothing(tmp_path):
    llm = FakeLLM([])
    errors = [_err(m) for m in ("a_one", "b_two", "c_three", "d_four")]
    text, _out = _suggest(llm, errors, tmp_path, limit=2)
    assert llm.calls[0][1].count("### `WidgetPage.") == 2
    # the rest are named, never dropped in silence (2 Dec 2026: 7 needed, 3 drafted)
    assert ("Not drafted (2, past the 2 drafted per refusal - "
            "`agents.agent2_coder.suggest_reserved_methods_max`): "
            "`WidgetPage.c_three`, `WidgetPage.d_four`.") in text
    llm = FakeLLM([])
    assert "Not drafted" not in _suggest(llm, errors[:2], tmp_path, limit=2)[0]
    llm = FakeLLM([])
    assert _suggest(llm, ["anything else"], tmp_path)[0] == "" and llm.calls == []
    assert _suggest(llm, [_err()], tmp_path, limit=0)[0] == "" and llm.calls == []


def test_the_draft_is_made_from_the_step_kept_during_the_repair(tmp_path):
    kept = {"WidgetPage.read_status": {"code": "def kept_step(widget_page):\n    pass",
                                       "shape": (0, [])}}
    llm = FakeLLM([])
    _suggest(llm, [_err(line=1)], tmp_path, sites=kept)
    assert "def kept_step(widget_page):" in llm.calls[0][1]


def test_the_section_reads_as_code_in_the_tracker_s_markup():
    from integrations.jira_markup import markdown_to_jira_wiki
    section = rm.render([{"class": "WidgetPage", "method": "read_status",
                          "file": "pages/widget_page.py", "code": GOOD.rstrip("\n"),
                          "note": "Reads it."}])
    none = rm.render([{"class": "WidgetPage", "method": "read_status",
                       "file": "pages/widget_page.py", "code": "", "problem": "it is bad."}])
    assert "none shown" in none and "never committed" not in none and "bad. The Agent" in none
    wiki = markdown_to_jira_wiki(section)
    # the tracker trims a block's leading whitespace: the first line is the
    # placement note, so the method keeps its class indent; Python, not Java
    assert ("{code:python}\n# in class WidgetPage (pages/widget_page.py)\n"
            "    def read_status(self) -> str:") in wiki
    assert 'return self.get_text(self.sel("status_line"))\n{code}' in wiki
    assert rm.render([]) == ""


# ─────────────────────────────────────────────────────────────
# Agent 2's wiring, the switch and the light model
# ─────────────────────────────────────────────────────────────
def test_both_refusal_sites_pass_the_drafter_and_the_repair_keeps_the_step():
    source = (ROOT / "agents" / "agent2_coder.py").read_text(encoding="utf-8")
    assert source.count("suggest=_reserved_method_suggester(") == 2
    assert "reserved_sites=reserved_sites," in source
    assert "record_sites(reserved_sites, generated_files, all_errors)" in source


def test_the_switch_turns_the_drafts_off(monkeypatch):
    import agents.agent2_coder as a2
    monkeypatch.setattr(a2, "load_agent_config", lambda *a: {"suggest_reserved_methods": False})
    assert a2._reserved_method_suggester([], {}, None) is None
    monkeypatch.setattr(a2, "load_agent_config", lambda *a: {})
    assert callable(a2._reserved_method_suggester([], {}, None))

    def unreadable(*a):
        raise OSError("config gone")
    monkeypatch.setattr(a2, "load_agent_config", unreadable)
    assert a2._reserved_method_suggester([], {}, None) is None, "never masks the refusal"


def test_the_drafter_asks_the_light_model(monkeypatch, tmp_path):
    import agents.agent2_coder as a2
    made = []

    class Client:
        def __init__(self, **kwargs):
            made.append(kwargs)

        def invoke_structured(self, **kwargs):
            return ReservedMethodDrafts(drafts=[])
    monkeypatch.setattr(a2, "LLMClient", Client)
    monkeypatch.setattr(a2, "load_agent_config", lambda *a: {})
    monkeypatch.setenv("LLM_MODEL_LIGHT", "small-model")
    suggest = a2._reserved_method_suggester([], {}, NS(inventory_path=lambda: tmp_path / "none"))
    suggest([_err()])
    # room for the light model's reasoning AND the drafts (2 Dec 2026: 4,000 tokens
    # went on reasoning and the answer was cut 920 characters in)
    assert made == [{"temperature": 0.0, "max_output_tokens": 12288 + 2048 * 3,
                     "model": "small-model",
                     "input_cap_setting": "agents.agent2_coder.max_input_tokens"}]
    assert a2._reserved_method_output_budget(1) == 12288 + 2048
    assert a2._reserved_method_output_budget(0) == 12288 + 2048
    assert a2._reserved_method_output_budget(50) == a2._RESERVED_METHOD_MAX_TOKENS == 32768
    monkeypatch.delenv("LLM_MODEL_LIGHT")
    suggest([_err()])
    assert made[-1]["model"] is None


def test_a_client_can_name_its_own_model(monkeypatch):
    from core.llm_client import LLMClient
    monkeypatch.setenv("LLM_MODEL", "main-model")
    assert LLMClient(model="small-model").model_name == "small-model"
    assert LLMClient(model="").model_name == "main-model"
    assert LLMClient().model_name == "main-model"


def test_the_workflow_gives_agent_2_the_light_model_beside_its_own():
    """Agent 2 runs on LLM_MODEL and has LLM_MODEL_LIGHT beside it (its
    suggestions use the light one): the workflow hands both to `qa job
    agent2`, whose step routes them (scripts/qa_job.py)."""
    import yaml
    from core import job_runner
    from scripts.qa_job import JOBS
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "agent2_coder.yml")
                        .read_text(encoding="utf-8"))
    step = next(s for job in wf["jobs"].values() for s in job["steps"] if s.get("id") == "code")
    assert step["env"]["LLM_MODEL"] == "${{ vars.LLM_MODEL }}"
    assert step["env"]["LLM_MODEL_LIGHT"] == "${{ vars.LLM_MODEL_LIGHT }}"
    agent = next(s for s in JOBS["agent2"].steps if s.id == "agent2")
    env = agent.env(job_runner.Ctx("manual", {}, base_env={"LLM_MODEL_LIGHT": "small"}))
    assert env["LLM_MODEL"] == "claude-opus-4-6" and env["LLM_MODEL_FALLBACK"] == "small"
    whole = job_runner.step_env(agent, job_runner.Ctx("manual", {}, base_env={
        "LLM_MODEL": "big", "LLM_MODEL_LIGHT": "small"}), host_vars=("T", "R"))
    assert whole["LLM_MODEL"] == "big" and whole["LLM_MODEL_LIGHT"] == "small"


def test_the_draft_is_told_the_generator_s_own_page_object_rules(tmp_path):
    generate = (ROOT / "prompts" / "agent2_coder_generate.md").read_text(encoding="utf-8")
    rules = rm.page_object_rules(generate)
    for heading in rm.PAGE_OBJECT_RULES:
        assert ("\n" + heading) in generate, f"heading gone from the generation prompt: {heading}"
        assert heading in rules
    assert "{base_page_helpers_block}" not in rules and len(rules) <= rm._MAX_RULES_CHARS
    text = "# Intro\n## Kept rule\nkeep me\n{some_block}\n## Other\nnot me\n"
    assert rm.page_object_rules(text, ("## Kept rule",)) == "## Kept rule\nkeep me"
    llm = FakeLLM([])
    rm.suggest([_err()], _files(), project_root=tmp_path, inventory={}, prompt="R", helpers="",
               collect=_no_new_errors, llm_factory=lambda: llm, rules="## Kept rule\nkeep me",
               out=lambda line: None)
    assert "## The page-object rules the checks enforce" in llm.calls[0][1]
    assert "keep me" in llm.calls[0][1]
    source = (ROOT / "agents" / "agent2_coder.py").read_text(encoding="utf-8")
    assert 'rules=reserved.page_object_rules(load_prompt("agent2_coder_generate.md"))' in source


def test_a_refused_draft_is_named_with_the_check_s_own_words():
    def collect(files):
        return ["Waiting predicate error in 'pages/widget_page.py' line 14: first sentence. "
                + "Second sentence " + "x" * 400] if "read_status" in files[0].content else []
    problem = rm.check(GOOD, NEED, None, RESERVED, collect)[1]
    assert problem == ("a check on the page object refuses it: Waiting predicate error in "
                       "'pages/widget_page.py' line 14: first sentence.")


def test_the_switch_is_on_in_config_and_the_rules_are_in_the_prompt():
    import yaml
    cfg = yaml.safe_load((ROOT / "config" / "config.yaml").read_text(encoding="utf-8"))
    a2cfg = cfg["agents"]["agent2_coder"]
    assert a2cfg["suggest_reserved_methods"] is True
    assert a2cfg["suggest_reserved_methods_max"] == 3
    rules = (ROOT / "prompts" / "agent2_reserved_method.md").read_text(encoding="utf-8")
    for must in ("never committed", 'self.sel("<key>")', "do NOT\n   invent a key",
                 "missing_elements", "No assertions", "BASEPAGE-REQUEST"):
        assert must in rules, must


def test_a_class_named_another_way_still_matches_and_model_text_stays_plain(tmp_path):
    llm = FakeLLM([ReservedMethodDraft(class_name="pages.widget_page.WidgetPage",
                                       method_name="read_status", code=GOOD,
                                       note="Reads {code} the ``` status.")])
    text, _out = _suggest(llm, [_err()], tmp_path)
    assert "(pages/widget_page.py)\n    def read_status(self) -> str:" in text
    assert "Reads (code) the  status." in text and "{code}" not in text


def test_a_fence_keeps_a_language_the_tracker_highlights_and_nothing_else():
    from integrations.jira_markup import markdown_to_jira_wiki
    assert markdown_to_jira_wiki("```python\nx = 1\n```") == "{code:python}\nx = 1\n{code}"
    assert markdown_to_jira_wiki("```json\n{}\n```") == "{code:json}\n{}\n{code}"
    assert markdown_to_jira_wiki("```gherkin\nGiven x\n```") == "{code}\nGiven x\n{code}"
    assert markdown_to_jira_wiki("```\nplain\n```") == "{code}\nplain\n{code}"
    # a JSON block written this way is still read back by the one reader
    from core.json_block import read_json_block
    assert read_json_block(markdown_to_jira_wiki('note\n```json\n{"a": 1}\n```')) == {"a": 1}


def test_the_draft_section_never_asks_for_a_run_by_key():
    """2 Dec 2026 (comment 14053): the section said "Then run Agent 2 with this
    story's key" under the line saying the scan retries by itself."""
    shown = rm.render([{"class": "WidgetPage", "method": "read_status", "file": "pages/w.py",
                        "code": GOOD.rstrip("\n"), "note": ""}],
                      [{"class": "WidgetPage", "method": "other"}], 1)
    none = rm.render([{"class": "WidgetPage", "method": "read_status", "file": "pages/w.py",
                       "code": "", "problem": "bad"},
                      {"class": "WidgetPage", "method": "open_more", "file": "pages/w.py",
                       "code": "", "missing_elements": ["a toggle"]}])
    for text in (shown, none):
        assert "story's key" not in text
        assert "runs the story again by itself" in text
