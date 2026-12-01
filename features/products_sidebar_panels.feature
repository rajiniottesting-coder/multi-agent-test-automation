@products
Feature: Products page sidebar panels
  As a shopper
  I want the Products page to show Category and Brands panels
  So that I can browse products by category and brand

  Background:
    Given I am on the home page

  @smoke @products
  # JIRA: SCRUM-458 (hash: f6eb3834) owner: SCRUM-454
  Scenario: Products page sidebar shows Category and Brands panels
    When I go to the Products page
    Then the products listing should be shown
    And the sidebar should show a "Category" panel
    And the sidebar should show a "Brands" panel
