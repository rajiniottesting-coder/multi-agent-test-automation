# 🤖 Multi-Agent AI Test Automation

A reusable framework where **six AI agents** turn a Jira story into a reviewed, executed pull request: test cases, Playwright + BDD code, an AI code review, a test run and a report back to Jira. A person stays in control at every gate. When a story **changes** behaviour that existing tests rely on, Agent 0 first finds the affected tests and a person decides what happens to each one.

> **Versioned and packaged.** The framework is released as a versioned source archive (`CHANGELOG.md`, `docs/UPGRADING.md`); an application's project lives here, in a folder of this repository (`examples/todomvc/`, the second application), or in its own repository made from `templates/client/`.

> **App-agnostic by design.** The agent code has no application-specific knowledge. Everything an application contributes lives in `config/config.yaml`, `app_inventory/<app>.json`, `prompts/app_context/` and the reference trio (one feature, one step-definition file, one page object). Onboarding a new application means editing configuration, never agent code. A unit test harvests the names the application coins (inventory keys, page-object classes and methods, selector fragments) and fails if any framework file uses one.

---

## 📚 Documentation

| Doc | Purpose |
|---|---|
| **[docs/QUICK_START.md](./docs/QUICK_START.md)** | From nothing to the first story tested: what you need, where the project lives, configure, the setup check, the first story |
| [docs/ADMIN_GUIDE.md](./docs/ADMIN_GUIDE.md) | Running the pipeline: keeping it set up, watching it (health issue, admin page), budgets, stuck stories, clean-up, upgrades, asking for help |
| [docs/USER_GUIDE.md](./docs/USER_GUIDE.md) | For story writers and approvers: a story start to finish, the labels you add, what the agents tell you, fixing a test, the reports |
| **[docs/GUIDE.md](./docs/GUIDE.md)** | Architecture (with Mermaid diagrams), Agents 1–5 in depth, change stories (Agent 0), which route a change takes, stories in flight, configuration, sprint scoping, branch naming, human-approval gates, label state machine, onboarding a new app, troubleshooting |
| [docs/AI_CONCEPTS.md](./docs/AI_CONCEPTS.md) | AI/LLM concepts used (and deliberately not used), guardrails, demo Q&A, the failure catalogue |
| [docs/DECISIONS.md](./docs/DECISIONS.md) | Architecture Decision Records |
| [docs/REUSE_FOR_NEW_PROJECT.md](./docs/REUSE_FOR_NEW_PROJECT.md) | Checklist for pointing the framework at a new application, and attaching Agent 0 (impact analysis) with its readiness check (the app-inventory JSON is in INVENTORY.md) |
| [docs/TECHNICAL_DEEP_DIVE.md](./docs/TECHNICAL_DEEP_DIVE.md) | Function-level walkthrough of the agents and mechanisms |
| [docs/INVENTORY.md](./docs/INVENTORY.md) | The app inventory: building and maintaining it (crawl, merge, measure, curate, the nightly check) and every field of its JSON |
| [docs/BACKLOG.md](./docs/BACKLOG.md) | Everything still to build, with priority, estimated model spend and order |
| [docs/KNOWN_LIMITATIONS.md](./docs/KNOWN_LIMITATIONS.md) | Accepted behaviour of the current design, so nobody relies on more |
| [SECURITY.md](./SECURITY.md) | Reporting a vulnerability, trust boundaries and controls, locked dependencies, the Security workflow, accepted vulnerabilities |
| [docs/DATA_HANDLING.md](./docs/DATA_HANDLING.md) | What each agent sends to the model gateway, what is removed first, what goes to the tracker and the repository host, what an adopter decides |
| [docs/TESTED_MODELS.md](./docs/TESTED_MODELS.md) | Which models the agents are proven on (prompt replays per model), and how to test another |
| [CHANGELOG.md](./CHANGELOG.md) · [docs/UPGRADING.md](./docs/UPGRADING.md) | Every release with its upgrade notes; what a version number promises, how a project takes a new release, how a release is cut |
| [templates/client/](./templates/client/README.md) | The starting point for an application in its own repository, running a framework release |
| [docs/LEGAL.md](./docs/LEGAL.md) | The licence (MIT) and what stays to confirm, the third-party licence review, generated output - with [LICENSE](./LICENSE) and [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md) |
| [docs/TEST_TRACK.md](./docs/TEST_TRACK.md) | The live checks still open, and the rows each new change adds (the 254 checks proven in November 2026 are in git history) |

---

## 🎯 What it does

**A new story** (label `ai-ready`):

1. **Agent 1** reads the story and its module context and drafts the fewest test cases that cover it, as Jira Test Case issues, with a coverage map naming the test that verifies each acceptance criterion
2. 🛑 **A person approves** the test cases (label `human-approved`)
3. **Agent 2** plans the code, writes it one file at a time, runs the static validators, repairs what fails, and opens a pull request (it waits instead if another open PR is changing a file it would write)
4. **Agent 3** reviews the diff; **Agent 4** runs the unit suite and the BDD tests on the PR (tests that share accounts take turns across PRs; tests that own their data run in parallel, in every browser `test_run` lists); **Agent 5** posts the verdict and the cost back to Jira
5. 🛑 **A person merges** the pull request — only a merge moves the story to Done

**A change story** (label `impact-check`) goes through **Agent 0** first: it traces the change to the existing tests it affects, ranks them with evidence and opens an **Impact Review**. 🛑 A person decides each test (approve, reject or retire). At the next scan Agent 0 hands the decisions over and opens a separate **context-update PR** for the reference material the change makes stale. Agent 1 then revises the approved tests in place and adds only uncovered cases, Agent 2 splices the revised scenarios into the files that own them, and Agent 5 scores how well Agent 0 predicted the impact. If the story's PR is closed without merging, Agent 0's **reconcile** undoes every revision.

**Agent 0 also watches the code and the live app:** every PR touching `pages/` or `app_inventory/` gets a comment listing the tests its changes affect, and a nightly drift check turns a selector that stopped matching into the list of affected tests - and proposes the inventory update itself as one pull request: changed selectors replaced, new live elements added, dead keys no code names removed.

**Reworking a coded story:** `ai-update` splices only the scenarios whose test cases changed, were added or were deleted; `ai-regenerate` rewrites the story's code on a fresh `-revN` branch.

**Fixing what a reviewer asks for:** a "Request changes" review on an Agent 2 pull request, or a `/fix <what to change>` comment, makes Agent 2 change the files the comments point at, run the same checks as a new pull request and push to the same branch - Agents 3, 4 and 5 then run again. A comment asking to test something the approved test cases do not state is declined: change the test case, then `ai-regenerate`.

