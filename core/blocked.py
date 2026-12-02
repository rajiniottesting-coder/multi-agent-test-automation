"""A story the code-generation gate refused: say so once, and stop paying for it.

When Agent 2's final gate refuses a story, the run fails and writes nothing.
The scheduled scan then picked the same story up again 30 minutes later, with
the same story text and the same test cases, and failed the same way - a full
set of model calls and repairs each time (about $2.50 in the run that exposed
this), every half hour, and not a word on the story about why.

A gate refusal on unchanged input is not something a retry fixes. What fixes
it is a person changing the input - usually a test case that asks for
something the application cannot show as written. So:

- on a gate refusal, ONE comment goes on the story: the rules still broken and
  what to do. Its first line carries a fingerprint of the input (the story text
  and the text of every test case the run coded or revised);
- the scheduled scan skips a story whose current fingerprint matches that
  comment - nothing is generated and nothing is spent;
- any edit to the story or to one of those test cases changes the fingerprint,
  so the next scan tries again by itself. A manual run (story_key) always runs,
  which is how a person retries after a framework fix.

Stateless, like the other markers: the memory is the comment on the story.
Generic: nothing here names an application or a rule.
"""
from __future__ import annotations

import hashlib
import logging
import re

logger = logging.getLogger(__name__)

BLOCKED_MARKER = "[agent2:blocked]"
_SIGNATURE = re.compile(r"^\[agent2:blocked\] inputs: ([0-9a-f]{16})\b", re.M)
_MAX_ERRORS = 6
_MAX_ERROR_CHARS = 400


def fingerprint(story: dict, test_cases, revisions=()) -> str:
    """16 hex characters over the story text and every test case's key, summary
    and description. Order-independent; a change to any of them changes it."""
    parts = [str((story or {}).get("description") or ""),
             str((story or {}).get("summary") or "")]
    for tc in sorted(list(test_cases or []) + list(revisions or []),
                     key=lambda t: str(t.get("key", ""))):
        parts.append("\x1f".join(str(tc.get(f) or "") for f in ("key", "summary", "description")))
    return hashlib.sha256("\x1e".join(parts).encode("utf-8")).hexdigest()[:16]


def blocked_on(comments, fp: str) -> bool:
    """Is there a blocked comment for exactly this input?"""
    return any(fp in _SIGNATURE.findall(c or "") for c in comments or [])


def _short(error: str) -> str:
    # Redacted BEFORE the cut: a secret value cut in half no longer matches
    # the value, so redacting the shortened text could post its first half.
    from core.redaction import redact
    text = " ".join(redact(str(error)).split())
    if len(text) <= _MAX_ERROR_CHARS:
        return text
    cut = text[:_MAX_ERROR_CHARS - 3]
    # Never end inside a code span: an unclosed backtick is shown literally,
    # and the text after it loses its formatting (11 Nov 2026, a blocked
    # comment cut in the middle of `LoginPage`).
    if cut.count("`") % 2:
        cut = cut[:cut.rindex("`")].rstrip()
    return cut + "..."


def _missing_elements(errors) -> list:
    try:
        from validators.method_resolution_validator import elements_missing_from_inventory
        return elements_missing_from_inventory(errors)
    except Exception:                                              # noqa: BLE001
        return []


def _missing_pages(errors) -> list:
    try:
        from validators.method_resolution_validator import pages_missing_from_inventory
        return pages_missing_from_inventory(errors)
    except Exception:                                              # noqa: BLE001
        return []


# The method-resolution validator's wording for a call to a method a RESERVED
# page object lacks (validators/method_resolution_validator.py).
_RESERVED_CALL = re.compile(r"calls `\w+\.(\w+)\(\)`, but `(\w+)` does not define `\w+`\. "
                            r"`([^`]+)` is a RESERVED file")
# The same message with where the call is: the step file and its line (E289).
_RESERVED_CALL_AT = re.compile(r"error in '([^']+)': line (\d+) calls `(\w+)\.(\w+)\(\)`, but "
                               r"`(\w+)` does not define `\w+`\. `([^`]+)` is a RESERVED file")


