@testcases
Feature: Automation Exercise Test Cases page
  As a visitor
  I want to open the Test Cases page from the top menu
  So that I can read the documented test cases and their steps

  Background:
    Given I am on the home page

  @smoke @testcases
  # JIRA: SCRUM-312 (hash: da8233d1) owner: SCRUM-293 impacted-by: SCRUM-570
  Scenario: Open the Test Cases page from the top menu and verify its layout
    Then the top navigation menu link to the Test Cases page should read "Test Cases"
    When I click "Test Cases" in the top navigation menu
    Then the Test Cases page should be displayed headed "Test Case Catalogue"
    And the heading "Test Cases" should not be shown on the Test Cases page
    And each test case title should be rendered as a clickable link
    And the Feedback for Us section should display an email address link

  @smoke @testcases
  # JIRA: SCRUM-313 (hash: 4db2b59c) owner: SCRUM-293 impacted-by: SCRUM-570
  Scenario: Clicking a test case title shows its steps underneath on the Test Case Catalogue page
    When I click "Test Cases" in the top navigation menu
    Then the Test Cases page should be displayed headed "Test Case Catalogue"
    And the heading "Test Cases" should not be shown on the Test Cases page
    And each test case title should be rendered as a clickable link
    When I click the title of the first test case
    Then the steps of that test case should be shown
    And the page should remain the Test Cases page