The pipeline never merges its own code. Agents propose; people decide.

**Default app under test:** [Automation Exercise](https://automationexercise.com) — a free demo e-commerce site. Swap to your own app via `config.yaml` (see [Onboarding a new application](#-onboarding-a-new-application)).

---

## 🤖 The six agents

| # | Agent | Role | Implementation | Model calls |
|:-:|---|---|---|---|
| 0️⃣ | **Impact Analyst** | Change story → the tests it affects, ranked, in an Impact Review; hand-over, context-update PR and reconcile (finish or undo); a notes-addition PR when any story's PR merges; PR code-change and nightly drift checks | `agents/agent0_impact.py` + `core/impact_*.py`, `core/context_update.py` | 2 to analyse (+1 per extra batch past 300 candidates); up to 2 for the context update; 1 for a merged story's notes addition; 0 on PR code-change and drift runs |
| 1️⃣ | **Test Designer** | Story → Test Case issues carrying the story's Components, every acceptance criterion mapped to the test that verifies it; impact-aware mode revises approved tests | `agents/agent1_analyst.py`, `agents/agent1_impact.py` | 1 (+1 if a rule fails) |
| 2️⃣ | **Coder** | Test cases → plan → code per file → validated PR; splices change-story scenarios; fixes what a PR's reviewer asks for | `agents/agent2_coder.py` + `agents/agent2/`, `agents/agent2_impact.py`, `agents/agent2_coverage.py`, `agents/agent2_reserved_methods.py`, `agents/agent2_review_fix.py` | 1 plan + 1 per file (+ repairs) + 2 audits after the gate (step fidelity, scenario coverage); a change story adds 1 per revised scenario and up to 1 per owner step file; a refusal for a method a reserved page object lacks: 1 light call drafting it; a review fix: 1 to decide + 1 per changed file |
| 3️⃣ | **Reviewer** | AI code review of the PR's changed lines | `agents/agent3_reviewer.py` | 1 |
| 4️⃣ | **Runner** | Unit suite, then pytest-bdd + Playwright on the PR (parallel and in several browsers when `test_run` says so; tests sharing accounts take turns across PRs), and a PR changing only prompts, docs or Markdown runs the unit suite only | `.github/workflows/agent4_runner.yml` | 0 |
| 5️⃣ | **Reporter** | Results and cost to Jira; scores Agent 0 on change stories | `agents/agent5_reporter.py` | 1 |

**Model calls per story, with no repairs:**

| Story | Calls | Breakdown |
|---|---|---|
| New story (`ai-ready`) | **9** | Agent 1: 1 draft · Agent 2: 1 plan + 1 per generated file (typically 3) + 1 step-fidelity audit + 1 scenario-coverage audit · Agent 3: 1 review · Agent 5: 1 report |
| Change story (`impact-check`), e.g. A3 | **about 16–17** | Agent 0: 2 to analyse + 2 for the context update · Agent 1: 1 impact-aware draft · Agent 2: 1 plan + 1 per new file (typically 3) + 1 per revised scenario (2) + 0–1 for the owner's step file + 2 audits after the gate · Agent 3: 1 on the story PR + 1 on the context-update PR · Agent 5: 1 (none for the context-update PR, which runs no browser) |

Add one call per repair attempt and per corrective retry, and one light call when the gate refuses a story for a method a reserved page object lacks (only when that refusal is new). Every push to an open PR runs Agents 3 and 5 again (one call each). A story that waits for another open PR (see below) has spent its plan call and spends it again on the retry. The measured total is on the story, in its cost comment - except Agent 3's review of the context-update PR, whose branch carries no story key, so its cost appears only in that run's log.

> **Why has Agent 4 no agent module?** It runs no model and makes no decisions: run pytest, collect junit.xml, screenshots, videos and traces, keep the reports. Its steps are the framework's job `agent4-test` (`python -m scripts.qa job agent4-test`, `scripts/qa_job.py`), the same on any CI system; Agents 4 and 5 share one workflow. See [GUIDE.md → Agent 4](./docs/GUIDE.md#agent-4-runner).

---

## 🏗️ Architecture

There is no orchestrator. Each agent runs in its own CI job, minutes or hours apart, and the state lives in **Jira labels, marker comments and the pull request** — visible on the board and safe if a runner is killed.

```mermaid
flowchart TB
    Change["📋 Change story<br/>label: impact-check"]
    A0["🤖 Agent 0: Impact Analyst"]
    H0{{"🛑 Human: Impact Review<br/>approve / reject / retire"}}
    Story["📋 Story<br/>label: ai-ready"]
    A1["🤖 Agent 1: Test Designer"]
    H1{{"🛑 Human: approve test cases<br/>label: human-approved"}}
    A2["🤖 Agent 2: Coder"]
    PR["🔀 GitHub PR<br/>label: ai-coded"]
    A3["🤖 Agent 3: Reviewer"]
    A4["🤖 Agent 4: Runner"]
    A5["🤖 Agent 5: Reporter<br/>label: tests-run"]
    H2{{"🛑 Human: review + merge"}}
    Done["✅ Story Done"]

    Change --> A0
    A0 -->|"Impact Review<br/>+ impact-proposed"| H0
    H0 -->|"hand-over:<br/>ai-ready"| A1
    Story --> A1
    A1 -->|"Test cases<br/>+ ai-processed"| H1
    H1 --> A2
    A2 --> PR
    PR --> A3
    PR --> A4
    A4 -->|"junit.xml"| A5
    A3 --> H2
    A5 --> H2
    H2 --> Done

    H0 -.->|"hand-over:<br/>context-update PR"| CTX["🔀 Context-update PR<br/>merge after deployment"]
    PR -.->|"pages/ or app_inventory/ changed:<br/>affected tests on the PR"| A0
    H2 -.->|"change story closed unmerged:<br/>reconcile undoes the revisions"| A0

    classDef agent fill:#4a90e2,stroke:#2c5aa0,color:#fff
    classDef human fill:#f5a623,stroke:#b07415,color:#fff
    class A0,A1,A2,A3,A4,A5 agent
    class H0,H1,H2 human
```

**Key points**
- **Labels are the state machine:** `ai-ready → ai-processed → human-approved → ai-coded → tests-run`. A change story enters earlier: `impact-check → impact-proposed →` (Impact Review Done, hand-over) `→ ai-ready`, then `impact-applied` until its PR merges or closes (`impact-reverted` after an undo); retired test cases carry `ai-retired`; the drift job's maintenance story carries `inventory-drift`. `ai-incomplete` sits beside `ai-coded` while an approved test case has no scenario of its own (the PR and one story comment name each one, with its reason) and comes off with the run that fills the gap. `ai-update` and `ai-regenerate` are one-shot triggers, removed when the run succeeds; `ai-skip` hides a story from every agent. Idempotency labels stop a story being processed twice, and Agent 0 skips a story whose text it has already analysed.
- **The board follows the work** (`status_workflow` in config): `ai-processed` → In Progress, `ai-coded` → In Review, `impact-reverted` → To Do (an undone change story, ready to retry), a merged PR → Done (`story_done_on_merge.yml`), a new story whose PR closed unmerged → To Do (`on_close_unmerged`, set by reconcile). No label maps to Done.
- **Agents 0, 1 and 2 scan every 30 minutes in business hours** (weekdays 10:00–19:00 IST, off :00/:30), and start each other when work arrives (`core/handoff.py`); Agent 0 reconciles weekdays at 10:45 IST, checks every PR touching `pages/` or `app_inventory/`, and analyses the nightly drift report Inventory Health hands it (08:00 IST, one crawl a night); Agents 3–5 run on PR events, and Agent 2's review fix on a "Request changes" review or a `/fix` comment; a **sweeper** re-triggers, hourly in business hours, PRs whose CI never started. Agent 4 also runs the whole suite on `main` every night (03:10 IST) and turns what fails there into defects; a **health check** (08:50, 12:50, 16:50 IST) watches the scheduled workflows and the credentials.
- **CI storage stays inside the free quota:** Agent 4 uploads only the files Agent 5 needs, kept 3 days, and `artifact_cleanup.yml` deletes artifacts older than 2 days, daily.
- **A change story's state is in Jira too:** Agent 0's report and Impact Review sub-task, Agent 1's snapshot of each revised test, trace comments on the owning stories and reconcile's markers are all issues or comments, so an undo needs no database. Every such comment starts with a marker (`[agent0:report]`, `[agent0:snapshot]`, `[LLM-USAGE]`, …): [GUIDE.md → Marker comments](./docs/GUIDE.md#marker-comments).
- **Two Protocols keep the tools swappable:** `Tracker` (23 operations, Jira adapter today) and `RepoHost` (22 operations, GitHub adapter today). Nothing in `agents/` talks to Jira or GitHub directly, and a unit test runs the whole pipeline against fakes of both. Operations beyond them (creating any issue, hidden issue properties, editing a comment in place, a credential check) are optional capabilities: an adapter without them turns that feature off and keeps everything else.
- Secrets stay in `.env` (never committed) and CI secrets; placeholders live in `.env.example`.

Deeper breakdown: [GUIDE.md → Architecture](./docs/GUIDE.md#architecture).

---

## 🔍 Agent 0 — change impact

Agent 0 answers *"which existing tests does this change touch?"* before any test is rewritten.

**Three triggers** (`.github/workflows/agent0_impact.yml`)

| Trigger | When | What happens |
|---|---|---|
| Story label `impact-check` | Every 30 min, weekdays 10:02–19:02 IST, or a manual run | Two model calls (seeds, then judgement; one more per batch past 300 candidates); a report, or an Impact Review |
| Pull request | Any PR touching `pages/` or `app_inventory/` | Compares page-object methods and selectors with `main`, no model; posts the affected tests on the PR |
| Nightly drift | Started by Inventory Health (08:00 IST) with its report, or on demand (`mode` = `drift`; it then checks the inventory itself) | A selector that stopped matching is traced to the affected tests, no model; live mode opens one maintenance story (label `inventory-drift`) and updates it on later nights. Then one **inventory-update PR** at a time (`inventory-update/<date>`, `scripts/propose_inventory_update.py`): a changed selector replaced, uncovered live elements added with their declarations, a dead key no code - on `main` or in an open PR - names removed; everything else listed for a person |

**Manual run inputs** (Run workflow): `story_key` analyses and reconciles that one story (blank = everything); `dry_run` makes **every** job print what it would write and write nothing - analysis, hand-over, reconcile and drift; `mode` = `drift` runs the drift job only and refuses a `story_key`.

Two more jobs run on the scheduled scan and on **every** manual run in `scan` mode: the **hand-over** of decided Impact Reviews (only in a full scan — a run with `story_key` set analyses that story and does not hand over) and **reconcile**, in its own job (below).

**What a seed is — by trigger**

| Trigger | Element seeds | Page-method seeds | Changed behaviours |
|---|---|---|---|
| Story | From the story text (model), each checked against the inventory | None — reached through the graph | From the story text |
| Pull request | Selector changed or removed | Body or signature changed, or removed | None |
| Nightly drift | Missing or ambiguous on the live site | None | None |

Anything only **added** is never a seed: new code cannot break an existing test.

**How a story is analysed**
1. **Stage 0:** skip a story whose text has not changed since the last live analysis (no model call).
2. **Seeds** (`ChangeSeeds`): the model classifies the change and names the elements and behaviours it changes; element keys not in the inventory are dropped. A story classified `new_behaviour` — new functionality, or a new journey through existing behaviour — keeps **no** seeds: using a behaviour is not changing it.
3. **Candidates:** Layer 1 traces each element seed through the **impact graph** (scenario → step → page method → selector); Layer 2 adds scenarios of the story's Component by topic. Up to `max_candidates` (300) are judged — Layer 1 always, Layer 2 fills the rest; any beyond are listed as *not judged*, never as unaffected.
4. **Judgement** (`ImpactAssessment`): the model judges each candidate against the changed behaviours, citing a graph path or a verbatim step; a verdict citing neither is dropped.
5. **Rank:** `0.45·structural + 0.15·component + 0.15·semantic + 0.25·verdict` — **must-update ≥ 0.6, review ≥ 0.3** — never above the model's own verdict.

**Modes** (`agents.agent0_impact` in `config.yaml`): **off** (`enabled: false`, the framework default), **shadow** (`shadow_mode: true` — a report comment only: `impact-check` is removed and no label added, so Agent 0 can be scored before it writes anything) and **live** (an Impact Review sub-task and `impact-proposed`). This repository runs **live** for validation stories. To stop everything at once, disable the workflow in GitHub Actions. An optional `uncovered_hint` (off by default) adds a page whose element the story names but no selector covers, as a review-tier candidate.

**Lifecycle of a change story**

```
impact-check → impact-proposed → Impact Review Done → ai-ready → impact-applied → merged | impact-reverted
```

- **Hand-over** (next full scan after the review is Done and every row decided): Impacts links to the approved tests and their owners, `ai-retired` on retired tests, a trace comment on each owning story, then `ai-ready`. If nothing needs review, the story goes straight to `ai-ready` (and the context update runs then).
- **Agent 1, impact-aware:** snapshots each approved test, revises it in place, adds only the cases its coverage map shows are missing (a criterion that removes something is covered only by a step asserting it is gone), flags a revision that repeats an existing scenario, records `Change applied at: <UTC>`, and labels the story `impact-applied`.
- **Agent 2:** splices each revised scenario into the feature file that owns it and removes retired ones, leaving every other scenario byte-identical; the owners' files are never generated whole, and step functions the change left unused are commented out.
- **Context update:** at hand-over (up to two model calls) Agent 0 opens a separate PR that updates the inventory and the app notes — wording the story replaces, and passages the story makes untrue (behaviour, rules, removed elements). A wording change can update a text-based selector (flagged to verify after deployment); a note rewrite never touches a selector. Merge it after the change is deployed. Its branch carries no story key, so it never closes the story. No PR is opened when nothing is stale; a PR that changes only notes runs the unit suite but no browser.
- **Outcome:** Agent 5 scores the prediction on the story — **recall** (of the tests the PR actually changed, how many Agent 0 flagged) and **precision** (of the tests flagged, how many really changed).
- **Reconcile** (runs whatever the mode, on stories labelled `impact-applied`; it also sets back a NEW story whose PR closed unmerged - approval and `ai-coded` off, card to To Do, one comment on how to retry). For a change story: a merged PR closes the loop. A PR closed without merging is undone once `reconcile.closed_scans` scans (default 2) have seen it still closed, so a sweeper close-and-reopen is never mistaken for a rejection: each revised test's earlier text is restored, retired tests are un-retired, the links are removed, the story's own tests that never reached main are retired, the pipeline labels are reset, the review is marked undone, the card moves back to To Do and the retry steps are posted. A story labelled `impact-applied` with no PR for 14 days (`no_pr_days`) gets an ask-a-person comment. Only PRs opened after `Change applied at` count, so to retry an undone story you remove `impact-reverted` and add `impact-check`: it is analysed afresh as a new attempt.

Attaching Agent 0 to another application: [docs/REUSE_FOR_NEW_PROJECT.md → Attaching Agent 0](./docs/REUSE_FOR_NEW_PROJECT.md#attaching-agent-0-to-another-application) and `python -m scripts.onboarding_check`.

---

## 🛡️ What keeps it honest

- **Every acceptance criterion is verified by a test that can fail.** Agent 1 reads the criteria from the story itself and must map each one to the test that verifies it; a criterion that removes, renames, hides or restricts something, or sets a limit, needs a step asserting the old thing is gone, the refusal or the rejection - a test that merely stops using a removed field passes whether or not it was removed. Agent 2 must keep that step in the scenario, assert it in the step definition, and check a removed element's absence on a page proven loaded (`core/acceptance_coverage.py`, `validators/absence_claims.py`).
- **A 37-check static validator gate before any branch exists.** A failure becomes a targeted repair prompt naming the file and the rule; only the broken files are regenerated (up to 4 attempts), and the loop stops early when an attempt changes nothing, when the same rules keep failing, or when a regeneration comes back worse. Every repairable error is routed to the generated file it names, however a rule words it, so no error reaches the final gate without a repair attempt.
- **Real signatures, not guesses.** BasePage's 86 helpers and every sibling page object's methods are read from source by AST and handed to the next file's prompt. A Then step another feature already defines is shown with its committed body, so it keeps the same meaning in every feature. The change-story splice writers get the same grounding plus one corrected retry, and a contract test fails any new model writer without it.
- **Typed model boundaries.** 35 Pydantic models, 17 of them what a model must answer with (TestCaseList, CodePlan, ReviewReport, ChangeSeeds, ImpactAssessment and more); a malformed reply gets one repair attempt, then fails.
- **Reviewer that must name a failure.** Agent 3 is checked out from main, flags only changed lines, blocks only for a named failure scenario, and Agent 4's run on the same commit refutes a predicted failure - all of them when the run is green, and when it is red, each one whose own scenario passed (read from the run's junit report) - when that run executed the app tests (a PR changing only prompts, docs or Markdown runs none, so it refutes nothing). The BasePage helpers the changed page objects call are shown to it with their docstrings, so a claim about what a helper does is checked against what the helper says.
- **Stories in flight do not collide.** Agent 2 never writes a file another open PR is changing, and never generates a scenario another open PR already adds: the story waits and the next scan retries (`core/in_flight.py`). Agent 4's browser runs take turns across PRs, because every PR tests the same live application with the same accounts (`scripts/e2e_turn.py`).
- **Agent 0 proves its verdicts.** A verdict that cites no real graph path or verbatim step is dropped, an element the inventory does not have is dropped, and the score can never rank a test above the model's own verdict. A person approves every revision, and every revision can be undone from its snapshot.
- **No duplicates.** Agent 1 refuses a story that already owns test cases; Agent 2 skips a test case a scenario already covers (marker first, then title without the `[type]` tag).
- **Prompt caching.** The static rule text of the generation prompt is sent as a cacheable prefix; per-file content goes in the user message.
- **Failure evidence.** A failed test carries a plain-English cause and remedy plus its screenshot, video and Playwright trace in the Allure report.
- **Cost on the story, said once.** Every model-using agent, Agent 0 included, records its tokens and cost on the Jira story as hidden issue properties, and the story shows one cost comment per attempt, edited after every run - a row per agent; Agent 5's report links to it. Reprocessing starts a new attempt, so a rerun is not double-counted. A re-run of Agent 5 on the same commit with the same results posts nothing. (A tracker without issue properties keeps one `[LLM-USAGE]` comment per run and the table in Agent 5's report.)
- **Prompts have limits too.** Agents 1 and 2 refuse a prompt over their input cap before sending it (`max_input_tokens`, 100k tokens) - nothing spent, nothing cut out, the message naming the key; Agent 3 reviews a larger change in parts. A story with no Component is scoped by the pages and notes its own text names, so its prompts do not grow with the whole application (X10, X11).
- **Spend has limits.** A budget per story and per day (`config.yaml` `budget`), checked before every model call: a story over its budget is held by a label a person removes; a day over its budget stops the scans until the next day (F-24).
- **Nobody watches the Actions tab.** One pipeline health issue in the tracker, watched by the team: a comment when a problem starts (a scheduled workflow failing in a row, a refused or expiring credential, an outage on `main`, the day's budget) and one when it ends - never while it persists (F-23).
- **Main is tested every night.** A failing test has one open defect, updated without noise and flagged when it passes again; an outage of the application is reported apart from test failures everywhere (F-7, F-21, F-22).
- **Flaky tests are named, not hidden.** A failed test is retried once; a pass on the retry counts as passed, is named in the reports and is counted on the health issue (F-19).
- **Business-level stories.** Acceptance criteria state outcomes; Agent 1 takes concrete test data from `core.md` and is forbidden to invent any.

---

## 🛠️ Tech stack

| Layer | Tool | Purpose |
|---|---|---|
| **LLM** | Any OpenAI-compatible endpoint (e.g. a LiteLLM gateway), model set by `LLM_MODEL` | Reasoning for Agents 0, 1, 2, 3 and 5 |
| **LLM transport** | `langchain-openai` / `langchain-core` (ChatOpenAI and message types only) | HTTP transport — no chains, memory, agents or LangGraph |
| **Output validation** | Pydantic 2 | Typed schemas at every model boundary |
| **Test framework** | Playwright + Python | Browser automation |
| **BDD** | pytest-bdd | Gherkin → Python step mapping |
| **Design pattern** | Page Object Model | Selectors resolved by key from the inventory (`self.sel("key")`) |
| **Tracker** | Jira Cloud (adapter behind the `Tracker` Protocol) | Stories, Test Cases, labels, Impact Reviews |
| **Code host** | GitHub (adapter behind the `RepoHost` Protocol) | Branches, PRs, PR-based human gates |
| **CI** | GitHub Actions (23 workflows), or any CI system through `python -m scripts.qa` and the container image | Agents 0–5 (Agents 4 and 5 share one), the security scan, the release on a version tag, the container image, an inventory draft crawled from CI, Agent 1's coverage map by hand, Agent 2's review fix, inventory health, pipeline health, deployment signal, prompt regression, raising defects from a PR, reports, Done on merge, sweeper, artifact cleanup, delete closed issues, revert a run's writes on one issue, the setup check |
| **Reporting** | Allure, pytest-html, JUnit XML, Plotly, ReportLab | Reports on the PR and in Jira; a results history, dashboard, traceability matrix and PDF summary on GitHub Pages (or kept on the store branch without Pages) |

Prompts are Markdown files under `prompts/`, filled by plain string replacement — versioned and reviewable in a PR.

---

## 📁 Project structure

```
multi-agent-test-automation/
├── agents/                          # The agents (numbered by pipeline order)
│   ├── agent0_impact.py             # Impact Analyst: scan, PR code change, drift
│   ├── agent1_analyst.py            # Test Designer: story → Test Case issues
│   ├── agent1_impact.py             # Impact-aware mode: revise approved tests, snapshot first
│   ├── agent2_coder.py              # Coder: plan → per-file generation → validate/repair → PR
│   ├── agent2/                      # Agent 2's parts: features, feedback, context, scan
│   ├── agent2_impact.py             # Change-story revise/retire splice in owners' files
│   ├── agent2_coverage.py           # No approved test case dropped in silence (ai-incomplete)
│   ├── agent2_review_fix.py         # Fixes what a PR's reviewer asks for (same branch, same gate)
│   ├── agent3_reviewer.py           # Reviewer
│   └── agent5_reporter.py           # Reporter (+ Agent 0 scoring)
│
├── core/                            # Shared infrastructure
│   ├── llm_client.py                # OpenAI-compatible client, retries, structured output
│   ├── schemas.py                   # Pydantic contracts between agents
│   ├── usage_ledger.py              # Token and cost ledger per story; the one cost comment
│   ├── app_context.py               # AUT config loader + component-wise inventory filtering
│   ├── test_case_rules.py           # Rules every drafted test case must follow
│   ├── acceptance_coverage.py       # Every acceptance criterion verified; removals need an absence step
│   ├── board_status.py              # Board column automation
│   ├── dry_run.py                   # Dry run: real code, adapters that make no writes
│   ├── in_flight.py                 # Files and scenarios other open PRs are changing (Agent 2 waits)
│   ├── blocked.py                   # A story the final gate refused is not retried on unchanged input
│   ├── test_runtime.py              # Can a change alter a test result? (Agent 4 PR gate, Agent 3)
│   ├── failure_diagnosis.py         # Raw failure → plain-English cause + remedy
│   ├── allure_meta.py, allure_steps.py
│   ├── impact_graph.py              # Agent 0: scenario → step → method → selector graph
│   ├── impact_analysis.py           # Agent 0: seeds → candidates → judgement → ranking
│   ├── impact_review.py             # Agent 0: the Impact Review sub-task
│   ├── impact_handover.py           # Agent 0: hand-over of a decided review
│   ├── impact_reconcile.py          # Agent 0: finish or undo a change story
│   ├── impact_trace.py, impact_results.py, impact_settings.py
│   ├── context_update.py            # Agent 0: context-update PR (wording + untrue passages)
│   ├── inventory_proposals.py       # Reviewable inventory additions
│   ├── inventory_planned.py         # Planned entries: tests before deployment (F-12)
│   ├── inventory_update.py          # Agent 0 drift: the nightly inventory-update PR
│   ├── json_block.py                # Reads JSON stored in tracker code blocks, in every format
│   ├── onboarding.py                # Agent 0 readiness for another application
│   ├── junit_marks.py               # Agent 4's marks in junit.xml: outage, flaky (one reader)
│   ├── pipeline_health.py           # The watched health issue: alerts, records, the picture
│   ├── health_checks.py             # Scheduled workflows failing, credentials
│   ├── defects.py                   # A test failing on main → one open defect per test
│   ├── flaky_tests.py               # Flakes counted on the health issue
│   ├── spend_budget.py              # Per-story and per-day model spend budgets
│   ├── ops_settings.py              # The operational config blocks, with defaults
│   ├── results_store.py             # The history of test results (the metrics-data branch)
│   ├── local_outputs.py             # A local test run starts clean (no piled-up results)
│   ├── report_data.py               # The numbers every report shows
│   ├── allure_labels.py             # Allure severity from tags, links to test case and story
│   ├── sprint_summary.py            # The sprint's test summary on the tracker
│   ├── story_trend.py               # The trend chart on Agent 5's report
│   ├── test_run.py                  # How the tests run: workers, browsers, QA_ENV profiles
│   └── version.py                   # The framework's version; the stamp every run logs
│
├── integrations/                    # Tool adapters behind two Protocols
│   ├── tracker.py, repo_host.py     # The Protocols
│   ├── jira_client.py, jira_markup.py
│   └── github_client.py
│
├── validators/                      # Static checks run before a PR is opened
│   ├── gherkin_analyzer.py          # Gherkin parsing, structure, dedup
│   ├── import_validator.py          # Imports resolve to real modules and symbols
│   ├── method_resolution_validator.py  # Page-object methods, selectors, waits, probes
│   ├── page_object_contract.py      # An extended page object keeps its methods
│   ├── orphan_cleanup.py            # Step defs and methods left behind by an edit
│   └── absence_claims.py            # An absence step is kept, asserted, and checked on a loaded page
│
├── inventory_tools/                 # App-agnostic inventory generation + staleness
├── pages/                           # Page objects (base_page.py = shared helpers)
├── features/                        # Gherkin feature files
├── tests/
│   ├── step_defs/                   # Step definitions (+ shared steps in conftest.py)
│   └── unit/                        # The framework's own offline unit suite
│
├── config/                          # config.yaml, env validation, paths
├── prompts/                         # Prompt templates (agent0_*, agent1_*, agent2_*, …)
│   └── app_context/                 # core.md + one module per Jira Component
├── app_inventory/                   # Pages, selectors, notes, components of the AUT
│
├── scripts/
│   ├── smoke_test.py                # Env, tracker, LLM and Playwright connectivity check
│   ├── generate_inventory.py, promote_draft.py, verify_locators.py
│   ├── check_inventory_staleness.py, apply_inventory_proposals.py, propose_inventory_update.py
│   ├── plan_inventory.py            # Add a planned element or page from the design
│   ├── propose_context_addition.py  # Done on merge: the notes a merged story adds
│   ├── sweep_stalled_prs.py, close_merged_story.py, cleanup_artifacts.py
│   ├── impact_handover.py, impact_reconcile.py, backfill_markers.py
│   ├── agent0_backtest.py, onboarding_check.py, gateway_probe.py
│   ├── e2e_turn.py                  # Agent 4: wait for earlier PRs' browser runs
│   ├── collapse_junit_reruns.py     # Agent 4: keep only a re-run test's final attempt
│   ├── finalise_junit.py            # Agent 4: merge the retry, mark outages and flakes, the verdict
│   ├── triage_failures.py           # After a run on main: defects, outage alert, flakes
│   ├── pipeline_health_check.py     # The scheduled health check
│   ├── install_browser.sh           # CI: browser + OS packages, retried; browser alone if mirrors fail
│   ├── start_agent.py               # Hand-off: start the next agent while stories wait
│   ├── record_results.py            # Reports: record full runs on main in the results store
│   ├── build_site.py                # Reports: dashboard, traceability matrix, PDF summary
│   ├── local_report.py              # The same reports for a test run on your machine
│   ├── pull_reports.py              # Copy the published reports into a local folder
│   ├── prune_allure_history.py      # Allure history: only the tests the run reported
│   ├── delete_issues.py             # Delete closed throw-away (test-data) issues by key
│   ├── revert_issue_writes.py       # Undo a validation run's comments and properties on one issue
│   ├── qa.py                        # One command for every agent and tool: python -m scripts.qa <command>
│   ├── setup.py                     # The setup check: settings, identity, labels, tracker, inventory
│   ├── support_bundle.py            # A redacted support bundle (version, settings by name, logs)
│   ├── client_sync.py, qa_project.py  # A project's runtime files; which project folder a run uses
│   ├── release.py, runtime_lock.py  # Release checks and archive; the image's lock without dev tools
│   ├── select_tests.py, raise_pr_defects.py, deployment_signal.py, heal_selectors.py
│   ├── prompt_regression.py, check_secrets.py, check_code_safety.py, third_party_notices.py
│   └── …                            # (selected files; all of them: docs/TECHNICAL_DEEP_DIVE.md)
│
├── .github/workflows/
│   ├── agent0_impact.yml            # Scan, reconcile, PR code change, nightly drift
│   ├── agent1_analyst.yml
│   ├── agent2_coder.yml
│   ├── agent2_review_fix.yml        # "Request changes" review or /fix comment → Agent 2 fixes the PR
│   ├── agent3-reviewer.yml
│   ├── agent4_runner.yml            # Agent 4 + Agent 5; nightly run on main + defect triage
│   ├── artifact_cleanup.yml         # Daily: delete old Actions artifacts (storage quota)
│   ├── inventory_health.yml         # Nightly selector check against the live app
│   ├── pipeline_health.yml          # Health check: failing scheduled workflows, credentials
│   ├── reports.yml                  # After each run on main: results store + reports site (Pages when on)
│   ├── delete_issues.yml            # By hand: delete closed throw-away issues by key
│   ├── revert_issue_writes.yml      # By hand: undo a run's comments and properties on one issue
│   ├── story_done_on_merge.yml      # Only a human merge moves a story to Done; then its notes addition
│   ├── sweeper.yml                  # Re-triggers stalled PRs
│   ├── agent1_coverage_map.yml      # By hand: an approved story's acceptance-coverage map
│   ├── inventory_draft.yml          # By hand: draft an inventory from the live application
│   ├── raise_pr_defects.yml         # A person's `raise-defect` label: defects for a PR's new failures
│   ├── deployment_signal.yml        # A deployment: release the stories awaiting it
│   ├── prompt_regression.yml        # Replays prompt changes (and models) on fixed cases
│   ├── setup.yml                    # By hand: the setup check, settings named only
│   ├── security.yml                 # Secrets scan, dependency audit, code-safety check
│   ├── container.yml                # The container image: built and checked; published per release tag, ci-main on every merge
│   └── release.yml                  # A v* tag: checks and publishes the release
│
├── templates/                       # client/: a project in its own repository; ci/: other CI systems
├── examples/todomvc/                # A second application (TodoMVC): test_owned data, 2 workers, 3 browsers
├── docs/                            # QUICK_START, ADMIN_GUIDE, USER_GUIDE, GUIDE, TECHNICAL_DEEP_DIVE,
│                                    # REUSE_FOR_NEW_PROJECT, UPGRADING, INVENTORY, DATA_HANDLING, LEGAL,
│                                    # TESTED_MODELS, DECISIONS, AI_CONCEPTS, BACKLOG, KNOWN_LIMITATIONS, TEST_TRACK
├── Dockerfile                       # The framework as a container image (python -m scripts.qa)
├── CHANGELOG.md, LICENSE, SECURITY.md, THIRD_PARTY_NOTICES.md
├── .env.example
├── pytest.ini
├── requirements.txt                 # the one requirements file (tooling - reports - then @dev-only lint, last)
└── requirements.lock                # every package pinned with its hash; what CI and the image install
```

---

## 🚀 Getting started

**The short path:** [docs/QUICK_START.md](./docs/QUICK_START.md) - from nothing to the first story tested, with the setup check (`python -m scripts.setup`). The steps below run this repository's own project on your machine.

### Prerequisites
- Python 3.13 (what CI runs and `requirements.lock` is compiled for; no other version is tested)
- Jira Cloud — [atlassian.com/software/jira/free](https://www.atlassian.com/software/jira/free)
- A model endpoint: any OpenAI-compatible one (`OPENAI_API_KEY`, `OPENAI_API_BASE`, `LLM_MODEL` - the built-in `openai_compatible` provider), or another through a provider adapter (config.yaml `model_provider`)
- For CI: the agents' GitHub App (`GH_APP_CLIENT_ID`, `GH_APP_PRIVATE_KEY`; [GUIDE → Agent identity](./docs/GUIDE.md#agent-identity-the-agents-github-app-f-30)) - a personal token (`GH_PAT`) only until it is set up

### 1. Clone and create an environment

```bash
git clone https://github.com/rajiniottesting-coder/multi-agent-test-automation.git
cd multi-agent-test-automation
python -m venv venv
# Activate: source venv/bin/activate (Mac/Linux) or venv\Scripts\Activate.ps1 (Windows)
```

### 2. Install dependencies

```bash
pip install --upgrade pip
pip install --require-hashes -r requirements.lock
playwright install chromium
```

### 3. Configure secrets

```bash
cp .env.example .env   # then fill in real values
```

Full reference: [GUIDE.md → Configuration](./docs/GUIDE.md#configuration).

### 4. Set up Jira

1. Create a Jira project (Scrum template) and note its key (e.g. `SCRUM`)
2. Add a `Test Case` work type. For Agent 0 also: an `Impacts` issue link type (outward "impacts", inward "is impacted by") and the `Subtask` type for the Impact Review (names in `config.yaml`: `link_types`, `agents.agent0_impact.review`)
3. Create Components matching `prompts/app_context/*.md` (e.g. Login, Cart) — the story's Component selects the module context and the inventory pages
4. Create a Story and add the label `ai-ready`
   (to rework an already-coded story: `ai-update` = surgical sync after Test Case changes, `ai-regenerate` = full rewrite; for a change story: `impact-check` — see [GUIDE.md → Label semantics](./docs/GUIDE.md#label-semantics))

### 5. Verify connectivity

```bash
python scripts/smoke_test.py
```

Checks env vars, the tracker (including the `Test Case` type), the LLM endpoint and Playwright. `python -m scripts.setup` checks the rest: the repository's settings, identity and labels, every issue and link type the config names, the inventory.

### 6. Run the reference test

```bash
pytest tests/step_defs/test_login.py -v
```

Runs the five login scenarios in Chromium.

### 7. Run the agents locally

```bash
# Agent 0: analyse one change story (labelled impact-check)
python -m agents.agent0_impact --story PRJ-3 --dry-run
# Agent 0: full scan - analyses, then hands over decided Impact Reviews (dry run prints the writes)
python -m agents.agent0_impact --scan --dry-run
# Agent 0: reconcile (finish or undo) stories labelled impact-applied
python -m scripts.impact_reconcile --story PRJ-3 --dry-run

# Agent 1: test cases for one story
python -m agents.agent1_analyst --story PRJ-3 --dry-run
python -m agents.agent1_analyst --story PRJ-3

# Approve in Jira (label: human-approved)

# Agent 2: code + PR  (--update for an incremental splice)
python -m agents.agent2_coder --story PRJ-3 --dry-run
python -m agents.agent2_coder --story PRJ-3

# Agent 3: review a PR
python -m agents.agent3_reviewer --pr 5 --dry-run

# Agent 2: fix what a PR review asked for (review text in REVIEW_FIX_TEXT)
python -m agents.agent2_review_fix --pr 5 --review-id 123456 --dry-run

# Agents 4 + 5 run on the PR in GitHub Actions
```

In CI the agents run in scan mode (`--scan`) on their schedules. Full lifecycle: [GUIDE.md → Running the pipeline](./docs/GUIDE.md#running-the-pipeline).

---

## 🔁 Onboarding a new application

No Python changes are needed to point the framework at a new app:

1. **`config/config.yaml`** — the `app_under_test` block (name, base URL, inventory path, reference trio, reserved paths) and the Agent 0 mode.
2. **`app_inventory/<your-app>.json`** — pages and selectors ([schema and full sequence](./docs/INVENTORY.md)). Build it with the tooling — crawl, merge, measure, then curate. Curation cannot be automated: a crawler records what a page contains, never what it means.
3. **`prompts/app_context/`** — `core.md` (users by role, known data, page flow, business phrases → real values) plus one `<component>.md` per Jira Component. Agent 1 reads only these modules, never the inventory.
4. **The reference trio** — replace `features/login.feature`, `tests/step_defs/test_login.py` and `pages/login_page.py` with one well-written test for your app; the model uses them as its style baseline.
5. **Agent 0 (optional)** — `components` on every inventory page, a `# JIRA:` marker above every scenario (`scripts.backfill_markers` proposes them), the `Impacts` link type, then shadow mode before live. `python -m scripts.onboarding_check` reports what is missing ([docs/REUSE_FOR_NEW_PROJECT.md → Attaching Agent 0](./docs/REUSE_FOR_NEW_PROJECT.md#attaching-agent-0-to-another-application)).

The framework was moved from an Angular HR system to this e-commerce application without editing a single agent.

### Inventory Health (nightly)

`.github/workflows/inventory_health.yml` runs `check_inventory_staleness` - signed in, every page, a render wait, invalid selectors apart - against the live application every night (02:30 UTC) and on demand, across every page in the inventory, and hands its report to Agent 0's drift job: one crawl a night (X10). `verify_locators` stays the tool to see a page's selectors highlighted. It is the only check that proves a selector still **resolves** — the unit suite proves the inventory is structurally sound, but cannot know that a selector still matches a site someone else deploys. It reports and never auto-fixes: a regenerated draft would lose the curated `elements_notes`, `multi_match`, `conditional` and `removed` markers (a `removed` element missing reads `GONE`, expected; present again, `BACK`). Agent 0's drift job turns a broken selector into the list of affected tests and then proposes the inventory update as a pull request - selective edits, never a regeneration, so the curated notes and declarations stay (`core/inventory_update.py`).

---

## 🧪 The framework's own unit tests

```bash
pytest tests/unit/ -n auto -q   # ~5,500 offline tests, a minute or two on all CPUs; no Jira, GitHub or LLM needed
```

They cover the agents' logic, every validator, Agent 0's graph, ranking, review, hand-over, context update and reconcile, the stories-in-flight guards, the inventory tooling, the sweeper, the Protocol contracts (the whole pipeline against a fake tracker and repo host) and the golden-rule guard that keeps application names out of framework files (`test_committed_tree_resolves.py`). Agent 4 runs them on every PR before the BDD tests.

---

## 🔐 Secrets

Real secrets live only in `.env` (gitignored); `.env.example` is the template. In CI set them under **Settings → Secrets and variables → Actions**:

| Kind | Names |
|---|---|
| **Secrets** | `JIRA_EMAIL`, `JIRA_API_TOKEN`, `OPENAI_API_KEY`, `GH_APP_PRIVATE_KEY` + the variable `GH_APP_CLIENT_ID` (the agents' GitHub App: they write as `<app>[bot]`, so you can request changes on and approve their PRs; its PRs trigger the other workflows, which `GITHUB_TOKEN`'s cannot), `GH_PAT` (only until the App is set up: the agents then write as you), `APP_USER_REGISTERED`, `APP_PASSWORD` |
| **Variables** | `JIRA_URL`, `JIRA_PROJECT_KEY`, `JIRA_BOARD_ID`, `GH_REPO`, `GH_APP_CLIENT_ID`, `OPENAI_API_BASE`, `LLM_MODEL`, optional `LLM_MODEL_LIGHT` and `LLM_MODEL_FALLBACK`, `LLM_PRICE_INPUT_PER_1M`, `LLM_PRICE_OUTPUT_PER_1M` |

`JIRA_*` and `OPENAI_*` are the default tracker's and model provider's names; another adapter declares its own, and the workflows hand on whichever the configured one declares (`tracker-settings`, `model-settings`).

Credentials for the application under test come from CI secrets only, and their values are removed from every prompt before it is sent to the model ([SECURITY.md](./SECURITY.md), [docs/DATA_HANDLING.md](./docs/DATA_HANDLING.md)). Full reference: [GUIDE.md → Configuration](./docs/GUIDE.md#configuration).

**Dependencies** are installed from `requirements.lock` (every package pinned with its hash); `requirements.txt` is the file you edit, then compile the lock again ([SECURITY.md → Dependencies](./SECURITY.md#dependencies)). The *Security* workflow audits the lock for known vulnerabilities and scans the tracked files for secrets on every pull request.

---

## 🐛 Troubleshooting

More in [GUIDE.md → Troubleshooting](./docs/GUIDE.md#troubleshooting). The most frequent:

- **`MissingEnvVarError`** at startup → fill in `.env` (see `.env.example`)
- **LLM quota or rate limit** → the run fast-fails (`QuotaExhaustedError`), labels stay unconsumed, and the next cron tick retries
- **Jira `enhanced_search_issues` not found** → upgrade to `jira>=3.10.5`
- **`StepDefinitionNotFoundError` at collection** → the validators should catch this; check the repair-loop log in the Agent 2 run
- **A PR never got Agents 3–5** → the hourly sweeper re-triggers it, or re-run the workflow manually
- **A reviewer's comment was not acted on** → only a "Request changes" review or a comment starting with `/fix`, from someone with write access, starts Agent 2's review fix, and only on an `auto/*` pull request. Its `[agent2:review-fix]` comment on the PR lists each comment's outcome; a declined one says why (another story's file, or a change to what the test cases state). With the agents' GitHub App their PRs are the App's, so Request changes works; while the agents still write with `GH_PAT` (your account), Agent 2's PRs are yours and GitHub does not let an author request changes - comment, then post `/fix`
- **Agent 2 shows `[WAIT]` for a story** → another open PR is changing one of its files or adds one of its scenarios; the story's `[agent2:waiting]` comment names it. It continues on the first scan after that PR merges or closes
- **Agent 2 shows `[BLOCK]` for a story** → its final gate refused the story earlier and nothing has changed since; the `[agent2:blocked]` comment lists the rules. Edit the test case it names (the next scan retries), merge the fix on main it names - a reserved page object's method, an inventory page or element (the next scan retries by itself) - or run Agent 2 with the story key
- **No Agent 5 report on a PR** → expected when the PR changes only prompts, docs or Markdown (no browser run); otherwise check the branch carries the story key
- **Agent 0 did nothing for a story** → check the mode in `config.yaml` (off by default) and that the story carries `impact-check`; an unchanged story is skipped on purpose
- **A decided Impact Review was not handed over** → run Agent 0 with `story_key` blank; a one-story run does not hand over. An unreadable or undecided review leaves the story waiting, with the reason in the log
- **A change story's PR was closed but the tests still show the revised text** → reconcile undoes it once `closed_scans` scans (default 2) have seen the close; the first scan only posts `[agent0:reconcile] closed-unmerged`
- **Agent 4's log says "waiting for earlier run(s)"** → another PR's browser run started first; projects whose tests share accounts (`test_run.test_data: shared`, the default) take turns (capped at 15 minutes)
- **A test failed with `HTTP 503` (or another 5xx / 429) from the application** → the site refused the CI runner for a moment while it loads fine in a browser. Page loads are already retried (`browser.navigation_retry_delays_ms`, 3 s then 8 s) and Agent 4 re-runs a test whose failure names a 5xx/429 - or whose own request got one and was never answered - up to twice, 20 s apart; still failing means the outage lasted longer - re-run the job
- **A test failed, then passed on the retry** → it counts as passed and is listed as flaky (run summary, Agent 5's report, the pipeline health issue); one that keeps coming back is worth fixing
- **A test is listed under "not judged: the application was unavailable"** → the site refused it even after the retries; it is neither a pass nor a failure of the change - re-run once the site is up
- **`[BUDGET]` in a log, `budget-hold` on a story, or "Not reviewed: model budget reached" on a PR** → a spend budget stopped the call before it was made: remove `budget-hold` to allow the story one more budget, or wait for the next day / raise `budget.per_day_usd`
- **Actions blocked: storage quota** → artifacts count against the account's storage; `artifact_cleanup.yml` (or `python -m scripts.cleanup_artifacts --yes`) deletes artifacts older than 2 days

---

## 🙌 Lessons learned & contributing

The framework has been hardened through real failures, each fixed generically and pinned by unit tests. The recurring pattern: the failure produced **plausible-but-wrong output** rather than an obvious error. What proved valuable:

- **Pydantic-validated model output** — fail loudly, not silently
- **Plan, then one file at a time** — far more reliable than one big call
- **Validators between the model and the PR** — prompts ask, validators enforce
- **State in labels and comments, not memory** — any run can die and the next one carries on
- **A person at every gate** — the model finds what needs changing; a human approves the list
- **Every change reversible** — snapshots before revising, so a rejected change story is undone, not hand-repaired
- **Config-driven everything** — no application-specific code in the framework

Contributions welcome via PR, under the same MIT licence. The unit suite must pass; new validators are welcome.

---

## 📄 Licence

[MIT](./LICENSE) - copyright (c) 2026 Rajkumar T. Third-party packages keep their own licences ([THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md)); what was reviewed and what stays to confirm is in [docs/LEGAL.md](./docs/LEGAL.md).
