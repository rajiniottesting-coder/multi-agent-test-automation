"""Step definitions for features/products_sidebar_panels.feature.

Binds the products-sidebar-panels scenario to page-object calls. Every step the
feature uses is declared here, since pytest-bdd steps are module-scoped. No
selectors live in this file — the UI is reached only through page-object methods.
"""
from pytest_bdd import given, when, then, parsers, scenarios

from config.paths import feature_path

scenarios(str(feature_path("products_sidebar_panels")))


# ─────────────────────────────────────────────────────────────
# Given
# ─────────────────────────────────────────────────────────────

@given("I am on the home page")
def open_home_page(home_page, base_url):
    home_page.open_home_page(base_url)


# ─────────────────────────────────────────────────────────────
# When
# ─────────────────────────────────────────────────────────────

@when("I go to the Products page")
def go_to_products(nav_page):
    nav_page.go_to_products()


# ─────────────────────────────────────────────────────────────
# Then
# ─────────────────────────────────────────────────────────────

@then("the products listing should be shown")
def assert_products_listing_shown(products_page):
    assert products_page.is_full_listing_shown(), "Products listing is not shown"


@then(parsers.parse('the sidebar should show a "{panel}" panel'))
def assert_sidebar_panel_shown(products_page, panel):
    if panel == "Category":
        assert products_page.has_category_panel(), "Category sidebar panel is not shown"
    elif panel == "Brands":
        assert products_page.has_brands_panel(), "Brands sidebar panel is not shown"
    else:
        raise AssertionError(f"Unknown sidebar panel {panel!r}")
