"""
Agent 1 — Test Designer.

Role:
    The Test Designer reads a user story (requirement) from Jira, uses an LLM to
    derive comprehensive manual test cases (positive, negative, edge cases),
    and creates them as linked "Test Case" issues in Jira.

Position in pipeline:
    [Agent 1: Test Designer] → Agent 2: Coder → Agent 3: Reviewer → Agent 4: Runner → Agent 5: Reporter

Inputs:
    - A Jira story key (manual mode), OR
    - All stories matching the config-driven selection rule (scan mode).

Outputs:
    - Jira "Test Case" issues, linked to the parent story.
    - Idempotency marker: parent story tagged with 'ai-processed'.

Usage:
    # Dev mode — process one specific story
    python -m agents.agent1_analyst --story PROJ-123 --dry-run
    python -m agents.agent1_analyst --story PROJ-123

    # Production mode — process all stories matching config criteria
    python -m agents.agent1_analyst --scan --dry-run
    python -m agents.agent1_analyst --scan

FULL FLAG REFERENCE
-------------------
Every flag, its default and its purpose:

    python -m agents.agent1_analyst --help

That is the authoritative list - this docstring shows only the common
cases. --help also carries copy-pasteable examples.
"""
import argparse
import logging
import sys
from core import yaml_io

# Started with `python -m agents.agent1_analyst`, this file is __main__; the
# prompt regression replay (scripts/prompt_regression.py) imports it by name
# and must get this module, not a second copy (see
# tests/unit/test_entry_module_single_copy.py).
if __name__ == "__main__":
    sys.modules.setdefault("agents.agent1_analyst", sys.modules[__name__])

from core.app_context import AppContext
from integrations.tracker import get_tracker
from core.board_status import move_card_for_label
from core.llm_client import LLMClient
from core.schemas import TestCaseList
from config import (
    tracker_env_vars,
    model_env_vars,
    validate_required_env,
)
from config.paths import APP_CONTEXT_DIR, PROMPTS_DIR, CONFIG_YAML

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("agent1_analyst")


# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────
def load_prompt(prompt_file: str = "agent1_analyst.md") -> str:
    """Load the agent's prompt template from disk."""
    return (PROMPTS_DIR / prompt_file).read_text(encoding="utf-8")


def load_app_context_block(components: list[str] | None = None) -> str:
    """Load the app-specific context injected into the analyst's prompt.

    Two layouts, chosen automatically from the filesystem:

    1. **Single file (default, unchanged).** `prompts/app_context.md`. Used
       whenever the module folder below does not exist.
    2. **Module-wise (backlog 2.1).** If `prompts/app_context/` exists, inject
       `core.md` (always) plus one `<component>.md` per Jira Component on the
       story. Focuses Agent 1's prompt on the relevant module for a large app.
       Matching is case/space/hyphen-insensitive ("User Management" ->
       user_management.md). A story with NO components, or a component with no
       matching file, injects ALL modules — a safe default that never silently
       drops context.

    Args:
        components: Jira Component names on the story (from get_story). None/[]
            -> inject everything (safe default).

    Returns an empty string if no context is found at all.
    """
    folder = APP_CONTEXT_DIR            # the project's notes (QA_PROJECT_ROOT)

    if not folder.is_dir():
        path = folder.parent / "app_context.md"
        if not path.exists():
            logger.warning(
                "prompts/app_context.md not found — Agent 1 will run with the "
                "generic prompt only. Create this file (or a prompts/app_context/ "
                "folder) to add app-specific context so the analyst produces more "
                "concrete test cases."
            )
            return ""
        return path.read_text(encoding="utf-8")

    # One selection rule for every reader of the modules (core.app_context).
    from core.app_context import select_note_modules
    blocks: list[str] = [p.read_text(encoding="utf-8")
                         for p in select_note_modules(folder, components)]

    if not blocks:
        logger.warning(
            "prompts/app_context/ exists but contains no readable .md files — "
            "Agent 1 will run with the generic prompt only."
        )
        return ""

    return "\n\n".join(blocks)


def _impacted_test_cases(jira, story_id: str) -> list:
    """Approved impacted test cases of the story, [] for an ordinary story.

    A lookup failure (a Jira without the Impacts link type, say) must not
    stop Agent 1's normal work while Agent 0 is switched off, so it is
    logged and treated as "none". With Agent 0 on, it is raised: drafting
    from scratch a story that should revise existing tests would duplicate them.
    """
    try:
        return jira.get_impacted_test_cases(story_id)
    except Exception as e:                                     # noqa: BLE001
        from core.impact_settings import impact_settings
        if impact_settings()["enabled"]:
            raise
        logger.warning(f"Impacted test case lookup failed for {story_id} "
                       f"({type(e).__name__}: {e}); Agent 0 is off - normal mode.")
        return []


