# Feature covering the Active/All filter behaviour and counter accuracy.
#
# Conventions copied from features/manage_todos.feature:
#   - one Scenario per test case (SCRUM-480, SCRUM-481)
#   - every scenario adds the todos it needs; the list starts EMPTY in each
#     test, so exact counts and absences are safe to assert
#   - a todo is named by its text, never by its position
#   - tags are lowercase single words, so `pytest -m smoke` works
@todos
Feature: Filter the to-do list
  As a busy person
  I want to switch between the Active and All filters
  So that I see the right todos and an accurate remaining count

  Background:
    Given the to-do list is open

  @smoke @todos
  # JIRA: SCRUM-480 (hash: 73592ec3) owner: SCRUM-473
  Scenario: Active filter hides completed todos while All filter shows everything
    When I add the todo "Buy groceries"
    And I add the todo "Walk the dog"
    And I add the todo "Pay bills"
    Then the counter reads "3 items left"
    When I complete the todo "Buy groceries"
    Then the counter reads "2 items left"
    When I show the active todos
    Then the todo "Walk the dog" is listed
    And the todo "Pay bills" is listed
    And the todo "Buy groceries" is not listed
    And the counter reads "2 items left"
    When I show all todos
    Then the todo "Buy groceries" is listed
    And the todo "Walk the dog" is listed
    And the todo "Pay bills" is listed
    And the counter reads "2 items left"

  @todos
  # JIRA: SCRUM-481 (hash: 64fa4cd7) owner: SCRUM-473
  Scenario: Active filter is empty and counter reads zero when every todo is completed
    When I add the todo "Buy groceries"
    And I add the todo "Walk the dog"
    Then the counter reads "2 items left"
    When I complete the todo "Buy groceries"
    And I complete the todo "Walk the dog"
    Then the counter reads "0 items left"
    When I show the active todos
    Then no todos are listed
    And the counter reads "0 items left"
    When I show all todos
    Then the todo "Buy groceries" is listed
    And the todo "Walk the dog" is listed
    And the counter reads "0 items left"
