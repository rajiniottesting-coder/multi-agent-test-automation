"""A story's Jira Components resolve to the project's own names, the same way in
every reader and writer (core/app_context.py resolve_component_names).

2 Dec 2026: Components were matched letter for letter. A Component spelt in the
singular beside a plural notes module (or misspelt) selected no module and no
inventory page - every module and page was read - and the notes addition
offered a second, misspelt notes file; the exploration step could write the
misspelling into the inventory, where later stories would match it as correct.
Now: check 1 the notes modules, check 2 the inventory's Component names; letter
case, spaces, hyphens, singular/plural, an aliases table and one clearly
closest misspelling resolve; nothing is guessed between two names or for a
name merely close to one; every correction is reported for Jira.

Generic names only (invented modules and pages); the last test reads the
configured inventory itself, never a name from it.
"""
import itertools
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import yaml

import core.app_context as ac
from core import context_update as cu
from core import page_explore as pe
from core.app_context import (ComponentMatch, component_notices, filter_inventory_by_components,
                              resolve_component_names, select_note_modules, selected_page_names)

SETTINGS = {"aliases": {}, "typo_similarity": 0.85, "new_name_below": 0.7}
_REAL_SETTINGS = ac.component_settings
NOTES = ["invoices", "user_management", "shipping_rates"]
INVENTORY = {"pages": {
    "menu": {"always": True, "elements": {"home": "#home"}},
    "invoice_list": {"components": ["Invoices"], "elements": {"row": ".row"}},
    "invoice_detail": {"components": ["Invoices", "Payments"], "elements": {"pay": "#pay"}},
    "users": {"components": ["User Management"], "elements": {"add": "#add"}},
    "rates": {"components": ["Shipping Rates"], "elements": {"rate": "#rate"}},
}}


def _one(name, notes=NOTES, inventory=("Invoices", "Payments", "User Management",
                                       "Shipping Rates"), settings=SETTINGS) -> ComponentMatch:
    return resolve_component_names([name], notes, inventory, settings)[0]


@pytest.fixture(autouse=True)
def _defaults(monkeypatch):
    """The tests' own settings - never the project's aliases."""
    monkeypatch.setattr(ac, "component_settings", lambda: dict(SETTINGS))


# ── the rules ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("given", ["Invoices", "invoices", " INVOICES ", "Shipping-Rates",
                                   "shipping rates", "user_management"])
def test_letter_case_spaces_and_hyphens_are_the_same_name(given):
    m = _one(given)
    assert m.how == "exact" and m.resolved and not m.corrected


@pytest.mark.parametrize("given, name", [("Invoice", "Invoices"), ("Shipping Rate", "Shipping Rates"),
                                         ("User Managements", "User Management")])
def test_singular_and_plural_are_the_same_name(given, name):
    m = _one(given)
    assert (m.name, m.how) == (name, "plural") and m.corrected


@pytest.mark.parametrize("a, b", [("categories", "category"), ("boxes", "box"),
                                  ("addresses", "address"), ("batches", "batch")])
def test_the_plural_rule_is_applied_to_both_names(a, b):
    assert ac._component_key(a) == ac._component_key(b)


@pytest.mark.parametrize("word", ["status", "analysis", "access", "bus"])
def test_a_word_that_only_ends_in_s_keeps_it(word):
    assert ac._component_key(word) == word


@pytest.mark.parametrize("given, name", [("invoce", "Invoices"), ("Invocies", "Invoices"),
                                         ("Inovices", "Invoices"),
                                         ("User Managment", "User Management"),
                                         ("Shiping Rates", "Shipping Rates")])
def test_one_clearly_closest_misspelling_is_read_as_that_name(given, name):
    m = _one(given)
    assert (m.name, m.how) == (name, "typo") and m.corrected


@pytest.mark.parametrize("given, known", [("Ledgr", "ledger"), ("Ledegr", "ledger"),
                                          ("Ledgerr", "ledger")])
def test_one_letter_left_out_added_or_swapped_is_a_misspelling(given, known):
    m = resolve_component_names([given], [known], (), SETTINGS)[0]
    assert (m.name, m.how) == ("Ledger", "typo")


@pytest.mark.parametrize("given, known", [("Dates", "rates"), ("Lend", "lent")])
def test_one_letter_changed_in_a_short_name_is_another_word(given, known):
    assert resolve_component_names([given], [known], (), SETTINGS)[0].how == "uncertain"


def test_a_name_close_to_two_names_is_not_guessed():
    m = resolve_component_names(["Gadget C"], ["gadget_a", "gadget_b"], (), SETTINGS)[0]
    assert m.how == "uncertain" and m.name is None
    assert set(m.candidates) == {"Gadget A", "Gadget B"}


