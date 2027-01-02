# Reusing this framework for a different project

## Package layout

    agents/         the agents with Python code (0, 1, 2, 3, 5 - Agent 4
                    is the runner workflow) - the pipeline itself
    core/           shared infrastructure (LLM client, schemas, config,
                    usage ledger, board status, Agent 0's impact modules)
    integrations/   tool adapters + the Protocols they satisfy
                    (tracker/jira_client, repo_host/github_client)
    validators/     static checks on LLM-generated code

Porting to a new tool means adding ONE file under `integrations/` and changing
one line in `config/config.yaml`. Nothing in `agents/` changes. A tool whose
issue ids are not `PROJ-123` (GitHub issues `#12`, Azure Boards `12345`) also
sets `tracker.key_pattern`: every branch name, scenario marker, coverage map,
report and script reads keys through `integrations.tracker.key_regex()`. The
scenario marker's label (`# JIRA: <KEY> (hash: ...)`) is `tracker.marker_label`;
markers already written with JIRA are still read after it changes.

## Where the new application's project lives

| Where | How | When |
|---|---|---|
| Its own repository | Start from `templates/client/` (its README): the project's files only, a framework release checked out at `.qa-framework/` on `PYTHONPATH`, `QA_PROJECT_ROOT` at the project, the runtime files and the framework's own pipeline (its workflows and actions: Agents 0 to 5, the hand-off, the sweeper, the health checks) synced by `scripts/client_sync.py` | The application's team owns its tests and takes framework releases on its own schedule ([UPGRADING.md](./UPGRADING.md)) |
| A folder of this repository (`examples/<app>/`, e.g. `examples/todomvc/`) | Copy `templates/client/` into the folder, run `python -m scripts.client_sync --root examples/<app>`, give its stories a label (`tracker.scope.labels`) and add the label to the root config's `tracker.scope.excluded_labels`; start Agents 1 and 2 and *Inventory draft* with the folder as `project` - pull requests find their project by their files | Several applications share one framework checkout and its agent workflows |
| This repository's root | Replace this project's files (the changes below) | One application at a time |

The changes below are the same in all three; make them in the project's files.

> **Verification status (22 Oct 2026):** the full unit suite
> passes (~3,000 offline tests). Deployed: v17/v18 prompt hardening, orphan
> cleanup (`ai-update` AND `ai-regenerate`), dynamic sprint scoping
> (`sprint: "auto"` via JIRA_BOARD_ID), end-to-end LLM token & cost
> instrumentation, module-wise app context (`prompts/app_context/`), inventory
> JSON minification, duplicate step-definition guard, per-story ledger reset
> marker, light-model routing (`LLM_MODEL_LIGHT` for Agents 1 and 5 and a few
> single light calls), the
> 32-check validator gate, acceptance-criteria coverage (every criterion mapped
> to the test that verifies it), board automation, and **Agent 0** (impact analysis,
> Impact Review, hand-over, context update, reconcile), protection for stories
> in flight at the same time (Agent 2 waits on open PRs; Agent 4's browser runs
> take turns) and a pull-request gate that skips the browser when only prompts,
> docs or Markdown change. Framework code, agent
> prompts and unit-test logic carry no application-specific references.

This guide explains exactly what to change to point this framework at a different application (e.g., banking app, CMS, internal portal, anything with a web UI testable by Playwright + pytest-bdd).

The framework's design principle is: **agent code never changes between projects. Only config, prompts/app_context, app inventory, and reference files change.**

---

## What stays the same (NEVER touch when reusing)

These files contain zero project-specific knowledge. Reuse as-is:

### Agents (the orchestration brains)
- `agents/agent0_impact.py` — change story → affected tests, Impact Review (Agent 0)
- `agents/agent1_analyst.py` — Jira → Test Cases; `agents/agent1_impact.py` — revise approved tests; `agents/agent1_coverage.py` — map existing test cases to their story's acceptance criteria
- `agents/agent2_coder.py` — Test Cases → Playwright code + PR; `agents/agent2_impact.py` — change-story splice; `agents/agent2_coverage.py` — every approved test case covered or named (`ai-incomplete`); `agents/agent2_review_fix.py` — fixes what a PR's reviewer asks for
- `agents/agent3_reviewer.py` — PR review
- `agents/agent5_reporter.py` — results and cost to Jira; scores Agent 0
- `core/impact_*.py`, `core/context_update.py`, `core/json_block.py` — Agent 0's graph, analysis, review, hand-over, reconcile, context update
- `core/inventory_update.py`, `scripts/propose_inventory_update.py` — the nightly inventory-update PR from the drift report (no app names; settings `agents.agent0_impact.inventory_update`)
- `core/inventory_planned.py`, `scripts/plan_inventory.py` — planned inventory entries (an element or a page from the design, before deployment); confirmed by the nightly update once live
- `core/board_status.py`, `core/test_case_rules.py`, `core/failure_diagnosis.py`, `core/allure_*.py`
- `core/in_flight.py` (stories in flight), `core/test_runtime.py` (what a test reads), `scripts/e2e_turn.py` (browser runs take turns)
- `validators/orphan_cleanup.py` — dead-code detection (purely AST + Gherkin)
- `core/app_context.py` — loads app_under_test from config
- `integrations/tracker.py`, `integrations/repo_host.py` — the Protocols
- `integrations/github_client.py` — GitHub adapter
- `integrations/jira_client.py`, `integrations/jira_markup.py` — Jira adapter
- `core/llm_client.py` — provider-agnostic LLM wrapper (OpenAI-compatible) + token/cost tracking
- `core/usage_ledger.py` — per-story LLM cost ledger (Jira comments) — fully app-agnostic
- `validators/gherkin_analyzer.py` — Gherkin / step-def matching primitives (renamed from test_inventory.py)
- `validators/import_validator.py`, `validators/method_resolution_validator.py`, `validators/page_object_contract.py` — generic validators
- `core/schemas.py` — Pydantic models
- `tests/conftest.py`, `tests/step_defs/conftest.py` — browser lifecycle, auto-registered page-object fixtures, role-based `credentials` (see Change 5)

### Agent prompts (templated, read app info from config at runtime)
- `prompts/agent0_seeds.md`, `prompts/agent0_adjudicate.md`, `prompts/agent0_wording.md`, `prompts/agent0_context_notes.md`, `prompts/agent0_context_additions.md`
- `prompts/agent1_analyst.md`, `prompts/agent1_impact_aware.md`
- `prompts/agent2_coder_plan.md`
- `prompts/agent2_coder_generate.md` — all generation rules + BasePage helpers section
- `prompts/agent2_review_triage.md` — Agent 2's review fix: fix / decline / no_change per review comment
- `prompts/agent3_reviewer.md`
- `prompts/agent5_reporter.md`

### Universal page-object helpers
- `pages/base_page.py` — 86 generic Playwright-native helpers. Universal across projects.

### Unit tests (the test suite is project-agnostic)
- everything under `tests/unit/` (~5,500 offline tests) — synthetic fixtures (banking, CMS, a fake tracker and repo host), for example:
- `tests/unit/test_orphan_cleanup.py` — uses banking + CMS fixtures
- `tests/unit/test_pipeline_tool_agnostic.py` — the pipeline against an in-memory tracker
- `tests/unit/test_validators.py` — a fixture uses "Admin" as a generic role placeholder, not tied to any app

### Infrastructure
- `.github/workflows/*.yml` — all eleven workflows
- `requirements.txt` and `requirements.lock` (compiled from it with hashes; SECURITY.md)
- `pytest.ini`
- `config/__init__.py`, `config/paths.py`

---

## What you MUST change (project-specific touch points)

There are **6 changes** for a new project, plus an optional seventh (Agent 0) and an eighth for operations (health issue, defects, budgets). They are ranked by criticality.

**Check them in one command (P2-16).** `python -m scripts.setup` (or `python -m scripts.qa setup`)
lists everything the agents need, each line OK, WARN or FAIL with what to do:
the project (the onboarding check below), every secret and variable the
workflows read - set, and on the right tab -, the agents' identity (GitHub App,
else `GH_PAT`), the repository labels people add (`raise-defect`,
`full-suite`), the tracker's credentials and every issue type and link type
config.yaml names, and the inventory. It changes nothing unless asked:
`--apply` creates the missing repository labels; `--crawl` drafts an inventory
when there is none (a draft beside it, for review). It never sets a secret and
never creates a tracker issue type or link type - those are an admin's.
A token can rarely list a repository's secrets, so on GitHub run **Actions ->
Setup check** (`.github/workflows/setup.yml`): the step is told only whether
each setting is set, never its value.

