"""The repair loop's feedback: validator errors classified, trimmed, grouped
and routed to the file that caused them; convergence; refused files shown;
the gate's exceptions.

Part of Agent 2 (Coder), moved out of agents/agent2_coder.py with no change
(P1-10); agent2_coder re-exports every name, so callers keep using it."""
from __future__ import annotations

import logging
import ast
import re
import uuid
from validators.absence_claims import absence_claims_missing
from agents.agent2.features import _inject_markers_into_feature, _normalize_path, parse_feature_file

logger = logging.getLogger("agent2_coder")   # the same log name as before


# ---------------------------------------------------------------------------
# Helpers for the self-correcting repair loop
# ---------------------------------------------------------------------------
# Maximum number of validator errors to show verbatim in the feedback prompt.
# Beyond this we summarize, because dumping 20+ verbose error messages into
# the prompt confuses smaller LLMs and they produce truncated output.
_MAX_FEEDBACK_ERRORS_VERBATIM = 8


# Below this length, regenerated content is treated as "the LLM gave up".
# Real step def files are at least 1500 chars; under 500 means the LLM
# returned a stub or fragment.
_DEGRADED_OUTPUT_CHAR_THRESHOLD = 500


# Ordered (label, substring-that-identifies-the-class, targeted repair hint).
# First matching substring wins, so more specific strings come first.
_ERROR_TYPE_RULES: list[tuple[str, str, str]] = [
    (
        "unsafe_code",
        "unsafe code error",
        ("- UNSAFE CODE (S1): a file reads the environment, starts a process, opens a "
         "connection, touches files, runs or imports code dynamically, or reaches the "
         "browser past the page objects (JavaScript, requests, cookies, goto). Remove it: "
         "a step reaches the application only through page-object methods built on "
         "BasePage helpers, and credentials only through the fixtures. Do not rename or "
         "disguise the call - every form of it is refused."),
    ),
    (
        "persistent_snapshot",
        "persistent state snapshot error",
        ("- PERSISTENT STATE READ ONCE: a signed-in step reads a list or a count from a "
         "page whose state the application saves for the user, once, and asserts on it - "
         "right after the action the page still shows the previous state. In the page "
         "object add a method that WAITS (built on `self.wait_for_row(self.sel(\"<key>\"), "
         "text, present=True|False)` for a row, `self.wait_for_count(self.sel(\"<key>\"), n)` "
         "for a count) and call it in the step instead of the reader."),
    ),
    (
        "absence_waits",
        "absence assertion error",
        ("- ABSENCE ASSERTED WITH A WAITING PREDICATE: a step asserts something is NOT "
         "there through a page-object method that waits for it to APPEAR, so it burns "
         "the full timeout whenever the step is right. In the step definition, call the "
         "page-object method named in the error that answers absence; in a page object, "
         "add that method - `return self.is_gone(self.sel(\"<key>\"))`, True at once when "
         "the element is absent - assert it is True, and keep the waiting one for "
         "presence."),
    ),
    (
        "selector_inventory",
        "selector inventory error",
        "- SELECTOR NOT FROM THE INVENTORY: a page object below either hard-codes "
        "a selector string or calls self.sel() with a key the inventory does not "
        "have. Page objects resolve EVERY selector through self.sel(\"<key>\"), and "
        "the key must already exist on that page in the app inventory shown above. "
        "If the element you need is genuinely absent from the inventory, do NOT "
        "invent a selector and do NOT invent a key: drop the behaviour and state "
        "the missing element in `notes` so a human can add it. A literal selector "
        "is rejected even when a comment calls it a temporary fallback.",
    ),
    (
        "duplicate_step",
        "duplicate step",
        "- DUPLICATE STEP DEFINITION: a step listed below is also defined in "
        "another step-def file. This is SAFE and expected — pytest-bdd steps are "
        "module-scoped fixtures, so each module resolves its own copy and they "
        "never collide. Do NOT delete your declaration. Declare every step your "
        "feature uses in YOUR file; never omit one assuming it is inherited.",
    ),
    (
        "import_resolution",
        "import resolution error",
        "- BROKEN IMPORT: an import below points at a module/name that does not "
        "exist. Import only from files that actually exist in this repo (page "
        "objects under `pages/`, helpers you can see). Fix the import path or "
        "remove the import — never invent a module.",
    ),
    (
        "removed_method",
        "removed method error",
        ("- METHOD REMOVED FROM A COMMITTED PAGE OBJECT: the page object below is "
         "already on main and other stories' step definitions call its methods. "
         "Keep EVERY existing method with exactly its current parameters, and "
         "only ADD the new methods this story needs. A new parameter on an "
         "existing method must go last and have a default."),
    ),
    (
        "method_resolution",
        "method resolution error",
        "- UNKNOWN PAGE METHOD: you called a method that does not exist on the "
        "page-object class. Call ONLY methods shown in the page inventory / the "
        "sibling page-object signatures above. If the behaviour is genuinely "
        "missing, add the method to the page object rather than calling a name "
        "that isn't there.",
    ),
    (
        "filename_consistency",
        "filename consistency error",
        "- FILENAME MISMATCH: the step-def file references a feature/module name "
        "that doesn't line up with its filename. Make the feature name and the "
        "`test_<flow>.py` filename consistent, per the naming convention.",
    ),
    (
        "gherkin_structure",
        "gherkin structure error",
        "- MALFORMED GHERKIN: a step in the feature file is not well-formed "
        "(keyword/indentation). Emit only valid `Given/When/Then/And/But` steps "
        "with correct indentation.",
    ),
    (
        "step_coverage",
        "step coverage error",
        "- MISSING STEP DEFINITION: every Gherkin step in the feature file needs "
        "a matching `@given/@when/@then` decorator (And/But inherit the previous "
        "keyword). Add a decorated function for each step listed below. Use "
        "`parsers.parse()` for parameterized steps and a plain string otherwise.",
    ),
]


