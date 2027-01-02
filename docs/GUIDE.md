# 📖 Project Guide

Everything you need to operate, configure, extend, and onboard new apps to this framework — in one place.

## Table of Contents

1. [Architecture](#architecture)
2. [The six agents in depth](#the-six-agents-in-depth)
3. [The human-approval gate](#the-human-approval-gate)
4. [Change stories — Agent 0](#change-stories--agent-0)
5. [Making a change: which route to take](#making-a-change-which-route-to-take)
6. [Branch naming](#branch-naming)
7. [Configuration](#configuration)
8. [Running the pipeline](#running-the-pipeline)
9. [Operating the pipeline: health, defects, flakes, budgets](#operating-the-pipeline-health-defects-flakes-budgets)
10. [Inventory tooling — the full sequence](#inventory-tooling--the-full-sequence) (details: [INVENTORY.md](./INVENTORY.md))
11. [The sweeper (stalled-PR backstop)](#the-sweeper-stalled-pr-backstop)
12. [Onboarding a new app](#onboarding-a-new-app)
13. [Diagram reference](#diagram-reference)
14. [Reading a test failure](#reading-a-test-failure)
15. [Troubleshooting](#troubleshooting)
16. [State management deep-dive](#state-management-deep-dive)

---

## Architecture

The high-level pipeline diagram (change story → Agents 0-5 → the human
checkpoints → Done) is in the README's
[Architecture](../README.md#%EF%B8%8F-architecture) section - one copy, so it
cannot drift. The detailed views are in [Diagram reference](#diagram-reference)
at the end of this guide.

Agents 3 and 4 run on the pull request as soon as it opens — not after the
merge (Agent 4's browser run first waits its turn behind earlier PRs'). Agent 5 is a second job in Agent 4's workflow. Only a human merge moves
the story to Done.

For more diagrams — component view, Agent 2 sequence, and the labels-as-state-machine — see [Diagram reference](#diagram-reference) at the end of this guide.

### Key principles

- **No orchestrator.** Each agent runs in its own CI job, minutes or hours apart. All state lives in Jira labels, marker comments and the pull request — see [State management deep-dive](#state-management-deep-dive).
- **Model output is typed.** Every structured model reply is parsed through a Pydantic schema (22 of them, in `core/schemas.py`); a malformed reply gets one repair attempt, then fails.
- **Each agent stops at a checkpoint.** A human reviews before the next agent runs. See [the human-approval gate](#the-human-approval-gate).
- **Idempotency via Jira labels.** `ai-processed` (Agent 1 done), `ai-coded` (Agent 2 done), `tests-run` (Agent 5 done); for a change story `impact-proposed` (Agent 0 done, review open) and `impact-applied` (tests revised). Re-running an agent against an already-processed story is a no-op, and Agent 0 skips a story whose text it has already analysed.
- **Config-driven, not code-driven.** App-specific knowledge (URL, reference files, page inventory, module notes) lives in `config.yaml`, `app_inventory/` and `prompts/app_context/`. Agent code is app-agnostic.
- **Tools behind Protocols - a golden rule.** Agents talk to `Tracker` (23 operations) and `RepoHost` (22 operations) in `integrations/`, never to Jira or GitHub directly; the Jira and GitHub adapters are the only implementations today. Nothing outside an adapter may name a tool: no query language, no API call, no markup - and nothing outside `core/ci_env.py` names a CI system's variables or log commands. The framework writes its tracker text in Markdown (pipe tables, fenced `json` data blocks) and the adapter renders it (`integrations.tracker.tracker_text`), so another tracker or repository host means a new adapter, not edits to the agents ([REUSE_FOR_NEW_PROJECT → Another tracker or repository host](./REUSE_FOR_NEW_PROJECT.md#another-tracker-or-repository-host)). `tests/unit/test_tracker_abstraction.py` and `test_repo_host_abstraction.py` fail the build when this breaks.
- **Defensive validators.** Between Agent 2's model output and the PR, 37 static checks run: the path policy on the plan, 11 hard gates in `_validate_generated_files()`, 32 validator calls in `_collect_repairable_errors()` (8 of them also hard gates), and the absence-claim check against the approved test cases (`_absence_claim_errors()`, in the repair loop and the final gate). Repairable failures feed a repair loop that regenerates only the broken files; the rest abort before a branch exists.

---

## The six agents in depth

| # | Agent | Implementation | Trigger | Model calls |
|:-:|---|---|---|---|
| 0 | Impact Analyst | `agents/agent0_impact.py` + `core/impact_*.py` | `impact-check` scan (every 30 min, weekdays 10:02–19:02 IST), PRs touching `pages/` or `app_inventory/`, nightly drift (or on demand, `mode` = `drift`) | 2 to analyse (more only past 300 candidates); up to 2 for the context update (none for a `new_behaviour` story); 1 for a merged story's notes addition; 0 on code-change and drift runs |
| 1 | Test Designer | `agents/agent1_analyst.py`, `agents/agent1_impact.py` | cron, every 30 min, weekdays 10:07–19:07 IST; started by Agent 0 when a story reaches it, and by itself while stories wait (hand-off) | 1 (+1 if a rule fails) |
| 2 | Coder | `agents/agent2_coder.py`, `agents/agent2_impact.py`, `agents/agent2_coverage.py`, `agents/agent2_reserved_methods.py` | cron, same window; by itself while stories wait; optionally a tracker rule on approval (hand-off) | 1 plan + 1 per file (+ repairs) + 2 audits after the gate (step fidelity, scenario coverage); a change story adds 1 per revised scenario and up to 1 per owner step file; a new refusal for a method a reserved page object lacks: 1 light call drafting it |
| 3 | Reviewer | `agents/agent3_reviewer.py` | PR opened / synchronize / reopened | 1 |
| 4 | Runner | `.github/workflows/agent4_runner.yml` | same PR events; a push to `main` touching framework paths | 0 |
| 5 | Reporter | `agents/agent5_reporter.py` (job 2 of Agent 4's workflow) | after Agent 4, on a PR whose browser tests ran | 1 |

Per story with no repairs: a **new story** takes 9 calls (1 draft, 1 plan, typically 3 files, the 2 audits after the gate, 1 review, 1 report). A **change story** like A3 takes about 16–17: Agent 0 2 + 2 (context update), Agent 1 1, Agent 2 1 plan + typically 3 new files + 1 per revised scenario + 0–1 for the owner's step file + the 2 audits, Agent 3 1 on the story PR + 1 on the context-update PR, Agent 5 1. Each push to an open PR runs Agents 3 and 5 again; a story that waits for another open PR spends its plan call again on the retry. The story's cost comment is the measured figure (Agent 3's review of the context-update PR is not on it: that branch carries no story key).

Agent 0 is described in its own chapter, [Change stories — Agent 0](#change-stories--agent-0).

### Agent 1: Test Designer (`agents/agent1_analyst.py`)

**Role analogy:** QA test designer / QA Lead.

**What it does:**
1. Reads a Jira story (description + acceptance criteria) — manual mode (`--story KEY`) or scan mode (`--scan` reads selection criteria from config).
2. **Duplicate guard.** Refuses a story that already has linked Test Cases it owns, and says whether the last run finished or was interrupted (a partial set). The run turns red and a person decides. Test cases the story only *impacts* (Impacts links from Agent 0) do not count.
3. Calls the LLM with a prompt template (`prompts/agent1_analyst.md` + the `prompts/app_context/` modules, or a single `prompts/app_context.md`) and a Pydantic schema (`TestCaseList`). It drafts the FEWEST cases that cover the story, grouped by behaviour, not by input value.
4. Checks the draft against `core/test_case_rules.py` (each case runs on its own, no invented data) and `core/acceptance_coverage.py`: the acceptance criteria are read from the story text itself (numbered, bulleted or Given/When/Then lists under an "Acceptance criteria" heading, wiki markup or markdown) and numbered AC1, AC2, ...; the draft's coverage map must name, for every one, a test case of the draft that verifies it. A criterion that removes, replaces, renames, hides or no longer offers something needs a step whose expected result says it is absent and names it; one that restricts (only X can, Y cannot) a step showing the refusal; one that sets a limit or validation rule (at most N, required, a valid format) a step showing a violation rejected. A failing draft is sent back once with the problems listed; a second failure writes nothing. The draft is shown every scenario that already exists: a criterion one of them verifies unchanged ("as before") cites it instead of a copy, and a new test titled as an existing scenario is sent back. In a scan, a draft that broke the rules twice or ran out of output room is handed back: `ai-ready` is removed and one `[agent1:stopped]` comment says why - the next scan would only pay for the same answer. Add `ai-ready` again to retry; for a story that genuinely needs more room, raise `agents.agent1_analyst.max_output_tokens` in `config.yaml` first (the stop names it).
5. Posts the coverage map on the story (`[agent1:coverage]`), so the reviewer sees which test verifies each criterion before adding `human-approved`.

**Coverage-only mode (`agents/agent1_coverage.py`, C4).** A story whose test cases already exist but which has no coverage map - they were drafted before Agent 1 posted maps (25 Oct 2026), or written by a person, as in every project that adopts the framework with its tests written - gets one: workflow *Agent 1 - Map acceptance coverage* (`stories`, or `all` for every story whose test cases are in the suite and that has no map). Agent 1 reads the story's criteria and its test cases as they stand (the ones it owns in the tracker, and the ones its scenarios' markers give it) and maps each criterion to the test case(s) that verify it, by key - **nothing is drafted, changed or created**. The map meets the same checks as a draft's: a criterion left out or a key that is not one of the story's test cases is sent back once (twice wrong: nothing is posted); a removal, restriction or limit cited to a test case with no step proving it is dropped and listed as a gap with the reason. A criterion no test case verifies stays an honest gap ("Not verified by any existing test case"). It posts the `[agent1:coverage]` comment the reports read. A story with a map is left alone unless `force` (a person changed its test cases); `ai-skip` and throw-away stories are skipped. One small model call per story mapped, recorded as *Agent 1 (Test Designer, coverage map)* within the spend budget (`agents.agent1_analyst.coverage_map` in `config.yaml`: `max_stories_per_run`, `max_output_tokens`, `skip_labels`).
6. For each test case, creates a "Test Case" issue in Jira linked to the parent story, carrying the story's Jira Components when it has some (a project that rejects them still gets the test case).
7. Tags the parent story with `ai-processed` (idempotency) and posts its token/cost ledger.

**Impact-aware mode (`agents/agent1_impact.py`).** When a story carries APPROVED impacted test cases (Impacts links made by Agent 0's hand-over), Agent 1 runs this mode instead: one `ImpactAwareDraft` call revises each approved case and adds new cases only for criteria its coverage map shows uncovered - the same coverage rule as above, where a revision counts only if it carries the step the criterion needs (a revised test that merely stopped using a removed field does not cover the removal), and an unchanged existing scenario may be cited for a criterion with no such obligation. The map is part of the gate comment (`[agent1:impact-draft]`), and the reports read it there too: before 15 Nov 2026 they read only `[agent1:coverage]`, so a change story's criteria showed as not mapped. Its lines may cite a revised test case - one another story owns - by key; the matrix shows that test case on the change story's criterion with its own scenario and result. Before revising, it posts a snapshot of the old text on the test case (the undo source for reconcile); a revision that repeats an existing scenario is flagged in the gate comment. It labels the story `ai-processed` and `impact-applied`.

**Inputs:** Jira story key, or JQL-driven scan.
**Outputs:** Jira "Test Case" issues + `ai-processed` label on parent.

**Why this design:**
- Pydantic validation makes malformed LLM JSON fail loudly, not silently.
- Dry-run mode (`--dry-run`) lets you preview without writing to Jira — essential while iterating on prompts.
- The `prompts/app_context/` modules (or a single `prompts/app_context.md`) are the ONE place app-specific guidance lives. Agent 1 injects `core.md` plus the module(s) matching the story's Jira Component(s). A story with no Component is scoped by what its own text names (X11, `core.app_context.story_scope`, `components.from_story_text`): every Component of an inventory page whose key or Component the summary or description names (as words, plural, or written together - `log in` for a `login` page; the `always` menu page never), each notes module it names, and the start page (the inventory page at `/`: tests open there). It names none, or `from_story_text` is false: ALL modules, as before. Inferred Components are only ever used to choose what to read - never written to the tracker or to the test cases. Replayed on the nine committed stories (7 Dec 2026), every page their tests use stayed in scope. A story whose components match no module gets ALL modules - a longer prompt, but nothing lost. The same scope chooses the existing scenarios the draft is shown (the feature files whose steps use a page of those Components, read from the step definitions' page objects; a file whose pages cannot be read is always shown, and a scope no feature file shares hides nothing) - the repeat check still compares with every scenario - and the inventory pages Agent 2 gets (Agent 2 also reads its test cases' text). Components are resolved, not matched letter for letter (`core.app_context.resolve_component_names`, the same rule for every agent): letter case, spaces, hyphens and singular/plural are ignored, one clearly closest misspelling (`Cartt` beside `cart.md`) is read as that module, and a name close to two names or merely close to one is not guessed - the run log and the context pull requests say which, so the Component can be renamed in Jira. A synonym goes in `components.aliases` (config.yaml). Agent 1 never reads the inventory, so everything it needs to draft correct test cases must be in these modules. Stories are written business-level - outcomes, not data - and `core.md` carries the table mapping phrases like "a product" or "several" to real values; Agent 1's prompt forbids inventing any. The main prompt template is app-agnostic.

### Agent 2: Coder (`agents/agent2_coder.py`)

**Role analogy:** SDET (Software Development Engineer in Test).

**What it does:**
1. Reads approved Test Cases from Jira (filtered by `ai-processed` AND `human-approved` labels).
2. Optional dedup check: if any test cases are already covered by existing scenarios, skip them — by marker first, then by title without the `[type]` tag. (`ai-regenerate` label bypasses this.) A test case whose title matches **another** test case's scenario is not covered: it is reported, not silently skipped (step 6). If another open PR already adds one of the scenarios, or (after the plan) changes a file this story would write, the story **waits** for the next scan instead — see *Two stories on one page object*.
3. **Stage 1 (Plan):** Calls the LLM with a Pydantic schema (`CodePlan`) — gets file paths, types, branch name, PR title. NO code yet.
4. **Stage 2 (Generate):** For EACH file in the plan, calls the LLM in text mode to generate the file's content.
5. **Validators:** 37 static checks run before a branch is created — see **The validator gate** below. Repairable failures go through the repair loop; anything still failing aborts the run.
6. **Coverage (`agents/agent2_coverage.py`, F-13).** Every approved test case must end with a scenario carrying its marker, read from the files, not from what the model says. One that has none - left out by the model, or a scenario it could not be paired with - is listed with its reason (the plan's `Skipped: <KEY> -- <reason>` line, or "no reason given") in the PR body and in one `[agent2:incomplete]` comment on the story, and the story gets `ai-incomplete` beside `ai-coded`. Covered cases that need a person (an outdated scenario, one without its marker) are listed too, without the label. A run that would automate **none** of the story's new test cases opens no PR: the gate refuses it (`[agent2:blocked]`).
7. Creates a branch (`auto/<JIRA-KEY>-<feature-name>`), commits files, opens a PR.
8. Tags the parent story with `ai-coded` (the card moves to In Review) and posts its cost.

**Review fix (`agents/agent2_review_fix.py`, `agent2_review_fix.yml`, ADR-017).**
A person with write access asks for a change on Agent 2's open pull request - a
**"Request changes" review** (its inline comments, every earlier inline comment
not handled yet - "Add single comment" posts each line comment as a review of
its own - and its text), or a comment
**`/fix <what to change>`** - every inline comment not handled yet, plus that
text (a bare `/fix` takes the inline comments alone). A person's **reply in a
thread** counts as a comment of its own - iterate by answering in the thread,
then `/fix`; Agent 2 answers in that thread. Bots never trigger it, and Agent
2's own replies are never read as requests.
1. One structured call (`ReviewFixPlan`, `prompts/agent2_review_triage.md`)
   decides per comment: **fix**, **decline** or **no_change**. The approved test
   cases are the specification: a comment about how the code checks them is
   fixed; one asking to check something they do not state is declined with the
   way to get it - update the test case, then `ai-regenerate`.
2. Each named file is regenerated by Stage 2 in **review mode**
   (`generate_file_content(review_feedback=...)`): the current file, shown whole,
   plus the comments about it. Only the story's own files may change - those the
   pull request added, the feature files whose every `# JIRA:` marker is one of
   the story's test cases (an `ai-regenerate` or `ai-update` pull request
   modifies files that already existed) with their step definitions, and page
   objects it extends; a file holding another story's scenario, reserved and
   framework files never. A feature file must keep its
   scenarios, titles and markers, and may not drop a check an approved test
   case states (a "not shown" it asserts) - such a comment is declined with the
   way to get it: change the test case, then `ai-regenerate`. A degraded answer
   is discarded.
3. The repair loop and the final gate run over every code file of the pull
   request. Anything still failing, a repair that reaches a file that is not
   editable, or one that changes a feature file's scenarios, titles or markers
   (the repair regenerates whole files): **nothing is pushed**, and the summary
   says why, listing each rule still broken.
4. Otherwise the files are pushed to the **same branch**, so Agents 3, 4 and 5
   run again; each comment gets a reply in its thread, the pull request one
   `[agent2:review-fix]` summary (which also stops a second run on the same
   review), and the story the cost as "Agent 2 (Coder, review fix)".
5. **Stopped by the model budget**: nothing is decided or pushed, and the
   summary is `[agent2:review-fix:not-done]` - nothing is recorded as handled.
   Once the budget allows (the day's resets at midnight UTC), re-run that
   workflow run or comment `/fix`: every comment is taken again.
Settings: `agents.agent2_coder.review_fix` (`enabled`, `command`,
`branch_prefix`, `max_files` - 6 files per review).

**Two-stage approach (rationale):**
Asking the LLM for both structure AND large code bodies in one call has high failure rates — the model truncates, hallucinates, or returns malformed JSON. Splitting into a structured "plan" + per-file "text generation" is dramatically more reliable.

**Defensive features:**
- **Reserved paths guard.** Reads `app_under_test.reserved_paths` from config. If the LLM plans to overwrite a reserved file, the run aborts. Prevents the LLM from clobbering your reference test.
- **Branch-name validator.** Every branch must contain a Jira key (so Agent 5 can map back). Validated before pushing.
- **Filename consistency.** If the LLM generates `features/login-validation.feature` but writes `feature_path("login_validation")` (snake/kebab mismatch), Agent 2 auto-corrects (logs the fix) or fails loudly if the correction is ambiguous. See [DECISIONS.md → ADR-009](./DECISIONS.md) for details.
- **Step-def coverage.** Pairs each generated `.feature` with its `tests/step_defs/test_*.py` and verifies every Gherkin step has a matching `@given/@when/@then`. Hard-fails if any step is uncovered.

**How Agent 2 knows what methods exist (AST extraction):**

Nobody maintains a list of available helpers. Agent 2 reads them out of the
code with Python's `ast` module and injects the result into the generation
prompt, so **the prompt is partly generated from the source**. Rename a method
and the prompt updates itself on the next run.

Two extractions, both in `agent2_coder.py`:

| Extraction | What it produces |
|---|---|
| `_build_base_page_helpers_block()` | Parses `pages/base_page.py`, finds the `BasePage` class, and emits one line per public method: `self.<name>(<args>) -> <return>  # <first docstring line>`. `self` is stripped from the signature and `_`-prefixed helpers are skipped. |
| `_build_sibling_page_object_context()` | The same for page objects generated EARLIER IN THE SAME RUN, plus those already committed - `_existing_page_objects_on_main()` reads the story's own branch first, then main. Without it the model would write `click_logout()` in the page object and call `click_logout_link()` from the step definition minutes later — an AttributeError that only surfaces at test time. |

**Who receives what.** One template, three prompts - the same placeholders are
filled differently per file type, and `_sort_files_for_generation()` orders the
batch feature → page objects → step definitions so each extraction has
something real to read:

| File being generated | Receives |
|---|---|
| feature file | `_build_readable_values_block()` - what the inventory can actually show |
| page object | `_build_base_page_helpers_block()` + `_build_promised_values_block()` + sibling signatures |
| step definitions | `_build_sibling_page_object_context()` + `_build_authoritative_steps_block()` + `_build_reused_then_steps_block()` - real method signatures, the feature's exact step text, and the committed body of every Then step the feature reuses |

All of these are substituted ABOVE the cache marker, into the user message.

Why AST and not a regex over `def `: a regex cannot tell a method from a
function nested in another class, gets multi-line signatures wrong, has no idea
what a decorator does, and will happily match `def something()` written inside a
docstring. `ast.unparse(node.args)` gives the real signature; `ast.get_docstring`
gives the real docstring. Both extractions fail SOFT — an unparseable file
returns an empty block rather than aborting the run, because a missing helper
list degrades the prompt while a crash loses the whole story.

The validators lean on the same technique far more heavily.
`method_resolution_validator.py` walks generated step definitions for
`page.method(...)` calls and checks each against the methods that page object
actually defines, and walks page objects for `self.<method>(self.sel("key"))`
to enforce the `multi_match` rules. That is a structural check no amount of
string matching can do reliably.

**The repair loop:**

Validation failures are not immediately fatal. `_attempt_step_coverage_repair()`
collects every repairable error, groups them BY FILE, and re-generates only the
broken files - up to `max_retries` (4) attempts, one LLM call per broken file
per attempt. Each regeneration goes through `generate_file_content()` with the
errors as feedback; inside it, `_summarize_validator_feedback()` turns them into
targeted instructions.

Five guards matter:

- **Errors are routed to the file they belong to.** First
  `_route_to_generated_file()` makes every error name its generated file in the
  form `<rule> in '<file>':`, whatever wording the rule used (#193); then
  `_group_validator_errors_by_file()` groups them by that file. An error naming
  no generated file gets no targeted retry - it is not sent to every file,
  which would waste attempts rewriting correct code - but the final gate still
  reports it. If no error can be routed at all, repair is skipped.
- **No-progress stop.** If an attempt leaves the set of errors exactly as it
  was, the model is not converging and the loop stops, letting the final gate
  report it. Without this, a run once spent all four attempts on one unchanged
  error.
- **Non-convergence stop.** From the third attempt, if the error count has not
  fallen and the same RULES are still firing (`_rules_persisting()`), the loop
  stops and `_not_converging_hint()` says why. It compares rule names, not
  messages, because a stuck model rewords the step text while breaking the same
  rule. A rule that survives rewording nearly always means the test case asks
  for something the application cannot do.
- **Degraded-output stop.** A regeneration that comes back malformed for its
  own format, or dramatically smaller than before
  (`_is_degraded_regeneration()`), aborts the loop instead of compounding it;
  the final gate reports the prior attempt.
- **Infrastructure errors are never retried.** `QuotaExhaustedError` and
  `OutputTruncatedError` are re-raised, and `run()` does not catch them: the run
  stops and says why, rather than reporting non-convergence or committing half
  a file.

**Prompt caching:**

`prompts/agent2_coder_generate.md` carries a `CACHE BREAKPOINT` marker.
`generate_file_content()` splits the template there. Everything ABOVE it -
every substituted block: the BasePage helper list, sibling page-object
signatures, the reference files, the inventory, the test cases, repair
feedback - becomes the user message and is paid in full on every call.
Everything BELOW it is rule text with no substitutions: it is appended to the
system role, sent with `cache_control: ephemeral`, and read from cache on later
calls at roughly a tenth of the price. The split refuses to run if a
placeholder has leaked below the marker, since a variable value there would
change the prefix on every call and the cache would never hit. In a logged run,
14,872 of 39,655 input tokens came from cache: 37.5%. Adding a rule below the
marker is cheap after the first call; adding one above it is not.

Only one call site caches: `generate_file_content()` passes `cache_prefix`
when the template has static rules below the marker. Structured calls - Agents 1, 3 and 5, and
`build_plan()` - are not cached. `LLM_PROMPT_CACHE=0` switches caching off.

**Retries - all explicit:**

There is no automatic retry on an LLM call; `tenacity` is in
`requirements.txt` but nothing imports it. The retries that exist are
deliberate: a structured call gets ONE repair retry with the validation error
fed back (recorded as `structured-repair:<Schema>`), then raises `ValueError`;
the repair loop gets up to four attempts with the two aborts above; and a
scheduled agent whose run failed is picked up again on the next tick, because
its trigger label was never consumed.

**The validator gate:**

Thirty-seven checks guard the generated batch: `validate_paths_against_policy`
on the plan, then the 11 hard gates below in `_validate_generated_files()`, run
in order, cheapest first, so an expensive AST walk only runs if the basic checks
pass. `_collect_repairable_errors()` makes 32 validator calls - the set the
repair loop uses, 8 of which are also hard gates - and `_absence_claim_errors()`
runs beside it wherever the approved test cases are known (the repair loop and
the final gate). Path policy + 11 + 32 − 8 + 1 = 37 distinct checks.
`validate_code_safety` (S1, `validators/code_safety.py`) keeps generated code
to driving the application - see *Generated code is held to the page objects (S1)*
below. The newest
three (`validators/absence_claims.py`) keep a removal verified all the way to the
browser: a test case's "is not shown" step stays in its scenario, a Then step
worded as absence asserts absence, and an absence predicate on a permanent
element (one the inventory does not list as `conditional`) proves its page is
loaded first - otherwise it also passes before the page has rendered.
`validate_reused_steps_keep_their_meaning` rejects a Then step that re-defines a
phrase another feature already defines but asserts more than that definition does.
`validate_persistent_state_snapshots` (C2) rejects, in a signed-in step definition,
a list or a count read ONCE from a page the inventory declares `persistent_state`
and asserted on (`assert item in page.item_names()`, `assert page.row_count() == n`): the
application saves the change for the user and the page shows it a moment later,
so the read right after the action is still the previous state. The remedy is a
page-object method built on `wait_for_row` / `wait_for_count`; an assertion the
absolute-state check (`validate_persistent_state_assertions`) already reports is
not reported twice.
`validate_scenarios_open_a_page_first` (`validators/opening_step.py`) rejects a
scenario whose first Given or When step acts before any page is opened - its
first page-object call is to a method that never calls `navigate()`; every
test starts on the browser's empty page. `validate_click_steps_click`
(`validators/action_steps.py`) rejects a Given or When step worded as a click
(click, press, tap) whose definition makes no page-object call that clicks -
directly or through the methods it calls - such as one that scrolls or
navigates by script in the control's place: a test that performs what a
control would do passes even when the control is missing. An element the
inventory lacks is left out with its reason, never simulated: when such a step
survives the repair, its scenarios are taken out of the story's own feature
(with the step functions only they used) and each test case is listed as not
automated with that reason, so the story's other test cases are still coded -
never a change story's splice into another story's files, never a Background
step, and a feature that would be left empty is refused as before. A stand-in
that uses a DIFFERENT element the inventory does have - another list's items
read for the list a step names, "the page loaded" for a section it says is
visible - breaks no rule, so after the gate one model call
(`validators/step_fidelity.py`, `agents.agent2_coder.step_fidelity_audit`)
reads each step of the story's own step files beside the code that runs for it
(its definition, the page-object methods it calls, the inventory elements they
read with their notes; each method's code is shown once, after the steps, and
an inherited helper by its signature only if the prompt would still be too
long) and names the steps whose code acts on or checks
another element than the wording names. Their scenarios are left out the same
way (not automated, with that reason); a story left with nothing is refused,
and the blocked comment names the element to add. A failed call changes
nothing. A data table or doc string under a step is refused
(`validators/step_arguments.py`) while the installed pytest-bdd is below 8: it
reads those lines as part of the step's text, so the step would match no
definition at run time. A page has one
page object: a new page object for an inventory page a committed page object
already implements is refused (`validate_page_object_selectors`), naming that
page object - and, when it is reserved, saying a person adds the method there,
so the reserved file is never side-stepped (the blocked comment then carries a
drafted method, never committed - see "Agent 2 shows `[BLOCK]`" below). Every repairable error is routed to
the generated file it names, whatever its wording
(`_route_to_generated_file()`), so none reaches the final gate without a repair
attempt.

| # | Validator | Catches |
|---|---|---|
| 1 | `validate_filename_consistency` | A feature written as `login-validation.feature` but referenced as `feature_path("login_validation")` |
| 2 | `validate_feature_file_structure` | Malformed Gherkin — a Scenario with no Feature, a stray Background |
| 3 | `validate_extended_page_objects_keep_methods` | An extended page object that drops a method or changes a parameter list |
| 4 | `validate_step_definitions_complete` | A Gherkin step with no matching `@given/@when/@then` |
| 5 | `validate_no_duplicate_step_definitions` | The same step phrase defined twice in ONE file - the second silently shadows the first. Across files a repeat is safe: steps are module-scoped |
| 6 | `validate_imports_resolvable` | An import of a module or symbol that does not exist |
| 7 | `validate_method_resolution` | A step def calling `page.method()` that the page object never defines, or with arguments that do not fit its signature (what a caller passes: never `self` or a classmethod's `cls`; all of a staticmethod's). Also protects tests already on `main`: a regenerated page object may not drop a method a committed step definition calls, nor change a signature so a committed call no longer binds - only breakage this batch caused is reported |
| 8 | `validate_page_object_selectors` | A literal selector in a page object, an invented inventory key, a `multi_match` key used strictly, or a page object reading another page object's element (`OtherPage.sel(...)` - a person adds the key to its own page; its own receivers are `self`, `cls`, `super()` and its class) |
| 9 | `validate_no_unused_step_definitions` | A step definition no scenario uses — usually two phrasings of one step |
| 10 | `validate_fixtures_exist` | A step def requesting a fixture no conftest provides |

Failures do not abort immediately: repairable ones go to the repair loop above,
and only what survives four attempts stops the run.

**Regeneration mode:**
Add label `ai-regenerate` to a parent story. Agent 2 will:
- Skip the dedup check
- Create a branch with `-rev2/-rev3/...` suffix
- Open a fresh PR
- Remove `ai-regenerate` after success (one-shot signal)
- The original PR stays open as historical record (close it manually)
- On a change story, redo the change too: the impacted test cases it revises
  are spliced again on the fresh branch (never "no test cases"), and only
  scenarios no other story's file owns are treated as orphans

**Update mode (`ai-update`):** Agent 2 reworks the scenario files that carry the
story's `# JIRA:` markers. When none is on `main` yet - the story's pull request
is still open - it hands the label back: one `[agent2:update-stopped]` comment
naming the open pull request (or saying it could not be checked), and
`ai-update` is removed, so the next scan does not pick the story again.

**Change stories (`agents/agent2_impact.py`).** For a story with approved
impacted test cases, Agent 2 also splices each REVISED scenario into the file
that owns it (another story's feature and step definitions) and removes a
retired one, leaving every other scenario byte-identical; step functions the
change left unused are commented out. The splice writers
get the same grounding as the full-file writers — what the application can
show, and the real page-object method signatures — and a spliced step that
calls an unknown method is corrected once, with the validator's words, before
the final gate. `tests/unit/test_splice_grounding.py` fails if a new model
writer is added without grounding. An orphan cleanup that changed a file is
committed with the PR even when no step was added. The owners' feature and
step-definition files are never generated whole: `drop_owner_files()` removes
them from the plan and the path policy rejects them (one shared definition,
`protected_paths()`). Model calls: 1 per revised scenario, plus at most 1 per
owner step file for step functions it is missing (0 when the existing ones
already cover the revision).

### Agent 3: Reviewer (`agents/agent3_reviewer.py`)

**Role analogy:** Senior Engineer doing code review.

**What it does:**
1. Reads PR metadata + changed files through the repo host. The workflow checks out the BASE branch, so every PR is reviewed by the reviewer code, prompt and reference files on `main` — never by a stale copy on an old story branch.
2. Calls the LLM with a rigorous review prompt (`prompts/agent3_reviewer.md`) plus the reference files for style baseline, returning a `ReviewReport`. Test code goes in whole; documentation, prompts and Markdown - nothing a test reads while it runs - go in as their diff, and the changed-files section has a size budget (the largest full contents fall back to their diffs first), so a PR that edits the big guides still fits the model's context. Agents 1 and 2 have an input cap of their own (X10, `agents.agent1_analyst.max_input_tokens` and `agents.agent2_coder.max_input_tokens`, 100k tokens, characters / 4): a prompt over it is refused before it is sent - nothing spent, nothing ever cut out of the prompt - with a message naming the key and the usual cause (a story with no Component, or a notes module grown too large); Agent 1 hands the story back with one `[agent1:stopped]` comment, Agent 2's run fails naming the key, as for an output truncation. The largest real prompts (last 100 runs to 7 Dec 2026) were 14,557 tokens for Agent 1 and about 31,800 per call for Agent 2. Agent 3's whole prompt is capped too (X7, `review.max_prompt_tokens`, default 100k tokens): a larger change is reviewed in parts - the same instructions and references, a share of the files, one model call each - merged into one review with the strictest verdict, at most `review.max_parts` (3); files beyond them are named on the review as not reviewed. The room for each part's answer is `review.max_output_tokens` (default 16,384; a reasoning model's reasoning shares it), named by the truncation message when a review runs out of it.
3. Post-processes the response (`postprocess_review()`): deduplicates issues and caps at 10, withdraws unsubstantiated findings, lowers findings on lines this PR did not change to advice, and derives the verdict. **Blocking needs a named failure scenario**; when the only blocker is a predicted test failure, it waits for Agent 4's result on the same commit - up to Agent 4's browser-turn cap (15 min) plus one run (8 min), 23 min; most reviews never wait - and a green run refutes the block; a red run refutes each prediction whose own scenario passed on that commit (`runner_evidence_for_head()` reads the run's `junit.xml` from its `pytest-report-<run id>` artifact; the finding names its `scenario`, or quotes it in its failure scenario). A finding naming no scenario, a scenario not in the report, or a report that cannot be read is judged on the whole run, as before. All of this only when the PR changes a file read at test runtime (`core/test_runtime.py`); a unit-only green run proves nothing about a test failure. The prompt also lists every BasePage helper the changed page objects call, with its docstring (`base_page_helpers_called()`), and a finding about a helper's behaviour must agree with it. It also lists every page-object method the changed step definitions call, with its signature and docstring, read from the pull request's version of the page file or else `main`'s (`page_object_methods_called()`): a method outside the diff exists and is never reported as missing.
4. Posts a markdown comment on the PR. Agent 3 never merges; its check goes red only for a finding that names a failure.

**Triggers:**
- Local: `python -m agents.agent3_reviewer --pr <N>`
- CI: `.github/workflows/agent3-reviewer.yml` runs on PR open/synchronize/reopen

**Why post-process instead of constraining the schema?**
Pydantic's `max_length=10` translates to JSON Schema `maxItems`, which some providers' constrained-decoding engines cannot compile on complex object arrays (it errors with "too many states for serving"). So we let the LLM produce an unbounded list and trim it deterministically in Python after.

**Anti-hallucination guardrails (built into the prompt):**
- Every issue must quote a specific line from the diff
- "When unsure, approve" — false positives erode trust
- Never speculate about caller behavior you can't see in the diff
- Never flag exception-raising as a bug unless the caller is in the diff and fails to handle it

### Agent 4: Runner

**Implementation:** `qa job agent4-test` (`scripts/qa_job.py`, phases `detect`, `prepare`, `selftest`, `wait`, `run`, `report`, `summary`, `verdict`; each step's command is `scripts/agent4_steps.py` or a script it names), started phase by phase from `.github/workflows/agent4_runner.yml`, which holds only GitHub's own steps (triggers, checkout, Python, the caches, the logins, the artifact).

**No model calls, no agent module.** Agent 4's job is "run pytest, parse junit.xml, keep the reports" - zero LLM calls, zero tracker decisions. Its steps, order and conditions are the framework's, the same on any CI system.

**What the job does:**
1. Checks out the pull request **merged with main** (the commit of `refs/pull/<n>/merge` the event was raised for, checked out by SHA - the same commit GitHub takes the workflow from), so the run tests what main will hold after the merge, and a pull request merged while it runs still gets its report; a pull request that conflicts with main gets no run until it is updated (GitHub's rule)
2. Installs Python deps and Playwright (with browser caching for speed) - every browser `test_run.browsers` lists; *Read how the tests run* (`core/test_run.py`) turns `test_run` and the `QA_ENV` profile into the run's settings, and stops the run on a `QA_ENV` with no profile
2b. On a pull request, **refuses unsafe test code before the browser run** (S1): the changed page objects and step definitions are checked with Agent 2's code-safety rules (`scripts/check_code_safety.py`); a finding fails the job and the browser run, which has the application's login, does not start
3. Runs `pytest` — the offline unit suite and the BDD tests — with JUnit XML, HTML and Allure output; a failed test keeps its screenshot, video and Playwright trace. A BDD test whose failure names a temporary HTTP error from the application (5xx or 429) is re-run up to twice, 20 s apart (`pytest-rerunfailures`, `--only-rerun`); a failure in a test whose own request the server refused that way, and never answered afterwards, is restated to name it (`tests/conftest.py`), so it is re-run too; nothing else is re-run, and `scripts/collapse_junit_reruns.py` then keeps only each test's final attempt in `junit.xml` and lists every re-run test (a plugin that writes only the final attempt gets a `reruns` property from `core/rerun_record.py`), so Agent 5's counts and Agent 3's per-scenario evidence see one result per test. Page loads are retried earlier still, inside `BasePage.navigate()`. Then every test still failing is **retried once** (`--last-failed`, at most 10; F-19), and `scripts/finalise_junit.py` writes what was learned into `junit.xml` (`core/junit_marks.py`): a pass on the retry is `flaky` (counts as passed, named, recorded on the pipeline health issue) or `outage_recovered`; a failure whose text says the application was unavailable is `outage` (F-7) - reported apart from test failures everywhere. The run step itself never fails the job; the last step, *Decide the E2E result*, does - on anything still failing after the retry (outages included: such a test was not tested), an interrupted run, a collection error, or no tests. On a pull request that changes only `prompts/`, `docs/` or Markdown the browser run and Agent 5 are skipped (see *What runs, per event*); on a push to `main` the browser runs only when a runtime file changed
3b. **On a pull request, only the tests its change can affect (X1)** - with `agents.agent4_runner.pr_selection.enabled`, *Choose the tests for this pull request* (`core/test_selection.py`) picks the scenarios of the feature files, step modules and page objects it changes (Agent 0's impact graph: a page file's methods, inherited ones included), plus every scenario tagged `smoke_tag` (`@smoke`). A change to anything else read while tests run (the inventory, config, a conftest, the base page, requirements, a framework module, a workflow), the label `full-suite` on the pull request (add it, then re-run the job), a list of changed files that cannot be read, nothing traced, or any error runs **the whole suite** - over-running costs minutes, under-running ships an untested change behind a green tick. The nightly run and every run by hand run everything. The choice is `reports/selection.json` in the run's artifact; Agent 3 reads it, so a green selected run refutes only a prediction whose own scenario ran and passed
3c. **Parallel workers and browsers (P1-11, P1-12)** - with `test_run.test_data` `test_owned` or `per_worker`, the browser run and the retry use `test_run.workers` workers (`pytest -n`); with more than one browser listed, each test runs once per browser and its id names it (`[firefox]`) - with one, ids are exactly as before
4. Only for tests that share accounts (`test_run.test_data: shared`, the default, or `per_worker`: worker *n* of every run signs in as the same `_W<n>` account) - on a pull request and on the nightly run, before the browser run: waits while a run of another PR (or the nightly run) that started earlier has not finished (first come, first served, `scripts/e2e_turn.py`). Every PR tests the same live application with the same accounts, and saved state such as a cart would otherwise leak between them. Capped at 15 minutes, then it runs anyway; if the runs cannot be read it does not wait.
5. After a run with failures: **checks that the application is up** (`scripts/app_probe.py`) - opens the pages in `app_under_test.health_check` and looks for elements always on them, waiting up to `app_health.wait_minutes` for it to come back. Not up: every failure is an outage (not judged, never a defect), with what the browser was shown instead. Up: **every failed test is run again** once (F-19; capped at 100); a pass is a flake, a second failure is a failure - and only that can become a defect
6. Uploads `reports/` as a workflow artifact (so Agent 5 can read it in the next job)
7. Writes a markdown test summary to the job summary page (`python -m scripts.run_summary`; core.ci_env writes it in the running CI's own way) - failures, tests the application's outage stopped and flaky tests each in their own section
8. After a run on `main` (nightly, a push that ran the E2E, a manual run on main): the `triage` job raises defects for what failed twice (F-22, see *Operating the pipeline*)

**Triggers:** PR opened, synchronized (new commits), reopened; a push to `main` touching framework paths; manual `workflow_dispatch`; every night at 03:10 IST on `main` (F-21: the whole suite, no story report).

**Why combined with Agent 5 in one workflow?** GitHub Actions has a quirk: workflows triggered by `workflow_run` (cross-workflow) don't appear as PR checks. Combining Agent 4 + Agent 5 into one workflow with two jobs gives both visibility on the PR. Trade-off: Agent 5's check shows as "Agent 4 - Runner / Post Results to the Tracker" instead of "Agent 5 - Reporter / Post Results to the Tracker" — cosmetic only.

### Agent 5: Reporter (`agents/agent5_reporter.py`)

**Role analogy:** QA Lead writing a test results summary.

**What it does:**
1. Parses `reports/junit.xml` (produced by Agent 4) into a `RunReport`.
2. Scopes it to the story: keeps only the step-def modules the PR added or changed, so another story's failure is not counted as this one's. If the scope cannot be established it reports everything - over-reporting is cosmetic, hiding a story's own failure is not.
3. Keeps what scoping dropped. Agent 4 runs the whole suite (or, with X1, the selection and the smoke set), so a failure in a test the story does not own still turns the PR check red. Those failures are listed by Python in their own section, under a warning at the top of the comment, and the verdict is `failed` - it is `passed` only when the story's tests and everything else on the branch pass, so the comment always agrees with the PR check.
3a. A story awaiting its deployment (X4) gets *Awaiting deployment* at the top: its failures are expected until the change is live.
3b. Keeps the application's outages apart (F-7): a test Agent 4 marked `outage` is neither a pass nor a failure - it is listed under *Not judged* with a warning at the top, never counted as failing outside the story, and the verdict is `unavailable` when nothing else failed. A test that passed only on the retry is named under *Passed only on the retry (flaky)* and recorded on the pipeline health issue (F-19).
4. Enriches with CI context: PR URL, workflow run URL, commit SHA, link to artifact download.
5. Calls the LLM with a structured schema (`StoryCommentDraft`) to produce ONLY the prose summary of the story's own tests (Python adds the outside failures, outages, flakes and the deterministic links after). When no test of the story could be judged, or the spend budget stops the call (F-24), code writes the same prose instead - the results are always reported.
6. Posts the comment to the parent Jira story (resolved from PR branch name). With the property ledger (F-31) the cost is one line - the total so far and a link to the story's cost comment, which holds the table and the story-budget line; with the comment ledger the end-to-end cost table and the budget line (marked past `budget.warn_at`) are appended, as before. It runs only on a pull request whose browser tests ran: a PR changing only prompts, docs or Markdown gets no report. **A re-run on the same commit with the same results posts nothing new** and calls no model (property ledger; the fingerprint is the hidden property `agent5.report`) - its flakes are still recorded when it is another run of the tests.
7. Tags the story with `tests-run`.
8. **Change stories:** posts a one-line run result on each story that owns a revised test (`core/impact_results.py`) and records how Agent 0's prediction compared with what actually changed and failed — the measure used to judge Agent 0 in shadow mode. With the property ledger that outcome is a line of this report (once per pull request) and kept as hidden data; with the comment ledger it is a separate `[agent0:outcome]` comment.

**Why Python builds the deterministic parts:**
LLMs are bad at conditional rendering (`if PR_URL exists, include link`). Even with explicit instructions, they include "View PR (None)" or similar when fields are unavailable. Splitting prose (LLM) from facts (Python) eliminates this entire class of bugs.

**Story key resolution priority:**
1. `--story` CLI arg (explicit)
2. `STORY_KEY` env var (`JIRA_STORY_KEY`, its former name, is still read)
3. Parsed from PR branch name (any `PROJ-123` pattern, regardless of prefix)
4. Skip cleanly (exit 0) if no key found — non-AI PRs don't get reports

### Generated code is held to the page objects (S1)

A story's text is untrusted input, and the code Agent 2 writes from it runs on
the pull request **before a person reviews it**, with the application's login
in the environment (`APP_PASSWORD`, `APP_USER_<ROLE>`) and a token on the
runner. The import check allowed every standard-library module, so code that
read the environment or opened a connection passed every gate. Now:

- **Agent 2's gate** (`validators/code_safety.py`, a static `ast` check - nothing
  is run) refuses, in every generated `.py` file: imports of modules that start
  processes, open connections, load or run code, or read files by themselves
  (`subprocess`, `socket`, `requests`, `urllib.request`, `importlib`, `pickle`,
  `io`, `sys` ...); `os.environ` / `os.getenv` / `os.system` and the other
  environment, process and file calls (`os.path` stays allowed); `eval`,
  `exec`, `compile`, `__import__`, `open`, `globals`, `vars`, also taken as a
  value or hidden behind a name of the code's own (`g = getattr`, `run = eval`,
  `def open(...)` outside a class); `getattr` with a computed name or a denied
  one; a format string that reads past the code (`.format` / `.format_map`
  on anything but a string literal, called or taken as a value, a literal
  whose fields - or the fields nested in a format spec - reach a denied name
  such as `'{0.__init__}'`, any `Formatter`, logging's own configuration -
  `basicConfig`, `setFormatter`, its styles, `style="{"`, logging.config /
  logging.handlers); the dunders and frames that lead back to
  builtins (`__subclasses__`, `__globals__`, `f_globals` ...); reading or
  writing files (`read_text`, `write_text`, a path's `.open()`, `save_as`);
  and the browser past the page objects - JavaScript (`evaluate`,
  `add_init_script`), requests (`route`, `.request`), the session (`cookies`,
  `storage_state`), `goto`, `new_context`. The detours count too: `os.path.os`,
  `logging.sys`, `from os import *`. The repair loop is told first
  (`Unsafe code error in '<file>': line N ...`, with its own hint); what is
  still there is refused (`Code safety validation failed`) and the story is
  blocked with the lines named.
- **The plan** may put Python only in `pages/` and `tests/step_defs/`, and
  never a `conftest.py` or `__init__.py` (they run for every test).
- **Agent 4** runs the same check on the pull request's changed test code -
  step *Refuse unsafe test code before the browser run*, before any step that
  has the login - so code that reached the branch another way (a review fix,
  a splice, a hand edit) is held to it too. A finding fails the job with each
  line annotated, and the browser run and its retry do not start. The
  framework's own files there (each `conftest.py`, `app_under_test.reserved_paths`)
  are not checked: they read the environment on purpose and change only in
  reviewed framework pull requests.
- **BasePage** guards the two doors test code must keep: `navigate()` opens only
  the application's host (from `BASE_URL` or `app_under_test.base_url`, with
  its subdomains and `www.`), a host in `browser.navigation_hosts`, or the host
  the browser is already on - so a URL cannot carry a value elsewhere; and
  `upload_file()` attaches only a file inside the project, not under a hidden
  path (`.git` holds the checkout's token).

Settings (`agents.agent2_coder.code_safety`): `enabled` (default true),
`allow` - names of denied modules or calls a project's generated code may use
after review (`write_text`, say; a reviewed decision in the config, never the
model's), `code_dirs` (default `pages/`, `tests/step_defs/`). To check by hand:
`python -m scripts.check_code_safety --all`, or with paths.

---

## The human-approval gate

The architectural answer to "AI is fast but imperfect — how do we keep humans in control of cost and quality without slowing the system to a crawl?"

### End-to-end flow

```
[1] Parent Story (e.g., PRJ-5 "Login functionality")
       label: ai-ready
              ↓
[2] Agent 1 reads it (business-hours cron)
       - Drafts the fewest test cases that cover the story (typically 3–7)
       - Creates linked Jira "Test Case" issues
       - Marks parent story:  label: ai-processed
              ↓
[3] HUMAN REVIEW  ← THE GATE
       - You open the parent story on Jira
       - Read each linked Test Case issue
       - Approve, edit descriptions, or reject (label: ai-skip)
       - When happy:        label: human-approved   (one click)
              ↓
[4] Agent 2's business-hours cron picks it up
       (OR you click "Run workflow" on `Agent 2 - Coder`)
              ↓
[5] Agent 2 runs (in CI)
       - Selects: stories with ai-processed AND human-approved
                  AND NOT ai-coded AND NOT ai-skip
       - For each: reads linked Test Cases → generates Playwright code
       - Opens PR
       - Marks parent story:  label: ai-coded
              ↓
[6] Agents 3 (Reviewer) + 4 (Runner) + 5 (Reporter) run on the PR
       (pull_request events; the hourly sweeper re-fires a stalled PR)
              ↓
[7] HUMAN REVIEW + MERGE  ← THE SECOND GATE
       - Only a merge moves the story to Done
```

A **change story** has a third gate before all of this: the Impact Review,
where a person decides each test Agent 0 found. See
[Change stories — Agent 0](#change-stories--agent-0).

### Before the gates: is the story ready? (R1)

With `agents.agent1_analyst.readiness.require_acceptance_criteria` on, Agent 1
drafts nothing for a story whose description has no **Acceptance criteria**
list (the same parser the coverage check reads - numbered, bulleted or
Given/When/Then items under that heading, in Jira or Markdown). No model is
called; the scan removes `ai-ready` and posts **one comment to the product
owner** saying what to add. Adding `ai-ready` again after the list is written
drafts it. The scan stays green (`⏸ not_ready`): the story waits for a person,
the pipeline did nothing wrong. Off by default, so a project whose stories
carry their criteria another way keeps working.

### Who may approve (R5)

`agents.agent2_coder.approver_groups` (tracker groups) and
`agents.agent2_coder.approvers` (people: account id, display name or email)
say who may add `human-approved`. Before a story is coded - in every scan
pass and in a run by key, which the tracker's approval automation starts - the
tracker's history says who added the label last. On the list (or in a listed
group): coded as before. Anyone else, or no approval in the history: **not
coded** - the label is removed and one `[agent2:approval]` comment says who
added it and who may approve; an allowed person adding it again starts it.
With a list set, a tracker whose history cannot be read is refused, never let
through. Both empty: anyone, as before. Prefer groups - they keep people's
names out of the repository.

### Why a gate at all?

Test cases are where the most expensive bad decisions happen. A bad test case → wasted LLM tokens on Agent 2 → broken PR → engineer time debugging. Cost of catching a bad test case BEFORE Agent 2 runs: 1 minute of human review. Cost AFTER: ~30 minutes of code review + cleanup.

The gate is between Agents 1 and 2 specifically because that's the highest-leverage checkpoint. Catching errors earlier is cheaper than catching them later.

### Label semantics

`ai-ready` starts Agent 1, `human-approved` (a person, after reviewing the Test
Cases) starts Agent 2, `ai-update` / `ai-regenerate` rework an already-coded
story, `impact-check` sends a change story to Agent 0, and `ai-skip` hides a
story from every agent. Every label - what it means, who sets and removes it,
sticky or one-shot - is in the one
[Label semantics table](#label-semantics-table) in the State management
deep-dive below, with the [label state machine](#the-label-state-machine).

---

### Only a merge marks the story Done

Every other board move is made by an agent that just did work. Done is
different: it means a person read the code and accepted it, which no agent can
know. `.github/workflows/story_done_on_merge.yml` fires on `pull_request:
closed` and is gated on `merged == true` - a PR closed without merging moves
nothing - then runs `scripts/close_merged_story.py`, which moves the story to
Done. A card in Done therefore always means a human merged the work. Its next
step proposes the story's **notes addition** (see "Notes addition when a story
merges" under Change stories); it never undoes the move to Done.

### The board follows the work

`status_workflow` in `config.yaml` moves the card when a label is added
(`core/board_status.py`):

| Label | Column |
|---|---|
| `ai-processed` | In Progress |
| `ai-coded` | In Review |
| `impact-reverted` | To Do (an undone change story, ready to retry) |
| PR merged (`on_merge`) | Done |
| PR closed unmerged, reset by reconcile (`on_close_unmerged`) | To Do |

Column names are configuration because they differ per board. A transition the
board does not allow is logged and ignored — a board move never fails a run
that has already done real work. A PR closed WITHOUT merging is a rejection: the
card stays in review, unless reconcile undoes a change story.

## Change stories — Agent 0

A **change story** alters behaviour that existing tests rely on. Revising those
tests by hand means finding them first, which is where coverage silently rots.
Agent 0 (`agents/agent0_impact.py`) finds them, ranks them with evidence, and
hands a person the decision.

### Modes

`agents.agent0_impact` in `config.yaml`, merged over the defaults in
`core/impact_settings.py`:

| Mode | Settings | Effect |
|---|---|---|
| off | `enabled: false` (framework default) | Every analysis job is skipped |
| shadow | `enabled: true`, `shadow_mode: true` | A report comment only; the label is removed and none added. Agent 5 still scores the prediction — the safe way to measure Agent 0 before it writes anything |
| live | `enabled: true`, `shadow_mode: false` | The report plus an Impact Review sub-task; `impact-check` → `impact-proposed` |

### Triggers (`.github/workflows/agent0_impact.yml`)

| Trigger | When | Model? | Output |
|---|---|---|---|
| Story scan | stories labelled `impact-check`; every 30 min, weekdays 10:02–19:02 IST (and 10:45 with reconcile), or dispatch (optionally one `story_key`) | 2 calls (+1 per batch past 300 candidates); up to 2 more for the context update (none for a `new_behaviour` story) | report, or Impact Review. A full scan (`story_key` blank) also hands over decided reviews; a one-story run does not |
| Code change | any PR touching `pages/**` or `app_inventory/**` | none | methods and selectors changed or removed → the affected tests, posted on the PR |
| Nightly drift | started by Inventory Health (08:00 IST) with its report - one crawl a night (X10) - or dispatch with `mode` = `drift` (blank `drift_report_run`: it checks the inventory itself) | none | a selector that stopped matching → the affected tests; live mode opens one maintenance story (a later night that measures pages and finds no drift affecting a test supersedes its open review, so it stops blocking those tests; a review already Done is left to the hand-over); then the inventory-update PR (below) |
| Reconcile | its own job: weekdays 10:45 IST and every manual run in `scan` mode, whatever the Agent 0 mode (off, shadow, live) | none | settles stories labelled `impact-applied`, and sets back a coded story whose PR closed unmerged |

### How a story is analysed (`core/impact_analysis.py`)

1. **Repeat check** — a story whose text hash has not changed since the last analysis is skipped. A re-analysis after an edit updates the open Impact Review in place (decisions on unchanged rows kept) and posts a new report whose second line says what changed (`[agent0:delta]`).
2. **Seeds** — one `ChangeSeeds` call classifies the change (`change_type`) and names the inventory elements, behaviours and components it changes (`prompts/agent0_seeds.md`). An element key that is not in the inventory is dropped and reported. A story classified `new_behaviour` keeps no seeds at all: using a behaviour is not changing it (#186).
3. **Candidates** — the impact graph (`core/impact_graph.py`: scenario → step → method → selector, built from `# JIRA:` markers and the code) gives structural candidates (layer 1); the story's Component, or the whole suite when it has none, gives the rest (layer 2), ordered by word overlap with the story. At most `max_candidates` (300) are judged: layer 1 always, layer 2 fills the remaining places, and the others are listed as *not judged*, never as unaffected. Owners and the in-flight guard are attached: a row is **blocked** while another story that impacts the test, or its owner, has an open PR, is handed over and not finished (`impact-applied`), or has an open Impact Review listing the same test (`impact-proposed`, in a status stories are analysed in - `selection.allowed_statuses`: a change story a person closed claims nothing, and is never handed over). A blocked row cannot be handed over until a person decides it.
4. **Judgement** — one `ImpactAssessment` call judges each candidate with evidence (`prompts/agent0_adjudicate.md`); a second call is needed only when layer 1 alone exceeds 300. A verdict that cites no real graph path or verbatim step is dropped.
5. **Rank** — a weighted score (structural 0.45, component 0.15, semantic 0.15, adjudicated 0.25) sets the tier: **must-update ≥ 0.6, review ≥ 0.3**, otherwise unaffected. The model's verdict is the ceiling: structure alone never promotes a test the model judged *review* or *unaffected*. Each row shows a short reason and the elements involved.
6. **Publish** — shadow: a report. Live: nothing to review → `ai-ready` (and the context update); otherwise an Impact Review sub-task (`core/impact_review.py`) and `impact-proposed`.

### The Impact Review and the hand-over

The Impact Review is one sub-task under the change story with a table of the
affected tests and a Decision column: **approve** (revise it), **reject** (leave
it) or **retire** (it no longer applies). The data behind the table is stored in
a JSON code block; `core/json_block.py` reads it back in every format Jira
writes after a person edits it. An unreadable or empty review refuses to hand
over.

When the sub-task is Done, the next scan hands over (`core/impact_handover.py`).
It refuses - and the scan keeps it waiting, retrying by itself - while an approved
or retired test is still being revised by another change (`impact-applied`, not yet
merged or undone); a rejected row is never refused. Then:

- **Impacts** links from the change story to each approved or retired test and to its owning story
- `ai-retired` on retired tests
- a *will-revise* trace comment on each owning story (`core/impact_trace.py`)
- `impact-check` / `impact-proposed` off, `ai-ready` on — Agent 1 then runs in impact-aware mode
- the **context update** (below)

### Context update (`core/context_update.py`)

Agents 1 and 2 read reference material that agents only propose changes to,
through pull requests a person merges: the inventory (every selector and its
notes) and `prompts/app_context/`. Two proposals exist - the nightly
inventory update (next section) for what the live application shows, and this
one for what a change story changes. A change story makes the material
stale. At hand-over Agent 0 proposes the update as a pull request:

- **Wording** the story replaces (a label, a message) — one model call lists old → new (`prompts/agent0_wording.md`); the replacement is applied exactly to the inventory's values and the notes **that the story's Components select** (the same rule as Agent 1: `core.md` and their modules, their pages plus `always` pages and shared values). The same text elsewhere - another page's selector, another module - is listed under *not changed*, never edited. A story with **no Component** is scoped by the pages **Agent 0's impact analysis** found it changes (its report's element and page seeds - those pages only, never a page that merely shares their Component; their Components choose the notes modules) - so a control repeated on several pages and changed on one changes on that page only; the PR says which pages were read. **When the text is also on a page outside the scope**, only the story's pages' own inventory values change: a notes line, `core.md`, a shared value or an `always` page cannot say which page it means, so each is listed for review instead. With no such page either (an older report, or only shared pages), the replacement is made only when the text is on one inventory page and in one notes module; on two pages or in two modules nothing says which the story means, so it is listed as *not applied*: edit by hand, or tag the Component(s) - a changed story is checked again. A change whose old text appears nowhere is dropped and reported.
- **Passages the story makes untrue** — behaviour, rules, removed elements. One more call rewrites each such passage (`prompts/agent0_context_notes.md`). A passage not found verbatim is dropped and reported - after the story's own wording replacements are applied to it too, since the wording change may have edited that sentence a moment before. **A rewrite never touches a selector**: the element is live until the change is deployed. (A *wording* change, above, does update a selector that matches on the old text - which is why the PR waits for deployment.) The call reads only what the story's Components select - `core.md`, their modules and their pages' inventory notes, by the same rule as Agent 1 (all of them when none match) - and a rewrite of a file it was not shown is dropped. The run log and the PR body name what it was shown (*Read for this update: notes …; inventory notes of …*), so the scope can be checked without the prompt.
- **Elements the story removes** — the same call names them (`removed`, as `page.key`, from the element keys it is shown - never selectors). Each one that exists on a page the story's Components select is added to that page's `removed` list in the inventory, and its note starts `REMOVED by <story>` (the model's rewrite of the note, or one written for it - an element with no note gets a new one, an old note is kept after the marker): after deployment the nightly checks read the missing element as expected (present again: drift), Agent 0 seeds nothing from it, and the nightly inventory update deletes the key once no test names it. A reference that is not such an element is dropped and reported.
- **Names are never wording.** A replacement touches only wording values: a page's `components`, url, `base_url`, page-object names, `multi_match` / `conditional` / `removed` lists and the other structural fields are never edited, so a heading renamed after a Component (the Component "Test Cases") leaves the Component's name as it is.
- **Agent 3 reviews the change's code against this update.** While the change story's context-update pull request is open, Agent 3 reads the inventory with that pull request's changes applied (*Reviewed against the context update #N*), so a selector the change rewrites is not reported as missing.
- Code mentioning the old text is listed, not edited — code changes go through the story's own PR.
- **A story that changes nothing existing** — Agent 0 classified it `new_behaviour` (new functionality, a new journey, or coverage of behaviour already there; its report shows "Change type") — gets no update and no model call: nothing it says can make a note untrue, and asked anyway the model narrowed correct notes to the story's own sentence. What it adds reaches the notes when its tests merge (next section). A report without a change type (written before #247) runs the update as before.

The branch is `context-update/<story key in lower case>`, which no tool reads as
an issue key, so merging it neither closes the story nor reports on it. **Merge it after the change is
deployed**; the nightly inventory check then confirms the selectors. No PR is
opened when nothing is stale. A story can therefore have two PRs: its own code
PR (every approved impact, of any kind) and the context-update PR (reference
material only).

### Notes addition when a story merges (`core/context_update.py`)

The hand-over update above only replaces wording and rewrites passages a change
makes untrue - it never **adds**. So when any story's pull request merges (its
feature is live and its tests passed), the Story Done on merge workflow runs
`scripts/propose_context_addition.py` after moving the card:

- One model call (`prompts/agent0_context_additions.md`, `NoteAdditions`) reads
  the story, its approved test cases, its merged scenarios (found by their
  `# JIRA:` markers) and the notes its Components select (the same rule as
  Agent 1), and proposes the facts a future story on that feature needs:
  rules, limits, messages, flow, test data.
- Each addition goes under an existing heading of a selected module, as a new
  section at its end, or into a **new module** for a Component that has none
  yet - never anywhere else, never into the inventory.
- **A story with no Component** takes its Components from the pages its merged
  tests use: the feature files holding its scenarios, their step definitions'
  page-object fixtures, each class's `INVENTORY_PAGE` and that page's
  `components` in the inventory (`always` pages left out). So a new page's facts
  go into its own module, not another page's. The PR says which pages were read;
  when nothing can be read, every module is offered, as before.
- **Every line the notes already state is dropped** (same words, or contained
  in an existing line - a deterministic check) - compared with the target
  module, `core.md` and the story's earlier additions only. Another module is
  read only for its own Components, so the same words there may describe another
  page and do not count. An addition longer than
  `max_addition_chars` is refused; the PR lists both.
- A pull request on `context-update/<key>-notes-<hash>` (no issue key, so
  merging it moves nothing) and an `[agent0:context-addition]` marker on the
  story; "No notes addition needed" when nothing is new. Once per content: the
  hash covers the story **and its test cases**, so an `ai-update` or
  `ai-regenerate` merge whose test cases changed is proposed again, and the
  same content never is.
- Off with Agent 0 or `context_update.additions`; printed in shadow mode. Its
  cost goes to the story as `Agent 0 (Impact Analyst)`.
- **Size budget:** each module is held to `module_budget_chars` (8000) - it goes
  into the prompt of every story it is selected for. The PR reports a module
  it pushes over budget and sentences it repeats; the unit suite fails on a
  module over budget, so condense it in the same PR. Condensing is a person's
  job: no model rewrites a whole module.

Review each line against the story before merging: a fact the model inferred
rather than read is the one thing this cannot check.

### Inventory update — the nightly pull request (`core/inventory_update.py`)

After the drift analysis, the drift job turns the nightly report (Inventory
Health's crawl, X10) into **one
pull request at a time**, on a dated branch `inventory-update/<date>`
(`scripts/propose_inventory_update.py`; settings
`agents.agent0_impact.inventory_update`). Every rule errs toward leaving the
inventory alone:

| Found by the crawl | What the PR does |
|---|---|
| A stale key, and the crawl finds the element the generator names the same, with a durable selector | **Replaces** the selector; the key and every page object using it stay valid |
| A stale key no code names - no string literal under `code_dirs` on `main`, none added by an **open pull request** - not the row family | **Removes** it, with its note and its `multi_match` / `conditional` entries |
| A stale key code names (on `main` or in an open PR) | **Keeps** it and lists it: a page object needs a new selector, or a change story's absence test needs the key |
| A stale key an open **selector-heal** pull request changes (PW2) | **Keeps** it and lists it with that pull request - never replaced or removed a second way; the live element that pull request gives the key is **not added** under a second name (refused, naming the key) |
| A live element no selector covers | **Adds** it - the generator's own name and selector **and its declarations** (a family → `multi_match`, a hidden element → `conditional`), the proposals file's refusal rules, at most `max_additions_per_page` per page |
| Elements that rank to one shared selector | Each gets a handle of its own before any position is used: links whose destination ends in a record number become **one family key** declared `multi_match` (and `conditional` when all were hidden, as in a closed panel); any other shared plain-CSS selector is narrowed by the member's own visible text (`:text-is("…")`). A link found by its destination (`href`) is a durable handle |
| An element the generator flags for review (a css fallback, a member still pinned by position `>> nth=` - its text is volatile or shared - hidden when crawled, a selector that matches more than one node on a second load of the page and is not a declared family: a second link to the start page beside a menu key pinned `>> nth=0`, or a link selector - a family's too - that also matches a link a key already covers: a family of links to a listing that holds the menu's own link) | Listed, **never added** |
| A new element that is **gone when the crawl reads the page again** (content that rotates per visit, such as an ad or widget slot - L59) | Listed, **never added**: added, it would be stale by the next night |
| More than `hold_ratio` of a page's selectors stale | **Leaves the page alone** and lists it: an error page, an outage or a redesign is a person's call |
| A key declared `removed`, still gone, that no code names any more (on `main` or in an open PR) | **Removes** it with its note and its list entries - its absence test is gone |
| A key declared `removed` that is on the page again | Listed: the removal was undone, or the selector matches something else |
| A live element no selector covers whose generated name is a key declared `removed` on that page | **Never added** - refused with the reason, even when the same update retires the key: re-adding it would undo the change story's declaration and its note. A person checks the deployment |
| A live element **another page's key already covers** (a header or footer repeated on every page) | Listed with that key, **never added** a second time under a new name - move it to an `always` page if several page objects need it |
| A new element no key covers, found on **every** page checked (at least `layout_min_pages`, default 3) | Listed once with its pages, **never added** to each - a shared section belongs once on an `always` page. On some pages only, it is page-specific and added |
| A key declared `planned` (added from the design before deployment), found on the page | **Confirms** it: it leaves `planned` |
| A key declared `planned`, not found | Listed as not live yet; never stale, never removed |
| A page declared `planned_page`, none of its planned keys found (a 404, a redirect, a placeholder) | **Not touched** at all; listed |
| A `planned_page` whose first planned key is found | The flag goes, and the page is updated like any other - its other live elements are **added** the same night |
| Links to same-origin pages no inventory page's url (or `{template}`) matches | Listed, grouped by first path segment - add a page entry (or a planned one) to have one crawled |
| Ambiguous selectors, unreachable pages, untracked test-ids | Listed only |

Merge it after checking the names and Agent 4's run on it - the suite runs
against the updated inventory, and Agent 0 lists the tests it touches. Nothing
is merged by an agent. The next night leaves an unchanged proposal alone,
**closes** one nobody edited (a comment, then `close_pull_request`; its branch
is deleted best-effort, since a repository may forbid deletion) and opens a
fresh one on a new dated branch when something is left to change. Once **you
commit to the branch** (a better key name, say), or for any PR on the prefix
without the bot's marker, it is never touched and no second proposal is
opened - it gets one comment per new finding instead.

Nothing is proposed and nothing closed when the crawl measured no page (login
failed, site down) or the report is older than `uncovered_max_age_hours`.
When the open pull requests cannot be read, **no key is removed** (a story in
flight may use it). In Agent 0's shadow mode, or with `--dry-run`, the PR body
is printed, not opened. Edits are selective, never a regeneration, so curated
notes and declarations stay; each table in the body shows at most 60 rows. The
manual route (`check_inventory_staleness --propose` → mark rows →
`apply_inventory_proposals`) still works for a one-off.

**Tests before deployment - planned entries (F-12).** A test case for an
element - or a page - that is not deployed yet can be automated now: add it from
the design, with the selector the design promises (a test-id, a label, a
heading's text):

```
python -m scripts.plan_inventory element --page <page> --key <key> --selector "<selector>"
python -m scripts.plan_inventory page --page <page> --url /<path> --component "<Component>" \
    --element <key>="<selector>" [--element ...] [--family <key> ...]
```

A selector that names a list of like elements (rows, titles, links) is a family:
`--family` (element) or `--family <key>` (page) also declares it `multi_match`,
so its several live matches confirm it instead of reading as ambiguous.

It is declared `planned` (a page also `planned_page: true`, with at least one
planned element - finding one live is what confirms the page). Agent 2 may use
it; its PR lists *Uses planned elements - not deployed yet*, because those tests
fail until the deployment. Every checker reads it as not live yet, never drift;
the nightly update confirms it once the crawl finds it, and crawls a confirmed
planned page like any other. `scripts.onboarding_check` warns about a planned
key with no selector or a planned page with no planned element.

### Reconcile — finish or undo (`core/impact_reconcile.py`)

Every story labelled `impact-applied` is settled on each scan (a **new story**
whose PR closed unmerged: see the next table):

| PR state | Action |
|---|---|
| open | nothing |
| merged | a *merged* trace on each owner; `impact-applied` removed |
| closed unmerged, first scan | a `[agent0:reconcile] closed-unmerged` comment (a sweeper close-and-reopen is not mistaken for a rejection) |
| closed unmerged, same close seen on `closed_scans` scans (default 2: the next scan) | **undo**: each revised test whose text is still what the change wrote gets its snapshot back (one edited since is left for a person and named); tests are un-retired; Impacts links removed; a *restored* trace on each owner; `impact-reverted` |
| no PR after `no_pr_days` (14) | one comment asking a person to decide |

After an undo the story is left ready to retry or drop, not half-done: its own
test cases that never reached `main` are retired (reversible), the labels in
`reconcile.reset_labels` (`ai-processed`, `human-approved`, `ai-coded`,
`ai-incomplete`, `tests-run`) are removed, the Impact Review is renamed `[undone PR #N] Impact
Review: …` (so it no longer counts), the card moves to To Do, and one comment
says how to retry: remove `impact-reverted`, add `impact-check`. Until then Agent
0 never analyses a story labelled `impact-reverted` (it reports `undone`), and
in one run the scan waits for reconcile, so a story the run undoes is not
given a second Impact Review by the same run.

**A retry is its own attempt.** Agent 0 analyses the story afresh and opens a
new Impact Review. Agent 1 writes `Change applied at: <UTC>` in its gate
comment whenever it revises or creates tests, and reconcile considers only PRs
opened after that, so the earlier attempt's closed (or merged) PR can never
undo (or finish) the retry. The context update is checked again too: its
marker counts only for the story text it carries (`(story: <hash>)`) and only
after the latest undo.

**A new story whose pull request is closed without merging** (not a change
story) is settled by the same scan. Every story carrying `ai-coded` that is not
`impact-applied` or `impact-reverted` and not in the board's merge column (no
GitHub call for those):

| Its pull requests | Action |
|---|---|
| none (coded with nothing to commit), one open, or any merged (its code is on `main`) | nothing |
| the newest closed unmerged, first scan | a `[agent0:reconcile] closed-unmerged` comment |
| the same close seen on `closed_scans` scans | **set back**: `reconcile.story_reset_labels` (`human-approved`, `ai-coded`, `ai-incomplete`, `tests-run`) come off - approval included, so a rejected story is not coded again by itself; `ai-processed` stays, so its test cases are not drafted again; the card moves to `status_workflow.on_close_unmerged` (To Do); one `story-reset` comment: to retry, check the test cases and add `human-approved`; to drop it, nothing |

Its test cases are not touched. The scan's output lists only the stories it
acted on. `python -m scripts.impact_reconcile --story KEY` settles one story by
whichever path its labels call for - the same stories the scan settles: a change in
progress (`impact-applied`) or a coded story (`ai-coded`) that is not a change undone;
any other story (a change being retried, say) is left alone. An Agent 0 run with a
`story_key` does the same.

Reconcile keeps its memory in marker comments, so it can run anywhere, any
number of times.

### Onboarding Agent 0 to another application

See [REUSE_FOR_NEW_PROJECT.md → Attaching Agent 0](./REUSE_FOR_NEW_PROJECT.md#attaching-agent-0-to-another-application). `python -m scripts.onboarding_check`
reports whether an application is ready (layout, inventory components,
scenario markers, adapters); `python -m scripts.backfill_markers` gives unmarked
scenarios their `# JIRA:` marker; `python -m scripts.agent0_backtest` measures
Agent 0 against the repository's own history.

## Making a change: which route to take

Most changes in this repo are made by Agent 2, not by you, and those need
nothing from this section — the agent creates its own branch and opens its own
PR. This is about the changes a **human** makes: to the framework, or to test
code the agent already wrote.

The question is never "should I be disciplined and use a PR". It is: **does
anything actually execute this code before it reaches `main`?** For some
directories the answer is yes and pushing is safe. For others the answer is no,
and a PR is the only thing that runs them.

### The decision, in one table

| You changed | Route | Why |
|---|---|---|
| `agents/`, `core/`, `validators/`, `integrations/`, `inventory_tools/`, `scripts/`, `config/`, `prompts/`, `tests/unit/` | **Branch + PR** (a repository admin may push to `main` as a ruleset bypass) | The unit suite covers these. It runs on the PR, and on a push to `main`; a broken validator or a bad prompt template fails in about two minutes. |
| `app_inventory/` | **Branch + PR** (admin bypass possible, as above) | This one runs the unit suite **and** the E2E, because page objects read the inventory at runtime. A PR touching `pages/` or `app_inventory/` also gets Agent 0's code-change report. |
| `pages/`, `features/`, `tests/step_defs/` | **Branch + PR** | The E2E suite is SKIPPED on push. Nothing executes this code before it lands. |
| Both in one commit | **Branch + PR** | The stricter rule wins. |
| Agent 2's output, on a story that already has a PR | **That PR's existing branch** | It is already open; a commit re-runs Agents 3 and 4 on your fix. |
| A change you want on Agent 2's open PR, without editing it yourself | **Ask Agent 2**: a "Request changes" review, or `/fix <what to change>` | Agent 2 fixes it on the same branch through the same gate, and Agents 3, 4 and 5 re-run (Route 2b). |
| Anything generated by Agent 2, normally | **Nothing — it is automatic** | Agent 2 branches, pushes and opens the PR itself. |

### Route 1 — Agent-written code (the normal flow)

No manual branching, ever. Agent 2 creates `auto/<JIRA-KEY>-<feature>`, commits
the generated files, and opens a pull request. Agents 3 and 4 fire on that PR
automatically; Agent 5 posts results to Jira. You review and merge.

Nothing in this section applies unless you want to change what it produced.

### Route 2 — Editing Agent 2's code on the CURRENT story

You have reviewed the PR, most of it is right, one page object needs a fix.

**Do not create a branch, and do not re-run Agent 2.** The PR already exists.
Check out its branch and commit onto it:

```bash
git fetch
git checkout auto/PRJ-42-search-products     # the branch on the open PR
# ...fix pages/products_page.py...
git commit -am "fix: correct the search selector"
git push
```

That push fires `pull_request: synchronize`, so **Agents 3 and 4 re-run on your
fix**, on the same PR, at no token cost. Merge when green.

> **Never create a branch of your own under `auto/`.** The sweeper filters
> workflow runs by `head_ref` starting with `auto/`, and Agent 5 parses the
> Jira key out of the branch name. A hand-made branch under that prefix will be
> mistaken for a story run. Use `fix/`, `chore/` or `framework/`.

### Route 2b — Asking Agent 2 to make the fix

Leave the review as you would for a person: inline comments on the lines, then
**Request changes** - or comment `/fix rename the step to match the test case`.
With the agents' GitHub App ([Agent identity](#agent-identity-the-agents-github-app-f-30))
Agent 2's pull requests are the App's, so Request changes works. Without it they
are `GH_PAT`'s owner's, and GitHub does not let a pull request's author request
changes on it: leave the inline comments with **Comment** and then post a bare
`/fix`.
Agent 2 replies in each comment's thread, pushes what it fixed to the same
branch, and posts one `[agent2:review-fix]` summary listing every comment's
outcome.

**Several reviewers.** Every reviewer's line comments and thread replies are
taken, one run at a time per pull request, each on the latest commit. GitHub
keeps one *waiting* run per pull request, so a request made while a fix runs
can be cancelled by the next one; each run therefore also takes the text of
every earlier **Request changes** review and `/fix` comment no run handled, and
lists them in its summary (`also handled: review …, comment …`) so they are
never taken twice. Only people with **write access** steer a fix: a line
comment by anyone else is not taken, and the summary names its author; it is
not taken later either, once its author is given write access - someone with
write access repeats it. Nothing is pushed unless the whole pull request passes the validator
gate again. A comment that asks the tests to check something the approved test
cases do not state is declined: change the test case, then add `ai-regenerate`.

### Route 3 — Editing test code with no story PR open

Fixing a test from an already-merged story, or a page object several stories
depend on. There is no agent PR to commit to, so you make one:

```bash
git checkout -b fix/cart-row-selector
# ...edit pages/cart_page.py...
git commit -am "fix: cart rows are scoped to the table body"
git push -u origin fix/cart-row-selector
# open a PR on GitHub; Agents 3 and 4 run before you can merge
```

This route exists because of a specific gap: **a push to `main` never runs the
E2E suite.** Push a page-object fix straight to `main` and the browser steps are
skipped, so the change lands with nothing having executed it. You find out
during someone else's story run.

### Route 4 — Framework changes

`main` is protected by a ruleset that requires a pull request, so the normal
route is a `fix/` or `chore/` branch and a PR, exactly as in Route 3. A
repository admin can still push to `main` - GitHub records it as a bypass - and
the push gate below then runs after the fact:

```bash
# ...edit validators/, core/, app_inventory/, prompts/...
git commit -am "fix: scope the search selector to the filter panel"
git push
```

Agent 4 fires on push, runs the full unit suite in about two minutes, and skips
the browser unless a runtime file changed.

**What that costs, honestly:** the gate reports *after* the merge rather than
preventing it, and every agent workflow checks out `main` — so a broken change
is live for the next scheduled run. For framework code that trade is
acceptable: you know within a minute, and `git revert` is cheap. If you would
rather close even that window, nothing stops you using a branch; the same gate
runs on `pull_request`.

### Why the two routes differ

Consider a single commit touching `validators/method_resolution_validator.py`
**and** `pages/products_page.py`, pushed to `main`:

- the workflow fires — `validators/**` is a watched path
- the full unit suite runs and passes
- the browser is never installed, and `tests/step_defs/` is never executed

The validator change is genuinely verified. The page object is not. It reached
`main` with nothing having run it, and the first execution will be inside an
unrelated story's PR — which is exactly the "a framework break shows up as a
red check on someone else's story" problem that the push gate was added to fix
in the first place.

That is the whole reason app-layer code takes a different route. It is not
about ceremony; it is about which files the push gate actually exercises.

### What runs, per event

| # | Situation | Workflow runs? | Unit | E2E | Agent 5 → Jira |
|---|---|---|---|---|---|
| 1 | Push to `main`, **runtime file** changed | yes | ✅ | ✅ | — |
| 2 | Push to `main`, framework only (`prompts/`, `validators/`, `core/`) | yes | ✅ | — | — |
| 3 | Push to `main`, docs only | **no** | — | — | — |
| 4 | Push to any non-`main` branch | **no** | — | — | — |
| 5 | Pull request (opened, synchronize, reopened) | yes | ✅ | ✅ (after earlier PRs' browser runs) | ✅ |
| 5b | Pull request changing only `prompts/`, `docs/` or Markdown | yes | ✅ | — | — |
| 6 | Manual dispatch | yes | ✅ | ✅ | — |
| 7 | Push to `main`, **detector crashed** | yes | ✅ | ✅ | — |
| 8 | **Nightly, on `main`** (03:10 IST, F-21) | yes | ✅ | ✅ (takes its turn with PRs) | — |

After a run on `main` - rows 1, 7, 8, and 6 when dispatched on `main` - the
`triage` job turns what still fails into defects, opens a pipeline health alert
for an outage and records flakes (F-22). Never on a pull request.

Rows worth explaining:

- **Row 3** — `docs/` is not a watched path, so no run is created at all. Nothing
  validates prose, and running the suite on a typo fix would burn CI for nothing.
- **Row 4** — the push trigger is `branches: [main]`, so a branch push is silent
  until you open a PR, at which point row 5 applies and everything runs. Open the
  PR straight away (a draft is fine) and every later commit is covered by
  `synchronize`.
- **Row 5** — Agent 5 posts only here, because only a pull request belongs to a
  story.
- **Row 7 — the E2E FAILS OPEN.** The browser steps test the detector's output
  `inventory != "false"`, not `== "true"` (`_gate()` in `scripts/qa_job.py`), so
  **only an explicit "no" skips them.** A crashed, skipped or empty output runs them. With
  the earlier `== 'true'`, a detector that died left the output empty, the
  browser silently skipped, and the job went green reporting "all unit tests
  passed" — an inventory change no browser had exercised, merged on a passing
  check. The detector is also allowed to fail (`allow_failure`), so it can only
  ever downgrade the run, never fail it.

**The summary always says why.** A push that legitimately skips the browser
used to report "All N tests passed" with no mention of it, which invites the
reader to assume the app tests passed too. The job summary now carries one of:

These are the notes verbatim, so you can recognise them in a run.

**Row 1 — a runtime file changed:**

> ✅ A runtime-affecting file changed, so the app E2E ran as well as the unit
> suite.

**Row 2 — nothing runtime changed.** This is the common one, and the reason it
exists: without it the summary read "All 639 tests passed" and said nothing
about the browser, which invites the reader to assume the app tests were among
them.

> ℹ️ **App E2E not run.** No runtime-affecting file changed in this push, so
> only the unit suite ran. The browser runs when `app_inventory/`,
> `config/config.yaml`, `pages/base_page.py` or either `conftest.py` changes —
> those are read while a test runs, so editing them changes what the existing
> tests do.

So a push touching only `validators/`, `core/` or `prompts/` gets this note and
a green tick, and both are correct: those files are read when an AGENT runs, not
when a test runs, so a browser would spend three minutes proving nothing.

**Row 7 — the detector failed:**

> ⚠️ **The change detector failed**, so the app E2E was run anyway rather than
> skipped. Its result is above. Check the *Detect runtime-affecting changes*
> step for the error — a force-push is the usual cause, since the previous SHA
> is then unreachable.

**Defensive — no verdict at all:**

> ⚠️ **The change detector produced no verdict**, so the app E2E was run rather
> than skipped.

Only on a push. A manual dispatch always runs the E2E.

**A pull request** has its own check (*Detect whether this pull request can
change a test result*). It skips the browser only when every changed file is
one no test reads — `prompts/` (agent prompts and the app-context notes),
`docs/`, Markdown; the rule is `core/test_runtime.py`. The typical case is a
context-update PR that rewrites notes only: it used to go red on a live-site
flake it could not have caused. The unit suite still runs, the report job
(Agent 5) is skipped, and the summary says:

> ℹ️ **App E2E not run.** This pull request changes only prompts, docs or
> Markdown - nothing a test reads while it runs - so only the unit suite ran,
> and no result is posted to Jira. Any other file runs the browser.

Any other file, an unknown path, an API error or an empty file list runs the
E2E (fail open). Agent 3 uses the same rule: on such a PR a green Agent 4 run
is not taken as evidence against a predicted test failure.

A detector failure is most often a **force-push**: `github.event.before` then
points at a commit that no longer exists, and `git diff` cannot resolve it.

**Which pushes run the E2E.** The test doesn't decide by folder — it asks
whether the file is **read while a test runs**. Change one of these and every
existing E2E test behaves differently, with no code change at all:

| File | Read at runtime by |
|---|---|
| `app_inventory/**` | `BasePage.sel()` resolves every selector here |
| `config/config.yaml` | `base_url`, `browser.timeout`, `headless` |
| `pages/base_page.py` | every page object inherits it |
| `tests/conftest.py` | the browser and the failure-evidence capture |
| `tests/step_defs/conftest.py` | every page-object fixture and the credential resolver |

**What does NOT run it,** despite being framework code: `prompts/**` and
`core/app_context.py`. Both are inputs to the AGENTS — they shape what gets
generated the next time an agent runs, and cannot alter code that already
exists. A browser run would spend three minutes proving nothing. They still get
the unit suite, which catches a deleted placeholder or a broken template.

The distinction is worth stating plainly, because "framework input" and
"runtime dependency" are not the same set. Neither conftest is an agent input,
yet together they ARE the E2E runtime; `core/app_context.py` is an agent input
that no test ever loads.

`tests/step_defs/**` is deliberately not watched as a whole — that directory
also holds Agent 2's generated step definitions, and including it would re-fire
this gate whenever a story PR merges, on files Agent 4 has already tested.

Two things worth knowing:

- **A manual dispatch runs everything except the story report.** That is the way
  to run the full suite against `main` without opening a PR — no story gets a
  spurious comment, because a manual run is not tied to one. On `main` its
  failures are triaged into defects like the nightly run's (F-22).
- **Agent 5 is skipped on push and on dispatch by design.** Its job is to
  report a story's result, and neither of those events belongs to a story.

### Two stories on one page object

Agent 2 reads the page objects that already exist before it writes, so a story
reusing an earlier story's page object sees its real method names rather than
inventing new ones. It reads the story's OWN branch first, falling back to
`main` — a re-run, or an `ai-update` on a story already coded, therefore sees
the methods that run wrote instead of renaming its own work.

It does not read ANOTHER story's open branch, and does not need to: Agent 2
never writes a file another open pull request is changing (`core/in_flight.py`).
Two stories both branch from `main` and Agent 2 writes whole files, so if both
rewrote one page object the second merge would conflict, or silently drop the
first one's methods. Instead the second story **waits**:

- before the plan: if another open PR already adds a scenario with the same
  title as one of this story's test cases (compared without the `[type]` tag),
  the story waits — no model call is spent;
- after the plan: if any file the plan writes (feature, step definitions, page
  object, an owner's file for a change story) is changed by another open PR,
  the story waits — only the plan call is spent, and it is recorded on the
  story's cost ledger as `Agent 2 (Coder, waiting)`;
- `ai-update` checks its feature file and step definitions before any model
  call, and any page object its orphan cleanup would edit;
- last, right before the branch is created (`run()` and `run_update()`): a
  **fresh** look at the open PRs against **every** file the batch commits -
  whoever wrote it (a regeneration's or a change story's orphan cleanup edits
  page objects no plan named) - and catching a PR opened while the story was
  generated. The model calls already made are recorded as waiting.

Waiting means: nothing is generated or committed, labels are unchanged, and one
comment on the story says which PR and which file or scenario
(`[agent2:waiting] …`, posted once per reason, not on every scan). The scan
summary shows `[WAIT]`, not `[FAIL]`. The next scan retries; once the other PR
merges, `main` holds its work and the story extends it (or skips the duplicate
scenario); once it is closed unmerged, nothing stands in the way. If the open
PRs cannot be read, the story proceeds as before (fail open). Your own story's
earlier PRs, and its context-update PR, never make it wait.

What still guards a page object:

| | |
|---|---|
| **In-flight wait** | Two open PRs never write the same file. |
| **Branch-aware read** | Handles the common case — the same story generated more than once. |
| **`validate_no_duplicate_page_object_methods`** | Fails the gate when one page object gains two methods meaning the same thing, comparing names by their meaning-bearing words so word order and filler do not hide it. |

The validator is deliberately narrow: `get_quantity` and `set_quantity` are an
accessor and a mutator, not a duplicate, so `get` and `set` are not treated as
filler. A false positive here would cost a repair attempt on correct code.

### Fix the branch, or fix the inventory?

A one-off correction belongs on the story's branch (Route 2). A *systemic* one
— the generator would make the same mistake on the next story — belongs in
`app_inventory/` or `prompts/`:

1. fix the inventory note or the prompt rule
2. merge it to `main` (Route 4)
3. add `ai-regenerate` to the story and dispatch Agent 2

Agent 2 branches fresh as `…-rev2` and leaves the old PR intact as a record.

Editing a branch by hand fixes one story. Fixing the inventory fixes every
story after it.

### What each check can and cannot prove

| Check | Trigger | Proves | Cannot prove |
|---|---|---|---|
| Unit suite (`agent4_runner.yml`) | push, PR, dispatch | Framework logic; the inventory is structurally sound — every `sel()` key exists, every declared family is real | That a selector resolves |
| App E2E (`agent4_runner.yml`) | PR (unless it changes only prompts, docs or Markdown), push to `main` touching a runtime file, dispatch | The application behaves as the story says | Whether other pages have drifted |
| `Inventory Health` (`inventory_health.yml`) | nightly, dispatch | Selectors actually RESOLVE against the live application | Whether behaviour is correct |

The middle row has no equivalent in ordinary software. A compiler proves your
code is internally consistent; it cannot prove that a selector still matches a
site someone else deploys. Every expensive failure so far lived in that gap — a
row index pointing at a checkbox column, an autocomplete whose first row is a
loading placeholder, a link whose accessible name was polluted by icon ligature
text. None would have failed to compile. All three took seconds to find with a
browser.

### Changes worth a local run first

Anything touching `app_inventory/` or `prompts/` is best proved locally before
it reaches CI at all — those are the changes the unit suite is weakest at:

```bash
python -m scripts.verify_locators --only-problems   # do the selectors resolve?
pytest tests/step_defs/ --headed -v                 # does the reference test pass?
```

Minutes and no tokens, against ten minutes and roughly a dollar for an agent
run that fails on the same thing.

### Branch protection

`main` is protected by a repository ruleset: changes arrive through a pull
request, and force-pushes and deletion are blocked. Repository admins are on the
bypass list, so an admin can still create branches and, if needed, push
directly; GitHub records each bypass. The agents write as their GitHub App
(F-30), which must be on the branch ruleset's bypass list too - or, until the
App is set up, with the owner's `GH_PAT`. A second ruleset on every branch restricts creating, updating and
deleting branches to the bypass list as well, so a collaborator who is not on it
cannot push a branch at all - widen it before adding one. While that ruleset's
targets include the default branch, every merge into `main` - an approved pull
request too - is recorded as a bypass of its *update* rule (11 Nov 2026: rule
suite "update - Cannot update this protected ref", result `bypass`). To merge an
approved pull request as an ordinary merge, exclude the default branch from it
(**Target branches → Exclude by pattern → Default branch**); `main` keeps its own
pull-request ruleset.

**Required check (X6).** `Agent 4 - Runner / Run Tests` is required before a
merge into `main` (set 14 Nov 2026; a red one shows the pull request as blocked): every pull request gets it (Agent 4 has no paths filter), and
a change story's expected failures no longer turn it red. Its last step (*Decide
the E2E result*, `scripts/finalise_junit.py --verdict --expected-failures`)
treats a failure whose story awaits its deployment (`awaiting-deployment`, see
*Waiting for a deployment*) as expected: the check passes with one notice per
test naming its story. Every other failure, an outage, an interrupted run and
the framework self-test still fail it. The tracker decides, with the triage's
rule (`core.defects.awaiting_deployment`); when it cannot be read, every failure
counts. To require it on a new repository (a repository admin, once):

1. Repository → **Settings** → left menu **Rulesets** (older layouts:
   **Rules** → **Rulesets**) → the ruleset that targets `main` (the
   pull-request one).
2. Tick **Require status checks to pass** → **Add checks** → type `Run Tests`
   and pick the one from **Agent 4 - Runner** (GitHub Actions).
3. Leave *Require branches to be up to date* off (each merge would re-run the
   E2E), then **Save changes**.

Admins on the bypass list can still merge a red pull request; GitHub records it
as a bypass.

## Branch naming

Agent 2 generates branches in the form:

```
auto/<JIRA-KEY>-<feature-name>
```

Examples:
- `auto/PRJ-5-login-validation`
- `auto/PROJ-123-cart-checkout`

### Why this convention

The Jira key in the branch name is **load-bearing**: Agent 5 extracts it via regex to know which Jira story to post results to. Without a key, Agent 5 can't close the loop — so it skips (gracefully, not as an error).

The regex is in `config/__init__.py`:
```python
JIRA_KEY_PATTERN = re.compile(r"\b([A-Z][A-Z0-9_]*-\d+)\b")
```

Works for any project prefix: `PRJ-1`, `PROJ-123`, `MOBILE-42`, `BACKEND-5678`, etc.

### What the validator enforces

`config.assert_valid_branch_for_pipeline(branch_name)` raises `InvalidBranchNameError` if no key is found. Agent 2 calls this before pushing — better to fail BEFORE creating a branch than to discover the gap downstream.

For ad-hoc human branches without a key (e.g., `feature/foo`): Agent 5 detects the missing key, logs a warning, and exits 0. The PR still gets normal CI but no Jira comment.

---

## Configuration

**config.yaml is checked against the framework's schema** (`config/config.schema.yaml`,
`core/config_schema.py`). Every agent checks it at start: a key of the wrong
type (`per_story_usd: "8"`) or a misspelt one (`enabeld:` - "did you mean
'enabled'?") stops the run with every problem listed; a key the framework never
reads is logged as a warning and ignored. `null` means "use the default".
`python -m scripts.onboarding_check` reports the same without running an agent;
`python -m scripts.setup` (and **Actions -> Setup check**) adds the repository's
settings, the agents' identity, the labels and the tracker's issue and link
types (P2-16, [REUSE_FOR_NEW_PROJECT.md](./REUSE_FOR_NEW_PROJECT.md#what-you-must-change-project-specific-touch-points)).
A map keyed by data (`components.aliases`, `status_workflow.on_label`,
`defects.trace_owners`, ...) accepts any key. Adding a setting to the code means
adding its key to the schema: the unit suite fails otherwise.

### Environment variables (`.env`)

| Variable | Required | Used by | Notes |
|---|---|---|---|
| `JIRA_URL` | yes | All Jira-touching agents | e.g., `https://yoursite.atlassian.net` |
| `JIRA_EMAIL` | yes | Same | Your Jira account email |
| `JIRA_API_TOKEN` | yes | Same | Create at id.atlassian.com → Security → API tokens |
| `JIRA_PROJECT_KEY` | yes | Same | e.g., `SCRUM`, `PROJ` |
| `JIRA_BOARD_ID` | no* | Agents 1, 2 (scan) | Numeric board ID. *Required only when config.yaml uses `sprint: "auto"`. Find it in the board URL: `.../boards/<ID>` |
| `LLM_PRICE_INPUT_PER_1M` | no | All LLM agents | USD per 1M **input** tokens (repo **Variable**, not secret — e.g. `3.00`). Enables real cost numbers in logs and the story cost ledger. Unset → tokens still logged, cost shows "n/a". |
| `LLM_PRICE_OUTPUT_PER_1M` | no | All LLM agents | USD per 1M **output** tokens (e.g. `15.00`). Set both or neither. |
| `pricing.models` (config.yaml, not an env var) | no | All LLM agents | Price per model, USD per 1M tokens: `{<model>: {input_per_1m, output_per_1m}}`. Each call is priced at the model that answered it (exact name, else the longest listed name it starts with); a model not listed uses the two variables above. List the light and fallback models so their calls are priced right (P1-14). Which models are proven: [TESTED_MODELS.md](./TESTED_MODELS.md) |
| `OPENAI_API_KEY` | yes* | All agents (LLM) | Your model endpoint's API key. *The built-in `openai_compatible` provider's names (config.yaml `model_provider.type`, the default); another provider declares its own (REUSE_FOR_NEW_PROJECT.md, "Another model provider") |
| `OPENAI_API_BASE` | yes* | Same | Base URL of your OpenAI-compatible API endpoint (*as above) |
| `LLM_MODEL` | no | Same | Model name sent to the provider. Unset: `model_provider.default_model` in config.yaml |
| `GITHUB_TOKEN` | yes | Agents 0, 2, 3, 5 and the sweeper | Locally: a personal token with `repo` scope. In CI: the agents' identity - the GitHub App's per-job token, else `GH_PAT` ([Agent identity](#agent-identity-the-agents-github-app-f-30)) - for Agents 0 and 2 (its review fix included), Story Done on merge, the health check and the sweeper, so the PRs they open and the fixes they push trigger workflows; Agents 3 and 5 use the built-in token |
| `REVIEW_FIX_TEXT` | no | Agent 2 review fix | The review's or `/fix` comment's text; the workflow passes the event's text here, never on a command line |
| `GITHUB_REPO` | yes | Same | `<owner>/<repo>` format |
| `BASE_URL` | no | Tests at runtime | Override `config.yaml`'s base_url (and a `QA_ENV` profile's) |
| `QA_ENV` | no | Tests, the application check, the inventory tools, the agents | Name of an `environments` profile in config.yaml: its `base_url`, and logins `APP_USER_<ROLE>_<SUFFIX>` / `APP_PASSWORD[_<ROLE>]_<SUFFIX>` (`credentials_suffix`; the plain variables when those are not set). A name with no profile stops the run. In CI: the repository variable `QA_ENV` (P1-12, `core/test_run.py`) |
| `APP_USER_<ROLE>_W<n>` | with `test_run.test_data: per_worker` | Tests run in parallel | Parallel worker *n*'s own account (1 .. `test_run.workers`), with `APP_PASSWORD[_<ROLE>]_W<n>`; a worker never falls back to the shared account. A secret of that name is all it takes: every `APP_USER_*` / `APP_PASSWORD*` secret reaches the runs by its name (`scripts/app_secrets.py`, P1-11) |
| `PLAYWRIGHT_HEADLESS` | no | conftest | `true`/`false` — overrides config.yaml |
| `STORY_KEY` | no | Agent 5 | Manual override for story resolution (`JIRA_STORY_KEY`, its former name, is still read) |
| `PR_NUMBER` | no | Agents 3, 5 | Manual override for PR detection |

Validation: every agent calls `validate_required_env(...)` at startup. Missing vars produce a clear `MissingEnvVarError` listing ALL missing names — not just the first.

### `config.yaml` structure

```yaml
app_under_test:        # The application being tested (the SINGLE decoupling point)
  name: ...
  base_url: ...
  inventory_file: ...
  reference_files:     # files Agent 2/3 use as the style baseline
    feature: ...
    step_def: ...
    page_object: ...
  reserved_paths:      # files Agent 2 must NEVER overwrite
    - ...
  extendable_paths: [] # extra files Agent 2 may EXTEND, never recreate
  auto_extend_page_objects: true   # committed page objects are extendable automatically

browser:               # Playwright settings (headless, viewport, timeout, slow_mo,
                       # navigation_retry_delays_ms: waits before retrying a 5xx/429 page load)

# The base URL is app_under_test.base_url only (tests, agents and the
# application check read it; BASE_URL in the environment overrides it).

# Logins are not kept here: APP_USER_<ROLE> / APP_PASSWORD[_<ROLE>] in .env and
# GitHub Secrets, resolved by the `credentials` fixture. Only the roles' names
# are (test_run.login_roles), for a project's copy of the pipeline.

test_run:              # how the browser tests run (P1-11, P1-12; core/test_run.py)
  test_data: shared    # shared: one test at a time, pull requests take turns (default)
                       # test_owned: each test creates its data - parallel, no turns
                       # per_worker: parallel, worker n signs in as APP_USER_<ROLE>_W<n>
  workers: 1           # pytest-xdist workers; 1 whenever test_data is shared
  browsers: [chromium] # chromium, firefox, webkit: every test once per browser
  login_roles: [member] # the roles whose logins `sync` names in a project's workflows; [] = no login

environments: {}       # profiles QA_ENV selects: {<name>: {base_url, credentials_suffix}}

agents:
  agent1_analyst:
    selection: { ... } # JQL filter for --scan mode
    completion_label: ...
    max_stories_per_run: ...

  agent2_coder:
    selection: { ... }
    regenerate_selection: { ... }   # for ai-regenerate flow
    completion_label: ...
    regenerate_label: ...
    update_label: ...
    incomplete_label: ...           # an approved test case with no scenario (F-13)
    max_stories_per_run: ...
    review_fix: { enabled, command: "/fix", branch_prefix: "auto/", max_files: 6 }
    coverage_audit: true            # 1 call after the gate: what a scenario leaves unchecked (F39)
    step_fidelity_audit: true       # 1 call after the gate: a step whose code reads another element
    suggest_reserved_methods: true  # a refusal for a reserved page object's missing method
    suggest_reserved_methods_max: 3 #   carries a drafted method, never committed (E289)

  agent0_impact:                    # off / shadow / live - see "Change stories"
    enabled: ...
    shadow_mode: ...
    reconcile:
      closed_scans: 2           # scans that must see a close before the undo
      no_pr_days: 14
      reset_labels: [ai-processed, human-approved, ai-coded, ai-incomplete, tests-run]
      story_reset_labels: [human-approved, ai-coded, ai-incomplete, tests-run]
    context_update: { enabled: ..., branch_prefix: "context-update/",
                      additions: true, max_addition_chars: 1500,
                      module_budget_chars: 8000 }
    inventory_update: { enabled: true, branch_prefix: "inventory-update/",
                        max_additions_per_page: 20, hold_ratio: 0.5, code_dirs: [pages, tests],
                        layout_min_pages: 3 }

status_workflow:                    # board columns per label, Done on merge
  on_label: { ai-processed: "In Progress", ai-coded: "In Review", impact-reverted: "To Do" }
  on_merge: "Done"
  on_close_unmerged: "To Do"     # a new story reset by reconcile (F-16)

pipeline_health:                    # the watched issue and its checks (F-23)
  { enabled, issue_type: "Task", summary: "Pipeline health", label: "pipeline-health",
    consecutive_failures: 3, expiry_warn_days: 14, model_check: "completion", spend_keep_days: 35 }
flaky_tests: { enabled: true, window_days: 14 }                         # F-19
defects:                            # failures on main (F-22)
  { enabled, issue_type: "Bug", label: "ai-defect", passing_label: "ai-defect-passing",
    open_statuses: [To Do, In Progress, In Review], max_new_per_run: 10,
    only_after_retry: true,         # a defect only for a test that failed twice
    trace_links: true, copy_components: true, unmapped_label: "ai-defect-unmapped",
    trace_owners: { <feature file>: <story> } }   # files that cannot carry markers
app_health:                         # the application health check's timing
  { wait_minutes: 8, interval_seconds: 60, element_timeout_ms: 15000 }
                                    # WHAT it checks: app_under_test.health_check
budget:                             # model spend (F-24); every selection excludes hold_label
  { enabled, per_story_usd: 8, per_day_usd: 100, warn_at: 0.5, timezone: "UTC",
    hold_label: "budget-hold" }
usage_ledger: { store: "auto" }     # F-31: hidden properties + one cost comment per
                                    # attempt; "comments" = [LLM-USAGE] per run
```

The four operational blocks are read by `core/ops_settings.py`: a missing or
malformed block falls back to these defaults and never stops a run.

### `extendable_paths` and `auto_extend_page_objects`

An extendable page object may be extended by Agent 2 - new methods added, none
removed - but never created from scratch.

**Every page object already committed under `pages/` is extendable
automatically** (`app_under_test.auto_extend_page_objects: true`, the default),
except reserved files and `base_page.py`. Agent 2 runs on a checkout of `main`,
so "committed" means merged. Three things follow:

- **Nothing needs listing after a merge.** The next story touching that page
  extends the file. Without this, the file was Tier-3 NEW and the next story
  regenerated it whole, which could drop a method another story relies on.
- **A wrong "new file" flag is corrected, not fatal.** If the plan marks an
  existing page object `is_new_file=True`, Agent 2 sets it to `False` and
  extends the file, logging the correction.
- **Removing a method is refused.** `validate_extended_page_objects_keep_methods`
  compares each generated page object with its committed version. A removed
  method, or a changed parameter list, goes back to the model through the
  repair loop, and blocks the run if it survives. A new parameter is allowed
  only at the end and with a default.

`extendable_paths` remains for files the automatic rule cannot see. List a file
only once it is on `main`: a listed file that does not exist yet still stops the
story that has to create it ("LLM marked existing extendable file(s) as new").
Set `auto_extend_page_objects: false` to go back to list-only behaviour.

### Sprint scoping

Every scan (Agent 1 and all three Agent 2 passes) is scoped to a sprint via
the `sprint:` key present in each selection block:

| Value | Behavior |
|---|---|
| `"auto"` *(default, recommended)* | Resolves the currently **active** sprint from Jira at runtime via `JIRA_BOARD_ID`. **Zero config changes at sprint boundaries** — when your Scrum master starts Sprint 11, the scans follow automatically. Degrades gracefully: if the board ID is missing or no sprint is active, a warning is logged and the scan spans all sprints. |
| `"openSprints"` | Uses Jira's `sprint in openSprints()` JQL alias. Same effect as auto but needs no board ID; the resolved sprint name won't appear in logs. |
| `"Sprint 10"` | Exact sprint name — pin scans to one specific sprint (useful for retro analysis or parallel-sprint boards). |
| *(key omitted)* | No sprint filter; scans across all sprints (pre-sprint-scoping behavior). |

One-off overrides without editing config: `--sprint "Sprint 10"` on the CLI
(`python -m agents.agent1_analyst --scan --sprint "Sprint 10"`), or the
`sprint` input in the GitHub Actions "Run workflow" dialog. Priority:
CLI/workflow input > config.yaml > no filter.

Finding your board ID: open your board in Jira; the URL contains
`.../jira/software/projects/<KEY>/boards/<ID>` — that number is `JIRA_BOARD_ID`.

### CI secrets

For GitHub Actions, set the same names under repo Settings → Secrets and
variables → Actions.

The workflows name neither the tracker's nor the model provider's settings:
`.github/actions/tracker-settings` and `.github/actions/model-settings` hand
each job whatever the configured adapter declares, from the secrets, else
the variables. The names below are the default adapters' (Jira,
`openai_compatible`).

**Credentials go on the Secrets tab; identifiers go on the Variables tab.**
The split is not cosmetic. GitHub masks every occurrence of a secret's VALUE
anywhere in a log, so a short or numeric identifier redacts itself everywhere
it appears. A board id of `1` stored as a secret turns this:

```
12:52:00 [INFO] ... in=31294 out=1295 ... cost=$1.3616
```

into this:

```
***2:52:00 [INFO] ... in=3***294 out=***295 ... cost=$***.36***6
```

Timestamps, token counts, costs and issue keys all become unreadable, and
nothing is protected — a board id and a project key appear in every Jira URL.

| Tab | Names |
|---|---|
| **Secrets** | `JIRA_API_TOKEN`, `JIRA_EMAIL`, `OPENAI_API_KEY`, `GH_APP_PRIVATE_KEY` (the agents' GitHub App), `GH_PAT` (only until the App is set up), and one `APP_USER_<ROLE>` per login role the features name with `APP_PASSWORD[_<ROLE>]` (for example `APP_USER_MEMBER`, `APP_PASSWORD`) - handed to the browser runs by their names (`.github/actions/app-secrets`), no workflow lists them |
| **Variables** | `JIRA_URL`, `JIRA_PROJECT_KEY`, `JIRA_BOARD_ID`, `GH_REPO`, `GH_APP_CLIENT_ID` (the agents' GitHub App), `OPENAI_API_BASE`, `LLM_MODEL`, `LLM_MODEL_FALLBACK` (optional: the model a provider outage falls back to; unset - the light model for steps on the main model and the main model for the others, see *When something fails*), `LLM_MODEL_LIGHT` (optional: a cheaper model for Agents 1 and 5, and for single light calls: the exploration's link choice (PW1) and a selector heal (PW2), each proposed in a pull request a person reviews; the draft of a method a reserved page object lacks (E289, comment text, never committed); and the health check's probe), both `LLM_PRICE_*` |

The workflows reference them as `${{ secrets.NAME }}` and `${{ vars.NAME }}`
respectively; `tests/unit/test_workflow_secrets.py` fails if an identifier is
moved back to Secrets. Three groups are not named in any workflow: the
tracker's settings (`JIRA_*` here) are the names its adapter declares, handed
to each job by `.github/actions/tracker-settings` from either tab; the model
provider's (`OPENAI_*` here) likewise by `.github/actions/model-settings`; and
the login secrets (`APP_USER_<ROLE>`, `APP_PASSWORD...`) are handed to the
browser runs by their names (`.github/actions/app-secrets`). Another tracker,
model provider or login role therefore needs no workflow edit.

A project in its own repository gets workflows written for it: `sync` names, in
each of these steps, only the secrets its adapters declare and the logins of
the roles in `test_run.login_roles` (every environment's and worker's
variables of each), where the framework's own workflows hand the step the
repository's secrets as one object. After a change of `tracker.type`,
`model_provider.type`, `test_run` or `environments`, run `sync` again and
commit the result; `sync --check` (Agent 4, on every pull request) fails until
then, and the Setup check fails on a login secret whose role is not declared.
Without `test_run.login_roles` the login steps are still handed every secret;
so is a step with more names than GitHub takes in one input (over some 200: twenty
roles on ten workers). The sync writes nothing when it cannot tell the names -
the config cannot be read, or an adapter module does not load - and says why.

### Agent identity: the agents' GitHub App (F-30)

The agents write to the repository - branches, files, pull requests, comments,
review replies - with one token, created by the step
`.github/actions/agent-identity` at the start of every job that writes:

- **With a GitHub App** (`GH_APP_CLIENT_ID` variable + `GH_APP_PRIVATE_KEY` secret):
  an installation token for this repository, created per job, valid one hour
  and revoked when the job ends. The agents' pull requests and comments are the
  App's (`<app-name>[bot]`), so **you review them like a colleague's**:
  inline comments and **Request changes** (which starts Agent 2's review fix),
  **Approve**, and a required approval becomes possible. Nothing expires to be
  rotated: the private key does not expire.
- **Without it** (`GH_APP_CLIENT_ID` empty): `GH_PAT` as before - the agents write
  as the token's owner, a warning in every run says so, and that person must
  use `/fix` instead of Request changes (GitHub lets no author review their own
  pull request).

A configured App that cannot create a token (wrong key, not installed, a
permission missing) **fails the run**; it never falls back to `GH_PAT` quietly,
which would switch the agents back to a person's identity unnoticed.

**Setting it up (once, by the repository owner).** About 15 minutes. You need
to be the repository's owner (or an organization owner). Done in this order;
each part says what you see and what to leave alone.

**Part A - Create the App** (`github.com/settings/apps/new`)

Open it from GitHub: your profile picture (top right) → **Settings** → at the
very bottom of the left menu **Developer settings** → **GitHub Apps** →
**New GitHub App**. (For an organization: the organization's **Settings** →
**Developer settings** → **GitHub Apps**.) The form is one long page:

1. **GitHub App name** - any name not taken on GitHub, e.g. the repository's
   name (this project's App is `multi-agent-test-automation`). The agents will
   appear as `<name>[bot]` on pull requests and comments.
2. **Homepage URL** - the repository's address,
   `https://github.com/<owner>/<repository>`. Required, not used.
3. **Identifying and authorizing users** (Callback URL, "Expire user
   authorization tokens", "Request user authorization (OAuth)...") - leave as
   they are. The agents never act for a signed-in user.
4. **Post installation** - leave as it is.
5. **Webhook** - **untick "Active"**. The agents start from GitHub Actions,
   not from webhooks; the Webhook URL box then disappears.
6. **Permissions → Repository permissions** - a long, alphabetical list. Every
   row has a dropdown on the right reading **Access: No access**. Change
   exactly four:

   | Row | Set to | Why the agents need it |
   |---|---|---|
   | **Actions** (first row) | **Read-only** | Read workflow runs and their artifacts (Agent 0's nightly snapshot, the health check, the sweeper) |
   | **Contents** | **Read and write** | Create branches, write files and commits |
   | **Issues** | **Read and write** | Conversation comments on pull requests (GitHub keeps them as issue comments) |
   | **Pull requests** | **Read and write** | Open, close and reopen pull requests; reply in review threads |

   **Metadata** turns to *Read-only* by itself as soon as you set the first
   one - GitHub requires it; nothing to do. Leave **every other row** on
   *No access* - including the rows that start with "Agent" (Agent secrets,
   Agent tasks, Agent variables): they are GitHub's own features, not ours.
   Asking for less than these four makes the agents' runs fail; asking for
   more is never needed.
7. **Organization permissions** and **Account permissions** (further down) -
   leave everything on *No access*.
8. **Subscribe to events** - tick nothing.
9. **Where can this GitHub App be installed?** - **Only on this account**.
10. **Create GitHub App**. You land on the App's settings page.

**Part B - The Client ID and the private key** (the App's settings page,
`github.com/settings/apps/<name>`)

11. **General** (left menu) - near the top: **Client ID**, a text starting
    with `Iv`. Copy it; it is needed in Part D. It is not a secret.
12. The private key. Depending on GitHub's layout it is either at the bottom of
    **General** under *Private keys*, or under **Credentials** (left menu) →
    **Key pairs** tab. Click **Generate a private key**.
    - Nothing appears on the page: **the browser downloads the key at once**
      as a file named like `<name>.<date>.private-key.pem` - see Chrome's
      download icon (↓, top right) or your **Downloads** folder.
    - The page then shows the key count (*Key pairs: 1*) and its fingerprint,
      never the key itself; GitHub cannot show or download it again. If the
      file is lost, generate a new key and delete the old one in the same list.
    - The **Client secrets** tab beside it is something else (sign-in for
      users): **do not create a client secret** - the agents do not use one.

**Part C - Install the App on the repository**

13. App settings → **Install App** (left menu) → **Install** next to your
    account → **Only select repositories** → **Select repositories** → this
    repository → **Install**.
14. You land on `github.com/settings/installations/<number>`. It should show
    *Read access to actions and metadata*, *Read and write access to code,
    issues, and pull requests*, and under **Repository access** *Only select
    repositories* with this one repository. A greyed-out **Save** only means
    there is nothing new to save.
    - **No bot appears anywhere yet - that is expected.** GitHub shows
      `<name>[bot]` only when the App does something: the first pull request,
      commit or comment the agents make with it.

**Part D - Give the repository the two values**

15. Repository → **Settings** → left menu **Secrets and variables** →
    **Actions** (`github.com/<owner>/<repository>/settings/secrets/actions`).
    The page has two tabs, **Secrets** and **Variables**.
16. **Secrets** tab → **New repository secret**:
    - **Name:** `GH_APP_PRIVATE_KEY`
    - **Secret:** open the `.pem` file in Notepad (right-click → *Open with* →
      *Notepad*), press **Ctrl+A**, **Ctrl+C**, and paste. It must run from
      `-----BEGIN RSA PRIVATE KEY-----` to `-----END RSA PRIVATE KEY-----`,
      those two lines included.
    - **Add secret.** It now shows in the list with a lock; its value is never
      shown again.
17. **Variables** tab → **New repository variable**:
    - **Name:** `GH_APP_CLIENT_ID`
    - **Value:** the Client ID from step 11.
    - **Add variable.**
18. Close Notepad without saving and delete the `.pem` from Downloads (or move
    it somewhere private). Never paste the key into a chat, an issue or a
    commit; GitHub holds it from now on.

The names start with `GH_`, like `GH_PAT` and `GH_REPO`: they are GitHub's -
not the application under test's `APP_USER_<ROLE>` and `APP_PASSWORD[_<ROLE>]`,
which sit in the same list.

**Part E - Let the App create branches**

19. Repository → **Settings** → left menu **Rulesets** (under *Code, planning,
    and automation*; older layouts: **Rules** → **Rulesets**). Open the ruleset that
    applies to **all branches** and restricts creating, updating and deleting
    branches (not the one for `main`).
20. **Bypass list** → **Add bypass** → under **Apps**, the App's name → **Add
    selected** → **Save changes** at the bottom. Without this, every agent run
    that creates a branch is refused. The App never pushes to `main`, so the
    `main` ruleset needs no change.

**Part F - Check it, then retire GH_PAT**

21. **Actions** → **Pipeline health** → **Run workflow** → branch `main` →
    **Run workflow**. Open the run → job *check* → step *Agent identity*. It
    should say **"The agents write as the GitHub App `<name>[bot]`."** - and a
    `credential-expiry:repo-host` alert on the health issue, if there was one,
    closes (an App's token has nothing to expire).
    - The step **fails** with a reason: see Troubleshooting, *Agent identity
      fails*. The run stops before any agent writes - it never quietly uses
      `GH_PAT` instead.
    - It shows the warning **"Agents write as a person"**: the variable
      `GH_APP_CLIENT_ID` is missing or misspelt.
22. The next agent pull request is opened by `<name>[bot]`: on it you can now
    leave inline comments and press **Request changes** (Agent 2's review fix
    starts), **Approve**, and merge it. The merge is an ordinary one only when
    the all-branches ruleset excludes the default branch (see *Branch
    protection*); otherwise GitHub records it as a bypass.
23. Once that works: delete the `GH_PAT` secret and revoke the token on
    GitHub (profile → Settings → Developer settings → Personal access tokens).
    Optionally remove yourself from the rulesets' bypass list and require an
    approval on `main` - a person's; the agents cannot approve their own pull
    requests either.

**To undo** at any time: empty or delete the `GH_APP_CLIENT_ID` variable - the
agents go back to `GH_PAT` (while it exists), with the warning in every run.

Other repository hosts have the same idea under other names (a GitLab project
access token's bot user, an Azure DevOps service principal): see
[REUSE_FOR_NEW_PROJECT.md](./REUSE_FOR_NEW_PROJECT.md#the-agents-identity-on-another-repository-host).

### LLM token & cost tracking

Token usage and cost are tracked as two separate quantities. Tokens are
exact (reported by the API per call); cost is derived from the
`LLM_PRICE_*` variables above.

- **Per run:** every LLM call logs its own tokens plus running totals; each
  story run ends with two lines in the Actions log — `LLM TOKEN USAGE [...]`
  and `LLM COST [...]` (input + output cost shown separately).
- **Per story, end to end:** each LLM-using agent (0, 1, 2, 3, 5, and the
  review fix) records one ledger entry on the Jira story after it finishes.
  Where it is kept depends on the tracker (`usage_ledger.store`, F-31):
  - **Property ledger** (default on Jira): every entry is a hidden issue
    property, and the story shows **one cost comment per attempt**, edited in
    place after every run - one row per agent with its modes and run count
    (`Agent 2 (Coder): initial, review fix ×2`), the total, and the story
    budget line. Nobody is notified of the edit where the account may switch
    the notification off (a Jira project administrator); otherwise the edit
    notifies, as a new comment would. Agent 5's report carries one line - the
    total so far and a link to the cost comment - instead of the table.
  - **Comment ledger** (`usage_ledger.store: comments`, or a tracker without
    issue properties and comment editing): the original behaviour - one
    machine-parseable `[LLM-USAGE]` comment per run, and Agent 5 appends the
    **"End-to-end LLM usage & cost"** table (one row per agent run plus a
    TOTAL row) to every report.
  Either way it is the actual measured cost of taking the story from
  `ai-ready` to a tested, reported PR; for a change story it includes Agent 0
  (analysis and context update).
- Dry runs never record ledger entries. Recording and reading are
  best-effort: a Jira hiccup can't fail a pipeline run. If some runs had
  no pricing configured, the total is marked as a lower bound (token
  totals remain exact).

#### What gets tracked when a story goes through the pipeline

Cost tracking is fully automatic — no per-story action is ever needed.
For a fresh story (e.g. PRJ-25) the lifecycle looks like this (property
ledger; with the comment ledger each "entry" is an `[LLM-USAGE]` comment):

| Stage | You do | Tracked automatically |
|---|---|---|
| 1. Create story, add `ai-ready` (or `impact-check` for a change story) | manual | — |
| 1b. Change story only: Agent 0 analyses it | nothing | an `Agent 0 (Impact Analyst)` entry (analysis, and the context update at hand-over); the cost comment opens. A new attempt after downstream agents ran starts with a reset; Agent 1 keeps Agent 0's entries rather than resetting over them |
| 2. Agent 1 picks it up (cron) | nothing | Actions log: per-call tokens + `LLM TOKEN USAGE` / `LLM COST` summaries; an `Agent 1 (Test Designer)` entry; the cost comment opens (or is brought up to date) |
| 3. Review TCs, add `human-approved` | manual | — |
| 4. Agent 2 generates code, opens PR | nothing | Summary lines + an `Agent 2 (Coder, initial)` entry; the cost comment is edited |
| 5. Agent 3 reviews the PR | nothing | Derives the story key from the `auto/<KEY>-` branch; an `Agent 3 (Reviewer)` entry |
| 6. Agent 4 runs the tests | nothing | No LLM calls — correctly contributes $0 (nothing recorded) |
| 7. Agent 5 reports results | nothing | Its report says the cost so far in one line, linking the cost comment; then its own entry |

When the pipeline completes, the story itself carries the answer: the cost
comment (or, with the comment ledger, Agent 5's table) shows the actual
measured cost of that story — total calls, exact input/output tokens, and
dollars at the configured rates.

Each story's cost is its own: every story an agent runs (Agents 0, 1 and 2,
scan or single story) starts with the usage counter at zero, and a story that
**fails** part-way records what it spent as `<agent> (failed)` on that story -
it used to land in the next story's numbers in the same scan.

Rework is included in the lifetime total: a later `ai-update` or
`ai-regenerate` run records another entry (e.g. `Agent 2 (Coder,
incremental update)`), and the cost comment counts it — so the total reflects
the story's true lifetime cost, not just the first pass. A story reset to
`ai-ready` and drafted again starts a **new attempt**: the cost comment of the
old attempt gets a closing line saying why and keeps its figures; the next run
opens a new one counted from zero (with the comment ledger: a `[LEDGER-RESET]`
comment). A story whose earlier Agent 1 runs all FAILED (they wrote nothing -
out of output room, say) is not a new attempt when `ai-ready` is added again:
the retry's cost joins theirs.

Prerequisites for full numbers (one-time): the two `LLM_PRICE_*`
variables are set and runs are real (not `--dry-run`). The cost comment is
current after every run, so a story that stops before Agent 5 (blocked,
waiting, held by its budget) still shows what it spent. Stories costed before
the property ledger keep their `[LLM-USAGE]` comments: they count until the
story's next reset.

**Budgets (F-24).** The same numbers are enforced: `budget.per_story_usd` for a
story's cost since its ledger's last reset, `budget.per_day_usd` for every model
call of the day, checked before each call. The prices are needed for that too -
without them nothing is enforced, and the log says so once. See
[Operating the pipeline → Spend budgets](#spend-budgets-f-24).

---

## Running the pipeline

### Local dev (one story at a time)

```bash
# 0. (change story only) Analyse the impact
python -m agents.agent0_impact --story PRJ-5 --dry-run     # print the report

# 1. Generate test cases
python -m agents.agent1_analyst --story PRJ-5 --dry-run    # preview
python -m agents.agent1_analyst --story PRJ-5              # commit to Jira

# 2. Approve in Jira (add label: human-approved)

# 3. Generate code + open PR
python -m agents.agent2_coder --story PRJ-5 --dry-run      # preview
python -m agents.agent2_coder --story PRJ-5                # opens real PR

# 4. Agents 3, 4, 5 run automatically when the PR opens (via GitHub Actions)
#    Or trigger manually:
python -m agents.agent3_reviewer --pr 12 --dry-run
python -m agents.agent5_reporter --story PRJ-5 --reports-dir reports/ --dry-run
```

### Scan mode (production)

```bash
python -m agents.agent1_analyst --scan        # processes all stories with ai-ready label
python -m agents.agent2_coder --scan          # processes all approved stories
python -m agents.agent0_impact --scan         # impact-check stories + hand-overs
python -m scripts.impact_reconcile            # settle impact-applied stories
# Both take --dry-run: the real code runs against a tracker and repo host that
# perform no writes (core/dry_run.py) and prints every write it would make.
```

Selection rules come from `config.yaml`'s `agents.<name>.selection` block.

### CI schedule

| Workflow | Schedule (IST) | Also |
|---|---|---|
| Agent 1, Agent 2 | every 30 min, weekdays: Agent 1 10:07–19:07, Agent 2 10:12–19:12 - **GitHub starts only some of these** (below) | Run workflow; started by the hand-off; `repository_dispatch` (`agent1_analyst` / `agent2_coder`) |
| Agent 0 story scan | every 30 min, weekdays 10:02–19:02 | — |
| Agent 0 scan + reconcile | weekdays 10:45 | Run workflow (`mode` = `scan`, the default; optional `story_key` - analyse and reconcile that story only; `force` with `story_key` - analyse it even if unchanged since its last report; `dry_run` - every job prints its writes and makes none) |
| Agent 0 nightly drift | started by Inventory Health with its report (X10) - no schedule of its own | Run workflow with `mode` = `drift` (optional `dry_run`; blank `drift_report_run` checks the inventory itself; a `story_key` stops the run with an error, since drift analyses the inventory, not a story) |
| Agent 0 code change | on PRs touching `pages/**`, `app_inventory/**` | — |
| Agents 3, 4 + 5 | on PR opened / synchronize / reopened | Run workflow |
| Inventory Health | daily 08:00 (02:30 UTC): the one nightly crawl; hands its report to Agent 0's drift job | Run workflow (optional `page`: one page, not handed on) |
| Agent 1 - Map acceptance coverage | never on its own | Run workflow: `stories` or `all`, optional `force`, `dry_run`, `limit` (C4) |
| Agent 4 nightly run on `main` + defect triage | daily 03:10 (21:40 UTC) | Run workflow on `main` |
| Pipeline health check | daily 08:50, 12:50, 16:50 | Run workflow (`dry_run` prints the findings only) |
| Sweeper | weekdays hourly, 10:05–19:05 | `dry_run` input |
| Story Done on merge | on PR closed with `merged == true`: Done, then the notes addition - for a story branch that is not Agent 2's (`auto/`) only when the PR adds or changes one of the story's marked scenarios (a person's fix for a refused story is not its code); a merged page-exploration PR starts Agent 2 on its story (PW1) | Run workflow: `branch` (the merged head branch), optional `dry_run` (prints the card move and the notes addition's body; writes nothing) |

### Deleting closed issues (by hand)

Only **throw-away** issues are deleted - validation stories, dummy defects.
A real defect is closed, never deleted: it is the history the defect trend
and density are built from (D10; on 13 Nov 2026 24 closed defects the nightly
run had raised were deleted, and their history with them). So a throw-away
issue carries the label `cleanup.delete_label` (`test-data`); give it to such
issues only. Agent 1 gives it to the test cases it creates for a story that
carries it, so a throw-away story's test cases go with it.

The *Delete closed issues* workflow (`.github/workflows/delete_issues.yml`,
`scripts/delete_issues.py`): *Run workflow* -> keys `PRJ-1, PRJ-2`, confirm
`DELETE`. It deletes only issues in the done category, without sub-tasks and
with the `test-data` label, at most 50 a run, reports each key, and fails
when it kept any. Deletion cannot be undone; close an issue and label it
first to make it eligible. The tracker account needs the project's *Delete
issues* permission. The defect history (D7) leaves `test-data` issues out.

**Reverting a validation run on a real story.** A live check proves a change
on an existing story, which must then be back as it was. Labels, status and
links are put back from Jira's own screen; the test cases the run created are
closed, labelled `test-data` and deleted as above. What Jira's screen cannot
undo - the agents' comments, and the hidden issue properties behind the cost
ledger (`llm.usage.*`, `llm.reset.*`, `llm.comment`), the report fingerprint
(`agent5.report`) and the results trend (`trend.*`) - the *Revert issue
writes* workflow does (`.github/workflows/revert_issue_writes.yml`,
`scripts/revert_issue_writes.py`, by hand only): one issue, the comment ids
to delete, the property keys to delete, the properties to set back as a JSON
object (`{"llm.comment": {"ref": "<the earlier cost comment>"}}`), confirm
`REVERT`. Every comment id must be a comment of that issue (the tracker's
`delete_comment` capability; Jira answers 404 for another issue's) and every
property to delete one it has; anything else is reported and left alone, at
most 50 items a run, and the run fails when an item was not done. Record the
issue's comments and properties before the validation, so the lists are
exact. A deleted comment cannot be restored.

### Scheduled runs that do not start (X8)

GitHub may delay a scheduled run by hours or drop it, most on a quiet
repository - on 10-12 Nov 2026 Agent 1's schedule asked for about 20 runs a
weekday and GitHub started 3, with gaps of 17 hours. A run that never starts
fails nothing, so the pipeline health check (F-23) watches the starts
themselves, per scheduled workflow, over `pipeline_health.schedule_window_hours`:

- **none started** although the schedule asked for at least
  `schedule_min_expected`: alert `workflow-not-starting:<file>`;
- **fewer than `schedule_min_share`** (default 25%) of the runs asked for
  started: alert `workflow-starting-rarely:<file>`.

Both close by themselves when the starts come back. The hand-offs and *Run
workflow* keep working meanwhile. If the alert persists, start the critical
workflows from outside GitHub - the same web request as the approval rule
below, on a schedule. In Jira: *Project settings → Automation → Create rule* -
trigger **Scheduled** (for example every 30 minutes, weekdays, working hours)
→ action **Send web request**: `POST https://api.github.com/repos/<owner>/<repo>/dispatches`,
headers `Accept: application/vnd.github+json` and `Authorization: Bearer <token>`,
body `{"event_type": "agent1_analyst"}` (a second rule, or a second action,
with `agent2_coder`). Any outside scheduler that can send that request works
the same way. The token stays in the rule, never in the repository; a started
run with nothing to do ends in seconds and spends nothing.

### Hand-off between agents (`core/handoff.py`, settings `handoff`)

GitHub drops or delays most scheduled runs of a quiet repository: on 3 Nov 2026
none of Agent 1's or Agent 2's half-hourly runs had started by 17:00 IST, and
since at least 8 Sep GitHub started 4 of their 19 weekday runs a day, in two
clusters (about 16:30 and 22:30–00:15 IST). Runs set for the start of an hour
or half hour are dropped first, so the schedules sit off :00 and :30, each
agent on its own minutes (Agent 0 :02/:32, Agent 1 :07/:37, Agent 2 :12/:42) -
and they are only the safety net. So an agent
that leaves work for another starts it (`python -m scripts.start_agent`):

| After | Starts | When |
|---|---|---|
| Agent 0's story analysis (scan or one story, not a dry run) | Agent 1 | a story waits for Agent 1 - released by Agent 0 or labelled by a person |
| Agent 1, green or red | Agent 1 again | stories still wait **and the run took at least one of those that waited when it began** (more than `max_stories_per_run` were waiting) |
| Agent 2, green or red | Agent 2 again | the same |

- **Only with work**: the tracker is asked with the started agent's own selections (every `*selection` block under `agents.<key>`), so the run scans exactly as its schedule would. It runs in scan mode.
- **Only after progress** (an agent starting itself): the step *Record the stories waiting before the run* writes what waits; the restart happens only if the run took one of them. A story the agent skips - a blocked one - stays waiting, and restarting would repeat the skip (3-4 Nov 2026: a blocked story restarted Agent 2 five times per scheduled run). Agent 0 starting Agent 1 needs no record: a story released to it is new work.
- **Also after a red run**: a run is red when one story needs a person, and that must not stop the other waiting stories (4 Nov 2026). It still restarts only if the run took a story that waited, so a story that keeps failing is never retried in a loop. Not when the run stopped before its checkout and dependencies (the step needs them; 12 Nov 2026).
- **Bounded**: the started run carries `chain` (runs started in a row); at `handoff.max_chain` (5) it stops and the schedule picks up the rest.
- **Never fails a run**: a refused start is a warning and a line in the job summary; the schedule still runs. The built-in token starts the run (`actions: write`; GitHub runs a `workflow_dispatch` it makes).
- **Agent 1 → Agent 2 stays a person's step**: the test cases are approved in the tracker, which GitHub cannot see. To start Agent 2 the moment a story is approved, add a tracker rule (optional; without it the schedule, or *Run workflow*, starts Agent 2). In Jira: *Project settings → Automation → Create rule* - trigger **Field value changed** (Labels) with condition *Labels contains* `human-approved` → action **Send web request**: `POST https://api.github.com/repos/<owner>/<repo>/dispatches`, headers `Accept: application/vnd.github+json` and `Authorization: Bearer <token>`, body `{"event_type": "agent2_coder"}`. The token is a fine-grained personal access token for this one repository with **Contents: Read and write** (GitHub's requirement for `repository_dispatch`) - kept in the rule, never in the repository. `agent1_analyst` starts Agent 1 the same way (e.g. on `ai-ready`). For a project in a folder (`examples/<app>`), add a condition on its scope label and send `{"event_type": "agent2_coder", "client_payload": {"project": "examples/<app>"}}`: the run is then that project's (a rule without it starts the root project, whose tracker scope leaves the folder's stories alone).
- `handoff.enabled: false` returns to schedules only.

Agent 2 opens its PR as the agents' GitHub App (see *Agent identity*), so the
PR events reach Agents 3–5; the built-in `GITHUB_TOKEN` would not trigger other
workflows (the reason [DECISIONS.md → ADR-008](./DECISIONS.md) first used a PAT).

---

### Test suites — what runs when

Three distinct test layers exist; they have different triggers and purposes:

| Suite | Trigger | Touches network? | Purpose |
|---|---|---|---|
| `tests/unit/` (~5,500 tests, a minute or two on all CPUs) | Every PR and every framework push to `main` — Agent 4's "Framework self-test" step runs `pytest tests/unit/ -n auto` (one worker per CPU; the 15 slowest tests are listed in its log) before the E2E. Also run manually (`python -m pytest tests/unit/ -n auto -q`) before committing any framework change. | No — fully offline (no Jira/GitHub/LLM) | Framework correctness: validators, markers, orphan cleanup, usage tracking, ledger, component filtering, repair routing, step-def splicing, splice grounding, inventory tooling, sweeper, Agent 0 (graph, ranking, review, hand-over, context update, reconcile), and the whole pipeline against a fake tracker and repo host |
| `tests/step_defs/` (generated E2E) | Every PR that changes more than prompts, docs or Markdown, a push to `main` touching a runtime file, and every night on `main` — same Agent 4 workflow | Yes — drives a real browser against the app under test | Does the application work |
| `scripts/smoke_test.py` | **Manual only** — run on first setup, after credential/`.env` changes, on a new machine, or when onboarding a new app | Yes — live Jira login, one real LLM call, one browser hit on the app's `base_url` (config-driven) | Is the *environment* wired correctly |

Notes:
- Agent 4 runs `pytest tests/unit/` and then `pytest tests/step_defs/` as two
  steps, so the framework self-tests on every PR, and a broken unit test turns
  Agent 4's check red just like an app-test failure would. Agent 5 reports only
  the E2E results (`reports/junit.xml`); the unit results are a separate file.
- The `smoke:` marker in `pytest.ini` is unrelated to `scripts/smoke_test.py`
  — it's a tag for flagging individual generated tests as quick health checks
  (`pytest -m smoke`).
- The smoke test is deliberately not scheduled: it verifies *setup*, not
  *code*, makes live calls (small LLM cost), and setup doesn't change per
  commit.

---

## Operating the pipeline: health, defects, flakes, budgets

Four things keep the pipeline from stopping quietly or spending without limit
(P3). All of them report on the tracker, so a person is told without watching
the Actions tab.

### The pipeline health issue (F-23)

One issue (`pipeline_health.summary`, type `pipeline_health.issue_type`, found
by the label `pipeline_health.label`) is created the first time something needs
it. **Watch it**: the tracker then emails you on each comment, and the pipeline
comments only when something changes - `[health:open] <id>` when a problem
starts, `[health:resolved] <id>` when it ends, nothing while it persists. The
description is the current picture (open alerts, flaky tests, today's spend),
rewritten on each change - edits to it are not kept. Every alert, and every
agent notice on a story (redacted before it is shortened), is redacted
where it is posted (`core/redaction.py`: secret values, token-shaped strings,
credential-carrying HTTP header values, email addresses), and an error from
the tracker is quoted as its status and the server's own message, never the
client's header dump.

| Alert id | Opened by | Means | Closes when |
|---|---|---|---|
| `workflow-failing:<file>` | health check | a scheduled workflow failed `consecutive_failures` scheduled runs in a row | its next scheduled run succeeds, or the workflow is no longer scheduled |
| `workflow-not-starting:<file>` | health check | a scheduled workflow's cron lines asked for at least `schedule_min_expected` runs in the last `schedule_window_hours` and the repository host started none (a workflow younger than the window is not judged yet - it cannot have missed a window's runs) | a scheduled run starts, or the workflow is no longer scheduled (its file deleted or its schedule removed) |
| `credential:repo-host`, `credential:model` | health check | the repo host token, or the model key, was refused (a spent key budget included, with `model_check: completion` - each model in `LLM_MODELS_TO_CHECK`, asking the output room the agents ask) | the next check succeeds |
| `credential-expiry:repo-host` | health check | the token expires within `expiry_warn_days` (where GitHub gives the date) | a new token is further away, or has no expiry |
| `application-unavailable-on-main` | triage | tests on `main` could not run: the application was unavailable - including a night the health check found it not itself, with what was served instead | the next run on `main` without an outage |
| `defects-unmapped` | triage | defects nothing traces to a test case or a story, or traced to an issue that no longer exists | a run on `main` with no untraced defect |
| `failures-not-retried` | triage | failures on `main` that were not run again, so no defect was raised (more than the retry takes, or a retry that did not run) | a run on `main` where every failure was run again |
| `defects-capped` | triage | more new failures on `main` than `max_new_per_run` | a run on `main` where every failing test has its defect |
| `main-run-no-report` | triage | a run on `main` produced no readable report (not for a run a newer push cancelled) | the next run on `main` with a report |
| `defects-not-written` | triage | the tracker refused a defect write - usually a field the defect's create screen requires, or a permission; the triage job also goes red | a run on `main` whose writes all succeed |
| `budget-warn-<day>`, `budget-day-<day>` | any agent | the day's model spend passed `warn_at`, or reached `per_day_usd` | the day ends (the health check closes them) |

The tracker's own credentials cannot be reported on the tracker: when they are
refused, the health check's run fails instead and GitHub notifies the
workflow's owner. `python -m scripts.pipeline_health_check --dry-run` prints the
findings and writes nothing.

### The nightly run and defects (F-21, F-22)

Every night at 03:10 IST Agent 4 runs the whole suite on `main` - the unit gate,
the E2E with the retry, the summary and the artifact; no story report. It takes
its turn with pull requests for the live application. After any run on `main`
the `triage` job (`scripts/triage_failures.py`, `core/defects.py`):

- considers only a test that **failed twice**: it failed, the application was
  then found up (the health check), it was run again and failed again
  (`defects.only_after_retry`). A failure the application's outage explains is
  an outage; a failure that was not run again raises nothing and is listed in
  one `failures-not-retried` alert;
- raises **one open defect per test** (`defects.issue_type`, label
  `defects.label`) with the test, its test case and
  owning story (from the `# JIRA:` marker), the diagnosed cause and fix, the
  latest failure and the run link. Evidence is in the run's artifact.
- updates it on a repeat - times seen, first and last seen, the latest
  failure - **without a comment**. The repeat is matched by the test and cause
  in the defect's triage data (the block at the end of its description - leave
  it as it is), else by the test alone: the cause is a heuristic reading, and
  the same problem can read differently on another night, so the open defect
  is updated with the new cause and lists the causes seen before (#328) - not
  a second defect. Only a closed defect makes the next failure a new one. No code label: before #250 each defect also carried
  `ai-defect-<hash>`, which filled the label picker with meaningless codes; it
  still finds such a defect, and goes on its next update. To clear the rest
  once: `python -m scripts.tidy_defect_labels` (lists) then `--apply` - it
  keeps the code only on an open defect whose triage data cannot be read.
  **To see the defects**: a saved filter `labels = ai-defect AND
  statusCategory != Done ORDER BY updated DESC` (each summary names the test
  and cause), or a story's / test case's links (#244);
- when the test passes on `main` again (not only on the retry), adds
  `defects.passing_label` and **one comment suggesting it be closed**. A person
  closes it; failing again removes the label with one comment. A closed defect
  is never reopened - a new failure raises a new one;
- never raises a defect for an outage (one health alert instead) or a flaky
  test (recorded instead), and raises at most `max_new_per_run` new defects in
  one run (more: one health alert - usually a broken build or environment);
- **heals a changed selector before raising (PW2).** A test that failed twice
  and reads as an element that never appeared (`live_browser.
  heal_failure_kinds`) may have failed because the application changed a
  selector, not because it broke. The triage job's steps *Find failures a
  changed selector may explain* and *Heal changed selectors*
  (`scripts/heal_selectors.py`, `core/selector_heal.py`) read the pages its
  steps reach (the impact graph; only the keys the failure quotes, when it
  quotes one; at most `heal_max_pages`) with the nightly check, signed in.
  For each key that matches nothing there, the live element the generator
  names the same - else **one light model call** choosing among the live
  elements no selector matches, or none - with a durable selector (a family
  key only for a family). Every key healed goes into **one pull request** on
  `heal_branch_prefix` (`[inventory-heal]`); its test's test case gets one
  comment; and **no defect is raised** for a test whose every stale key is
  healed (or already changed by an open heal or nightly inventory pull
  request) - `healed` in the triage's output. A key nothing on the page
  matches is raised as a defect: the element may really be gone. Its defect
  says what the live check found ("Live check after the failure"), and one
  whose element matches nothing on its page, with no live element found for
  it, reads `element not on the live page` - not a guess from the error text
  such as "probably the wrong page". A live element found but not used (a heal
  a person closed, a family rule) is named in that line with its reason, and
  is not called gone. Close the pull
  request if a new selector names another element: that heal is never
  proposed again, and the next failure is a defect. The nightly inventory update leaves a key an open heal pull request
  changes alone ("a selector-heal pull request proposes its new selector");
- **links every defect to what its test verifies**, so the test case and the
  story show it, not only its description:

  | Link | Reads | Kind (`tracker.link_types`) |
  |---|---|---|
  | defect → test case | "blocks" / the test case "is blocked by" | `defect_of` (Blocks) |
  | defect → owning story | "relates to" | `defect_story` (Relates) |

  and gives the defect the story's components (`copy_components`; a project
  that refuses the field is logged, never a failure). Where the test is
  traced from, in order: its scenario's `# JIRA:` marker (test case and
  story); the one story every marked scenario of its feature file shares;
  `defects.trace_owners` (a feature file → story, for files that must not
  carry markers - the reserved reference files); otherwise it is **not
  traced**: label `ai-defect-unmapped`, a "NOT TRACED" line in its
  description, and one `defects-unmapped` alert - add a marker
  (`scripts/backfill_markers.py`) or a `trace_owners` entry. Every update keeps
  it current: a missing link is added (defects raised before this existed
  included), a moved owner or test case moves its link, the label goes once
  the test is traced. A trace naming an issue that no longer exists is listed
  in the same alert, not reported as a refused write.
- **a person's defect comes first (D1):** before raising one, it looks for an
  open defect *a person* raised (the defect type without `defects.label`, and
  not a throw-away `test-data` issue) linked to the failing test's test case,
  else to its story. Found: no duplicate is raised - that defect is linked to
  the test case and gets one comment ("the run on main fails it too"), and one
  more when the test passes again (`defects.reuse_person_defects`);
- **a person's defect is re-tested once it is closed (D2):** after a run on
  main, every person's defect closed since and linked to a test case or story
  whose tests ran gets one comment - all pass, or which still fail ("reopen it
  if it is not fixed") - and the label `defects.retested_label`, so it is said
  once (at most `retest_max_per_run` a run; no extra run - the nightly suite is
  the re-test);
- **a recurrence links the closed defect (D4):** a new defect for a test whose
  earlier defect was closed "relates to" that one (`tracker.link_types.
  recurrence`) and says so in a **Recurs** line;
- **priority, environment and commit (D5):** a new defect's priority comes
  from its scenario's severity tag (`reporting.severity_by_tag`, mapped by
  `defects.priority_by_severity` - `@smoke` -> critical -> High), else from its
  story; the environment (base URL, browser, runner) and the commit are set
  on the defect and written in its description. A field the defect's screen
  does not have is listed in the triage output (`fields_not_set`), not
  alerted - the description still carries it;
- **a test of a story awaiting its deployment fails as expected (X4):** no
  defect; the run lists it as `expected` (see *Waiting for a deployment*).

**A new test on a pull request found a real bug (D6).** A pull request's
failures go to its story's report only - most are the new test's own fault.
When you read one as a bug in the application, label the pull request
`raise-defect` (`defects.raise_label`). The *Raise defects from a pull
request* workflow takes Agent 4's latest finished run on the pull request's
head commit and raises (or updates) one defect per failure that failed again
on the retry, exactly as the triage on main does - traced, prioritised, a
person's covering defect followed - with the summary "fails on pull request
#n". Nothing is judged passing from a pull request's run. It comments what it
raised on the pull request and takes the label off; add it again after a new
run to raise again. Once the test is merged, the runs on main keep each defect
up to date.

### What changed under the pipeline (R2, R3, R4, X5)

After every pipeline health check, `scripts/watch_tracker.py`
(`core/tracker_watch.py`, settings `watch`) looks for what changed since the
agents worked, and **says each finding once** (a hidden `pipeline.watch`
property remembers what was said). Nothing is regenerated, deleted or pushed.

| | Noticed | Said |
|---|---|---|
| R2 | A story's summary or description edited after its test cases were drafted (`ai-processed`), within `story_edit_days` | One `[watch:story-edited]` comment: check the test cases still match (or draft again); after coding (`ai-coded`): add `impact-check` |
| R3 | A test case edited in the tracker after its scenario was coded (the `# JIRA:` marker's hash differs), or deleted | One `[watch:test-case-changed]` comment on its story: add `ai-update` - or `[watch:test-case-deleted]`: remove or re-point the scenario. Not for a test case a change story labelled `impact-applied` is revising: that change rewrites its scenario |
| R4 | A story cancelled (done, with a status, resolution or label in `watch.cancelled` - a workflow without a cancel status closes it as Done and labels it `cancelled`) or deleted while its scenarios still run | Its test cases get the retired label and one comment naming the scenario to remove; its open defects one comment |
| X5 | An agent pull request (`auto/`) in conflict with main, or behind main on a file it changes | One comment on the pull request: `ai-regenerate` (conflict) or `ai-update` (behind) - never a push |
| X4 | A story awaiting its deployment now labelled `deployed` | The pending label comes off; one `[deployment]` comment on the story and on its open context-update pull request: merge it now |

Dry run: run *Pipeline health* by hand with `dry_run` - the watchers print
what they would say.

### Waiting for a deployment (X4)

A change story's tests are written before the application changes, so they
fail until the change is deployed - the correct red. With `deployment.enabled`
(`core/deployment.py`) the pipeline knows which failures those are:

1. **Pending.** Agent 0's hand-over labels the change story
   `awaiting-deployment` (`deployment.pending_label`) with one `[deployment]`
   comment. Add the label yourself to any other story whose change is not live
   yet.
2. **Expected.** While a story carries it, its failing tests - and the tests
   of the test cases it revises (its `impacts` links) - are expected: Agent 5's
   report opens with *Awaiting deployment*, the triage on main raises no
   defect for them (the run lists them as `expected`), and Agent 4's Run Tests
   check passes with a notice naming them (X6), so a required check does not
   block the story's pull request.
3. **Deployed.** When the change is live, send the signal - any one of:
   - add `deployed` (`deployment.deployed_label`) to the story in the tracker
     (the next pipeline health check picks it up);
   - run the *Deployment signal* workflow by hand with the story keys;
   - from the deployment pipeline, a webhook:
     `POST /repos/<owner>/<repo>/dispatches` with
     `{"event_type": "deployed", "client_payload": {"stories": ["PRJ-1"]}}`
     (a token allowed to write the repository's contents).

   The pending label comes off and one reminder - on the story and on its open
   context-update pull request - asks to merge that pull request now. From the
   next run on main the story's failures are real again and raise defects.
   A key in the signal that the tracker cannot read (a wrong or deleted key,
   no permission) is named in an error and the run fails (exit 1), but every
   other story in the same signal is still signalled.

### A production bug gets a regression test (D3)

A bug a person raised from production - not the triage's own `ai-defect` - can
be turned into a regression test through the same pipeline as a story
(`bug_flow` in config.yaml, `core/bug_flow.py`):

1. **Write the bug report** with a *Steps to reproduce* list and an *Expected
   result* (the *Actual result* helps; an acceptance-criteria list also works).
   Headings in any letter case, with or without a colon, in markdown or Jira
   wiki markup (`bug_flow.*_headings`).
2. **Add `ai-ready`** to the bug, in the active sprint, as for a story. Agent 1's
   scan takes it; the triage's own defects (`defects.label`) never.
3. **Agent 1** drafts the regression test case(s): the steps to reproduce,
   asserting the EXPECTED result - never the actual one, so the test fails while
   the bug is there (prompt fragment `prompts/agent1_bug_report.md`). Its
   coverage map lists each expected result as EXP1, EXP2, ... like acceptance
   criteria. A bug with no expected result is handed back with one comment and
   no model call. The bug owns its test cases (`owns`), so the matrix, Agent 5,
   the impact graph and the triage find it as they find a story.
4. **Awaiting its fix.** An open bug is labelled `awaiting-deployment` with one
   `[bug-flow]` comment (`bug_flow.mark_pending`, needs `deployment.enabled`):
   its regression test fails until the fix is live, so the pull request's Run
   Tests check passes with a notice (X6), Agent 5 says the failure is expected,
   and the run on main raises no second defect. Add `deployed` (or send the
   *Deployment signal*) when the fix is live - from then on a failure of the
   test is followed on the bug itself (D1: it covers its own test case), a
   pass says so on the bug, and closing the bug re-tests it (D2).
5. **Approve and code** as for a story (`human-approved`, Agent 2, review).
6. **Merging the test does not close the bug** (`bug_flow.done_on_merge`
   false): *Story Done on merge* leaves it where it is and comments once. Close
   the bug when its fix is verified.

Off (`bug_flow.enabled: false`, the default in code), only stories are taken,
exactly as before.

### Prompt changes are replayed (C3)

A pull request that changes a prompt of Agents 1-3 - or the code that builds
it (`prompt_regression.triggers`) - runs the *Prompt regression* workflow
(`scripts/prompt_regression.py`). It replays a fixed set from config.yaml as
**dry runs** (nothing is written to the tracker or the repository) and holds
each replay to what the agent must keep doing:

| Agent | Replays | Must |
|---|---|---|
| Agent 1 | `agent1_stories`, drafted again (the story's own scenarios not counted as existing) | draft, pass the draft rules, map every criterion, `agent1_min_cases`-`agent1_max_cases` test cases |
| Agent 2 | `agent2_stories`, coded again (regenerate) | pass the whole gate with no test case left out |
| Agent 3 | `agent3_reviews`, pull requests reviewed again | keep the verdict: `approve` = no request for changes; `request_changes` = one |

Only the agents whose files changed replay: each replay costs model spend (by
the 3-12 Nov calibration in BACKLOG.md, an Agent 2 code run about $1.10 and a
review about $0.18; an Agent 1 draft less).
The result is one comment on the pull request, updated on each run, and the
job summary; a replay that does not hold turns the check red. By hand:
*Actions -> Prompt regression -> Run workflow*, with the agents to replay.
Keep the set short and stable: stories with an acceptance-criteria list that
no change story impacts, and pull requests whose verdict is not in doubt.

### Flaky tests (F-19)

A test that failed and then passed when Agent 4 retried it once counts as
passed, is named in the run summary and in Agent 5's report, and is recorded on
the pipeline health issue (one hidden record per flake). The issue's description
lists the flaky tests of the last `flaky_tests.window_days` days by how often
they flaked. A test that keeps appearing there is worth fixing; quarantining it
is a person's decision, not automatic. A pass after an outage is not a flake.
For Agent 3, a scenario that passed only on the retry does not refute a
prediction that it fails.

### Spend budgets (F-24)

`budget.per_story_usd` and `budget.per_day_usd` are checked **before every
model call** (`core/spend_budget.py`). Over a limit the call is not made, and the
stop says which limit, how much and what to do.

- **A story over its budget** (its ledger since the last reset - the start of
  the current attempt - plus the run in progress) gets the label `budget.hold_label` and one
  `[budget:hold]` comment. Every agent's selection excludes the label, so no
  scan picks it again. **Remove the label to allow it one more
  `per_story_usd`**; to stop, do nothing. The story's budget line then reads
  against what it may spend now (*raised after a budget hold*), not one budget.
- **A day over its budget** opens a health alert. Scans stop starting stories
  (green - the alert is the notice) and resume the next day (`budget.timezone`).
  A pull request's review is not made - Agent 3 posts *Not reviewed: model
  budget reached* and stays red - and Agent 5 still reports, with the summary
  written by code. To continue today, raise `per_day_usd`.
- **No limit for a while:** set a value to `.inf`. Nothing is enforced for it,
  spend is still recorded, and people read words, not the value: the health
  issue says *no daily budget is set*, a story's cost comment has no budget
  line. A story held before keeps its hold until a person removes the label.
- **Every model call counts toward the day**: story agents, reviews of any PR,
  context and inventory proposals, Agent 0, the health check's probe. Each run
  records its spend on the health issue when it ends; a run reads the day's
  total at its first call. Runs going on at the same time are not seen until
  they finish (L36).
- Enforced in CI only, never inside a unit test. `PIPELINE_BUDGET=on` enforces
  it in a local run; `=off` switches it off. Without `LLM_PRICE_*` nothing is
  enforced.
- The values grow with the repository and the stories: raise them in
  `config.yaml`, nowhere else.

#### Budget preflight: does the story fit before it starts?

The limits above stop a run at the model call that crosses them - in the middle
of the work. So **before Agent 1 drafts a story's test cases and before Agent 2
codes it** (initial, `ai-regenerate`, `ai-update`), the step is estimated
together with everything after it until the pull request is reported:

| Step about to start | Estimated now | Must fit the story's budget |
|---|---|---|
| Agent 1 drafting | Agent 1 | Agent 1 + Agent 2 coding + Agent 3 + Agent 5 |
| Agent 2 coding / regenerating / updating | that run | it + Agent 3 + Agent 5 |

Each step's estimate is the **75th percentile of its last
`budget.preflight_samples` successful runs** (every successful run records its
cost on the pipeline health issue, `runcost.*`; the nightly health check keeps
each step's newest `preflight_samples` and deletes the rest), or
`budget.estimates_usd` until `budget.preflight_min_samples` runs exist. Then:

- **Not enough left of the story's budget** - the story is **not started**
  (nothing is spent) and is held: `budget.hold_label` and one
  `[budget:preflight]` comment with each step's estimate, what is left and what
  to do. Removing the label allows one more `per_story_usd`, as for any hold;
  when even one budget is less than the story needs from here, the comment says
  to raise `per_story_usd` to at least the estimate first.
- **Not enough left of today's budget for the step** - the story **waits for
  tomorrow**: not held, not red; one `[budget:preflight]` comment a day on the
  story and one pipeline health alert (`budget-preflight-<day>`, closed by the
  first health check after the day ends, like `budget-day-<day>`). The scan goes
  on to the next story, which may be cheaper; the first scan after the day ends
  takes it.
- Drafting a story that was costed before starts a new attempt (Agent 1 resets
  its ledger), so the preflight counts it from zero with one budget.
- Off with `budget.preflight: false`; a limit set to `.inf` always fits; a dry
  run and runs without pricing are not checked.

**Ask before a story is approved:** `python -m scripts.budget_estimate --story
PRJ-12` prints each remaining step's estimate, what is left of the story's and
today's budget, and whether it fits (exit `0` fits, `1` does not) - it only
reads. `--stage` names the step; otherwise the story's labels choose it.

### Security: dependencies, secrets, data (SECURITY.md)

- **Locked dependencies.** Every workflow installs `requirements.lock`, compiled
  from `requirements.txt` with a hash for every package (`pip install
  --require-hashes`). Change `requirements.txt`, then compile the lock again and
  regenerate `THIRD_PARTY_NOTICES.md` (the commands are in SECURITY.md); the unit
  suite fails when the three disagree.
- **The *Security* workflow** (`security.yml`) runs `pip-audit` on the lock and
  `detect-secrets` on the tracked files - on every pull request, on `main`, on
  Mondays at 08:47 IST and by hand. Red means a new known vulnerability (fix it,
  or accept it in SECURITY.md with its reason) or a secret in a file (remove and
  rotate it; a false finding is marked audited in `.secrets.baseline`).
- **Pinned actions.** Every `uses:` names a commit SHA with its tag in a comment;
  Dependabot proposes minor and patch updates weekly (a major version is a
  person's move).
- **Code owners.** `.github/CODEOWNERS` requests the maintainer's review on every
  pull request; turn on *Require review from Code Owners* in the protection of
  `main`.
- **Nothing secret reaches the model.** The value of every credential the
  workflows pass, private-key blocks and token-shaped strings are removed from
  each message before a model call (`core.redaction.secrets_removed`). What each
  agent does send is in [DATA_HANDLING.md](./DATA_HANDLING.md).
- **Licence:** not decided yet - see [LEGAL.md](./LEGAL.md).

### Packaging, versions and releases (UPGRADING.md)

- **Two roots.** `config/paths.py` separates the framework (`FRAMEWORK_ROOT`:
  agents, core, validators, scripts, the prompt templates, the config schema)
  from the application's project (`PROJECT_ROOT`: config, inventory, notes,
  features, page objects, step definitions, reports, `.env`). `QA_PROJECT_ROOT`
  names the project; unset, both are this repository. The project's folder in
  its repository is `QA_PROJECT_PATH` (else found from the nearest `.git`):
  every path in the agents is project-relative, and the repository-host adapter
  adds and strips the folder, leaving a pull request's files outside the
  project out.
- **Three places a project can live:** this repository's root (its own
  example project), a folder of it (`examples/<app>/`), or its own
  repository made from `templates/client/`, running a framework release from
  `.qa-framework/` on `PYTHONPATH` (its README).
- **A project in a folder** (`examples/todomvc/` is the second application:
  the Playwright TodoMVC demo, no login). A folder holding
  `config/config.yaml` is a project. The workflows pick it with
  `.github/actions/qa-project` (`scripts/qa_project.py`): Agents 1 and 2 and
  *Inventory draft* take a `project` input (the hand-off passes it on to the
  next agent); Agents 3, 4, 5 and Story Done take the pull request's project -
  the one folder all its changed files are in, else the root. The agents and
  the tests then run in the folder with `QA_PROJECT_ROOT`/`QA_PROJECT_PATH`
  set, and `reports/` at the root links to the folder's. The root project's
  runs are unchanged.
- **One tracker project, several applications** (`tracker.scope`): each
  project's stories carry its label (`labels: ["app-todomvc"]`); every search
  is narrowed to it and every issue an agent creates carries it. The root
  project, which has no label, lists the folders' labels in
  `excluded_labels`. A unit test fails when a folder's label is not excluded
  at the root.
- **One command, any CI system (P1-9).** `python -m scripts.qa <command>`
  runs the module a workflow runs - `agent0` ... `agent5`, `agent2-fix`,
  `handoff`, `done`, `onboard`, `sync`, `inventory`, `verify-inventory`,
  `health`, `safety`, `select-tests`, `agent4-step` (Agent 4's pipeline
  steps: `test-run`, `push-changes`, `pr-changes`, `safety`, `select`,
  `wait`, `run`, `retry`, `allure-history`, `allure` -
  `scripts/agent4_steps.py`), and every other flow a pipeline runs: Agent 4's
  report and verdict (`collapse-reruns`, `app-probe`, `finalise`,
  `run-summary`, `heal-selectors`, `triage`, `raise-defects`), Agent 0's
  reconciler and proposals (`reconcile`, `propose-inventory`), Agent 2's
  `explore`, the state flows after a merge (`propose-notes`,
  `resume-explored`, `sweep`, `watch-tracker`, `deployment-signal`), the
  inventory and reports runs (`verify-locators`, `inventory-report`,
  `record-results`, `build-site`) and the housekeeping (`delete-issues`,
  `revert-writes`, `cleanup-artifacts`); `python -m scripts.qa --help` lists
  them - `test`, `version` - with its own
  arguments and exit code. The **container image** (`Dockerfile`, built and
  checked by *Container image*, `container.yml`, and pushed to
  `ghcr.io/<owner>/qa-agents-framework:<version>` for each release tag, and
  as `ci-main` on every merge to main - the image this repository's own
  image-mode jobs run, so its code and the image never drift apart)
  holds the framework, the locked dependencies, git, Java and the Allure
  command line, and every browser a project's `test_run.browsers` may list
  (chromium, firefox, webkit; a narrower image:
  `--build-arg BROWSERS=chromium`); a project is mounted at `/project`. Each
  release also carries it as one file (`qa-agents-framework-<version>-image.tar.gz`,
  `docker load -i`), so a project keeps it in its own registry and needs
  nothing of this repository; `sync --new` starts a project from it, and a
  client repository's variable `QA_IMAGE` runs every job of its pipeline in
  it (image mode: nothing checked out, `QA_FRAMEWORK_REPO` not needed;
  templates/client/README.md). A project on another tracker or repository host adds its own
  adapter module and names it in its config.yaml (`tracker.adapter_module`,
  `repo_host.adapter_module`): the image imports it from `/project`, so the
  image itself never changes ([REUSE_FOR_NEW_PROJECT.md](./REUSE_FOR_NEW_PROJECT.md),
  "Another tracker or repository host"). *Container image*, run by hand with
  `consumer: <owner>/<name>`, runs a project in a public repository of its own
  on the image - its readiness checks, then Agent 4's steps as commands, as
  `templates/ci/` runs them on another CI - and every run checks that a
  project's own adapters load. A client repository on GitHub runs the framework's
  own workflows, copied by `scripts/client_sync.py` (templates/client/
  README.md, "The pipeline"); `templates/ci/` has
  GitLab CI, Azure Pipelines and Jenkins examples (not run here: those need
  their own repository-host adapter or CI wiring). Instead of cron, a tracker
  rule starts an agent: `repository_dispatch` on GitHub (event type = the
  agent), a pipeline trigger elsewhere.
- **One job, any CI system.** `python -m scripts.qa job <name>` runs a whole
  pipeline job - its steps, their order and conditions, the arguments from the
  run's inputs and each step's credentials by role (scripts/qa_job.py,
  core/job_runner.py): `agent1`, `agent2`, `agent3`, `agent2-fix`,
  `agent4-test`, `agent5`, `agent4-triage`, `agent0-scan` ... (`qa job
  --list`; `--plan` prints what a run would do). The workflows keep only
  GitHub's own steps between a job's phases; another CI system writes its
  triggers and runs the same jobs. Credentials: `QA_AGENT_TOKEN` (the agents'
  identity), `QA_RUN_TOKEN` / `QA_RUN_REPO` (the run's own), the model's key
  and the application's logins - each step gets only the roles it names (the
  others only by name, in `QA_WITHHELD_SETTINGS`, for the Setup check).
- **Onboarding from CI.** *Inventory draft* (`inventory_draft.yml`, by hand)
  crawls a project's application from a runner and keeps the draft inventory
  as the run's artifact, for a person to curate and commit.
- **Runtime files.** `pages/base_page.py`, the two `conftest.py` files and the
  package markers must sit in the project's tree; `python -m
  scripts.client_sync --root <project>` copies them and records the version
  and hashes in `.framework-version`; `--check` fails on an edited copy.
- **Versions.** `core/version.py` holds the semantic version; `CHANGELOG.md`
  has a section per release with its Upgrade notes; what counts as breaking is
  in [UPGRADING.md](./UPGRADING.md).
- **Releases.** Pushing the tag `v<version>` on main runs the *Release*
  workflow (`release.yml`): the tag must match the code and the CHANGELOG, the
  unit suite runs, the source archive is built (`.gitattributes` export-ignore
  leaves this repository's own project out) and used as a client project would
  use it (`scripts/release.py --smoke`), then the GitHub release is published
  with the archive and its sha256. A suffixed version is a pre-release.

### When something fails: retries, the fallback model and held stories

Every failure has a defined path; none ends in a story waiting with no word.

| What fails | What happens |
|---|---|
| **The model provider** (HTTP 5xx, 529, a timeout, a dropped connection) | The transport retries with exponential backoff (`model_resilience.max_retries`, 0.5 s doubling, at most 8 s apart; each request bounded by `request_timeout_s`). Then the call goes **once** to the fallback model - `LLM_MODEL_FALLBACK`, else `LLM_MODEL`, the first that differs from the client's own model (the workflows set it: the light model for steps on the main model, the main model for steps on the light one). What the run posts says so: `⚠️ Model fallback: N model call(s) ran on the fallback model ...` in the pull request (Agent 2), the review (Agent 3), the fix summary, the coverage comment (Agent 1) and the results report (Agent 5). Both down: `ModelUnavailableError`, and the next run tries again. Quota, credit, truncation and input-cap errors never fall back - another model does not fix them. The pipeline health probe never falls back: it checks each model itself |
| **Agent 0: one part of the assessment** | The parts already judged stand; the failed part's candidates are ranked on their structural and component evidence alone (none shown as unaffected) and the report says `⚠ Not assessed by the model: N candidate(s)`. Decide them in the Impact Review, or re-run with `--story KEY --force`. Every part failing is a failure, not a report |
| **Agent 0: a story** | One `[agent0:failed]` comment says why - once per kind of failure, not every scan - and the scan run is **red**, so the health check counts it. A failure the next scan would repeat (output cut off, prompt over the cap) removes `impact-check` with the setting to raise |
| **Agent 0: the context update** | The story gets `labels.context_retry` (`context-update-retry`); the next scan proposes the update again and removes the label once it succeeds |
| **Agent 5: the summary's model call** | The summary is written by code from the measured results (`Summary written without the model: ...`) - the report is always posted |
| **Agent 2: the coverage or step-fidelity audit** | They never stop the run; the pull request lists them under **Checks not run**, so no finding is not read as a clean result |
| **The same failure, scan after scan** (Agents 0, 1, 2) | Each agent counts a story's failed scans in a row (issue property `ai-scan-failures`); at `scan_retries.max_failures` (3) the story gets `scan_retries.hold_label` (`ai-retry-hold`) and one `[scan:held]` comment with the last error. A held story is not selected; remove the label to retry (the count starts again). Outages - the provider (also after its fallback), a dropped connection, a timeout, HTTP 5xx - are never counted, and a success clears the count |
| **The tracker** (Jira) | Each request is bounded (`tracker.request_timeout_s`, 60 s) and retried by the client with backoff; a hung connection no longer holds the job to its timeout |

### Reports: history, dashboard, traceability, PDF (RP1-RP4, RP6, RP8)

Agent 4's report artifact is kept 3 days and Agent 5 reports one story at a
time, so nothing used to show how the suite does over weeks. The *Reports*
workflow (`.github/workflows/reports.yml`) runs after every Agent 4 run on
`main` (and by hand), calls no model, and builds one site - kept on the store branch (`latest/`) and published on GitHub Pages when the repository has Pages:

| Page | What it shows | Built from |
|---|---|---|
| Latest run (`index.html`, the landing page) | The newest recorded run: pass rate, counts, duration, the run's link, and every test that failed, flaked or could not be judged - with its first error line, story, test case and the open defect raised for it (RP18). A failure whose story awaits its deployment reads *expected until <story> is deployed*; one that passed in the run before reads *new since the previous run*. **Changed since the previous run** (RP17): newly failing, fixed, still failing, new in the suite and gone from it. *Not judged* = failed because the application itself was unavailable: nothing was tested and no defect is raised | the results store, its defect history, the tracker (deployment labels) |
| History (`history.html`) | A section menu kept in view (RP19). Pass rate of the latest run and of the window, results per run, suite duration per run, slowest tests, flaky tests, results by feature file and by story (each story links to its part of the matrix, RP23), open defects by age; the defect trend, time to close, density per module and per sprint (RP12); the AI metrics (RP5) with each agent's share, runs and cost per run (RP21), a weekly chart of spend per story and the first-attempt rate and one of stops by kind (RP20, RP21), and the stops that needed a person - open a row to see its stories (RP20); **Sprint over sprint** (RP25): the two newest recorded sprints side by side - pass rate, runs, defects opened, closed and open, detection rate, model spend, stops (green better, red worse) | the results store, its defect history, the AI metrics, the tracker |
| Allure report | The latest recorded run's report, with its full trend, a severity from the scenario's tags and links to its test case and story | Agent 4's artifact |
| Traceability | Story -> acceptance criterion -> test case -> scenario -> last result -> defect, and what has no test case or no scenario. A story Agent 1 left no coverage map for lists its test cases and names its criteria once as not mapped, with the way to map them (*Agent 1 - Map acceptance coverage*, C4); 'none' marks only a mapped criterion no test case covers. The map is Agent 1's `[agent1:coverage]` comment or the one inside its impact-aware draft; a line matches a test case by its title or its key. A change story that only revised other stories' test cases is in the matrix too, found by its Impacts links to the test cases the suite implements. A map that cites a test case by a title revised since is followed by its wording (at least 80% of the test case title's words, the single best match, and only a test case no line cites exactly) and the row says so. An open defect is shown on the rows of the test case or story it is linked to; one linked to neither is listed under the matrix. **One block per story** (RP15) with a summary line (criteria and gaps, test cases, results, defects, sprints); a criterion note shared by all its rows is said once. **Filters** (RP14): story, result, sprint (when the tracker has sprints) and text search; the choice is kept in the address (`traceability.html#story=PRJ-1&result=failed`), so a filtered view can be shared; *Show all*, *Expand*, *Collapse*. **Download CSV** (RP16): the rows shown | markers, the tracker (sprints too), Agent 1's coverage comment, the store |
| Admin (`admin.html`, P2-17) | For whoever runs the pipeline: model spend per day for the last 7 days against `budget.per_day_usd` (marked past `warn_at` and over the budget), the per-story budget; the stories held - over their model budget (`budget.hold_label`) or failing the scan repeatedly (`scan_retries.hold_label`) - and how to release each; the pipeline's open alerts (the health issue's comments say what to do); the open stories in flight by the furthest stage label they carry (ready, drafted, approved, coded, awaiting deployment). A part the tracker cannot give says so | The tracker: the health issue's spend records and alerts, stories by label |
| PDF summary | The headline numbers, this sprint against the one before (RP25), the trend chart, open defects by age, the defect totals and density per module, risks; on a sprint's last day it is the sprint summary | the same data |

On a phone every table reads as one card per row, each value labelled with its
column (RP24). The weekly AI charts and the sprint comparison's spend and stops
count only dated events: the comments' times are read from the tracker
(`get_comments_dated`), so a story read before 14 Nov 2026 adds to them from
its next read on.

**Where the numbers come from.** Not from a sprint or a board: from the test
runs themselves. The source is the **repository's CI runs** - every run of
Agent 4 on `main` (the nightly, *Run workflow* on main, a push that ran the
application tests); pull-request runs are not recorded, they test unmerged
code. Each result is tied to its **test case and story** by the scenario's
`# JIRA:` marker in the feature file (and the tracker's links, when a marker
names no owner). The **tracker** is read for what the runs cannot say: the
story's title and acceptance criteria and Agent 1's coverage map
(traceability), the open defects (any issue of `defects.issue_type` in the
project), and the **board's active sprint** (`JIRA_BOARD_ID`) - used only to
name the sprint on the PDF and to time the sprint summary. The pages cover
the last `reporting.window_days` days of runs, whatever sprint they fell in.

**The results store (RP1).** Every full run on `main` - nightly, by hand, or a
push that ran the application tests - is recorded on the branch
`reporting.store_branch` (`metrics-data`): `runs.jsonl` (one line per run:
commit, event, totals, duration) and `results/YYYY-MM.jsonl` (one line per test
per run: verdict, duration, test case, story, the failure's first line,
redacted). The verdict is Agent 4's final reading of `junit.xml` -
`passed`, `failed`, `skipped`, `flaky` (counts as passed) or `outage` (the
application was down: not counted in a pass rate). Recording catches up: each
run records every recent full run not yet in the store, so a missed start
loses nothing while the run's artifact lasts (3 days). A framework push that
ran only the unit tests records nothing, and the workflow stops there. Only
the agents' identity (the GitHub App, F-30) writes the store branch - the
branch rules let no person push there. JSON lines, not a database: any tool
reads them, and two runs never conflict.

**Storage does not grow.** The store keeps `reporting.keep_days` (90) of
results; older runs are deleted each time. The branch is ONE commit, replaced
by each Reports run - its files are the history, so no earlier copy of the
pages or the PDF is kept in git (a commit per run reached 14 MB on its first
day). No dated PDF copies are kept (`reporting.pdf_keep: 0`): the latest is
published, and a sprint's is attached to its summary issue. Agent 4's run
artifacts last 3 days (and the daily *Artifact cleanup* removes leftovers);
the site's upload lasts 1 day - Pages keeps only the deployed site.

The Allure report holds the application tests only. A session of the
framework's unit tests (`pytest tests/unit/`, as Agent 4 runs them) writes no
Allure results (`core/local_outputs.py`, before the Allure plugin starts): it
used to add ~4,400 unit tests to every report beside the application tests.
And Allure's `history.json` - which keeps every test it ever saw - is trimmed
to the tests the run reported before each report is generated
(`python -m scripts.prune_allure_history`); it had reached 11 MB. A run of
the whole suite without paths (`pytest`) still reports both: run the
application tests as `pytest tests/step_defs/`.

**Defects.** The dashboard counts every open issue of the defect type
(`defects.issue_type`), whoever raised it - the nightly triage or a person.

**Defect history, trend and density (D7, D8, D9, RP12).** The tracker alone
cannot give a defect trend: a closed defect leaves the open list, and a
deleted one is gone for good. So each Reports run keeps the history on the
store (`core/defect_ledger.py`):

- `defects.json` - every defect's last known state: opened and closed (UTC),
  status, resolution, priority, **module**, **close category**, where it came
  from (the pipeline or a person), and its test, test case, story and cause.
  The first run reads every defect; later runs the ones changed since (and
  the open ones). A closed defect that opens again counts a reopening; an
  open one the tracker no longer has is recorded as deleted - and kept. Issues
  labelled `cleanup.delete_label` (throw-away) are left out. A closed defect
  leaves the history `reporting.defect_keep_days` (730) after it closed; the
  results' `keep_days` does not touch it. A tracker that cannot be read
  leaves the history as it is. A throw-away issue deleted before it carried
  the `test-data` label stays as deleted: list its key under
  `reporting.defect_history_forget` and the next run drops it.
- `sprints/<id>-<name>.json` - the active sprint's figures (opened, closed,
  open, mean days to close, density per module), rewritten on each run while
  the sprint is active; the last one stays as the sprint's record.

**Module (D8):** the defect's tracker component when it has one; else the
module whose patterns in `reporting.modules` match the feature file of its
test (or of a linked test case); else that feature file's name; else
`unassigned`. Use the component names as module names when the project uses
components, so a module's scenarios and defects meet.

**Close category (D9):** what a closed defect was - the label a person adds
when closing it (`defects.close_categories`: `defect-app` a bug in the
application, `defect-test` the test was wrong, `defect-env` the application
or runner was down or slow, `defect-duplicate`), else the tracker's
resolution (`defects.resolution_categories`). A defect the triage raises, and
its 'Passed on main' comment, name these labels.

**Who found it (RP13):** a defect is *found by the pipeline* when it carries
the triage's label (`defects.label`, `ai-defect`) or the triage data block in
its description - two signals, because the tracker's reporter cannot tell
(the pipeline writes with a person's account) and a label alone is lost when
someone removes it; anything else is *found by a person* (manual testing,
acceptance, production). The **detection rate** is the pipeline's share of
the defects opened - overall, per module and per sprint. A low or falling
rate in a module points at tests that are missing there.

**On *History* (RP12):** defects opened, closed and open per day (chart);
totals for the window - opened (by the pipeline and by people, and the
detection rate), closed (by
category), open now, mean days to close, reopened, deleted from the
tracker; the **density per module** - product defects opened in the window
per `reporting.density_per` (10) scenarios of the module (a defect closed as
test, environment, duplicate or not-a-bug is left out; one not yet
categorised is counted); and one row per recorded sprint. The PDF carries
the totals, the density table and, at a sprint's end, that sprint's line.

**AI metrics (RP5).** Each Reports run reads the stories changed in the window
(`core/ai_metrics.py`, settings `ai_metrics`) and keeps one record per story on
the store (`ai_metrics.json`, kept `keep_days`), so a story archived later
stays in the figures. *History* and the PDF show, for the window:

- **model spend** in all and **per story**, across every attempt (the usage
  ledger), and **by agent**; the five costliest stories;
- **coded at the first attempt** - of the coded stories (`ai-coded`), the
  share that needed one Agent 2 run (the initial one, not failed; a waiting
  run is not a run) and no new attempt;
- **stops that needed a person**, by kind - Agent 1 handing a story back,
  Agent 2's gate refusing the code, an approval refused, partial automation,
  an update stopped, a budget hold (each agent's own notice on the story);
- **review findings** - pull requests reviewed, sent back, and findings by
  severity (Agent 3 keeps its latest review of each pull request on the
  story, a hidden `agent3.review.<pr>` property; reviews before this existed
  are not counted);
- **Agent 0's recall and precision** over every pull request it predicted
  for (its outcome: predicted tests against those that changed or failed).

Nothing calls a model; an unreadable tracker leaves the store as it is. A throw-away
story (labelled `cleanup.delete_label`, `test-data`) is left out, as from the defect
history: label it, let a Reports run drop it, then delete it.

**Severity (RP8).** `reporting.severity_by_tag` maps a scenario's tags (its
feature's tags included) to Allure's severity; the most severe wins, and an
untagged scenario gets `reporting.default_severity`. The `# JIRA:` marker gives
the links: the test case (Allure's test-management link) and its owner story.

**The sprint's summary on the tracker (RP7).** On the active sprint's last day
the Reports run records one issue, `Test summary: <sprint>` (type
`reporting.sprint_summary_issue_type`, label `test-sprint-summary`), with the
numbers, the risks, a link to the site and the PDF attached, and moves it to
`reporting.sprint_summary_status` at once - a record, not work, so it never sits
in the board's open columns. Once per sprint; *Run workflow* with
*sprint_summary* records it now, or adds the current numbers to the existing
one as a comment (no second PDF copy: one per sprint; the site has the latest).

**A trend on the story's report (RP10).** Each report Agent 5 posts records
the story's counts (a hidden issue property, `trend.<time>`); from the story's
second report on, a chart of its last `reporting.story_trend_points` runs -
passed, failed, not judged - is attached and shown under the report, so a
reviewer sees the story go from red to green over its review rounds.

**Reports in a folder on your machine (RP9).** Each Reports run also keeps the
pages, the PDF and `data.json` under `latest/` on the store branch (the Allure
report stays on Pages: it is several MB a run; without Pages it is in each Agent 4 run's
`pytest-report-<run>` artifact, `allure-single/index.html`, for 3 days). `scripts/pull_reports.py`
downloads the branch as one archive and REPLACES the folder's contents with
those pages - one copy, no git history, about 120 KB. Run it from the
repository checkout on a schedule (a public repository needs no credentials;
a private one, `GITHUB_TOKEN` with read access):

```bash
python -m scripts.pull_reports --to D:\TestReports
# Windows, every day at 09:00 (Task Scheduler):
schtasks /Create /SC DAILY /ST 09:00 /TN "Test reports" /TR "cmd /c cd /d C:\path\to\repo && python -m scripts.pull_reports --to D:\TestReports"
# macOS / Linux (crontab -e):
0 9 * * * cd ~/repo && python3 -m scripts.pull_reports --to ~/TestReports
```

Open `index.html` (latest run), `history.html`, `traceability.html`, `admin.html` or
`summary.pdf`; the Allure link opens the published report (without Pages: the run's artifact, above). The charts load
Plotly from its CDN, so they need internet; the tables and the PDF do not. A
failed download leaves the folder as it was. (Not a git clone of the branch:
the branch is replaced each run, so `git pull` cannot fast-forward.)

**Test runs on your own machine.** Run the application tests, then build the
same pages from that run:

```bash
pytest tests/step_defs/
python -m scripts.local_report --open
```

A run of the application tests writes `reports/junit.xml` by itself (a path
given with `--junit-xml` wins; a unit-test session writes none), and only the
application tests in it are recorded - a whole-suite `pytest` reports the
unit tests too. The run is recorded in a store of its own, `reports/history/` (kept
`reporting.keep_days`, like the shared one) - never in the shared history: a
local run may be a few scenarios on unreviewed code and would bend the trend.
The pages go to `reports/site/` (Latest run, History of your local runs,
Traceability, PDF); with the Allure command line installed the run's Allure
report is generated beside them, otherwise the page says
`allure serve reports/allure-results`. Nothing is posted anywhere (no sprint
summary, no deploy); the tracker is read when `.env` has its credentials
(`--no-tracker` skips it). Each local run of the application tests starts
clean: the previous run's Allure result files and `reports/failure-evidence/`
are deleted when the session starts (`core/local_outputs.py`) - they used to
pile up run after run, and Allure showed old results as retries. Allure's
trend is kept (it comes from the last generated report). Never in CI, where
every job starts on a clean runner, never for `--last-failed` (a retry writes
beside the run it retries), and never for a unit-test session.

**Settings** (`config.yaml`, block `reporting`): `enabled`, `store_branch`,
`window_days` (what the dashboard and the PDF cover, default 30), `keep_days`
(results kept in a store, default 90; 0 keeps everything), `severity_by_tag`,
`default_severity`, `pdf_keep` (dated PDF copies kept on the store under
`pdf/`; default 0 - none),
`sprint_summary`, `sprint_summary_issue_type`, `sprint_summary_status`,
`story_trend`, `story_trend_points`, `story_trend_min_points`.

**Set up once:** Settings -> Pages -> Source: *GitHub Actions*. Without Pages - a private repository on GitHub's free plan has none - every run still records and builds, and keeps the pages on the store branch under `latest/`; only publishing is skipped, with one line in the run's summary. Read them with `python -m scripts.pull_reports --to <folder>` (Reports in a folder on your machine, below). The first run
creates the store branch. Without the tracker the site is still built, without
defects and traceability.

**Limits.** The dashboard loads Plotly from its CDN, so it needs internet
access to draw charts. The Allure page shows the latest recorded run only
while its artifact lasts (3 days); after that it says so until the next run.
Allure's own trend is carried by Agent 4's cache; the Reports workflow also
keeps it on the store branch (`allure-history/`), and Agent 4 on `main` takes
it from there when GitHub has dropped the cache (7 days unused).

---

## Inventory tooling — the full sequence

`app_inventory/<app>.json` is the map Agents 2 and 3 use to write code - the
ONLY app knowledge they receive (`prompts/app_context/*.md` goes to Agent 1
alone). Four app-agnostic CLIs build and maintain it:

```
  1. generate_inventory          crawl the live app         -> one draft per auth state
  2. promote_draft               merge + strip embeds       -> one clean draft
  3. verify_locators             measure every selector     -> what does not resolve
  4. CURATE BY HAND              notes, families, meaning   -> a real inventory
  5. check_inventory_staleness   the nightly check (Inventory Health)
```

Everything about them - flags, examples, the verdicts, the nightly check and
its summary, every field of the JSON and what to do with it, the review blocks,
the underscore prefix, selector ranking - is in **[INVENTORY.md](./INVENTORY.md)**,
the one place it is documented.

## The sweeper (stalled-PR backstop)

Cron agents (1, 2) self-heal — a failed tick retries next tick. Event-driven
agents (3 review, 4/5 run+report) do not: if a `pull_request` run is cancelled or
never starts, the PR stalls silently. `.github/workflows/sweeper.yml` runs every weekday hour, 04:35-13:35 UTC,
(`scripts/sweep_stalled_prs.py`), finds open `auto/*` PRs whose Agent-3 or Agent-4
workflow has no settled run (success/failure/timed_out) for the current commit,
and reopens them to re-fire the event chain. It uses the agents' identity, like
Agent 2 (the GitHub App, else `GH_PAT`; the built-in token won't re-fire workflows, and Agent 5's report is gated on
`pull_request`, so a `workflow_dispatch` re-run would skip the report). Loop-safe:
a real pass/fail is left alone, and a commit-SHA marker comment prevents
double-nudging. Trigger a report-only pass anytime from the Actions tab (the
`dry_run` input). Needs the agents' identity (`GH_APP_CLIENT_ID` + `GH_APP_PRIVATE_KEY`, or `GH_PAT`) and the `GH_REPO` variable already used by Agent 2.

---

## Onboarding a new app

The whole point of the recent refactor: **no Python code changes** to point this at a different application. Here's the full step-by-step.

An application in its own repository starts from `templates/client/` and runs a framework release (its README, [UPGRADING.md](./UPGRADING.md)); the steps below are the same, made in that project's files.

### Step 1: Edit `config/config.yaml` — `app_under_test` block

```yaml
app_under_test:
  name: "MyShopApp"
  base_url: "https://myshop.example.com"
  inventory_file: "app_inventory/myshop.json"
  reference_files:
    feature: "features/cart.feature"            # your reference test
    step_def: "tests/step_defs/test_cart.py"
    page_object: "pages/cart_page.py"
  reserved_paths:
    - "features/cart.feature"
    - "tests/step_defs/test_cart.py"
    - "pages/cart_page.py"
    - "pages/base_page.py"
    # Add any other "do not touch" files
```

### Step 2: Create `app_inventory/myshop.json`

Describes the pages, selectors, and methods of your app. Use the inventory named by `app_under_test.inventory_file` in `config.yaml` as the example. The schema is documented in [INVENTORY.md](./INVENTORY.md). Rather than hand-writing from zero, **bootstrap a draft** with `python -m scripts.generate_inventory --crawl` (see [INVENTORY.md](./INVENTORY.md)), then hand-review and fill the human-only fields (`elements_notes`, page-level `errors`, `components`).

### Step 3: Populate `prompts/app_context/`

Put your app's known users, error messages, page flow notes, and anything else the analyst should know. App context is a **module folder**: `core.md` (always injected) plus one `<component>.md` per Jira Component (resolved as above: letter case, spaces, hyphens, singular/plural, one clear misspelling, `components.aliases`). Agent 1 injects `core.md` + the module(s) for the story's component(s); a story with no components is scoped by the pages and modules its text names (X11 - see the architecture notes above), and one that names none, or whose components match nothing, injects all modules. Agent 0's context update reads the notes by the same rule (`core.app_context.select_note_modules`). Each read logs what it was given, e.g. `Module context: Components ['invoce'] -> core.md, invoices.md`. A single `prompts/app_context.md` file still works as a fallback if the folder is absent.

### Step 4: Author one reference test

Write ONE high-quality, hand-crafted Playwright + pytest-bdd test for a representative flow in your app. This becomes the "style baseline" for Agent 2 (mimic) and Agent 3 (compare against).

The reference triplet is:
- `features/<reference>.feature` — Gherkin
- `tests/step_defs/test_<reference>.py` — step definitions
- `pages/<reference>_page.py` — page object

### Step 5: Optional — clean up the previous app's leftovers

If you want a pristine repo for your app:
- Delete the previous `app_inventory/<old-app>.json`
- Delete the previous reference trio and any page objects it left behind:
  `features/<old>.feature`, `tests/step_defs/test_<old>.py`, `pages/<old>_page.py`
- Rewrite `prompts/app_context/` — those modules describe the OLD app's
  behaviour and will actively mislead the agents if left in place
- Delete a top-level `base_url:` left in an older `config.yaml` (only `app_under_test.base_url` is used)
- Rename the `APP_USER_<ROLE>` variables in `.env` and in GitHub Secrets to
  match the new app's roles

### Step 6: Test locally

```bash
python scripts/smoke_test.py           # verifies env + Jira + the LLM endpoint + Playwright
pytest tests/step_defs/test_<your_reference>.py -v   # runs your reference test

# Then with a real Jira story:
python -m agents.agent1_analyst --story <YOUR-KEY> --dry-run
```

If the dry-run output looks good for your app, you're ready to go.

### Step 7: Optional — Agent 0

Leave `agents.agent0_impact.enabled: false` until the inventory pages carry
`components` and the scenarios carry `# JIRA:` markers, and the tracker has an
`Impacts` link type and a sub-task type for the Impact Review (`link_types` and
`agents.agent0_impact.review` in `config.yaml`). Then run
`python -m scripts.onboarding_check`, switch to shadow mode, and go live once
the shadow reports are trusted. See [REUSE_FOR_NEW_PROJECT.md → Attaching Agent 0](./REUSE_FOR_NEW_PROJECT.md#attaching-agent-0-to-another-application).

### Step 8: Operations (health, defects, budgets)

The tracker needs the issue types named in `pipeline_health.issue_type` (Task)
and `defects.issue_type` (Bug) - change them in `config.yaml` if the project
calls them otherwise - and a workflow whose open statuses match
`defects.open_statuses`. Set the `LLM_PRICE_*` variables, or no budget is
enforced. Run the health check once (*Pipeline health* → Run workflow) so the
issue exists, and have the team **watch** it. Set `budget.per_story_usd` and
`per_day_usd` from the costs Agent 5 reports for the first stories.

### What you do NOT need to change

- ❌ Any Python file in `agents/`, `core/`, `integrations/` or `validators/`
- ❌ `config/__init__.py` or `config/paths.py`
- ❌ Any prompt template (`prompts/agent*.md`) — those use `{app_name}` and `{reference_*}` placeholders that read from config
- ❌ Any GitHub Actions workflow file
- ❌ Any test in `tests/unit/`

If the refactor was done correctly, app-onboarding is purely a config/data exercise.

---

## Reading a test failure

Every failure carries a plain-English **CAUSE** and **FIX** alongside the raw
error — in the terminal, in `reports/pytest-report.html`, and in the CI job
summary:

```
------------------------------- Why this failed --------------------------------
CAUSE (element found but empty): The locator RESOLVED - the failure is not a
missing element - but the text it read was empty. Usually an off-by-one into a
neighbouring cell, or a read that beat an async re-render.

FIX: Check the column index if this is a table cell (a leading checkbox or icon
column shifts every index by one)...
```

A Playwright error says what the framework was doing, never what was wrong with
the application. `core/failure_diagnosis.py` maps the recurring signatures —
strict-mode violation, element-found-but-empty, readiness probe returned False,
timeout, result-count mismatch, missing fixture, unimplemented step, broken
import, detached element, unreachable app — to a cause and a remedy. An
unrecognised failure gets a generic entry pointing at the trace rather than
nothing at all.

Adding a signature is a small edit to `_SIGNATURES` in that module: a regex and
a `Diagnosis(label, cause, remedy)`. Order matters — the list is checked
top-down, so the most specific reading goes first. Keep the text app-agnostic:
the signatures are Playwright's and the remedies name BasePage helpers, so the
module works for any application.

Failed tests also leave evidence under `reports/failure-evidence/` — a
screenshot, a video, and a Playwright trace per failing test. On CI these are
in the run's `pytest-report-*` artifact. Open a trace with
`playwright show-trace <file>.trace.zip`; it replays every action and shows the
DOM at the moment of failure.

## Troubleshooting

### Asking for help: the version and a support bundle (P2-19)

Every run says which code it was: each agent's first log line and its job
summary read `qa-agents-framework <version> (<commit>) - Agent <n>`; the Allure
report's environment shows `Framework`; each cost record in the usage ledger
keeps `version`. `python -m scripts.qa version` says the same for a checkout.

To report a problem, open an issue with the **Problem report** form (it asks
for the version, the run and the part) and attach a support bundle:

```bash
python -m scripts.support_bundle --run <run id>     # GITHUB_TOKEN, GITHUB_REPO set
```

It writes one zip: the version and package versions, which settings are set
(by name only), config.yaml and its schema check, the run's details and each
job's log - every one redacted (credential values, login values, token- and
key-shaped strings, email addresses, credential headers, signed URLs). Read it
before you share it: an application's own data in a log is not a secret.
Without `--run` it holds this installation only.

### `MissingEnvVarError: Missing required environment variable(s): ...`

You forgot to fill in `.env` (or in CI, set the secret). Fix by copying `.env.example` to `.env` and filling in real values. The error message lists every missing name at once — fix all of them in one go.

### `RuntimeError: JiraClient: missing required env var(s): JIRA_URL, ...`

Same as above but raised by `JiraClient` directly. Means the env-var validation didn't run before the agent reached `JiraClient`. Should not happen with the refactored code, but can if you call `JiraClient()` directly without going through `main()`.

### `QuotaExhaustedError: LLM API rate limit / quota exhausted...`

Your LLM provider's rate limit or quota has been reached. Options:
1. Wait for the rate limit to reset
2. Switch `LLM_MODEL` in `.env` to a different model
3. Check your API plan limits with your provider

### `[BUDGET] ...` in a log, or *Not reviewed: model budget reached* on a PR

A spend budget stopped a model call before it was made (F-24). The message says
which: **a story's** - the story carries `budget-hold`; remove the label to
allow it one more `budget.per_story_usd`, or leave it held; **the day's** - the
pipeline health issue has a `budget-day-<day>` alert; runs resume the next day,
or raise `budget.per_day_usd`. Re-run the PR's review job once the budget allows
it.

### The cost comment is missing, stale, or there are two

The story's **Model cost for this story** comment (F-31) is brought up to date
after every agent run; the figures themselves are hidden issue properties
(`llm.usage.*`), so nothing is lost when the comment is.
- **Deleted by a person:** the next run posts it again.
- **Not updated, `Cost comment on ... not brought up to date` in the log:** the
  bot account may not edit its own comments (Jira's *Edit Own Comments*
  permission). The run never posts a new comment instead - grant the permission
  and the next run brings it up to date. Agent 5's report still gives the total.
- **Watchers emailed on every edit:** switching the notification off needs a
  (project) administrator; without it the edit notifies, as a new comment
  would (`Editing a comment without notifying needs an administrator` in the
  log once).
- **Two cost comments for one attempt:** two runs recorded the attempt's first
  entries at the same moment (L43). Both show the same total once either is
  updated again; delete either.
- **Back to one comment per run:** `usage_ledger.store: comments`.

### An alert on the pipeline health issue

See the alert table in [Operating the pipeline](#the-pipeline-health-issue-f-23):
each says what it means and when it closes by itself.

### Jira `enhanced_search_issues` not found

You're on an old `jira` package version. Atlassian removed the legacy `/rest/api/2/search` endpoint. Upgrade:
```bash
pip install --upgrade jira
```
Requires `jira>=3.10.5`.

### `StepDefinitionNotFoundError` at test collection

Agent 2's coverage validator should catch this BEFORE the PR is created. If a PR still slips through with this error:
- Check the Agent 2 logs for "Step definition coverage check FAILED"
- Look for an empty quoted value in a Gherkin scenario without a matching `parsers.re()` decorator
- The validator can occasionally miss edge cases — file an issue with the failing scenario

### Filename mismatch (`FileNotFoundError` for a `.feature` file at collection)

Same as above — Agent 2's filename validator catches most of these. If one slips through, check Agent 2 logs for "Auto-correcting filename mismatch" or "Filename consistency error".

### Agent 5 doesn't post a comment

Expected when the PR changes only `prompts/`, `docs/` or Markdown: no browser run, so no report. Otherwise the most common cause: PR branch doesn't contain a Jira key. Agent 5 extracts the story key from the branch name (e.g., `auto/PRJ-5-foo` → `PRJ-5`). Branches without a key cause Agent 5 to skip cleanly with a warning log. Manual fix: pass `--story KEY` explicitly, or rename the branch.

### A merged story got no notes-addition pull request

It runs only for a branch carrying a story key, with Agent 0 enabled (and not
in shadow mode, which prints it) and `context_update.additions` on, and only
once per content of the story and its test cases (`[agent0:context-addition]`
marker carrying that hash, or an existing `context-update/<key>-notes-<hash>`
branch). "No notes addition needed" means every
proposed line was already in the notes, or the model proposed nothing; the
comment lists anything refused (a file the story's Components do not select,
an addition over `max_addition_chars`). Re-run it with Run workflow on Story
Done on merge and the branch.

### The nightly inventory-update pull request did not appear, or left something out

It is opened only when something can be applied (a replaced selector, an
added element, a removed key) and only in Agent 0 live mode with
`inventory_update.enabled`. Nothing is proposed for a crawl that measured no
page (login failed, site down) or a report older than
`uncovered_max_age_hours`; the step fails red when the repository host is
unreachable. Not applied, and listed in the PR instead: a stale key code
names (on `main` or in an open PR), every stale key when the open PRs could
not be read, every page where more than `hold_ratio` of the selectors were
stale, elements with no durable selector, elements gone when the page was
read again (L59), elements over
`max_additions_per_page`, refused names or selectors, an element another page's
key already covers, and a new element found on every page checked (at least
`layout_min_pages`) - a shared section, to add once to an `always` page. A PR you committed
to is never replaced and no second one is opened - merge or close it and the
next night proposes again from `main`.

### Agent 3's check failed with "Could not review this pull request"

The review itself failed - the model gateway refused the request (an outage,
a rate limit, a prompt too large) or the review could not be read. Agent 3
posts the error (secret values redacted) instead of a review, and the check is
red for that reason, not for a finding. Since PR #225 the changed files are
bounded (documentation as diffs, a 300,000-character section budget); re-run
the job, and if the same error repeats, it names the cause. The prompt size is
logged as `Review prompt size`.

### A review comment on Agent 2's pull request was not acted on

Only a **"Request changes"** review, or a conversation comment starting with
**`/fix`**, starts Agent 2's review fix - an approval or an ordinary comment is
conversation. The reviewer needs write access (author association owner, member
or collaborator), bots are ignored, and only pull requests on `auto/*` branches
qualify. The `[agent2:review-fix]` comment on the PR lists each comment's
outcome: **declined** names the reason (a file another story owns, a reserved or
framework file, or a change to what the test cases state), and **Nothing was
pushed** quotes the check that failed. Each review is handled once; ask again
with a new review or another `/fix`. A request whose own run was cancelled (two
reviewers at once) is taken by the next run - its summary lists it under
*also handled*. A line comment by someone without write access is never taken,
not even after its author is given write access; the summary says so and names
them. If **Request changes** is greyed out, you
are the pull request's author: the agents still write with `GH_PAT`, your
account, and GitHub does not let an author request changes - use `/fix`, or set
up the agents' GitHub App ([Agent identity](#agent-identity-the-agents-github-app-f-30)).

### *Agent identity* fails: the GitHub App's token is not created

The App is configured (`GH_APP_CLIENT_ID` is set) but the token could not be made,
so the run stops before any agent writes - on purpose: falling back to `GH_PAT`
would make the agents a person again. The step's message says why:
- *Not Found* / *installation* - the App is not installed on this repository
  (App page → Install App).
- *A JSON web token could not be decoded* / *key* - `GH_APP_PRIVATE_KEY` is not the
  whole `.pem` (include the BEGIN and END lines) or belongs to another App.
- *permission* - the App lacks one of Contents, Pull requests, Issues (write) or
  Actions (read); add it on the App's page and **accept** the new permissions
  in the installation.
To go back to `GH_PAT` for now, empty the `GH_APP_CLIENT_ID` variable.

### Agent 2 shows `[WAIT]` for a story (`waiting_for_open_pr`)

Another open pull request is changing a file this story would write, or already
adds one of its scenarios. Nothing was generated and the labels are unchanged;
the story's `[agent2:waiting]` comment names the PR and the file or scenario.
Merge or close that PR: the next scan continues. See *Two stories on one page
object*. A wait found by the last check, right before the branch, has already
spent the generation calls; they are on the story's ledger as waiting.

### Agent 2 shows `[DEFER]` for a story

The scan's budget was used: `max_stories_per_run` counts the three passes
together (normal, `ai-regenerate`, `ai-update`, in that order), and no story
starts after `scan_deadline_minutes` (12) so the job (25 minutes) always
finishes what it started. Nothing was done to the story and its labels are
unchanged: the next scan takes it. A story that did nothing - blocked on the
same input, or still waiting, with no model call - does not use a place: the
next story waiting takes it (the scan reads several times `max_stories_per_run`
candidates per pass, so there is always one to take it).

### A story's PR was closed without merging

On its first scan after the close, reconcile comments that it saw the close; on
the next (`reconcile.closed_scans`), it sets the story back: `human-approved`,
`ai-coded`, `ai-incomplete` and `tests-run` off, the card to To Do, and a
`story-reset` comment. To code it again, check its test cases and add
`human-approved`. Reopening the PR before then cancels it.

### The hand-over waits with "being revised by another change in progress"

An approved or retired test in this story's Impact Review is still being revised
by another change story (`impact-applied`: handed over, PR not yet merged or
undone). Two changes never revise one test at once. The scan retries by itself
once that change's PR merges or is undone; to go ahead now, reject that row.

### Agent 2 shows `[BLOCK]` for a story, or the story has an `[agent2:blocked]` comment

The final gate refused the story: the generated code still broke a rule after
every repair attempt, or none of the story's new approved test cases got a
scenario, so no pull request was opened. The comment lists the reasons. A rule that survives every repair usually means a test case asks for
something the application cannot show as written - for example an exact
quantity on state the application keeps against a shared account. Change that
test case (or the story): the next scheduled scan then tries again by itself.
Until then the scan skips the story and spends nothing - in every pass, a
story labelled `ai-regenerate` or `ai-update` included (the label stays until a
run succeeds). To retry without an edit - after a framework fix, say - run
Agent 2 with the story's key.

**When the fix is a change to main, the retry is automatic.** A refusal a
person fixes on main - a method added to a reserved page object, a page or
element added to the inventory - records where that fix lives on the comment's
first line (`remedy: methods:<file>=<digest>`, `inventory:<page>=...`,
`inventory-pages=...` or `inventory=...`: a digest of NAMES on main - methods
defined, pages, element keys - so a selector or note edit retries nothing).
Each scheduled scan compares it with main: once the person's pull request has
merged, the story runs again by itself as a normal first run (log: *what its
fix needed has changed on main*). No run by key, no branch to name. Refused
again, the comment is posted again with main as it is now, so each change to
main is retried once, never in a loop. A run by key still starts it at once.
The fix's own pull request does **not** move the story to Done, even on a
branch named after the story: a story branch that is not Agent 2's (`auto/`)
moves it only when the pull request adds or changes one of the story's marked
scenarios (`scripts/close_merged_story.py`, below).

**When the comment says the story needs a page the app inventory does not
have**, no test case is wrong and no repair could fix it: Agent 2 stopped
before repairing (#254), because only a person adds a page to the inventory.
A page name that is a misspelling of one the inventory has is still repaired
as before.

**The page is looked for live first (PW1).** In the same Agent 2 run, the step
*Explore the pages refused stories need* (`scripts/explore_missing_pages.py`,
`core/page_explore.py`) - also when the plan left every test case out with
"not in the app inventory" for a page the inventory has no name for:

1. signs in as the nightly check does and reads the links on the inventory's
   pages (`live_browser.explore_max_pages`) that lead to a page the inventory
   lacks. A link whose path looks destructive (`explore_never_visit`: sign-out,
   delete, ...) is never opened, only listed;
2. picks the page: the link whose path is the page name the generated code
   used (no model call) - for a template's name, the record the refusal names
   (a path written with spaces is read as the same page the browser shows
   percent-encoded) - else **one light model call** that reads the story,
   its test cases and the refusal against the links - and may answer that
   none fits. Each link carries the group it sits under, when the page groups
   its links (the toggle that opens its container, the container's label, or a
   labelled landmark): two links reading the same text, such as "Alpha" under
   "North" and under "South", are told apart by the group the story names. A link that is one of at least `explore_family_min` (3) links
   under the same parent path (`/brand/a`, `/brand/b`, ...) opens one page of
   a **template**: the page proposed is the template - `url:
   /brand/{brand_id}`, named after the parent segment, read at the chosen link
   (`url_sample`), as a page per record is in the inventory - never a page
   named after the one record read. It is read at a second record too, and
   only the elements both readings give with the same selector are proposed:
   the first record's own (a heading naming it) would be a key that matches
   that record only, and is listed apart for a person;
3. reads that page with the nightly check itself
   (`check_inventory_staleness --inventory <inventory with the page> --page
   <page> --compare --headings`) and keeps its elements by the nightly
   update's rules: no element without a durable selector, the refusal rules,
   at most `explore_max_elements`. Two additions for a page read for the first
   time: its visible h1/h2 headings whose text names one element - by its
   exact text, else as the h1/h2 holding it (a heading with markup inside it,
   such as a word a third-party script wrapped in a link) - and that are not
   in the page's header, footer or menu, nor covered by a key of this page or
   another one (a side panel shown on both is the other page's)
   (`<text>_heading` - the generator never captures a heading), and the items
   of a list another page's **family** key covers (same template: they are this
   page's content, listed under *Same template as*) - such an item is declared
   `multi_match` on the new page too when it is that family's own selector or
   was read on several elements; an element a single key or an `always` page
   covers is still shared chrome, not added;
4. opens **one pull request** on `live_browser.explore_branch_prefix` adding the
   page in the inventory's own shape - `url`, `components`, `elements`, and
   `multi_match` / `conditional` with their notes when it declares any - and
   comments on the story
   (`[inventory-explore]`). A story or page with such a pull request open is
   not explored again, nor a story whose proposal you closed without merging.

`components` are named as the other pages' are: the story's Components, else
the words of the link that opened the page (the application's own name for it,
as "Test Cases" is - its text, not the letter case CSS shows, and without a
count badge such as `(6)`), else the page name in words - never empty (the
onboarding check flags a page without one, and Agent 0's layer 2 would read
the whole suite for it). A template's page takes its page name in words: its
link names one record.

**A missing element of a page the inventory has** (the validator's unknown key,
or a plan reason placing it "on <a known page>" - also written the code's way,
"on pages/<page>" or "on <page>/<something> page") is explored the same way
without the link step: that page is read live and the elements the nightly
update would add to it - plus its headings and its template's list items - are
proposed in one pull request (`.../<page>-elements`). Only additions: the
page's other keys, notes and fields stay as they are, and an element an open
nightly-update or heal pull request already gives a key is not proposed again.
No model call.

Check the page in the pull request (names, selectors; add notes, `conditional`
elements a crawler cannot see) and **merge it: "Story Done on merge" starts
Agent 2 on the story again** (`scripts/resume_explored_story.py`) - unless
the story has an open pull request, which you merge or close first. When no
link fits, the page did not load, or it has no durable element, the comment
says so and nothing is proposed: add the page by hand - `python -m
scripts.plan_inventory page --page <page> --url /<path> --component
"<Component>" --element <key>="<selector>"`, with at least one element you can
see on the page - in a pull request; once it merges, the next scheduled scan
runs Agent 2 on the story by itself (an element added by hand with
`plan_inventory element` the same). A page reached only by a form or a script
has no link, so it is always added by hand.

**When the comment says a reserved page object lacks a method**, Agent 2 may
not edit that file, so no repair can add the method: a person adds it, or
rewords the test case to use what the page already offers. The comment then
ends with **Suggested method(s) - drafted by the model, never committed**
(E289, `agents/agent2_reserved_methods.py`): one light model call
(`LLM_MODEL_LIGHT`, else `LLM_MODEL`) drafts each method from the reserved file
itself, the step function that calls it (as the repair first saw it), the
page's inventory elements, the BasePage helpers and the code generator's own
page-object rules (there is no second attempt). A draft is shown only when
it is one method with the name and a signature that takes the step's call, the
code-safety check finds nothing in it, and the page-object checks the repair
runs find nothing new with it added to the file (an unknown key, a helper no
class defines, a duplicate, a reader that does not wait ...); otherwise the
comment says why it is not shown, and a method needing an element the
inventory lacks is named with that element instead. The draft is text only -
in the comment and, folded, in the run log (*Suggested method (not committed,
...)*); nothing is written to a file or a branch. Read it, copy it into the
reserved file in a reviewed pull request (or write your own) and merge it: the
next scheduled scan runs Agent 2 on the story by itself (see *When the fix is a
change to main* above). The call is made only when the comment is posted and
this is the comment's cause (a missing page or element comes first), so a
refusal already said costs nothing more; at most
`agents.agent2_coder.suggest_reserved_methods_max` (3) methods per refusal -
the rest are named under *Not drafted* (a repair may have called one need by
several names); `suggest_reserved_methods: false` turns it off. Each code block
starts with `# in class <Class> (<file>)` and the method below it keeps its
class indent, ready to paste. The call has room for the light model's reasoning
as well as the drafts (12,288 tokens + 2,048 per method); a call that fails all
the same is said on the comment (*No method was drafted: the drafting call
failed ...*), and the refusal itself is always posted.

### The story has `ai-incomplete`, or an `[agent2:incomplete]` comment

Agent 2 opened the pull request, but at least one approved test case has no
scenario of its own. The comment (and the PR body, under *Approved test cases
not automated*) names each one with its reason: the line the plan wrote for it
(`Skipped: <KEY> -- <reason>`), or "the model gave no reason". The usual causes:
an element missing from the inventory (the nightly inventory update proposes a
live one; P1-4 covers one not deployed yet), a test case asking for something
the page cannot show (edit it), or a title clash - its summary is the title of
another test case's scenario (retire it if it duplicates that one, else give it
a distinct summary). Fix the cause, merge the story's PR, then add `ai-update`:
it generates only the missing scenarios and removes `ai-incomplete` when none
is left. Listed **without** the label: a covered case whose scenario is outdated
(`ai-update` revises it) or has no marker (`python scripts/backfill_markers.py
propose`), and a scenario no test case could be paired with.

### Agent 4 log says "waiting for earlier run(s)"

Another pull request's browser run, the nightly run, or a full run started by
hand started earlier and has not finished; the runs take turns because they
share the live application and its accounts. Only projects whose tests share
accounts wait (`test_run.test_data: shared`, the default, and `per_worker`,
whose worker *n* is the same account in every run - its tests still run in
parallel inside the run); with `test_owned` the runs go ahead in parallel. The wait is capped at 15
minutes, after which the tests run anyway. A full run (nightly or by hand) has
its own concurrency group, so a merge to `main` while it runs does not cancel
it.

### A test failed with `HTTP 503` (or another 5xx / 429) from the application

From CI the application under test can refuse requests for a moment while it
loads fine in a browser (L14). Two retries absorb a short burst:
`BasePage.navigate()` retries a page load after the waits in
`browser.navigation_retry_delays_ms` (default 3 s, then 8 s; `[]` turns it off),
and Agent 4 re-runs a test whose failure names a 5xx or 429 up to twice, 20 s
apart. An action's own request - an add-to-cart call, a link followed to a
page - answered with one makes the next step fail on something else ("row not
found", "element never appeared"); `tests/conftest.py` then restates that
failure to name the request and its status, so it is re-run as well (PR #215).
A request the server later answered successfully is not named.
The log shows `succeeded on attempt N` for a page load and the
`Keep only the final attempt` step lists every re-run test - whether the
re-run plugin writes every attempt (collapsed to the last) or only the final
one (`core/rerun_record.py` records a `reruns` property on it at the source).
A test still
failing this way means the outage outlasted both: re-run the job. A 4xx, an
assertion or a timeout is never retried.

### *Install Playwright browsers* shows a warning, or fails

`scripts/install_browser.sh` installs the browser and its OS packages, each try
cut off after 180 s (`INSTALL_TIMEOUT`). When the package mirrors cannot be
reached (11 Nov 2026: about 15 minutes of "Temporary failure resolving"), two
tries fail, the browser is installed alone and started once: the step passes
with *starts without the freshly installed OS packages* and the run goes on.
It fails only when the browser cannot start either - re-run the job later.

### Inventory Health failed with "LOGIN FAILED at <login page>"

The check could not sign in at the login page the inventory records, so it
wrote no report (and nothing was handed to Agent 0): every page would have
redirected to the login screen and every selector would have read as stale.
Usually the application was slow or unavailable (12 Nov 2026: the login form
did not appear within 15 s; the re-run passed). The workflow now verifies once
more by itself when the application is up (X9), so this headline means the
second reading failed too: check the application and the `APP_*` credentials.
An application that is not up is an alert on the pipeline health issue, not a
red run.

### Inventory Health says "The inventory was NOT checked — an earlier step of the job failed"

A step before the check failed (checkout, setup, the image), so the verifier
never ran: the report says nothing about the inventory, the probe and the
second reading are skipped, and the run stays red. Open the first failed step
of the job and fix that; then run the workflow again. Before #760 the same run
read "crashed" (#759 also stopped the probe and retry from running after it).

### A run waits on "GitHub detected that this workflow file may be malicious"

GitHub's own check, not a setting of the repository: it holds the run for
everyone, the owner included, until someone with write access opens it and
chooses *Approve and run* (the API cannot; the run has no jobs and its
conclusion is `action_required`). GitHub does not publish what it looks for;
the pattern known to set it off is a step handed every secret of the
repository (`toJSON(secrets)`), which a project's workflows had until
1.0.0-rc.5.2. Look for it in the workflow: if it is there, set
`test_run.login_roles`, run `sync` with the current framework and commit the
workflows. If it is not, read the file as GitHub asks before you approve it.

### Inventory Health says "Some pages were not read — not drift"

Some pages answered with a timeout, a refusal or a server error, and nothing
on the pages that were read would break a test. The output lists them under
`not read just now` with their reason (`[page] not read - HTTP 521`). That says
nothing about the inventory, so change nothing: Agent 0 seeds nothing from
those pages, and the pipeline health issue carries the alert
`pages-not-read-inventory-health` until a night reads every page. Before 4 Dec
2026 the same night read "Selector drift detected" with every selector count
at 0 (five pages answered HTTP 521/525 while the rest of the application was
up). If the same pages stay unread night after night, open them in a browser:
the application's server is the problem.

### `LLM returned None — could not produce valid <Schema>`

Structured-output mode failed. Two common causes:
1. A safety filter blocked the response (rare with code/test content)
2. The Pydantic schema has a feature the provider can't compile (e.g., regex pattern, complex `maxItems`)

Check the schema for any constraints beyond the basics (Literal, default, min_length on lists). Per `core/schemas.py` notes, avoid `max_length` on lists of complex objects.

### Agent 0 did nothing for a story

- Check the mode: `agents.agent0_impact.enabled` is `false` by default.
- The story must carry `impact-check`. A story whose text has not changed since the last analysis is skipped on purpose.
- Shadow mode posts a report and adds no label — that is expected.

### An Impact Review was marked Done but nothing was handed over

The hand-over happens on the next full scan: the weekday schedule, or a manual
run of Agent 0 with `story_key` left blank. A run with `story_key` set analyses
that one story and does not hand over. If the review data cannot be read, or has
no decided rows, the hand-over refuses and
the run logs the story as `waiting` with the reason — fix the Decision column
and run Agent 0 again.

### A change story's PR was closed but the tests still show the revised text

Reconcile acts on a close seen on `reconcile.closed_scans` scans (default 2,
consecutive), so a sweeper close-and-reopen is never mistaken for a rejection. After the first scan the
story carries a `[agent0:reconcile] closed-unmerged` comment; the undo happens on
the next one.

---

## Diagram reference

The four diagrams below are the detailed views. The high-level one is in the
README's [Architecture](../README.md#%EF%B8%8F-architecture) section — kept
there once, so the overview stays short and cannot drift.

These render natively on GitHub in the browser, which is the most reliable way
to read them. In VS Code they need the **Markdown Preview Mermaid Support**
extension (`bierner.markdown-mermaid`), and note that it re-renders on SAVE —
an unsaved buffer shows an empty box with zoom controls rather than the
diagram. Any single block can also be pasted into
[mermaid.live](https://mermaid.live) to view or edit on its own.

### Pipeline overview

```mermaid
flowchart TB
    subgraph JIRA["🎫 Jira Cloud"]
        Story["📋 Story<br/>label: ai-ready"]
        TC["📝 Test Cases<br/>(linked issues)"]
    end

    subgraph PIPELINE["🔄 Pipeline"]
        A0["🤖 Agent 0: Impact Analyst<br/>agent0_impact.py"]
        H0{{"🛑 Human Gate<br/>Impact Review"}}
        A1["🤖 Agent 1: Test Designer<br/>agent1_analyst.py"]
        H1{{"🛑 Human Gate<br/>label: human-approved"}}
        A2["🤖 Agent 2: Coder<br/>agent2_coder.py"]
        PR["🔀 GitHub PR<br/>auto/KEY-feature-name"]
        A3["🤖 Agent 3: Reviewer<br/>agent3_reviewer.py"]
        H2{{"🛑 Human Gate<br/>PR review + merge"}}
        A4["🤖 Agent 4: Runner<br/>agent4_runner.yml"]
        A5["🤖 Agent 5: Reporter<br/>agent5_reporter.py"]
    end

    subgraph LLMGROUP["🧠 LLM"]
        LLM["OpenAI-compatible endpoint<br/>+ Pydantic structured output"]
    end

    Story -->|"impact-check"| A0
    A0 -->|"Impact Review"| H0
    H0 -->|"hand-over: ai-ready"| A1
    Story -->|"reads requirement"| A1
    A1 -->|"creates Test Case issues"| TC
    A1 -->|"label: ai-processed"| Story
    TC --> H1
    H1 -->|"approved"| A2
    A2 -->|"generates code,<br/>opens PR"| PR
    A2 -->|"label: ai-coded"| Story
    PR --> A3
    A3 -->|"posts review<br/>comment"| PR
    PR --> A4
    A4 -->|"junit.xml +<br/>HTML report"| A5
    A5 -->|"summary comment +<br/>label: tests-run"| Story
    A3 --> H2
    A5 --> H2
    H2 -->|"merged: Done"| Story

    PR -.->|"changes requested:<br/>label ai-regenerate<br/>-> fresh rev2 branch"| A2
    Story -.->|"label ai-update:<br/>splice changed, new and removed<br/>scenarios into existing files"| A2

    A0 <-.->|"seeds + judgement"| LLM
    A1 <-.->|"prompt +<br/>structured output"| LLM
    A2 <-.->|"plan + per-file<br/>generation"| LLM
    A3 <-.->|"review prompt"| LLM
    A5 <-.->|"summary prompt"| LLM

    classDef agent fill:#4a90e2,stroke:#2c5aa0,color:#fff
    classDef human fill:#f5a623,stroke:#b07415,color:#fff
    classDef jira fill:#0052cc,stroke:#003d99,color:#fff
    classDef llm fill:#34a853,stroke:#1e7733,color:#fff
    classDef artifact fill:#9b9b9b,stroke:#666,color:#fff

    class A0,A1,A2,A3,A4,A5 agent
    class H0,H1,H2 human
    class Story,TC jira
    class LLM llm
    class PR artifact
```

### Component view

```mermaid
flowchart LR
    subgraph CFG["⚙️ Configuration Layer"]
        CY["config.yaml<br/>app_under_test, browser"]
        ENV[".env<br/>secrets"]
        AC["AppContext<br/>app_context.py"]
        CY --> AC
        ENV --> AC
    end

    subgraph DATA["📦 Data Layer"]
        INV["app_inventory/&lt;app&gt;.json<br/>pages + selectors"]
        REF["features/<ref>.feature<br/>tests/step_defs/test_<ref>.py<br/>pages/<ref>_page.py"]
        ACMD["prompts/app_context/<br/>core.md + modules<br/>(Agent 1 only)"]
    end

    subgraph PROMPTS["📝 Prompts Layer<br/>(templated)"]
        P0["agent0_seeds.md · agent0_adjudicate.md<br/>agent0_wording.md · agent0_context_notes.md<br/>agent0_context_additions.md"]
        P1["agent1_analyst.md · agent1_impact_aware.md"]
        P2P["agent2_coder_plan.md"]
        P2G["agent2_coder_generate.md"]
        P2R["agent2_review_triage.md"]
        P3["agent3_reviewer.md"]
        P5["agent5_reporter.md"]
    end

    subgraph AGENTS["🤖 Agents Layer"]
        AG0["agent0_impact.py<br/>+ core/impact_*.py"]
        AG1["agent1_analyst.py"]
        AG2["agent2_coder.py"]
        AG3["agent3_reviewer.py"]
        AG5["agent5_reporter.py"]
    end

    subgraph CLIENTS["🔌 integrations/ + core/llm_client.py"]
        JC["Tracker Protocol<br/>jira_client.py"]
        GC["RepoHost Protocol<br/>github_client.py"]
        LC["core/llm_client.py<br/>retry + quota"]
    end

    AC --> AG0
    AC --> AG1
    AC --> AG2
    AC --> AG3
    INV -.uses.-> AC
    REF -.uses.-> AC
    ACMD -.uses.-> AG1

    AG0 --> P0
    AG1 --> P1
    AG2 --> P2P
    AG2 --> P2G
    AG2 --> P2R
    AG3 --> P3
    AG5 --> P5

    AG0 --> JC
    AG0 --> GC
    AG0 --> LC
    AG1 --> JC
    AG1 --> LC
    AG2 --> JC
    AG2 --> GC
    AG2 --> LC
    AG3 --> GC
    AG3 --> LC
    AG5 --> JC
    AG5 --> GC
    AG5 --> LC

    classDef cfg fill:#e8f4f8,stroke:#4a90e2
    classDef data fill:#fef5e7,stroke:#f5a623
    classDef prompt fill:#e8f5e9,stroke:#34a853
    classDef agent fill:#e3f2fd,stroke:#2c5aa0
    classDef client fill:#f3e5f5,stroke:#8e24aa

    class CY,ENV,AC cfg
    class INV,REF,ACMD data
    class P0,P1,P2P,P2G,P2R,P3,P5 prompt
    class AG0,AG1,AG2,AG3,AG5 agent
    class JC,GC,LC client
```

### Agent 2 internal flow (two-stage generation)

```mermaid
sequenceDiagram
    participant U as User / Scan
    participant A2 as Agent 2 (Coder)
    participant J as Jira
    participant L as LLM endpoint
    participant V as Validators
    participant G as GitHub

    U->>A2: --story PRJ-5
    A2->>A2: AppContext.load()<br/>(config.yaml + inventory)
    A2->>J: get linked Test Cases
    J-->>A2: list of test cases
    A2->>A2: dedup against<br/>existing scenarios
    A2->>G: open PRs and their files (in flight)
    Note over A2: another open PR adds one of<br/>these scenarios → wait, no model call

    Note over A2,L: STAGE 1 — Plan
    A2->>L: prompt + CodePlan schema
    L-->>A2: CodePlan (file paths,<br/>branch name, PR title)
    A2->>A2: validate_paths_against_policy
    Note over A2: another open PR changes a planned<br/>file → wait (plan call spent)

    Note over A2,L: STAGE 2 — Per-file generation
    loop for each file in plan
        A2->>L: prompt + file metadata
        L-->>A2: file content (text)
        A2->>A2: extract from markdown fences
    end

    Note over A2,V: Repair loop
    loop up to 4 attempts, while repairable errors remain
        A2->>V: repairable checks (_collect_repairable_errors)
        V-->>A2: errors, routed to their files
        A2->>L: regenerate only the broken files
    end
    Note over A2,L: change story: splice revised scenarios<br/>into the owners' files, one call each

    Note over A2,V: Final gate (11 hard gates)
    A2->>V: validate_filename_consistency
    V-->>A2: errors / corrections
    A2->>V: validate_step_definitions_complete
    V-->>A2: errors / OK

    Note over A2,G: Push & open PR
    A2->>G: create branch
    A2->>G: commit each file
    A2->>G: open PR
    G-->>A2: PR URL
    A2->>J: label parent ai-coded
```

**Reading the sequence above, step by step:**

| Step | What actually happens |
|---|---|
| `AppContext.load()` | Reads `config.yaml` → base_url, reference files, reserved paths, and the app inventory. **Not** `prompts/app_context/*.md` — those go to Agent 1 alone. The similar names are unrelated. |
| `get linked Test Cases` | Jira, filtered on `ai-processed` + `human-approved` |
| `dedup against existing scenarios` | Skips test cases already covered by a scenario in the repo (marker, then title without the `[type]` tag). `ai-regenerate` bypasses this |
| `open PRs and their files` | `core/in_flight.py`: a scenario another open PR adds, or (after the plan) a planned file another open PR changes, makes the story wait for the next scan - nothing generated, labels unchanged |
| **Stage 1 — Plan** | ONE structured LLM call against the `CodePlan` schema: file paths, file types, branch name, PR title. No code yet |
| `validate_paths_against_policy` | Aborts if the plan targets a reserved file, or would recreate an extendable one, so the model cannot overwrite your gold-standard reference |
| **Stage 2 — Per-file** | One text-mode call per file. Each prompt carries the filtered inventory, the reference trio, the AST-extracted BasePage helpers, the page objects already written (this run, the story's branch, or `main`) and, for step definitions, the committed body of every Then step the feature reuses |
| `extract from markdown fences` | Strips the ```` ```python ```` wrapper the model adds even when told not to |
| **Hard validators** | The 37 checks above - the 11 hard gates in order, plus `_collect_repairable_errors()` and `_absence_claim_errors()`. Repairable failures go to the repair loop; the rest abort |
| `create branch / commit / open PR` | `auto/<KEY>-<feature>`, then `ai-coded` on the parent story |

Why two stages: asking for structure AND large code bodies in one call
truncates, hallucinates, or returns malformed JSON. A structured plan followed
by per-file text generation is dramatically more reliable, and it means a
single bad file can be regenerated without redoing the batch.

### State / labels lifecycle

```mermaid
stateDiagram-v2
    [*] --> ai_ready: Human creates story
    ai_ready --> ai_processed: Agent 1 runs

    state human_review <<choice>>
    ai_processed --> human_review: Human reviews TCs
    human_review --> human_approved: ✅ Approve
    human_review --> ai_skip: ❌ Reject
    human_review --> ai_processed: Edit & retry

    human_approved --> ai_coded: Agent 2 runs

    ai_coded --> tests_run: PR opens → Agents 3, 4 + 5 run

    state pr_state <<choice>>
    tests_run --> pr_state: Human reviews PR
    pr_state --> done: Merge → Done
    pr_state --> ai_regenerate: Request changes

    ai_regenerate --> ai_coded: Agent 2 runs<br/>(rev2 branch)

    done --> [*]
    ai_skip --> [*]: Story closed (skipped)
```

### Updating these diagrams

1. Edit the Mermaid blocks directly in this `.md` file
2. Preview on [mermaid.live](https://mermaid.live) to verify rendering
3. GitHub renders Mermaid natively in `.md` files — no extra build step

If you change the high-level pipeline, update the overview in `README.md`
(Architecture) - its one copy - plus the detailed views here.

---

## State management deep-dive

There is **no database, no orchestrator process, and no in-memory state**.
All pipeline state lives in two external systems the agents read and write:

1. **Jira labels and marker comments** — workflow position of every story; Agent 0's review data, snapshots, traces and reconcile memory (`[agent0:…]` comments)
2. **GitHub** — code state (branches, commits, PRs, JIRA markers inside files)

Any agent, at any time, can reconstruct exactly where a story is by reading
these two sources. That's what makes the pipeline crash-safe: a workflow can
die mid-run and the next cron tick resumes correctly, because nothing was
"in flight" in memory — every completed step already persisted its marker.

### The label state machine

```
Initial state (story freshly created): no labels
       │
       │  human adds
       ▼
   [ai-ready]                           ← Agent 1's cron will pick this up
       │
       │  Agent 1 runs:
       │  - creates Test Case issues in Jira
       │  - adds 'ai-processed'
       │  - removes 'ai-ready'
       ▼
   [ai-processed]                       ← human-review phase
       │
       │  human reviews Test Cases, edits any descriptions in Jira
       │  human adds 'human-approved'
       ▼
   [ai-processed, human-approved]       ← Agent 2's cron will pick this up
       │
       │  Agent 2 runs (normal mode):
       │  - LLM plans + generates feature, step_defs, page_objects
       │  - commits, opens PR
       │  - adds 'ai-coded'
       │  - Agents 3, 4, 5 fire on the PR
       ▼
   [ai-processed, human-approved, ai-coded]       ← terminal state for "happy path"

──────────── Iteration paths from here ────────────

If a Test Case description was edited in Jira AFTER initial coding:
       │
       │  human adds 'ai-update'
       ▼
   [ai-processed, human-approved, ai-coded, ai-update]
       │
       │  Agent 2 runs run_update():
       │  - surgical splice of feature file
       │  - splices new step functions into the step_def file
       │  - orphan cleanup on page objects
       │  - opens NEW PR on -update1 branch
       │  - removes 'ai-update' (one-shot)
       ▼
   [ai-processed, human-approved, ai-coded]       ← back to terminal

If you want a FULL rewrite (e.g., framework changes, major redesign):
       │
       │  human adds 'ai-regenerate'
       ▼
   [ai-processed, human-approved, ai-coded, ai-regenerate]
       │
       │  Agent 2 runs run(is_regenerate=True):
       │  - skips dedup
       │  - regenerates EVERYTHING
       │  - branch with -rev2 suffix (preserves original PR)
       │  - removes 'ai-regenerate' (one-shot)
       ▼
   [ai-processed, human-approved, ai-coded]       ← back to terminal

To opt out a story permanently:
       │  human adds 'ai-skip'
       ▼
   [..., ai-skip]                       ← Agent 1 + Agent 2 will skip this story forever
```

A change story enters before `ai-ready`:

```
[impact-check] ──Agent 0──► [impact-proposed] ──Impact Review Done, hand-over──► [ai-ready]
    ──Agent 1 impact-aware──► [ai-processed, impact-applied] ── … normal path … ──►
        PR merged          → impact-applied removed
        PR closed unmerged → (closed_scans scans, default 2) undo: [impact-reverted], pipeline labels reset, card → To Do
```

#### Label semantics table

The one reference of every label the pipeline reads or writes (configuration:
`config/config.yaml` → `agents.agent1_analyst`, `agents.agent2_coder` and
`agents.agent0_impact.labels`).

| Label | Type | Set by | Removed by | Meaning and effect |
|---|---|---|---|---|
| `ai-ready` | one-shot trigger | human | Agent 1 on success | "Agent 1, process this story" - Agent 1's `--scan` picks it up |
| `ai-processed` | sticky marker | Agent 1 | reconcile, when it undoes a change story (`reconcile.reset_labels`) - otherwise never | "Agent 1 finished, Test Cases created" - Agent 1 excludes it (idempotency); Agent 2 requires it (prerequisite) |
| `human-approved` | sticky gate | human | reconcile (a change undone, or a story whose PR closed unmerged) | "I reviewed the Test Cases and approve" - Agent 2 requires it, as proof a human reviewed them |
| `ai-skip` | permanent opt-out | human | human | "Don't process this story (override)" - excluded by ALL agents, the story is invisible |
| `ai-coded` | sticky marker | Agent 2 | reconcile (a change undone, or a story whose PR closed unmerged) - otherwise never | "Agent 2 finished, code exists, PR opened" - normal-mode Agent 2 excludes it; implicitly what `ai-update` / `ai-regenerate` work on |
| `ai-incomplete` | state marker | Agent 2 | Agent 2 - the run (`ai-update`, `ai-regenerate`) that leaves no approved test case without a scenario; reconcile on undo | "An approved test case has no scenario of its own" - the `[agent2:incomplete]` comment says which and why |
| `ai-update` | one-shot trigger | human | Agent 2 on success | "Surgically update code for changed/added/deleted Test Cases" - Agent 2 runs `run_update()` instead of `run()` |
| `ai-regenerate` | one-shot trigger | human | Agent 2 on success | "Regenerate code for this story - full rewrite" - Agent 2 runs `run(is_regenerate=True)` on a `-revN` branch |
| `tests-run` | sticky marker | Agent 5 | reconcile (undo, or a new story's PR closed unmerged) | "Agent 5 posted test results on the story" |
| `impact-check` | one-shot trigger | human | Agent 0 (analysed) | "Agent 0, analyse this change story" |
| `impact-proposed` | gate marker | Agent 0 | hand-over | "An Impact Review is open; a person decides" - Agents 1 and 2 exclude the story |
| `impact-applied` | sticky marker | Agent 1 impact-aware | reconcile (merged or undone) | "Approved tests were revised; waiting for the PR to merge or close" - reconcile watches the PR |
| `impact-reverted` | terminal marker | reconcile | human (to retry) | "The PR closed unmerged; the change was undone" - the card moves to To Do |
| `ai-retired` | test-case marker | hand-over / reconcile | reconcile on undo | (on a Test Case) "Retired by a change; not run" |
| `inventory-drift` | sticky marker | Agent 0 drift job (live) | never (the story keeps it for life) | (on the drift maintenance story) "Selectors stopped matching; these tests are affected" - the next night reuses the story |
| `budget-hold` | gate marker | any agent stopped by the story's budget (F-24), or the budget preflight before Agent 1 or Agent 2 starts a story that cannot finish within what is left | human (allows one more `per_story_usd`), or a new attempt's ledger reset - the story re-processed from `ai-ready`, or a change story analysed again after later agents worked on it (its budget starts from zero) | "This story reached its model budget; no agent works on it" - every selection excludes it |
| `pipeline-health` | identity | the first alert / the health check | never | (on the one pipeline health issue) "Watch this for alerts" (F-23) - finds that issue |
| `ai-defect` | identity | defect triage | never | (on a defect) "Raised by the defect triage" (F-22). The triage finds it again by the test and cause in its triage data: `defect_label(test, cause)` is its fingerprint, computed again from the triage data (`fingerprint_of()`). A defect raised before #250 may still carry an `ai-defect-<hash>` code label - the fallback, removed on its next update or by `scripts.tidy_defect_labels` |
| `ai-defect-passing` | state marker | defect triage (test passes on `main`) | defect triage (fails again) | (on a defect) "Its test passes on `main` again; a person may close it" |
| `ai-defect-unmapped` | state marker | defect triage | defect triage (once the test is traced) | (on a defect) "Nothing traces its test to a test case or a story" |

`ai-processed`, `human-approved`, `ai-coded` and `ai-incomplete` are also removed by reconcile
when it undoes a change story (`reconcile.reset_labels`), so a retry starts
clean.

**Sticky vs one-shot is the core design idea.** Sticky labels are facts
("this happened") and provide idempotency — cron can fire every 30 minutes
and re-scanning is harmless because completed stories are excluded by their
own markers. One-shot labels are commands ("do this once") and are consumed
on success so they can't re-trigger.

### How each agent knows its next step

No agent decides "what's next" for the pipeline. Each agent independently
answers one question — "is there work matching MY selection rules?" — via a
JQL query built from config.yaml:

- **Agent 1**: `labels = ai-ready AND labels != ai-processed AND labels != ai-skip AND labels != impact-check AND labels != impact-proposed`
- **Agent 2 normal**: `labels = ai-processed AND labels = human-approved AND labels != ai-coded ...`
- **Agent 2 regen**: `... AND labels = ai-regenerate`
- **Agent 2 update**: `... AND labels = ai-update`
- **Agent 0 scan**: `labels = impact-check` (analysis), then `labels = impact-proposed` whose Impact Review is Done (hand-over)
- **Agent 0 reconcile**: `labels = impact-applied`
- **Agent 3 / 4 / 5**: not Jira-driven at all — they react to GitHub PR
  events (opened / synchronize). The PR's existence IS their trigger state.

The "handoff" between agents is simply: Agent N's completion label is part
of Agent N+1's required-label set. The pipeline order is emergent from the
label algebra, not coded anywhere as a sequence.

### Fine-grained state: JIRA markers inside feature files

Labels track story-level state. Scenario-level state (which Test Case maps
to which code, and whether it changed) lives in the feature files themselves:

```gherkin
# JIRA: PRJ-29 (hash: a4f9c2e1)
Scenario: Verify default sort order
```

A marker may also carry `owner: <KEY>` (the story that owns the test case) and
`impacted-by: <KEY>,…` (change stories that revised it), written by
`format_marker()`; markers without them parse exactly as before.

- The **key** ties a scenario to a Jira Test Case permanently.
- The **hash** (SHA-256 of the Jira description, first 8 chars) detects
  edits: `classify_test_cases()` compares file hashes against live Jira and
  buckets every TC as unchanged / modified / new / orphan. This is how
  `ai-update` knows exactly which scenarios to touch.

### What each store is authoritative for

| Question | Authoritative source |
|---|---|
| Has Agent 1 processed this story? | Jira: `ai-processed` label |
| May Agent 2 run? | Jira: `human-approved` present |
| Does code exist for this story? | Jira: `ai-coded` + GitHub: `auto/<KEY>-*` branch |
| Which scenario belongs to which TC? | GitHub: `# JIRA:` markers in .feature files |
| Did a TC change since coding? | Hash in marker vs live Jira description |
| Was the PR reviewed? | GitHub: Agent 3's PR comment exists |
| Did tests pass? | GitHub: Agent 4 check status + JUnit artifact |
| Was the result reported? | Jira: Agent 5's comment and the `tests-run` label (a re-run posts another comment) |
| What did a change revise, and how to undo it? | Jira: snapshot comments on each test case + trace comments on owners |
| Has a closed PR been seen once already? | Jira: `[agent0:reconcile] closed-unmerged` comment on the change story |
| How many defects were opened and closed, per module and sprint? | The results store branch: `defects.json` and `sprints/` (the tracker for the current state of each open defect) |

### Marker comments

Every comment an agent writes for its own later use starts with a marker, so
any run can find it again. All are plain Jira comments.

| Marker | On | Written by | Meaning |
|---|---|---|---|
| `[LLM-USAGE]` | story | Agents 0, 1, 2, 3, 5 | Comment ledger only (and stories costed before F-31): one run's tokens and cost; Agent 5 totals them. With the property ledger each run is the hidden property `llm.usage.<time>.<id>` and the story has one **Model cost for this story** comment per attempt, edited in place |
| `[LEDGER-RESET]` | story | Agents 0, 1 | Comment ledger only: entries above it belong to an earlier attempt and are not totalled. With the property ledger: the hidden `llm.reset.<time>.<id>`, and a closing line on the old attempt's cost comment |
| `[agent0:report]` | story | Agent 0 | The analysis report (shadow or live); a re-analysis carries its `[agent0:delta]` line as the second line. When an Impact Review exists, the data block the agents read is in the review only - the story's report points to it |
| `[agent0:delta]` | story | Agent 0 | A re-analysis after the story changed: what moved - inside that analysis's report comment; on its own only when an approved review stands and nothing new is to be reviewed |
| `[agent0:no-component]` | story | Agent 0 | No longer posted (F-31): the report's *No Component* line says it, with the advice. Older stories may carry it |
| `[agent0:context-update]` | story | Agent 0 | The context-update PR link, or "No context update needed"; carries the story-text hash |
| `[agent0:context-addition]` | story | Done on merge (Agent 0's context update) | The notes-addition PR link, or "No notes addition needed"; carries the hash of the story and its test cases, so an edited story or edited test cases are checked again |
| `[agent0:trace]` `will-revise` / `result` / `merged` / `restored` | owning story | Agent 0 hand-over, Agent 5, reconcile | What a change story did to this story's tests |
| `[agent0:snapshot]` | test case | Agent 1 impact-aware | The text before revision: the undo source |
| `[agent0:reconcile]` `closed-unmerged` / `reverted` / `no-pr` / `ask-a-person` | story | reconcile | Reconcile's memory between scans |
| `[agent0:outcome]` | story | Agent 5 | Comment ledger only: Agent 0's prediction scored against what the PR changed and failed. With the property ledger it is a line of Agent 5's report for that PR, kept as the hidden `agent0.outcome.<hash>` |
| `[agent1:coverage]` | story | Agent 1 (also its coverage-only mode, C4) | Each acceptance criterion and the test case(s) that verify it, with the step that proves it; a map made later from existing test cases says so and lists its gaps |
| `[agent1:stopped]` | story | Agent 1 scan | The draft ran out of output room or broke the rules twice, or the story needs a person first (a partial set of test cases); the trigger label was removed - add it again to retry |
| `[pipeline:not-selected]` | story | Agents 1 and 2 scans | The story carries the agent's trigger label but its status or sprint is outside the selection; once per agent and reason |
| `[agent1:impact-draft]` | story | Agent 1 impact-aware | Before/after of each revision, new tests, the coverage map, `Change applied at: <UTC>` |
| `[agent2:waiting]` | story | Agent 2 | Why the story is waiting for another open PR (once per reason) |
| `[agent2:blocked] inputs: <fingerprint>` | story | Agent 2 | The final gate refused the story; the rules still broken, and a drafted method when a reserved page object lacks one (never committed). The scan skips it until the story or a test case changes - or, when its first line carries `remedy:`, until the fix it names is merged to main |
| `[agent2:review-fix] review <id>` / `comment <id>` | pull request | Agent 2 review fix | Each review comment's outcome (fix / decline / no_change) and what was pushed; the comment ids it lists are not acted on again |
| `[inventory-update] content: <hash>` | inventory-update PR body | Agent 0 drift job | The hash of the inventory it wrote: tells an untouched PR (replaced or kept) from one a person edited (never touched) |
| `[inventory-update] kept-edited: <hash>` | inventory-update PR comment | Agent 0 drift job | A finding noted on a PR a person edited, so the next night does not repeat it |

### Hidden issue properties

Data the agents read back but a person never needs to read is kept as Jira
issue properties (not shown in the issue view; the tracker's optional
`set_property` / `properties` capabilities). Append-only keys carry the time,
so two runs never overwrite each other.

| Property | On | Written by | Meaning |
|---|---|---|---|
| `llm.usage.<time>.<id>` | story | Agents 0, 1, 2, 3, 5, review fix | One run's tokens and cost (property ledger, F-31) |
| `llm.reset.<time>.<id>` | story | Agents 0, 1 | A new attempt: earlier entries are not totalled |
| `llm.hold.<time>.<id>` | story | spend budget | What the story had spent when its budget held it - what it may spend after a person removes the label |
| `llm.comment` | story | the ledger | Which comment is the current attempt's cost comment |
| `agent5.report` | story | Agent 5 | The fingerprint of the last report (commit, verdict, every test's outcome): an identical re-run posts nothing |
| `agent0.outcome.<hash>` | story | Agent 5 | Agent 0's prediction scored for one pull request, kept once |
| `flaky.*`, `flaky-name.*`, `spend.*` | pipeline health issue | Agent 5 and the triage job (flakes); every run (spend) | Flake records and the day's model spend (F-19, F-24) |

`usage_ledger.store: comments` in `config.yaml` (or a tracker without issue
properties and comment editing) keeps the story's ledger and Agent 0's outcome
as the marker comments above instead.

### Failure recovery

Because every step persists before the next begins, recovery is trivial:

- Agent 1 dies after creating 2 of 4 Test Cases → `ai-processed` was not yet
  added; the next run's duplicate guard refuses, says the last run was
  interrupted, and hands the partial set to a person instead of creating a
  second set.
- Agent 2 waits because another open PR is changing one of its files or adds
  one of its scenarios → nothing generated, labels unchanged, one
  `[agent2:waiting]` comment → the first scan after that PR merges or closes
  continues.
- Agent 2's final gate refuses the story → one `[agent2:blocked]` comment
  names the rules → the scan skips it until the story or a test case is edited,
  or until the fix on main it names (a reserved page object's method, an
  inventory page or element) is merged; a manual run retries at once.
- Agent 2 dies before opening the PR → `ai-coded` not added → next cron
  retries; a partial branch with no PR is discarded and rebuilt, and an open PR
  means the work landed, so only the label is repaired.
- Agent 0 dies mid-hand-over → the review is still Done and the labels
  unchanged, so the next scan repeats the hand-over; links, labels and trace
  comments are checked before they are added.
- The runner workflow re-runs (Agent 5 is job 2 of `agent4_runner.yml`, not a
  workflow of its own) → Agent 5 posts a second, timestamped report; it has no
  duplicate check, by design.
- Quota exhaustion mid-run → labels not consumed → automatic retry next tick.