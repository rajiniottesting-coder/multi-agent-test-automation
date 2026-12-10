@products
Feature: Products page category panel
  As a shopper
  I want to see the product categories on the Products page
  So that I can browse products by category

  @smoke @products
  # JIRA: SCRUM-561 (hash: 313a9a40) owner: SCRUM-560
  Scenario: Category panel is shown on the Products page with heading and all three categories
    Given I am on the home page
    When I open the products page from the top navigation
    Then I should be on the products page
    And I should see the "Category" heading in the category panel
    And the category panel should offer the "Women" category
    And the category panel should offer the "Men" category
    And the category panel should offer the "Kids" category