# Fallback hint for any error whose class we don't recognise.
_ERROR_TYPE_FALLBACK = (
    "- Address the validator message below exactly as stated; output a "
    "complete, working file."
)


def _classify_error(error: str) -> str:
    """Return the error-class label for a single validator error string."""
    low = error.lower()
    for label, needle, _hint in _ERROR_TYPE_RULES:
        if needle in low:
            return label
    return "other"


def _build_error_type_guidance(errors: list[str]) -> str:
    """Build a de-duplicated, type-specific repair instruction block for exactly
    the error classes present in `errors` (backlog 2.3).

    Only the hints for classes that actually appear are included, in the fixed
    order of `_ERROR_TYPE_RULES`, so the LLM sees a focused directive per real
    failure rather than a generic catch-all. Returns the fallback hint if no
    class is recognised, and "" for an empty error list.
    """
    if not errors:
        return ""
    present = {_classify_error(e) for e in errors}
    hints = [hint for label, _needle, hint in _ERROR_TYPE_RULES if label in present]
    if not hints:
        return _ERROR_TYPE_FALLBACK
    if "other" in present:
        hints.append(_ERROR_TYPE_FALLBACK)
    return "\n".join(hints)


_MAX_FEEDBACK_CHARS = 900


def _trim_error(error: str) -> str:
    """Shorten one validator error WITHOUT destroying it.

    This replaced `error.split(":", 2)[-1].strip()[:150]`, which was written
    for a single error shape and silently mangled every other one. A selector
    error reads:

        Selector inventory error in 'pages/x_page.py': class XPage calls
        self.sel('a_key'), but 'a_key' is not an element on inventory page
        'x'. Available keys: <eleven names>. Do not invent the key - ...

    Two colons in, the split lands after "Available keys", so `[-1]` is the
    KEY LIST and nothing else. Truncated at 150 characters it arrived as a
    fragment beginning mid-sentence and ending mid-word, naming neither the
    file, nor the offending key, nor what was wrong with it. That fragment
    was the entire repair instruction. The model changed nothing, twice, and
    the run was abandoned as unrepairable.

    The repair message is the voice with the LAST WORD - it is what the model
    reads after a rejection - so it is the one place a summary must not lose
    the answer. Keep the head, not the tail; cut at a sentence boundary; and
    give it room. Nine hundred characters costs a rounding error in tokens
    against a failed story.
    """
    text = " ".join((error or "").split())
    if len(text) <= _MAX_FEEDBACK_CHARS:
        return text
    cut = text[:_MAX_FEEDBACK_CHARS]
    boundary = max(cut.rfind(". "), cut.rfind("; "))
    if boundary > _MAX_FEEDBACK_CHARS // 2:
        cut = cut[:boundary + 1]
    return cut.rstrip() + " [...]"


