"""Step definitions for features/clear_completed.feature.

Steps are module-scoped in pytest-bdd, so every step the three scenarios use is
declared here even when an identical sentence lives in another module. The Then
steps shared with test_manage_todos.py assert EXACTLY what those committed
definitions assert - the same page calls, nothing added.

Rules followed:
- Call page-object methods only; no selectors in step definitions.
- One decorator pattern per line; parsers.re with [^"]* for quoted values.
- Assert with the waiting readers; the list re-renders after every action.
"""
from pytest_bdd import given, when, then, parsers, scenarios

from config.paths import feature_path

scenarios(str(feature_path("clear_completed")))


# ─────────────────────────────────────────────────────────────
# Given
# ─────────────────────────────────────────────────────────────

@given("the to-do list is open")
def open_todo_list(todo_page, base_url):
    todo_page.open_todo_list(base_url)


# ─────────────────────────────────────────────────────────────
# When
# ─────────────────────────────────────────────────────────────

@when(parsers.re(r'I add the todo "(?P<text>[^"]*)"$'))
def add_todo(todo_page, text):
    todo_page.add_todo(text)


@when(parsers.re(r'I complete the todo "(?P<text>[^"]*)"$'))
def complete_todo(todo_page, text):
    todo_page.complete_todo(text)


@when(parsers.re(r'I reactivate the todo "(?P<text>[^"]*)"$'))
def reactivate_todo(todo_page, text):
    todo_page.reactivate_todo(text)


@when("I clear the completed todos")
def clear_completed_todos(todo_page):
    todo_page.clear_completed_todos()


# ─────────────────────────────────────────────────────────────
# Then
# ─────────────────────────────────────────────────────────────

@then(parsers.re(r'the counter reads "(?P<counter_text>[^"]*)"$'))
def counter_reads(todo_page, counter_text):
    todo_page.wait_for_remaining_count(counter_text)


@then(parsers.re(r'the todo "(?P<text>[^"]*)" is listed$'))
def todo_is_listed(todo_page, text):
    todo_page.wait_for_todo(text, present=True)


@then(parsers.re(r'the todo "(?P<text>[^"]*)" is not listed$'))
def todo_is_not_listed(todo_page, text):
    todo_page.wait_for_todo(text, present=False)


@then("the clear completed button is shown")
def clear_completed_button_shown(todo_page):
    assert todo_page.is_clear_completed_shown(), "Clear completed button is not shown"


@then("the clear completed button is not shown")
def clear_completed_button_not_shown(todo_page):
    assert todo_page.is_clear_completed_absent(), "Clear completed button is still shown"


@then("the to-do list is empty")
def todo_list_is_empty(todo_page):
    assert todo_page.is_empty(), "The to-do list is not empty"