### Change 1 — `config/config.yaml` (MANDATORY)

Edit the `app_under_test` block. Example for a banking app:

```yaml
app_under_test:
  name: "AcmeBank"
  base_url: "https://bank.acme.example.com"
  inventory_file: "app_inventory/acmebank.json"

  # The application health check: pages the application cannot work without
  # (fixed URL, no login) and inventory elements ALWAYS shown on them. Without
  # it only the base URL's status is checked, which cannot tell a page served
  # without its content from a working one. See GUIDE.md, Agent 4.
  health_check:
    - page: home
      elements: [main_logo]
    - page: login
      elements: [username_input]

  reference_files:
    feature: "features/login.feature"
    step_def: "tests/step_defs/test_login.py"
    page_object: "pages/login_page.py"

  reserved_paths:
    - "features/login.feature"
    - "tests/step_defs/test_login.py"
    - "pages/login_page.py"
    - "pages/base_page.py"        # universal helpers — never edited by an agent

  # Every page object already committed under pages/ is extendable
  # automatically (new methods only, none removed). List a file here only for
  # something the automatic rule cannot see - see GUIDE.md, "extendable_paths".
  extendable_paths: []
  auto_extend_page_objects: true
```

`app_under_test.base_url` is the only base URL: the tests, the agents and the
application check all read it (a `BASE_URL` environment variable overrides it
for one run). An older config's top-level `base_url:` is read only when
`app_under_test.base_url` is missing - delete it.

Login roles are NOT in `config.yaml`: rename the `APP_USER_<ROLE>` variables in
`.env` and GitHub Secrets to the new app's roles (Change 5).

> **⚠️ Credentials — read before onboarding a REAL application.**
>
> A public demo app's credentials are often safe to commit - they are

> printed on the app's own login page and guard nothing. **Real application credentials are not.** Putting them in
> `config.yaml` or any file under `prompts/app_context/` means they are:
>
> 1. **Committed to Git permanently** — deleting the line later does not remove it
>    from history; that needs a history rewrite.
> 2. **Sent to the LLM on every Agent 1 call** — the `app_context/` modules are
>    injected into the prompt. Most client security policies prohibit exactly this.
>
> **The pattern the framework uses — keep the knowledge, move the secret:**
>
> ```bash
> # .env (gitignored) and GitHub Secrets — one username per ROLE
> APP_USER_ADMIN=admin_user
> APP_USER_LOCKED=locked_user
> APP_PASSWORD=...            # shared, or APP_PASSWORD_<ROLE> per role
> ```
>
> ```markdown
> <!-- prompts/app_context/login.md — behavioural knowledge, no secrets -->
> | Role | Notes |
> |---|---|
> | `admin`  | Full permissions; can approve |
> | `locked` | Receives lockout error on login |
> ```
>
> Features log in by role (`When I log in as "admin"`); the `credentials`
> fixture in `tests/step_defs/conftest.py` reads `APP_USER_ADMIN` and the
> password at runtime. Nothing secret is in a committed file or a prompt.
>
> Agent 1 still learns everything it needs — *that* a locked user exists and *what*
> happens when it logs in — which is what drives good test-case design. It never
> needs to know the password.
>
> **The same rule applies to any other secret** that might drift into these files:
> API keys, DB connection strings, tokens. Behavioural knowledge in the prompt;
> secrets in the environment.

The `agents:` section (label selection rules, completion labels) **stays exactly the same**. The Jira label workflow is universal. Two exceptions: set `agents.agent0_impact.enabled: false` until Change 7, and check the column names under `status_workflow` match your board. The operational blocks (`pipeline_health`, `flaky_tests`, `defects`, `budget`) are Change 8.

### Change 2 — `app_inventory/<your_app>.json` (MANDATORY)

Delete the previous app's inventory. Create a new JSON file describing your app's pages, selectors, and methods. See [INVENTORY.md](./INVENTORY.md) for the schema.

Agents 2 and 3 read it for every page and selector; an element missing here is an element Agent 2 cannot use. (The methods a page object exposes are read from the page objects themselves, by AST - not from this file.)

**Bootstrap it, don't start from scratch.** The `scripts/generate_inventory.py` tool crawls your live app and emits a first-draft inventory with selectors already ranked and page objects guessed:

```bash
# Crawl the app configured in config.yaml, logging in via env credentials:
INVENTORY_USER="$APP_USER" INVENTORY_PASS="$APP_PASS" \
  python -m scripts.generate_inventory --crawl --max-pages 20 \
  --output app_inventory/<your_app>.draft.json
```

The tool is **fully app-agnostic**. Two knobs matter for a new app:

- `--test-attrs` — the test-id attributes it prefers/tracks. Defaults cover the common conventions (`data-test, data-testid, data-test-id, data-qa, data-cy, data-automation-id, data-tid`). If your app uses something else, pass it: `--test-attrs data-cy,data-qa`.
- Login — fields are auto-detected by input type. If the form is unusual (SSO, multi-step), override with `--login-url`, `--username-selector`, `--password-selector`, `--submit-selector`, or skip with `--no-login` for public pages.

The draft fills only what a machine can know (url, ranked selectors, page-object guess) and leaves `elements_notes`, `key_methods`, page-level `errors`, and `components` as **visible stubs** — a crawler can't infer behaviour, intended API, or exact error strings, so **always hand-review before committing**.

**Complex locators are handled.** The generator captures native controls *and* custom widgets that carry an interactive ARIA role, `tabindex`, or `contenteditable` (React-Select, MUI, toggles, etc.), giving them a churn-proof `role=combobox[name='…']` locator; it walks **iframes** (emitting `iframe#x >>> [selector]`, which means `page.frame_locator('iframe#x').locator(...)`); and it pierces **open shadow DOM**. Anything it can only reach via a fragile css fallback is listed under a page's `_unstable_selectors` so you know to add a `data-test`. What stays manual: un-accessible custom controls (a plain `<div onClick>` with no role/test-id), per-row list/table item locators (capture the container + a parametrized locator), and elements the app gives no stable hook for.

### Change 3 — `prompts/app_context/` module folder (MANDATORY)

These files ARE NOT templates — they're injected verbatim into Agent 1's prompt.
As of Phase 2 (backlog 2.1), app context is split into a **module folder** so a
large app only injects the modules relevant to the story being processed:

```
prompts/app_context/
  core.md          # ALWAYS injected — app name, base URL, global conventions
  login.md         # injected when the story's Jira Component == "Login"
  <component>.md   # one file per Jira Component (e.g. cart.md, checkout.md)
```

**How selection works** (`core/app_context.py :: select_note_modules` - one rule for Agent 1's draft and Agent 0's context update):

- `core.md` is injected on every run.
- For each Jira Component on the story, the matching `<component>.md` is added.
  Every agent resolves a story's Components the same way
  (`core/app_context.py :: resolve_component_names`): first against the module
  names, then against the inventory pages' `components`, ignoring letter case,
  spaces, hyphens and singular/plural (`"User Management"` and `"user-managements"`
  map to `user_management.md`). One clearly closest misspelling (`"User Managment"`)
  is read as that name; a name close to two names, or merely close to one (`Card`
  beside `Cart`), is not guessed. A synonym no rule can find goes in
  `components.aliases` in config.yaml (`Billing: "Invoices"`). Every correction is
  reported on the context-update, notes-addition and exploration pull requests -
  rename the Component in Jira. A notes file or an inventory page is only ever
  named as the project spells it, never by a misspelt Component.
- A story with **no** components is scoped by the inventory pages and notes
  modules its own text names, plus the start page (X11,
  `components.from_story_text`, on by default); one that names none — or a
  component with **no** matching file — injects **ALL** modules. This is a safe
  default that never silently drops context. Name your inventory pages and
  Components the way your stories speak of them, so a story's text finds them. (A Login-tagged story injects ~49% fewer app-context tokens than the
  old single file.)
- **Keep each module small.** Every selected module goes into the prompt;
  `agents.agent0_impact.context_update.module_budget_chars` (8000) is the
  budget the unit suite and the onboarding check enforce. Shared facts belong
  in `core.md` once, not repeated per module.
- **Backward compatible:** if the `prompts/app_context/` folder does not exist,
  the loader falls back to a single `prompts/app_context.md` file. You can start
  with one file and split into modules later.

Fill each module with your app's:

- Known test users / accounts and what each does
- Known error messages (exact wording, used in expected results)
- Page flow / URL structure
- Domain-specific notes the LLM needs