def _summarize_validator_feedback(errors: list[str]) -> str:
    """Compact validator errors into a prompt-friendly summary.

    Two regimes, and which one applies depends on how MANY errors there are.

    With a handful, the model gets each error WHOLE. With dozens - a step-def
    file that missed a whole feature - it gets the first few plus a count, so
    it sees the pattern instead of drowning in repetition.

    The phrase-only extraction used to apply to every count, and that lost a
    story. One coverage error became thirty-four characters:

        - When I am on the listing page

    No statement of what was wrong with it. The model had already written a
    decorator carrying that exact text - under the wrong KEYWORD - so it read
    the feedback, found the phrase in its own file, and correctly changed
    nothing. The repair loop then abandoned the story for "changing nothing".

    Everything the model needed was in the error it never saw: `has no
    matching @when() decorator`. Brevity is only worth buying when there is
    repetition to cut; with one error there is nothing to save and everything
    to lose.

    This is app-agnostic — operates only on the validator's own
    error strings, no project-specific knowledge.
    """
    # The phrase alone, for the many-errors regime where the pattern is the
    # message and each line is one more instance of it.
    step_phrase_pattern = re.compile(r"feature step `([^`]+)`")

    def _phrase_only(err: str) -> str:
        match = step_phrase_pattern.search(err)
        return match.group(1) if match else _trim_error(err)

    if len(errors) <= _MAX_FEEDBACK_ERRORS_VERBATIM:
        # Few enough to read. Send them whole - the keyword, the file and the
        # consequence are all in there, and any of them may be the fix.
        return "\n".join(f"  - {_trim_error(err)}" for err in errors)

    # MANY ERRORS: is it ONE problem repeated, or several different ones?
    #
    # The compaction above assumed the former - "the pattern is the message
    # and each line is one more instance of it" - and appended a tail naming
    # the single remedy that pattern needs. That holds only while every error
    # IS the same kind.
    #
    # A repair arrived with 18: eleven steps missing a decorator, and seven
    # step definitions that were defined and unused. Opposite remedies - add
    # these, delete those. All 18 were flattened to bare phrases, the first
    # eight sent, and the tail told the model that every error meant a
    # decorator was MISSING and it should write more. None of the seven
    # "delete this" errors reached it at all. So it added decorators, which
    # created more unused ones, and the next attempt looked the same. The
    # feedback was not merely lossy, it pointed the wrong way.
    #
    # So homogeneity is checked rather than assumed. One class keeps the old
    # behaviour exactly - it was right for what it was built for. Several
    # classes get whole errors dealt round-robin, so no class can be crowded
    # out by a noisier one, and a tail that counts each class instead of
    # prescribing one fix.
    by_class: dict = {}
    for err in errors:
        match = re.match(r"\s*([A-Za-z][A-Za-z \-]*?error)\s+in\s+'", err or "")
        key = match.group(1).lower() if match else "other"
        by_class.setdefault(key, []).append(err)

    if len(by_class) == 1:
        extracted: list[str] = [_phrase_only(err) for err in errors]
        head = "\n".join(
            f"  - {phrase}" for phrase in extracted[:_MAX_FEEDBACK_ERRORS_VERBATIM]
        )
        remaining = len(extracted) - _MAX_FEEDBACK_ERRORS_VERBATIM
        return (
            f"{head}\n"
            f"  ... and {remaining} more similar error(s). The pattern is the "
            f"same: each Gherkin step in the feature file needs a matching "
            f"decorator. Re-read the feature file and write a decorator for "
            f"every Given / When / Then / And / But line."
        )

    # Round-robin so every class is represented before any class gets a
    # second slot. A class that happens to be listed first cannot use up the
    # budget and silence the others.
    picked: list = []
    shown: dict = {key: 0 for key in by_class}
    while len(picked) < _MAX_FEEDBACK_ERRORS_VERBATIM:
        progressed = False
        for key, group in by_class.items():
            if shown[key] < len(group) and len(picked) < _MAX_FEEDBACK_ERRORS_VERBATIM:
                picked.append(group[shown[key]])
                shown[key] += 1
                progressed = True
        if not progressed:
            break

    head = "\n".join(f"  - {_trim_error(err)}" for err in picked)
    hidden = [
        f"{len(group) - shown[key]} more {key}"
        for key, group in by_class.items() if len(group) - shown[key] > 0
    ]
    tail = (
        f"\n  ... and {', '.join(hidden)}." if hidden else ""
    )
    return (
        f"{head}{tail}\n"
        f"  These are {len(by_class)} DIFFERENT kinds of problem and their "
        f"fixes are different - one may ask you to add something and another "
        f"to remove something. Read each line above and satisfy every kind, "
        f"not only the first. Fixing one kind while ignoring another leaves "
        f"the file failing on the next attempt."
    )


