@home
Feature: Home page promotional video
  As a visitor
  I want to watch the promotional video on the home page
  So that I learn about the shop

  @home
  # JIRA: SCRUM-461 (hash: 3a93814c) owner: SCRUM-455
  Scenario: Visitor sees the promotional video player on the home page
    Given I open the home page for the promotional video
    Then the promotional video player is showing
