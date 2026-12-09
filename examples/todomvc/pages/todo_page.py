"""TodoPage - the TodoMVC list at /todomvc/.

RESERVED reference file for this project. Agent 2 copies this style:

  - SELECTORS COME FROM THE APP INVENTORY (app_inventory/todomvc.json,
    page `todos`), never from a literal in this file: self.sel("<key>").
  - methods are business verbs (add_todo, complete_todo), not UI mechanics
  - every method uses a BasePage helper; no raw self.page.* calls
  - no assertions here - those belong in step definitions

One todo is acted on by the row that holds its text (click_in_row), never by
an index into the family: the list's order is the order the test added in,
but a filter shows a subset and the indices move.

App: https://demo.playwright.dev/todomvc/
"""
from typing import List, Optional

from pages.base_page import BasePage


class TodoPage(BasePage):
    """The to-do list. Selectors: see `pages.todos` in the app inventory."""

    INVENTORY_PAGE = "todos"

    # ── actions ──────────────────────────────────────────────
    def open_todo_list(self, base_url: str) -> None:
        """Navigate to the list. A new browser context starts with it empty."""
        self.navigate(f"{base_url.rstrip('/')}{self.page_url()}")
        self.confirm_arrival()

    def add_todo(self, text: str) -> None:
        """Type a todo and press Enter, as a user adds one."""
        self.require_own_page()
        self.fill(self.sel("new_todo_input"), text)
        self.press_key(self.sel("new_todo_input"), "Enter")

    def complete_todo(self, text: str) -> None:
        """Tick the checkbox of the todo that reads `text`."""
        self.click_in_row(self.sel("todo_items"), text, self.sel("todo_toggles"))

    def reactivate_todo(self, text: str) -> None:
        """Untick the checkbox of the done todo that reads `text`."""
        self.click_in_row(self.sel("todo_items"), text, self.sel("todo_toggles"))

    def delete_todo(self, text: str) -> None:
        """Delete the todo that reads `text` (its button shows on hover)."""
        self.click_in_row(self.sel("todo_items"), text, self.sel("todo_delete_buttons"))

    def edit_todo_and_save(self, text: str, new_text: str) -> None:
        """Open the todo that reads `text` for editing, replace its text and
        press Enter to save.

        The edit field opens pre-filled; `fill` clears it before typing the
        replacement, which is what selecting-all then typing does for a user.
        An empty or whitespace-only replacement deletes the todo on save.
        """
        self._open_edit_for(text)
        self.fill(self.sel("todo_edit_input"), new_text)
        self.press_key(self.sel("todo_edit_input"), "Enter")

    def edit_todo_and_cancel(self, text: str, new_text: str) -> None:
        """Open the todo that reads `text` for editing, type `new_text`, then
        press Escape to discard the edit and restore the original text.
        """
        self._open_edit_for(text)
        self.fill(self.sel("todo_edit_input"), new_text)
        self.press_key(self.sel("todo_edit_input"), "Escape")

    def _open_edit_for(self, text: str) -> None:
        """Double-click the todo that reads `text` to open its edit field.

        Double-clicking the row's label switches that row into edit mode.
        click_in_row scopes to the single row holding `text`, so the family
        selector never resolves to more than one element; it dispatches a
        double-click there. Then wait for the edit field to appear.
        """
        self.click_in_row(
            self.sel("todo_items"),
            text,
            self.sel("todo_titles"),
        )
        # click_in_row single-clicks; a todo opens for editing on double-click,
        # so re-dispatch as a double-click scoped to that one row's label.
        self.row_containing(self.sel("todo_items"), text).get_by_test_id(
            "todo-title"
        ).dblclick()
        self.wait_visible(self.sel("todo_edit_input"))

    def show_active_todos(self) -> None:
        """Switch the list to the Active filter (not-done todos only)."""
        self.click(self.sel("filter_active"))

    def show_all_todos(self) -> None:
        """Switch the list to the All filter (every todo, any status)."""
        self.click(self.sel("filter_all"))

    def show_completed_todos(self) -> None:
        """Switch the list to the Completed filter."""
        self.click(self.sel("filter_completed"))

    def clear_completed_todos(self) -> None:
        """Click 'Clear completed' to remove every done todo in one action."""
        self.click(self.sel("clear_completed_button"))

    # ── queries ──────────────────────────────────────────────
    def is_loaded(self, timeout_ms: Optional[int] = None) -> bool:
        """True once the new-todo input is on screen. WAITS for it.

        The input is the one element present whether the list is empty or not.
        """
        return self.is_showing(self.sel("new_todo_input"), timeout_ms=timeout_ms)

    def wait_for_todo(self, text: str, present: bool = True) -> None:
        """Wait until the todo that reads `text` is listed, or is gone."""
        self.wait_for_row(self.sel("todo_items"), text, present=present)

    def wait_for_remaining_count(self, counter_text: str) -> None:
        """Wait until the counter reads `counter_text` ("2 items left")."""
        self.wait_for_text(self.sel("todo_count"), counter_text)

    def listed_todos(self) -> List[str]:
        """The texts of the todos the list shows now, in order."""
        return self.get_all_texts(self.sel("todo_titles"))

    def is_clear_completed_shown(self) -> bool:
        """True once the 'Clear completed' button is on screen. WAITS for it.

        Call this only where the button is expected to be present; a step
        asking "is it shown?" to branch would pay the full timeout when absent.
        The button is a conditional element - present only while a todo is done.
        """
        return self.is_showing(self.sel("clear_completed_button"))

    def is_clear_completed_absent(self) -> bool:
        """True once the 'Clear completed' button is NOT on screen.

        Returns at once when the button is absent, waiting only while it is
        still showing. The button is conditional, so no page proof is needed.
        """
        return self.is_gone(self.sel("clear_completed_button"))

    def is_empty(self) -> bool:
        """True once the list holds no todos. WAITS for the last row to go.

        The footer, its counter and the todo rows are conditional - present
        only while a todo exists - so an empty list has no rows at all.
        """
        self.wait_for_any(self.sel("todo_items"), present=False)
        return True

    def wait_for_no_todos_listed(self) -> None:
        """Wait until the list shows no todos. WAITS for the rows to go.

        Under the Active filter with every todo completed, the subset is empty
        even though completed todos still exist on the All view, so the rows
        currently matched by the filter go away.
        """
        self.wait_for_any(self.sel("todo_items"), present=False)