# The selector check's wording for a new page object that borrows another
# page object's inventory page (validators/method_resolution_validator.py).
# validators.action_steps: a step worded as a click whose definition clicks nothing.
_ACTION_STEP = "Action step error"
# The plan's Skipped reason for an element the inventory lacks
# (prompts/agent2_coder_plan.md, decision step 3b). The prompt asks for "not in
# the app inventory", but the model words it its own way too ("neither of which
# exists in the app inventory", 17 Nov 2026): read as one, any wording that
# denies the inventory has it.
_NOT_IN_INVENTORY = "not in the app inventory"
_DENIES_INVENTORY = re.compile(
    r"\b(?:not|no|neither|nor|none|never|missing|lacks?|absent|without)\b[^.;:]{0,80}?"
    r"\b(?:app(?:lication)?\s+)?inventory\b"
    r"|\binventory\b[^.;:]{0,40}?\b(?:lacks?|has no|does not have|doesn't have|is missing)\b",
    re.I)


# The validators' own wording for an unknown page or element: each has its own
# reading (pages_missing_from_inventory / elements_missing_from_inventory, which
# also tell a misspelling from a missing one), never this one.
_VALIDATOR_WORDING = re.compile(r"which is not a page in the app inventory"
                                r"|is not an element on inventory page")


def denial_start(text: str) -> int | None:
    """Where a reason starts saying the inventory lacks what it needs (the
    reading says_not_in_inventory makes), None when it does not say so."""
    text = str(text or "")
    if _VALIDATOR_WORDING.search(text):
        return None
    i = text.find(_NOT_IN_INVENTORY)
    m = _DENIES_INVENTORY.search(text)
    starts = [x for x in (i if i >= 0 else None, m.start() if m else None) if x is not None]
    return min(starts) if starts else None


def says_not_in_inventory(text: str) -> bool:
    """Does a plan's reason say the app inventory lacks what it needs - in the
    prompt's words or the model's own? A validator's message is not one."""
    text = str(text or "")
    if _VALIDATOR_WORDING.search(text):
        return False
    return _NOT_IN_INVENTORY in text or bool(_DENIES_INVENTORY.search(text))
# validators.step_fidelity: a step whose code acts on or checks another element.
_STEP_FIDELITY = "Step fidelity error"
_BORROWED_PAGE = re.compile(r"class (\w+) sets INVENTORY_PAGE = '[^']+', the page \w+ "
                            r"\([^)]+\) implements, and resolves none of its elements")


def reserved_capabilities(errors) -> list:
    """`Class.method (file)` for each method a reserved page object would need.
    No repair can add one: Agent 2 may not edit a reserved file."""
    found = []
    for err in errors or []:
        for method, cls, path in _RESERVED_CALL.findall(str(err)):
            item = f"`{cls}.{method}` ({path})"
            if item not in found:
                found.append(item)
    return found


def reserved_methods(errors) -> list:
    """Each method a reserved page object would need, once, as a dict: `class`,
    `method`, `file` (the reserved file) and, when the error says where the
    call is, `step_file`, `line` and `var` (the name the step calls it on)."""
    found: dict = {}
    for err in errors or []:
        text = str(err)
        for step_file, line, var, method, cls, path in _RESERVED_CALL_AT.findall(text):
            found.setdefault((cls, method), {"class": cls, "method": method, "file": path,
                                             "step_file": step_file, "line": int(line),
                                             "var": var})
        for method, cls, path in _RESERVED_CALL.findall(text):
            found.setdefault((cls, method), {"class": cls, "method": method, "file": path,
                                             "step_file": "", "line": 0, "var": ""})
    return list(found.values())


def _reasons_digest(errors) -> str:
    """8 hex characters over the refusal's errors. A retry on the same inputs
    that is refused for another reason (after a framework fix, say) is a new
    comment; the same refusal again is not."""
    text = "\x1e".join(sorted(str(e) for e in errors or []))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


def cause(errors) -> str:
    """Which advice the blocked comment gives, in its order: the first cause
    that applies is the one a person fixes first ("page", "element",
    "not_in_inventory", "borrowed_page", "reserved_method", "stand_in",
    "step_fidelity", or "other"). A method is drafted for a reserved page
    object only when it is the cause (E289): a missing page or element comes
    first, and a draft could not use what the inventory does not have."""
    errors = [str(e) for e in errors or [] if str(e).strip()]
    if _missing_pages(errors):
        return "page"
    if _missing_elements(errors):
        return "element"
    if any(says_not_in_inventory(e) for e in errors):
        return "not_in_inventory"
    if any(_BORROWED_PAGE.search(e) for e in errors):
        return "borrowed_page"
    if reserved_capabilities(errors):
        return "reserved_method"
    if any(e.startswith(_ACTION_STEP) for e in errors):
        return "stand_in"
    if any(e.startswith(_STEP_FIDELITY) for e in errors):
        return "step_fidelity"
    return "other"


