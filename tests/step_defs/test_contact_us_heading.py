"""Step definitions for features/contact_us_heading.feature.

Every step the feature uses is declared here. pytest-bdd steps are
module-scoped, so a step defined in another module would not be visible.
The UI is reached only through page-object methods. Page-object fixtures
(home_page, nav_page, contact_us_page) come from tests/step_defs/conftest.py.
"""
from pytest_bdd import given, when, then, parsers, scenarios

from config.paths import feature_path
from pages.contact_us_page import ContactUsPage
from pages.home_page import HomePage
from pages.nav_page import NavPage

scenarios(str(feature_path("contact_us_heading")))


# ─────────────────────────────────────────────────────────────
# Given
# ─────────────────────────────────────────────────────────────

@given("I am on the home page")
def open_home_page(home_page: HomePage, base_url: str) -> None:
    """Start from the home page, as the test case's precondition states."""
    home_page.open_home_page(base_url)


# ─────────────────────────────────────────────────────────────
# When
# ─────────────────────────────────────────────────────────────

@when("I open Contact Us from the top navigation")
def open_contact_us_from_nav(nav_page: NavPage) -> None:
    """Click the Contact us link in the header navigation."""
    nav_page.go_to_contact_us()


# ─────────────────────────────────────────────────────────────
# Then
# ─────────────────────────────────────────────────────────────

@then(parsers.parse('I should see the contact heading "{expected_heading}"'))
def assert_contact_heading(contact_us_page: ContactUsPage, expected_heading: str) -> None:
    """The heading text is read with a waiting reader. CSS may change its
    letter case, so the comparison ignores case."""
    shown = contact_us_page.get_contact_heading_text()
    assert expected_heading.casefold() in shown.casefold(), (
        f"Expected the contact heading {expected_heading!r}, got {shown!r}"
    )


@then("the contact heading should be above the Name, Email, Subject and Message fields and the Submit button")
def assert_heading_above_form(contact_us_page: ContactUsPage) -> None:
    """The heading must sit above every contact form field and the Submit button."""
    assert contact_us_page.is_contact_heading_above_form(), (
        "Expected the 'Get In Touch' heading to be above the Name, Email, "
        "Subject and Message fields and the Submit button"
    )
