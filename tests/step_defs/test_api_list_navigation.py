"""Step definitions for features/api_list_navigation.feature.

Declares every step the feature uses; steps are module-scoped, so nothing is
inherited from sibling step-def modules. Page-object fixtures (home_page,
nav_page, api_list_page) come from tests/step_defs/conftest.py.

All UI interaction goes through page-object methods - no selectors here.
"""
from pytest_bdd import given, when, then, parsers, scenarios

from config.paths import feature_path
from pages.api_list_page import ApiListPage
from pages.home_page import HomePage
from pages.nav_page import NavPage

scenarios(str(feature_path("api_list_navigation")))


# ─────────────────────────────────────────────────────────────
# Given
# ─────────────────────────────────────────────────────────────

@given("I am on the home page")
def open_home_page(home_page: HomePage, base_url: str) -> None:
    """Navigate to the home page; the path comes from the inventory."""
    home_page.open_home_page(base_url)


# ─────────────────────────────────────────────────────────────
# When
# ─────────────────────────────────────────────────────────────

@when("I click the API Testing link in the top navigation")
def click_api_testing_link(nav_page: NavPage) -> None:
    """Click the header 'API Testing' link."""
    nav_page.go_to_api_testing()


# ─────────────────────────────────────────────────────────────
# Then
# ─────────────────────────────────────────────────────────────

@then("I should be on the APIs List page")
def assert_on_api_list_page(api_list_page: ApiListPage) -> None:
    """The browser has landed on /api_list. Waits for the page."""
    assert api_list_page.is_on_api_list_page(), (
        "Expected to be on the APIs List page (/api_list) after clicking API Testing"
    )


@then(parsers.parse('I should see the heading "{expected_heading}"'))
def assert_heading_shown(api_list_page: ApiListPage, expected_heading: str) -> None:
    """The page heading carries the expected text (case-insensitive: CSS may transform it)."""
    shown = api_list_page.heading_text()
    assert expected_heading.casefold() in shown.casefold(), (
        f"Expected heading {expected_heading!r}, got {shown!r}"
    )
