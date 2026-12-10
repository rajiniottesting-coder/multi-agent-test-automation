"""Step definitions for features/signup_form_display.feature.

Every step the feature uses is declared here: pytest-bdd steps are
module-scoped, so a step defined in another step-def module is not visible.

Steps call page-object methods only. No selector or inventory key appears
in this file.

COVERAGE GAP (not automated, by design):
    The login inventory lists `signup_name_input`, `signup_email_input` and
    `signup_button`, but LoginPage exposes no query method for any of them.
    Its only signup-form probe, is_signup_form_shown(), reads the heading.
    Using that probe to stand in for a field would let the scenario pass
    without checking the field it names. The three field steps therefore
    skip with a reason that names the missing method, rather than claim
    coverage the run does not have. Adding has_signup_name_field(),
    has_signup_email_field() and has_signup_button() to LoginPage closes
    the gap.
"""
import pytest
from pytest_bdd import given, when, then, parsers, scenarios

from config.paths import feature_path
from pages.home_page import HomePage
from pages.login_page import LoginPage
from pages.nav_page import NavPage

scenarios(str(feature_path("signup_form_display")))


# ─────────────────────────────────────────────────────────────
# Given
# ─────────────────────────────────────────────────────────────

@given("I am not logged in")
def assert_not_logged_in(home_page: HomePage, nav_page: NavPage, base_url: str) -> None:
    """Open the site first, then confirm a fresh browser context carries no session.

    The browser starts on an empty page, so the home page is opened before
    the navigation is probed. Uses the non-waiting probe: the waiting reader
    would time out instead of returning False.
    """
    home_page.open_home_page(base_url)
    assert home_page.is_loaded(), "Home page did not load"
    assert not nav_page.is_logged_in(), "Expected no active session before the scenario starts"


@given("I am on the home page")
def open_home_page(home_page: HomePage, base_url: str) -> None:
    home_page.open_home_page(base_url)
    assert home_page.is_loaded(), "Home page did not load"


# ─────────────────────────────────────────────────────────────
# When
# ─────────────────────────────────────────────────────────────

@when("I click the Signup / Login link in the navigation")
def click_signup_login_link(nav_page: NavPage) -> None:
    nav_page.go_to_login()


# ─────────────────────────────────────────────────────────────
# Then
# ─────────────────────────────────────────────────────────────

@then("I should be on the signup and login page")
def assert_on_signup_login_page(login_page: LoginPage) -> None:
    assert login_page.is_loaded(), "Expected to land on the signup and login page"


@then(parsers.parse('I should see the heading "{heading}" on the signup form'))
def assert_signup_heading(login_page: LoginPage, heading: str) -> None:
    """The signup heading probe matches the 'New User Signup!' text itself."""
    assert login_page.is_signup_form_shown(), (
        f"Expected the signup form heading {heading!r} to be shown"
    )


@then("the signup form should show a Name field")
def assert_signup_name_field(login_page: LoginPage) -> None:
    pytest.skip(
        "Not automated: LoginPage has no query for the signup Name field "
        "(inventory key signup_name_input); add has_signup_name_field()."
    )


@then("the signup form should show an Email Address field")
def assert_signup_email_field(login_page: LoginPage) -> None:
    pytest.skip(
        "Not automated: LoginPage has no query for the signup Email Address field "
        "(inventory key signup_email_input); add has_signup_email_field()."
    )


@then("the signup form should show a Signup button")
def assert_signup_button(login_page: LoginPage) -> None:
    pytest.skip(
        "Not automated: LoginPage has no query for the Signup button "
        "(inventory key signup_button); add has_signup_button()."
    )