def _previous_attempt_worth_showing(path: str, content: str) -> bool:
    """Whether a repair is shown the file as it stands.

    A feature file is not Python, so `_looks_like_useful_python` always hid it
    and every repair of a feature file regenerated it from nothing - with new
    marker hashes and owners, which the review fix then had to refuse (#258).
    A feature file that reads as Gherkin is shown, like a parseable .py file."""
    if path.endswith(".feature"):
        return bool(content) and "Feature:" in content and "Scenario" in content
    return _looks_like_useful_python(content)


def _looks_like_useful_python(content: str) -> bool:
    """Quick check: does this look like real, parseable Python code?

    Returns False if content is too short, doesn't have any decorators
    suggesting it's a step def, or fails to parse at all. Used to decide
    whether to show a previous attempt to the LLM (broken prior attempts
    confuse it more than they help).
    """
    if not content or len(content) < _DEGRADED_OUTPUT_CHAR_THRESHOLD:
        return False
    if "@given" not in content and "@when" not in content and "@then" not in content:
        # Probably not a step def file at all — could be a page object,
        # which we don't want to gate on this. Just check it parses.
        pass
    try:
        ast.parse(content)
    except SyntaxError:
        return False
    return True


def _content_is_wellformed(content: str, file_path: str = "") -> bool:
    """Is this content valid FOR ITS OWN FORMAT?

    WHY THE PATH IS A PARAMETER NOW
        This was `ast.parse(content)` for everything the repair loop touched,
        which was correct for as long as everything it touched was Python.
        The moment a validator started routing errors to a `.feature` file,
        the loop regenerated Gherkin and asked Python's parser to approve it.
        No feature file has ever parsed as Python or ever will, so a perfectly
        good regeneration was declared degraded and the WHOLE repair loop
        aborted - on the first attempt, before the step definition it was
        supposed to fix downstream had a turn.

        The check had simply never seen a non-Python file, because the routing
        that produces one had itself never worked.

    Unknown extensions get the length check only. Guessing a grammar for a
    format this function does not know is how it went wrong the first time.
    """
    if not content or len(content) < _DEGRADED_OUTPUT_CHAR_THRESHOLD:
        return False

    suffix = (file_path or "").rsplit(".", 1)[-1].lower() if "." in (file_path or "") else ""

    if suffix == "feature":
        # Gherkin: a feature file that still declares a Feature and at least
        # one Scenario is structurally intact. Anything finer belongs to the
        # feature-structure validator, which runs on it anyway.
        text = content.lstrip()
        return "Feature:" in text and ("Scenario:" in text
                                       or "Scenario Outline:" in text)

    if suffix in {"py", ""}:
        try:
            ast.parse(content)
        except SyntaxError:
            return False
        return True

    return True


def _is_degraded_regeneration(new_content: str, prior_content: str,
                              file_path: str = "") -> bool:
    """Detect if a regeneration produced clearly worse output than before.

    Signals of degradation:
      - New content is malformed FOR ITS OWN FORMAT (LLM gave up mid-output)
      - New content is dramatically smaller than prior (truncated stub)

    Used to abort the repair loop early instead of compounding garbage
    on garbage. App-agnostic — looks only at the output itself.
    """
    if not new_content or len(new_content) < _DEGRADED_OUTPUT_CHAR_THRESHOLD:
        return True

    if not _content_is_wellformed(new_content, file_path):
        return True

    # If new content is less than 30% the size of the prior real attempt,
    # that's a strong signal the LLM is producing fragments
    if (
        prior_content
        and _content_is_wellformed(prior_content, file_path)
        and len(new_content) < 0.3 * len(prior_content)
    ):
        return True

    return False


