"""Step definitions for features/filter_todos.feature.

Binds the filter scenarios to TodoPage methods. Every step the feature uses is
declared here because pytest-bdd steps are module-scoped. Reused Then
sentences assert exactly what their committed definitions assert (same page
calls, nothing added).
"""
from pytest_bdd import given, when, then, parsers, scenarios

from config.paths import feature_path

scenarios(str(feature_path("filter_todos")))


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


@when("I show the active todos")
def show_active_todos(todo_page):
    todo_page.show_active_todos()


@when("I show all todos")
def show_all_todos(todo_page):
    todo_page.show_all_todos()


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


@then("no todos are listed")
def no_todos_listed(todo_page):
    todo_page.wait_for_no_todos_listed()
