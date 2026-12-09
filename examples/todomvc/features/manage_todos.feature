# GOLD STANDARD reference feature for the TodoMVC project. Agent 2 copies
# this style.
#
# Conventions it demonstrates:
#   - one Scenario per behaviour
#   - every scenario adds the todos it needs: the list starts EMPTY in each
#     test, so exact counts are safe to assert
#   - a todo is named by its text, never by its position
#   - tags are lowercase single words, so `pytest -m smoke` works
@todos
Feature: Manage the to-do list
  As a busy person
  I want to add, complete and delete todos
  So that the list shows exactly what is left to do

  Background:
    Given the to-do list is open

  @smoke @todos
  Scenario: Added todos are listed and counted
    When I add the todo "Buy milk"
    And I add the todo "Walk the dog"
    Then the todo "Buy milk" is listed
    And the todo "Walk the dog" is listed
    And the counter reads "2 items left"

  @todos
  Scenario: A completed todo leaves the count and shows under Completed
    When I add the todo "Buy milk"
    And I add the todo "Walk the dog"
    And I complete the todo "Buy milk"
    Then the counter reads "1 item left"
    When I show the completed todos
    Then the todo "Buy milk" is listed
    And the todo "Walk the dog" is not listed

  @todos
  Scenario: A deleted todo is gone from the list
    When I add the todo "Buy milk"
    And I add the todo "Walk the dog"
    And I delete the todo "Buy milk"
    Then the todo "Buy milk" is not listed
    And the counter reads "1 item left"