def _holds_scenarios_of_others(content: str, story_id: str, own_keys: set) -> bool:
    """True when a feature file holds a scenario this story does not own: a
    marker naming another owner, a marked test case not this story's (no
    owner recorded), or an unmarked scenario (nobody's to drop)."""
    story = (story_id or "").upper()
    _header, blocks = parse_feature_file(content)
    for block in blocks:
        if block.kind != "scenario":
            continue
        if not block.jira_key:
            return True
        owner = (getattr(block, "owner", None) or "").upper()
        if owner:
            if owner != story:
                return True
        elif block.jira_key.upper() not in own_keys:
            return True
    return False


class GateFailure(ValueError):
    """The final gate refused the batch. A ValueError, as every gate refusal
    always was, carrying the errors that remain so run() can tell the person
    which rules the story could not satisfy (core.blocked)."""

    def __init__(self, message: str, errors=None):
        super().__init__(message)
        self.errors = list(errors or [])


class SpliceNeedsPageMethods(GateFailure):
    """A change story's splice still needs page-object methods after the run
    wrote its page objects: the steps named in `needs`, for `step_defs_path`.
    run() routes it back to the page-object repair once (the splice runs
    after the repair loop, so nothing else could add them)."""

    def __init__(self, message: str, errors=None, needs=(), step_defs_path: str = ""):
        super().__init__(message, errors)
        self.needs = list(needs)
        self.step_defs_path = step_defs_path


_REFUSED_FILE_CHARS = 20000


# The one light call that drafts a reserved page object's missing method (E289).
# The light model reasons before it answers, from the same output budget: on
# 2 Dec 2026 a call capped at 4,000 tokens spent them on reasoning and was cut
# 920 characters into its answer, so no method was drafted. The budget is
# Agent 1's for the same reason (agents/agent1_impact.py): a base for the
# reasoning, plus room per method, within the model's ceiling.
_RESERVED_METHOD_BASE_TOKENS = 12288


_RESERVED_METHOD_PER_METHOD_TOKENS = 2048


_RESERVED_METHOD_MAX_TOKENS = 32768


def _reserved_method_output_budget(methods: int) -> int:
    return min(_RESERVED_METHOD_MAX_TOKENS, _RESERVED_METHOD_BASE_TOKENS
               + _RESERVED_METHOD_PER_METHOD_TOKENS * max(1, int(methods or 0)))


def show_refused_files(generated_files) -> None:
    """Print each file the final gate refused, folded in the run log.

    The errors name a file and a line, but the file itself was never kept: a
    refused page object (4 Nov 2026, a page the inventory lacked) could not be
    read afterwards, so why its methods were missing stayed a guess. The run
    has already paid for the files; the log keeps them for the person."""
    for f in generated_files or []:
        content = getattr(f, "content", "") or ""
        if len(content) > _REFUSED_FILE_CHARS:
            content = content[:_REFUSED_FILE_CHARS] + "\n... (cut)"
        # Generated text is not trusted: a line of it must never be read as a
        # workflow command, so commands are off while it prints.
        token = uuid.uuid4().hex
        print(f"::group::Refused by the final gate: {getattr(f, 'file_path', '?')}")
        print(f"::stop-commands::{token}")
        print(content)
        print(f"::{token}::")
        print("::endgroup::", flush=True)


