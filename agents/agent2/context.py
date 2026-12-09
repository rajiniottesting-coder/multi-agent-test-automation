"""What the generation prompt is built from: prompts, test cases, the promised
values, the page objects on main and their siblings, file order, the cache
split and the authoritative steps.

Part of Agent 2 (Coder), moved out of agents/agent2_coder.py with no change
(P1-10); agent2_coder re-exports every name, so callers keep using it."""
from __future__ import annotations

import logging
from types import SimpleNamespace
import re
from pathlib import Path
from core import yaml_io
from core.schemas import GeneratedFile
from validators.gherkin_analyzer import _extract_feature_steps
from config.paths import PROMPTS_DIR, CONFIG_YAML

logger = logging.getLogger("agent2_coder")   # the same log name as before


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def load_prompt(prompt_file: str) -> str:
    return (PROMPTS_DIR / prompt_file).read_text(encoding="utf-8")


def load_test_cases_for_story(jira, story_key: str) -> list[dict]:
    """Delegate to the tracker adapter - no query language in agent code."""
    return jira.get_linked_test_cases(story_key)


def format_test_cases_for_prompt(test_cases: list[dict]) -> str:
    blocks = [
        f"## {tc['key']}: {tc['summary']}\n\n{tc['description']}\n"
        for tc in test_cases
    ]
    return "\n---\n".join(blocks)


def extract_code_from_response(response_text: str) -> str:
    """Extract code from a markdown response. Handles fenced and bare code.

    PRO QUIRK FIX (v12e): Pro occasionally emits doubled or tripled
    backtick fences — e.g., six backticks instead of three at fence
    boundaries. This happens when Pro's internal reasoning included
    nested code blocks and the final response over-escapes the fence.

    Concrete example from a real failed run (May 12 cron):
        Pro emitted: <6-backticks>gherkin\\n...content...<6-backticks>
        Expected:    <3-backticks>gherkin\\n...content...<3-backticks>

    Without normalization, the regex matches the FIRST three backticks
    against the immediately-adjacent SECOND three backticks, capturing
    an empty body and returning 1 char. We collapse any run of 4+
    backticks to exactly 3 before extraction.

    Safe because valid Gherkin / Python / Markdown / YAML / etc. never
    contains a run of 4 or more consecutive backticks at a fence boundary.
    """
    # Normalize over-escaped fences (Pro's six-backtick variant → three).
    normalized = re.sub(r"`{4,}", "```", response_text)

    pattern = r"```(?:\w+)?\n?(.*?)```"
    matches = re.findall(pattern, normalized, re.DOTALL)
    if matches:
        return matches[0].strip() + "\n"
    return normalized.strip() + "\n"


def load_agent_config(agent_key: str = "agent2_coder") -> dict:
    full_config = yaml_io.load_file(CONFIG_YAML)
    return full_config.get("agents", {}).get(agent_key, {})


def _build_promised_values_block(file_plan, already_generated) -> str:
    """The values this batch's feature sentences NAME, for the page objects.

    A Gherkin sentence like `... with quantity {n}` is a promise that the test
    checks a quantity. Something has to be able to READ one, and the only file
    that can offer it is a page object - written after the feature and before
    the step definitions that will need it.

    Returns "" when there is no feature file in the batch, which is the normal
    case for a story extending existing coverage.
    """
    feature = next(
        (f for f in (already_generated or [])
         if (getattr(f, "file_path", "") or "").endswith(".feature")),
        None,
    )
    if feature is None:
        return ""

    try:
        from validators.gherkin_analyzer import _extract_feature_steps
        steps = _extract_feature_steps(getattr(feature, "content", "") or "")
    except Exception:                                     # noqa: BLE001
        return ""

    named: list = []
    for _keyword, phrase in steps:
        for placeholder in re.findall(r"[<{]([\w ]+)[>}]", phrase):
            if placeholder not in named:
                named.append(placeholder)
        for quoted in re.findall(r'"([^"]{1,40})"', phrase):
            label = quoted.strip()
            if label and label not in named:
                named.append(label)

    lines = [
        "",
        "## What the feature file in this batch promises",
        "",
        "These scenarios are already written and are AUTHORITATIVE. The step",
        "definitions come after you and can only call methods you provide -",
        "they cannot add one, and they cannot reword a sentence.",
        "",
    ]
    for _keyword, phrase in steps:
        lines.append(f"  - {phrase}")
    if named:
        lines += [
            "",
            "Values these sentences name: " + ", ".join(repr(n) for n in named[:20]),
        ]
    lines += [
        "",
        "For every value a sentence names, one of this batch's page objects",
        "must expose a way to READ it. A sentence promising a quantity needs a",
        "quantity reader; a sentence promising a count needs a count reader.",
        "Leave one out and the step definition has nothing legal to call.",
        "",
    ]
    return "\n".join(lines)