def load_agent_config(agent_key: str = "agent1_analyst") -> dict:
    """Load this agent's config section from config.yaml."""
    full_config = yaml_io.load_file(CONFIG_YAML)
    return full_config.get("agents", {}).get(agent_key, {})


# ─────────────────────────────────────────────────────────────
# Core agent workflow (Read → Reason → Act → Return)
# ─────────────────────────────────────────────────────────────
def _draft_test_cases(llm, user_prompt: str, criteria=None, existing=()) -> TestCaseList:
    """Draft, check against core.test_case_rules, send back once, then stop.

    `criteria` are the story's acceptance criteria (core.acceptance_coverage):
    the draft must also carry a coverage map that accounts for each of them,
    with a step asserting absence for anything the story removes or replaces.

    The draft used to go straight into the tracker, so a test case that leaned
    on another one, or claimed an absolute count on a page that keeps state
    between runs, reached human approval and failed later in code generation or
    in the browser. A draft that still breaks a rule after one correction raises
    BEFORE any test case is created, so nothing partial is written.
    """
    from core.acceptance_coverage import coverage_problems, index_cases
    from core.test_case_rules import (
        DraftRejected,
        draft_problems,
        load_persistent_pages,
        load_shared_accounts,
        rejection_note,
    )

    def check(d) -> list:
        return (draft_problems(d.test_cases, persistent, accounts)
                + coverage_problems(criteria or [], list(getattr(d, "coverage", None) or []),
                                    index_cases([], d.test_cases, existing))
                + repeats_of_existing(d.test_cases, existing))

    system ="You are a meticulous, expert QA test analyst."
    persistent = load_persistent_pages()
    accounts = load_shared_accounts()
    draft: TestCaseList = llm.invoke_structured(
        system_prompt=system, user_prompt=user_prompt, output_schema=TestCaseList)
    problems = check(draft)
    if not problems:
        return draft
    logger.warning("Test case draft rejected, asking once more: %s", problems)
    draft = llm.invoke_structured(
        system_prompt=system, user_prompt=user_prompt + rejection_note(problems),
        output_schema=TestCaseList)
    problems = check(draft)
    if problems:
        raise DraftRejected("test case draft rejected twice; nothing was written: "
                         + "; ".join(problems))
    return draft


def _own_test_case_keys(jira, story_id: str) -> set:
    try:
        return {tc["key"] for tc in jira.get_linked_test_cases(story_id) or []}
    except Exception as e:                                         # noqa: BLE001
        logger.warning(f"{story_id}: own test cases not read ({e}).")
        return set()


def existing_scenario_titles(own_keys=None, owner: str | None = None,
                             files: set | None = None) -> set:
    """Every scenario title in the feature files, normalised as the impact-
    aware draft compares them (a leading [Type] tag dropped). A replay (C3)
    leaves out the story's own scenarios - by test case key, or by the
    marker's owner. `files` (X11): only the scenarios of these feature files
    (core.app_context.feature_files_in_scope); None - every file."""
    from agents.agent2_coder import build_marker_index, plain_test_case_title
    from config.paths import FEATURES_DIR
    from validators.gherkin_analyzer import normalize_scenario_name
    try:
        index = build_marker_index(FEATURES_DIR)
    except Exception as e:                                         # noqa: BLE001
        logger.warning(f"Could not read the existing scenarios ({e}); drafting without them.")
        return set()
    own = set(own_keys or ())
    titles = [e.title for e in index.by_key.values()
              if e.key not in own and not (owner and (e.owner or "").upper() == owner.upper())
              and (files is None or e.file in files)]
    titles += [t for f, t in index.unmarked if files is None or f in files]
    return {normalize_scenario_name(plain_test_case_title(t)) for t in titles if t}


def repeats_of_existing(test_cases, existing) -> list:
    """A drafted test case whose title IS an existing scenario's repeats it.
    (4 Nov 2026: a story's "works as before" criterion was drafted as a new
    test that copied an existing scenario step for step - the draft had never
    been shown the scenarios that exist.)"""
    from agents.agent2_coder import plain_test_case_title
    from validators.gherkin_analyzer import normalize_scenario_name
    taken = set(existing or ())
    return [f"new test case '{tc.title}' repeats an existing scenario; cite that scenario "
            "in `coverage` instead of drafting it again"
            for tc in test_cases
            if normalize_scenario_name(plain_test_case_title(tc.title)) in taken]