def blocked_comment(story_id: str, fp: str, errors, suggestions: str = "") -> str:
    """The comment for a refusal. `suggestions` (Markdown, E289) is added after
    the advice: methods drafted for a reserved page object, text only."""
    text = _blocked_comment(story_id, fp, errors)
    suggestions = (suggestions or "").strip()
    return f"{text}\n\n{suggestions}" if suggestions else text


def _blocked_comment(story_id: str, fp: str, errors) -> str:
    errors = list(dict.fromkeys(str(e) for e in errors or [] if str(e).strip()))
    lines = [f"{BLOCKED_MARKER} inputs: {fp} reasons: {_reasons_digest(errors)}",
             (f"Agent 2 could not code {story_id}: the final gate refused the generated "
              "code for the reasons below (a rule still broken after every repair "
              "attempt, or no approved test case automated), so no pull request was "
              "opened."),
             ""]
    lines += [f"- {_short(e)}" for e in errors[:_MAX_ERRORS]]
    if len(errors) > _MAX_ERRORS:
        lines.append(f"- ... and {len(errors) - _MAX_ERRORS} more (see the Agent 2 run log)")
    # One decision (cause), so the advice and the E289 drafts never disagree.
    kind = cause(errors)
    if kind == "page":
        missing = _missing_pages(errors)
        lines += ["",
                  (f"The story needs page(s) the app inventory does not have: "
                   f"{', '.join(missing)}. No repair can add a page - the inventory is "
                   "curated by a person. Add each one, then run Agent 2 with this "
                   "story's key: `python -m scripts.plan_inventory page --page <page> "
                   "--url /<path> --component \"<Component>\" --element <key>=\"<selector>\"` "
                   "(a page already live is confirmed and crawled by the next nightly "
                   "inventory update, which proposes its other elements). The other "
                   "errors above follow from the missing page.")]
        return "\n".join(lines)
    if kind == "element":
        elements = _missing_elements(errors)
        lines += ["",
                  (f"The story needs element(s) the app inventory does not have: "
                   f"{', '.join(elements)}. No repair can add one - the inventory is "
                   "curated by a person. Add each one, then run Agent 2 with this "
                   "story's key: `python -m scripts.plan_inventory element --page <page> "
                   "--key <key> --selector \"<selector>\"` (the next nightly inventory "
                   "update confirms it once it is live). The other errors above follow "
                   "from the missing element.")]
        return "\n".join(lines)
    # The plan left test cases out for elements the inventory lacks (its
    # Skipped reason says "..., not in the app inventory"): the remedy is to
    # add them, not to edit the test cases.
    if kind == "not_in_inventory":
        lines += ["",
                  ("The test cases above were left out because they need element(s) - or a "
                   "page - the app inventory does not have (each reason names them). No "
                   "repair can add one - the inventory is curated by a person. Add each "
                   "(`python -m scripts.plan_inventory element --page <page> --key <key> "
                   "--selector \"<selector>\"`; a page: `python -m scripts.plan_inventory "
                   "page --page <page> --url /<path> --component \"<Component>\" "
                   "--element <key>=\"<selector>\"`), then run Agent 2 with this story's key; "
                   "or retire the test cases that need them.")]
        return "\n".join(lines)
    if kind == "borrowed_page":
        borrowed = sorted({m for e in errors for m in _BORROWED_PAGE.findall(e)})
        lines += ["",
                  (f"A new page object ({', '.join(borrowed)}) has no inventory page of "
                   "its own: it names a page another page object implements and uses none "
                   "of its elements - usually because the page the story is about is not in "
                   "the app inventory. No repair can add a page - the inventory is curated "
                   "by a person. Add it (`python -m scripts.plan_inventory page --page <page> "
                   "--url /<path> --component \"<Component>\" --element <key>=\"<selector>\"`), "
                   "then run Agent 2 with this story's key.")]
        return "\n".join(lines)
    # Before the stand-in advice: a stand-in for a method a reserved page
    # object lacks is fixed by adding that method, not an inventory element
    # (11 Nov 2026: the inventory already had the element).
    if kind == "reserved_method":
        reserved = reserved_capabilities(errors)
        lines += ["",
                  ("The generated steps need what a reserved page object does not offer: "
                   f"{', '.join(reserved)}. Agent 2 may not edit a reserved file, so no "
                   "repair can add it. A person adds the method (its element must be in "
                   "the app inventory), or rewords the test case to use what the page "
                   "already offers; then run Agent 2 with this story's key (an edit to a "
                   "test case lets the next scheduled scan try again by itself).")]
        return "\n".join(lines)
    if kind == "stand_in":
        lines += ["",
                  ("A step says the user clicks a control, and no page-object call clicks it: "
                   "the generated code produced what the control would do instead. That is "
                   "almost always a control the app inventory has no key for. A person adds it "
                   "(`python -m scripts.plan_inventory element --page <page> --key <key> "
                   "--selector \"<selector>\"`), then runs Agent 2 with this story's key; or "
                   "retires the test case that needs it, so the others are coded.")]
        return "\n".join(lines)
    if kind == "step_fidelity":
        lines += ["",
                  ("A step's code acts on or checks a different element than the step names: "
                   "the generated code stood in for an element it could not reach. That is "
                   "almost always an element the app inventory has no key for. A person adds it "
                   "(`python -m scripts.plan_inventory element --page <page> --key <key> "
                   "--selector \"<selector>\"`; a page it lives on, `plan_inventory page`), "
                   "then runs Agent 2 with this story's key; or retires the test case that "
                   "needs it, so the others are coded.")]
        return "\n".join(lines)
    lines += ["",
              ("A rule that survives every repair usually means a test case asks for "
               "something this application cannot show as written. Change that test "
               "case (or the story) - any edit to them lets the next scheduled scan try "
               "again. Until then the scheduled scan skips this story and spends nothing. "
               "To retry without an edit (for example after a framework fix), run "
               "Agent 2 with this story's key.")]
    return "\n".join(lines)


