"""Step definitions for features/contact_us_form_layout.feature.

Every UI interaction goes through page-object methods; no selectors here.
Page-object fixtures (home_page, nav_page, contact_us_page) come from
tests/step_defs/conftest.py.
"""
from pytest_bdd import given, when, then, parsers, scenarios

from config.paths import feature_path
from pages.contact_us_page import ContactUsPage
from pages.home_page import HomePage
from pages.nav_page import NavPage

scenarios(str(feature_path("contact_us_form_layout")))


# ─────────────────────────────────────────────────────────────
# Given
# ─────────────────────────────────────────────────────────────

@given("I am on the home page")
def open_home(home_page: HomePage, base_url: str) -> None:
    """Start from the home page, signed out."""
    home_page.open_home_page(base_url)


# ─────────────────────────────────────────────────────────────
# When
# ─────────────────────────────────────────────────────────────

@when("I open Contact Us from the top navigation")
def open_contact_us_from_nav(nav_page: NavPage) -> None:
    """Click the 'Contact us' link in the header navigation."""
    nav_page.go_to_contact_us()


# ─────────────────────────────────────────────────────────────
# Then
# ─────────────────────────────────────────────────────────────

@then("I should be on the Contact Us page")
def assert_on_contact_us(contact_us_page: ContactUsPage) -> None:
    assert contact_us_page.is_loaded(), "Expected the Contact Us page to be loaded"


@then(parsers.parse('I should see the heading "{expected_heading}"'))
def assert_contact_heading(contact_us_page: ContactUsPage, expected_heading: str) -> None:
    shown = contact_us_page.contact_heading_text()
    assert expected_heading.casefold() in shown.casefold(), (
        f"Expected heading {expected_heading!r}, got {shown!r}"
    )


@then("the contact form should be shown")
def assert_form_shown(contact_us_page: ContactUsPage) -> None:
    assert contact_us_page.is_contact_form_shown(), "Expected the contact form to be visible"


@then("the contact form should show the Name field")
def assert_name_field(contact_us_page: ContactUsPage) -> None:
    assert contact_us_page.is_name_field_shown(), "Expected the Name field in the contact form"


@then("the contact form should show the Email field")
def assert_email_field(contact_us_page: ContactUsPage) -> None:
    assert contact_us_page.is_email_field_shown(), (
        "Expected the Email field to be visible in the contact form"
    )


@then("the contact form should show the Subject field")
def assert_subject_field(contact_us_page: ContactUsPage) -> None:
    assert contact_us_page.is_subject_field_shown(), (
        "Expected the Subject field to be visible in the contact form"
    )


@then("the contact form should show the Message field")
def assert_message_field(contact_us_page: ContactUsPage) -> None:
    assert contact_us_page.is_message_field_shown(), (
        "Expected the Message field to be visible in the contact form"
    )