def inherit_throwaway(tracker, story: dict, key: str) -> bool:
    """A test case drafted for a throw-away story (the cleanup.delete_label
    label) is throw-away too, so the clean-up and the reports treat it as they
    treat its story (14 Dec 2026: every test case drafted for a validation
    story was labelled by hand). Best-effort; True when labelled."""
    from core.ops_settings import section
    throwaway = (section("cleanup").get("delete_label") or "").strip()
    if not throwaway or throwaway not in (story.get("labels") or []):
        return False
    try:
        tracker.add_label(key, throwaway)
        return True
    except Exception as e:                                         # noqa: BLE001
        logger.warning("%s not labelled %s: %s", key, throwaway, e)
        return False


def _coverage_lines(criteria, draft, existing=()) -> list[str]:
    """The draft's coverage map as readable lines, [] when it carries none."""
    from core.acceptance_coverage import index_cases, render_coverage
    coverage = list(getattr(draft, "coverage", None) or [])
    return (render_coverage(criteria, coverage, index_cases([], draft.test_cases, existing))
            if coverage else [])


def run(story_id: str, dry_run: bool = False, replay: bool = False) -> dict:
    """Process a single story end-to-end.

    replay (C3, scripts/prompt_regression.py; with dry_run): draft an already
    drafted story again to see what the current prompts make of it - its own
    test cases' scenarios are not counted as existing ones (they would all
    be "repeats"), and the result carries what the check reads."""
    logger.info(f"=== Agent 1 (Test Designer) starting for {story_id} (dry_run={dry_run}) ===")

    ctx = AppContext.load()
    logger.info(f"App under test: {ctx.name} ({ctx.base_url})")

    # 1. INPUT: fetch the story
    jira = get_tracker()

    # DUPLICATE GUARD. Test Cases are created in a LOOP and `ai-processed` is
    # added only afterwards, so three routes end in duplicates:
    #   - `--story` run twice by hand (there was no guard at all)
    #   - a crash mid-loop: some cases created, story unmarked, next tick
    #     recreates the WHOLE set
    #   - a story reset to ai-ready without deleting the previous cases
    #
    # Unlike Agent 2 - where an open PR proves every file was committed, because
    # the PR is opened AFTER the commit loop - a COUNT of linked Test Cases is
    # ambiguous on its own: 4 linked cases could be "4 of 4, finished" or
    # "4 of 6, died". The completion LABEL is what disambiguates, since it is
    # written after the loop for exactly the same reason the PR is:
    #
    #   label PRESENT + cases exist  -> previous run FINISHED
    #   label ABSENT  + cases exist  -> previous run was INTERRUPTED
    #
    # Either way we refuse and hand back to a human, but the message says which,
    # because the right remedy differs. Runs BEFORE the LLM call, so a repeat
    # costs two API calls instead of a full generation.
    #
    # Deliberately NOT auto-deleting: those issues may already be approved,
    # edited by a human, or referenced by an open PR. Removing them is a
    # judgement call that belongs to a person.
    existing = jira.count_linked_test_cases(story_id)
    if existing and not dry_run:
        agent_config = load_agent_config()
        completion_label = agent_config.get("completion_label", "ai-processed")
        try:
            labels = jira.get_story(story_id).get("labels", []) or []
        except Exception:
            labels = []
        finished = completion_label in labels

        if finished:
            logger.warning(
                f"{story_id} already has {existing} linked Test Case(s) and is "
                f"labelled '{completion_label}' - the previous run COMPLETED. "
                f"Nothing to do.\n"
                f"  To draft a fresh set, delete the existing Test Cases and "
                f"remove the '{completion_label}' label first."
            )
            status = "already_processed"
        else:
            logger.warning(
                f"{story_id} has {existing} linked Test Case(s) but NO "
                f"'{completion_label}' label - a previous run was INTERRUPTED "
                f"part-way through creating them, so that set is INCOMPLETE.\n"
                f"  Delete those {existing} partial Test Case(s) in the tracker and "
                f"re-run to get a clean, complete set.\n"
                f"  (Refusing to add more: appending to a partial set would mix "
                f"two drafts and leave duplicates.)"
            )
            status = "partial_test_cases"

        return {"story_id": story_id, "status": status,
                "test_cases_generated": 0, "test_case_keys": [],
                "existing_test_cases": existing}

    story = jira.get_story(story_id)
    logger.info(f"Story: {story['summary']}")

    # R1 READINESS: a story without an acceptance-criteria list is not
    # drafted - no model call; the scan hands it back with one comment saying
    # what the product owner adds (agents.agent1_analyst.readiness).
    from core.readiness import readiness_problem
    from core import bug_flow
    # D3: a bug is held to its expected result, not an acceptance-criteria
    # list (core/bug_flow.py).
    is_bug = bug_flow.is_bug(story)
    not_ready = (bug_flow.readiness_problem(story) if is_bug
                 else readiness_problem(story, load_agent_config()))
    if not_ready:
        logger.warning(f"{story_id} is not ready to draft: {not_ready}")
        return {"story_id": story_id, "story_summary": story["summary"],
                "status": "not_ready", "test_cases_generated": 0,
                "test_case_keys": [], "readiness": not_ready, "bug": is_bug}

    story_text = f"Title: {story['summary']}\n\nDescription:\n{story['description']}"
    if is_bug:
        story_text = f"{bug_flow.prompt_block(story)}\n\n{story_text}"

    # ── Ledger boundary ──────────────────────────────────────────────
    # If this story already carries usage comments, it was costed by a
    # previous run that has since been discarded (test cases deleted and the
    # story reset to `ai-ready`). Post a [LEDGER-RESET] boundary so Agent 5
    # aggregates only THIS run's usage — otherwise the end-to-end cost table
    # would sum the discarded run's tokens with the new one.
    #
    # Deliberately scoped to Agent 1: ai-update / ai-regenerate are rework on
    # the same costed story, and their usage SHOULD accumulate.
    # Best-effort — never fails the run.
    if not dry_run:
        from core.usage_ledger import drafting_starts_a_new_attempt, post_reset_to_story
        try:
            # Agent 0's entries belong to THIS attempt of a change story (it
            # runs first), so they do not make the story "already costed".
            # A failed Agent 1 run wrote nothing: retrying it is the same
            # attempt, its cost stays counted (observation O3).
            if drafting_starts_a_new_attempt(story_id, jira):
                logger.info(
                    f"{story_id} already has usage entries from a previous run — "
                    "posting ledger reset boundary."
                )
                post_reset_to_story(
                    story_id,
                    reason="story reprocessed from ai-ready",
                    jira=jira,
                )
        except Exception as e:
            logger.warning(
                f"Usage ledger: reset check failed for {story_id}: "
                f"{type(e).__name__}: {e}. Non-fatal — continuing."
            )

    # IMPACT-AWARE MODE (Agent 0 design, C3). A story whose Impact Review
    # approved existing test cases carries Impacts links to them; it revises
    # those in place and drafts new ones only for uncovered criteria. A story
    # with no impacted cases - every story today - continues below unchanged.
    impacted = _impacted_test_cases(jira, story_id)
    # X11: what the prompt is scoped by - the story's Components, or for a
    # story with none the pages and modules its text names (else everything).
    # The same scope chooses the notes modules and the existing scenarios shown.
    from core.app_context import feature_files_in_scope, story_scope
    scope = story_scope(story.get("components"),
                        f"{story.get('summary') or ''}\n{story.get('description') or ''}")
    shown_files = feature_files_in_scope(scope.components)
    if impacted:
        from agents.agent1_impact import run_impact_aware
        logger.info(f"{story_id} impacts {len(impacted)} approved test case(s): "
                    f"impact-aware mode")
        from agents.agent1_impact import output_budget
        llm = LLMClient(temperature=0.3, max_output_tokens=output_budget(len(impacted)),
                        input_cap_setting="agents.agent1_analyst.max_input_tokens")
        result = run_impact_aware(
            jira, story_id, story,
            {"app_name": ctx.name, "app_base_url": ctx.base_url,
             "app_context": load_app_context_block(scope.names),
             "story_text": story_text},
            llm, dry_run, load_agent_config(), shown_files=shown_files)
        from core.llm_client import log_usage_summary, reset_usage
        result["llm_usage"] = log_usage_summary(f"story {story_id} (analyst, impact-aware)")
        reset_usage()
        if not dry_run:
            from core.usage_ledger import post_usage_to_story
            post_usage_to_story(story_id, "Agent 1 (Test Designer)", result["llm_usage"], jira=jira)
        logger.info(f"=== Agent 1 (Test Designer) complete for {story_id}: revised "
                    f"{result['revised']}, created {result['test_case_keys']} ===")
        return result

    # 2. REASON: call LLM with structured output
    prompt_template = load_prompt()
    # Pass the story's Jira Components so module-wise app context (backlog 2.1)
    # injects only the relevant module files. Harmless in single-file mode — the
    # components arg is simply ignored there.
    app_context_block = load_app_context_block(scope.names)
    # The acceptance criteria are read from the story text here, not left to the
    # model: a criterion it forgot to list would never be checked.
    from core.acceptance_coverage import criteria_block, extract_criteria
    criteria = extract_criteria(story["summary"], story.get("description"),
                                story.get("issue_type"))
    user_prompt = (
        prompt_template
        .replace("{app_name}", ctx.name)
        .replace("{app_base_url}", ctx.base_url)
        .replace("{app_context}", app_context_block)
        .replace("{criteria_block}", criteria_block(criteria))
        .replace("{story_text}", story_text)
    )
    own = _own_test_case_keys(jira, story_id) if replay else None
    existing = existing_scenario_titles(own_keys=own, owner=story_id if replay else None)
    # X11: the prompt lists only the scenarios in the story's scope; the
    # repeat check and a cited title are still held to every scenario.
    shown = (existing if shown_files is None else
             existing_scenario_titles(own_keys=own, owner=story_id if replay else None,
                                      files=shown_files))
    if shown_files is not None:
        logger.info(f"{story_id}: existing scenarios shown: {len(shown)} of {len(existing)} "
                    f"(scope: {', '.join(scope.components)} - {scope.source})")
    user_prompt = user_prompt.replace(
        "{existing_titles_block}", "\n".join(f"- {t}" for t in sorted(shown)) or "(none)")

    # max_output_tokens=12288 (not the default 4096): a TestCaseList of 7
    # detailed test cases (each with 5-10 steps carrying action + expected
    # result) runs ~2,800-4,200 tokens — only ~1x headroom at 4096, and ~2x at
    # 8192. A verbose story or a raised TC-count target in the prompt could
    # truncate mid-JSON, which fails the Pydantic parse and burns a retry.
    # 12288 restored the ~3x headroom the other caps carry; 16384 since
    # 12 Nov 2026, when the largest real draft had used 11,061 (90%).
    # NOTE: if you raise the "3-7 test cases" target in
    # prompts/agent1_analyst.md, revisit this cap in the same commit.
    # A project raises it in config.yaml (agents.agent1_analyst.
    # max_output_tokens) - the truncation message names that key.
    cap = int(load_agent_config().get("max_output_tokens") or 16384)
    llm = LLMClient(temperature=0.3, max_output_tokens=cap,
                    cap_setting="agents.agent1_analyst.max_output_tokens",
                    input_cap_setting="agents.agent1_analyst.max_input_tokens")
    test_case_list = _draft_test_cases(llm, user_prompt, criteria, existing)

    logger.info(f"LLM generated {len(test_case_list.test_cases)} test cases:")
    for i, tc in enumerate(test_case_list.test_cases, 1):
        prefix = f"[{tc.test_type}]"
        label = tc.title if tc.title.startswith(prefix) else f"{prefix} {tc.title}"
        logger.info(f"  {i}. {label}")
    coverage_lines = _coverage_lines(criteria, test_case_list, existing)
    for line in coverage_lines:
        logger.info(f"  coverage {line}")

    # 3. ACT: create Jira tickets (unless dry-run)
    created_keys = []
    if dry_run:
        logger.warning("DRY RUN — skipping tracker issue creation")
    else:
        # The story's components travel to its test cases (traceability);
        # passed only when there are some.
        comps = {"components": story["components"]} if story.get("components") else {}
        for tc in test_case_list.test_cases:
            issue = jira.create_test_case(tc, parent_story_key=story_id, **comps)
            created_keys.append(issue.key)
            inherit_throwaway(jira, story, issue.key)

        # What verifies each acceptance criterion, where the reviewer reads it.
        # Best-effort: the test cases are already written, so a failed comment
        # must not fail the run.
        # A draft written by the fallback model says so, where the reviewer
        # reads the test cases.
        from core.llm_client import fallback_note
        note = fallback_note()
        if coverage_lines or note:
            try:
                from integrations.tracker import add_markdown_comment
                add_markdown_comment(jira, story_id, "[agent1:coverage] Acceptance criteria and the test "
                                 "cases that verify them\n" + "\n".join(coverage_lines)
                                 + (f"\n\n{note}" if note else ""))
            except Exception as e:                                 # noqa: BLE001
                logger.warning(f"Could not post the coverage comment on {story_id}: {e}")

        # IDEMPOTENCY MARKER: tag parent story so the next --scan run skips it.
        agent_config = load_agent_config()
        completion_label = agent_config.get("completion_label", "ai-processed")
        jira.add_label(story_id, completion_label)
        logger.info(f"Marked {story_id} with label '{completion_label}' (idempotency)")
        # Board hygiene: follow the label with a column move so the card
        # reflects real progress. Opt-in via config; never fatal.
        move_card_for_label(jira, story_id, completion_label)
        # D3: an open bug's regression test fails until its fix is live.
        if is_bug:
            try:
                bug_flow.mark_pending(jira, story)
            except Exception as e:                                 # noqa: BLE001
                logger.warning(f"{story_id}: not marked awaiting its fix ({e}).")

        # ONE-SHOT TRIGGER CLEANUP: remove the trigger label(s) that brought
        # this story into Agent 1's scope. After successful run, those labels
        # are stale — completion_label is the new state. Mirrors Agent 2's
        # one-shot pattern for ai-regenerate / ai-update.
        # Configurable via `trigger_labels_to_remove` in config.yaml. Defaults
        # to the agent's own `required_labels` so behavior is correct without
        # explicit config. Failure to remove a label is non-fatal — we log
        # and continue.
        trigger_labels = agent_config.get(
            "trigger_labels_to_remove",
            agent_config.get("selection", {}).get("required_labels", []),
        )
        for label in trigger_labels:
            try:
                jira.remove_label(story_id, label)
                logger.info(f"Removed trigger label '{label}' from {story_id} (one-shot consumed)")
            except Exception as e:
                logger.warning(
                    f"Could not remove trigger label '{label}' from {story_id}: {e}. "
                    "Non-fatal — story still has completion label as primary state marker."
                )

    # 4. OUTPUT: return state for orchestrator / next agent
    from core.llm_client import log_usage_summary, reset_usage
    usage = log_usage_summary(f"story {story_id} (analyst)")
    reset_usage()  # per-story numbers in scan mode
    if not dry_run:
        from core.usage_ledger import post_usage_to_story
        post_usage_to_story(story_id, "Agent 1 (Test Designer)", usage, jira=jira)

    result = {
        "story_id": story_id,
        "story_summary": story["summary"],
        "test_cases_generated": len(test_case_list.test_cases),
        "test_case_keys": created_keys,
        "status": "tests_drafted" if not dry_run else "tests_drafted_dry_run",
        "llm_usage": usage,
    }
    if replay:
        # What the prompt regression check reads (C3): the draft passed its
        # rules and coverage check (else DraftRejected was raised above).
        result.update({"criteria": [c.ref for c in criteria],
                       "titles": [tc.title for tc in test_case_list.test_cases],
                       "coverage": coverage_lines})

    logger.info(f"=== Agent 1 (Test Designer) complete for {story_id}. Created: {created_keys} ===")
    return result