def _request_exploration(story_id: str, errors) -> None:
    """PW1: a refusal for a page the inventory lacks asks the run's next step
    (scripts/explore_missing_pages.py) to find the page live and propose it.
    Only where the workflow names the requests file (EXPLORE_REQUESTS_FILE) -
    a local run or a test records nothing. Never raises."""
    import os
    path = os.getenv("EXPLORE_REQUESTS_FILE")
    if not path:
        return
    try:
        from core import page_explore
        if not page_explore.settings().get("explore_missing_pages"):
            return
        from core.app_context import AppContext
        from core.inventory_planned import load_inventory
        request = page_explore.requested(errors, load_inventory(AppContext.load()))
        if request:
            page_explore.record_request(story_id, request, path)
            logger.info("%s: the page(s) it needs will be looked for live (%s)", story_id,
                        ", ".join(request["pages"]) or "named by the plan's reasons")
    except Exception as e:                                         # noqa: BLE001
        logger.warning("Exploration of the page %s needs not requested: %s", story_id, e)


def post_blocked_once(tracker, story_id: str, fp: str, errors, suggest=None) -> bool:
    """Post the blocked comment unless one for this input AND these reasons is
    already there. 4 Nov 2026: a story run again by key after a framework
    fix, was refused for a new reason (a reserved page object lacked the
    method) and the person was never told - the comment from the first
    refusal, on the same inputs, still blamed the old one. The scheduled scan
    skips a blocked story on its inputs alone (blocked_on), so the same
    refusal is never posted twice by it.
    Best-effort: returns whether it was posted, never raises.

    PW1: a refusal for a page the inventory lacks also asks for the page to be
    explored live (_request_exploration), posted or not - the exploration
    step itself never opens a second pull request for a story.

    E289: `suggest(errors) -> str` drafts the methods a reserved page object
    lacks (Markdown). It is called only when this comment is about to be
    posted and a reserved method is the cause, so a refusal already said is
    never paid for again. Whatever it does, the comment is posted: a failure
    leaves the comment as it was."""
    _request_exploration(story_id, errors)
    try:
        head = f"{BLOCKED_MARKER} inputs: {fp} reasons: {_reasons_digest(errors)}"
        if any((c or "").startswith(head) for c in tracker.get_comments(story_id)):
            return False
        suggestions = ""
        if suggest is not None and cause(errors) == "reserved_method":
            try:
                suggestions = suggest(errors) or ""
            except Exception as e:                                 # noqa: BLE001
                logger.warning("No method suggestion for %s: %s", story_id, e)
        from integrations.tracker import add_markdown_comment
        add_markdown_comment(tracker, story_id,
                             blocked_comment(story_id, fp, errors, suggestions))
        return True
    except Exception as e:                                     # noqa: BLE001
        logger.warning("Could not post the blocked note on %s: %s", story_id, e)
        return False