def test_a_name_close_but_not_close_enough_is_not_guessed():
    m = resolve_component_names(["Bolt"], ["bold"], (), SETTINGS)[0]
    assert m.how == "uncertain" and m.name is None and m.candidates == ("Bold",)


def test_a_very_short_name_is_never_read_as_a_misspelling():
    m = resolve_component_names(["inq"], ["ink"], (), SETTINGS)[0]
    assert m.how == "uncertain" and m.name is None


def test_a_name_far_from_every_known_name_is_new():
    m = _one("Warehouse Transfers")
    assert m.how == "new" and m.name is None and not m.corrected


def test_the_aliases_table_maps_what_no_spelling_rule_finds():
    settings = {**SETTINGS, "aliases": {"Billing": "Invoices"}}
    m = _one("billing", settings=settings)
    assert (m.name, m.how) == ("Invoices", "alias")


def test_an_alias_to_a_name_the_project_does_not_have_resolves_nothing():
    settings = {**SETTINGS, "aliases": {"Billing": "Ledgers"}}
    assert _one("Billing", settings=settings).how == "new"


def test_each_name_once_and_empty_names_skipped():
    out = resolve_component_names(["Invoices", "", "  ", "Invoices", None], NOTES, (), SETTINGS)
    assert [m.given for m in out] == ["Invoices"]


# ── check 1, then check 2 ──────────────────────────────────────────────────

def test_check_one_the_notes_returns_the_inventorys_spelling():
    m = _one("user managment")
    assert m.source == "notes" and m.name == "User Management"


def test_a_module_the_inventory_does_not_name_is_given_in_words():
    m = resolve_component_names(["shiping_rates"], ["shipping_rates"], (), SETTINGS)[0]
    assert m.name == "Shipping Rates"


def test_check_two_the_inventory_when_no_module_matches():
    m = _one("Paymnts")
    assert (m.source, m.name, m.how) == ("inventory", "Payments", "typo")


# ── the notices a person reads ───────────────────────────────────────────

def test_every_correction_and_every_unguessed_name_is_reported():
    lines = component_notices(resolve_component_names(
        ["Invoices", "invoce", "Invoice", "Gadget C", "Warehouse"],
        NOTES + ["gadget_a", "gadget_b"], (), SETTINGS))
    assert len(lines) == 4, "an exact name is not reported"
    assert "`invoce` read as `Invoices` (closest match)" in lines[0] and "rename it in the tracker" in lines[0]
    assert "(singular/plural)" in lines[1]
    assert "`Gadget C`" in lines[2] and "nothing was guessed" in lines[2]
    assert "`Warehouse` matches no notes module" in lines[3]
    assert len(component_notices(resolve_component_names(["Warehouse"], NOTES, (), SETTINGS),
                                 include_new=False)) == 0


# ── every reader resolves the same way ───────────────────────────────────

@pytest.fixture
def project(tmp_path):
    """A project: notes modules, and the inventory where config.yaml says it is."""
    folder = tmp_path / "prompts" / "app_context"
    folder.mkdir(parents=True)
    for name in ["core"] + NOTES:
        (folder / f"{name}.md").write_text(f"# {name}\n", encoding="utf-8")
    rel = (yaml.safe_load(ac.CONFIG_YAML.read_text(encoding="utf-8"))
           .get("app_under_test") or {}).get("inventory_file")
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(INVENTORY), encoding="utf-8")
    return tmp_path


def test_the_notes_modules_a_misspelt_component_selects(project):
    folder = project / "prompts" / "app_context"
    assert [p.stem for p in select_note_modules(folder, ["invoce"])] == ["core", "invoices"]
    assert [p.stem for p in select_note_modules(folder, ["Invoice"])] == ["core", "invoices"]
    # Not guessed: every module, as before (the safe default).
    assert len(select_note_modules(folder, ["Gadget C"])) == 4


def test_the_run_log_names_the_notes_a_reader_was_given(project, caplog):
    """A run's log must show which modules reached the prompt - also when every
    Component matched, where it used to say nothing."""
    folder = project / "prompts" / "app_context"
    with caplog.at_level("INFO", logger=ac.__name__):
        select_note_modules(folder, ["invoce"])
        select_note_modules(folder)
    given = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Module context: Components")]
    assert given[0] == "Module context: Components ['invoce'] -> core.md, invoices.md"
    assert given[1].startswith("Module context: Components none -> core.md, ")
    assert given[1].count(".md") == 4


