@contact
Feature: Contact Us heading
  As a shopper
  I want the Contact Us page to greet me with a clear heading
  So that I know I am in the right place to get in touch

  @smoke @contact
  # JIRA: SCRUM-521 (hash: 034e2ca3) owner: SCRUM-518
  Scenario: Contact Us page shows the "Get In Touch" heading above the contact form
    Given I am on the home page
    When I open Contact Us from the top navigation
    Then I should see the contact heading "Get In Touch"
    And the contact heading should be above the Name, Email, Subject and Message fields and the Submit button
