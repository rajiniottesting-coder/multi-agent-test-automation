@products
Feature: Product card prices on the Products page
  As a shopper
  I want each product card on the Products page to show its price
  So that I can compare prices without opening every product

  @smoke @products
  # JIRA: SCRUM-547 (hash: 49ddd099) owner: SCRUM-534
  Scenario: Product cards on the Products page display the correct price for known products
    Given I am on the products page
    Then the product cards should be shown
    And the "Blue Top" product card should show the price "Rs. 500"
    And the "Men Tshirt" product card should show the price "Rs. 400"