def _group_validator_errors_by_file(
    validator_errors: list[str],
) -> dict[str, list[str]]:
    """Group validator error messages by the file they refer to.

    Validator errors follow the convention: `<error type> in '<file_path>':`
    so we extract the file path with a single regex that matches any error
    prefix. This works for:
      - `Step coverage error in '...':` (coverage validator)
      - `Import resolution error in '...':` (import validator)
      - any future validators that follow the same convention

    The line-number segment is optional: the selector validator reports
    `... error in '<path>' line 125:` so it can point at the offending call,
    and without tolerating that the error matched nothing, was dropped here,
    and the file never got a repair attempt (PRJ-103, 31 Jul 2026).

    Returns: {file_path: [error_messages_for_that_file]}

    The FIRST `in '<path>'` names the file, whatever words precede it. The
    pattern used to require the literal word "error" before "in", so a rule
    worded `Row index used as a cell index in '<path>' line N:` or `Drifted
    step wording in '<path>':` was dropped here without a word: the file never
    got a repair attempt and the story failed at the final gate on a defect
    the loop was never shown (PRJ-111, 11 Oct 2026). Only the first quoted
    path counts, so a message that mentions a second file later - "(in
    '<feature>')" - is still routed to the file it is about.
    """
    grouped: dict[str, list[str]] = {}
    first_path = re.compile(r"^[^'\n]*?\bin '([^']+)'(?: line \d+)?:")
    conventional = re.compile(r"error in '([^']+)'(?: line \d+)?:")
    dropped = []
    for err in validator_errors:
        # The conventional form wins wherever it appears, exactly as before;
        # the first-path form only rescues a rule worded without "error".
        match = conventional.search(str(err)) or first_path.search(str(err))
        if not match:
            dropped.append(err)
            continue
        path = match.group(1)
        grouped.setdefault(path, []).append(err)
    if dropped:
        # Not silent any more: final validation still raises these, but the
        # log now says they got no targeted repair, and why.
        logger.warning(
            "%d validator error(s) name no file in the `<rule> in '<path>':` "
            "form, so no repair can be targeted at them: %s",
            len(dropped), "; ".join(str(e)[:120] for e in dropped))
    return grouped


def _rules_persisting(before, after) -> list:
    """Rule names that fired both before and after a repair attempt.

    Keyed on the RULE, not the message, because the message carries the step
    text and the step text is exactly what a stuck model changes. Every error
    this project raises opens with `<Rule name> error in '<path>'`, so the
    rule is the text before " error in " (or before " in '" for a rule
    worded without the word "error").
    """
    def rules(errors):
        found = set()
        for error in errors or ():
            match = re.match(r"([^'\n]*?)\s+in '", str(error))
            if not match:
                continue
            head = match.group(1).strip()
            head = head.removesuffix(" error")
            if head and len(head) < 60:
                found.add(head)
        return found

    return sorted(rules(before) & rules(after))


def _not_converging_hint(persisting: list) -> str:
    """Say what a rule surviving several attempts usually means.

    A list of symptoms is what the gate already prints. What a reader needs
    is the reading: a rule that survives repeated rewording is one the
    generated code cannot satisfy, and that is nearly always because the TEST
    CASE asks for something this application cannot show. No amount of
    regeneration fixes that.
    """
    if not persisting:
        return ""
    return (
        f" {', '.join(persisting)} survived both. A rule that "
        f"outlives repeated rewording is one the code cannot satisfy: usually "
        f"the test case asks for something this application cannot show - an "
        f"exact count on state the app keeps between runs, or a flow the "
        f"inventory does not describe. Regenerating will not fix it. Check the "
        f"test case against the inventory, and if it cannot be automated as "
        f"written, say so on the Jira issue rather than relabelling the step "
        f"until the gate stops noticing."
    )


def _absence_claim_errors(generated_files: list, test_cases: list | None) -> list[str]:
    """validators.absence_claims.absence_claims_missing over this batch.

    Pairs each scenario with its test case by its `# JIRA:` marker. Before the
    markers are injected (inside the repair loop) the pairing is the one the
    marker injector itself would make, computed on a copy, so the same test
    case is judged against the same scenario at every stage.
    """
    if not test_cases:
        return []
    scenarios: dict = {}
    for gf in generated_files or []:
        path = getattr(gf, "file_path", "") or ""
        if not path.endswith(".feature"):
            continue
        content = getattr(gf, "content", "") or ""
        _h, blocks = parse_feature_file(content)
        if not any(b.jira_key for b in blocks if b.kind == "scenario"):
            try:
                _h, blocks = parse_feature_file(_inject_markers_into_feature(content, test_cases))
            except Exception as e:                                 # noqa: BLE001
                logger.warning("Absence-claim pairing skipped for %s: %s", path, e)
                continue
        for b in blocks:
            if b.kind == "scenario" and b.jira_key:
                scenarios.setdefault(b.jira_key, (path, b.text()))
    return absence_claims_missing(test_cases, scenarios)