def _existing_page_objects_on_main(gh, plan_paths: set[str],
                                   branch: str | None = None) -> list:
    """Page objects already committed, as pseudo-GeneratedFile records.

    Why this exists:
        `_build_sibling_page_object_context` only ever saw files generated in
        the SAME run, so a story that reuses a page object from an earlier
        story got no ground truth about its methods and the model invented
        names. That is the gap `key_methods` was filling by hand - a
        specification written before the code existed, which then had to be
        kept in step with it.

        The page object on disk IS the contract. Reading it removes the
        duplicate source of truth: fix the code and the constraint follows.

    Fails soft in every direction. A missing file, an unreadable repo, an
    unparseable module - each yields nothing rather than raising, because a
    thinner prompt is a far better outcome than a failed story.
    """
    # Read the STORY'S OWN BRANCH first where one exists, falling back to main.
    # A re-run - a fix pushed onto an open PR, or `ai-update` on a story already
    # coded - must see the methods that run wrote, not the older ones on main,
    # or it renames its own work. Cross-branch redundancy is a different problem
    # and is caught by validate_no_duplicate_page_object_methods at the gate.
    out = []
    branches = [b for b in (branch, "main") if b]
    paths, source = [], None
    for candidate in branches:
        try:
            found = gh.list_files_in_directory("pages", branch=candidate)
        except Exception:                                 # noqa: BLE001
            continue
        if found:
            paths, source = found, candidate
            break
    if not paths:
        logger.debug("Could not list pages/ on %s; no existing-page context.",
                     " or ".join(branches))
        return out

    for path in paths or []:
        if not path.endswith("_page.py") or path.endswith("base_page.py"):
            continue
        if path in plan_paths:
            continue        # being written this run - the batch copy wins
        try:
            content = gh.get_file_content(path, branch=source)
        except Exception:                                 # noqa: BLE001
            # Present in the listing but unreadable on this branch - fall back
            # to main rather than losing the file's context entirely.
            try:
                content = gh.get_file_content(path, branch="main")
            except Exception:                             # noqa: BLE001
                continue
        if content:
            out.append(SimpleNamespace(file_path=path, content=content))
    return out


