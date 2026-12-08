"""A step does what it says, on the element it names (validators/step_fidelity.py).

10 Nov 2026: a side panel the inventory had no key for was "tested" through
the main list's item names, an item's page opened by name and a page-loaded
check - every gate passed. One model reading names such steps; their
scenarios are left out as not automated, and a story left with nothing is
refused naming them.
"""
from types import SimpleNamespace as NS

from validators import step_fidelity
from validators.action_steps import leave_out_stand_ins

PAGE = '''
class BasePage:
    def sel(self, key):
        return key

    def get_texts(self, locator):
        return []


class ShopPage(BasePage):
    INVENTORY_PAGE = "shop"

    def item_names(self):
        """The names in the main list."""
        return self.get_texts(self.sel("item_names"))

    def is_loaded(self):
        return True
'''

FEATURE = '''Feature: Side panel
  Background:
    Given I am on the shop page

  # JIRA: AB-2 (hash: 1) owner: AB-1
  Scenario: The side panel lists its filters
    Then the side panel lists "Red"

  # JIRA: AB-3 (hash: 2) owner: AB-1
  Scenario: The main list shows items
    Then the main list shows items
'''

STEPS = '''from pytest_bdd import given, then, parsers, scenarios

scenarios("side_panel.feature")


@given("I am on the shop page")
def on_shop(shop_page):
    shop_page.is_loaded()


@then(parsers.parse('the side panel lists "{name}"'))
def panel_lists(shop_page, name):
    assert name in shop_page.item_names()


@then("the main list shows items")
def main_list(shop_page):
    assert shop_page.item_names()
'''

INVENTORY = {"pages": {"shop": {"elements": {"item_names": ".list .name"},
                                "elements_notes": {"item_names": "names in the main list"}}}}


def _files():
    return [NS(file_path="features/side_panel.feature", content=FEATURE, is_new_file=True),
            NS(file_path="tests/step_defs/test_side_panel.py", content=STEPS, is_new_file=True)]


def _root(tmp_path):
    (tmp_path / "pages").mkdir(exist_ok=True)
    (tmp_path / "pages" / "shop_page.py").write_text(PAGE, encoding="utf-8")
    return tmp_path


class _LLM:
    def __init__(self, answer=None, error=None):
        self.answer, self.error, self.prompts = answer, error, []

    def invoke_structured(self, system_prompt, user_prompt, output_schema):
        self.prompts.append(user_prompt)
        if self.error:
            raise self.error
        return self.answer


def test_each_step_is_read_beside_the_code_and_elements_it_uses(tmp_path):
    steps = step_fidelity.step_bindings(_files(), INVENTORY, _root(tmp_path))
    panel = next(s for s in steps if s["phrase"] == 'the side panel lists "{name}"')
    assert panel["keyword"] == "then"
    assert "ShopPage.item_names" in panel["code"], "the page-object method that runs is named"
    assert any("def item_names" in src for _n, src in panel["methods"])
    assert "shop.item_names: .list .name - note: names in the main list" in panel["code"]


def test_each_method_is_shown_once_and_every_step_is_read(tmp_path):
    """11 Nov 2026: eight steps repeated the same helpers under every step; the
    last step went unread. Each method's code is shown once, after the steps."""
    steps = step_fidelity.step_bindings(_files(), INVENTORY, _root(tmp_path))
    text, read = step_fidelity._prompt(steps, 60000)
    assert read == len(steps) == 3
    assert text.count("def item_names") == 1 and text.count("ShopPage.item_names") >= 3


def test_over_the_limit_inherited_helpers_lose_their_code_before_a_step_is_dropped(tmp_path):
    big = "\n".join(f"        x{i} = {i}" for i in range(60))
    helper = "    def get_texts(self, locator):\n        return []"
    assert helper in PAGE
    page = PAGE.replace(helper, "    def get_texts(self, locator):\n"
                                '        """Texts of every match."""\n' + big + "\n        return []")
    (tmp_path / "pages").mkdir()
    (tmp_path / "pages" / "shop_page.py").write_text(page, encoding="utf-8")
    steps = step_fidelity.step_bindings(_files(), INVENTORY, tmp_path)
    full, _ = step_fidelity._prompt(steps, 10 ** 6)
    short, read = step_fidelity._prompt(steps, len(full) - 1)
    assert read == len(steps), "every step is still read"
    assert "x59 = 59" in full and "x59 = 59" not in short
    assert '"""Texts of every match."""' in short and "inherited helper - code not shown" in short
    assert 'return self.get_texts(self.sel("item_names"))' in short, "the page's own code stays"


