"""Step definitions for features/manage_todos.feature.

REFERENCE FILE for the TodoMVC project - Agent 2 copies this style. Rules it
demonstrates:

- Declare EVERY step your feature uses in this file. Steps are module-scoped,
  so a step defined in another step-def module is not visible here.
- Call page-object methods only. Never put a selector in a step definition.
- Keep each decorator pattern on ONE line.
- Use parsers.re with [^"]* where a quoted value could be empty.
- Assert with the waiting readers (wait_for_todo, wait_for_remaining_count):
  the list re-renders after every action, and the moment worth checking is
  right after it.
"""
from pytest_bdd import given, when, then, parsers, scenarios

from config.paths import feature_path

scenarios(str(feature_path("manage_todos")))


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


@when(parsers.re(r'I delete the todo "(?P<text>[^"]*)"$'))
def delete_todo(todo_page, text):
    todo_page.delete_todo(text)


@when("I show the completed todos")
def show_completed_todos(todo_page):
    todo_page.show_completed_todos()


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
