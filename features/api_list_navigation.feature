@api
Feature: API list navigation
  As a visitor
  I want to reach the APIs List page from the top navigation
  So that I can browse the practice APIs

  @smoke @api
  # JIRA: SCRUM-567 (hash: ae631bcc) owner: SCRUM-566
  Scenario: Open APIs List page via top navigation and verify heading
    Given I am on the home page
    When I click "API Testing" in the top navigation
    Then I should be on the APIs List page URL
    And I should see the heading "APIs List for practise (window)"
