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
  which is how a person retries after a framework fix;
- a refusal whose fix is a person's change to main - a method added to a
  reserved page object, a page or element added to the inventory - also
  records that part of main (`remedy:` on the first line). The scan compares
  it with main and runs the story again, as a normal first run, once the
  person's change has merged: no run by key, no branch to name (2 Dec 2026).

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


def blocked_on(comments, fp: str, remedy_now=None) -> bool:
    """Is there a blocked comment for exactly this input - and, when
    `remedy_now(spec) -> digest` is given, has main not changed where the
    latest such refusal's fix lives? A refusal without a `remedy:` (a test
    case to reword) stays blocked until the input changes."""
    heads = [(c or "").split("\n", 1)[0] for c in comments or []
             if fp in _SIGNATURE.findall(c or "")]
    if not heads:
        return False
    if remedy_now is None:
        return True
    return not remedy_changed(heads[-1], remedy_now)


# Where a refusal's fix lives on main, by cause (cause()): the reserved page
# objects a person adds a method to, or the inventory a person adds a page or
# element to. Each is read as a digest of NAMES only - methods defined, pages
# and element keys - so a selector or note edit does not retry anything.
_REMEDY = re.compile(r" remedy: ([\w:./,=-]+)")
_INVENTORY_CAUSES = frozenset({"page", "element", "not_in_inventory", "borrowed_page",
                               "stand_in", "step_fidelity"})


def remedy_specs(errors) -> list:
    """Where on main the fix lives, as narrowly as the refusal says, so a
    change elsewhere retries nothing (each retry is a paid run):
    'methods:<reserved file>' for a method a person adds; 'inventory-pages'
    for a missing page; 'inventory:<page>' for a missing element of a named
    page; 'inventory' (every page and key) when the refusal names no page.
    [] when nothing on main fixes it: a test case or the story is reworded."""
    kind = cause(errors)
    if kind == "reserved_method":
        return list(dict.fromkeys(f"methods:{n['file']}" for n in reserved_methods(errors)))
    if kind == "page":
        return ["inventory-pages"]
    if kind == "element":
        pages = [e.split(".", 1)[0] for e in _missing_elements(errors) if "." in e]
        return list(dict.fromkeys(f"inventory:{p}" for p in pages)) or ["inventory"]
    if kind in _INVENTORY_CAUSES:
        return ["inventory"]
    return []


def _digest(lines) -> str:
    return hashlib.sha256("\n".join(sorted(set(lines))).encode("utf-8")).hexdigest()[:8]


def remedy_digest(spec: str, project_root=None, inventory=None):
    """The digest of `spec` on main as checked out now, or None when it
    cannot be read (then nothing is retried on its account)."""
    import ast
    from pathlib import Path
    try:
        if spec == "inventory" or spec.startswith("inventory"):
            if inventory is None:
                from core.app_context import AppContext
                from core.inventory_planned import load_inventory
                inventory = load_inventory(AppContext.load())
            pages = (inventory or {}).get("pages")
            if not isinstance(pages, dict) or not pages:
                return None
            if spec == "inventory-pages":
                return _digest(str(p) for p in pages)
            only = spec[len("inventory:"):] if spec.startswith("inventory:") else None
            if spec not in ("inventory",) and only is None:
                return None
            lines = []
            for page, entry in pages.items():
                if only is not None and page != only:
                    continue
                lines.append(str(page))
                elements = (entry or {}).get("elements") if isinstance(entry, dict) else None
                lines += [f"{page}.{k}" for k in (elements or {})]
            return _digest(lines)
        if spec.startswith("methods:"):
            if project_root is None:
                from config.paths import PROJECT_ROOT as project_root
            path = Path(project_root) / spec[len("methods:"):]
            if not path.is_file():
                return _digest([])
            tree = ast.parse(path.read_text(encoding="utf-8"))
            return _digest(f"{node.name}.{item.name}" for node in ast.walk(tree)
                           if isinstance(node, ast.ClassDef) for item in node.body
                           if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)))
    except Exception as e:                                         # noqa: BLE001
        logger.warning("Could not read %s on main: %s", spec, e)
    return None


def remedy_token(errors, project_root=None, inventory=None) -> str:
    """'<spec>=<digest>,...' for the first line of the blocked comment, '' when
    nothing on main fixes it or it cannot be read."""
    parts = []
    for spec in remedy_specs(errors):
        d = remedy_digest(spec, project_root, inventory)
        if d:
            parts.append(f"{spec}={d}")
    return ",".join(parts)


def remedy_changed(head_line: str, remedy_now) -> list:
    """The specs of a blocked comment's first line whose digest on main differs
    now - a person's fix merged since. [] when none did, or it records none."""
    m = _REMEDY.search(head_line or "")
    if not m:
        return []
    changed = []
    for part in m.group(1).split(","):
        spec, _, recorded = part.rpartition("=")
        if not spec:
            continue
        now = remedy_now(spec)
        if now is not None and now != recorded:
            changed.append(spec)
    return changed


def latest_head(comments, fp: str) -> str:
    """The first line of the latest blocked comment for this input, or ''."""
    heads = [(c or "").split("\n", 1)[0] for c in comments or []
             if fp in _SIGNATURE.findall(c or "")]
    return heads[-1] if heads else ""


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