# ─────────────────────────────────────────────────────────────
# CLI entrypoint
# ─────────────────────────────────────────────────────────────
# Statuses that need a person before the story can go on. Anything else that
# is not a failure is a normal outcome.
STOPPED = "[agent1:stopped]"


def stops_retrying(error: Exception) -> bool:
    """True for a failure the next scheduled run would only repeat, at the
    same cost: the answer did not fit its output budget, the prompt was over
    the input cap (X10 - refused before it was sent, and the same story builds
    the same prompt), or the draft broke the test-case rules twice. A network
    error, a quota or a budget stop is not one of them - the next run may
    well succeed."""
    from core.llm_client import OutputTruncatedError, PromptTooLargeError
    from core.test_case_rules import DraftRejected
    return isinstance(error, (OutputTruncatedError, PromptTooLargeError, DraftRejected))


def hand_back(tracker, story_id: str, error, agent_config: dict) -> list:
    """Take the story out of the scan and say why, on the story itself.

    Agent 1 runs on a schedule. A story left with its trigger label after such
    a failure is drafted again on every run - each paying for the same failed
    answer - until its spend budget holds it (4 Nov 2026: a 7-case revision
    ran out of output room, $0.38 a run, every 30 minutes). Removes the
    trigger label(s) and posts one comment; adding the label again retries.
    `error` is the exception, or - for a story that needs a person before any
    draft (_NEEDS_A_PERSON) - the text saying what to do.
    Returns the labels removed. Never raises."""
    labels = agent_config.get("trigger_labels_to_remove",
                              agent_config.get("selection", {}).get("required_labels", []))
    removed = []
    for label in labels:
        try:
            tracker.remove_label(story_id, label)
            removed.append(label)
        except Exception as e:                                     # noqa: BLE001
            logger.warning(f"Could not remove '{label}' from {story_id}: {e}")
    from core.llm_client import PromptTooLargeError
    reason = str(error).split(" To re-run", 1)[0]
    # The reason is shortened BEFORE the setting is added, so the key a person
    # raises is always there whole (7 Dec 2026: the input-cap reason ran past
    # the old 600-character cut and the comment ended "raise ... in con").
    if len(reason) > 600:
        reason = reason[:597].rstrip() + "..."
    setting = getattr(error, "setting", None)
    if setting:                       # a setting a person may raise, not a code change
        reason += f" For a story that genuinely needs more room, raise {setting} in config.yaml."
    again = " or ".join(f"`{label}`" for label in labels) or "the trigger label"
    if isinstance(error, PromptTooLargeError):
        why = "the next run would build the same prompt and be refused again"
    elif isinstance(error, Exception):
        why = "the next run would repeat the same answer at the same cost"
    else:
        why = "the next run would stop on it again, and take a place another story waits for"
    body = (f"{STOPPED} Agent 1 stopped on this story and will not retry it on its own: "
            f"{why}.\n\n"
            f"Reason: {reason}\n\nNothing was written to the tracker. "
            f"Add {again} again to retry; the run log says more.")
    try:
        from integrations.tracker import add_markdown_comment
        add_markdown_comment(tracker, story_id, body)
    except Exception as e:                                         # noqa: BLE001
        logger.warning(f"Could not comment on {story_id}: {e}")
    return removed


