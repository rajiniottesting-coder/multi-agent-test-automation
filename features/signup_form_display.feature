@signup
Feature: New User Signup form display
  As a new visitor
  I want to see the New User Signup! form on the signup and login page
  So that I can start registering an account

  @smoke @signup
  # JIRA: SCRUM-519 (hash: 2121a62e) owner: SCRUM-517
  Scenario: New User Signup! form is displayed with Name, Email Address and Signup button on the login page
    Given I am not logged in
    And I am on the home page
    When I click the Signup / Login link in the navigation
    Then I should be on the signup and login page
    And I should see the heading "New User Signup!" on the signup form
    And the signup form should show a Name field
    And the signup form should show an Email Address field
    And the signup form should show a Signup button
