"""Step definitions for features/api_list_navigation.feature.

Every step the feature uses is declared here, because pytest-bdd steps are
module-scoped. Steps call page-object methods only; no selector appears in
this file.
"""
import pytest
from playwright.sync_api import Page
from pytest_bdd import given, when, then, parsers, scenarios

from config.paths import feature_path
from pages.api_list_page import ApiListPage
from pages.home_page import HomePage
from pages.nav_page import NavPage

scenarios(str(feature_path("api_list_navigation")))


# ─────────────────────────────────────────────────────────────
# Fixtures
# ─────────────────────────────────────────────────────────────

@pytest.fixture
def home_page(page: Page) -> HomePage:
    """The home page object, bound to the current browser page."""
    return HomePage(page)


@pytest.fixture
def api_list_page(page: Page) -> ApiListPage:
    """The APIs List page object, bound to the current browser page."""
    return ApiListPage(page)


# ─────────────────────────────────────────────────────────────
# Given
# ─────────────────────────────────────────────────────────────

@given("I am on the home page")
def open_home_page(home_page: HomePage, base_url: str) -> None:
    """Navigate to the home page and confirm it rendered."""
    home_page.open_home_page(base_url)
    assert home_page.is_loaded(), "Home page did not load"


# ─────────────────────────────────────────────────────────────
# When
# ─────────────────────────────────────────────────────────────

@when('I click "API Testing" in the top navigation')
def click_api_testing(nav_page: NavPage) -> None:
    """Click the API Testing link in the header navigation."""
    nav_page.go_to_api_testing()


# ─────────────────────────────────────────────────────────────
# Then
# ─────────────────────────────────────────────────────────────

@then("I should be on the APIs List page URL")
def assert_on_api_list_url(api_list_page: ApiListPage) -> None:
    """The browser address is the APIs List page path (/api_list)."""
    assert api_list_page.is_on_api_list_page(), "Expected the browser to be on the /api_list page"


@then(parsers.parse('I should see the heading "{expected_heading}"'))
def assert_heading(api_list_page: ApiListPage, expected_heading: str) -> None:
    """The APIs List page shows the expected heading (case-insensitive)."""
    actual = api_list_page.heading_text()
    assert expected_heading.casefold() in actual.casefold(), (
        f"Expected heading {expected_heading!r}, got {actual!r}"
    )
