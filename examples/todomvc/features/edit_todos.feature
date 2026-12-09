# Feature file for editing todos in the TodoMVC list.
#
# Style mirrors features/manage_todos.feature:
#   - one Scenario per test case (four here, SCRUM-476..479)
#   - every scenario adds the todos it needs; the list starts EMPTY, so exact
#     counts and absences are safe to assert
#   - a todo is named by its text, never by its position
#   - tags are lowercase single words
@todos
Feature: Edit to-do items
  As a busy person
  I want to edit, cancel, trim and clear todos by editing them
  So that the list shows exactly the text I intend

  Background:
    Given the to-do list is open

  @smoke @todos
  # JIRA: SCRUM-476 (hash: bccedd3e) owner: SCRUM-475
  Scenario: Double-clicking a todo and pressing Enter saves the new text
    When I add the todo "Buy mlk"
    And I edit the todo "Buy mlk" to "Buy milk" and press Enter
    Then the todo "Buy milk" is listed
    And the todo "Buy mlk" is not listed
    And the counter reads "1 item left"

  @todos
  # JIRA: SCRUM-477 (hash: 9474469b) owner: SCRUM-475
  Scenario: Pressing Escape during an edit leaves the todo text unchanged
    When I add the todo "Walk the dog"
    And I edit the todo "Walk the dog" to "Walk the cat" and press Escape
    Then the todo "Walk the dog" is listed
    And the todo "Walk the cat" is not listed
    And the counter reads "1 item left"

  @edge @todos
  # JIRA: SCRUM-479 (hash: f4d5f9b0) owner: SCRUM-475
  Scenario: Leading and trailing whitespace is trimmed when an edit is saved
    When I add the todo "Buy milk"
    And I edit the todo "Buy milk" to "  Call mom  " and press Enter
    Then the todo "Call mom" is listed
    And the todo "Buy milk" is not listed
    And the counter reads "1 item left"

  @edge @todos
  # JIRA: SCRUM-478 (hash: 156d7191) owner: SCRUM-475
  Scenario: Saving an edit as empty or whitespace-only text deletes the todo
    When I add the todo "Buy milk"
    And I add the todo "Walk the dog"
    And I edit the todo "Buy milk" to "" and press Enter
    Then the todo "Buy milk" is not listed
    And the todo "Walk the dog" is listed
    And the counter reads "1 item left"
    When I edit the todo "Walk the dog" to "   " and press Enter
    Then the todo "Walk the dog" is not listed
    And the to-do list is empty