def test_a_named_stand_in_becomes_an_error_and_its_scenario_is_left_out(tmp_path):
    steps = step_fidelity.step_bindings(_files(), INVENTORY, _root(tmp_path))
    sid = next(s["id"] for s in steps if s["phrase"].startswith("the side panel"))
    llm = _LLM(step_fidelity.StepFidelityAudit(stand_ins=[step_fidelity.StepFinding(
        id=sid, reason="names the side panel's filters, and reads the main list's item names")]))
    errors = step_fidelity.audit(llm, _files(), INVENTORY, "prompt", _root(tmp_path))
    assert errors == [
        "Step fidelity error in 'tests/step_defs/test_side_panel.py': the step `Then the side "
        "panel lists \"{name}\"` - names the side panel's filters, and reads the main list's "
        "item names. Its code acts on or checks a different element than the step names, so "
        "the scenario passes or fails for something the story does not state. If the app "
        "inventory has no key for the element, a person adds it."]
    files, left_out = leave_out_stand_ins(_files(), errors)
    feature = next(f.content for f in files if f.file_path.endswith(".feature"))
    steps_file = next(f.content for f in files if f.file_path.endswith(".py"))
    assert "AB-2" not in feature and "AB-3" in feature and "Background" in feature
    assert "panel_lists" not in steps_file and "main_list" in steps_file
    assert list(left_out) == ["AB-2"]
    assert "acts on or checks a different element than it names" in left_out["AB-2"]
    assert "reads the main list's item names" in left_out["AB-2"]


def test_a_story_left_with_nothing_keeps_its_files_for_the_refusal(tmp_path):
    error = ("Step fidelity error in 'tests/step_defs/test_side_panel.py': the step `Then the "
             "main list shows items` - x. Its code acts on or checks a different element")
    both = [error, error.replace("the main list shows items", 'the side panel lists "{name}"')]
    files, left_out = leave_out_stand_ins(_files(), both)
    assert left_out == {} and [f.content for f in files] == [f.content for f in _files()]


def test_nothing_is_named_when_the_call_fails_or_names_no_known_step(tmp_path):
    from core import llm_client
    root = _root(tmp_path)
    llm_client.reset_usage()
    assert step_fidelity.audit(_LLM(error=RuntimeError("down")), _files(), INVENTORY, "p",
                               root) == []
    # G10: the pull request says the audit was not run
    assert "**Step fidelity audit** - RuntimeError: down" in llm_client.skipped_checks_note()
    llm_client.reset_usage()
    unknown = step_fidelity.StepFidelityAudit(stand_ins=[
        step_fidelity.StepFinding(id="S99", reason="x")])
    assert step_fidelity.audit(_LLM(unknown), _files(), INVENTORY, "p", root) == []


def test_the_files_of_another_story_are_not_read(tmp_path):
    steps = step_fidelity.step_bindings(_files(), INVENTORY, _root(tmp_path),
                                        skip={"tests/step_defs/test_side_panel.py"})
    assert steps == []


def test_the_refusal_advice_names_the_missing_element():
    from core import blocked
    text = blocked.blocked_comment("AB-1", "fp", [
        "Step fidelity error in 'tests/step_defs/test_x.py': the step `Then y` - z. Its code "
        "acts on or checks a different element than the step names"])
    assert "acts on or checks a different element than the step names" in text
    assert "plan_inventory element" in text and "retires the test case" in text


def test_agent2_reads_the_steps_after_the_gate_and_refuses_a_story_left_with_nothing():
    from pathlib import Path
    source = Path("agents/agent2_coder.py").read_text(encoding="utf-8")
    assert "step_fidelity.audit(" in source and 'load_prompt("agent2_step_fidelity.md")' in source
    assert "Step fidelity gate failed for" in source
    assert source.index("step_fidelity.audit(") < source.index("# 4c-pre. COVERAGE")


def test_a_story_the_plan_left_out_entirely_is_told_to_add_the_elements():
    from core import blocked
    text = blocked.blocked_comment("AB-1", "fp", [
        "AB-2: no scenario of its own in this pull request - the plan's notes: needs the side "
        "panel's filter links on shop, not in the app inventory."])
    assert "need element(s) - or a page - the app inventory does not have" in text
    assert "plan_inventory element" in text and "Change that test case" not in text


def test_agent2_generates_nothing_when_the_plan_left_every_test_case_out():
    from pathlib import Path
    source = Path("agents/agent2_coder.py").read_text(encoding="utf-8")
    stop = source.index("the plan left out all of its")
    assert stop < source.index("ordered_files = _sort_files_for_generation(plan.files_to_create)")
    assert "blocked.post_blocked_once(jira, story_id, input_fp, e.errors)" in source[stop:stop + 600]


