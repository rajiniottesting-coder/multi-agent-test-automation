@api
Feature: APIs List navigation
  As a visitor
  I want to reach the APIs List page from the top navigation
  So that I can browse the practice APIs

  @smoke @api
  # JIRA: SCRUM-567 (hash: ae631bcc) owner: SCRUM-566
  Scenario: Open the APIs List page via the top navigation and verify the heading
    Given I am on the home page
    When I click the API Testing link in the top navigation
    Then I should be on the APIs List page
    And I should see the heading "APIs List for practice"
