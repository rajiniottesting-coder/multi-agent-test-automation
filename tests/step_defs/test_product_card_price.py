"""Step definitions for features/product_card_price.feature.

Every step the feature uses is declared here: pytest-bdd steps are
module-scoped, so a step defined in another module is invisible to this one.
Step definitions call ProductsPage methods only and never touch a selector.
"""
import re

from pytest_bdd import given, then, parsers, scenarios

from config.paths import feature_path
from pages.products_page import ProductsPage

scenarios(str(feature_path("product_card_price")))


# ─────────────────────────────────────────────────────────────
# Given
# ─────────────────────────────────────────────────────────────

@given("I am on the products page")
def open_products_page(products_page: ProductsPage, base_url: str) -> None:
    """Open the Products listing; the path comes from the inventory."""
    products_page.open_products(base_url)


# ─────────────────────────────────────────────────────────────
# Then
# ─────────────────────────────────────────────────────────────

@then("the product cards should be shown")
def assert_product_cards_shown(products_page: ProductsPage) -> None:
    """Waiting probe: at least one product card is rendered on the listing."""
    assert products_page.has_product_cards(), "Expected product cards on the Products page"


@then(parsers.parse('the "{product_name}" product card should show the price "{price}"'))
def assert_card_price(products_page: ProductsPage, product_name: str, price: str) -> None:
    """The card scoped to the named product carries the expected price.

    The card reader returns the WHOLE card's text (name, price, button labels
    run together), so this asserts containment, never equality. The price must
    not be followed by another digit, so 'Rs. 500' cannot be satisfied by
    'Rs. 5000'. Compared case-insensitively because CSS may transform case.
    """
    card_text = products_page.product_card_text(product_name)
    pattern = re.escape(price.casefold()) + r"(?!\d)"
    assert re.search(pattern, card_text.casefold()), (
        f"Expected the {product_name!r} card to show price {price!r}, "
        f"but the card reads {card_text!r}"
    )
