"""Step definitions for features/products_category_panel.feature.

Every step the feature uses is declared here, because pytest-bdd steps are
module-scoped. The UI is reached only through page-object methods: HomePage
and NavPage for getting to the listing, ProductsPage for the panel checks.

The panel checks call ProductsPage.category_heading_text() and
ProductsPage.offers_category(name). The ProductsPage signatures listed for
this batch do not include them. They must be added to pages/products_page.py,
built on the inventory keys category_heading, women_link, men_link and
kids_link. Otherwise these steps raise AttributeError at run time.
"""
from pytest_bdd import given, when, then, parsers, scenarios

from config.paths import feature_path
from pages.home_page import HomePage
from pages.nav_page import NavPage
from pages.products_page import ProductsPage

scenarios(str(feature_path("products_category_panel")))


# ─────────────────────────────────────────────────────────────
# Given
# ─────────────────────────────────────────────────────────────

@given("I am on the home page")
def open_home(home_page: HomePage, base_url: str) -> None:
    home_page.open_home_page(base_url)


# ─────────────────────────────────────────────────────────────
# When
# ─────────────────────────────────────────────────────────────

@when("I open the products page from the top navigation")
def open_products_from_nav(nav_page: NavPage) -> None:
    nav_page.go_to_products()


# ─────────────────────────────────────────────────────────────
# Then
# ─────────────────────────────────────────────────────────────

@then("I should be on the products page")
def assert_on_products_page(products_page: ProductsPage) -> None:
    assert products_page.is_loaded(), "Expected the Products page to be loaded"


@then(parsers.parse('I should see the "{heading}" heading in the category panel'))
def assert_category_heading(products_page: ProductsPage, heading: str) -> None:
    shown = products_page.category_heading_text()
    assert heading.casefold() in shown.casefold(), (
        f"Expected category panel heading {heading!r}, got {shown!r}"
    )


@then(parsers.parse('the category panel should offer the "{category}" category'))
def assert_category_offered(products_page: ProductsPage, category: str) -> None:
    assert products_page.offers_category(category), (
        f"Expected the category panel to offer {category!r}"
    )