def _build_sibling_page_object_context(
    already_generated: list[GeneratedFile],
) -> str:
    """Build a method-signature summary of page-object files already generated
    in this batch.

    Why this exists (Hotfix v5):
        When the LLM generates `inventory_page.py` and `test_logout.py` in
        the same Agent 2 run, it tends to "forget" the exact method names
        it used in the page object by the time it writes the step def.
        Result: AttributeError at test time (e.g., page object defines
        `click_logout()` but step def calls `click_logout_link()`).

        Injecting the actual method signatures from already-generated
        sibling files into the step-def prompt gives the LLM ground truth
        to copy from instead of guessing.

    This is a PREVENTION mechanism. The method_resolution_validator is
    the DETECTION safety net that catches what the prompt misses.

    Args:
        already_generated: GeneratedFile objects produced earlier in this
            batch. Page-object files are extracted; everything else
            ignored.

    Returns:
        A markdown block summarizing each page-object class's method
        signatures. Empty string if no page objects are in the batch yet.
    """
    import ast as _ast

    page_objects: list[tuple[str, str, list[str]]] = []
    for f in already_generated:
        path = getattr(f, "file_path", "")
        content = getattr(f, "content", "")
        if not path.startswith("pages/") or not path.endswith(".py"):
            continue
        if not content:
            continue
        try:
            tree = _ast.parse(content)
        except SyntaxError:
            continue
        for node in _ast.walk(tree):
            if not isinstance(node, _ast.ClassDef):
                continue
            method_sigs: list[str] = []
            for item in node.body:
                if isinstance(item, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                    if item.name.startswith("_"):
                        continue
                    # Build a simple signature string
                    args = [a.arg for a in item.args.args if a.arg != "self"]
                    sig = f"{item.name}({', '.join(args)})"
                    method_sigs.append(sig)
            if method_sigs:
                page_objects.append((node.name, path, method_sigs))

    if not page_objects:
        return ""

    lines = [
        "# Page Object Methods Available in This Batch (USE THESE EXACT NAMES)",
        "",
        "The following page-object classes were generated earlier in this run.",
        "If your step definitions call methods on these classes, you MUST use",
        "the EXACT method names listed below. Do not invent variations.",
        "",
    ]
    for class_name, path, sigs in page_objects:
        lines.append(f"## `{class_name}` (in `{path}`)")
        lines.append("```python")
        for sig in sigs:
            lines.append(f"    def {sig}: ...")
        lines.append("```")
        lines.append("")

    return "\n".join(lines)


def _sort_files_for_generation(
    files_to_create: list,
) -> list:
    """Return file plans reordered so page objects come BEFORE step
    definitions.

    Why: when generating step-def files, the prompt can include the
    actual method signatures from page-object files already generated
    in this batch (see `_build_sibling_page_object_context`). For that
    to work, the page objects need to be generated first.

    Order within each group is preserved so that any plan-encoded
    intent (e.g., "feature first, then steps") still applies within
    its category.

    Order:
        1. feature files
        2. page_object files
        3. step_definitions files
        4. everything else
    """
    order = {"feature": 0, "page_object": 1, "step_definitions": 2, "other": 3}
    return sorted(
        files_to_create,
        key=lambda fp: (order.get(getattr(fp, "file_type", "other"), 3), 0),
    )


_CACHE_MARKER = "<!-- ===== CACHE BREAKPOINT: everything below is static ===== -->"


# Newline used when assembling prompt blocks in this module.
NL_JOIN = "\n"


# Providers will not cache a prefix below roughly 1,024 tokens. Caching a
# shorter span is worse than not caching: the write premium is charged and no
# read ever hits. ~4 chars/token, with headroom.
_MIN_CACHEABLE_CHARS = 4500


# Every placeholder generate_file_content substitutes. None may appear below
# the marker: a substituted value there would change the cached prefix on
# every call, so each call would pay the cache-WRITE premium and no read would
# ever hit - strictly worse than not caching. Checked at runtime and by a test.
_SUBSTITUTED_PLACEHOLDERS = (
    "{app_name}", "{file_path}", "{file_type}", "{file_purpose}",
    "{feature_name}", "{existing_file_block}", "{validator_feedback_block}",
    "{sibling_page_objects_block}", "{base_page_helpers_block}",
    "{authoritative_steps_block}",
    "{reference_feature_path}", "{reference_step_def_path}",
    "{reference_page_object_path}", "{reference_feature_content}",
    "{reference_step_def_content}", "{reference_page_object_content}",
    "{page_inventory_json}", "{test_cases_text}",
    "{starting_state_block}",
)


def _split_prompt_for_cache(template: str) -> tuple:
    """Split the generate template into (variable_part, static_part).

    Degrades to (template, "") - the exact pre-caching behaviour - when the
    marker is missing or when a substituted placeholder has leaked below it.
    Caching is an optimisation; it must never be why a run fails.
    """
    if _CACHE_MARKER not in template:
        return template, ""
    variable_part, static_part = template.split(_CACHE_MARKER, 1)
    if len(static_part) < _MIN_CACHEABLE_CHARS:
        logger.warning(
            "Prompt cache disabled: only %d chars below the cache marker, "
            "under the ~%d providers require to cache a prefix at all. "
            "A shorter prefix pays the cache-WRITE premium and never reads "
            "back. Move the marker up.",
            len(static_part), _MIN_CACHEABLE_CHARS,
        )
        return template, ""
    leaked = [p for p in _SUBSTITUTED_PLACEHOLDERS if p in static_part]
    if leaked:
        logger.warning(
            "Prompt cache disabled: %s found BELOW the cache marker in "
            "agent2_coder_generate.md. A substituted value there changes the "
            "cached prefix every call, which costs more than no caching. "
            "Move it above the marker.",
            ", ".join(leaked),
        )
        return template, ""
    return variable_part, static_part


def _build_authoritative_steps_block(file_plan, already_generated) -> str:
    """Authoritative step list for a step-def file, from the batch's feature.

    WHY THIS EXISTS:
        The feature file and its step-def file are generated in SEPARATE LLM
        calls, and the step-def call previously received only the raw test
        cases - not the feature file generated moments earlier. The model
        re-derived every Gherkin phrase independently, and each wording
        difference between the two derivations became a coverage error plus
        an unused-step error. Observed live: 25-27 validator errors on the
        FIRST attempt, all of one class, before any repair had run.

        This mirrors Hotfix v5, which injects sibling page-object method
        signatures for exactly the same reason (cross-file naming drift).

    THE GUARANTEE:
        Steps are extracted with _extract_feature_steps - the SAME function
        validate_step_definitions_complete uses. What the model is told to
        implement and what the validator will demand are therefore the same
        set by construction, not by hope.

    Pairing: features/X.feature for tests/step_defs/test_X.py, matching the
    validators' stem convention. Fallback: if the batch generated exactly one
    feature file, it is the pair regardless of stem. Zero features, or
    several with no stem match, returns '' - guessing would inject the wrong
    contract, which is worse than none.
    """
    if getattr(file_plan, "file_type", "") != "step_definitions":
        return ""
    features = [
        f for f in (already_generated or [])
        if f.file_path.endswith(".feature")
    ]
    if not features:
        return ""
    stem = Path(file_plan.file_path).stem
    want = stem[5:] if stem.startswith("test_") else stem
    paired = [f for f in features if Path(f.file_path).stem == want]
    if not paired and len(features) == 1:
        paired = features
    if len(paired) != 1:
        return ""
    feature = paired[0]
    steps = _extract_feature_steps(feature.content)
    if not steps:
        return ""
    # De-duplicate on (KEYWORD, phrase), not phrase alone.
    #
    # Keying on the phrase dropped the second keyword silently. A feature
    # using one phrase as both a Given and a When produced a list containing
    # only the first, and this block tells the model the list is EXACTLY the
    # steps and that it must not write decorators for anything absent from
    # it. So the model was forbidden from writing the very step the coverage
    # validator then demanded, and four repair attempts could not resolve a
    # contradiction between the instruction and the gate.
    #
    # The comment it replaces - "one decorator serves every occurrence" - is
    # true of repeated occurrences under the SAME keyword and false across
    # keywords: pytest-bdd matches on keyword and text together, so a @given
    # does not satisfy a When step.
    #
    # The same mistake was fixed in the generation prompt's own final
    # checklist. This block is the stronger of the two, because it forbids
    # adding what it omits.
    seen: set = set()
    lines: list = []
    for keyword, phrase in steps:
        key = phrase.strip()
        if not key or (keyword, key) in seen:
            continue                # same keyword AND text: one decorator serves both
        seen.add((keyword, key))
        lines.append(f"  {len(seen)}. [{keyword}] {phrase}")
    if not lines:
        return ""
    return NL_JOIN.join([
        "## AUTHORITATIVE STEP LIST (from the feature file in this batch)",
        "",
        f"`{feature.file_path}` was generated moments ago and contains EXACTLY",
        "these unique steps:",
        "",
        *lines,
        "",
        "HARD REQUIREMENTS for this step-definitions file:",
        "1. Write EXACTLY ONE decorator for each listed [KEYWORD] + phrase",
        "   PAIR. A phrase listed under two keywords needs BOTH decorators -",
        "   stack them on one function:",
        "",
        "       @given(\"...\")",
        "       @when(\"...\")",
        "       def step(...):",
        "",
        "   That is correct pytest-bdd and both scenarios pass. Copy the",
        "   phrase VERBATIM, or use a parsers.parse/parsers.re pattern that",
        "   matches it exactly (for steps containing quoted values).",
        "2. Do NOT invent decorators for phrases that are not in this list.",
        "3. Do NOT rephrase, reorder words, add or drop articles, or change",
        "   tense. The list above is the contract the validators will check",
        "   this file against - any deviation is a guaranteed validation",
        "   failure.",
    ])