_ROUTABLE = (re.compile(r"error in '([^']+)'(?: line \d+)?:"),
             re.compile(r"^[^'\n]*?\bin '([^']+)'(?: line \d+)?:"))


def _route_to_generated_file(errors: list, generated_files) -> list:
    """Make every repairable error name the file it is about, in the form the
    repair loop reads.

    The grouper routes an error by `<rule> in '<path>':`. An error worded any
    other way was dropped there: the model never saw it, and the story died at
    the final gate on feedback no repair was given (PRJ-187, 20 Oct 2026 -
    a rule worded `<path>: step ...`). A format convention per validator has
    failed more than once, so the routing is guaranteed here instead: an error
    already in the routable form is kept as it is; otherwise the generated
    file it names first is put in front of it. A message that names no
    generated file is left as it is - there is no file to repair, and the
    final gate still reports it.
    """
    paths = [f.file_path for f in generated_files or ()]
    routed = []
    for err in errors:
        text = str(err)
        if any(r.search(text) for r in _ROUTABLE):
            routed.append(text)
            continue
        named = sorted((text.find(p), -len(p), p) for p in paths if p and p in text)
        routed.append(f"Validator error in '{named[0][2]}': {text}" if named else text)
    return routed


_MISSING_METHOD = re.compile(
    r"Method resolution error in '[^']+': line \d+ calls `\w+\.(\w+)\(\)`, "
    r"but `(\w+)` does not define `\w+`")


def _methods_defined(content: str) -> set:
    """{(class name, method name)} a page-object file's classes define."""
    try:
        tree = ast.parse(content or "")
    except SyntaxError:
        return set()
    return {(node.name, item.name) for node in tree.body if isinstance(node, ast.ClassDef)
            for item in node.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))}


def _still_missing(errors: list, defined: set) -> list:
    """`errors` without the method-resolution items a page object repaired
    earlier in this attempt now answers.

    10 Nov 2026: a committed page object joined the batch and was repaired
    first, adding the six methods the steps call - but the step definitions'
    feedback, computed before that repair, still said the class "does not
    define" them and offered other names. The repair believed it, moved the
    calls to a reserved page object, and the story was refused as "not
    converging". Feedback is only true of the code it was computed on."""
    out = []
    for err in errors:
        hit = _MISSING_METHOD.search(str(err))
        if hit and (hit.group(2), hit.group(1)) in defined:
            continue
        out.append(err)
    return out


def _page_objects_first(grouped: dict) -> dict:
    """The repair order: page objects before the files that call them, so a
    step definition is repaired against the methods it can now call."""
    return dict(sorted(grouped.items(),
                       key=lambda kv: 0 if _normalize_path(kv[0]).startswith("pages/") else 1))


_NEED_ON_CLASS = re.compile(r"^\s*([A-Z][A-Za-z0-9_]*)\s*:\s*(.+)$", re.S)


def _need_target(need: str) -> tuple:
    """("Class", "check") from "Class: check", the writer's naming of the page
    object that shows it; (None, need) when it names none."""
    m = _NEED_ON_CLASS.match(need or "")
    return (m.group(1), m.group(2).strip()) if m else (None, (need or "").strip())


def _page_methods_written_in_run(gh, batch_files) -> list[str]:
    """`Class.method` for each public method a page object written in THIS
    run defines that its committed copy on main does not: what the run
    added for the story. Fails soft: unreadable main counts every method."""
    import ast as _ast
    out: list[str] = []
    for f in batch_files or []:
        path = getattr(f, "file_path", "") or ""
        content = getattr(f, "content", "") or ""
        if not (path.startswith("pages/") and path.endswith(".py") and content):
            continue
        try:
            committed = gh.get_file_content(path, branch="main") or ""
        except Exception:                                      # noqa: BLE001
            committed = ""

        def methods(text: str) -> set:
            try:
                tree = _ast.parse(text)
            except SyntaxError:
                return set()
            return {f"{c.name}.{n.name}" for c in _ast.walk(tree) if isinstance(c, _ast.ClassDef)
                    for n in c.body if isinstance(n, (_ast.FunctionDef, _ast.AsyncFunctionDef))
                    and not n.name.startswith("_")}
        out += sorted(methods(content) - methods(committed))
    return out
