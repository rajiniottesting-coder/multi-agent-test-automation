@products
Feature: Brand products listing
  As a shopper
  I want brand product pages to reflect the real catalogue
  So that a genuine brand lists products and an unknown brand lists none

  # NOTE: The inventory for the `products` page has NO Brands-panel brand-link
  # element (only `brands_heading`) and NO "Brand - <name> Products" heading
  # element, so clicking the named "Polo" brand link and asserting the exact
  # heading cannot be automated against the current inventory. These scenarios
  # are written around what IS exposed: `product_cards` can be counted, so the
  # catalogue-reflects-real-brand-data contrast (Polo lists at least one
  # product; a nonexistent brand lists none) is verified by card presence and
  # absence on the brand_products listing. Needed-but-missing elements:
  # products needs a Polo brand link key in the Brands panel and a
  # "brand products" heading key (e.g. brand_heading reading
  # "Brand - Polo Products").

  @smoke @products
  Scenario: The Polo brand products page lists at least one product
    Given I am on the Polo brand products page
    Then at least one product should be listed

  @negative @products
  # JIRA: SCRUM-496 (hash: d134ee7c) owner: SCRUM-491
  Scenario: A nonexistent brand products page lists no products
    Given I am on the "NonexistentBrand999" brand products page
    Then no products should be listed
