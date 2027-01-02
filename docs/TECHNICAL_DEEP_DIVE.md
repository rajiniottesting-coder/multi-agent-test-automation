# Multi-Agent Test Automation Framework — Technical Deep Dive

**Audience:** Senior engineer / SDET / architect peer
**Goal:** Be able to explain, debug, and extend this framework at code level
**Source as of:** main at `3289394` (21 October 2026). Line numbers below are the
`def` lines at that commit; they drift as the code changes, so search by name.

---

## Table of Contents

1. [System overview](#1-system-overview)
2. [Repository layout](#2-repository-layout)
3. [The end-to-end flow](#3-the-end-to-end-flow)
4. [Agent 1 — Test Designer (deep)](#4-agent-1--test-designer-deep)
5. [Agent 2 — Coder (deep, longest section)](#5-agent-2--coder-deep-longest-section)
6. [Agent 3 — Reviewer (deep)](#6-agent-3--reviewer-deep)
7. [Agent 4 — Runner (CI workflow only)](#7-agent-4--runner-ci-workflow-only)
8. [Agent 5 — Reporter (deep)](#8-agent-5--reporter-deep)
9. [Cross-cutting modules](#9-cross-cutting-modules)
10. [The Jira label state machine — every label explained](#10-the-jira-label-state-machine--every-label-explained)
11. [`ai-update` — what it does, scenario by scenario](#11-ai-update--what-it-does-scenario-by-scenario)
12. [`ai-regenerate` — what it does, scenario by scenario](#12-ai-regenerate--what-it-does-scenario-by-scenario)
13. [Other labels in detail](#13-other-labels-in-detail)
14. [Validators — the safety net](#14-validators--the-safety-net)
15. [Reuse architecture (config-driven design)](#15-reuse-architecture-config-driven-design)
16. [Failure modes and recovery](#16-failure-modes-and-recovery)
17. [Later additions — sprint scoping & cost instrumentation](#17-later-additions--sprint-scoping--cost-instrumentation)
18. [Agent 0 — Impact Analyst (deep)](#18-agent-0--impact-analyst-deep)
19. [Change stories in Agents 1, 2 and 5](#19-change-stories-in-agents-1-2-and-5)
20. [The Protocols — Tracker, RepoHost and ModelProvider](#20-the-protocols--tracker-repohost-and-modelprovider)

---

## 1. System overview

Six agents pipelined together to turn a Jira story into a tested pull request. Agents 1–5 handle every story; Agent 0 (Impact Analyst) runs first for a change story, finding the existing tests it affects (§18). State persists in three external systems:

- **Jira** — workflow state via labels, Test Case issues linked to their story, and marker comments
- **GitHub** — code, branches, PRs, review comments
- **Test artifacts** — JUnit XML, pytest-html report

No central orchestrator. Each agent is an independent Python entry point invoked by a GitHub Actions workflow. State transitions are observable from outside the system. Any agent can be re-run after failure because all its inputs come from durable stores.

---

## 2. Repository layout

```
agents/
  agent0_impact.py
  agent1_analyst.py
  agent1_impact.py
  agent2_coder.py
  agent2/            features.py, feedback.py, context.py, scan.py - Agent 2's parts (P1-10)
  agent2_impact.py
  agent2_coverage.py
  agent2_review_fix.py
  agent3_reviewer.py
  agent5_reporter.py

core/
  acceptance_coverage.py
  allure_labels.py
  allure_meta.py
  allure_steps.py
  app_context.py
  blocked.py
  board_status.py
  context_update.py
  dry_run.py
  defects.py
  failure_diagnosis.py
  flaky_tests.py
  health_checks.py
  impact_analysis.py
  impact_graph.py
  impact_handover.py
  impact_reconcile.py
  impact_results.py
  impact_review.py
  impact_settings.py
  impact_trace.py
  in_flight.py
  inventory_planned.py
  inventory_proposals.py
  inventory_update.py
  json_block.py
  local_outputs.py
  junit_marks.py
  llm_client.py
  onboarding.py
  ops_settings.py
  pipeline_health.py
  report_data.py
  results_store.py
  schemas.py
  spend_budget.py
  sprint_summary.py
  story_trend.py
  test_case_rules.py
  test_runtime.py
  usage_ledger.py

integrations/
  github_client.py
  jira_client.py
  jira_markup.py
  repo_host.py
  tracker.py

validators/
  gherkin_analyzer.py
  import_validator.py
  method_resolution_validator.py
  orphan_cleanup.py
  page_object_contract.py

inventory_tools/
  browser.py
  introspect.py

config/
  paths.py

scripts/
  agent0_backtest.py
  apply_inventory_proposals.py
  backfill_markers.py
  build_site.py
  delete_issues.py
  revert_issue_writes.py
  check_inventory_staleness.py
  cleanup_artifacts.py
  close_merged_story.py
  collapse_junit_reruns.py
  e2e_turn.py
  finalise_junit.py
  gateway_probe.py
  generate_inventory.py
  impact_handover.py
  impact_reconcile.py
  local_report.py
  onboarding_check.py
  pipeline_health_check.py
  plan_inventory.py
  promote_draft.py
  propose_context_addition.py
  propose_inventory_update.py
  prune_allure_history.py
  pull_reports.py
  record_results.py
  smoke_test.py
  sweep_stalled_prs.py
  triage_failures.py
  verify_locators.py

prompts/
  agent0_adjudicate.md
  agent0_context_additions.md
  agent0_context_notes.md
  agent0_seeds.md
  agent0_wording.md
  agent1_analyst.md
  agent1_impact_aware.md
  agent2_coder_generate.md
  agent2_coder_plan.md
  agent2_review_triage.md
  agent3_reviewer.md
  agent5_reporter.md
pages/base_page.py                             ← BasePage: 86 public helpers injected into the prompt
features/  tests/step_defs/                      — generated and reference tests
tests/unit/                                      — ~5,500 offline framework tests
app_inventory/<app>.json                         — APP-SPECIFIC (pages, selectors, notes, components)
config/config.yaml                               — app config, agent selection rules, Agent 0, board
config/paths.py, config/config.schema.yaml        — FRAMEWORK_ROOT vs PROJECT_ROOT (QA_PROJECT_ROOT, QA_PROJECT_PATH); the config's schema
templates/client/                                — a project in its own repository: config, notes, pytest.ini
scripts/client_sync.py, scripts/release.py       — runtime files and (a repository of its own) the pipeline into a project, its secrets named from the project's adapters and `test_run.login_roles` (`secret_names`, `integrations/github_rest.name_the_secrets`); release checks, archive, smoke test
.github/actions/qa-framework, app-secrets        — a job's framework code (this repository or the pinned release); the app's login secrets by name
CHANGELOG.md, core/version.py                    — the semantic version and every release's notes
examples/todomvc/                                — the second application's project (TodoMVC demo, no login, scope label app-todomvc)
scripts/qa_project.py, .github/actions/qa-project — which project a run is for: the `project` input or the PR's one folder
scripts/qa.py, Dockerfile, templates/ci/          — one command for every agent and tool; the container image; other CI systems' examples
.github/workflows/                               — 23 workflows: agents 0–5 (Agent 4 + 5 share one, with the nightly run and the defect triage), security (dependency audit and secret scan), release (on a version tag), container image, inventory draft (crawl from CI), Agent 1's coverage map by hand, Agent 2's review fix, artifact cleanup, delete closed issues, revert issue writes, deployment signal, inventory health, pipeline health, prompt regression, raise PR defects, reports, story-done-on-merge, sweeper, setup check
```

File sizes change with almost every pull request, so they are not listed here; `wc -l` gives current figures.

---

## 3. The end-to-end flow

```
[Human creates Jira story, adds acceptance criteria, sets label 'ai-ready']
              ↓
[Cron every 30 min, weekdays 10:00–19:00 IST: Agent 1 polls Jira]
              ↓
[Agent 1 — Test Designer]
  - reads story description + ACs
  - duplicate guard: refuses if the story already owns linked Test Cases
  - LLM produces the fewest Test Cases that cover it (structured JSON via Pydantic)
  - rule check (core/test_case_rules.py), one corrective retry
  - creates each as a Jira Test Case issue, linked to the story (`owns`)
  - parent gets 'ai-processed' label, 'ai-ready' removed
              ↓
[Human reviews Test Cases in Jira, edits if needed, adds 'human-approved']
              ↓
[Same cron window: Agent 2 polls Jira]
              ↓
[Agent 2 — Coder]
  - reads all approved Test Cases
  - another open PR already adds one of these scenarios → waits (no model call)
  - Stage 1: LLM plans which files to create (CodePlan JSON)
  - another open PR changes a planned file → waits (plan call spent); next scan retries
  - Validates plan against path policy (reserved/extendable)
  - Stage 2: LLM generates each file (feature → page objects → step defs)
  - 37 static checks; the repair loop regenerates only broken files (up to 4 attempts)
  - Injects JIRA marker comments above each scenario
  - Branch: auto/<STORY-KEY>-<feature-name>
  - Commits files, opens PR, adds 'ai-coded' label
              ↓
[GitHub PR opened event]
              ↓
[Agent 3 — Reviewer]
  - fetches PR changed files
  - LLM compares each against reference baseline → ReviewReport
  - dedupes/caps at 10 issues; findings on unchanged lines only advise
  - blocks only for a named failure scenario; Agent 4's run refutes it - a green run every prediction, a red run each one whose own scenario passed
    when the PR changes a file read at test runtime (core/test_runtime.py)
  - posts review comment on PR
              ↓
[GitHub PR opened/synchronize event — same trigger]
              ↓
[Agent 4 — Runner (`qa job agent4-test`: no model calls)]
  - sets up Python 3.13 + Playwright + Chromium
  - runs `pytest tests/unit/ -n auto` on every CPU (→ reports/junit-unit.xml)
  - a PR changing only prompts/, docs/ or Markdown stops here: no browser, no Agent 5
  - otherwise waits for earlier PRs' browser runs (scripts/e2e_turn.py, 900 s cap),
    then `pytest tests/step_defs/` (→ reports/junit.xml, HTML report, Allure results)
  - uploads artifacts
              ↓
[Same workflow, second job: Agent 5 — only when the browser tests ran]
              ↓
[Agent 5 — Reporter]
  - parses JUnit XML, scopes it to the step files this PR changed
  - lists failures outside the story separately (verdict follows the PR check)
  - LLM drafts a prose summary; Python adds the facts and the cost (one line
    linking the story's cost comment, or the table with the comment ledger)
  - same commit, same results as the last report: nothing posted, no model call
  - posts to Jira parent story as comment, adds 'tests-run'
  - change story: one result line per owning story + Agent 0 prediction score
              ↓
[Human reviews PR + Jira comment + decides merge]
```

**Iteration loops (after initial PR):**

- **Test Case description edited in Jira:** human adds `ai-update` label → Agent 2's `run_update()` does surgical splice
- **Want full rewrite:** human adds `ai-regenerate` label → Agent 2's `run(is_regenerate=True)` rewrites everything on `-rev2` branch
- **Story changes existing behaviour:** human adds `impact-check` → Agent 0 (§18), an Impact Review, then Agents 1/2 revise the owners' tests (§19)

---

## 4. Agent 1 — Test Designer (deep)

**File:** `agents/agent1_analyst.py`; impact-aware mode in `agents/agent1_impact.py` (§19)
**Workflow:** `.github/workflows/agent1_analyst.yml` - its steps are `qa job agent1` (`scripts/qa_job.py`)
**Trigger:** Cron every 30 min, weekdays 10:00–19:00 IST (04:30–13:30 UTC), or manual `workflow_dispatch`

### Key functions

#### `run(story_id: str, dry_run: bool = False) -> dict`

The single-story entry point. Steps:

1. **Validate config** — `validate_required_env()` from `config/__init__.py` raises `MissingEnvVarError` naming every missing variable (`JIRA_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN`, …). Then the **duplicate guard**: if the story already owns linked Test Cases, the run refuses and says whether the last run finished or was interrupted.
2. **Fetch story** — `JiraClient().get_story(story_id)` returns a dict with `key`, `summary`, `description`, `status`, `labels` and `components` (acceptance criteria live in the description).
3. **Build prompt** — concatenates:
   - System: `prompts/agent1_analyst.md` (generic)
   - App context: `prompts/app_context/core.md` plus the module for each of the story's Jira Components - for a story with none, the Components its text names (`core.app_context.story_scope`, X11); all modules when none match
   - The existing scenarios in the same scope (`existing_scenario_titles(files=feature_files_in_scope(...))`); the repeat check uses every scenario
   - Story content
4. **Invoke LLM with structured schema** — `LLMClient().invoke_structured(system_prompt, user_prompt, output_schema=TestCaseList)`. This injects the Pydantic JSON schema into the prompt and validates the reply (provider-agnostic structured output) to force JSON conforming to `TestCaseList` (defined in `core/schemas.py`) which contains:
   ```python
   class TestCaseList(BaseModel):
       story_summary: str
       test_cases: list[TestCase]   # each: title, description, priority, test_type,
                                    # preconditions, steps, expected_outcome, test_data
       coverage: list[CriterionCoverage]   # per criterion: covered_by, how_verified
   ```
   No string parsing. If the LLM returns invalid JSON, it gets one repair attempt with the error fed back, then `ValueError`. The draft is then checked against `core/test_case_rules.py` and the coverage rule (below); a failing draft goes back once with the problems listed, and a second failure writes nothing.

   **Acceptance-criteria coverage (`core/acceptance_coverage.py`).** Before the call, `extract_criteria()` reads the criteria from the story text (`parse_acceptance_criteria()`: the list under an "Acceptance criteria" heading, numbered, bulleted, checklist or Given/When/Then, wiki markup or markdown; without one, the title and any sentence announcing a removal) and `obligation()` classifies each: `STRICT` (removed, replaced, renamed, hidden, "no longer", "no X is shown"), `LENIENT` (only X can / Y cannot) or `RULE` (at most N, required, valid format). `criteria_block()` lists them, marked, at the end of the prompt. After the call, `coverage_problems()` requires a coverage entry per criterion citing real test cases of the draft, and for an obligation a cited test with an evidence step (`evidence_steps()`): for `STRICT` an expected result stating absence or unreachability that names what was removed (`removed_object()`, or a concrete entry the test names); for `LENIENT` and `RULE` a refusal or rejection. What counts as stating absence is decided by `validators/absence_claims.py`, the module Agent 2 uses to keep that step, so the two agents agree by construction. The map is posted on the story as `[agent1:coverage]`.
5. **Create Jira Test Cases** — for each TC: `JiraClient().create_test_case(tc, parent_story_key=story_id, components=...)` — the story's Jira Components carried over when it has some (a project that rejects them still gets the test case, created without them) — which calls `_format_test_case_description()` to format it as Jira wiki markup and then `_link_to_story()` to add the ownership link (`link_types.owns` in config).
6. **Label transitions** — `jira.add_label(story_id, "ai-processed")` then `jira.remove_label(story_id, "ai-ready")`. Order matters: add first (so even if remove fails, the idempotency marker is set).

#### `--scan` mode (in `main()`)

Calls `JiraClient().find_stories_to_process(selection_config)` which JQL-queries Jira:
```
project = SCRUM AND issuetype = Story AND status in ("To Do", "In Progress")
  AND labels = "ai-ready" AND labels NOT IN ("ai-processed", "ai-skip",
  "impact-check", "impact-proposed") [AND sprint scope, when configured]
```

Then loops over results, calling `run(story_id)` for each. Capped at `max_stories_per_run: 2` (from config) so a mislabel disaster is bounded.

### Why a Pydantic schema, not free text

- Eliminates JSON parsing brittleness
- Forces consistent Test Case structure (each TC has exactly: title, description, priority, type, preconditions, ordered steps, expected outcome, optional test data)
- LLM can't "forget" the schema mid-output
- A schema violation is a hard error (LLMClient raises), not a silent bug

---

## 5. Agent 2 — Coder (deep, longest section)

**File:** `agents/agent2_coder.py` (the run: plan, generate, repair loop, gate, publish) and its parts in `agents/agent2/` - `features.py` (feature files, scenario markers, the marker index, splice and step-definition text), `feedback.py` (the repair loop's error classification, routing and convergence, the gate's exceptions), `context.py` (what the prompts are built from), `scan.py` (scan, publish and blocked-story helpers). `agent2_coder` re-exports every name, so `agents.agent2_coder.<name>` works as before (P1-10: moved with no change; a name a test patches stays where its callers read it). Change-story splice in `agents/agent2_impact.py` (§19)
**Workflow:** `.github/workflows/agent2_coder.yml` - its steps are `qa job agent2` (phases `code`, `explore`; `scripts/qa_job.py`)
**Trigger:** Cron (same schedule as Agent 1) or `workflow_dispatch`

This is where the framework's complexity lives. Three entry points based on Jira labels:

| Mode | Entry function | When |
|---|---|---|
| Normal (first-time) | `run(is_regenerate=False)` | First time a story is coded |
| Regenerate (full rewrite) | `run(is_regenerate=True)` | Story has `ai-regenerate` label |
| Update (surgical splice) | `run_update()` | Story has `ai-update` label |

`main()` dispatches to the correct entry based on labels found during `--scan`.

### 5.1 Feature-file parsing primitives

These are the foundations everything else builds on.

#### `_JIRA_MARKER_RE`

```python
_KEY = r"[A-Z][A-Z0-9_]*-\d+"
_JIRA_MARKER_RE = re.compile(
    rf"^\s*#\s*JIRA:\s*({_KEY})\s*\(hash:\s*([0-9a-f]{{8}})\s*\)"
    rf"(?:\s+owner:\s*({_KEY}))?"
    rf"(?:\s+impacted-by:\s*({_KEY}(?:\s*,\s*{_KEY})*))?\s*$",
    re.IGNORECASE,
)
```

Parses marker comments like `# JIRA: PROJ-29 (hash: a4f9c2e1)`, optionally followed by `owner: PROJ-12` and `impacted-by: PROJ-40,PROJ-41` (Agent 0 change stories). Strict 8-char hex hash and Jira key format, to prevent false matches; markers without the optional parts parse exactly as before. `format_marker()` writes them.

#### `compute_description_hash(description: str) -> str`

```python
normalized = re.sub(r"\s+", " ", description).strip()
return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:8]
```

First 8 chars of SHA-256 of the whitespace-normalised description, so extra blank lines or trailing spaces in Jira do not count as an edit. Used to detect when a Jira Test Case description has been edited. Stored in the feature file marker so we can compare without calling Jira again.

#### `class ScenarioBlock`

```python
class ScenarioBlock:
    kind: str               # 'header' | 'background' | 'scenario'
    lines: list[str]        # raw lines including newlines
    jira_key: Optional[str] # parsed from preceding marker comment
    jira_hash: Optional[str]
    marker_line_index: Optional[int]
    owner: Optional[str]    # optional marker field (change stories)
    impacted_by: tuple      # optional marker field (change stories)
    def text(self) -> str:  # rejoin lines into a string
```

The atomic unit of feature-file surgery. Each scenario block remembers its Jira identity.

#### `parse_feature_file(content: str) -> tuple[list[str], list[ScenarioBlock]]`

The most critical parser in the file. Walks the content line by line:

1. Collects header lines (everything before the first `Scenario:` or `Background:`)
2. For each new block start (`Background:` or `Scenario:`), looks at the previous lines for `# JIRA:` marker
3. Builds `ScenarioBlock` objects with `jira_key`, `jira_hash` populated if marker found

Used by `classify_test_cases`, `splice_scenario`, the step-def splice in `run_update`, and the orphan cleanup module.

#### `splice_scenario(original, jira_key, new_scenario_text, new_hash)`

Surgical replacement. Finds the block whose `jira_key` matches; replaces its text with `new_scenario_text` (which must itself contain a marker for the same key); raises if the new text claims a different key (defense against LLM scrambling identities). All OTHER blocks are preserved byte-for-byte (newlines, indentation, comments, blank lines).

#### `remove_scenario(content, jira_key)`

Removes the block AND its preceding marker comment in one pass. Returns content with the gap closed.

#### `classify_test_cases(test_cases, feature_content)`

The brain of the `ai-update` flow. For each Jira Test Case and each scenario block:

```python
return {
    "unchanged":   [...],  # marker present AND hash matches
    "modified":    [...],  # marker present AND hash differs (description edited)
    "new":         [...],  # Jira has TC, feature has no block with this key
    "orphan_keys": [...],  # feature has block with key, Jira no longer has TC
}
```

`orphan_keys` is what drives both feature-file removal AND orphan code cleanup.

### 5.2 Path policy validator

#### `validate_paths_against_policy(plan, ctx, protected_files=None)`

Two-tier file rule enforced post-Stage-1:

| Tier | Definition | Plan rule |
|---|---|---|
| **Reserved** | `app_under_test.reserved_paths` (reference files) | NEVER appear in plan |
| **Extendable** | `app_under_test.extendable_paths` plus every committed page object found under `pages/` (`auto_extend_page_objects: true`, the default) | May appear, MUST have `is_new_file=False` |
| **New** | Everything else | May appear, `is_new_file=True` for fresh files |

A change-story run also passes `protected_files` — feature and step-definition files other stories own — and the plan may not generate those (they are edited only by splicing). Raises `ValueError` with explicit guidance if the LLM hallucinates "let me rewrite login_page.py from scratch." This is the gate that protects your gold-standard reference files from being overwritten.

### 5.3 Cross-file context injection

#### `_build_sibling_page_object_context(already_generated)`

Critical for cross-file consistency. When generating a step-def file (e.g. `tests/step_defs/test_product_sorting.py`), the page object `inventory_page.py` has typically already been generated in the same run. This function:

1. Walks `already_generated` for files matching `pages/*.py`
2. `ast.parse()` each one
3. Extracts class names and method signatures (e.g., `sort_products_by(option_label: str) -> None`)
4. Returns a markdown block listing them

Injected into the Stage 2 prompt as "the following page-object classes were generated earlier in this run." Without this, the LLM hallucinates method names — `click_logout()` when the page object actually defined `click_logout_link()`.

#### `_sort_files_for_generation(files_to_create)`

Reorders the plan so page objects come BEFORE step definitions. Sequence matters because of the context injection above. New feature files come first too.

### 5.4 The two-stage LLM design

#### Stage 1 — `build_plan(test_cases, ctx, references, page_inventory)`

Inputs:
- `test_cases` — the Jira Test Cases (from `load_test_cases_for_story`)
- `ctx` — `AppContext` with app name, paths
- `references` — dict of reference file contents (loaded once)
- `page_inventory` — raw JSON string from `app_inventory/<app>.json`

Calls `LLMClient.invoke_structured(prompt, schema=CodePlan)`. Returns a `CodePlan` (defined in `schemas.py`):

```python
class CodePlan(BaseModel):
    feature_name: str          # kebab-case slug for branch
    branch_name: str           # full branch e.g. "auto/PRJ-29-product-sorting"
    pr_title: str
    pr_body: str
    files_to_create: list[FilePlan]
    notes: str

class FilePlan(BaseModel):
    file_path: str
    file_type: str             # 'feature' | 'step_definitions' | 'page_object' | 'other'
    purpose: str               # human-readable
    is_new_file: bool
    related_test_cases: list[str]  # Jira keys this file addresses
```

The plan is a contract. Path policy validation runs immediately after this.

#### Stage 2 — `generate_file_content(llm, file_plan, plan, test_cases, references, page_inventory, ctx, validator_feedback, previous_attempt, already_generated, existing_page_objects)`

Called once per file in the plan. Returns the file's content as a string. Internally:

1. Loads the right prompt template (`agent2_coder_generate.md`)
2. Fills placeholders with `str.replace` (not `.format()`, so braces in code samples are safe): `{app_name}`, `{file_path}`, `{file_type}`, `{file_purpose}`, `{feature_name}`, `{existing_file_block}`, `{validator_feedback_block}`, `{sibling_page_objects_block}`, `{authoritative_steps_block}`, `{base_page_helpers_block}`, `{starting_state_block}`, the three reference paths and contents, `{page_inventory_json}` and `{test_cases_text}` (only this file's related Test Cases)
3. For extendable files, reads the existing content from disk so the LLM can ADD methods without losing existing ones
4. Calls `LLMClient.invoke_text(system, user)` — text mode (not structured) because output is Python/Gherkin source
5. `extract_code_from_response()` strips markdown fences. Includes the v12e fix:
   ```python
   response_text = re.sub(r"`{4,}", "```", response_text)
   ```
   Pro occasionally emits 6-backtick fences; this normalizes to 3 so the code-extraction regex doesn't fail.

### 5.5 The repair loop

#### `_attempt_step_coverage_repair(generated_files, llm, plan, ...)`

After Stage 2 finishes, the repairable checks run. The name is historical: the loop covers 25 repairable checks (step coverage, imports, method resolution, selectors, duplicate steps and the other rules in `_collect_repairable_errors()`), not only step coverage. Up to `max_retries=4` attempts:

1. Collect errors via `_collect_repairable_errors(generated_files)`
2. Route each error to the generated file it names — `_route_to_generated_file()`. An error that names no file in the batch is never dropped silently (#193); `tests/unit/test_every_repairable_error_is_routed.py` checks every rule's message format routes
3. For each broken file: call `generate_file_content()` again with `validator_feedback` and `previous_attempt`; keep the new content unless `_is_degraded_regeneration()` says it is a truncated stub
4. Loop

Early stops, so a non-converging model does not burn tokens:
- **No progress** — the error set comes back verbatim
- **Not converging** — from attempt 3, the count did not fall *and* the same rule is still firing (a different rule at the same count is progress)
- Quota or truncation errors re-raise rather than being retried

The repair loop is cheap because only the broken file is regenerated, not the full plan. Whatever remains goes to the final gate (§14).

### 5.6 JIRA marker injection

#### `_ensure_jira_markers_on_feature_files(generated_files, test_cases)`

Runs after Stage 2 completes. The LLM is unreliable at consistent comment placement, so markers are inserted post-hoc.

#### `_inject_markers_into_feature(content, test_cases)`

The matching algorithm:

1. Parse the generated feature into `ScenarioBlock`s
2. For each Test Case, find its matching scenario by:
   - Token-overlap similarity (`_title_similarity`) between Jira TC summary and Gherkin scenario title
   - Falls back to positional matching if titles diverge (LLM paraphrased)
3. Insert `# JIRA: KEY (hash: 8char)` comment line on top of each matched scenario, preserving indentation
4. Idempotent: if a marker already exists for that key, skip

### 5.7 The `run()` flow — normal + regenerate mode

```python
def run(story_id, dry_run=False, is_regenerate=False) -> dict:
    # 1. INPUT — load Jira story + Test Cases
    # 1b. DEDUP — skipped in regenerate mode
    # 1c. IN FLIGHT — core/in_flight.snapshot(); a scenario another open PR
    #     already adds → _wait_for_in_flight() (status waiting_for_open_pr)
    # 2. CONTEXT — load reference files, page inventory, prompts
    # 3. STAGE 1: PLAN — build_plan() → CodePlan
    # 3b. PATH POLICY — validate_paths_against_policy()
    #     IN FLIGHT, files — a file the plan writes that another open PR
    #     changes → _wait_for_in_flight(); nothing generated, labels kept
    # 4. STAGE 2: GENERATE — loop over plan.files_to_create
    #    - _sort_files_for_generation() orders page_objects before step_defs
    #    - generate_file_content() per file with already_generated context
    # 4b. SELF-CORRECTING REPAIR — _attempt_step_coverage_repair() up to 4 retries
    # 4d. INJECT JIRA MARKERS — _ensure_jira_markers_on_feature_files()
    # 4d-bis. CHANGE-STORY SPLICE — approved scenarios spliced into the
    #         owners' feature files (change stories only, §19)
    # 4e. ORPHAN CLEANUP (regenerate mode only) — cleanup_orphans_after_removal()
    # 4c. COVERAGE (agents/agent2_coverage.py, F-13) — missing_from_batch():
    #     each new test case with no markered scenario, with the plan's
    #     `Skipped: <KEY> -- <reason>` line; skipped_gaps(): the dedup's
    #     title clash (not covered), outdated and unmarked matches (covered,
    #     need a person); unmarked_scenarios() in the story's own files
    # 4c. FINAL VALIDATION — _validate_generated_files(); then, if NONE of the
    #     new test cases has a scenario (and no change-story work), GateFailure
    #     → core.blocked comment, no PR
    # 5. ACT:
    #    - If regenerate: _resolve_unused_revision_branch() picks auto/...-rev2/rev3
    #    - create branch from main
    #    - create_or_update_file() for each generated file
    #    - open PR with body + footer + pr_section() (not automated / to check)
    #    - record(): one [agent2:incomplete] comment; ai-incomplete set, or
    #      cleared when nothing is uncovered — BEFORE ai-coded
    #    - jira.add_label('ai-coded')
    #    - if regenerate: jira.remove_label('ai-regenerate')  # one-shot
```

### 5.8 The `run_update()` flow — surgical splice

```python
def run_update(story_id, dry_run=False) -> dict:
    # 1. Find feature file via _locate_feature_file_for_story() — scans
    #    features/*.feature for any file containing any of the Jira keys
    # 1b. IN FLIGHT — another open PR changing that feature or its step
    #    definitions → _wait_for_in_flight() before any model call
    # 2. Read existing content from main via gh.get_file_content()
    # 3. classify_test_cases() → unchanged/modified/new/orphan_keys
    # 4. If everything unchanged AND no orphans: no-op, exit
    # 5. Splice the feature:
    #    - For each orphan_key: remove_scenario()
    #    - For each modified TC: _generate_single_scenario() then splice_scenario()
    #    - For each new TC: _generate_single_scenario() then append_scenario()
    # 6. Update the step_def file: _splice_step_defs_incremental()
    #    - "unchanged": existing functions already cover the feature (0 calls)
    #    - "spliced": only the new step functions are written and appended,
    #      checked against the real page objects
    #    - "regenerated": falls back to _regenerate_step_defs_whole() on any
    #      ambiguity
    # 7. Orphan cleanup: cleanup_orphans_after_removal()
    #    - Reads all step_def files via gh.list_files_in_directory()
    #    - Reads page object files from extendable_paths (incl. auto-discovered)
    #    - Comments out dead page methods with # AI-ORPHAN: banners
    # 7b. comment_out_step_defs_unused_by() — step functions this update
    #    left unused (removed or modified scenarios)
    # 7c. IN FLIGHT — a page object the orphan cleanup edits that another
    #    open PR changes → _wait_for_in_flight()
    # 8. Validate; coverage: every test case this file should hold has its
    #    markered scenario (a generated one that lost its marker is missing;
    #    an unmarked legacy match is listed, not counted as missing)
    # 8b. Branch (-updateN suffix via _find_unused_update_branch), commit,
    #    open PR (+ pr_section()); record(): ai-incomplete set or cleared
    # 9. jira.remove_label('ai-update')  # one-shot consumed
```

### 5.9 Auxiliary helpers

| Function | Purpose |
|---|---|
| `_find_unused_update_branch()` | Walks `auto/<story>-<feat>-update1`, `-update2`, etc. until finding one that doesn't exist on GitHub |
| `_resolve_unused_revision_branch()` | Same logic but for `-rev2`, `-rev3` (regenerate mode). Preserves the original PR as historical record. |
| `_locate_feature_file_for_story()` | For update mode: scans `features/` for a file whose markers reference the Jira keys. Returns the file path. |
| `_generate_single_scenario()` | Smaller-scoped LLM call for `run_update`'s modified/new scenarios. Returns ONE scenario block's text with marker. |
| `_splice_step_defs_incremental()` | `run_update`'s step-def update: appends only the new step functions, keeping passing ones byte-for-byte; returns `(content, mode)` |
| `_regenerate_step_defs_whole()` | Fallback when the splice is ambiguous: the whole step-def file is regenerated from the spliced feature. |
| `_print_dry_run_preview()` | Prints planned actions without committing. Used by `--dry-run` flag. |

### 5.10 Review fix — `agents/agent2_review_fix.py`

Triggered by `.github/workflows/agent2_review_fix.yml` on a submitted review in
state `changes_requested` on an `auto/*` pull request, or a conversation comment
starting with `review_fix.command` (`/fix`), from an author whose association is
OWNER, MEMBER or COLLABORATOR and who is not a bot. The workflow checks out
`main` (a pull request cannot change its fixer), passes the event's text in
`REVIEW_FIX_TEXT` and pushes as the agents' identity (the GitHub App's token,
else `GH_PAT` - see 9.6). One fix runs at a time per pull
request, through a JOB-level concurrency group: each of Agent 2's own thread
replies arrives as a "review submitted" event, and at workflow level those
skipped runs would cancel a person's `/fix` waiting in the group. ADR-017.

`run(pr_number, review_id, comment_id, text, dry_run)`:

1. **Guards** — `review_fix.enabled`; `get_pr_metadata()`: open, head on
   `branch_prefix`, a story key in the branch (`config.extract_jira_key`);
   `handled()`: no `[agent2:review-fix] <review|comment> <id> comments:` summary yet.
2. **Items** — `collect_items()`: a review's inline comments
   (`RepoHost.get_review_comments(pr, review_id)`, bot authors dropped) then its
   text; a `/fix` comment every inline comment whose id no earlier summary lists
   (`handled_comment_ids()`), then its own text if any - so `/fix please address
   these` does not hide the comments it refers to.
3. **Files** — `classify_files(get_pr_changed_files(), reserved, owned)`:
   editable = code files the PR added, page objects it adds or extends, and
   `owned` - from `owned_by_story()`: each modified feature file whose every
   marker (`feature_owned_by()`) is one of the story's test cases and names no
   other owner, plus its step file `tests/step_defs/test_<stem>.py` (an
   `ai-regenerate` / `ai-update` PR modifies the story's existing files);
   protected = reserved paths, `pages/base_page.py` and the conftests, and any
   other modified feature / step-definition file (another story's, spliced by a
   change story). An unreadable file is not owned.
4. **Decide** — `decide()`: one `invoke_structured(ReviewFixPlan)` with the story,
   its test cases, both file lists and the numbered comments
   (`prompts/agent2_review_triage.md`); `enforce()` drops non-editable files,
   declines a fix anchored to a protected file or naming none, and declines any
   comment without a decision.
5. **Change** — per file, `generate_file_content(..., previous_attempt=<current>,
   review_feedback=[comments])`: review mode shows the current file whole (the
   repair path hides a previous attempt that does not parse as Python, which
   would rewrite a feature file from scratch). `degraded()` and, for a feature,
   `scenario_identity()` (marker key, hash, title per scenario) must hold, or the
   comment is declined. More than `max_files` files: nothing is attempted.
6. **Gate** — `_attempt_step_coverage_repair()` then `_validate_generated_files()`
   over every code file of the PR; a repair that changes a protected file is
   refused. Any failure: nothing is pushed; a `GateFailure`'s `errors` (up to 10) are listed
   in the summary.
7. **Push and answer** — `create_or_update_file()` per changed file on the head
   branch; `reply_to_review_comment()` per inline comment; `post_pr_comment()`
   with `summary_comment()`; `post_usage_to_story(..., "Agent 2 (Coder, review
   fix)")`. `--dry-run` wraps the host and tracker in `core.dry_run` and prints
   the writes.

### 5.11 Tests for Agent 2

| Test file | Tests | Covers |
|---|---|---|
| `tests/unit/test_incremental_update.py` | 38 | All ScenarioBlock parsing, splice/append/remove, classify_test_cases, marker injection, v12e backtick normalization |
| `tests/unit/test_repair_loop.py` | 37 | The repair loop logic with mocked validators |
| `tests/unit/test_orphan_cleanup.py` | 20 | Orphan detection across banking + CMS domains |
| `tests/unit/test_validators.py` | 122 | All validators (filename consistency, feature structure, step completeness, imports, method resolution) |

217 tests in these four files. `tests/unit/test_no_silent_drop.py` covers the coverage rule (F-13) end to end in the sandbox: a partial run, a run that automates nothing, a title clash, a dry run, and `ai-update` filling the gap. The whole unit suite (~5,500 tests, a minute or two on all CPUs, fully offline) covers much more — splice grounding (`test_splice_grounding.py`), the validator gate, Agent 0 and the Protocols among them.

---

## 6. Agent 3 — Reviewer (deep)

**File:** `agents/agent3_reviewer.py`
**Workflow:** `.github/workflows/agent3-reviewer.yml` - its steps are `qa job agent3` (`scripts/qa_job.py`)
**Trigger:** GitHub `pull_request` event (opened, synchronize, reopened) — NOT Jira-driven. The workflow checks out the BASE branch, so the reviewer code, prompt and references are always those on `main`.

### Key functions

#### `run(pr_number: int, dry_run: bool = False) -> dict`

1. **Fetch PR metadata** via `gh.get_pr_metadata(pr_number)`: returns dict with `number`, `title`, `body`, `state`, `head_branch`, `base_branch`, `author`, `url`
2. **Fetch changed files** via `gh.get_pr_changed_files(pr_number)`: list of dicts with `filename`, `status` (added/modified/removed/renamed), `additions`, `deletions`, `patch` (unified diff) and `content` (full file, fetched for every file not removed)
3. **No type filter** — every changed file goes to the model: test code (features, steps, page objects, Python) with its full content; a file no test reads while it runs (`prompts/`, `docs/`, Markdown - `core.test_runtime.NOT_READ_AT_RUNTIME`) as its diff only. The section has a budget (`_CHANGED_FILES_BUDGET_CHARS`, 300,000 characters): over it, the largest full contents fall back to their diffs, largest first, and each block says so. Found on PR #225, whose full guides made a ~241k-token prompt the model refused.
4. **Build prompt** — concatenates:
   - System: `prompts/agent3_reviewer.md`
   - PR metadata
   - Reference files block (from `ctx.load_reference_files()`)
   - `format_changed_files_for_prompt(files, budget_chars)` — renders each file's name, status and full content or diff (rule and budget above) as a markdown section, and logs how many files were shown in full, as their diff only, and over the cap (named)
5. **Invoke LLM with structured schema**:
   ```python
   report = llm.invoke_structured(prompt, schema=ReviewReport)
   ```
   `ReviewReport` (`core/schemas.py`) contains:
   ```python
   class ReviewReport(BaseModel):
       pr_number: int
       overall_verdict: Literal["approve", "request_changes", "comment"]
       summary: str
       issues: list[ReviewIssue]   # severity, file_path, line_number, issue_type, description,
                                   # suggested_fix, failure_scenario, test_outcome
       style_compliance: bool
       type_hints_present: bool
       no_hardcoded_waits: bool
       pom_compliant: bool
       coverage_complete: bool
   ```
6. **Post-process** via `postprocess_review()`: `dedupe_and_cap_issues(report, max_issues=MAX_ISSUES)` (`MAX_ISSUES = 10`) normalizes and deduplicates descriptions and caps the list; unsubstantiated findings are withdrawn; findings on lines this PR did not change are lowered to advice; the verdict is derived from what remains. A blocking finding needs a named failure scenario. When the only blocker is a predicted test failure, the review waits (`RUNNER_WAIT_SECONDS` = `E2E_TURN_CAP_SECONDS` 900, equal to Agent 4's `MAX_WAIT_SECONDS`, + `E2E_RUN_SECONDS` 480; the job's 30-minute timeout fits it) for Agent 4's result on the same commit, and a green run lowers the block. A red run lowers each prediction whose own scenario passed: `runner_evidence_for_head()` returns a `RunnerEvidence` (the conclusion plus, for a red run, `parse_junit_scenarios()` of the `junit.xml` in the run's `pytest-report-<run id>` artifact, fetched with `RepoHost.get_run_artifact_file()`); `apply_runner_evidence()` maps the finding's `scenario` (or a scenario quoted in its failure scenario, `_predicted_scenario()`) to the generated test with `scenario_key()` and lowers it only when every run of that scenario passed. No scenario, no match or no report: the whole run decides, as before. Only when the PR changes a file read at test runtime (`runs_app_tests()` in `core/test_runtime.py`); on any other PR no runner result is offered. The prompt's "BasePage Helpers Called" section (`base_page_helpers_called()`) gives the signature and docstring of each `pages/base_page.py` helper the PR's added page-object lines call.
7. **Format as markdown** via `format_review_as_markdown(report)`. Issues grouped by severity (blocking/major/minor/info), each with file:line link.
8. **Post comment** via `gh.post_pr_comment(pr_number, markdown)`. Each run posts a new conversation comment; a new push re-runs the review, so the latest comment is the current one.

### Why structured output

A free-form text review is a wall of unstructured prose that can't be deduplicated, capped, or filtered. The `ReviewReport` schema gives:
- Programmatic dedup
- Severity sorting
- Per-issue file:line attribution
- Consistent rendering across runs

### `resolve_pr_number(cli_arg_pr)`

Looks for the PR number in this priority order:
1. CLI `--pr` arg
2. The CI run's pull request (`core.ci_env.pull_request_number()`: GitHub's event payload, GitLab's merge request, ...)
3. Latest open PR on the branch (fallback for local dev)

---

## 7. Agent 4 — Runner

**Steps:** `qa job agent4-test` in `scripts/qa_job.py` (`AGENT4_TEST`), run by `core/job_runner.py`; each step's command is `scripts/agent4_steps.py` or a script it names
**Pipeline file:** `.github/workflows/agent4_runner.yml` - GitHub's own parts only: the triggers, checkout, Python set-up and dependencies, the browser cache, the logins, the artifact upload
**Trigger:** GitHub `pull_request` event (same as Agent 3); a push to `main` touching framework paths; manual dispatch; nightly on `main` (`40 21 * * *`, 03:10 IST - F-21)

No model calls and no agent module: the "intelligence" is the test code Agent 2 wrote; Agent 4 is the proof step. Its steps, their order and their conditions are the framework's, the same on every CI system; the workflow starts the job's phases one after another with GitHub's own steps between them (`--phase <name>`; the runner keeps each phase's outcomes and outputs for the next, `QA_JOB_STATUS` carries an earlier failure, a step "allowed to fail" never fails the job).

### Phases and steps

1. **Checkout** (GitHub's) with `ref: ${{ github.sha }}` - on a pull request the merge commit of `refs/pull/<n>/merge` the event was raised for, the merge result GitHub also takes the workflow file from (the `report` job checks out the same); the branch alone ran main's workflow with the branch's older scripts. By SHA, not `github.ref`: merging deletes the merge ref, and a report job still running then failed to check out (#255)
2. **`detect`** (before the dependencies, with the system's `python3`): *Detect runtime-affecting changes* on a push (`changes.inventory`), *Detect whether this pull request can change a test result* on a pull request (`pr_changes.e2e`). Both are allowed to fail and only an explicit `false` skips the browser (fail-open).
3. Python 3.13 and `pip install --require-hashes -r requirements.lock` (GitHub's; skipped in image mode)
4. **`prepare`**: the client project's file check, *Read how the tests run* (`core/test_run.py`: workers, browsers, test data, the `QA_ENV` profile - an unknown profile stops the run), *Refuse unsafe test code before the browser run* (S1, pull requests) and *Choose the tests for this pull request* (X1). The phase exports `browser_due`, `e2e`, `push_e2e`, `upload` for the workflow's own steps.
5. **`selftest`** - the pull request's own code, before the job holds any login, in a step handed no token: *Install Playwright browsers* (`bash scripts/install_browser.sh <browsers>`: the browser and its OS packages, each try cut off after 180 s (`INSTALL_TIMEOUT`); after two failed tries the browser alone, and the step passes only if it starts), then the framework's unit gate on its own repository: `pytest tests/unit/ -n auto -o faulthandler_timeout=240 --durations=15 --junit-xml=reports/junit-unit.xml -v` (one worker per CPU, stopped with every worker at 15 minutes). The runner refuses a step that runs the pull request's code while its process holds a credential the step's roles do not name, the tracker's settings, or any variable named like a credential (`Step.untrusted`, `untrusted_exposure()`; KNOWN_LIMITATIONS L74), and such a step hands nothing on to later steps. The phase exports `logins` (code checked and browser installed).
6. **The logins** (GitHub's `app-secrets` action, only when `logins` is `true`), then **`wait`** with the run's token: *Wait for earlier pull requests' browser runs* (pull request, the nightly run, a full run started by hand): `scripts/e2e_turn.py` lists unfinished `pull_request`, `schedule` and `workflow_dispatch` runs (`TURN_EVENTS`) of OTHER branches with a lower run id; it polls every 30 s, up to `MAX_WAIT_SECONDS` (900), then proceeds; it never waits if the runs cannot be read. A shared concurrency group is not used because GitHub cancels a pending run when a newer one queues, and the sweeper reads a cancelled run as a stalled PR. A full run - nightly or started by hand - has its own concurrency group (`full-<ref>`) so a push to `main` cannot cancel it. The job's timeout is 40 minutes.
7. **`run`** - the logins only, no token:
   - *Run app tests (generated E2E)*: `pytest tests/step_defs/ -v --html=reports/pytest-report.html --self-contained-html --junit-xml=reports/junit.xml` plus `--reruns 2 --reruns-delay 20 --only-rerun "HTTP (5[0-9][0-9]|429)\b"`: only a failure whose exception message names a temporary HTTP error is re-run. `BasePage.navigate()`'s message names the status itself; for any other failure, `pytest_runtest_call` in `tests/conftest.py` restates the exception as `ApplicationUnavailableError` naming every 5xx/429 the test's own action requests met and never recovered from (`unrecovered_server_errors()`, `with_server_errors()` in `pages/base_page.py`). The diagnosis in `core/failure_diagnosis.py` is written to the report sections, which the re-run rule never reads. `BasePage.navigate()` retries a 5xx/429 page load itself first. The step records pytest's exit code as its output `exit_code` and never fails the job itself, so the retry can run. It runs even after a failed unit gate, so a pull request still gets its E2E signal; on a framework-only push to `main` the job stops before it. On a pull request whose every changed file is one no test reads - `prompts/`, `docs/`, Markdown (`core/test_runtime.py`, fail-open) - the browser and the report job are skipped and Agent 3 takes no runner result as evidence.
   - *Keep only the final attempt of re-run tests in the report*: `scripts.collapse_junit_reruns` keeps the last `<testcase>` per (classname, name), records earlier attempts as a `reruns` property and recomputes the suite counts; pytest-rerunfailures 16 writes only the final attempt, so `core/rerun_record.py` (registered by `tests/conftest.py`) puts the property on it at the source.
   - *Check the application is up* (only when pytest exited 1, allowed to fail): `scripts.app_probe --report reports/app_probe.json` opens the pages in `app_under_test.health_check` and waits for their elements; not up, it checks again every `app_health.interval_seconds` for up to `app_health.wait_minutes`, and gives the output `available=true|false|unknown` with the finding (URL, title, start of the text shown).
   - *Retry failed tests once* (F-19; only when pytest exited 1, the check did not find the application down, and at most `MAX_RETRIED_TESTS` = 100 failed): `pytest tests/step_defs/ --last-failed --last-failed-no-failures none --junit-xml=reports/junit-retry.xml`, with the same logins.
   - *Mark what the run learned about each test*: `scripts.finalise_junit reports/junit.xml --retry reports/junit-retry.xml --app-probe reports/app_probe.json` - when the check found the application not up, `mark_app_down()` marks every failure `outage`; `merge_retry()` replaces each failed test case with its retry - a pass becomes `flaky` (or `outage_recovered`), a second failure `retried` with the newest evidence, `first_failure` keeping the first line - then `mark_outages()` writes `outage` on every failure `core.failure_diagnosis.is_outage()` reads as the application being unavailable (F-7). `core/junit_marks.py` is the one reader every consumer uses.
8. The Allure history cache (GitHub's), then **`report`**: on `main`, the history from the results store when the cache has none, and the Allure report (`qa agent4-step allure`, always).
9. **Upload artifacts** (GitHub's): `reports/` - the HTML report, the junit XML files, the one-file Allure report, `reports/selection.json`, the failure evidence - without the Allure working folders (`allure-report/`, `allure-results/`).
10. **`summary`** (always): `scripts.run_summary` writes the results table to the job summary through `core.ci_env.add_summary` - outages in their own row and under *Application unavailable (not test failures)*, flaky tests under *Passed only on the retry*.
11. The tracker's settings (GitHub's `tracker-settings` action - after every step that runs the pull request's code), then **`verdict`**: *Decide the E2E result* - `finalise_junit --verdict --exit-code <e2e exit code>` exits 1 when anything still fails after the retry (outages included), when pytest ended with 2-5, or when there is no readable report or no test.
12. **Job 2: Agent 5** - the `report` job (`qa job agent5`), with `needs: test`.
13. **Job 3: triage** (F-22, `qa job agent4-triage`, phases `plan` and `triage`) - after a run on `main` only (schedule, a manual run on `main`, a push that ran the E2E: the test job's output `push_e2e` not `false`), one at a time (`defect-triage`): downloads the artifact (a missing one is reported, not a crash), heals changed selectors when the plan finds some, and runs `scripts.triage_failures`: `core/defects.py` raises or updates one open defect per test (matched by test and cause, else by test), flags a defect whose test passes again, opens health alerts for an outage, a flood (`max_new_per_run`) or a missing report, and records flakes.

### Why combined Agent 4 + Agent 5 in one workflow

Performance: Agent 5 needs Agent 4's JUnit XML. Combining them avoids artifact upload + re-download between separate workflow runs. The two appear as separate "checks" on the PR.

---

## 8. Agent 5 — Reporter (deep)

**File:** `agents/agent5_reporter.py`
**Workflow:** Same as Agent 4 (second job, `qa job agent5`)
**Trigger:** `needs: test` in `agent4_runner.yml` (job `report`), on a pull request whose browser tests ran

### Key functions

#### `parse_junit_xml(junit_path: Path) -> RunReport`

Parses pytest's JUnit XML output. Returns a `RunReport` (`core/schemas.py`):

```python
class RunReport(BaseModel):
    total: int
    passed: int
    failed: int
    errors: int
    skipped: int
    duration_seconds: float
    results: list[TestResult]  # name, classname, status, duration_seconds, failure_message
    pr_number: Optional[int]
    pr_url: Optional[str]
    workflow_run_url: Optional[str]
    html_report_url: Optional[str]
    commit_sha: Optional[str]
```

Handles classic xunit format AND pytest's extension (skipped, errors as separate elements).

#### `gather_ci_context(report, cli_pr)`

Fills in `pr_number`, `pr_url`, `workflow_run_url`, `html_report_url` and `commit_sha` from the CI run (`core.ci_env`: its link, commit and pull request - or `PR_NUMBER`; the pull request's link from the host adapter's `pr_url`), keeping any value the report already has.

#### `resolve_story_key(cli_arg, pr_branch)`

Priority: the `--story` CLI arg, then `STORY_KEY` (or its former name `JIRA_STORY_KEY`), then the first story key in the PR branch name (`config.extract_jira_key`, any prefix). A key that turns out to be a Test Case is escalated to its parent Story. Raises if nothing resolves.

#### `run(story_key, reports_dir, dry_run, cli_pr)`

1. Parse JUnit XML
2. Gather CI context
3. Load `prompts/agent5_reporter.md`
4. Scope the report to the step-def modules this PR added or changed; failures outside that scope are kept and listed separately, and the verdict is `failed` unless everything on the branch passed, so the comment agrees with the PR check.
4b. Outages (`TestResult.outage`, Agent 4's mark) are taken out of what the model sees (`_without_outages`), never counted as outside failures, and listed by `_outage_section()` under a *Not judged* warning; `_overall_verdict()` returns `unavailable` when nothing else failed. Flaky tests (`TestResult.flaky`, `first_failure`) are listed by `_flaky_section()` and recorded by `record_flakes()` on the pipeline health issue - every flake of the run, not only the story's.
5. Invoke LLM with structured schema `StoryCommentDraft` (`core/schemas.py`; `JiraCommentDraft` is its former name) — `title` and `body_markdown` — for the prose about the story's own tests only. `spend_budget.begin_story()` first; when no story test could be judged (all outages), or `BudgetExceeded` stops the call, `fallback_draft()` / a fixed draft writes the prose instead.
4c. F-31 (D4), before the model call: `report_fingerprint()` hashes the story, the PR, the commit, the verdict and every test's outcome; equal to the hidden property `agent5.report` → nothing posted, no model call, status `unchanged_not_reposted` (flakes still recorded when the run URL differs). Property ledger only; without a commit the run is always reported.
6. Compose final comment via `build_final_comment(prose_body, report, outside, unscoped_total, outages)`. Appends the outside failures, the outages, the flakes and the run details, then the cost: with the property ledger (`usage_ledger.mode()`) one `cost_line()` - the total so far and a link to the story's cost comment; with the comment ledger the end-to-end table with its story-budget line (`format_e2e_section(agg, budget, allowance)`). With the property ledger Agent 0's outcome is measured now (`record_prediction_outcome(..., save=False)`) and appended as `outcome_line()`.
7. Post to Jira parent story via `jira.add_comment(story_key, comment)` and add `tests-run`; record its own usage (which brings the cost comment up to date) and keep the fingerprint.
8. Change story: `core.impact_results.post_owner_results()` puts one result line on each story owning a revised test; Agent 0's outcome is kept once per PR - `save_outcome()` after the report (property `agent0.outcome.<hash>`), or `record_prediction_outcome()` posting the `[agent0:outcome]` comment with the comment ledger (shadow mode too).

### Idempotency design

There is none, by design (see the module docstring): a re-run of the workflow posts a second report. Each report is tied to its run and commit, so a duplicate is visible and harmless, and a skipped report on a real re-run would be worse. `add_label` itself is idempotent.

---

## 9. Cross-cutting modules

### 9.1 `core/app_context.py` — the reuse enabler

#### `class AppContext`

Frozen dataclass holding the `app_under_test` block from config.yaml:

```python
@dataclass(frozen=True)
class AppContext:
    name: str
    base_url: str
    inventory_file: str
    reference_feature: str
    reference_step_def: str
    reference_page_object: str
    reserved_paths: tuple[str, ...]
    extendable_paths: tuple[str, ...]
```

#### Key methods

- `load(cls, config_path=None)` — class method that reads config.yaml, validates required fields, returns an AppContext
- `reference_file_paths` — returns `{'feature': Path, 'step_def': Path, 'page_object': Path}`
- `inventory_path` — Path object for the inventory JSON
- `reserved_paths_normalized()` — `set[str]` of paths with forward slashes for portable comparison
- `extendable_paths_normalized()` — same for extendable paths
- `load_reference_files()` — reads all three reference files, returns `{'feature': str, 'step_def': str, 'page_object': str}`
- `load_page_inventory_json()` — reads inventory JSON file, returns raw string for prompt injection

`extendable_paths` holds the configured list plus every committed page object discovered under `pages/` (unless `auto_extend_page_objects: false`), minus reserved files. This is the single point where app config is loaded. Every agent calls `AppContext.load()` once.

### 9.2 `validators/gherkin_analyzer.py` — feature/step matching engine (renamed from test_inventory.py)

The hardest computation in the codebase. Used by:
- Agent 2's repair loop and final validation
- `filter_duplicate_test_cases` (title-overlap helper). Agent 2's own dedup is marker first, title second: `classify_against_index()` in `agents/agent2_coder.py`
- Orphan cleanup's step matching

#### `_extract_feature_steps(feature_content) -> list[tuple[str, str]]`

Walks a Gherkin file and returns `[(keyword, phrase), ...]` for every step. Handles:

- `And`/`But` keyword inheritance — resolves to the previous concrete keyword (Given/When/Then) since pytest-bdd dispatches that way
- Background steps included (they need step defs too)
- Scenario Outline `Examples:` tables stripped (they're data, not steps)
- Comments and blank lines skipped

#### `_extract_decorator_phrases(step_def_content) -> list[tuple[str, str, str]]`

Walks a Python step-def file and returns `[(kind, phrase, parser_type), ...]`:

- `kind` ∈ `'given'`, `'when'`, `'then'`
- `parser_type` ∈ `'string'` (bare string decorator), `'parse'` (parsers.parse), `'cfparse'` (parsers.cfparse), `'re'` (parsers.re)

Reads the file with `ast` (`_decorators_from_ast()`, #253): every function decorator that calls `given`/`when`/`then` (bare or module-qualified), its phrase from the first argument or `name=` - a string constant (`'string'`) or a `parse`/`cfparse`/`re` call on one - in source order. The parser joins a phrase wrapped over several string literals, resolves escapes and drops commented-out decorators, exactly as pytest-bdd will see them; decorators with keyword arguments (`target_fixture=`) are included. A phrase only known at runtime (a variable) is skipped. Only a file that does not parse falls back to the regexes `_DECORATOR_PARSER_PATTERN` / `_DECORATOR_STRING_PATTERN`, which read one-literal phrases only - they read a wrapped phrase up to its first closing quote, and PRJ-284 was blocked on three false errors that way.

#### `_phrase_matches(feature_phrase, decorator_phrase, parser_type) -> bool`

THE matching function. Uses pytest-bdd's actual runtime backends:

- `'string'`: exact equality after `.strip()`
- `'parse'` / `'cfparse'`: the `parse` library (`from parse import parse`)
- `'re'`: Python `re.fullmatch`

This closes the gap that caused PR #9: an earlier validator was permissive about empty quoted values, but the `parse` library refuses to match them at runtime. By using the SAME backend pytest-bdd uses, the validator's verdict matches runtime behavior exactly.

#### `validate_step_definitions_complete(generated_files, project_root=None)`

The cross-file step coverage validator. For every step in every generated feature file:
1. Is there a matching `@given/@when/@then` decorator in the paired step def file?
2. If not, it accepts a match only in a `conftest.py` that applies to the module (`tests/step_defs/conftest.py`, `tests/conftest.py`; the batch's copy wins over disk). Sibling step-def modules — committed or in the same batch — never count, because pytest-bdd step definitions are module-scoped: exactly what runtime resolves
3. If still not, return an error string with diagnostic info (which file, which step, what decorator was almost-matching)

Returns `list[str]` of errors. Empty list = all good.

#### `validate_filename_consistency(generated_files)`

Catches the PR #7 regression: `features/sort-products.feature` paired with `tests/step_defs/test_sort_products.py` — kebab-case feature filename vs snake_case step-def filename. The feature_path() call in step_defs assumes the snake_case form.

Includes `_try_autocorrect_feature_name()` which can fix simple mismatches automatically in-flight.

#### `validate_feature_file_structure(generated_files)`

Catches orphan Given/When/Then lines outside any Scenario block. pytest-bdd would fail at collection time with a cryptic error; this validator catches it pre-commit with a clear message.

### 9.3 `validators/orphan_cleanup.py` — dead code detection

Implements the cleanup described in §5.8/§5.7. Detailed earlier; key functions:

| Function | Purpose |
|---|---|
| `extract_steps_in_removed_scenarios()` | Returns `[(kw, phrase), ...]` for steps inside deleted Jira Test Cases' scenario blocks. Uses lazy import of `parse_feature_file` to avoid circular dep. |
| `find_orphan_step_defs()` | AST walks each step def file. For each function with a step decorator: matches a removed step? matches a surviving step? → returns OrphanStepDef list |
| `find_orphan_page_methods()` | Two-pass AST walk. Pass 1: collect method names called from orphan step defs. Pass 2: collect method names called from surviving step defs. Orphans = pass1 \ pass2. Excludes private methods (`_*`), excludes reserved files (`pages/base_page.py`). |
| `comment_out_orphan_page_methods()` | Walks file lines, prefixes orphan func lines with `# `, prepends `# AI-ORPHAN:` banner with the removed Jira keys |
| `comment_out_orphan_step_defs()` | Same banner approach for step functions no surviving scenario uses |
| `cleanup_orphans_after_removal()` | Top-level orchestrator. Called from `run_update()`, `run()` regenerate mode and the change-story owner splice (`agents/agent2_impact.py`); a file the cleanup changed is committed even when no step was added. Both wrapped in try/except so cleanup failure doesn't block the PR. |
| `comment_out_step_defs_unused_by()` | Comments out step functions that a given feature no longer uses, matching with the same parser backends as runtime |

Tests: 20 unit tests in `tests/unit/test_orphan_cleanup.py` using banking AND CMS fixtures (no content from any real application) to prove app-agnosticism.

### 9.4 `core/llm_client.py`

#### `class LLMClient`

Asks the configured model provider for its chat model (`integrations/model_provider.py`, config.yaml `model_provider`): the built-in `openai_compatible` provider (`integrations/openai_compatible.py`) wraps any OpenAI-compatible API via `langchain-openai` and reads `OPENAI_API_KEY` and `OPENAI_API_BASE`; a project's own provider (`model_provider.adapter_module`) declares its own variables. Whether an error is an outage (the fallback model then answers) is the provider's rule. The model: `LLM_MODEL`, else `model_provider.default_model`; `LLM_MODEL_LIGHT` (optional) is a cheaper model the workflows give Agents 1 and 5, and for single light calls: the exploration's link choice (PW1) and a selector heal (PW2), each proposed in a pull request a person reviews; the draft of a method a reserved page object lacks (E289, comment text, never committed); and the health check's probe. `LLMClient(model=...)` names a model for one client - how Agent 2's run step, whose `LLM_MODEL` is the main model, makes its one light call (`model=os.getenv("LLM_MODEL_LIGHT") or None`, else `LLM_MODEL`).

#### Key methods

- `invoke_structured(system, user, output_schema)` — returns an instance of `output_schema` (a Pydantic class). Provider-agnostic: the model's JSON schema is appended to the prompt and the raw reply is parsed with Pydantic — no tool-calling or `response_format` needed. One repair retry with the validation error fed back (`structured-repair:<Schema>`), then `ValueError`.
- `invoke_text(system, user, cache_prefix=False)` — plain text generation for code. With `cache_prefix`, the static system text is sent as a cacheable prefix; `_record_usage()` logs cache writes and reads.
- `_call_with_quota_check()` — wraps SDK calls. A client built with `input_cap_setting` (Agents 1 and 2, X10) first measures the prompt (`estimate_prompt_tokens()`, characters / 4 - Agent 3's estimate) against `max_input_tokens`, read from that config.yaml key (`DEFAULT_MAX_INPUT_TOKENS`, 100,000, when the key is missing): over it, `PromptTooLargeError` (`setting`, `estimated`, `cap`) before anything is sent or spent; nothing is cut out of a prompt. Agent 1's `stops_retrying()` hands such a story back; Agent 2's repair loop re-raises it like an `OutputTruncatedError`. `tests/unit/test_agent1_output_room_and_hand_back.py` fails when an `LLMClient(` in Agent 1's or Agent 2's modules has no cap. Then asks `core.spend_budget.check_before_call()` (F-24: over a budget, `BudgetExceeded` before the call, nothing spent). Before Agent 1 or Agent 2 starts a story, `usage_ledger.story_usage` asks `spend_budget.preflight()` (stage from the run's ledger name, `STAGES` / `AFTER`): `assess()` sums `estimate()` of the step and the later ones (75th percentile of `runcost.*` records on the health issue, written by `post_usage_to_story` through `record_stage_cost()`, else `budget.estimates_usd`) and compares it with the story's allowance and the day's limit; `BudgetPreflight` (`level` story or day, `waits` for day) is handled by `stop_for_preflight()` and by the scans (a waiting story is deferred, not red). Detects quota-exceeded errors via `_is_quota_error()` and raises `QuotaExhaustedError` with a clear message.
- `_tracker` (reset per story) feeds `_lifetime` (never reset): `lifetime_cost_usd()` is the whole process's cost, which the day budget needs.

#### `_code_gen_max_output_tokens(model_name)`

Returns the output-token cap for code generation: `LLM_CODE_GEN_MAX_TOKENS` if set, else 16,384. A reply that hits the cap raises `OutputTruncatedError` rather than committing half a file.

### 9.5 `integrations/jira_client.py` — the Jira adapter of the `Tracker` Protocol

Wraps the `jira` Python SDK. Methods:

| Method | Purpose |
|---|---|
| `get_story(issue_key)` | Returns dict with key, summary, description, status, labels, components |
| `find_stories_to_process(selection_config)` | Builds JQL from config dict, returns matching stories |
| `create_test_case(test_case, parent_story_key, components=None)` | Creates a `Test Case` issue. Uses `_format_test_case_description` to render Jira wiki markup |
| `_link_to_story(test_case_key, story_key)` | Adds the ownership link (`link_types.owns` in config); a failed link is re-raised, because Agent 2 finds test cases by link |
| `add_label(issue_key, label)` | Idempotent — checks existing labels before adding |
| `remove_label(issue_key, label)` | Idempotent — skips if label not present |
| `add_comment(issue_key, body)` | Plain markdown comment |
| `get_parent_story_key(issue_key)` | For Test Case → parent Story lookup |

Optional capabilities (not in the Protocol, looked up with
`integrations.tracker.capability()`; an adapter without one turns its feature
off with one log line):

| Method | Purpose |
|---|---|
| `create_issue(issue_type, summary, description, labels)` | The pipeline health issue, defects |
| `set_property` / `get_property` / `property_keys` / `delete_property` | Hidden JSON on an issue (Jira issue properties: key ≤ 255 bytes, value ≤ 32 KB, unlimited per issue, edit permission). Append-only records: flakes, the day's spend; a story's model-cost ledger, Agent 5's report fingerprint, Agent 0's outcome (F-31) |
| `properties(issue_key, prefix)` | Every property under a prefix with its value, in one request (Jira: `GET issue?properties=*all`). Without it the ledger reads `property_keys` + `get_property` |
| `update_comment(issue_key, ref, body)` | Edit a comment in place (`ref` = what `add_comment` returned): the story's one cost comment. Jira: without notifying where the account may (a project administrator), else with the notification; `LookupError` when the comment is gone. Without it the story keeps the comment ledger |
| `check_access()` | The health check: whose credentials (`myself`) |
| `render_markdown(markdown)` | Comment markup (Agent 5, alerts, defects) |

### 9.6 `integrations/github_client.py` — the GitHub adapter of the `RepoHost` Protocol

**Whose token (F-30, ADR-025).** `GitHubClient` reads `GITHUB_TOKEN`; in CI
every job that writes as the agents (Agent 0's four jobs, Agent 2 and its
review fix, Story Done on merge, the health check, the sweeper) sets it from
the step `.github/actions/agent-identity`: with `GH_APP_CLIENT_ID` set,
`actions/create-github-app-token@v3` creates an installation token for this
repository with exactly `contents: write`, `pull-requests: write`,
`issues: write`, `actions: read` (one hour, revoked at the job's end; every
such job ends in at most 30 minutes); without it, `GH_PAT`, with a warning. A
configured App that cannot create a token fails the step - no silent fallback.
Output `kind` (`app` / `personal`) reaches the health check as
`REPO_HOST_TOKEN_PER_RUN`, where a per-run token has no expiry to warn about.
The code-change job takes the step from its `base/` checkout, never from the
pull request's `head/`. Agent 3 and Agent 4/5 keep the built-in token: their
comments need no review of their own. Nothing in `agents/` changed: the
identity is a credential, not code.

Wraps PyGithub. Methods used across agents:

| Method | Purpose |
|---|---|
| `create_branch(name, from_branch)` | Creates from main, idempotent (logs if exists) |
| `branch_exists(name)` | Used by `_find_unused_update_branch` and `_resolve_unused_revision_branch` |
| `create_or_update_file()` | Single-file commit. Detects new vs existing via try/except. Used in commit loops. |
| `get_file_content(path, branch)` | Reads file content for incremental update flow |
| `list_files_in_directory(path, branch)` | For orphan cleanup to find sibling step_def files. Returns repo-relative paths, empty list on failure (defensive). |
| `open_pull_request()` | Idempotent — if a PR exists for the branch, returns its URL instead of erroring |
| `get_pr_metadata(pr_number)` | Used by Agent 3 |
| `get_pr_changed_files(pr_number)` | Used by Agent 3 — unified diff patches plus full content |
| `post_pr_comment(pr_number, body)` | Posts a new conversation comment each call |
| `get_workflow_runs(workflow_file, branch)` | Recent runs (`id`, status, conclusion, head_sha, and `event`, `created_at`, `url`); Agent 3 finds Agent 4's run on the PR's head commit; the health check counts failed `schedule` runs |
| `check_access()` | Optional: the health check - the token can read the repository, and its expiry (`github-authentication-token-expiration` header) |
| `get_run_artifact_file(run_id, artifact_prefix, filename)` | One file from a run's artifact zip (Agent 3: `junit.xml` from `pytest-report-<run id>`); None on any failure |
| `get_review_comments(pr_number, review_id)` | Inline review comments (`id`, `path`, `line`, `body`, `author`, `review_id`), replies left out; raises if the PR cannot be read (Agent 2 review fix) |
| `reply_to_review_comment(pr_number, comment_id, body)` | Answer in the comment's own thread (Agent 2 review fix) |
| `list_open_prs(branch_prefix, strict=False)` | Open PRs (`number`, `head_ref`, `head_sha`, `url`, `title`). Best-effort by default (a read failure returns what was read: sweeper, Agent 3, in-flight); `strict=True` raises (inventory update - an unreadable list must not read as an empty one) |
| `close_pull_request(pr_number)` | Close without merging; raises on failure (inventory update retires a superseded proposal) |
| `delete_branch(name)` | Returns False on failure; discards a half-written branch, and best-effort a closed proposal's branch |

### 9.7 `core/schemas.py` — every Pydantic model (26 classes)

| Class | Used by | Purpose |
|---|---|---|
| `TestStep` | Agent 1 | One step inside a Test Case (Given/When/Then text) |
| `TestCase` | Agent 1 | Single test case (title, description, priority, test_type, preconditions, steps, expected_outcome, test_data) |
| `CriterionCoverage` | Agent 1 (both modes) | One acceptance criterion and the test case(s) that verify it (covered_by, how_verified) |
| `TestCaseList` | Agent 1 | Wrapper — story_summary, the list of test cases and the coverage map |
| `TestCaseRevision` | Agent 1 (impact-aware) | A revised existing test case with a one-line change note |
| `ImpactAwareDraft` | Agent 1 (impact-aware) | Revisions plus new test cases for a change story, and the coverage map |
| `ChangeSeeds` | Agent 0 | change_type, behaviours, element_keys, components extracted from the story |
| `WordingChange` / `WordingChanges` | Agent 0 | Inventory wording updates proposed by the context update |
| `NoteRewrite` / `NoteRewrites` | Agent 0 | Inventory note rewrites proposed by the context update |
| `NoteAddition` / `NoteAdditions` | Agent 0 (Done on merge) | Facts a merged story adds to the app notes: path, heading, text, reason |
| `CandidateAssessment` | Agent 0 | The model's verdict on one candidate test |
| `ImpactAssessment` | Agent 0 | The batch of candidate assessments |
| `FilePlan` | Agent 2 | One file in the plan (path, type, is_new_file, purpose, related_test_cases) |
| `CodePlan` | Agent 2 | Stage 1 output — list of FilePlans + branch/PR metadata |
| `GeneratedFile` | Agent 2 | A generated file (path, content, is_new_file, purpose) — runtime, not from LLM |
| `CodeGenerationOutput` | Agent 2 | Container for final generated files + plan metadata |
| `ReviewIssue` | Agent 3 | One issue (severity, file_path, line_number, issue_type, description, suggested_fix, failure_scenario, test_outcome, scenario) |
| `ReviewReport` | Agent 3 | Container for issues + summary |
| `TestResult` | Agent 5 | One test result from JUnit |
| `RunReport` | Agent 5 | Container — totals + tests + CI context |
| `StoryCommentDraft` | Agent 5 | LLM-drafted comment (title, body_markdown); `JiraCommentDraft` is its former name |
| `ReviewFixDecision` | Agent 2 review fix | One review comment's decision: fix / decline / no_change, files, reason |
| `ReviewFixPlan` | Agent 2 review fix | One decision per review comment |

### 9.8 `inventory_tools/` + `scripts/` inventory & sweeper tooling

Two capabilities added in Tier 3, both app-agnostic (no assumptions about any one application):

**Inventory generation + staleness (3.1).** `inventory_tools/introspect.py` holds
the pure, browser-free logic and is fully unit-tested: `rank_selector` (test-id
attr → role + name → label → aria-label → placeholder → alt → title → stable id/name →
nameless role → text → css path; never XPath), `derive_element_name`,
`collapse_repeated_families` (buckets repeated test-ids like `buy-item-*` into one
`[<attr>^='buy-item-']`, preserving whichever attribute the app uses),
`build_page_entry` (assembles a draft page; fills machine-knowable fields, stubs the
human ones), and `diff_page`/`summarize_drift` (staleness). The test-id attribute set
is the configurable `TEST_ID_ATTRS` constant. `inventory_tools/browser.py` is a thin
Playwright layer (lazy import): `collect_descriptors`, `resolve_selectors`, and a
generic `do_login` that takes explicit selectors (type-based defaults). Four CLIs wrap
it: `scripts/generate_inventory.py` (crawl → draft), `scripts/promote_draft.py`
(merge drafts, strip third-party embeds), `scripts/verify_locators.py` (measure
every selector against the live page) and `scripts/check_inventory_staleness.py`
(diff live DOM, `--fail-on-drift` for CI).

The crawler MEASURES rather than predicts: every selector it derives is resolved
against the page it came from before being written, so a locator matching zero
is reported at crawl time instead of surfacing days later. That change came
from four separate bug classes with one cause — ranking inferred what Playwright
would do from DOM properties, and the accessibility tree does not follow them.
CSS `text-transform` changes the rendered text but not the accessible name; a
`::before` icon glyph joins the name but is invisible to `textContent`; a hidden
element is absent from the a11y tree entirely; an `<a>` without `href` has no
link role. The page is open at that moment, so the guess is now a measurement.

**Sweeper (3.4).** `scripts/sweep_stalled_prs.py` has a pure core —
`workflow_settled(runs)` and `classify_pr(...)` — plus a PyGithub I/O shell reusing
`GitHubClient`. `.github/workflows/sweeper.yml` runs it hourly on weekdays, 10:05–19:05 IST. It reopens `auto/*`
PRs whose Agent-3/Agent-4 workflow has no settled run for the head commit, using the
PAT so the reopen re-fires the `pull_request` chain (see ADR-010). Loop-safe via a
commit-SHA marker comment.

These interact with existing modules: page `components` drive
`app_context.filter_inventory_by_components` (2.2), and page-level `errors` ride that
same filter. Neither adds a hard dependency to the agents — the inventory tools are
standalone CLIs, and the sweeper operates purely on GitHub state.

### 9.9 `core/in_flight.py` and `core/test_runtime.py` — work in flight, and what a test reads

**`core/in_flight.py`** keeps two stories whose pull requests are open at the same time from
colliding: every story branches from `main` and Agent 2 writes whole files.

| Function | Purpose |
|---|---|
| `snapshot(host, story_id)` | Files other open PRs change, and their feature files' content. The story's own branches (`auto/KEY-…`, `-updateN`, `context-update/key`) are excluded; empty on any API error (fail open) |
| `file_conflicts(paths, state)` | The planned paths another open PR changes |
| `duplicate_scenarios(test_cases, state, titles_of, case_title)` | Test cases another open PR already adds as a scenario (title compared without the `[type]` tag); Agent 2 passes in its parser and title rule, so the module depends on no agent |
| `post_wait_once(tracker, story_id, files, scenarios)` | One `[agent2:waiting]` comment per reason, not one per scan |

Agent 2 calls these through `_wait_for_in_flight()` (status `waiting_for_open_pr`, `[WAIT]` in the scan summary). `_last_in_flight_check(gh, jira, story, files, dry_run)` (F-1) runs after the final gate in `run()` and `run_update()`: a fresh `snapshot()` against every file of the batch, whoever wrote it.

**Scan budget (F-4).** `plan_scan(passes, max_stories)` takes the three passes in order (normal, regenerate, update), a story once, at most `max_stories_per_run` in all; the rest are `deferred` (`[DEFER]`, never a failure). The loop starts no story after `scan_deadline_minutes` (`_clock`, monotonic); `agent2_coder.yml` has `timeout-minutes: 25`. Each story runs inside `core.usage_ledger.story_usage()` (F-3): counter reset at the start, and whatever the run did not post is posted to that story on the way out - `<agent> (failed)` when it raised (`FAILED_SUFFIX`; `has_usage_comments()` reads it as that agent). Agents 0 and 1 wrap their runs the same way.

**`core/blocked.py`** - a story the final gate refused, reported once and not retried on unchanged input.

| Function | Purpose |
|---|---|
| `fingerprint(story, test_cases, revisions)` | 16 hex characters over the story text and every coded or revised test case (key, summary, description); order-independent |
| `blocked_on(comments, fp, remedy_now=None)` | An `[agent2:blocked] inputs: <fp>` comment for exactly this input exists - and, with `remedy_now`, the latest one's `remedy:` still matches main |
| `remedy_specs(errors)` / `remedy_digest(spec)` / `remedy_token(errors)` | Where on main a refusal's fix lives, by `cause()`: `methods:<reserved file>` (the (class, method) names it defines), `inventory-pages` (page names), `inventory:<page>` (that page's element keys), `inventory` (every page and key, when no page is named); `[]` for a test case to reword. Digests of names only, 8 hex; `None` when unreadable (nothing retried on its account) |
| `remedy_changed(head_line, remedy_now)` / `latest_head(comments, fp)` | The specs of the latest refusal of an input whose digest on main differs now |
| `post_blocked_once(tracker, story_id, fp, errors, suggest=None)` | The comment: the rules still broken (capped) and what to do; once per input and reasons; never raises. `suggest(errors)` (E289) is called only when the comment is posted and `cause()` is `reserved_method`; its Markdown goes after the advice, the head line unchanged; a failure leaves the comment as it was |
| `cause(errors)` | The one decision of which advice the comment gives, in order: `page`, `element`, `not_in_inventory`, `borrowed_page`, `reserved_method`, `stand_in`, `step_fidelity`, `other` |
| `reserved_methods(errors)` | Each method a reserved page object lacks, once: `class`, `method`, `file`, and the call's `step_file`, `line`, `var` read from the method-resolution error |

**`agents/agent2_reserved_methods.py`** (E289) - the draft of a method a reserved page object lacks, for the blocked comment. `record_sites(sites, files, errors)` keeps, in the repair loop, each reserved call's step function (`call_site()`: the function holding the error's line, decorators included, cut at 40 lines, with the call's positional count and keyword names) as it was when first seen - the repair may rewrite it. `suggest(errors, files, ...)`, given by `_reserved_method_suggester()` in `agent2_coder.py` to both refusal sites (`run()` and `run_update()`), makes ONE structured call (`ReservedMethodDrafts`, prompt `prompts/agent2_reserved_method.md`; `LLMClient(model=LLM_MODEL_LIGHT or None, temperature=0, max_output_tokens=_reserved_method_output_budget(limit))` - 12,288 + 2,048 per method, at most 32,768: the light model reasons from the same budget (a 4,000 cap was spent on reasoning on 2 Dec 2026)) with each reserved file once, its inventory page's elements (key, selector, conditional, note; at most 80), the BasePage helper signatures, the generation prompt's page-object sections (`page_object_rules()`, headings in `PAGE_OBJECT_RULES`, at most 24,000 characters - a test fails when a heading leaves that prompt) and each method's step. `check()` shows a draft only if it is one `def` of that name without a decorator whose first parameter is `self`, at most 60 lines / 3,000 characters, without a code-block fence; `unsafe_calls()` finds nothing (the gate's own check skips reserved files); its signature binds the step's call (`_call_binds`); and `_collect_repairable_errors()` on the reserved file with the draft spliced at the end of its class reports nothing it did not report without it (line numbers ignored); a refused draft is named with that check's first sentence. `render()` writes the section: each code block opens with `# in class <Class> (<file>)` (the tracker trims a block's leading whitespace, which left the `def` at column 0 above its body), and the methods past the limit are named under *Not drafted*; `integrations/jira_markup.py` keeps a fence's language when the tracker highlights it (`_CODE_LANGUAGES`; else plain `{code}`, which it highlights as Java). `_log()` prints each draft folded in the run log with workflow commands off. Nothing is written to a file. `agents.agent2_coder.suggest_reserved_methods` (default on) and `suggest_reserved_methods_max` (3).

**A fix on main retries the story (2 Dec 2026).** `post_blocked_once()` ends the first line with ` remedy: <spec>=<digest>,...` (`remedy_token`) and dedups on the line with it, so the same refusal after a change to main is posted again. `_refused_before()` in `agent2_coder.py` skips a story only while that latest remedy matches main (`remedy_changed` with `remedy_digest`, read from the checkout of main the scan runs on); otherwise it logs *what its fix needed has changed on main* and the story runs as a normal first run - one retry per change. `scripts/close_merged_story.py` takes `--pr`: a story branch that is not `auto/` moves the story only when `changes_story_scenarios()` finds a marker for the story (`owner:`, or one of its linked test cases) on an added line of a changed feature file (the merged file when the patch is empty); otherwise it writes `story_code=false` to `GITHUB_OUTPUT` and the notes step is skipped. A budget stop (`BudgetExceeded`, a `BaseException`) in the draft call is caught there and the comment is posted with *No method was drafted: the model budget is used up*; any other failure (a call cut at its cap, say) with *No method was drafted: the drafting call failed (<type>)*. With a remedy, the advice's "then run Agent 2 with this story's key" is reworded to merging the fix (`_AUTO_RETRY_WORDING`; a test fails when an advice text no longer carries the phrase it rewords) and the comment ends with **Agent 2 starts again by itself**.

`run()` computes the fingerprint after reading the story and its test cases, before any model call. With `skip_if_blocked=True` - every pass of the scheduled scan (normal, regenerate, update; `run_update()` reads the same fingerprint through `_refused_before()`) - a match returns status `blocked` (`[BLOCK]`). A `ValueError` from `_validate_generated_files()` posts the comment (not in a dry run) and is re-raised - in `run()` and in `run_update()`; the final gate raises `GateFailure`, a `ValueError` carrying the remaining errors.

**`core/app_context.py` - a story's scope (X11, 7 Dec 2026).** `story_scope(components, text)` returns a `StoryScope` (`components`, `source`): the story's own Components (`tracker`); for a story with none and `components.from_story_text` on, `components_named_in()` - every Component of a non-`always` inventory page whose key or Component the text names (`_phrase_in()`: the words in order, singular/plural, or the same letters written as one to three words) and each notes module it names - plus `start_page_components()` (the page at `/`) (`story text`); else `()` (`none`, everything). `feature_components()` gives each feature file the Components of the pages its steps use (`step_file_fixtures()` of `tests/step_defs/test_<stem>.py`, `page_fixtures()` from each page object's `INVENTORY_PAGE`, `components_of_pages()`), the same reading `context_update.components_from_tests()` now shares; `feature_files_in_scope()` keeps the files sharing a Component plus those whose pages cannot be read, and returns None (every file) when no file shares one. Agent 1 scopes its notes and shown scenarios by it (`existing_scenario_titles(files=)`, `run_impact_aware(shown_files=)`), Agent 2 its inventory (`_story_scope()`, which adds the test cases' text). Inferred Components are never written anywhere.

**`core/yaml_io.py`** - the framework's one YAML reader (3 Dec 2026). `load_file(path)` and `load_text(text)` parse with `yaml.safe_load` once per distinct text (`functools.lru_cache`, 64 texts) and return a deep copy, so one caller changing its dict never changes another's; a parse error is not cached. The key is the text, not the path or its timestamp, so a rewritten file is read afresh even within the same second. Before it, `config/config.yaml` was parsed at every use - `_load_configured_inventory()` in the validator gate once per file checked - and the unit suite spent about two thirds of its time parsing the same text (412 s serial before, 117 s after). `tests/unit/test_one_yaml_reader.py` fails when a file in `agents/`, `core/`, `validators/`, `integrations/`, `pages/`, `scripts/`, `config/` or `inventory_tools/` calls `yaml.safe_load` (or `yaml.load`) itself; a test that injects config patches `yaml_io.load_file`.

**`core/test_runtime.py`** (standard library only) holds one rule, `runs_app_tests(paths)`: False only when every
changed path is one no test reads (`prompts/`, `docs/`, Markdown). Agent 4's `pr_changes` step runs it on a pull
request's files to skip the browser and Agent 5; Agent 3 uses it to decide whether a green runner result is
evidence. An unknown path or an empty list runs the tests.

---

## 10. The Jira label state machine — every label explained

Configuration source: `config/config.yaml` → `agents.agent1_analyst`, `agents.agent2_coder` and `agents.agent0_impact.labels`. The labels Agent 0 adds for a change story are in §18.

The state machine (what each agent does at each transition) and the one
reference of every label - type, who sets and removes it, its effect - are in
GUIDE.md: [The label state machine](./GUIDE.md#the-label-state-machine) and the
[Label semantics table](./GUIDE.md#label-semantics-table).

---

## 11. `ai-update` — what it does, scenario by scenario

**Entry point:** `agents/agent2_coder.py::run_update()`

**Selection (from `config.yaml`):**
```yaml
update_selection:
  required_labels: ['ai-processed', 'human-approved', 'ai-update']
  excluded_labels: ['ai-skip', 'ai-regenerate']
```

**Prerequisites:**
- Story has been coded before (typically has `ai-coded`)
- Feature file exists on `main` with JIRA marker comments (`# JIRA: KEY (hash: xxx)`)
- If no marker exists, Agent 2 exits with status `"no_markered_file"` — the story must go through normal mode or `ai-regenerate` first to get markers

**Six scenarios — what `ai-update` does in each:**

### Scenario A — All Test Cases unchanged (no Jira edits since last code-gen)

- `classify_test_cases()` returns `{unchanged: all, modified: [], new: [], orphan_keys: []}`
- `run_update()` exits with no changes — no PR opened
- Labels: `ai-update` is still consumed (removed) to prevent re-trigger loops; `ai-incomplete`, if present, is removed - every test case has its scenario
- **Why:** prevents pointless PRs that would say "no changes"

### Scenario B — One Test Case description was edited in Jira

- `classify_test_cases()` finds the hash mismatch
- `modified` contains that TC
- Flow: `_generate_single_scenario()` creates the new scenario text → `splice_scenario()` replaces just that block
- The step_def file goes through `_splice_step_defs_incremental()`: unchanged if existing functions already cover the edited scenario (0 LLM calls), otherwise only the missing step functions are written and appended; any ambiguity falls back to whole regeneration
- Other scenarios in the feature: byte-for-byte preserved (whitespace, comments, indentation untouched)
- PR body: `**Modified scenarios:** PROJ-29`
- Branch: `auto/<story>-<feat>-update1` (or `-update2` if `-update1` already exists)

### Scenario C — A new Test Case was added to the story

- `classify_test_cases()` puts it in `new`
- Flow: `_generate_single_scenario()` → `append_scenario()` appends to end of feature file
- Step_def file: only the new step functions are spliced in
- Orphan cleanup: no orphans (nothing was removed)
- PR body: `**New scenarios:** PROJ-32`
- Coverage (F-13): when every test case now has its markered scenario, `ai-incomplete` is removed - this is how a gap reported by a partial run is filled. A new scenario the model returned without its marker is listed as not automated and the label stays. A new test case whose title matches an UNMARKED scenario already in the file is not appended again; it is listed as needing its marker (`backfill_markers`), not as missing

### Scenario D — A Test Case was DELETED in Jira

- `classify_test_cases()` puts its key in `orphan_keys`
- Flow:
  1. `remove_scenario()` deletes the block + its marker
  2. Step_def file goes through the splice. Nothing new to define, so the file is kept as it is — including any step function only the deleted scenario used
  3. **Orphan cleanup runs:**
     - `cleanup_orphans_after_removal()` reads all step_def files + extendable page objects (including auto-discovered ones)
     - Detects step def functions only referenced by removed scenarios (used to find their page methods)
     - Detects page-object methods only called from those orphan step defs → commented out with `# AI-ORPHAN: this page-object method appears to no longer be used after scenario(s) PROJ-31 were removed from Jira. Review before deleting.`
  4. **Unused step functions commented out:** `comment_out_step_defs_unused_by()` comments out every step decorator the feature used before this update and no longer uses (a removal or a modification can take a step's last use), with an `# AI-ORPHAN:` banner. Same rule as the final unused-step check, applied deterministically, so the gate passes. A function that keeps one used decorator loses only the unused lines. Runs after the orphan cleanup, which still needs those functions to find their page methods
- PR body:
  ```
  **Removed scenarios (no longer in Jira):** PROJ-31
  **Step definitions left unused (commented out for review):** `click_recovery_email`, `verify_recovery_sent`
  **Orphan page methods (commented out for human review):** `LoginPage.click_forgot_password`, `LoginPage.is_recovery_email_visible`

  > ⚠️ Review the page object diffs — if a method might be useful for upcoming scenarios, uncomment it. Otherwise delete in a follow-up commit.
  ```

### Scenario E — Mixed: some modified, some new, some deleted

All three operations applied in sequence within a single `run_update()` execution:
1. Removals first (so they don't confuse the LLM about which steps exist)
2. Modifications (in-place splices)
3. Additions (appends)
4. Step_def splice once (operates on the fully-spliced feature)
5. Orphan cleanup once, then unused step functions commented out once

Single PR with all three sections in the body.

### Scenario F — Test Case description edit added a step that needs a new page method

- `modified` contains the TC
- New scenario is generated with the new step
- The splice writes a new `@when/@then` for the new step, grounded in the real page objects; a call to a method that does not exist is corrected once with the validator's feedback, then falls back to whole regeneration against the same page objects
- **BUT page object files are NOT extended in `ai-update` mode**
- Result: if the step genuinely needs a new page method, nothing can supply it
- The final validator (`validate_method_resolution`) catches this and the PR fails final validation
- **Workaround:** use `ai-regenerate` instead — that DOES regenerate page objects

This is a known limitation. Documented in the PR body: *"If new page-object methods are needed for surviving scenarios, use the `ai-regenerate` label for a full regeneration."*

---

## 12. `ai-regenerate` — what it does, scenario by scenario

**Entry point:** `agents/agent2_coder.py::run()` with `is_regenerate=True`

**Selection:**
```yaml
regenerate_selection:
  required_labels: ['ai-processed', 'human-approved', 'ai-regenerate']
  excluded_labels: ['ai-skip', 'ai-update']   # if both set, neither runs
```

**Differences from normal mode:**

1. **Dedup bypassed** — `_select_new_test_cases(test_cases, is_regenerate=True)` returns ALL test cases as "new" without checking if they're already covered. Normal mode would skip them as duplicates.
2. **Branch naming** — `_resolve_unused_revision_branch()` adds `-rev2`/`-rev3` suffix. The original PR is preserved as a historical record.
3. **Orphan cleanup ENABLED** — even though normal mode skips it, regenerate mode runs `cleanup_orphans_after_removal()` to handle deleted Test Cases.
4. **Label consumption** — `ai-regenerate` removed after success.

**Six scenarios:**

### Scenario A — Same Test Cases as before, just want a fresh rewrite

- All TCs go through full Stage 1 → Stage 2 → validators → commit cycle
- Branch: `auto/<story>-<feat>-rev2`
- New PR opens; old PR stays open (until you close/merge it)
- Orphan cleanup runs but finds nothing (no removed scenarios)
- PR body: standard CodePlan-generated body

### Scenario B — Some Test Cases were deleted in Jira before regen

- LLM doesn't see deleted TCs → doesn't write scenarios for them
- New feature file has only the surviving scenarios
- Step def file rewritten → orphan funcs naturally absent
- **Orphan cleanup runs (new from May 13 fix):**
  - Compares OLD feature (from `main`) with NEW feature
  - Identifies removed Jira keys via `classify_test_cases()`
  - Comments out page methods uniquely used by deleted scenarios
- PR body has an "Orphan code cleanup (regenerate mode)" section at bottom

### Scenario C — Test Cases significantly edited

- LLM rewrites everything based on new descriptions
- Page objects MAY get new methods (LLM is asked to extend, not just preserve)
- Step defs match the new feature exactly
- This is the right mode if descriptions changed a lot and `ai-update` would do too much partial work

### Scenario D — Framework primitives changed (e.g., new base_page helpers added)

- Regenerate causes the LLM to use the new helpers
- Old tests written against old patterns get rewritten to the new patterns
- This is the migration path after a framework upgrade

### Scenario E — Both `ai-update` and `ai-regenerate` set

The two selections exclude each other:
- `update_selection.excluded_labels` contains `ai-regenerate`, so update mode skips the story
- `regenerate_selection.excluded_labels` contains `ai-update`, so regenerate mode skips it too

**If you set both, neither runs.** Remove one of them first. This is a config-driven safety against ambiguous intent.

### Scenario F — Story has multiple feature files (multi-feature story)

- Regenerate mode treats the whole story as a single planning unit
- Stage 1 may produce multiple `FilePlan` entries for multiple feature files
- All regenerated in the same PR
- Branch name uses the first feature name; PR title mentions the story

---

## 13. Other labels in detail

### `ai-ready`

- **Set by:** human, manually in Jira UI
- **Read by:** `agent1_analyst.find_stories_to_process()` via JQL `labels = "ai-ready"`
- **Removed by:** Agent 1 on success (line in `run()`: `jira.remove_label(story_id, "ai-ready")`)
- **Effect:** Triggers Agent 1's analysis flow
- **Idempotency:** Removed after success → won't re-trigger. Manual re-add to re-process.
- **Config:** `agents.agent1_analyst.selection.required_labels: ["ai-ready"]`

### `ai-processed`

- **Set by:** Agent 1 on success
- **Read by:** Agent 2's all three selection modes (`required_labels`)
- **Removed by:** Never (sticky)
- **Effect:** Marker that Agent 1 has completed; prerequisite for Agent 2 to process
- **Idempotency role:** Excluded from Agent 1's `selection.excluded_labels` so it won't re-process

### `human-approved`

- **Set by:** human after reviewing Test Cases in Jira
- **Read by:** Agent 2's all three selection modes
- **Removed by:** Never (sticky)
- **Effect:** Approval gate. Without it, Agent 2 will NOT process the story regardless of other labels.
- **Why mandatory:** Test Cases may be wrong (LLM hallucination, missing edge cases). Human gate prevents bad inputs from cascading into code.

### `ai-coded`

- **Set by:** Agent 2 on success (any mode — normal, update, regenerate)
- **Read by:** Agent 2's NORMAL selection (`excluded_labels: ["ai-coded"]`)
- **Removed by:** Never (sticky)
- **Effect:** Tells normal-mode Agent 2 "already done; don't process again." Implicitly required for `ai-update`/`ai-regenerate` to be meaningful.

### `ai-incomplete`

- **Set by:** Agent 2 (`agents/agent2_coverage.record()`), beside `ai-coded`, when an approved test case has no scenario carrying its marker — in `run()` (including the no-work path, for a title clash) and in `run_update()`
- **Removed by:** the next Agent 2 run on the story that leaves none uncovered (`ai-update` after the cause is fixed, `ai-regenerate`, or an `ai-update` with nothing to do); reconcile's `reset_labels` on an undo
- **Effect:** none on selection — a board query finds partly automated stories. The PR body and one `[agent2:incomplete]` story comment list each uncovered test case with its reason.

### `ai-skip`

- **Set by:** human
- **Read by:** Excluded by ALL agents
- **Removed by:** human (manually)
- **Effect:** Permanent opt-out for a story. Use case: story was created experimentally and shouldn't be auto-processed.

### Cron schedules in workflows

```yaml
# Every 30 minutes, weekdays 10:00-19:00 IST, never on :00/:30 (UTC; IST = UTC+5:30)
# .github/workflows/agent0_impact.yml - story scan only (job `scan`)
  - cron: "32 4 * * 1-5"        # 10:02 IST
  - cron: "2,32 5-12 * * 1-5"   # 10:32 - 18:02 IST
  - cron: "2,32 13 * * 1-5"     # 18:32 and 19:02 IST
# .github/workflows/agent1_analyst.yml
  - cron: "37 4 * * 1-5"  /  "7,37 5-12 * * 1-5"  /  "7,37 13 * * 1-5"    # 10:07 - 19:07 IST
# .github/workflows/agent2_coder.yml
  - cron: "42 4 * * 1-5"  /  "12,42 5-12 * * 1-5"  /  "12,42 13 * * 1-5"  # 10:12 - 19:12 IST

# .github/workflows/agent0_impact.yml
schedule:
  - cron: "15 5 * * 1-5"        # scan + reconcile, 10:45 IST, weekdays (reconcile's only run)
# the nightly drift has no schedule of its own: Inventory Health hands its
# report over (`qa job inventory-health --phase handoff` -> mode = drift)

# .github/workflows/inventory_health.yml
  - cron: '30 2 * * *'          # 08:00 IST
# .github/workflows/artifact_cleanup.yml
  - cron: "30 20 * * *"         # 02:00 IST daily
# .github/workflows/sweeper.yml
  - cron: "35 4-12 * * 1-5"     # 10:05 - 18:05 IST
  - cron: "35 13 * * 1-5"       # 19:05 IST
# .github/workflows/agent4_runner.yml (F-21)
  - cron: "40 21 * * *"         # 03:10 IST - the whole suite on main, then the triage
# .github/workflows/pipeline_health.yml (F-23)
  - cron: "20 3,7,11 * * *"     # 08:50, 12:50, 16:50 IST
```

**GitHub starts only some of these** on a quiet repository (3 Nov 2026: about 4 of Agent 1's 19 daily runs over two weeks, some hours late). The hand-off (`core/handoff.py`) does not depend on them: `scripts/start_agent.py --agent <key> [--previous-chain N]` runs after Agent 0's story analysis (`--agent agent1_analyst`, step `handoff` of `qa job agent0-scan`) and as the last step of Agents 1 and 2 (themselves, step `restart` of `qa job agent1` / `agent2`; both run also after a failed step, and a restart only after progress - `--record-waiting`, step `record_waiting`). `handoff.start()` asks `tracker.find_stories_to_process(sel, max_results=1)` for every non-empty `*selection` block of `agents.<key>` (`selection` first); with a story waiting and `chain` (the previous run's input + 1) not past `handoff.max_chain`, it calls the repo host's optional `dispatch_workflow(handoff.workflows[key], "main", {"chain": n})` - scan mode, the built-in token with `actions: write`. Every outcome is a dict, never an exception; the script exits 0 and gives the step output `started=` (`core.ci_env.set_outputs`). Both workflows also accept `repository_dispatch` with their agent key as the event type (a tracker rule on approval); concurrency (`cancel-in-progress: false`) keeps one run going and one waiting, and a waiting scan covers every story, so starts that collapse lose nothing.

The health check reads every workflow with a schedule from the files
(`core.health_checks.scheduled_workflows`), so a new one is watched without a
code change.

**Note on scheduler liveness:** GitHub Actions cron is "best effort" on free
personal accounts and disables after ~60 days of repo inactivity. A daily
keep-alive workflow existed for this but was removed in July 2026 — regular
agent activity (PRs, commits) keeps the scheduler alive, and its direct
pushes to main conflicted with branch protection (GH013).

---

## 14. Validators — the safety net

37 distinct checks: `validate_paths_against_policy` on the plan, 11 hard gates in
`_validate_generated_files()` (run in order, cheapest first, so an
expensive AST walk only runs if the basic checks pass), 32 validator calls
in `_collect_repairable_errors()` — the set the repair loop uses — of which 8
are also hard gates, and `_absence_claim_errors()`, which needs the approved
test cases and so runs beside the collector in the repair loop and the final gate. `validate_page_object_methods()` wraps further page-object
checks.

| # | Validator | Defined at | Runs in |
|---|---|---|---|
| 1 | `validate_paths_against_policy` | `agents/agent2_coder.py` | plan |
| 2 | `validate_filename_consistency` | `validators/gherkin_analyzer.py` | gate |
| 3 | `validate_feature_file_structure` | `validators/gherkin_analyzer.py` | gate + repair |
| 4 | `validate_extended_page_objects_keep_methods` | `validators/page_object_contract.py` | gate + repair |
| 5 | `validate_step_definitions_complete` | `validators/gherkin_analyzer.py` | gate |
| 6 | `validate_no_duplicate_step_definitions` | `validators/gherkin_analyzer.py` | gate + repair |
| 7 | `validate_imports_resolvable` | `validators/import_validator.py` | gate + repair |
| 8 | `validate_method_resolution` | `validators/method_resolution_validator.py` | gate + repair |
| 9 | `validate_page_object_selectors` | `validators/method_resolution_validator.py` | gate + repair |
| 10 | `validate_no_unused_step_definitions` | `validators/gherkin_analyzer.py` | gate |
| 11 | `validate_fixtures_exist` | `validators/gherkin_analyzer.py` | gate + repair |
| 12 | `validate_row_scoped_selectors` | `validators/method_resolution_validator.py` | repair |
| 13 | `validate_helper_return_types_are_respected` | `validators/method_resolution_validator.py` | repair |
| 14 | `validate_row_index_is_not_a_cell_index` | `validators/method_resolution_validator.py` | repair |
| 15 | `validate_examples_hold_data_not_placeholders` | `validators/gherkin_analyzer.py` | repair |
| 16 | `validate_fills_confirm_their_page` | `validators/method_resolution_validator.py` | repair |
| 17 | `validate_page_object_methods` | `validators/method_resolution_validator.py` | repair |
| 18 | `validate_absence_not_asserted_with_waiting_probe` | `validators/method_resolution_validator.py` | repair |
| 19 | `validate_readiness_probe` | `validators/method_resolution_validator.py` | repair |
| 20 | `validate_no_selectors_in_step_defs` | `validators/method_resolution_validator.py` | repair |
| 21 | `validate_persistent_state_assertions` | `validators/method_resolution_validator.py` | repair |
| 21b | `validate_persistent_state_snapshots` | `validators/method_resolution_validator.py` | repair |
| 22 | `validate_step_parameter_types` | `validators/method_resolution_validator.py` | repair |
| 23 | `validate_persistent_pages_can_be_cleared` | `validators/method_resolution_validator.py` | repair |
| 24 | `validate_readers_return_what_they_name` | `validators/method_resolution_validator.py` | repair |
| 25 | `validate_annotated_returns_are_reachable` | `validators/method_resolution_validator.py` | repair |
| 26 | `validate_confirm_arrival_targets_this_page` | `validators/method_resolution_validator.py` | repair |
| 27 | `validate_step_claims_are_verified` | `validators/method_resolution_validator.py` | repair |
| 28 | `validate_step_coverage` | `validators/gherkin_analyzer.py` | repair |
| 29 | `validate_reused_steps_keep_their_meaning` | `validators/method_resolution_validator.py` | repair |
| 30 | `validate_absence_steps_assert_absence` | `validators/absence_claims.py` | repair |
| 31 | `validate_absence_predicates_prove_their_page` | `validators/absence_claims.py` | repair |
| 32 | `absence_claims_missing` (via `_absence_claim_errors()`) | `validators/absence_claims.py` | repair + gate |
| 33 | `validate_scenarios_open_a_page_first` | `validators/opening_step.py` | repair |
| 34 | `validate_click_steps_click` | `validators/action_steps.py` | repair |
| 35 | `validate_steps_carry_no_table_or_doc_string` | `validators/step_arguments.py` | repair |
| 36 | `validate_code_safety` | `validators/code_safety.py` | gate + repair |

Repairable failures go to the repair loop (`_attempt_step_coverage_repair`),
routed to the file they name (`_route_to_generated_file()`); only the broken files are regenerated, with the
validator's words as feedback (`_ERROR_TYPE_RULES` adds targeted guidance per
error type). What survives four attempts, or a non-repairable failure, stops
the run before a branch exists. What each check catches is described in
GUIDE.md → The validator gate.

**S1 - code safety (`validators/code_safety.py`).** `unsafe_calls(source, allow)`
walks the `ast` (`_Finder`): `DENY_MODULES` by dotted prefix on `Import` /
`ImportFrom` (`urllib.parse` allowed, `urllib.request` not); `DENY_OS` on a name
bound to `os` (`import os as o`, `import os.path`), `DENY_OS_ANYWHERE`
(`environ`, `getenv`, `popen`, `exec*` ...) on any base, `DENY_MODULE_ATTRS` (a
module reached as an attribute, `os.path.os`); `DENY_BUILTINS` as calls;
`getattr`/`setattr`/`delattr`/`hasattr` with a non-literal name or a denied
literal (`_denied_attr_name`); any of these (`_GUARDED_BUILTINS`) loaded other
than as a call's function, or bound by the code (assignment, parameter, `def`,
import alias - a class body's own members excepted, `_members`); `.format` /
`.format_map` (`_FORMAT_CALLS`) on anything but a string literal - called,
taken as a value, or fetched by `getattr` - and every string constant whose
replacement fields, nested format specs included, reach a dunder or a denied
name (`_format_reach`, `string.Formatter().parse`); `DENY_DUNDERS`; `DENY_ATTRS` (Playwright's
JavaScript, request, session and navigation methods, file reads and writes,
frames, `attrgetter`, `vformat`, `Formatter`, logging's `basicConfig` /
`setFormatter` / styles / `dictConfig`; a `{` or computed `style=` keyword); `.open` on a path - a name bound from `pathlib`, or a
name, attribute (`self.x`), `with` target, loop variable or parameter a path
was assigned or annotated to (`_pathish`, `_bind`). `allow` (config) exempts
by name. `validate_code_safety` formats `Unsafe code error in '<path>': line N
<what>` (`_ERROR_TYPE_RULES` label `unsafe_code`); `_validate_generated_files`
raises `GateFailure` before the import check; `validate_paths_against_policy`
raises on `code_path_problem` (Python outside `code_dirs`, any `conftest.py` /
`__init__.py`). `scripts/check_code_safety.py`: `to_check` (Python under
`code_dirs`, minus `reserved_paths` and `conftest.py`), `check`, exit 1 with
an error annotation per line (`core.ci_env`). Agent 4's step `safety` (`qa job
agent4-test`, phase `prepare`) lists the PR's files through the repository host
(not removed) into `--stdin`, else `--all`; the E2E and retry steps run only
when it succeeded on a pull request (`_safe()`), and the logins reach the job
only then (`logins`). Run-time:
`BasePage._refuse_other_hosts` (in `navigate`, hosts from `_navigation_hosts`:
`BASE_URL` or `app_under_test.base_url` plus `browser.navigation_hosts`;
`_same_site`; the current page's host allowed; no base URL = no restriction)
and `BasePage._uploadable` (resolved path inside `PROJECT_ROOT`, no part starting
with `.`). Unit tests set `_NAV_HOSTS_CACHE = ()` unless marked `gates_on`.

---

## 15. Reuse architecture (config-driven design)

The single biggest design decision in this codebase. **All app-specific knowledge is isolated to configuration and data files. No agent, core, integration or validator code — and no unit test — changes between projects.**

Its twin, a golden rule as well: **no tool-specific code outside an adapter.** The tracker, the repository host and the model provider sit behind the `Tracker`, `RepoHost` and `ModelProvider` Protocols (§20; `integrations/model_provider.py`); no query language, API call, markup or model API of a particular tool is written anywhere else. Another tracker, repository host or model provider is a new adapter and a config line.

### Layer 1 — `AppContext` (singleton config loader)

`core/app_context.py::AppContext.load()` reads `config/config.yaml`, validates, and returns an immutable dataclass. Every agent calls this once at startup.

### Layer 2 — Prompts with placeholders

Agent prompts (`prompts/agent2_coder_plan.md`, `prompts/agent2_coder_generate.md`, etc.) use placeholders like `{app_name}`, `{reserved_paths_block}`, `{extendable_paths_block}`, `{reference_feature_content}`, `{page_inventory_json}`, `{test_cases_text}`. They are substituted at runtime with chained `str.replace()` calls (not `.format()`, so literal braces in code samples are safe), using values from the AppContext.

### Layer 3 — App-specific files

| File | Purpose | Touch on new project? |
|---|---|---|
| `config/config.yaml` (`app_under_test` block) | App config | YES |
| `app_inventory/<app>.json` | Pages/selectors catalog | YES |
| `prompts/app_context/` (`core.md` + one module per Jira Component) | Known users, data, flows, module behaviour | YES |
| Reference triplet (1 feature + 1 step_def + 1 page_object) | LLM's style baseline | YES |
| `README.md` | Narrative docs | Optional |

### Layer 4 — Agent files (NEVER touch)

| File | Project-specific? |
|---|---|
| `agents/`, `core/`, `integrations/`, `validators/`, `inventory_tools/` | NO |
| `prompts/agent*.md` (10 files) | NO |
| `pages/base_page.py` | NO (universal helpers) |
| `tests/unit/*.py` | NO |
| `.github/workflows/*.yml` (23 workflows) | NO |

This isolation is enforced by code, not just convention:
- Path policy validator rejects plans touching reserved files
- Prompts use placeholders (config substitution happens before LLM sees it)
- Unit tests use generic, synthetic fixtures (banking, CMS, a fake tracker and repo host) rather than the application under test

---

## 16. Failure modes and recovery

### LLM returns malformed JSON in Stage 1

- `LLMClient.invoke_structured()` sends the validation error back once (`structured-repair:CodePlan`)
- A second failure raises `ValueError`; the run stops before any branch exists
- The full LLM response is logged. The trigger label is not consumed, so the next tick retries.

### LLM hallucinated a non-existent page in the plan

- `validate_paths_against_policy()` doesn't catch this (it only knows reserved/extendable)
- `validate_imports_resolvable` catches it post-Stage-2; it is repairable, so the repair loop regenerates the file with the error as feedback
- If it survives the repair attempts, final validation fails with a clear error

### Step coverage validator finds missing decorators

- Repair loop kicks in (up to 4 attempts, with the early stops in §5.5)
- Each attempt regenerates ONLY the broken file
- If still failing: the run stops at final validation before a branch exists; a human debugs

### GitHub branch creation fails (e.g., branch already exists from a manual push)

- A partial branch with no PR (an interrupted earlier run) is discarded and rebuilt from `main`
- If a PR already exists for the story's branch, the work landed: only the `ai-coded` label is repaired
- A branch under `auto/` should never be created by hand — the sweeper and Agent 5 read story keys from it

### LLM quota / rate limit exceeded

- `LLMClient._call_with_quota_check()` raises `QuotaExhaustedError`
- Workflow fails with clear message
- Agent's labels are NOT consumed (since the action didn't complete)
- Next cron run will retry. If quota is daily, retry happens next day.

### Workflow timeout (GitHub Actions 6-hour limit)

- Rare — typical Agent 2 run is 2-5 minutes
- If it happens, partial commits may exist on the branch and no PR opens
- Recovery is automatic: the next run discards the partial branch and rebuilds it

### An approved test case has no scenario (`ai-incomplete`)

- **Symptom:** the PR body has *Approved test cases not automated*; the story has `ai-incomplete` and an `[agent2:incomplete]` comment
- **Cause:** the model left the test case out (its plan line says why), its scenario could not be paired with it (no marker), or its title clashes with another test case's scenario
- **Recovery:** fix the cause, merge the PR, add `ai-update` — it appends only the missing scenarios and removes the label. If NONE of the story's test cases got a scenario, no PR was opened (`[agent2:blocked]`)

### `ai-update` triggered but feature file has no markers

- `_locate_feature_file_for_story()` returns None
- `run_update()` returns `{"status": "no_markered_file", "files_generated": 0}`
- `ai-update` label is consumed regardless (prevents re-trigger loops)
- Human guidance in logs: "use `ai-regenerate` to bootstrap markers"

### Both `ai-update` and `ai-regenerate` set

- `update_selection.excluded_labels` includes `ai-regenerate`
- `regenerate_selection.excluded_labels` includes `ai-update`
- Story matches neither → nothing happens
- Cron silently skips
- Human guidance: remove one of the labels

### Test Case description hash collision (cosmically unlikely)

- 8-char SHA-256 → 2^32 hash space → collision probability ~2^-32 per pair
- If it happens: `classify_test_cases()` would think a modified TC is unchanged
- No automated recovery. Use `ai-regenerate` to bypass classification entirely.

---

## 17. Later additions — sprint scoping & cost instrumentation

Two features added after the sections above were written; full operator docs
live in GUIDE.md, summarized here for completeness:

**Dynamic sprint scoping.** Every scan JQL now carries a sprint clause.
`config.yaml` sets `sprint: "auto"` in all four selection blocks;
`JiraClient.get_active_sprint_name()` resolves the currently active sprint via
the `JIRA_BOARD_ID` env var (cached per run; degrades to an all-sprints scan
with a warning if unresolvable). Priority: `--sprint` CLI/workflow input >
config value > no filter. Zero config edits at sprint boundaries.

**LLM token & cost instrumentation.** `llm_client.py` hosts a process-lifetime
`_UsageTracker`: every call records API-reported input/output tokens; each
story run ends with two separate log lines — `LLM TOKEN USAGE [...]` (exact)
and `LLM COST [...]` (derived from the `LLM_PRICE_INPUT_PER_1M` /
`LLM_PRICE_OUTPUT_PER_1M` repo variables). Cross-agent story cost:
`core/usage_ledger.py` — each LLM-using agent (Agent 0 included, for a change
story; Agent 3 derives the key from the `auto/<KEY>-` branch) records one
entry per run with `post_usage_to_story()`. `mode(tracker)` picks the store:
- **properties** (F-31; the tracker has `set_property`, `properties` or
  `property_keys` + `get_property`, and `update_comment`, and
  `usage_ledger.store` is not `comments`): the entry is the issue property
  `llm.usage.<UTC time>.<id>`, then `refresh_cost_comment()` re-renders the
  story's one cost comment for the attempt (`render_cost_comment()`: a row per
  agent from `by_agent()`, modes and run counts, totals, `budget_line()` with
  the story's `allowance`) and edits it in place - posted when the attempt has
  none (`llm.comment` holds its reference) or a person deleted it
  (`LookupError`); any other refusal is logged, never a new comment. A render
  that missed an entry recorded meanwhile renders again (at most three
  passes). A reset (`post_reset_to_story()`) closes the old comment with a
  line saying why, then writes `llm.reset.<time>.<id>`.
- **comments** (the original): one `[LLM-USAGE]` comment per run,
  `[LEDGER-RESET]` boundaries, Agent 5's end-to-end table.
`story_ledger()` reads either: in properties mode the story's `[LLM-USAGE]`
comments after their last reset still count until the first property reset,
so a story costed before the switch loses nothing. `has_usage()`,
`core.spend_budget.begin_story()` and Agent 5 read through it. Recording and
reading are best-effort and can never fail a run; missing pricing flags totals
as a lower bound (token counts stay exact).

## 18. Agent 0 — Impact Analyst (deep)

**Files:** `agents/agent0_impact.py` and `core/impact_*.py`, `core/context_update.py`, `core/json_block.py`
**Workflow:** `.github/workflows/agent0_impact.yml` — four jobs: scan, reconcile, code change (PR), nightly drift (`qa job agent0-scan`, `agent0-reconcile`, `agent0-code-change`, `agent0-drift`). A `gate` job (`qa job agent0-gate`) reads `agents.agent0_impact.enabled`; reconcile is not gated (it only acts on `impact-applied` stories).
**CLI:** `python -m agents.agent0_impact --scan | --story KEY | --code-change --base DIR --head DIR --pr N | --drift-report FILE [--dry-run]`; reconcile: `python -m scripts.impact_reconcile [--story KEY] [--dry-run]`. `--dry-run` reaches every path: the analysis prints its report, and the hand-over and reconcile run their real code against `core/dry_run.py` adapters (reads pass through; every other operation is recorded, printed and not sent; an operation no one has classified is treated as a write). The workflow passes `dry_run` and `story_key` to every job a manual run starts and refuses a `story_key` with `mode` = `drift`.

### 18.1 Settings (`core/impact_settings.py`)

`agents.agent0_impact` in `config.yaml` is merged over `DEFAULTS` (which keep
Agent 0 off). Key settings: `enabled`, `shadow_mode`, `selection`, `labels`,
`review` (sub-task type, summary prefix, done status), `weights`
(`structural 0.45, component 0.15, semantic 0.15, adjudicated 0.25`),
`thresholds` (`must_update 0.6, review 0.3`), `max_candidates` (300),
`reconcile` (`closed_scans`, `no_pr_days`, `reset_labels`, `story_reset_labels`), `context_update` (`enabled`,
`branch_prefix`) and `inventory_update` (`enabled`, `branch_prefix`, `max_additions_per_page`,
`hold_ratio`, `code_dirs`, `layout_min_pages`; read by `core/inventory_update.py`, whose `DEFAULTS` are these).

### 18.2 The analysis

`agents/agent0_impact.analyse_and_publish(tracker, story_key, llm, settings, root, host)` drives `core/impact_analysis.py`:

1. **Repeat check** — the story's requirement hash is compared with the last report; an unchanged story is skipped. A changed one is re-analysed and the review updated in place (`_post_delta` says when nothing changed in the affected tests or tiers).
2. **Seeds** — `ChangeSeeds` (one structured call, `prompts/agent0_seeds.md`): `change_type` (`new_behaviour`, `changed_behaviour`, `removed_behaviour`, `mixed`), `behaviours`, `element_keys`, `components`. `validate_requirement_seeds()` drops element keys not in the inventory (reported), and a `new_behaviour` story keeps no element seeds and no changed behaviours (#186) — using an element is not changing it.
3. **Candidates** — `core/impact_graph.py` builds scenario → step → method → selector edges from `# JIRA:` markers, step decorators and page-object ASTs. Step decorators are read from the whole module with `gherkin_analyzer.step_functions` (the gate's own reader), so a pattern wrapped over several string literals is one phrase; the real repository's graph must have no `no_step_definition` gap (tests/unit/test_impact_graph.py). Layer 1 (`structural_candidates()`) is every scenario the graph connects to a seed; layer 2 (`semantic_candidates()`) is the scenarios in the story's components. `shortlist()` always judges layer 1 and fills the rest of `max_candidates` (300) from layer 2 by text relevance; anything left over is reported as not judged, never hidden.
4. **Adjudication** — `ImpactAssessment` (one call per batch of `max_candidates`, so normally one call, `prompts/agent0_adjudicate.md`). `checked_assessments()` drops a verdict that cites no real graph path or verbatim step; a *review* verdict must name what the scenario does that the change makes different.
5. **Rank** — `rank()` combines the weights; the tier is the score's tier capped by the model's verdict (`_TIER_ORDER`). `short_evidence()` (in `agents/agent0_impact.py`) gives each row its reason and the elements involved.
6. **Publish** — shadow: a report comment (`(shadow mode)` in the title). Live: nothing to review → `ai-ready` plus the context update; otherwise an Impact Review sub-task (`core/impact_review.py`) and `impact-proposed`.

### 18.3 Review and hand-over

The review stores its rows as a JSON code block. `core/json_block.read_json_block()`
reads it back however Jira re-stored it after a person's edit
(`{code:json}…{code}` included, and a `{code}` inside the JSON). `scan()` first
analyses `impact-check` stories, then `hand_over_decided()` takes stories labelled
`impact-proposed` whose review is Done: `decisions_from_review()` reads the
Decision column and `core/impact_handover.handover()` adds the Impacts links,
`ai-retired`, the *will-revise* trace on owners (`core/impact_trace.py`, skipped
where `already_posted`), and swaps the labels. `HandoverRefused` (unreadable or
undecided review) leaves the story waiting.

### 18.4 Context update (`core/context_update.py`)

`propose_for_story()` runs at hand-over (and when there is nothing to review), when `context_update.enabled` is set and no proposal for the same story text is already open. `change_type` (the report's, from `ChangeSeeds`; `_propose_context()` passes the in-memory report or reads the published one) equal to `new_behaviour` ends it there with a "No context update needed" marker and no model call (#247). Otherwise it makes up to two model calls:
`extract_changes()` (`WordingChanges`, `prompts/agent0_wording.md`) and
`extract_note_rewrites()` (`NoteRewrites`, `prompts/agent0_context_notes.md`; no call when the sources hold no notes).
`propose()` applies exact wording replacements to the inventory's string values
— which can include a text-based selector, flagged "verify after deployment" —
and the context notes, then `_apply_rewrites()` replaces each untrue passage
found verbatim; anything not found is dropped and reported. Note rewrites touch
NOTE values only, so a selector is never rewritten by them. The rewrite call is
scoped (F-10): `scoped_sources()` keeps `core.md` and the story's Component
modules (`core.app_context.select_note_modules()`, the rule Agent 1's
`load_app_context_block()` now calls too) and returns the inventory pages
`selected_page_names()` keeps (`filter_inventory_by_components()`' rule);
`_notes_block(sources, pages)` offers only those pages' notes plus notes outside
`pages`; `propose(..., offered=...)` drops a rewrite of a file that was not
offered. Wording replacement stays global - it is exact and deterministic. The
same call returns `removed` (`NoteRewrites.removed`: `page.key` of each element
the story removes - `_notes_block()` lists each offered page's element KEYS,
never selectors); `_declare_removed()` appends each to that page's `removed`
list when the page was offered and the key exists (else dropped with the
reason), writing the file in its own format (`inventory_update.dump_like()`),
and the PR body lists them (F-11). Readers of `removed`:
`introspect.diff_page(declared_removed=)` (0 matches: neither missing nor
ambiguous; any match: `reappeared`, counted in `reappeared_selectors` and
`has_drift`), `check_inventory_staleness` (`BACK` lines), `verify_locators`
(`GONE` expected, `BACK(n)` a problem), `impact_analysis.drift_seeds()` (seeds
`reappeared` only), `inventory_update.build_update()` (retires a still-gone key
no code names - `retired` - unless removal is off or the page is held), and
`promote_draft.prune()` (drops entries whose element is gone). Code mentioning the old text is listed, not
edited. `open_pull_request()` uses `branch_for()` — the story key in lower case,
or a hash, so the branch never carries an issue key — and the
`[agent0:context-update]` marker makes it idempotent. A marker that opened a
pull request stands only while that PR is open (#185), so a closed proposal
does not suppress a retry's update.

**Notes addition at merge (F-8).** `propose_addition_for_story()` - run by
`scripts/propose_context_addition.py`, the second step of Story Done on merge
(story key from the branch; Agent 0 `enabled`, `context_update.enabled` and
`additions`; `shadow_mode` or `--dry-run` print). Idempotent: an
`[agent0:context-addition]` marker carrying `addition_hash()` (the story's text
and its linked test cases - an `ai-update` / `ai-regenerate` merge with edited
test cases is proposed again), or the branch `addition_branch()`
(`context-update/<key>-notes-<hash[:8]>`, lower case, no issue key) already
existing, means no model call. A text that repeats the heading it is placed
under keeps one heading; a new section that brings its own heading gets no
second one. One call, `extract_note_additions()`
(`NoteAdditions`, `prompts/agent0_context_additions.md`), reads the story, its
linked test cases, `story_scenarios()` (the merged scenarios whose `# JIRA:`
marker is one of them, parsed with `parse_feature_file`), the scoped notes
(`scoped_sources()`, F-10) and `new_module_paths()` (a Component with no module
yet). `propose_additions()` is pure: a path that is not an offered module or an
allowed new one, the inventory, an empty addition or one over
`max_addition_chars` is dropped with its reason; each content line
`near_duplicate()` of an existing unit (token Jaccard ≥ 0.8, or contained in
one - also against additions placed earlier in the same run) is left out and
listed; the rest goes under the named heading (`_insert_under()`: end of that
section, a bullet list continued), as a new `## heading` section when the
heading does not exist, at the end, or as a new `# <Component>` module.
`render_addition_body()` lists each addition with its reason, the repeated
lines and the refusals, and `render_notes_report()` - from `notes_report(texts,
budget)` (F-9): modules over `module_budget_chars`, and sentence pairs of at
least six words whose token sets overlap ≥ 0.8, both limited to the files the
addition touches. Sentences come from `_paragraphs()` (hard-wrapped lines
joined, a bullet its own paragraph) - the same units the duplicate check of
the additions uses. The unit suite fails on a committed module over budget
(`tests/unit/test_notes_budget.py`) and `core.onboarding.notes_checks()` warns
on size and repetition. `_open_branch_pr()` (shared with the change-story PR)
branches, commits and opens. Cost: `Agent 0 (Impact Analyst)` on the story.

### 18.5 Reconcile (`core/impact_reconcile.py`, `scripts/impact_reconcile.py`)

`reconcile_all()` → `reconcile_story()` per `impact-applied` story: open PR →
wait; merged → *merged* trace on owners, label off; closed unmerged → a
`closed-unmerged pr: N updated: …` marker on each scan that sees the close
until `reconcile.closed_scans` scans have (default 2, so one marker), then
`_revert()`: snapshot restore where the current hash
equals the snapshot's new hash, un-retire, unlink, *restored* trace on owners,
`impact-reverted`; then `_settle_story()` retires the story's own test cases not
on `main` (`_unautomated()`, which never guesses when `main` cannot be read),
removes `reconcile.reset_labels`, moves the card via `status_workflow`, and posts
the retry steps. No PR after `no_pr_days` → one *ask-a-person* comment.

**New stories (F-16).** After the change stories, `_coded_stories()` lists
stories with Agent 2's `completion_label`, not `impact-applied` /
`impact-reverted`, and not in `status_workflow.on_merge` (no host call);
`reconcile_unmerged_story()`: no PR / open / any merged / already reset
(`story-reset pr: N updated: …`) → nothing; the newest closed unmerged → the same
`closed-unmerged` two-scan rule, then `_reset_unmerged()`: removes
`reconcile.story_reset_labels`, `board_status.move_card_on_close_unmerged()`
(`status_workflow.on_close_unmerged`), and one comment naming the approval label
(Agent 2's `selection.required_labels` among the removed) to retry. A story a
change path settled in the same run is skipped; `reconcile_all()` returns only
acted-on results (`_NOTHING_TO_DO`). `reconcile_one()` picks the path by label.

**In-flight guard (F-2).** `agent0_impact._owners_and_blocks(..., settings)`
blocks a candidate by every impacting story (and its owner) with an open PR or
`impact-applied`, plus `_claimed_by_open_reviews()` - other `impact-proposed`
stories whose `_previous_report()` ranks the test. `impact_handover.handover()`
raises `HandoverRefused` for an approved or retired key `_revised_elsewhere()`
(another impacting story still `impact-applied`); both fail open on read errors.

### 18.6 Code change and drift

Usage: `_post_usage()` puts each story's analysis and context-update cost on
its ledger as `Agent 0 (Impact Analyst)`; when entries from later agents are
already there (a new attempt), it posts a ledger reset first. Agent 1 ignores
Agent 0's entries when deciding whether to reset.

`--code-change` compares the page objects and inventory of base and head
checkouts (no model) and posts the affected tests on the PR. `--drift-report`
(nightly, or on demand: dispatch with `mode` = `drift`) takes the staleness check's JSON and, in live mode, opens or updates one
maintenance story (label `inventory-drift`).

**Inventory update** (`core/inventory_update.py`, `scripts/propose_inventory_update.py`;
step `propose` of `qa job agent0-drift`, after the analysis whatever its outcome). `check_inventory_staleness --compare`
now also writes `new_element_declarations` per page: the generator's
`multi_match`, `conditional` and `unstable` names for the uncovered elements
(`introspect.uncovered_entry()`; `unstable` = `_unstable_selectors` plus every
member of `_ambiguous_selectors`, i.e. css fallbacks, `>> nth=` members and
`id-hidden` elements). Before any position is used, `introspect._own_handles()`
gives members of a shared selector a handle of their own: links whose
destination ends in a record number (`href-prefix`) collapse into one family
key (strategy `href-family`, declared `multi_match`), any other shared plain-CSS
selector is narrowed by the member's own non-volatile text (`:text-is(...)`,
strategy `text-scoped`); a member left shared is pinned by its place among all
members and reported ambiguous. `href` / `href-hidden` count as durable; a
lone `href-prefix` link does not (it would match every record added later).
A collapsed family carries `hidden` when every member was (`_with_members_flags`),
so `conditional` is built from the final keys. Shared elements read on their
own carry a `count`; `page_explore.template_content()` declares an added
template item `multi_match` when it was read on several elements or is the
covering family's own selector. `build_update(drift, inventory, used, allow_removal=...)`
is pure: per measured page, `unstable` candidates are set aside (`fragile`) - the generator's own, and under `--compare` every new element whose selector the second load counts on more than one node without a `multi_match` declaration (`introspect.matches_several`), and every link selector that also matches a covered link, families included (`introspect.overlaps_a_key`, inside `uncovered_entry`); a
stale key whose name the crawl's `new_elements` also produced is **replaced**
(same key, new selector, the generator's declarations carried by `_declare`)
unless another key holds that selector (then `refused`); else kept when `used`
holds it - `keys_named_in_code()` (every string literal under `code_dirs`, a
parse failure read as quoted tokens - over-wide on purpose) plus
`keys_named_in_open_prs()` (quoted tokens on the added lines of every open
PR's Python files under `code_dirs`, its own proposals skipped; None when the
PRs cannot be read, and then `allow_removal=False` keeps every stale key) - or
it is a `row_family` (a string or a list); else **removed** with
`elements_notes`, `multi_match` and `conditional` entries (`_drop_key`).
Uncovered elements are **added** with their declarations through
`inventory_proposals.refusal_reason()` - the proposals file's rules - up to
`max_additions_per_page`. A page with more than one stale key and a stale share
above `hold_ratio` is held: nothing on it changes.

*P1-4.* **Shared (G14):** `check_inventory_staleness` builds
`owners` - every non-`always` page's live keys (not `removed`, not `planned`) as
`{selector: "<page>.<key>"}` - and passes the other pages' to
`browser.collect_uncovered(shared=)`, which marks their nodes with
`introspect.SHARED_ATTR` after the page's own `COVER_ATTR` marks (first owner
kept). `uncovered_descriptors()` excludes both marks; `shared_descriptors()`
strips the mark and `uncovered_entry()` returns `shared` = `{generated name:
{selector, covered_by}}` (built per descriptor by `build_page_entry`), which
`build_update()` lists as `shared`, never adds. A NEW element whose selector
the crawl reports on every measured page (pages in the report the update may
change, a planned page not live excluded; at least `layout_min_pages`, never
fewer than 2) is a shared section no key covers yet: `layout` lists it once with
its pages, and it is popped from every page's additions - found by the
real-browser run of this change, where a menu link was otherwise added once per
page. **Planned (F-12):**
`diff_page(declared_planned=)` drops planned keys from `missing` and returns
`planned_live` (1 match, or ≥1 for a declared family) and `planned_waiting` (0);
`summarize_drift()` counts both, outside `has_drift`. The crawl reports a
`planned_page` that is unreachable or redirected in `planned_pages_waiting`, not
`unreachable_pages`. Each unreachable page carries its reason in
`unreachable_reasons` (`browser.resolve_selectors(detail=)`: the HTTP status, or
none when navigation failed); `introspect.split_unreachable()` splits them into
gone (404, 410) and not read, and `impact_analysis.drift_seeds()` seeds only the
gone ones - a report with no reasons (older) seeds every one, as before. `build_update()` never treats a key the page declares
`planned` as stale; a `planned_page` with no planned key live is skipped whole
(listed; one with no planned key at all is `refused`); then, after the hold
check, each live planned key is `confirmed` (it leaves `planned`, the list goes
when empty) and `planned_page` is dropped - the page's live elements are added
the same night (L25). **Unlisted pages (L25):** in `--compare`, every
descriptor's `href` per page goes to `introspect.unlisted_paths()`: same-origin,
not an asset / anchor / mail / script link, matching no non-`always` page's url
or `{template}` (`_path_pattern()`), grouped by first segment, at most 20 -
listed in the PR body. Writers of planned entries:
`core.inventory_planned.add_planned_element()` / `add_planned_page()` (the
shared refusal rules; a page needs one element and a free url) behind
`scripts/plan_inventory.py`; readers besides the above: `verify_locators`
(`PLAN`, `LIVE`, `PLANNED PAGE`), `promote_draft.prune()`,
`core.onboarding.planned_checks()`, and Agent 2 -
`inventory_planned.planned_keys_used()` (each `sel("<key>")` of a module whose
`INVENTORY_PAGE` declares it planned) adds *Uses planned elements* to the PR
body and `uses_planned` to the result. `dump_like()` writes the
file in its own format (indent 2, non-ASCII kept, the same final newline or
none), so the diff is the change; the real inventory round-trips byte for
byte. `render_body()` caps each table at 60 rows and the body at 60,000
characters (GitHub's limit is 65,536). `open_or_refresh()` sorts the open PRs on
`branch_prefix`: a body without `[inventory-update] content: <sha256[:12]>`, or
a branch file whose hash differs from it → edited by a person → never touched,
no second proposal, one `kept-edited` comment per new hash; the same hash as
tonight → kept (a duplicate is closed); otherwise closed with a comment
(`RepoHost.close_pull_request`, then `delete_branch` best-effort). A new
proposal gets an unused dated branch `<prefix><date>[-n]` from `main`, so no
deletion is ever needed; a failed write deletes that branch. The script refuses
a report with `pages_checked` 0 or older than `uncovered_max_age_hours`, exits 1
when it must write and the host is unreachable, and prints the body under
`--dry-run` or `shadow_mode`. RepoHost operations only; no model.

**PW1 - a missing page explored live (`core/page_explore.py`,
`scripts/explore_missing_pages.py`, `scripts/resume_explored_story.py`).**
`blocked.post_blocked_once` calls `_request_exploration`: when the workflow
sets `EXPLORE_REQUESTS_FILE` and `page_explore.requested(errors, inventory)`
finds a page the inventory lacks (`pages_missing_from_inventory`, or a plan
reason "not in the app inventory" naming no known page), it appends
`{story, pages, reasons}`. The Agent 2 workflow's next steps install a browser
and run the explorer only when that file exists. Links: every non-templated
inventory page (and `/`), signed in (`find_login_path`, `do_login`), `a[href]`
read in the page; `candidate_links` keeps same-origin paths no
`_path_pattern` matches, drops assets and `explore_never_visit` paths.
`by_name` (the code's page name equals one path's last segment) else
`choose_link` (one `LinkChoice` call; an unlisted path is no answer). The page
is read by running `check_inventory_staleness --inventory <tmp> --page
<name> --compare` on the inventory plus an empty page, and its elements kept
by `inventory_update.build_update(..., allow_removal=False,
max_additions_per_page=explore_max_elements)`; `proposed` adds only that page.
The PR body's first line `[inventory-explore] story: <key> page: <name>` is
what `resume_explored_story` reads on merge to dispatch Agent 2
(`handoff.workflows.agent2_coder`, `story_key`) with the built-in token
(`actions: write` on "Story Done on merge"). `requested` also returns `known_pages` ({page: needs}) from `elements_missing_from_inventory` and `known_page_of` (a reason's "on <page>"); with no page need, `explore_elements` reads each known page with the same check, runs `build_update(used=every key, allow_removal=False, claimed=...)` (claims from `additions_in_open_prs` on the nightly prefix and `claims_in_open_prs` on the heal prefix) and applies only `upd.added` through `with_added`. A new page's `components` come from `components_for` (story Components, else the opening link's words, else the page name); `proposed`/`with_added` add `multi_match_note` / `conditional_note` for a declaration that has none. `page_headings` skips a heading carrying the cover or shared mark or inside header/footer/nav.

**PW2 - a changed selector healed (`core/selector_heal.py`,
`scripts/heal_selectors.py`).** `--plan` reads junit only (`healable`: failed,
retried when `only_after_retry`, not an outage, a `heal_failure_kinds`
diagnosis) and writes the step output `needed` (`core.ci_env`), so the triage job installs
a browser only then. `keys_by_test` maps a test id to its scenario through
`impact_results._test_name` and takes `ScenarioNode.elements`; `narrow` keeps
the keys whose selector the failure quotes. Each page is read with
`check_inventory_staleness --page <page> --compare`; `stale_keys` and
`candidates` (new elements minus `unstable`) come from that report;
`by_name`, else `choose` (one `SelectorChoice` call), then `fits` (family
rules) and `apply` (a selector another key uses is refused). Keys an open PR on
the heal or the nightly prefix changes (`inventory_update.keys_in_open_prs`,
reading each branch's inventory) are not healed again and count as fixed.
`healed_tests` needs every page the test reaches read and every stale key it
reaches fixed. `reports/heal.json` -> `triage_failures --reports-dir` ->
`defects.triage(healed=...)`, which skips raising or updating a defect for
those tests. `assess` also returns `gone` ({test: [page.key]} - a stale key no
live element was found for; one found but not used - `declined`, from `fits`,
a closed heal or `apply` - is named in `not_healed` with its reason instead),
written to heal.json beside `not_healed`;
`read_findings` -> `defects.triage(live=...)` puts the finding on the test's
defect (`live_check`, dropped on a run without one) and replaces the diagnosis
with `lived_diagnosis` (`GONE_LABEL`) for a `gone` test.
`propose_inventory_update` prints every refused row with its reason. `build_update(pending=...)` keeps such a key in the nightly
update.

**D3 - a production bug gets a regression test (`core/bug_flow.py`).**
`settings()` = `section("bug_flow")` (DEFAULTS off). `widened(issue_type)`
turns a selection of `story_type` into `[story_type, bug_type]` plus the
defects label a bug must not carry; `JiraClient._type_clause` writes it as
`(issuetype = "Story" OR (issuetype = "Bug" AND (labels is EMPTY OR labels !=
"<defects.label>")))` for `find_stories_to_process`, `find_unselected_stories`
and `defects_for_history` - so every scan, watcher, hand-over, the deployment
pending list and the AI metrics see a bug as a story with no caller changed.
`get_story` returns `issue_type` and `done`; `_owner_from_links` accepts every
`owner_types()`. `core/acceptance_coverage`: `_parse_list` (the AC parser),
`heading_pattern`, `parse_section_items(description, heading, stop)`;
`extract_criteria(title, description, issue_type)` returns EXP1..n from
`expected_results` for a bug without an AC list (callers: Agent 1, its impact
and coverage modes, the matrix). Agent 1: `bug_flow.readiness_problem`
(status `not_ready`, `bug: True`, `NEEDS_A_PERSON_WHY["not_ready_bug"]`),
`prompt_block` (`prompts/agent1_bug_report.md` with `{steps}`, `{expected}`,
`{actual}`) before the story text, `mark_pending` after the labels (pending
label + one `[bug-flow]` comment; not when done, deployed, pending, or
`deployment` off). `scripts/close_merged_story`: `merged_note` instead of
`move_card_on_merge` for a bug (one comment, said once). The D1 triage needs
nothing new: `issues_for_report` lists a bug's `links`, which include the test
cases it owns, so `covering_defect` finds the bug itself. Unit tests turn the
flow off unless marked `gates_on` (`tests/unit/conftest.py`).

**C3 - the prompt regression set (`scripts/prompt_regression.py`,
`.github/workflows/prompt_regression.yml`).** `agents_for(changed, triggers)`
(path prefixes) -> `--plan` writes the step output `agents=` (`core.ci_env`). One step per
agent, each with that agent's model (`LLM_MODEL_LIGHT` for Agent 1), each
`continue-on-error` and writing `reports/prompt_regression_<agent>.md`:
`replay_agent1` -> `agent1_analyst.run(key, dry_run=True, replay=True)`
(`existing_scenario_titles(own_keys=..., owner=...)` leaves the story's own
scenarios out; the result carries `criteria`, `titles`, `coverage`; a
`DraftRejected` is a failed replay); `replay_agent2` -> `agent2_coder.run(key,
dry_run=True, is_regenerate=True)` (status `code_generated_dry_run`, empty
`not_automated`; a `GateFailure`'s first error is reported); `replay_agent3` ->
`agent3_reviewer.run(pr, dry_run=True)` (verdict vs `approve` /
`request_changes`). `replay` isolates each; `reset_usage` between. The report
step (`always()`) joins the sections under `## Prompt regression (C3)`, PATCHes
the comment that starts with it (else POSTs one) and exits 1 on any failed
replay step. `agents.agent1_analyst` aliases itself when `__main__`.

## 19. Change stories in Agents 1, 2 and 5

- **Agent 1 — `agents/agent1_impact.py`.** `run_impact_aware()` runs instead of the normal draft when the story has approved impacted cases. One `ImpactAwareDraft` call (`prompts/agent1_impact_aware.md`); `validate_draft()` requires every approved key revised exactly once, no new case repeating a revised case or an existing scenario, and every acceptance criterion covered (`coverage_problems()`, §4: revisions cited by key, new cases by title, an unchanged existing scenario by title only for a criterion without an obligation), and flags a revision near an existing scenario (`PURPOSE_KEPT`). A snapshot comment holds each old text and the old/new hashes before `update_test_case`. Labels: `ai-processed`, `impact-applied` on; `ai-ready` off. Re-running is safe.
- **Agent 2 — `agents/agent2_impact.py`.** `splice_owner_files()` splices each revised scenario into its owner's feature (marker placed below the tags), removes retired ones (their marker and block, not commented out), and regenerates only the step functions the owner file is missing via `_splice_step_defs_incremental()`, which receives this run's page objects (`batch_files`), checks method resolution and corrects once with the validator's words. After the splice, every step function the revisions and retirements left unused is commented out (`comment_out_step_defs_unused_by()`, the unused-step check's own rule, applied deterministically), and files the cleanup changed are committed. Before generation, `drop_owner_files()` removes the owners' feature and step-definition files from the plan, and `validate_paths_against_policy()` rejects them, both from one definition (`protected_paths()`): those files change only by splicing. A test case whose expected result states an absence gets it named in `_generate_single_scenario()`'s prompt and one corrected retry if the scenario drops it. Model calls on top of the normal run: 1 per revised scenario (`_generate_single_scenario()`, +1 when that retry is needed), plus at most 1 per owner step file (0 when its existing step functions already cover the revision).
- **Agent 5.** `post_owner_results()` and `record_prediction_outcome()` (§8).

## 20. The Protocols — Tracker, RepoHost and ModelProvider

`integrations/tracker.py` declares `Tracker` (23 members, including
`project_key`) and `integrations/repo_host.py` declares `RepoHost` (22). Agents
receive an adapter from `get_tracker()` / `get_repo_host()` (new ones are added with `register_adapter()`) and never import Jira
or GitHub directly. `tests/unit/test_pipeline_tool_agnostic.py` runs the agents'
real `run()` functions against an in-memory tracker that has no JQL and no issue
types; `scripts/onboarding_check.py` checks a new adapter declares every
operation.

Text is Markdown. Every comment, description, Impact Review table and JSON
data block the framework stores is written in Markdown and passed through
`integrations.tracker.tracker_text()` (or `add_markdown_comment()`), which
calls the adapter's optional `render_markdown`: the Jira adapter renders wiki
markup (`||header||` rows, `{code:json}` blocks), a tracker that takes Markdown
stores it as written. The readers accept both forms (`core/json_block.py`,
`core/impact_review.py`), so data stored before this change still reads back.
`test_no_tracker_markup_is_written_outside_the_adapters` fails the build when
a tracker's markup is written anywhere but an adapter, and
`test_agent0_impact_review_round_trips_on_a_markdown_tracker` runs Agent 0's
review, repeat check and hand-over on a tracker without `render_markdown`.

The CI run is read the same way: `core/ci_env.py` maps the run's facts and
outputs for GitHub Actions, GitLab CI, Azure Pipelines and Jenkins, and the
adapters declare the variables they read (`required_env`), how to link an
issue or a pull request, and - for the host - a dependency-free module for the
steps that run before the dependencies are installed
(`integrations/github_rest.py`). `test_repo_host_abstraction.py` fails the
build on a CI variable, a CI log command or a host's API named anywhere else.

The model API sits behind `ModelProvider` (`integrations/model_provider.py`):
`chat_model(model=, temperature=, max_tokens=, max_retries=, timeout=)`
returns a LangChain chat model and `is_transient(exc)` says whether an error is
the provider's outage. `get_provider()` builds the one config.yaml names
(`model_provider.type`; the built-in `openai_compatible`, or a project's own
registered by `register_provider()` from `model_provider.adapter_module`), and
the provider declares the variables it reads and which are credentials - what
the agents check, `.github/actions/model-settings` hands a job, the job
runner's `llm` role carries and redaction removes. The project check verifies
it like the other two (`scripts/onboarding_check.py`), and
`tests/unit/test_model_provider.py` fails the build on a workflow that names a
provider's settings or a model.

## Closing notes

This framework is the result of iterative refinement against real production LLM output — initially Gemini 2.5 Pro, later a model behind an OpenAI-compatible gateway (the provider swap needed zero agent-code changes). Versions v12 through v18 each fixed a specific LLM failure mode observed in production:

- v12 — JSON parsing brittleness in Stage 1 (Pydantic mode introduced)
- v12e — backtick-fence normalization
- v13/v14 — step coverage validator + repair loop
- v15 — cross-file step reuse (validator was too strict)
- v17 — type contract awareness + locator discipline
- v18 — BasePage helpers + exact phrase matching + parsers.parse quote handling
- May 13 — orphan code cleanup for ai-update AND ai-regenerate

Each was a real production failure, debugged from CI logs, fixed at the prompt or validator level. The unit suite is the regression net. The Pydantic schemas are the type contract. The two-stage LLM call with cross-file context injection is the central engineering decision.

If someone asks you "why is this framework production-grade rather than a demo," the answer is: every line was added because something went wrong, and the test that proves it works is checked in alongside it.