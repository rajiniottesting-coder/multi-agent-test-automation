"""
ContactUsPage — the Contact Us form screen.

New page object. Selectors come from the `contact_us` page in the app
inventory; this file holds none of its own.

Conventions followed (see pages/login_page.py for the worked example):
  - INVENTORY_PAGE set, selectors resolved via self.sel("<key>")
  - business-verb method names that say WHAT they act on
  - every method uses a BasePage helper; no raw self.page.* calls, with ONE
    documented exception: reading an element's on-screen box for the layout
    check. BasePage has no helper for it, so it lives in a single private
    method here (_vertical_extent_of) and is flagged for promotion:
      BASEPAGE-REQUEST: get_bounding_box(locator) - on-screen box of the
      first match after waiting for it to be visible, for layout assertions
  - presence asserted with a WAITING reader; absence proved on a page that
    is first shown to BE loaded, because the success element is PERMANENT
    (not conditional in the sense of leaving the DOM — it is in the DOM from
    the start, merely hidden), so an absence check alone would also pass on a
    blank screen
  - the submit opens a native confirmation dialog, so accept_next_dialog() is
    armed BEFORE the submit click, per the inventory note

App: https://automationexercise.com
"""
from typing import Optional, Tuple

import logging

from pages.base_page import BasePage


logger = logging.getLogger(__name__)


class ContactUsPage(BasePage):
    """Contact Us form. Selectors: see `contact_us` in the app inventory."""

    INVENTORY_PAGE = "contact_us"

    # Inventory keys of the form controls the heading must sit above, in the
    # order a reader meets them. Keys, not selectors: each is resolved through
    # self.sel() at use.
    _FORM_CONTROL_KEYS = (
        "contact_name_input",
        "contact_email_input",
        "contact_subject_input",
        "contact_message_input",
        "contact_submit_button",
    )

    # ── actions ──────────────────────────────────────────────
    def open_contact_us(self, base_url: str) -> None:
        """Navigate directly to the Contact Us page."""
        self.navigate(f"{base_url.rstrip('/')}{self.page_url()}")

    def fill_contact_form(self, name: str, email: str, subject: str, message: str) -> None:
        """Fill the four contact fields without submitting.

        Confirms it is on this page before filling: a fill issued from
        elsewhere does not fail fast — Playwright waits the full timeout and
        then blames the field selector, which is not the fault.

        `email` may be empty: that is valid test data for the negative
        scenario, where the browser's own required-field validation is
        expected to block the submit.
        """
        self.require_own_page()
        self.fill(self.sel("contact_name_input"), name)
        self.fill(self.sel("contact_email_input"), email)
        self.fill(self.sel("contact_subject_input"), subject)
        self.fill(self.sel("contact_message_input"), message)

    def submit_contact_form(self) -> None:
        """Submit the form, accepting the native confirmation dialog.

        Submitting opens a browser confirm dialog ('Press OK to proceed!').
        accept_next_dialog() is armed BEFORE the click, or the submit waits
        forever for a dialog nobody answered.

        When the email field is empty the browser blocks the submit with its
        own required-field validation, so no dialog opens — accepting a dialog
        that never appears is harmless.
        """
        self.accept_next_dialog()
        self.click(self.sel("contact_submit_button"))

    def click_home_button(self) -> None:
        """Click the Home button shown after a successful submit."""
        self.click(self.sel("contact_home_button"))

    # ── queries ──────────────────────────────────────────────
    def is_loaded(self, timeout_ms: Optional[int] = None) -> bool:
        """True once the Contact Us form heading is on screen. WAITS for it."""
        return self.is_showing(self.sel("contact_heading"), timeout_ms=timeout_ms)

    def has_success_message(self) -> bool:
        """True once the submission success message is visible. WAITS for it.

        Call this only where success IS expected. The message is present in the
        DOM but hidden until a successful submit, so a non-waiting read would
        race the submit. To assert NO success is shown, use
        is_success_message_absent(), which does not wait.
        """
        return self.is_showing(self.sel("contact_success_message"))

    def is_success_message_absent(self) -> bool:
        """True when the success message is NOT shown, on a page proven loaded.

        The success element is a PERMANENT part of this page — it is in the DOM
        from the start, merely hidden until a successful submit — so the
        inventory does not treat it as a come-and-go conditional. That means it
        is just as absent before the page has rendered, or on any other page,
        and an absence check alone would pass on a blank screen. Prove the page
        first, THEN that the success message is not showing.

        is_gone() returns at once when the element is hidden and waits only
        while it is still showing, so the expected (absent) case costs nothing.
        """
        return self.is_loaded() and self.is_gone(self.sel("contact_success_message"))

    def get_contact_heading_text(self) -> str:
        """The 'Get In Touch' heading text, as displayed. WAITS for it to appear.

        Returned as the page shows it; CSS may transform the letter case, so
        callers should compare case-insensitively.
        """
        self.wait_visible(self.sel("contact_heading"))
        return self.get_text(self.sel("contact_heading"))

    def is_contact_heading_above_form(self) -> bool:
        """True when the heading sits above every contact form control. WAITS.

        Waits for the heading and for each of the Name, Email, Subject and
        Message fields and the Submit button to be visible, then compares their
        on-screen positions: the heading's bottom edge must be at or above the
        top edge of every control. Times out (raises) if any of them never
        appears, so call this only where the form IS expected.

        Logs the offending control and both positions when the layout does not
        hold, so a failure says more than `assert False`.
        """
        _, heading_bottom = self._vertical_extent_of(self.sel("contact_heading"))
        for key in self._FORM_CONTROL_KEYS:
            control_top, _ = self._vertical_extent_of(self.sel(key))
            if heading_bottom > control_top:
                logger.warning(
                    "Contact heading (bottom y=%.1f) is not above %s (top y=%.1f)",
                    heading_bottom,
                    key,
                    control_top,
                )
                return False
        return True

    # ── internals ────────────────────────────────────────────
    def _vertical_extent_of(self, locator: str) -> Tuple[float, float]:
        """(top, bottom) page-y of the element, after waiting for it to show.

        BASEPAGE-REQUEST: get_bounding_box(locator) - BasePage offers no way to
        read an element's on-screen box, so this is the one raw Playwright read
        in this file. Raises if the element has no box (not rendered), which
        wait_visible() makes a genuine layout fault rather than a race.
        """
        self.wait_visible(locator)
        box = self.page.locator(locator).bounding_box()
        if box is None:
            raise AssertionError(f"Element {locator!r} is visible but has no layout box")
        return box["y"], box["y"] + box["height"]
