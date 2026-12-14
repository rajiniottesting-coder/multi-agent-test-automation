"""Step definitions for features/api_testing_navigation.feature.

Rules this file follows:

- Declares EVERY step its feature uses. Steps are module-scoped, so a step
  defined in another step-def module is not visible here.
- Calls page-object methods only. No selector, inventory key or raw Page
  query appears in this file.
- Asserts PRESENCE with waiting probes (is_*/has_* on ApiListPage wait),
  never by negating anything.
- Compares displayed text case-insensitively, because CSS may transform it.
"""
import pytest
from playwright.sync_api import Page
from pytest_bdd import given, when, then, parsers, scenarios

from config.paths import feature_path
from pages.api_list_page import ApiListPage
from pages.home_page import HomePage
from pages.nav_page import NavPage

scenarios(str(feature_path("api_testing_navigation")))


# ─────────────────────────────────────────────────────────────
# Fixtures
# ─────────────────────────────────────────────────────────────

@pytest.fixture
def home_page(page: Page) -> HomePage:
    """Home page object for this module."""
    return HomePage(page)


@pytest.fixture
def api_list_page(page: Page) -> ApiListPage:
    """APIs List page object for this module."""
    return ApiListPage(page)


# ─────────────────────────────────────────────────────────────
# Given
# ─────────────────────────────────────────────────────────────

@given("I am on the home page")
def open_home_page(home_page: HomePage, base_url: str) -> None:
    """Open the home page; no login is required for this flow."""
    home_page.open_home_page(base_url)


# ─────────────────────────────────────────────────────────────
# When
# ─────────────────────────────────────────────────────────────

@when("I click API Testing in the top navigation")
def click_api_testing(nav_page: NavPage) -> None:
    """Click the API Testing link in the header navigation."""
    nav_page.go_to_api_testing()


# ─────────────────────────────────────────────────────────────
# Then
# ─────────────────────────────────────────────────────────────

@then("I should be on the APIs List page")
def assert_on_api_list_page(api_list_page: ApiListPage) -> None:
    """Waiting probe: the browser landed on the APIs List page."""
    assert api_list_page.is_on_api_list_page(), "Expected to be on the APIs List page"


@then(parsers.parse('I should see the APIs List heading "{expected_heading}"'))
def assert_api_list_heading(api_list_page: ApiListPage, expected_heading: str) -> None:
    """The heading shows the expected text (case-insensitive: CSS may transform it)."""
    shown = api_list_page.heading_text()
    assert expected_heading.casefold() in shown.casefold(), (
        f"Expected heading {expected_heading!r}, got {shown!r}"
    )


@then("I should see the API 1 link in the list")
def assert_api_1_link(api_list_page: ApiListPage) -> None:
    """Waiting probe: the API 1 link is rendered in the list."""
    assert api_list_page.has_api_1_link(), "Expected the API 1 link in the APIs list"


@then("I should see the API 14 link in the list")
def assert_api_14_link(api_list_page: ApiListPage) -> None:
    """Waiting probe: the API 14 link is rendered in the list."""
    assert api_list_page.has_api_14_link(), "Expected the API 14 link in the APIs list"
