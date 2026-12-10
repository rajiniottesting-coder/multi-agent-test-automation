@contact
Feature: Contact Us form layout
  As a visitor
  I want the Contact Us page to present a clear heading and form
  So that I know where and how to get in touch

  @smoke @contact
  # JIRA: SCRUM-541 (hash: 4814a844) owner: SCRUM-531
  Scenario: Contact Us page shows the Get In Touch heading above the Name, Email, Subject and Message fields
    Given I am on the home page
    When I open Contact Us from the top navigation
    Then I should be on the Contact Us page
    And I should see the heading "Get In Touch"
    And the contact form should be shown
    And the contact form should show the Name field
    And the contact form should show the Email field
    And the contact form should show the Subject field
    And the contact form should show the Message field
