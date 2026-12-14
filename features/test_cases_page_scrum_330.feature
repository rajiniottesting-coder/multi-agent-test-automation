@test-cases
Feature: Test Cases page navigation
  As a visitor
  I want to open the Test Cases page from the home page
  So that I can read the documented test cases

  Background:
    Given I am on the home page

  @smoke @test-cases
  # JIRA: SCRUM-331 (hash: 8e8ed20f) owner: SCRUM-330 impacted-by: SCRUM-570
  Scenario: Open the Test Cases page from the home page button
    When I click the Test Cases button on the home page
    Then I should be on the Test Cases page
    And the page should be headed "Test Case Catalogue"
    And the page heading "Test Cases" should not be shown
    And a list of test case titles should be displayed
    And the "Feedback for Us" section should be shown
    And the feedback email link should be shown
