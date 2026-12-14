"""
ApiListPage - the "APIs List for practice" screen at /api_list.

Reached from the top navigation's "API Testing" link (NavPage.go_to_api_testing).

Conventions (copied from the reference LoginPage):
  - SELECTORS COME FROM THE APP INVENTORY, never from a literal in this file.
    INVENTORY_PAGE names the inventory entry; self.sel("<key>") resolves each
    element and self.page_url() supplies the path.
  - every method uses a BasePage helper; no raw self.page.* calls
  - no assertions here - those belong in step definitions

App: https://automationexercise.com
"""
from typing import Optional

from pages.base_page import BasePage


class ApiListPage(BasePage):
    """APIs List for practice. Selectors: see `pages.api_list` in the app inventory.

    The inventory declares no `readiness` key for this page. The heading
    "APIs List for practice" is used as the readiness probe because it is the
    one element present in every state of the page: the API entries below it
    expand and collapse, but the heading never changes or disappears.
    """

    INVENTORY_PAGE = "api_list"

    # ── queries ──────────────────────────────────────────────
    def is_loaded(self, timeout_ms: Optional[int] = None) -> bool:
        """True once the APIs List heading is on screen. WAITS for it.

        Call this only where the page is expected to be showing: it answers
        "no" only by exhausting its timeout, and logs why it gave up.
        """
        return self.is_showing(
            self.sel("apis_list_for_practice_heading"), timeout_ms=timeout_ms
        )

    def is_at_api_list_url(self, timeout_ms: Optional[int] = None) -> bool:
        """True once the browser's URL path is this page's path (/api_list). WAITS.

        Waits for the URL to reach the inventory path, then compares the path
        portion with trailing slashes normalised on both sides, so a query
        string, fragment or trailing slash does not cause a false failure.
        Raises on timeout if the browser never arrives, which names the
        expected pattern in the failure rather than a bare `assert False`.
        """
        expected_path = self.page_url()
        self.wait_for_url(f"**{expected_path}*", timeout_ms=timeout_ms)
        return self.get_path().rstrip("/") == expected_path.rstrip("/")

    def heading_text(self, timeout_ms: Optional[int] = None) -> str:
        """The page heading's displayed text. WAITS for it to appear.

        Args:
            timeout_ms: how long to wait for the heading; None uses the
                        default timeout, like the other readers on this page.

        Returned as the page shows it; CSS may change its letter case, so
        callers should compare case-insensitively. The heading's letter case
        comes from CSS, not from the page source.
        """
        self.wait_visible(
            self.sel("apis_list_for_practice_heading"), timeout_ms=timeout_ms
        )
        return self.get_text(self.sel("apis_list_for_practice_heading"))
