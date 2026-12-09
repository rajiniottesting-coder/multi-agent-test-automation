# Application under test - TodoMVC (Playwright demo)

A single-page to-do list (the TodoMVC reference app, React build) hosted by
Playwright for demos: add a todo, mark it done, edit it, delete it, filter the
list, clear the completed ones.

- URL: https://demo.playwright.dev/todomvc/ (the list lives at `#/`; the
  filters change the hash to `#/active` and `#/completed` - same page, no
  reload).
- There is NO login and no account: every test starts as an anonymous user.

## Test data

The list is stored in the browser's local storage, and every test gets a fresh
browser context, so **every test starts with an empty list** and nothing it
does survives it. A test owns its whole starting state: it adds the todos it
needs. Exact counts ("2 items left", "the list is empty") are safe to assert.

## Behaviour the tests must respect

- A todo is added by typing into the "What needs to be done?" input and
  pressing Enter; an empty or whitespace-only entry adds nothing, and the text
  is trimmed.
- The footer (item count, filters, "Clear completed") is shown only while the
  list holds at least one todo; "Clear completed" only while one is done.
- The counter reads "1 item left" / "N items left" and counts active todos.
- A todo is edited by double-clicking its label; Enter saves, Escape cancels,
  and saving an empty text deletes the todo.
- The delete button of a todo appears on hover.
- Clicking "Clear completed" removes every done todo in one action and leaves every active one in place; the counter then reads the number of remaining active todos. If every todo was done, the list becomes empty and the whole footer disappears.
- Unmarking the last done todo hides the "Clear completed" button again.
- The "Active" filter lists only todos that are not done; completed todos are hidden. The "All" filter lists every todo regardless of status (completed ones shown as completed, active ones as active).
- Switching filters does not change the counter: it always reads the number of active todos whichever filter is shown (for example "2 items left" under both Active and All).
- When every todo is completed, the Active filter shows an empty list while the counter reads "0 items left"; switching to All still shows all the completed todos with the same "0 items left" counter.
- Double-clicking a todo's label opens it for editing: the todo switches into edit mode showing an editable field pre-filled with the current text and focused.
- When an edit is saved with Enter, surrounding whitespace is trimmed from the saved text (editing "  Call mom  " saves "Call mom"), matching the trimming applied when adding.
- Saving an edit as empty or whitespace-only text deletes the todo instead of leaving it blank; if it was the last todo the list becomes empty and the footer disappears.
- Pressing Escape during an edit closes the field immediately and discards the in-progress text, leaving the original label unchanged.
