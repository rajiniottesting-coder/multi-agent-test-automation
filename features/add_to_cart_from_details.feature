@cart
Feature: Add a product to the cart from its details page
  As a signed-in shopper
  I want to add a product to my cart from its details page
  So that I can buy it later

  @smoke @cart
  # JIRA: SCRUM-557 (hash: 5b10d8d1) owner: SCRUM-539
  Scenario: Signed-in shopper adds Blue Top from its details page and sees it in the cart
    Given I am on the signup and login page
    When I log in as a "registered" user
    Then I should be logged in
    And I should see my account name in the navigation
    When I open the products page
    Then the product "Blue Top" should be listed on the products page
    When I open the details page for the product "Blue Top"
    Then the product details page should show the product name "Blue Top"
    When I add the product to the cart from its details page
    Then the added to cart confirmation should be shown
    When I view the cart from the confirmation
    Then I should be on the cart page
    And the cart should contain the product "Blue Top"
