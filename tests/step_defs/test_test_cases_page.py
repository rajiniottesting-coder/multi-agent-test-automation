"""Step definitions for features/test_cases_page.feature.

Binds the Test Cases page scenarios to page-object methods. Navigation into the
page goes through NavPage (the shared top menu); everything on the page itself
is read through TestCasesPage.

Conventions followed from the reference suite:
  - every step the feature uses is declared in THIS module (steps are
    module-scoped, so a step defined elsewhere is invisible here)
  - step definitions call page-object methods only; no selectors appear here
  - presence is asserted with waiting readers on the page object
"""
from pytest_bdd import given, when, then, parsers, scenarios

from config.paths import feature_path

scenarios(str(feature_path("test_cases_page")))


# ─────────────────────────────────────────────────────────────
# Given
# ─────────────────────────────────────────────────────────────

@given("I am on the home page")
def open_home_page(home_page, base_url):
    home_page.open_home_page(base_url)


# ─────────────────────────────────────────────────────────────
# When
# ─────────────────────────────────────────────────────────────

@when('I click "Test Cases" in the top navigation menu')
def click_test_cases_nav(nav_page):
    nav_page.go_to_test_cases()


@when("I click the title of the first test case")
def click_first_test_case_title(test_cases_page):
    test_cases_page.open_first_test_case()


# ─────────────────────────────────────────────────────────────
# Then
# ─────────────────────────────────────────────────────────────

# AI-ORPHAN: no scenario in features/test_cases_page.feature uses this step after SCRUM-570 revised or retired SCRUM-313, SCRUM-312. Review before deleting.
# @then('the Test Cases page should be displayed headed "Test Cases"')
# def assert_test_cases_page_heading(test_cases_page):
    # assert test_cases_page.is_loaded(), "Test Cases page did not load"
    # assert test_cases_page.heading_matches("Test Cases"), (
        # f"Expected heading 'Test Cases', got {test_cases_page.heading_text()!r}"
    # )


@then("each test case title should be rendered as a clickable link")
def assert_titles_are_links(test_cases_page):
    assert test_cases_page.has_title_links(), "No test case title links were found"
    assert test_cases_page.all_titles_are_links(), (
        "Not every test case title is rendered as a clickable link"
    )


@then("the Feedback for Us section should display an email address link")
def assert_feedback_email_link(test_cases_page):
    assert test_cases_page.has_feedback_email_link(), (
        "Expected a Feedback for Us email address link"
    )


@then("the steps of that test case should be shown")
def assert_steps_shown(test_cases_page):
    assert test_cases_page.has_visible_steps(), (
        "No test case steps are visible after opening the title"
    )


@then("the page should remain the Test Cases page")
def assert_still_on_test_cases_page(test_cases_page):
    assert test_cases_page.remaining_on_page(), (
        "Navigated away from the Test Cases page"
    )


@then(parsers.parse('the top navigation menu link to the Test Cases page should read "{expected}"'))
def assert_nav_test_cases_link_text(test_cases_page, expected):
    assert test_cases_page.nav_test_cases_link_reads(expected), (
        f"Expected the Test Cases nav link to read {expected!r}, "
        f"got {test_cases_page.nav_test_cases_link_text()!r}"
    )


@then(parsers.parse('the Test Cases page should be displayed headed "{expected}"'))
def assert_test_cases_page_heading(test_cases_page, expected):
    assert test_cases_page.is_loaded(), "Test Cases page did not load"
    assert test_cases_page.heading_matches(expected), (
        f"Expected heading {expected!r}, got {test_cases_page.heading_text()!r}"
    )


@then(parsers.parse('the heading "{text}" should not be shown on the Test Cases page'))
def assert_heading_not_shown(test_cases_page, text):
    assert test_cases_page.is_heading_absent(text), (
        f"Heading {text!r} is still shown on the Test Cases page"
    )
