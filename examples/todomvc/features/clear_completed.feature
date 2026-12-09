@todos
Feature: Clear completed todos
  As a busy person
  I want to clear completed todos in one action
  So that only the todos I still need to do remain

  Background:
    Given the to-do list is open

  @smoke @todos
  # JIRA: SCRUM-482 (hash: 0bf2cce9) owner: SCRUM-472
  Scenario: Clear completed removes all done todos and keeps active ones
    When I add the todo "Buy milk"
    And I add the todo "Walk dog"
    And I add the todo "Pay bills"
    Then the counter reads "3 items left"
    When I complete the todo "Buy milk"
    And I complete the todo "Pay bills"
    Then the counter reads "1 item left"
    And the clear completed button is shown
    When I clear the completed todos
    Then the todo "Buy milk" is not listed
    And the todo "Pay bills" is not listed
    And the todo "Walk dog" is listed
    And the counter reads "1 item left"

  @negative @todos
  # JIRA: SCRUM-483 (hash: 1256b573) owner: SCRUM-472
  Scenario: Clear completed button only appears while a todo is done
    When I add the todo "Read book"
    Then the counter reads "1 item left"
    And the clear completed button is not shown
    When I complete the todo "Read book"
    Then the counter reads "0 items left"
    And the clear completed button is shown
    When I reactivate the todo "Read book"
    Then the counter reads "1 item left"
    And the clear completed button is not shown

  @todos
  # JIRA: SCRUM-484 (hash: f902f1d3) owner: SCRUM-472
  Scenario: Clearing completed when every todo is done empties the list and hides the footer
    When I add the todo "Task A"
    And I add the todo "Task B"
    Then the counter reads "2 items left"
    When I complete the todo "Task A"
    And I complete the todo "Task B"
    Then the counter reads "0 items left"
    And the clear completed button is shown
    When I clear the completed todos
    Then the todo "Task A" is not listed
    And the todo "Task B" is not listed
    And the to-do list is empty