_NEEDS_A_PERSON = {"partial_test_cases"}
# R1: not a failure of the run - the story waits for its product owner.
_NOT_READY = {"not_ready"}
NEEDS_A_PERSON_WHY = {
    "partial_test_cases": ("a previous run stopped part-way: {n} test case(s) are linked but "
                           "the story has no completion label, so the set is incomplete. "
                           "Delete (or retire) the linked test cases first."),
    "not_ready": ("{why} Product owner: add an 'Acceptance criteria' list to the "
                  "description (one criterion per line), then add the trigger label again. "
                  "No test case was drafted and no model was called."),
    # D3: a bug report is held to its expected result instead.
    "not_ready_bug": ("{why} Add an 'Expected result' section to the bug (what should "
                      "happen, one item per line - and the steps to reproduce), then add the "
                      "trigger label again. No test case was drafted and no model was called."),
}


def print_summary(results: list[dict]) -> bool:
    """Pretty-print every story's outcome. True when the run is clean.

    Every result shape is printed, including the duplicate guard's early
    refusals, which carry no summary and no created keys. The summary used to
    read those keys unconditionally, so the guard's clear refusal surfaced as
    `KeyError: 'story_summary'` and the reason was lost behind a traceback.
    """
    print("\n" + "=" * 60)
    print(f"Agent 1 (Test Designer) finished — {len(results)} story(ies)")
    clean = True
    for r in results:
        status = str(r.get("status", "unknown"))
        if status.startswith("failed") or status in _NEEDS_A_PERSON:
            marker, clean = "❌", False
        elif status in _NOT_READY:
            marker = "⏸"
        else:
            marker = "✅"
        title = r.get("story_summary") or ""
        print(f"\n{marker} {r.get('story_id', '?')}" + (f" — {title}" if title else ""))
        print(f"   Status: {status}")
        if "existing_test_cases" in r:
            print(f"   Linked test cases already present: {r['existing_test_cases']}")
        if status in _NEEDS_A_PERSON:
            print("   Action: a previous run stopped part-way. Delete (or retire) the "
                  "linked test cases, then label the story ai-ready again.")
        elif status in _NOT_READY:
            print(f"   Not ready: {r.get('readiness')} Handed back to the product owner.")
        elif status == "already_processed":
            print("   Nothing to do: this story's test cases were already created.")
        print(f"   Test cases generated: {r.get('test_cases_generated', 0)}")
        if r.get("test_case_keys"):
            print(f"   Created tracker issues: {', '.join(r['test_case_keys'])}")
    print("=" * 60)
    return clean