def test_the_plans_skipped_form_is_read_per_key():
    from agents.agent2_coverage import skipped_by_plan
    notes = "Skipped: AB-2 -- needs x on shop, not in the app inventory\nskipped: ab-3 - y"
    assert skipped_by_plan(notes, "AB-2") and skipped_by_plan(notes, "AB-3")
    assert not skipped_by_plan(notes, "AB-20") and not skipped_by_plan(notes, "AB-4")
    assert not skipped_by_plan("AB-2 is covered by the outline", "AB-2")


def test_a_review_fix_is_audited_for_the_steps_it_added_or_changed(monkeypatch):
    """11 Nov 2026 (validation Run L): a review fix added 'the signup form
    is shown' and checked it with the login form's 'loaded' reader; every
    rule passed and it was pushed. The fix's new or changed steps are audited;
    a step left as it was is not blamed on the fix."""
    import agents.agent2_coder as a2
    from agents import agent2_review_fix as rf
    old = ('from pytest_bdd import then\n\n\n@then("the list shows items")\n'
           'def a(shop_page):\n    assert shop_page.item_names()\n')
    new = old + ('\n\n@then("the side panel is shown")\ndef b(shop_page):\n'
                 '    assert shop_page.is_loaded()\n')
    batch = [NS(file_path="tests/step_defs/test_x.py", content=new)]
    contents = {"tests/step_defs/test_x.py": old}
    err = lambda phrase: (f"Step fidelity error in 'tests/step_defs/test_x.py': the step "
                          f"`Then {phrase}` - x. Its code acts on or checks a different element")
    monkeypatch.setattr(step_fidelity, "audit", lambda *a, **k: [err("the list shows items"),
                                                                 err("the side panel is shown")])
    monkeypatch.setattr("core.inventory_planned.load_inventory", lambda ctx: {})
    out = rf._new_stand_ins(object(), batch, contents, None, a2)
    assert out == [err("the side panel is shown")]
    unchanged = [NS(file_path="tests/step_defs/test_x.py", content=old)]
    assert rf._new_stand_ins(object(), unchanged, contents, None, a2) == []


def test_a_fix_that_only_rewrites_a_page_method_audits_the_steps_calling_it(monkeypatch):
    """17 Nov 2026, live (E158): a /fix changed only a page object's heading
    reader - pointing it at another element's key - so no step file was in the
    fix and nothing was audited; it was pushed, and the browser run failed on
    it. The steps that call a changed method are audited too; a step calling
    only unchanged methods is not blamed on the fix."""
    import agents.agent2_coder as a2
    from agents import agent2_review_fix as rf
    page_old = ('class ShopPage:\n    def heading(self):\n        return self.get_text(self.sel("title"))\n'
                '\n    def items(self):\n        return self.get_all_texts(self.sel("item"))\n')
    page_new = page_old.replace('self.sel("title")', 'self.sel("results_title")')
    steps = ('from pytest_bdd import then\n\n\n@then("the heading names the section")\n'
             'def a(shop_page):\n    assert shop_page.heading()\n\n\n'
             '@then("the list shows items")\ndef b(shop_page):\n    assert shop_page.items()\n')
    contents = {"pages/shop_page.py": page_old, "tests/step_defs/test_shop.py": steps}
    batch = [NS(file_path="pages/shop_page.py", content=page_new)]
    seen = {}
    err = lambda phrase: (f"Step fidelity error in 'tests/step_defs/test_shop.py': the step "
                          f"`Then {phrase}` - x. Its code acts on or checks a different element")

    def audit(llm, files, *a, **k):
        seen["files"] = sorted(f.file_path for f in files)
        return [err("the heading names the section"), err("the list shows items")]
    monkeypatch.setattr(step_fidelity, "audit", audit)
    monkeypatch.setattr("core.inventory_planned.load_inventory", lambda ctx: {})
    out = rf._new_stand_ins(object(), batch, contents, None, a2)
    assert seen["files"] == ["pages/shop_page.py", "tests/step_defs/test_shop.py"]
    assert out == [err("the heading names the section")]
    # A rewrite of no method reached by a step audits nothing.
    seen.clear()
    same = [NS(file_path="pages/shop_page.py", content=page_old + "\n# a comment\n")]
    assert rf._new_stand_ins(object(), same, contents, None, a2) == [] and not seen


def test_the_review_fix_gate_refuses_a_new_stand_in():
    from pathlib import Path
    source = Path("agents/agent2_review_fix.py").read_text(encoding="utf-8")
    gate = source[source.index("a2._validate_generated_files(batch, story_key, test_cases)"):][:400]
    assert "_new_stand_ins(llm, batch, contents, ctx, a2)" in gate and "raise a2.GateFailure(" in gate