def test_the_inventory_pages_a_misspelt_component_selects():
    assert selected_page_names(INVENTORY, ["invoce"]) == {"menu", "invoice_list", "invoice_detail"}
    assert set(filter_inventory_by_components(INVENTORY, ["Invoice"])["pages"]) == {
        "menu", "invoice_list", "invoice_detail"}
    assert selected_page_names(INVENTORY, ["Warehouse"]) == set(INVENTORY["pages"])


def test_impact_layer_two_matches_by_the_same_key():
    from core.impact_analysis import component_match
    from core.impact_graph import ImpactGraph, ScenarioNode
    node = ScenarioNode(file="f", title="s", jira_key=None, steps=(), step_definitions=(),
                        methods=frozenset(), shared_methods=frozenset(), elements=frozenset(),
                        pages=frozenset(), components=frozenset({"Invoices"}))
    graph = ImpactGraph(scenarios=[node])
    assert graph.scenarios_in_component("invoice") == [node]
    assert graph.scenarios_in_component("Payments") == []
    assert component_match(SimpleNamespace(ref="f::s"), graph, ["INVOICE"]) == 1.0


# ── the writers never write a misspelling ────────────────────────────────

def test_a_new_notes_module_only_for_a_name_no_module_covers(project):
    out = cu.new_module_paths(["invoce", "Payments", "Paymnts", "Gadget", "Warehouse"],
                              project, INVENTORY)
    # misspelt module: none; known to the inventory only: named as it spells it;
    # a new name: its own file (as before).
    assert out == {"prompts/app_context/payments.md": "Payments",
                   "prompts/app_context/gadget.md": "Gadget",
                   "prompts/app_context/warehouse.md": "Warehouse"}


def test_a_name_close_to_a_module_but_not_clearly_it_starts_no_module(project):
    (project / "prompts" / "app_context" / "bold.md").write_text("# Bold\n")
    assert cu.new_module_paths(["Bolt"], project, INVENTORY) == {}


def test_an_explored_page_takes_the_projects_spelling(project):
    assert pe.components_for(["invoce"], ["Invoices"], "x", INVENTORY, project) == ["Invoices"]
    assert pe.components_for(["Paymnts"], [], "x", INVENTORY, project) == ["Payments"]
    # A new name is written as the story spells it - and reported for a check.
    assert pe.components_for(["Warehouse"], [], "x", INVENTORY, project) == ["Warehouse"]
    notes = pe.component_notices_for(["Warehouse", "invoce"], INVENTORY, project)
    assert any("`Warehouse` is new to the inventory" in n for n in notes)
    assert any("`invoce` read as `Invoices`" in n for n in notes)


def test_an_unguessed_name_never_reaches_the_inventory(project):
    (project / "prompts" / "app_context" / "bold.md").write_text("# Bold\n")
    assert pe.components_for(["Bolt"], ["Bold Things"], "bolt_page", INVENTORY, project) == [
        "Bold Things"], "the menu link's words, not the unguessed Jira name"


def test_without_the_inventory_the_explored_page_keeps_the_old_rule():
    assert pe.components_for(["invoce"], [], "x") == ["invoce"]


# ── the context update and notes addition carry the notices ──────────────

def test_the_story_names_and_notices_for_a_context_flow(project):
    names, notices = cu.story_components(["invoce", "Shipping Rates"], project)
    assert names == ["Invoices", "Shipping Rates"]
    assert len(notices) == 1 and "`invoce` read as `Invoices`" in notices[0]


def test_the_notes_addition_reports_the_correction(project, monkeypatch):
    from core.schemas import NoteAddition, NoteAdditions
    monkeypatch.setattr(cu, "context_sources", lambda root: {
        "prompts/app_context/core.md": "# core\n",
        "prompts/app_context/invoices.md": "# invoices\n",
        "prompts/app_context/user_management.md": "# user_management\n",
        "prompts/app_context/shipping_rates.md": "# shipping_rates\n"})
    monkeypatch.setattr(cu, "story_scenarios", lambda root, keys: [])
    seen = {}

    def answer(system_prompt="", user_prompt="", output_schema=None):
        seen["prompt"] = user_prompt
        return NoteAdditions(additions=[NoteAddition(
            path="prompts/app_context/invoices.md", heading="", text="## Totals\n- A total is shown.",
            reason="AC1")])
    llm = MagicMock()
    llm.invoke_structured.side_effect = answer
    tracker = MagicMock()
    tracker.get_comments.return_value = []
    tracker.get_linked_test_cases.return_value = []
    tracker.get_story.return_value = {"summary": "Totals", "description": "AC1",
                                      "components": ["invoce"]}
    host = MagicMock()
    host.branch_exists.return_value = False
    out = cu.propose_addition_for_story(tracker, host, llm, "AB-9",
                                        {"context_update": {"enabled": True}}, project,
                                        dry_run=True)
    assert out["files"] == ["prompts/app_context/invoices.md"]
    assert "`invoce` read as `Invoices`" in out["body"]
    assert "user_management.md" not in seen["prompt"], "only the resolved module is offered"


