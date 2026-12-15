"""
ApiListPage - the "APIs List for practice" screen at /api_list.

Conventions follow the reference LoginPage:

  - SELECTORS COME FROM THE APP INVENTORY, never from a literal in this file.
    INVENTORY_PAGE names the entry; every element is reached via
    self.sel("<element_key>").
  - methods say what they act on; every method uses a BasePage helper
  - no assertions here - those belong in step definitions

Readiness probe choice: the inventory entry for this page declares no
`readiness` key. The 'APIs List for practice' heading is used because it is
the most state-independent element on the page. The page has no search,
filter or empty state that could replace it, while the per-API links are
collapsible toggles that are less descriptive of the page as a whole.

App: https://automationexercise.com
"""
from typing import Optional

from pages.base_page import BasePage


class ApiListPage(BasePage):
    """APIs List for practice. Selectors: see `pages.api_list` in the app inventory."""

    INVENTORY_PAGE = "api_list"

    # ── queries ──────────────────────────────────────────────
    def is_loaded(self, timeout_ms: Optional[int] = None) -> bool:
        """True once the 'APIs List for practice' heading is on screen.

        WAITS for the heading, and can only answer "no" by running out of
        time. Call this only where the page is expected to be showing. A
        failed probe is logged by BasePage.is_showing() with the selector,
        the wait it used and the current URL.
        """
        return self.is_showing(
            self.sel("apis_list_for_practice_heading"), timeout_ms=timeout_ms
        )

    def is_on_api_list_page(self, timeout_ms: Optional[int] = None) -> bool:
        """True once the browser's URL path is /api_list.

        WAITS for the URL to reach this page's path, and raises on timeout if
        it never does. Call this only where arriving here is the expected
        outcome, for example straight after clicking the API Testing link.
        A fragment or query on the URL is tolerated. The path itself is
        compared with trailing slashes stripped on both sides.
        """
        expected_path = self.page_url()
        self.wait_for_url(f"**{expected_path}**", timeout_ms=timeout_ms)
        return self.get_path().rstrip("/") == expected_path.rstrip("/")

    def heading_text(self) -> str:
        """The page's 'APIs List for practice' heading, as displayed.

        WAITS for the heading to become visible before reading it. CSS may
        change its letter case, so callers should compare case-insensitively.
        """
        self.wait_visible(self.sel("apis_list_for_practice_heading"))
        return self.get_text(self.sel("apis_list_for_practice_heading"))
