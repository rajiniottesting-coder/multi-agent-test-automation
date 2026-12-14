"""
ApiListPage - the "APIs List for practice" screen.

Reached from the top navigation's API Testing link (NavPage.go_to_api_testing).
Selectors come from `pages.api_list` in the app inventory; nothing here is a
literal selector.

Readiness: the inventory declares no `readiness` key for this page, so
is_loaded() probes `apis_list_for_practice_heading`. It is the page's title
heading, it is not replaced by any interaction (expanding an API entry only
opens a collapse panel beneath its link), and it is therefore present in
every state the page can be in.

App: https://automationexercise.com
"""
from typing import Optional

import logging

from pages.base_page import BasePage


logger = logging.getLogger(__name__)


class ApiListPage(BasePage):
    """APIs List for practice. Selectors: see `pages.api_list` in the app inventory.

    Each practice API is rendered as a link that expands a collapse panel
    (href='#collapseN'), so every API link is addressed by its own inventory
    key. None of them is a multi-match family.
    """

    INVENTORY_PAGE = "api_list"

    # ── queries ──────────────────────────────────────────────
    def is_loaded(self, timeout_ms: Optional[int] = None) -> bool:
        """True once the 'APIs List for practice' heading is on screen. WAITS for it.

        Call this where the page is expected to be showing. Used to branch on
        "is it showing?", it pays the full timeout every time the answer is no.
        """
        return self.is_showing(
            self.sel("apis_list_for_practice_heading"), timeout_ms=timeout_ms
        )

    def is_on_api_list_page(self, timeout_ms: Optional[int] = None) -> bool:
        """True once the browser is on the APIs List page. WAITS for the heading.

        Proves both halves of "on the page": the page's own heading has
        rendered, and the URL path is the one the inventory declares for this
        page (trailing slashes ignored on both sides). Times out, and returns
        False, if the heading never appears.
        """
        if not self.is_loaded(timeout_ms=timeout_ms):
            return False
        return self.get_path().rstrip("/") == self.page_url().rstrip("/")

    def heading_text(self) -> str:
        """The page heading as displayed. WAITS for it to appear.

        Returns the text exactly as the page shows it; CSS may change its
        letter case, so callers should compare case-insensitively.
        """
        self.wait_visible(self.sel("apis_list_for_practice_heading"))
        return self.get_text(self.sel("apis_list_for_practice_heading"))

    def has_api_1_link(self, timeout_ms: Optional[int] = None) -> bool:
        """True once the 'API 1' link is shown in the list. WAITS, never raises.

        Call this only where the link is expected to be present: it can answer
        "no" only by exhausting its timeout.
        """
        return self.is_showing(self.sel("api_1_get_all_link"), timeout_ms=timeout_ms)

    def has_api_14_link(self, timeout_ms: Optional[int] = None) -> bool:
        """True once the 'API 14' link is shown in the list. WAITS, never raises.

        Call this only where the link is expected to be present: it can answer
        "no" only by exhausting its timeout.
        """
        return self.is_showing(self.sel("api_14_get_user_link"), timeout_ms=timeout_ms)