# The plan's own skip form for a missing element is "Skipped: <KEY> -- needs
# <the element> on <page>, not in the app inventory" (agent2_coder_plan.md,
# 3b) - the ONLY skip that form is for. The coverage gate quotes it as "the
# plan's notes: needs ...". A model that dropped the closing words still
# says the inventory lacks it (14 Dec 2026, a story needing a category page
# the inventory lacks was refused as "change the test case", and nothing was
# explored).
_PLAN_SKIP_FORM = re.compile(
    r"the plan's notes: (needs)\b(?![^;.]*\bmethods?\b)[^;.]*?\bon\s+"
    # <page>: a path, a page key (snake_case), or "the ... page"
    r"(?:/|[a-z0-9]+_[a-z0-9_]+\b|(?:the\s+)?(?:[\w-]+\s+){0,3}page\b)")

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
    k = _PLAN_SKIP_FORM.search(text)
    if not starts and k:
        # The skip form without its closing words: its first clause ends
        # where "not in the app inventory" would have followed.
        end = re.search(r"[;.]\s|$", text[k.end(1):])
        return k.end(1) + end.start()
    return min(starts) if starts else None


def says_not_in_inventory(text: str) -> bool:
    """Does a plan's reason say the app inventory lacks what it needs - in the
    prompt's words or the model's own? A validator's message is not one."""
    text = str(text or "")
    if _VALIDATOR_WORDING.search(text):
        return False
    return (_NOT_IN_INVENTORY in text or bool(_DENIES_INVENTORY.search(text))
            or bool(_PLAN_SKIP_FORM.search(text)))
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


# The advice's own retry step, as said when the scan retries by itself (a
# remedy is recorded): the person merges the fix; nothing to run.
_AUTO_RETRY_WORDING = (
    ("A person adds the method (its element must be in the app inventory), or rewords the "
     "test case to use what the page already offers; then run Agent 2 with this story's key "
     "(an edit to a test case lets the next scheduled scan try again by itself).",
     "A person adds the method (its element must be in the app inventory) in a pull request "
     "and merges it, or rewords the test case to use what the page already offers."),
    ("Add each one, then run Agent 2 with this story's key:",
     "Add each one in a pull request and merge it:"),
    ("), then run Agent 2 with this story's key; or retire",
     ") in a pull request and merge it; or retire"),
    ("), then run Agent 2 with this story's key.", ") in a pull request and merge it."),
    ("), then runs Agent 2 with this story's key; or retires",
     ") in a pull request and merges it; or retires"),
    ("then runs Agent 2 with this story's key; or retires",
     "merges it in a pull request; or retires"),
)


def blocked_comment(story_id: str, fp: str, errors, suggestions: str = "",
                    remedy: str = "") -> str:
    """The comment for a refusal. `suggestions` (Markdown, E289) is added after
    the advice: methods drafted for a reserved page object, text only.
    `remedy` (remedy_token) ends the first line: where on main the fix lives,
    so the scan runs the story again once a person's change there merges."""
    text = _blocked_comment(story_id, fp, errors)
    if remedy:
        head, _, rest = text.partition("\n")
        # The advice's "then run Agent 2 with this story's key" would contradict
        # the retry below (2 Dec 2026, comment on a live refusal): with a remedy
        # the fix is merged and the scan does the rest.
        for old, new in _AUTO_RETRY_WORDING:
            rest = rest.replace(old, new)
        text = (f"{head} remedy: {remedy}\n{rest}"
                + "\n\n**Agent 2 starts again by itself:** once that change is merged to main, "
                  "the next scheduled scan runs it on this story as a first run. A run with this "
                  "story's key is not needed - it only starts the story sooner.")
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
        remedy = remedy_token(errors)
        head = f"{BLOCKED_MARKER} inputs: {fp} reasons: {_reasons_digest(errors)}"
        if remedy:
            # The same refusal after a person's change on main is said again,
            # with main as it is now: else the scan would retry it every time.
            head = f"{head} remedy: {remedy}"
        if any((c or "").startswith(head) for c in tracker.get_comments(story_id)):
            return False
        suggestions = ""
        if suggest is not None and cause(errors) == "reserved_method":
            from core.spend_budget import BudgetExceeded
            try:
                suggestions = suggest(errors) or ""
            except BudgetExceeded as stop:
                # A budget stop is not an ordinary error (it derives from
                # BaseException) and used to skip the posting: the whole
                # comment was lost. The draft is optional; the refusal is not.
                logger.warning("No method suggestion for %s: %s", story_id, stop)
                suggestions = ("No method was drafted: the model budget is used up "
                               "(see the run log).")
            except Exception as e:                                 # noqa: BLE001
                # Said on the story, not only in the log: a person reading a
                # reserved-method refusal expects the draft (2 Dec 2026: a call
                # cut at its output cap left the section out without a word).
                logger.warning("No method suggestion for %s: %s", story_id, e)
                suggestions = (f"No method was drafted: the drafting call failed "
                               f"({type(e).__name__}); the Agent 2 run log has the details.")
        from integrations.tracker import add_markdown_comment
        add_markdown_comment(tracker, story_id,
                             blocked_comment(story_id, fp, errors, suggestions, remedy))
        return True
    except Exception as e:                                     # noqa: BLE001
        logger.warning("Could not post the blocked note on %s: %s", story_id, e)
        return False
