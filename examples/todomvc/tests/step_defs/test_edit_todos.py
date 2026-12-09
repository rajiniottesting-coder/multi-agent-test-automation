"""Step definitions for features/edit_todos.feature.

Binds the edit-todos steps to TodoPage methods. Follows the project reference
(test_manage_todos.py):

- Declare EVERY step the feature uses here; steps are module-scoped.
- Call page-object methods only; never put a selector in a step definition.
- Keep each decorator pattern on ONE line.
- Use parsers.re with [^"]* wherever a quoted value could be empty.
- Assert with the waiting readers (wait_for_todo, wait_for_remaining_count,
  is_empty): the list re-renders after every action, and the moment worth
  checking is right after it.
"""
from pytest_bdd import given, when, then, parsers, scenarios

from config.paths import feature_path

scenarios(str(feature_path("edit_todos")))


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


@when(parsers.re(r'I edit the todo "(?P<text>[^"]*)" to "(?P<new_text>[^"]*)" and press Enter$'))
def edit_todo_and_save(todo_page, text, new_text):
    todo_page.edit_todo_and_save(text, new_text)


@when(parsers.re(r'I edit the todo "(?P<text>[^"]*)" to "(?P<new_text>[^"]*)" and press Escape$'))
def edit_todo_and_cancel(todo_page, text, new_text):
    todo_page.edit_todo_and_cancel(text, new_text)


# ─────────────────────────────────────────────────────────────
# Then
# ─────────────────────────────────────────────────────────────

@then(parsers.re(r'the todo "(?P<text>[^"]*)" is listed$'))
def todo_is_listed(todo_page, text):
    todo_page.wait_for_todo(text, present=True)


@then(parsers.re(r'the todo "(?P<text>[^"]*)" is not listed$'))
def todo_is_not_listed(todo_page, text):
    todo_page.wait_for_todo(text, present=False)


@then(parsers.re(r'the counter reads "(?P<counter_text>[^"]*)"$'))
def counter_reads(todo_page, counter_text):
    todo_page.wait_for_remaining_count(counter_text)


@then("the to-do list is empty")
def todo_list_is_empty(todo_page):
    assert todo_page.is_empty(), "The to-do list is not empty"