def main():
    from core.version import announce
    announce("Agent 1 (Test Designer)")                 # P2-19: the version this run is
    parser = argparse.ArgumentParser(
        description="Agent 1 (Test Designer): Generate manual test cases from tracker stories",
        epilog=("examples:\n  one story          --story PRJ-5\n  scan for ai-ready  (no flags - uses config.yaml selection rules)\n  preview only       --story PRJ-5 --dry-run\n\nNOTE: --story has no re-processing guard. Running it twice on the same\nstory creates DUPLICATE test cases in the tracker."),
        formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--story",
        help="Process a specific story by key (e.g., PROJ-123) — for dev/testing",
    )
    group.add_argument(
        "--scan",
        action="store_true",
        help="Auto-process stories matching config criteria (production mode)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Don't create tracker issues — just print what would happen",
    )
    parser.add_argument(
        "--sprint",
        default=None,
        metavar="SPRINT",
        help=(
            "Override the sprint filter for this run only. "
            "Accepts a sprint name (e.g. 'Sprint 10'), a numeric sprint ID, "
            "or 'openSprints' to target the currently active sprint. "
            "Overrides the 'sprint' key in config.yaml. "
            "Only applies in --scan mode; ignored with --story."
        ),
    )
    args = parser.parse_args()
    from core.config_schema import enforce
    enforce()            # a misspelt or mistyped key in config.yaml stops the run here (P0-6)
    if getattr(args, "story", None):      # a key of the tracker's shape, nothing more (P0-7)
        from integrations.tracker import require_key
        try:
            args.story = require_key(args.story)
        except ValueError as e:
            parser.error(str(e))

    # Fast-fail on missing config
    validate_required_env(tracker_env_vars() + model_env_vars())

    clean = True
    from core.spend_budget import BudgetExceeded
    from core.usage_ledger import story_usage
    try:
        if args.story:
            logger.info(f"Manual mode: processing {args.story}")
            with story_usage(args.story, "Agent 1 (Test Designer)", dry_run=args.dry_run):
                result = run(args.story, dry_run=args.dry_run)
            if not print_summary([result]):
                sys.exit(1)
            return

        # Scan mode: config-driven selection
        agent_config = load_agent_config()
        selection = agent_config.get("selection", {})
        max_stories = agent_config.get("max_stories_per_run", 10)

        if not selection:
            logger.error("No 'selection' config found for agent1_analyst in config.yaml")
            sys.exit(1)

        # Log the effective sprint so it's visible in CI logs
        effective_sprint = args.sprint or selection.get("sprint")
        if effective_sprint:
            logger.info(
                f"Sprint scope: {effective_sprint!r} "
                f"(source: {'--sprint flag' if args.sprint else 'config.yaml'})"
            )
        else:
            logger.info("Sprint scope: ALL sprints (no sprint filter configured)")

        jira = get_tracker()
        from core import scan_attempts
        stories = jira.find_stories_to_process(
            scan_attempts.selection_without_held(selection),
            max_results=max_stories,
            sprint_override=args.sprint,
        )

        from core.selection_notice import notify_unselected
        notify_unselected(jira, selection, "Agent 1 (Test Designer)",
                          sprint_override=args.sprint, dry_run=args.dry_run)

        if not stories:
            logger.info("No stories match selection criteria. Nothing to do.")
            print("\n✅ Scan complete — 0 stories needed processing.")
            return

        logger.info(f"Will process {len(stories)} stories:")
        for s in stories:
            logger.info(f"  - {s['key']} [{s['status']}] {s['summary']}")

        results = []
        for story in stories:
            try:
                with story_usage(story["key"], "Agent 1 (Test Designer)", jira=jira,
                                 dry_run=args.dry_run):
                    result = run(story["key"], dry_run=args.dry_run)
                results.append(result)
                scan_attempts.record_success(jira, story["key"], "Agent 1 (Test Designer)",
                                             dry_run=args.dry_run)
                # A story that needs a person keeps its trigger label otherwise:
                # every scan takes it first and stops on it again, a place
                # another story waits for (4 Nov 2026).
                if result.get("status") in (_NEEDS_A_PERSON | _NOT_READY) and not args.dry_run:
                    why_key = ("not_ready_bug" if result.get("bug") and
                               result["status"] == "not_ready" else result["status"])
                    hand_back(jira, story["key"], NEEDS_A_PERSON_WHY.get(
                        why_key, result["status"]).format(
                        n=result.get("existing_test_cases", "some"),
                        why=result.get("readiness", "")), agent_config)
            except BudgetExceeded as stop:
                # F-24: a held story needs a person (red once, then no longer
                # selected); the daily budget stops the scan until tomorrow.
                # Preflight: a story today's budget cannot cover waits for
                # tomorrow (not red); the next one may still fit.
                if getattr(stop, "waits", False):
                    logger.warning(f"{story['key']}: {stop}")
                    continue
                logger.error(f"{story['key']}: {stop}")
                if stop.stops_the_run:
                    print(f"[BUDGET] {stop} The remaining stories wait for the next scan.")
                    if stop.scope == "day":
                        break
                    results.append({                      # a provider refusal: red
                        "story_id": story["key"], "story_summary": story["summary"],
                        "test_cases_generated": 0, "test_case_keys": [],
                        "status": "failed: model provider refuses calls"})
                    break
                results.append({
                    "story_id": story["key"],
                    "story_summary": story["summary"],
                    "test_cases_generated": 0,
                    "test_case_keys": [],
                    "status": "failed: BudgetExceeded",
                })
            except Exception as e:
                logger.error(f"Failed processing {story['key']}: {e}", exc_info=True)
                if stops_retrying(e) and not args.dry_run:
                    removed = hand_back(jira, story["key"], e, agent_config)
                    logger.error(f"{story['key']}: handed back to a person - removed "
                                 f"{removed or 'no label'}, the next scan skips it.")
                else:                     # G8: the same failure scan after scan holds it
                    scan_attempts.record_failure(jira, story["key"], "Agent 1 (Test Designer)",
                                                 e, dry_run=args.dry_run)
                results.append({
                    "story_id": story["key"],
                    "story_summary": story["summary"],
                    "test_cases_generated": 0,
                    "test_case_keys": [],
                    "status": f"failed: {type(e).__name__}",
                })

        clean = print_summary(results)

    except BudgetExceeded as stop:
        # --story mode (a scan handles it per story above). Waiting for
        # tomorrow's budget is not a failure: the story says why.
        logger.error(f"[BUDGET] {stop}")
        sys.exit(0 if getattr(stop, "waits", False) else 1)
    except Exception as e:
        logger.error(f"Agent 1 (Test Designer) failed: {type(e).__name__}: {e}", exc_info=True)
        sys.exit(1)
    # Red, deliberately, when a story needs a person: a stopped story that
    # leaves the run green is a story nobody looks at.
    if not clean:
        sys.exit(1)


if __name__ == "__main__":
    main()