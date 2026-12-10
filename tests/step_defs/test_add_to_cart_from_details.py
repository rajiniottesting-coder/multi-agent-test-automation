"""Step definitions for features/add_to_cart_from_details.feature.

A signed-in shopper opens Blue Top from the products listing, adds it to the
cart from its details page, follows the modal's View Cart link and finds the
product in the cart.

The cart PERSISTS against the registered account across runs, so the cart
assertion is relative. It checks that the product this scenario added is
present, never an exact row count. It WAITS for that row rather than reading
the cart once, because the page shows the saved state a moment after the
navigation that reaches it.
"""
from typing import Callable

import pytest
from playwright.sync_api import Page
from pytest_bdd import given, when, then, parsers, scenarios

from config.paths import feature_path
from pages.cart_page import CartPage
from pages.login_page import LoginPage
from pages.nav_page import NavPage
from pages.product_detail_page import ProductDetailPage
from pages.products_page import ProductsPage

scenarios(str(feature_path("add_to_cart_from_details")))


# ─────────────────────────────────────────────────────────────
# Fixtures
# ─────────────────────────────────────────────────────────────

@pytest.fixture
def products_page(page: Page) -> ProductsPage:
    return ProductsPage(page)


@pytest.fixture
def product_detail_page(page: Page) -> ProductDetailPage:
    return ProductDetailPage(page)


@pytest.fixture
def cart_page(page: Page) -> CartPage:
    return CartPage(page)


# ─────────────────────────────────────────────────────────────
# Given
# ─────────────────────────────────────────────────────────────

@given("I am on the signup and login page")
def open_login_page(login_page: LoginPage, base_url: str) -> None:
    login_page.open_login_page(base_url)


# ─────────────────────────────────────────────────────────────
# When
# ─────────────────────────────────────────────────────────────

@when(parsers.re(r'I log in as a "(?P<role>[^"]*)" user$'))
def login_as_role(login_page: LoginPage, credentials: Callable[[str], tuple[str, str]], role: str) -> None:
    """Log in with real credentials resolved from the environment."""
    email, password = credentials(role)
    login_page.login_as(email, password)


@when("I open the products page")
def open_products_page(products_page: ProductsPage, base_url: str) -> None:
    products_page.open_products(base_url)


@when(parsers.parse('I open the details page for the product "{product_name}"'))
def open_details_for_product(products_page: ProductsPage, product_name: str) -> None:
    products_page.open_product_details(product_name)


@when("I add the product to the cart from its details page")
def add_product_to_cart(product_detail_page: ProductDetailPage) -> None:
    product_detail_page.add_to_cart()


@when("I view the cart from the confirmation")
def view_cart_from_confirmation(product_detail_page: ProductDetailPage) -> None:
    product_detail_page.view_cart()


# ─────────────────────────────────────────────────────────────
# Then
# ─────────────────────────────────────────────────────────────

@then("I should be logged in")
def assert_logged_in(nav_page: NavPage) -> None:
    """The Logout link is rendered only while authenticated, which is more
    reliable than the URL: this app serves the same path either way."""
    assert nav_page.wait_until_logged_in(), "No session after logging in"


@then("I should see my account name in the navigation")
def assert_account_name_shown(nav_page: NavPage) -> None:
    banner = nav_page.logged_in_name()
    assert "Logged in as" in banner, f"Expected a logged-in banner, got {banner!r}"


@then(parsers.parse('the product "{product_name}" should be listed on the products page'))
def assert_product_listed(products_page: ProductsPage, product_name: str) -> None:
    assert products_page.is_product_listed(product_name), (
        f"Expected {product_name!r} to be listed on the products page"
    )


@then(parsers.parse('the product details page should show the product name "{product_name}"'))
def assert_detail_product_name(product_detail_page: ProductDetailPage, product_name: str) -> None:
    shown = product_detail_page.product_name()
    assert product_name.casefold() in shown.casefold(), (
        f"Expected the details page to show {product_name!r}, got {shown!r}"
    )


@then("the added to cart confirmation should be shown")
def assert_added_confirmation(product_detail_page: ProductDetailPage) -> None:
    assert product_detail_page.has_added_confirmation(), (
        "Expected the 'Added!' cart confirmation modal after adding the product"
    )


@then("I should be on the cart page")
def assert_on_cart_page(cart_page: CartPage) -> None:
    assert cart_page.is_loaded(), "Expected to be on the cart page"


@then(parsers.parse('the cart should contain the product "{product_name}"'))
def assert_cart_contains(cart_page: CartPage, product_name: str) -> None:
    """Relative check: the cart persists per account, so only the product
    this scenario added is asserted, never an exact row count.

    WAITS for the row to appear rather than reading the cart once: the page
    renders the saved cart a moment after arrival, and wait_for_product
    re-checks until the timeout, raising with the product name if the row
    never shows.
    """
    cart_page.wait_for_product(product_name, present=True)