Name each module file to match a Jira Component on your project (and the
inventory pages' `components`) so selection works; a slip in either is reported,
not silently copied. Put anything global (app name, base URL, cross-cutting rules) in `core.md`.

### Change 4 — Author ONE reference test (MANDATORY)

The framework's quality depends on one excellent hand-written reference test. Agent 2 mimics its style; Agent 3 compares new code against it. The reference is THREE files:

- `features/<reference>.feature` — Gherkin example
- `tests/step_defs/test_<reference>.py` — step definitions example
- `pages/<reference>_page.py` — page object example

Make this test:
- A typical user flow for your app (not an edge case)
- Self-contained (no shared state with other tests)
- Clean Gherkin (Given/When/Then with no awkward phrasing)
- Step defs that show `parsers.re` usage for quoted values (see Change 5 — **not** `parsers.parse`)
- At least ONE step defined locally in the paired module, so the reference
  demonstrates how to write a step — not just how to bind scenarios

This is the only file the LLM "studies" before generating code. Quality matters here more than anywhere else.

### Change 5 — Login roles and `.env` (MANDATORY if the app has a login)

`tests/step_defs/conftest.py` is **app-agnostic and reused unchanged** — do not
rewrite it. It holds fixtures only:

- **One fixture per page object, registered automatically.** Every `BasePage`
  subclass in `pages/` becomes a fixture named after its class
  (`SearchResultsPage` → `search_results_page`). A new page object needs no
  conftest edit.
- **`credentials`** resolves a login ROLE to a username and password from the
  environment: role `"admin"` → `APP_USER_ADMIN`, and `APP_PASSWORD_ADMIN`,
  else `APP_PASSWORD`. Features log in by role (`When I log in as "admin"`),
  never with a literal credential.
- `run_id` / `unique_username` for data a run creates on a shared application.

So the per-app work is in the environment, not in Python: define one
`APP_USER_<ROLE>` per role (and `APP_PASSWORD` or `APP_PASSWORD_<ROLE>`) in
`.env` locally and in GitHub Secrets for CI, and describe what each role can do
in `prompts/app_context/`. A project in its own repository also lists the roles
in `test_run.login_roles` (config.yaml) and runs `sync`: its workflows are
handed the secrets of those roles by name, and no other secret.

#### Step definitions are self-contained

pytest-bdd implements step definitions as **pytest fixtures**, which are
**module-scoped**: a step defined in `tests/step_defs/test_login.py` is not
visible to another step-def module. Every generated step-def module therefore
declares **every** step its own feature uses — even when another module already
declares the same text. That duplication is safe (each module resolves its own
copy); the duplicate-step guard flags only the same phrase twice in ONE file,
where the second silently shadows the first. Since #190 a phrase another
feature already defines must also assert no more than that definition does.

The two conftest files split along the engine/app boundary, and both are
reused unchanged:

| | `tests/conftest.py` | `tests/step_defs/conftest.py` |
|---|---|---|
| **Contains** | `browser`, `page`, `base_url`, `config`, failure-evidence capture | auto-registered page-object fixtures, `credentials`, `run_id` |
| **Concern** | Playwright lifecycle & CI plumbing | the page objects and login roles of whatever app is configured |
| **Scope** | everything under `tests/` | `tests/step_defs/` and below |

Two rules still apply to the reference step definitions you write in Change 4:

1. **`parsers.re`, not `parsers.parse`, for quoted values.** Validation
   scenarios pass empty values (`When I log in with username "" and password ""`).
   The `parse` library's default placeholder requires at least one character, so
   `parsers.parse` fails at runtime with `StepDefinitionNotFoundError` even
   though the decorator looks correct. `parsers.re(r'... "(?P<u>[^"]*)" ...')`
   matches both `"alice"` and `""`.
2. **Keep each decorator pattern on ONE single-quoted line.** The step-coverage
   validator reads a decorator from its first quote to its last, so a pattern
   split across lines by implicit string concatenation stops matching.

### Change 6 - Clean up the previous app's leftovers (RECOMMENDED)



Delete:

- the previous reference trio: `features/<old>.feature`,

  `tests/step_defs/test_<old>.py`, `pages/<old>_page.py`

- every other `pages/*_page.py` belonging to the old app

- `app_inventory/<old-app>.json` (after creating yours)

- every module under `prompts/app_context/` except your own - they

  describe the OLD app's behaviour and will mislead Agent 1 if left.

- the previous app's `APP_USER_<ROLE>` variables in `.env` and GitHub Secrets

### Change 7 - Turn on Agent 0 (OPTIONAL)

Agent 0 needs two things from the new application before it can trace a change
to tests: `components` on every inventory page, and a `# JIRA:` marker above every
scenario (`python -m scripts.backfill_markers` adds missing ones). Then:

1. `python -m scripts.onboarding_check` — readiness: config.yaml against the framework's schema (a misspelt or mistyped key fails), layout, inventory, markers, adapters
2. `enabled: true`, `shadow_mode: true` — reports only, scored by Agent 5
3. `shadow_mode: false` once the shadow reports are trusted — Impact Reviews go live

Details: [Attaching Agent 0 to another application](#attaching-agent-0-to-another-application).

### Change 8 - Operations: health issue, defects, budgets (RECOMMENDED)

Nothing here names the application; check that the tracker matches:

1. `pipeline_health.issue_type` (Task) and `defects.issue_type` (Bug) exist in the
   project, and `defects.open_statuses` are its board columns before done.
2. Set the `LLM_PRICE_INPUT_PER_1M` / `LLM_PRICE_OUTPUT_PER_1M` variables - without
   them no spend budget is enforced. Start `budget.per_story_usd` and
   `per_day_usd` from the costs Agent 5 reports for the first stories; raise them
   as the repository grows.
3. Run *Pipeline health* once by hand, so its issue exists, and have the team
   **watch** it.
4. The nightly run (`agent4_runner.yml`, 03:10 IST) runs the whole suite on
   `main`; move the cron outside the new application's business hours if
   needed.
5. Defect traceability: check that the tracker has the link types
   `tracker.link_types.defect_of` (default Blocks) and `defect_story` (default
   Relates) name, and map each reserved reference feature file to its story in
   `defects.trace_owners` - those files must not carry `# JIRA:` markers, so
   nothing else traces their tests (create a story for them if none exists).
6. Set `app_under_test.health_check` (Change 1). After a run with failures
   Agent 4 checks those pages, waiting up to `app_health.wait_minutes`: an
   application not up makes every failure an outage (no defect); otherwise
   every failure is run again, and only a test failing twice becomes a defect
   (`defects.only_after_retry`).
7. Hand-off (`handoff`): Agent 0 starts Agent 1, Agents 1 and 2 start
   themselves again while stories wait - GitHub drops most scheduled runs of a
   quiet repository. `handoff.workflows` names the workflow files; keep them if
   the workflows keep their names. Optionally add the tracker rule that starts
   Agent 2 on approval (GUIDE, "Hand-off between agents"). A repo host adapter
   other than GitHub needs the optional `dispatch_workflow` capability, or the
   schedules alone run the agents.

A tracker adapter other than Jira needs the optional capabilities
(`create_issue`, issue properties, `check_access` - `integrations/tracker.py`)
for these features; without them the features say so once in the log and stay
off, and nothing else changes.

The story's model-cost ledger (F-31) also uses issue properties, plus
`update_comment` (and `properties` to read them in one request): with them a
story shows one cost comment per attempt, edited in place; without them it
keeps the original `[LLM-USAGE]` comment per run and Agent 5's table - nothing
to configure either way. `usage_ledger.store: comments` chooses the original on
purpose. The bot account needs to edit its own comments; switching the edit
notification off needs a (project) administrator, and without it the edit
notifies.

---

### Change 9 - The agents' own identity on the repository (RECOMMENDED)

Set up the agents' GitHub App before the first story (GUIDE →
*Agent identity*): the variable `GH_APP_CLIENT_ID` and the secret
`GH_APP_PRIVATE_KEY`, the App installed on the new repository and on its branch
ruleset's bypass list. Without it the agents write with `GH_PAT` - as that
person, who then cannot request changes on or approve the agents' pull
requests. One App can serve several repositories: install it on each.

### Change 10 - Reports on GitHub Pages (OPTIONAL)

Settings -> Pages -> Source: *GitHub Actions*; the *Reports* workflow then
publishes the dashboard, traceability matrix, PDF summary and Allure report
after each run on the default branch (GUIDE -> *Reports*). Map your own tags to
a severity in `reporting.severity_by_tag`. The store branch
(`reporting.store_branch`) must be writable by the agents' identity: add it to
the branch rules the way the agents' other branches are. A test run on a
person's machine gets the same pages with `python -m scripts.local_report`;
`python -m scripts.pull_reports --to <folder>` keeps a copy of the published
ones in a folder. A repository without Pages (private, on GitHub's free plan)
skips this change: the pages are built and kept on the store branch
(`latest/`) all the same, and `pull_reports` reads them from there.

**Stories whose test cases already exist.** A project that adopts the
framework with test cases already written has no coverage maps, so the
traceability matrix cannot say which test case verifies which acceptance
criterion. Once the scenarios carry their `# JIRA:` markers, run the
*Agent 1 - Map acceptance coverage* workflow with `all` ticked (try
`dry_run` first): every story whose test cases are in the suite gets its map,
criteria nothing verifies are listed as gaps, and nothing is drafted or
changed. It maps `coverage_map.max_stories_per_run` stories a run (10); run it
again until it reports none left. New stories get their map from Agent 1 when
it drafts them.

### The agents' identity on another repository host

The agents never see how their token was made: `RepoHost` (GitHub today) reads
one token, and the CI job decides whose it is. Moving to another host means a
new `RepoHost` adapter - needed anyway - and that host's bot identity in the
job's set-up step instead of `.github/actions/agent-identity`:

| Host | The agents' identity | A person then can | What triggers the review fix |
|---|---|---|---|
| GitHub | A GitHub App's installation token (per job) | Request changes, approve, be required to approve | `pull_request_review` (changes requested) and `issue_comment` (`/fix`) start the workflow directly |
| GitLab | A project or group access token (GitLab creates a bot user for it) | Request changes, approve, approval rules | GitLab CI does not start a pipeline on a review or note: a webhook (merge request / note events) calls the pipeline trigger API |
| Azure DevOps | A service principal (or the project's build service account) | Vote *Wait for author* / *Reject* / *Approve*; branch policies | Azure Pipelines does not start on a PR comment or vote: a service hook (pull request commented on / updated) queues the pipeline |
| Bitbucket | A repository or workspace access token | Request changes, approve, merge checks | A webhook (pull request comment / changes requested) starts the pipeline |

What carries over unchanged: every agent, the `/fix` command, the review fix's
logic (read the review's comments, fix, reply in each thread, one summary) and
its rule that a bot never starts it - map "changes requested" to the host's
vote, and "is a bot" to its bot-user flag, in the trigger.

---

## Another tracker, repository host or model provider

A golden rule keeps this possible: nothing outside `integrations/` names a
tool - no query language, no API call, no markup. The agents and `core/` talk
to the `Tracker`, `RepoHost` and `ModelProvider` Protocols; the build fails
when something bypasses them (`tests/unit/test_tracker_abstraction.py`,
`tests/unit/test_repo_host_abstraction.py`, `tests/unit/test_model_provider.py`).

### Another tracker (Azure Boards, Linear, YouTrack, ...)

1. Write an adapter: a class with every operation of `Tracker`
   (`integrations/tracker.py`), with the Protocol's exact signatures - the
   build checks them. `get_story`, `get_comments` and `get_subtasks` return
   text as Markdown or plain text: a tracker that stores HTML or a rich-text
   document converts it in the adapter; the framework never parses HTML.
2. Register it from a module of YOUR project and name that module in
   `config/config.yaml` - `tracker.adapter_module: "adapters/<name>.py"` (a
   path from the project root) or a dotted name. The framework imports it
   before it looks the tracker up (`integrations/project_adapters.py`), so a
   project that consumes a release or the container image (the project at
   /project) adds a tracker without editing the framework; a module that
   does not load is named in the error. The module calls
   (`register_adapter("<name>", factory, required_env=[...],
   optional_env=[...], issue_url=(variable, template))`) and set
   `tracker.type: "<name>"`; set `tracker.key_pattern` when its issue ids
   are not `PROJ-123`. The variables it declares are what the workflows hand
   the agents (`.github/actions/tracker-settings`: from the repository's
   secrets, else its variables) and what the setup check asks for - no
   workflow names a tracker's settings, so none needs editing, a client
   project's synced copy included.
3. Text the framework writes is Markdown - pipe tables, fenced `json` data
   blocks it reads back. A tracker that renders Markdown needs nothing more;
   one with its own markup adds `render_markdown(markdown) -> str` (Jira's:
   `integrations/jira_markup.py`).
4. Optional capabilities (the list is in `integrations/tracker.py`, OPTIONAL
   CAPABILITIES): each feature that needs one says once in the log that it is
   off when the adapter lacks it; nothing else changes. Issue properties
   (hidden JSON values) carry the cost ledger, flaky-test and spend records;
   `create_issue` the defects and the pipeline health issue.
5. The tracker's own vocabulary is configuration: issue types, link types,
   status names, labels, the scenario marker's label (`tracker.marker_label`)
   (`config/config.yaml`). No message, help text or prompt names a tool
   (`test_no_tool_is_named_*` fails the build), so nothing tells the model or
   a person "Jira" on another tracker.
6. Check it: `python -m scripts.onboarding_check --tracker <name>`, then
   `python -m scripts.setup`.

`tests/unit/test_pipeline_tool_agnostic.py` runs Agents 0, 1, 2 and 5 against
an in-memory tracker with no query language, no issue types and no
`render_markdown` - the shape a new adapter's own test can copy.

### Another repository host (GitLab, Azure Repos, Bitbucket)

1. Write a `RepoHost` adapter (`integrations/repo_host.py`) the same way:
   branches, files, pull requests, comments, reviews, workflow runs and their
   artifacts. Optional capabilities (`dispatch_workflow`, `list_closed_prs`,
   `check_access`, ... - listed in the module) turn their feature off when
   absent, and say so.
2. Register it - from a module of your project named in
   `repo_host.adapter_module`, as for a tracker - with what the framework
   reads without a connection:
   `register_adapter("<name>", factory, required_env=[...], pr_url=(variable,
   template), light_module="<module>")` - the variables every agent checks
   before it starts, how to link a pull request, and a dependency-free module
   with `pr_files`, `branch_archive` (and, if its CI keeps artifacts,
   `list_artifacts`, `active_run_ids`, `delete_artifact`) for the steps that
   run before the dependencies are installed. `integrations/github_rest.py`
   is GitHub's. A tracker adapter registers the same way
   (`required_env`, `issue_url`).
3. Credentials named like one (`*_TOKEN`, `*_PAT`, `*_SECRET`, `*_PASSWORD`,
   `*_API_KEY`, `*_PRIVATE_KEY`) are redacted from every comment, log excerpt
   and support bundle with no change (`core/redaction.py`).
4. The agents' identity on that host: see above. The setup check asks the
   host's dependency-free module (`identity_status(secrets, variables)` and
   the `IDENTITY_SETTINGS` it reads); a module without one is reported as
   "not checked".
5. The runs it lists (`get_workflow_runs`, the light module's
   `pipeline_runs`) carry what started each in the framework's words
   (`core.ci_env.neutral_event`: `manual`, `schedule`, `push`,
   `pull_request`), never the CI system's own.

### Another model provider (Azure OpenAI, Bedrock, Vertex, a local server)

Every model call goes through `core/llm_client.LLMClient`, which asks the
configured provider for its chat model (`integrations/model_provider.py`):

```yaml
model_provider:
  type: "openai_compatible"         # the built-in provider (default)
  default_model: "claude-opus-4-6"  # when LLM_MODEL is not set
  adapter_module: ""                # a project's own provider
```

1. An endpoint that serves the OpenAI `/v1/chat/completions` protocol
   (OpenAI, Azure OpenAI's v1 endpoint, LiteLLM and most gateways and
   self-hosted servers) needs no code: keep `openai_compatible` and set its
   `OPENAI_API_BASE` and `OPENAI_API_KEY`.
2. Another protocol: write a provider with `chat_model(model=,
   temperature=, max_tokens=, max_retries=, timeout=)` returning a LangChain
   chat model, and `is_transient(exc)` (an outage, so the call may go to
   the fallback model), in a module of YOUR project. Its import calls
   `register_provider("<name>", factory, required_env=[...],
   optional_env=[...], credentials=(...))`; name the module in
   `model_provider.adapter_module` and set `model_provider.type`.
3. The variables it declares are what the agents check before they start,
   what the workflows hand the jobs (`.github/actions/model-settings`, from
   the secrets, else the variables), what the job runner gives only to the
   steps of the `llm` role, and what redaction removes - no workflow names
   a provider's settings, so none needs editing.
4. Check it: `python -m scripts.setup` (the provider's settings) and
   `python scripts/smoke_test.py` (one real model call through the provider).

### Another CI system (GitLab CI, Azure Pipelines, Jenkins)

The framework's code reads its run - id, link, commit, pull request, branch -
and hands values to later steps (outputs, environment, the job summary,
annotations, folded log groups) through `core/ci_env.py`, which maps each to
GitHub Actions, GitLab CI, Azure Pipelines and Jenkins. Nothing else reads a
CI system's variables or writes its log commands; the build fails when
something does. On GitLab and Jenkins, which have no channel for step outputs,
set `QA_OUTPUT_FILE` / `QA_ENV_FILE` to a dotenv file the pipeline reads
(GitLab: `artifacts: reports: dotenv`). The names the agents use to find the
pipeline's runs - Agent 3's and Agent 4's pipeline files, the health check's
own, Agent 4's report artifact and file - are `pipelines` in config.yaml
(`files`, `agent4_report`).

Every job's steps - which run, in which order, with which arguments and
credentials - are the framework's: `python -m scripts.qa job <name>`
(`scripts/qa_job.py`, run by `core/job_runner.py`; `qa job --list` names them,
`qa job <name> --plan --event pull_request --input pr_number=7` prints what a
run would do). A pipeline file keeps only what is its CI system's own: the
triggers, the secrets, the checkout, its caches and artifacts. The
`.github/workflows/*.yml` files are GitHub Actions'; a job with something of
GitHub's in the middle (a cache, the application's logins, an artifact) runs
in phases (`--phase`), and the pipeline file decides that step on the job's
outputs (`browser_due`, `logins`, `upload`, ...). A port writes the triggers
and runs the same jobs - `templates/ci/` shows GitLab CI, Azure Pipelines and
Jenkins.

Two more forms serve the steps between jobs, through the repository host's
adapter: `qa job --start-pipeline <name> [--ref main] [--input k=v]` starts
another pipeline (`RepoHost.dispatch_workflow`; the hand-off to Agent 0, the
agents restarting themselves), and `qa job --fetch-artifact <artifact> <file>
--to <path>` takes a file from the newest artifact any run kept
(`get_latest_artifact_file`; Agent 0's scan reads the night's drift report).
And `qa job <name> [--phase p] --names-to-drop` prints the variables a pipeline
must leave out of a phase that runs the pull request's code (KNOWN_LIMITATIONS
L74; the GitLab template starts those phases with `env -u` of them).

What a job reads of its run, the same on every system (`core/ci_env.py`):
what started it (`event_name()`: pull_request, push, schedule, manual,
dispatch, review, comment, deployment), its inputs (`inputs()`: GitHub's
workflow inputs, elsewhere `QA_INPUT_<NAME>` variables), a tracker rule's payload
(`payload()`, elsewhere `QA_PAYLOAD_JSON`), a review or `/fix` comment
(`review_request()`), whether a closed pull request merged (`pr_merged()`).
`QA_EVENT` names the event where a system has no variable for it.

Credentials reach a step by role, never by a tool's name. The pipeline file
hands the job `QA_AGENT_TOKEN` (the agents' identity), `QA_RUN_TOKEN` and
`QA_RUN_REPO` (the run's own token and repository), the model provider's
credentials (`model_provider.credentials()`) and the
application's logins (`APP_USER_*`, `APP_PASSWORD*`); each step gets only the
roles it names (`agent`, `run`, `llm`, `app`), set as the variables the
configured repository host's adapter reads (`repo_host.credentials()`). The
unit gate and the probe hold none; only the browser runs get the logins, and
only after the code-safety check passed. A step without a role sees the
names - never the values - of the model's and the logins' credentials the
job holds (`QA_WITHHELD_SETTINGS`), so the Setup check reports them set on
any CI system without holding them.

The steps GitHub alone could run are repository-host capabilities: starting
another pipeline (`dispatch_workflow`), the newest artifact of a name
(`get_latest_artifact_file`), and for the Reports' results store, how git
signs in (`git_http_auth`), who commits (`git_identity`) and a run's artifact
(`run_artifact_zip`) - so a GitLab or Azure host adapter brings its own. Only
GitHub Actions has run so far (KNOWN_LIMITATIONS L73).

### Delivering the framework as its container image

The image is the framework whole - the agents, Python and its packages, the
browsers, git, Java and the Allure report tool - and needs nothing of this
repository or its registry once a project has it:

- **As a file.** Each release carries `qa-agents-framework-<version>-image.tar.gz`
  and its `.sha256` (Container image workflow, `docker save`), or make one from
  the published image: `docker save <image> | gzip > <file>`. The project runs
  `docker load -i <file>` and pushes it to its own registry.
- **A new project** starts in an empty folder with
  `docker run --rm -v "<folder>:/project" <image> sync --new`: the client
  template, the runtime files, the pipeline and `.framework-version`.
- **The manual** travels with it: this guide, the GUIDE, the inventory
  reference and the user, admin, data-handling, known-limits, legal and
  upgrade notes are at `/opt/qa-framework/docs/` (copy them out with
  `docker run --rm -v "<folder>:/project" --entrypoint cp <image> -r /opt/qa-framework/docs /project/framework-docs`).
- **GitHub Actions:** the repository variable `QA_IMAGE` (the image in the
  project's registry) makes every pipeline job run in it - nothing of the
  framework is checked out and `QA_FRAMEWORK_REPO` is not needed; the job
  refuses an image of another version than `.framework-version` names.
  Unset, a job runs on the runner from a release checkout, as before.
- **Another CI system:** the image as the job's image (`templates/ci/`).
- **Platform:** the image is built for `linux/amd64`, what CI runners use. On
  an arm64 machine (an Apple Silicon Mac, say) Docker runs it under emulation:
  `docker run --platform linux/amd64 ...`.

`templates/client/README.md` (also in the image, `/opt/qa-framework/templates/client/`)
is the project's own guide to all of this.

#### The pipeline map: what each workflow does, for another CI

| Workflow | Starts on | Runs (`qa job ...`) | GitHub's own, to map |
|---|---|---|---|
| `agent0_impact` | by hand, schedule, pull request | `agent0-gate`, `agent0-scan`, `agent0-reconcile`, `agent0-code-change`, `agent0-drift` | the drift report Inventory Health kept (an artifact of that run) |
| `agent1_analyst`, `agent2_coder` | by hand, schedule, a tracker rule (`repository_dispatch`) | `agent1`, `agent2` (`code`, `explore`) | the tracker rule's webhook; the browser cache; `.github/actions/qa-project` and `agent-identity` |
| `agent1_coverage_map`, `inventory_draft`, `setup`, `delete_issues`, `revert_issue_writes` | by hand | `agent1-coverage`, `inventory-draft`, `setup`, `delete-issues`, `revert-writes` | `setup` reads `.github/workflows/` for the settings they need (`SET_<NAME>`) |
| `agent2_review_fix` | a review asking for changes, a `/fix` comment | `agent2-fix` | the review and comment events (other hosts: a webhook, see the identity table above) |
| `agent3-reviewer` | pull request | `agent3` | - |
| `agent4_runner` | pull request, push, schedule, by hand | `agent4-test` (`detect`, `prepare`, `selftest`, `wait`, `run`, `report`, `summary`, `verdict` - `selftest` and `run` start the pull request's code, in steps handed no token), `agent5`, `agent4-triage` (`plan`, `triage`) | the browser and Allure history caches; the report artifact Agent 5 and Agent 3 read; the turn-taking reads the Actions runs list (GitLab: `resource_group`, Azure: an exclusive lock) |
| `raise_pr_defects` | a pull request label | `raise-defects` | the label event |
| `story_done_on_merge` | pull request merged | `story-done` | the merge event |
| `deployment_signal` | a deployment (`repository_dispatch`), by hand | `deployment-signal` | the deployment's webhook |
| `inventory_health` | schedule | `inventory-health` (`check`, `handoff`, `report`) | the drift report kept as an artifact for Agent 0 |
| `pipeline_health`, `sweeper` | schedule | `health`, `sweep` | - |
| `reports` | after Agent 4, by hand | `reports` (`store`, `site`) | GitHub Pages (any static host serves the site) |
| `artifact_cleanup` | schedule | `cleanup-artifacts` | Actions artifacts (GitLab expires them itself: `expire_in`) |
| `prompt_regression`, `security`, `release`, `container` | the framework's own repository | `scripts.pr_files`, `scripts.prompt_regression`, `scripts.check_secrets`, `scripts.release`, `docker build` | GitHub releases, GHCR - not part of a project's pipeline |

---

## Changing the test stack (e.g. Playwright + Python to Playwright + JS)

This is a DIFFERENT and larger job than changing the app. Changing the app
touches configuration; changing the language the generated tests are WRITTEN in
touches the layer that reads and checks that code.

### What does not change

Most of the repository, which is the claim "agent code never changes between
projects" tested against something harder than an app swap.

| Layer | Why it survives |
|---|---|
| All six agents' orchestration | They read a tracker, call an LLM, write text files, open a PR. None of them knows what language the text is in. |
| `core/llm_client.py`, `core/schemas.py` | Schema-in-prompt and Pydantic validation; provider- and language-agnostic. |
| `integrations/` — Tracker (23 ops), RepoHost (20 ops) | Nothing to do with the test stack. |
| **`app_inventory/*.json`** | `role=`, `text=` and `label=` are PLAYWRIGHT concepts, not Python ones. `page.getByRole('button', {name:'Save'})` in JS resolves the identical locator, so **the whole inventory carries over unchanged**. |
| `inventory_tools/` — crawler, ranking, staleness | Produces selectors, not code. |
| CI workflow structure, the label state machine, the sweeper | Unchanged. |

### What does change, in order

**1 · The reference trio — highest leverage.** `features/*.feature` stays as it
is: Gherkin is language-neutral. Rewrite the step-definition module and the
reference page object in JS, using Cucumber-JS's `Given/When/Then`. Everything
Agent 2 generates copies this style, so it shapes every later file.

**2 · `pages/base_page.py` → `base_page.js`.** 86 public helpers. Keep every
method NAME: the generation prompt lists them and the validators reference them.
Mechanical, but not small.

**3 · The runner.** `pytest.ini` becomes `cucumber.js`; Agent 4's workflow runs
`npx cucumber-js` instead of `pytest tests/step_defs/`. It must still emit
**junit.xml**, or Agent 5 has nothing to parse.

**4 · The code readers need a JavaScript parser — the real work.**
`agents/agent2_coder.py`, `validators/method_resolution_validator.py`,
`gherkin_analyzer.py`, `import_validator.py`, `orphan_cleanup.py` and
`page_object_contract.py` all use Python's `ast` module, which cannot read JS.
So does Agent 0's layer-1 graph builder (`core/impact_graph.py`); a new stack
registers its own builder (*Attaching Agent 0*, step 3, below). Swap for `@babel/parser` or
`ts-morph`. **The RULES survive; the tree-walking code is rewritten.** This also
covers the AST extraction that injects BasePage's method signatures into the
generation prompt.

**5 · Three prompts.** `agent2_coder_generate.md`, `agent2_coder_plan.md` and
`agent3_reviewer.md` carry Python syntax in every code example and convention.

**6 · Framework unit tests.** Around nine files assert pytest-bdd behaviour —
for instance that step definitions are MODULE-SCOPED. Cucumber-JS resolves steps
GLOBALLY, so those assertions must be re-derived against the new runner's actual
behaviour, not translated.

### Sizing, honestly

Steps 1–3 and 5 are a focused week. **Step 4 is the risk**: it is the
enforcement layer that stops the model shipping unusable code, and until it
works Agent 2 has no guardrails at all. Keep the Python stack running until
step 4 passes rather than switching wholesale.

### And if the target were Selenium instead

Substantially larger again, for two specific reasons rather than because Java or
C# is harder:

- **No `role=` / `text=` / `label=` engines.** The entire selector-ranking
  function has nothing to rank toward, so it needs re-deriving rather than
  translating — and you fall back to CSS/XPath more often, which is the
  brittleness this framework exists to avoid.
- **No strict mode.** Playwright THROWS when a locator matches several elements;
  that is the mechanism `multi_match` enforcement leans on. Selenium's
  `findElement()` silently returns the first match, so a 68-match locator
  becomes a silent wrong click instead of a loud failure. You would have to
  build that safety net yourself.

Also: no auto-waiting, so every BasePage helper needs explicit waits written by
hand.

---

## App inventory JSON schema

The inventory is the **only** application knowledge Agents 2 and 3 receive —
`prompts/app_context/*.md` goes to Agent 1 alone. Anything the code generator
must know belongs in `elements_notes` there.

Build it with the tooling rather than by hand:

```
generate_inventory  ->  promote_draft  ->  verify_locators  ->  CURATE  ->  check_inventory_staleness
```

Steps one to three are mechanical. **Curation is the step that matters and
cannot be automated** — a crawler records what a page contains, never what it
means. The commands, every field of the JSON and what to do with each, the
review blocks, the underscore prefix and selector ranking are in
**[INVENTORY.md](./INVENTORY.md)**, the one place they are documented.

---

## Attaching Agent 0 to another application

Agent 0 (the impact analyst) can run against an application whose tests are not
in this repository. How Agent 0 works — modes, triggers, review, hand-over,
context update and reconcile — is in [GUIDE.md → Change stories — Agent 0](./GUIDE.md#change-stories--agent-0). This page is the checklist. The readiness check does most of
the verification:

```bash
python -m scripts.onboarding_check --root /path/to/app-repo \
    --inventory qa/inventory.json
```

The tracker, repository-host and model-provider adapters default to
`tracker.type`, `repo_host.type` and `model_provider.type` in the application's
own `config/config.yaml`, falling back to this deployment's configured types;
a project's own adapter modules (`adapter_module`) load first. Pass
`--tracker` / `--repo-host` to check a different tracker or host adapter.

It reads the project and changes nothing. Exit 1 means a layer cannot run; add
`--strict` to fail on warnings too. Every result carries the action it implies.

### What carries over unchanged

Agent 0's layers 2 (semantic candidates) and 3 (LLM adjudication), its approval
flow, hand-over, reconcile and outcome recording do not depend on the
application. Nothing app-specific lives in framework code; the golden-rule guard
(`tests/unit/test_committed_tree_resolves.py`) fails the build if it does.

### Steps

#### 1. Tracker adapter

Agent 0 talks to the tracker through a protocol of operations
(`integrations/tracker.py`, `Tracker`). For a tracker other than Jira, write a
class that provides every operation with the Protocol's exact signatures, then:

```python
# adapters/xray_tracker.py in your project; config.yaml:
#   tracker: {type: "xray", adapter_module: "adapters/xray_tracker.py"}
from integrations.tracker import register_adapter
register_adapter("xray", XrayTracker)     # the name you pass as --tracker
```

The readiness check reports `FAIL` with the missing operations if the class is
incomplete, and `WARN` if it cannot be constructed without credentials.

The tracker project also needs an `Impacts` issue link type (outward "impacts",
inward "is impacted by") and a sub-task type for the Impact Review. Their names
are configuration: `link_types` and `agents.agent0_impact.review` in
`config/config.yaml`.

#### 2. Repository-host adapter

The same pattern for the code host (`integrations/repo_host.py`, `RepoHost`,
register with `register_adapter` from the module `repo_host.adapter_module`
names). Jira and GitHub are built in.

#### 3. Layer 1 graph builder for the suite's language

Layer 1 follows the code: scenario, step definition, page method, element, page
and Component. It is the only part that reads the suite's source, so it is the
only part that differs per language. The builder registered for this repository
is `python-pytest-bdd`.

A builder has the signature `builder(project_root, inventory_file=None) -> ImpactGraph`
and returns the same graph shape (scenarios, step definitions, gaps). Register it:

```python
from core.impact_graph import register_graph_builder
register_graph_builder("java-selenium", build_java_graph)
```

then pass `--language java-selenium`. Without a builder the check fails and
Agent 0 runs layers 2 and 3 only, reporting layer 1 as absent.

Unresolved links are recorded as gaps. Agent 0 treats a gap as *unknown*, never
as *not impacted*, so the gap count is worth reading before trusting a result.

#### 4. Layout and inventory

The builder reads three directories, relative to the project root:

- `features/` - the feature files
- `tests/step_defs/` - the step definitions (`conftest.py` applies to all)
- `pages/` - the page objects

A suite that keeps these elsewhere is invisible to layer 1 until they move or
the builder is taught the new layout. The check reports each missing directory.

The inventory is the element catalogue the page objects select from. Name it
with `--inventory` (relative to `--root`), or in `config/config.yaml` under
`app_under_test.inventory_file`. Every page should carry `components`: layer 2
uses them to pre-filter candidates, and a page without them makes layer 2
consider the whole suite.

Build it with the existing tools when the application has none:
`scripts/generate_inventory.py`, then curate.

#### 5. Traceability markers

Each scenario needs a `# JIRA: <key> (hash: <h>)` marker. A scenario without one
can be found by the analysis but has no test case to revise and no owner to
trace. Legacy suites usually have none.

```bash
python scripts/backfill_markers.py propose --story <STORY-KEY>
# review reports/marker_backfill.json: set "apply": true on the rows you accept
python scripts/backfill_markers.py apply reports/marker_backfill.json --open-pr
```

Nothing is written without that confirmation. Use `--story` whenever the project
holds test cases from other applications, since titles alike across apps pair
convincingly and wrongly.

Until markers exist, Agent 0 degrades to report-only for those scenarios.

#### 6. App notes

`prompts/app_context/` holds `core.md` and one module per Component; Agent 1
and Agent 0's context update read them by the same rule. The readiness check
reports `notes: size` (each module against
`agents.agent0_impact.context_update.module_budget_chars`, 8000 by default) and
`notes: repetition` (sentences two modules - or one - repeat). Both are
`WARN`: they cost tokens in every prompt, they do not stop Agent 0. In this
repository the unit suite also fails on a module over its budget, so the
notes-addition pull requests cannot grow a module past it unnoticed.

### Done

The onboarding is done when the readiness check passes with no `FAIL`, the
backfill has run and its proposals are applied, and one full dry run of Agent 0
on a real change story has produced a reviewable list. Shadow mode
(predictions with no hand-over) comes before hand-over is enabled for a team.

### Known limits

- The builder's directory layout is fixed (see step 4). Changing it means
  changing `core/impact_graph.py`; the check reports the gap rather than hiding it.
- Adapter conformance is verified by constructing the adapter. Credentials are
  needed for that, so without them the check reports `WARN` and the Protocol
  conformance test must be run with the suite's secrets set.
- The backfill's `propose` step reads the tracker, so it cannot run offline.
