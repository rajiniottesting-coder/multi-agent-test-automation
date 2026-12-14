@api
Feature: API Testing navigation
  As a visitor
  I want to open the APIs List page from the top navigation
  So that I can browse the practice APIs

  @smoke @api
  # JIRA: SCRUM-564 (hash: ea554795) owner: SCRUM-563
  Scenario: Open APIs List page from top navigation and verify heading and links
    Given I am on the home page
    When I click API Testing in the top navigation
    Then I should be on the APIs List page
    And I should see the APIs List heading "APIs List for practice"
    And I should see the API 1 link in the list
    And I should see the API 14 link in the list