# ── the project's own names stay apart ────────────────────────────────────

def test_the_configured_inventory_has_no_two_names_one_misspelling_apart():
    """A misspelling merged by hand would make check 2 confirm it: every pair
    of the inventory's Component names must be further apart than a typo."""
    inventory = ac.project_inventory(ac.PROJECT_ROOT)
    if not inventory:
        pytest.skip("no inventory configured")
    names = ac.inventory_component_names(inventory)
    close = [(a, b) for a, b in itertools.combinations(names, 2)
             if ac._component_key(a) == ac._component_key(b)
             or ac._similarity(ac._component_key(a), ac._component_key(b)) >= SETTINGS["typo_similarity"]]
    assert not close, f"inventory Component names one misspelling apart: {close}"


def test_the_settings_block_has_its_defaults_and_never_raises(monkeypatch):
    from core import ops_settings
    monkeypatch.setattr(ops_settings, "section", lambda name: {
        "aliases": "not a table", "typo_similarity": 0.9, "new_name_below": 0.6})
    assert _REAL_SETTINGS() == {"aliases": {}, "typo_similarity": 0.9, "new_name_below": 0.6,
                                "from_story_text": True}
    monkeypatch.setattr(ops_settings, "section", lambda name: {
        **ops_settings.DEFAULTS["components"], "aliases": {"Billing": "Invoices", "": "x"}})
    assert _REAL_SETTINGS() == {"aliases": {"Billing": "Invoices"}, "typo_similarity": 0.85,
                                "new_name_below": 0.7, "from_story_text": True}


# ── X11: a story with no Component is scoped by what its text names ─────────

def test_the_components_a_story_text_names():
    """A page's key or Component, as words, plural or written together; the
    `always` page never; a notes module by its name; nothing invented."""
    named = ac.components_named_in
    assert named("Pay an invoice from its detail page", INVENTORY) == ["Invoices", "Payments"]
    assert named("The USERS list gets a filter", INVENTORY) == ["User Management"]
    assert named("New shipping rate for islands", INVENTORY) == ["Shipping Rates"]
    assert named("A link in the menu", INVENTORY) == [], "the always page names nothing"
    assert named("Something else entirely", INVENTORY) == []
    assert named("Edit the usermanagement screen", INVENTORY) == ["User Management"]
    assert named("A note about invoices", {"pages": {}}, ["invoices"]) == ["invoices"]


def test_a_page_key_written_as_two_words_or_one():
    inv = {"pages": {"signin": {"components": ["Access"]}, "check_out": {"components": ["Pay"]}}}
    assert ac.components_named_in("After I sign in", inv) == ["Access"]
    assert ac.components_named_in("At checkout", inv) == ["Pay"]


def test_the_story_scope(monkeypatch):
    monkeypatch.setattr(ac, "component_settings", lambda: {**SETTINGS, "from_story_text": True})
    inv = {"pages": {**INVENTORY["pages"], "start": {"url": "/", "components": ["Start"]}}}
    # The tracker's Components win, untouched.
    assert ac.story_scope(["Payments"], "users", inventory=inv) == \
        ac.StoryScope(("Payments",), "tracker")
    # None on the story: what its text names, with the start page (tests open there).
    s = ac.story_scope([], "Change the users list", inventory=inv)
    assert s == ac.StoryScope(("User Management", "Start"), "story text")
    assert s.names == ["User Management", "Start"]
    # It names nothing: everything, as before - and never the start page alone.
    assert ac.story_scope(None, "Something else", inventory=inv) == ac.StoryScope((), "none")
    assert ac.StoryScope((), "none").names is None
    monkeypatch.setattr(ac, "component_settings", lambda: {**SETTINGS, "from_story_text": False})
    assert ac.story_scope([], "Change the users list", inventory=inv).source == "none"


def test_the_start_page_is_the_page_at_the_root_path():
    assert ac.start_page_components({"pages": {
        "menu": {"always": True, "url": "/", "components": ["Menu"]},
        "home": {"url": "https://example.test/", "components": ["Home"]}}}) == ["Home"]
    assert ac.start_page_components({"pages": {"a": {"url": "/a", "components": ["A"]}}}) == []
    assert ac.start_page_components(None) == []
