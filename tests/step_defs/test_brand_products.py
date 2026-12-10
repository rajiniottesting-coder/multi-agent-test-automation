"""Step definitions for features/brand_products.feature.

Binds the brand_products scenarios to ProductsPage methods. Every step the
feature uses is declared here — steps are module-scoped, so a definition in
another module is not visible to this one.

Presence is asserted with a waiting reader (has_product_cards); absence with a
non-waiting probe (has_no_product_cards), so the empty-brand check does not time
out instead of returning its answer.
"""
from pytest_bdd import given, then, parsers, scenarios

from config.paths import feature_path

scenarios(str(feature_path("brand_products")))


# ─────────────────────────────────────────────────────────────
# Given
# ─────────────────────────────────────────────────────────────

@given("I am on the Polo brand products page")
def open_polo_brand_products(products_page, base_url):
    products_page.open_brand_products(base_url, "Polo")


@given(parsers.re(r'I am on the "(?P<brand>[^"]*)" brand products page'))
def open_named_brand_products(products_page, base_url, brand):
    products_page.open_brand_products(base_url, brand)


# ─────────────────────────────────────────────────────────────
# Then
# ─────────────────────────────────────────────────────────────

@then("at least one product should be listed")
def assert_products_listed(products_page):
    assert products_page.has_product_cards(), "Expected at least one product card"


@then("no products should be listed")
def assert_no_products_listed(products_page):
    assert products_page.has_no_product_cards(), "Expected no product cards"
