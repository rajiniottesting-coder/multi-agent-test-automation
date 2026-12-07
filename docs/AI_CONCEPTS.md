# AI Concepts in This Project — and Demo Q&A

Which AI and LLM engineering concepts this project uses, which it deliberately
does not (each explained with an example), and the questions to expect in a
demo. The failure catalog at the end is why the prompts and checks look the way
they do.

**The rule behind every choice:** the model is called only to **create or judge
something new** from a story - test cases, automation code, a review, a report.
Everything routine - reading Jira, labels, status, comments, branches, pull
requests, checks, deciding what runs next - is plain code calling the Jira and
GitHub APIs, at zero token cost. A new story takes about 9 model calls in total
(1 draft, 1 plan, typically 3 files, 2 audits after the gate, 1 review, 1
report); everything else costs nothing.

---

## 1. Guardrails — "why aren't guardrails implemented?"

**They are - as deterministic code, not as a guardrails library.** A guardrail
is a constraint that stops a model from producing, or acting on, unsafe or
invalid output. This project has four layers:

| Layer | Guardrail | Where |
|---|---|---|
| **Input** | The model only sees stories a person marked (`ai-ready`, `human-approved`, `impact-check`); no arbitrary input reaches it | config.yaml selection blocks + JQL |
| **Output schema** | Pydantic: the JSON schema goes into the prompt and the reply is parsed back through it (works with any provider - no tool calling needed); one repair attempt, then it raises before any side effect. 35 models, 17 of them a model's answer | `LLMClient.invoke_structured()`, `core/schemas.py` |
| **Output content** | 37 static checks on generated code before a branch exists (file names, Gherkin structure, step coverage, path policy, imports, method resolution, selector boundaries, waiting predicates, absence kept and proven, code safety, ...); test-case rules and criterion coverage on Agent 1's drafts; Agent 0's evidence check (a verdict citing no real graph path or verbatim step is dropped) | `validators/`, `agents/agent2_coder.py`, `core/test_case_rules.py`, `core/impact_analysis.py` |
| **Action / blast radius** | Reserved files can never be written; extendable files never wiped; the code-safety check refuses process, environment, file-changing and network calls in generated code; budget per story and per day; human gates before any test-case revision (Impact Review), before code generation and before any merge; Agent 3 blocks only for a named failure; context updates are pull requests, never auto-merged | `validate_paths_against_policy()`, `validators/code_safety.py`, `core/spend_budget.py`, branch rules |

Not used, and why that is fine here:
- **Content-safety filters** (toxicity, PII): the model writes test code from
  internal tickets - narrow, non-user-facing input and output.
- **A guardrails framework** (Guardrails-AI, NeMo Guardrails): those suit
  declarative rules over free-form text. Our output is code, and code has better
  validators than any rule file: parsers, AST analysis and running the tests.

---

## 2. Concepts actually used (know these cold for a demo)

| Concept | Industry name | Where in this repo |
|---|---|---|
| Six specialised agents, each with one job | **Multi-agent architecture / agentic pipeline** | Agents 0-5; the state they share lives in Jira (labels, marker comments) and GitHub |
| Labels decide what runs next; each action happens once | **Agent state machine / orchestration** - kept in Jira, not in memory (see 3.2) | config.yaml selection blocks |
| Plan first, then generate each file | **Prompt chaining / Plan-and-Execute** | `build_plan()` → `generate_file_content()` |
| Pydantic-checked JSON, schema in the prompt | **Structured outputs** | `invoke_structured()`, `core/schemas.py` |
| Check errors go back to the model to fix | **Reflexion / self-correction loop** | `_attempt_step_coverage_repair()` (at most 4 attempts); one corrective retry in Agent 1 and in the splice writers |
| Exact context looked up before each call | **Context retrieval (RAG-style, by key - see 3.4)** | inventory elements by page, page-object signatures parsed from disk (`_build_sibling_page_object_context()`), app notes and existing scenarios chosen by the story's Jira Components - or, for a story with none, by the pages and modules its text names (X11) |
| Code graph finds candidates, word overlap orders the rest, the model judges, a formula ranks | **Hybrid retrieval + LLM-as-judge, deterministic scoring** | Agent 0: `core/impact_graph.py`, `core/impact_analysis.py` (see 3.4) |
| A verdict must cite a real path or a verbatim step | **Grounding / citation check** | Agent 0's evidence check |
| Run beside production, write nothing, measure | **Shadow deployment / online evaluation** | Agent 0 shadow mode; Agent 5 scores each prediction; `scripts/agent0_backtest.py` |
| One gold-standard example the model copies | **Few-shot / reference-based generation** | `reference_files` in config.yaml |
| A replayed set of known inputs that must keep passing | **Prompt regression evals** | `scripts/prompt_regression.py` - a PR that changes Agent 1-3 prompts replays a fixed set as dry runs |
| Catalogued failures turned into prompt rules and checks | **Prompt engineering as institutional memory** | the failure catalog below |
| A person approves before revisions, code and merge | **Human-in-the-loop** | Impact Review, `human-approved`, PR review |
| A rejected change is rolled back | **Compensating actions / undo** | Agent 1's snapshots, restored by reconcile when the PR closes unmerged |
| A hash of the input shows what changed | **Content-addressable change detection** | `# JIRA: KEY (hash: xxx)` markers; the refused-input fingerprint |

---

## 3. Concepts NOT used — each with an example

### 3.1 MCP (Model Context Protocol)

**MCP is the plug, not the cost.** It is a standard way for a model to call
tools (Jira, GitHub, ...). The cost comes from a design where the **model drives
every step**: each step is a model call, and each call re-sends the tool
descriptions and every earlier result.

*Example - "add the label `ai-coded` to a story and move it to In Review":*

| Model drives it through MCP | Our pipeline |
|---|---|
| Turn 1: the request + every Jira tool's description → "read the issue" | `jira.add_label(key, "ai-coded")` |
| Turn 2: all of turn 1 again + the issue's JSON → "add the label" | `jira.transition(key, "In Review")` |
| Turn 3: all so far + the result → "list the transitions" | |
| Turn 4: all so far + the transitions → "move it" | |
| Turn 5: all so far → "done" | |
| About 5 model calls, tokens growing every turn, and the path can differ between runs | 2 API calls, zero tokens, the same every time, under a second |

MCP fits exploring, ad-hoc questions and one-off tasks, where the steps are not
known in advance. A pipeline that repeats the same steps should be plain code.

### 3.2 LangGraph, CrewAI, AutoGen (agent frameworks)

The agents **do** hand work over and **do** keep state - the state just lives
where people already look, not in a framework's memory.

*Example - a story's test cases are approved three days after Agent 1 drafted them:*

| | Agent framework | Our way |
|---|---|---|
| Where "approved, now code it" lives | In the graph's memory, or a checkpoint database to host | The `human-approved` label on the Jira story |
| Who can see it | Developers, in logs or a database | Everyone, on the board |
| A three-day wait | The graph is paused, saved, and resumed | Nothing waits: the next scan reads the label |
| A crash or restart | Resume from a checkpoint | Nothing lost: every agent run is short and starts from Jira and GitHub |
| Cost of coordinating | A framework and its hosting | Zero: labels and GitHub events |

A refused story is the same: "waiting for a fix" is its `[agent2:blocked]`
comment, which records where the fix lives on main; each scan compares it with
main at no cost and runs the story again once the fix merges. CrewAI and
AutoGen let agents talk to each other; ours never do - each does one job and
leaves its result in Jira or GitHub, so there are fewer model calls and every
step is visible. With a checkpoint database a framework could also keep this
state, but then there would be two records of the truth; we keep one.

### 3.3 LangChain

**Used, thinly:** `ChatOpenAI` and the message types - the client that sends
a prompt to the model (two imports in `core/llm_client.py`). Not used: chains,
agents, tools, memory, output parsers.

*Example - getting test cases back as checked JSON.* A chain would be
`prompt template | model | parser`, each block adding its own text and retries
out of sight, and a library upgrade can change them. Ours is written directly:
put the schema in the prompt, send, check the reply with Pydantic, retry once
with the error. What is sent and paid for is visible, and changes only when we
change it.

### 3.4 RAG with a vector database (retrieval by meaning)

RAG means looking up context before the call. We do retrieve context - **by
exact key, not by similarity of meaning** (embeddings in a vector database).

*Example - Agent 2 needs the element for "the login error message":*
- **Vector RAG:** embed every page and element, search for the 5 closest chunks
  - and `signup_error` may come back, because it sounds close. A wrong element
  is a wrong test.
- **Our way:** the page object says `INVENTORY_PAGE = "login"`, so the prompt
  gets that page's element keys from the inventory JSON; the methods that exist
  are read from the files on disk (AST); the story's Jira Components choose
  which app notes go in. Small, structured data with known keys: look it up.

**Agent 0 (impact analysis) combines three ways of finding what a story
affects - none of them embeddings:**

| Layer | How | Example |
|---|---|---|
| 1 - structural | The code graph: scenario → step → page-object method → selector. A scenario that reaches an element the story changes is a candidate | The story renames the "Add to cart" button; every scenario whose steps reach `add_to_cart_button` |
| 2 - word overlap | Scenarios on the story's Components that the graph did not reach, ordered by shared words with the story (Jaccard index of the word sets) to fill the short list | A cart scenario that never touches the button but talks about "adding to cart" |
| 3 - meaning | The model reads the short list and judges each candidate (must-update, review, unaffected), citing a real path or a verbatim step - the judgement by meaning happens here, on a few candidates, not by searching the whole suite | "The step asserts the old label 'Add to cart' - must update" |

A deterministic formula then ranks them, and the model's verdict caps the
tier. In the code, layer 2 is named `semantic_candidates`, but it matches
words, not meaning.

### 3.5 Other tools not used

| Concept | Why not here |
|---|---|
| **LangSmith / hosted tracing** | `core/usage_ledger.py` records each run's tokens and cost on the Jira story itself - the number lands on the work item, and no third party holds our prompts. LangSmith is installed only as a dependency of `langchain-core`; nothing imports it |
| **Fine-tuning** | Failures were fixed with prompt rules and code checks a person can read and diff; a fine-tuned model is a black box and needs training data we do not have |
| **Runtime memory / learning from past runs** | Lessons are curated into prompts and checks at development time (the catalog below). Injecting a failure log into every prompt pays for failures that may never recur; a vector database of failures is infrastructure for a table of 57 rows. Within a run the repair loop corrects; across runs the catalog does. If failures outgrow manual curation, log repair-loop failures and distil them into prompt rules |
| **Per-call model routing** | Routing is per agent, set in CI: `LLM_MODEL_LIGHT` gives Agents 1 and 5 a cheaper model; Agents 0, 2 and 3 use `LLM_MODEL` for every call that shapes their output. The light model also answers a few single calls a person checks before anything changes: the exploration's link choice (PW1) and a selector heal (PW2), each a pull request; the draft of a method a reserved page object lacks (comment text, never committed); and the health check's probe |

---

## 4. Demo Q&A — questions to expect

**Q: Why six agents instead of one big agent?**
A: Context-window economics, natural human checkpoints (approve test cases before code), and durability - every agent's output is persisted (Jira issue, commit, PR comment), so a crash loses nothing.

**Q: How do agents communicate without a message bus?**
A: They do not talk to each other. Each reads state from Jira and GitHub and writes state back; the label set is the message. The pipeline is observable from the board and recoverable from any point (3.2).

**Q: Why not MCP, LangGraph, LangChain or RAG?**
A: Section 3, one example each. In one line: the model creates and judges; moving work, remembering state and finding context are plain code and the team's own tools - Jira is the workflow engine, GitHub the record, exact lookups the retrieval.

**Q: What stops the model from hallucinating code that does not run?**
A: It is handed the real method signatures and element keys, so it has less to invent; 37 static checks and a repair loop run before any commit; Agent 4 runs the tests; a person reviews the PR.

**Q: What happens when the output fails validation?**
A: Repairable failures go through the repair loop - the exact errors are fed back and only the broken file is regenerated, up to 4 times. Otherwise the story is refused: no branch, no PR, one `[agent2:blocked]` comment saying what to fix. Once that fix is merged to main (or a test case is edited), the next scan runs the story again by itself.

**Q: How do you prevent the agent from modifying critical files?**
A: The path policy: reserved files can never appear in a plan; extendable files can be appended to but never recreated - checked on the plan, before any generation.

**Q: How does it handle a test case edited or deleted after code exists?**
A: Hash markers. Every scenario carries `# JIRA: KEY (hash: 8char)` - the first 8 hex characters of the SHA-256 of the test case text. Edited → mismatch → only that scenario is regenerated (`ai-update`). Deleted → its scenario is removed and page-object methods nothing uses any more are commented out with `# AI-ORPHAN:` banners.

**Q: A story changes behaviour that existing tests check. How do you find them?**
A: Agent 0 (3.4): one model call names what the story changes; the code graph finds scenarios that reach it; word overlap fills the short list from the story's Components; a second model call judges each with evidence; a formula ranks them, capped by the model's verdict. A person approves, rejects or retires each test in an Impact Review before anything is revised, and Agent 5 later scores the prediction against what actually changed and failed.

**Q: And if the change is rejected?**
A: Agent 1 snapshots every test before revising it. If the PR closes unmerged, reconcile restores the old text, un-retires tests, removes the links, resets the story's labels and moves the card back to To Do.

**Q: Prompt injection - what if someone puts instructions in a Jira ticket?**
A: A person reads the story and test cases before the coder runs; the path policy caps what a steered model could touch; generated tests run in CI before review, so the code-safety check (Agent 2's gate, and Agent 4 again before the browser run) refuses process, environment, file-changing and network calls; every story notice is redacted; a person reviews every diff. What stays open is listed in [KNOWN_LIMITATIONS.md](./KNOWN_LIMITATIONS.md) (L56).

**Q: How does it learn from mistakes?**
A: Within a run, the repair loop. Across runs, the failure catalog below, distilled into prompt rules and checks - permanent, token-free, version-controlled (3.5).

**Q: What does a run cost, and how is cost bounded?**
A: Measured, not estimated. Every call records the tokens the API reports; each story run logs `LLM TOKEN USAGE` and `LLM COST`, and the story's cost comment shows a row per agent and the total (`core/usage_ledger.py`). Bounds: `budget.per_story_usd` (8) holds a story that loops, `budget.per_day_usd` (100) stops every agent before its next call (`core/spend_budget.py`), `max_stories_per_run` caps each scan, and the human gates stop accidental mass processing. Measured 3-12 Nov 2026: a clean story about $1.70 end to end (Agent 2's code run about $1.10, a PR review about $0.18); the busiest day $80, under heavy validation.

**Q: How would this scale to 50 stories a sprint?**
A: Each story has its own branch and PR, but stories share page objects, the live application and its accounts. Agent 2 waits while another open PR changes a file it would write or adds one of its scenarios (`core/in_flight.py`), and Agent 4's browser runs take turns (`scripts/e2e_turn.py`). Throughput is set by `max_stories_per_run` and the business-hours scans; the bottleneck becomes human review and merging. One limit stays: the 15-minute turn cap covers about four queued PRs before runs overlap (M4).

**Q: What's the weakest part of the system?**
A: Honest answers: (1) a scenario without a marker is matched by title, so a reworded duplicate can slip through (L2); (2) Agent 0 is only as good as the scenario markers and the inventory's `components` - gaps are reported as unknown, not as unaffected (L7); (3) Agent 3 can still file a blocking finding that is false - on 3 Dec 2026 it said an inventory key was missing that exists, and withdrew it in its own text while keeping the verdict; (4) a story that needs a method a reserved page object lacks waits for a person - the blocked comment drafts the method, and the model's names for one need can differ between attempts. Accepted limits are in [KNOWN_LIMITATIONS.md](./KNOWN_LIMITATIONS.md); everything still to build in [BACKLOG.md](./BACKLOG.md).

---

## Lessons learned — the failure catalog

This file is the project's **failure memory**. Every entry is a real production
failure observed in CI logs, the root cause, and where the permanent fix lives.

**How this project "learns":** lessons are encoded as *prompt rules* and
*validators*, not runtime memory. Once a failure mode is caught here, the fix
is permanent — the LLM cannot repeat it because either (a) the prompt now
forbids it explicitly, or (b) a validator blocks the output before commit and
the repair loop forces a retry with error feedback. This is cheaper and more
reliable than runtime learning: zero extra tokens per run, deterministic
enforcement, and version-controlled history.

**Maintenance rule:** when a NEW failure mode appears in production, add a row
here FIRST, then implement the fix (prompt rule or validator), then link it.
This file is the single place a new team member reads to understand why the
prompts look the way they do.

| # | Version | Failure observed (production) | Root cause | Permanent fix | Enforced by |
|---|---------|------------------------------|------------|---------------|-------------|
| 1 | v9 | Generated step defs missing decorators for some feature steps → collection errors | LLM skipped steps when scenario count was high | Self-correcting repair loop: validator errors fed back to LLM, up to 4 retries per file | `_attempt_step_coverage_repair()` in agent2_coder.py + `validate_step_definitions_complete()` in gherkin_analyzer.py |
| 2 | PR #7 | `features/sort-products.feature` paired with `test_sort_products.py` — kebab vs snake_case mismatch → feature not found at runtime | LLM inconsistent about filename casing across files in one plan | Filename consistency validator with auto-correct | `validate_filename_consistency()` in gherkin_analyzer.py |
| 3 | PR #9 | Validator passed but pytest-bdd failed at runtime on `parsers.parse` with empty quoted values | Our validator was more permissive than pytest-bdd's actual `parse` backend | Validator now uses the SAME `parse` library pytest-bdd uses at runtime | `_phrase_matches()` in gherkin_analyzer.py |
| 4 | PR #14 | Orphan `Given/When/Then` lines outside any Scenario block → cryptic collection error | LLM emitted stray steps after the last scenario | Feature structure validator | `validate_feature_file_structure()` in gherkin_analyzer.py |
| 5 | v12 | Stage 1 plan JSON parse failures (markdown fences, trailing prose) | Free-text JSON is unreliable | Structured output: Pydantic schema in the prompt, reply parsed through it, one repair retry | `LLMClient.invoke_structured()` |
| 6 | v12e | Code extraction failed when LLM emitted 6-backtick fences | Model occasionally doubles fence characters | Normalize 4+ backticks to 3 before extraction | `extract_code_from_response()` in agent2_coder.py |
| 7 | v15 | Validator rejected valid cross-file step reuse (step defined in another file) | Validator only looked at the paired step-def file | Cross-file awareness: check pre-existing step-def files on disk too | `validate_step_definitions_complete()` |
| 8 | v17 | `[float(p.replace("$",...)) for p in prices]` when method already returned `list[float]` → AttributeError | LLM ignored declared return types | Type-contract awareness prompt rule | prompts/agent2_coder_generate.md §Type contract awareness |
| 9 | v17 | Invented `.active_option` CSS class on native `<select>` → selector never matched | LLM hallucinated framework-specific DOM patterns | Locator discipline prompt rule (`input_value()` / `evaluate()`) | prompts/agent2_coder_generate.md §Locator discipline |
| 10 | v18 | `@then("I should be on the inventory page")` vs feature's "redirected to the inventory page" → StepDefinitionNotFoundError | LLM paraphrased instead of exact-matching | Exact phrase matching rule with examples | prompts/agent2_coder_generate.md §Step 2 |
| 11 | v18 | `parsers.parse('sort by {key}')` captured quotes into the variable → comparisons always failed | Quote-placement subtlety in `parse` templates | parsers.parse quote-handling rule (`"{value}"` vs `{value}`) | prompts/agent2_coder_generate.md §Step 3 |
| 12 | v18 | LLM re-invented dropdown/wait patterns differently every run → inconsistent, sometimes broken | No shared primitives to call | Generic BasePage helpers (10 at v18, 86 today); prompt lists them | pages/base_page.py + prompt §BasePage helpers |
| 13 | May 2026 | Deleted Jira Test Cases left dead page-object methods forever | ai-update preserves page objects by design | Orphan detection: AST analysis, comment-out with `# AI-ORPHAN:` banners | validators/orphan_cleanup.py |
| 14 | May 2026 | Scan picked up stories from old sprints | JQL had no sprint clause | Sprint scoping: `sprint: "auto"` resolves active sprint via JIRA_BOARD_ID | integrations/jira_client.py `get_active_sprint_name()` |
| 15 | SCRUM-54 | A new login-adjacent feature re-declared `@given("I am on the OrangeHRM login page")`, already defined in the reference `test_login.py` (Agent 3 flagged it) | Believed at the time to be a package-wide collision. Later shown false: pytest-bdd steps are module-scoped fixtures, so modules never collide - the real hazard is the same phrase twice in ONE file, where the second silently shadows the first | Each generated step-def module declares every step its feature uses (self-contained); the duplicate guard flags only same-file duplicates | `validate_no_duplicate_step_definitions()` in validators/gherkin_analyzer.py + prompts/agent2_coder_generate.md rule 14 |
| 16 | PR #149 / #162 | Agent 3 turned PRs red for failures no test showed, and for lines the PR never changed | A predicted failure was treated as a fact | Blocking needs a named failure scenario; a green Agent 4 run on the same commit refutes it (since #200, only a run that executed the app tests; since #212, a red run refutes each prediction whose own scenario passed); unchanged lines only advise | `postprocess_review()` in agents/agent3_reviewer.py |
| 17 | PR #151 | Re-running an old check replayed an outdated reviewer copied onto the PR branch | The workflow checked out the PR head | Agent 3 checks out the base branch | `.github/workflows/agent3-reviewer.yml` |
| 18 | PR #164 | An Impact Review table could read as empty | Jira turned test keys into links | Keys read in every link form; an unreadable or empty review refuses to hand over | `core/impact_review.py`, `core/impact_handover.py` |
| 19 | PR #166 | A renamed label left a broken selector and notes teaching the old wording | No agent writes the reference material | Context-update PR at hand-over (wording; since #173 also passages the story makes untrue) | `core/context_update.py` |
| 20 | PR #169 | A change story's spliced step called a page method that does not exist, after the repair loop | The splice writers lacked the grounding the full-file writers had | Grounding for every model writer + one corrected retry; contract test for new writers | `agents/agent2_coder.py`, `tests/unit/test_splice_grounding.py` |
| 21 | PR #171 | The PR said an orphan was commented out, but the file was not in the PR | The cleanup's change was committed only when a step was added | Commit the file whenever the cleanup changed it | `agents/agent2_impact.py` |
| 22 | PR #172 | No outcome was posted for a reviewed change | Jira re-stored an edited JSON code block in another format | One reader for every format Jira writes; unreadable data warns | `core/json_block.py` |
| 23 | PR #173 | A test the model judged "review" ranked must-update on structure alone | The score ignored the model's verdict | The verdict caps the tier | `rank()` in core/impact_analysis.py |
| 24 | PR #173 | A "not shown" assertion passed while the element was still loading | A probe that waits for the element was used to assert absence | New validator | `validate_absence_not_asserted_with_waiting_probe()` |
| 25 | PR #173 | After an undo the story kept `ai-coded`/In Review and its unshipped tests stayed active | The undo restored the other stories but not this one | Retire unshipped tests, reset labels, card to To Do, retry steps | `_settle_story()` in core/impact_reconcile.py |
| 26 | PR #181 | Agent 2 failed a change story: a step function its revisions and retirement left unused | The cleanup only reported orphan step functions, only after retirements, and commented-out code still counted as a definition | Step functions the change left unused are commented out deterministically after every splice; commented-out decorators no longer count | `comment_out_step_defs_unused_by()` in validators/orphan_cleanup.py, `_extract_decorator_phrases()` |
| 27 | PR #181 | The PR said "All checks have passed" while Agent 4 had not run the newest commit | A workflow-level concurrency group hides a queued run: GitHub shows no check for it | The group moved to the test job, so the waiting run is listed as pending | `.github/workflows/agent4_runner.yml` |
| 28 | PR #181 | A hidden confirmation blamed signed-in state, then a blocked font | Nothing recorded whether the action's request was made or answered; the first fix counted static resources | Failures list the page's action requests (XHR, fetch, navigation) and their outcome | `watch_network()` in pages/base_page.py, core/failure_diagnosis.py |
| 29 | PR #182 | Agent 2's repair loop stalled on an `is_<x>_absent()` predicate and the run failed | Two gates disagreed: the predicate rule demanded a presence wait (is_showing) for an absence question, which the absence rule rejects | `BasePage.is_gone()` - the absence wait; predicate rule, absence rule, repair hint and prompt all name it | `pages/base_page.py`, validators/method_resolution_validator.py |
| 30 | PR #185 | A retry's context update was skipped silently | The 'already proposed' check trusted comment history; a clean-up deleted the undo comment and kept the closed PR's marker | A marker that opened a PR stands only while that PR is open | `_already_proposed()` in core/context_update.py |
| 31 | PR #185 | The change story's own new test failed with 'resolved to 2 elements' | The control was drawn twice inside one card (card + hover overlay); click_in_row clicked the pair | click_in_row clicks the visible copy | `BasePage.click_in_row()` |
| 32 | PR #185 | Agent 1 followed the story over the context notes only by luck of wording | No rule said which wins; the notes describe the app before the change | Both Agent 1 prompts: the story is the intended behaviour | `prompts/agent1_*.md` |
| 33 | PR #186 | A journey story put 10 existing test cases up for review | The model listed every element the story USES as a change seed, and "review" accepted overlap | Using is not changing: a new_behaviour story seeds nothing (in code); review must name what becomes different | `validate_requirement_seeds()`, `prompts/agent0_seeds.md`, `prompts/agent0_adjudicate.md` |
| 34 | PR #187 | Agent 1 rejected a draft twice for following the rule's own advice | The persistent-state rule counted "no row for '<item>'" as a row count, while its remedy asked for exactly that relative absence | Absence of a NAMED entry is relative; bare "no rows" / "no other rows" stay absolute; a test proves the remedy's example passes the rule | `core/test_case_rules.py` |
| 35 | PR #188 | #187 accepted named absence only after listed words (for, of, named ...) | A word list judges phrasing, not meaning: "no row any more for 'X'" was still rejected | "No row(s)" is relative when its clause names an entry the test itself uses (a quoted value or a test-data value), in any wording | `_absence_of_a_named_entry()` in core/test_case_rules.py |
| 36 | PR #190 | A new story's Then step failed in the browser while every older test passed | A re-defined step phrase asserted an extra, unstated state (the search-results view) that its own empty-search scenario does not have | A phrase already defined elsewhere must assert no more than that definition; a Then step asserts exactly its sentence | `validate_reused_steps_keep_their_meaning()`, prompt rule 5 |
| 37 | PR #190 | Two JIRA lines on every generated scenario | The model's bare `# JIRA: KEY` is not a marker (no hash), so the real one was inserted beside it | Complete the bare line in place | `_bare_key_comment_above()` |
| 38 | PR #193 | Agent 2 failed a story at the final gate without a single repair attempt | The rule from #36 worded its errors `<file>: step ...`; the repair loop routed only `<rule> in '<file>':`, so it dropped them | Every repairable error is routed to the generated file it names, whatever its wording; the step-definition prompt shows the committed body of every Then step the feature reuses | `_route_to_generated_file()`, `_build_reused_then_steps_block()`, `tests/unit/test_every_repairable_error_is_routed.py` |
| 39 | PR #199 | `ai-update` failed at the final gate on step functions no model wrote | The update kept the step file as it was; the orphan cleanup only reported functions whose last use it removed | `run_update()` comments out the step functions the update left unused, as the change-story splice already did | `comment_out_step_defs_unused_by()` in validators/orphan_cleanup.py |
| 40 | PR #199 | The step-coverage check accepted a step defined only in a sibling module | It pooled every step-def module of the batch; pytest-bdd steps are module-scoped, so runtime cannot see them | Pool = the paired module + `tests/step_defs/conftest.py` + `tests/conftest.py`, exactly what runtime resolves | `validate_step_definitions_complete()` |
| 41 | PR #200 | `reconcile.closed_scans` changed nothing | The setting was configured but never read; the undo was hard-wired to the second sighting | Reconcile counts the markers for this exact close and reverts after `closed_scans` scans | `reconcile_story()` in core/impact_reconcile.py |
| 42 | PR #200 | The golden-rule guard missed newer prompts | It listed five prompt files by name | It globs `prompts/agent*.md` | `tests/unit/test_committed_tree_resolves.py` |
| 43 | PR #200 | A change story's cost table left out Agent 0 | Agent 0 never posted its cost, and Agent 1's reset would have discarded it | Agent 0 posts its analysis and context-update cost; Agent 1 ignores Agent 0's entries when deciding to reset | `_post_usage()` in agents/agent0_impact.py, `has_usage_comments(ignore_agents)` |
| 44 | PR #200 | Test cases carried no Jira Components | `create_test_case` had no way to set them | Test cases carry the story's Components; a project that rejects them still gets the test case | `create_test_case(components=)` |
| 45 | PR #200 | A notes-only context-update PR went red on a live-site flake | Agent 4 ran the browser on every PR, whatever it changed | A PR changing only prompts, docs or Markdown runs the unit suite only and posts no report; Agent 3 takes no runner evidence from it | `core/test_runtime.py`, `pr_changes` step in agent4_runner.yml |
| 46 | PR #201 | Two stories open at once could conflict, drop each other's methods, duplicate a scenario, or flake each other's E2E | Every story branches from main, Agent 2 writes whole files, dedup reads only main, and all PRs share the live app and accounts | Agent 2 waits while another open PR changes one of its files or adds one of its scenarios; browser runs take turns across PRs | `core/in_flight.py`, `scripts/e2e_turn.py` |
| 47 | PR #201 | Duplicate detection by title never matched a pipeline-created test case | The stored summary is `[Positive] <title>`, the scenario is `<title>` | The title fallback compares without the `[type]` tag | `plain_test_case_title()` in `classify_against_index()` |
| 48 | PR #205 | Agent 0's "Print the report; write nothing" with no story key handed reviews over for real, and reconcile undid stories in a dry run | The workflow passed no `--dry-run` to the scan, `scan()` and the hand-over had no dry run, and reconcile had none; a one-story run reconciled every story, and drift ignored a story key | One meaning for dry run in every job: the real code runs against adapters that perform no writes (reads allow-listed, so a new operation is intercepted); story key passed to reconcile; drift refuses a story key; a test fails if a job a manual run can start ignores `dry_run` | `core/dry_run.py`, `tests/unit/test_dry_run.py` |
| 49 | PR #209 (SCRUM-206) | A change story removing a field went green against an application that still had the field | The revised tests just stopped using the field; nothing asserted it was gone, because nothing made Agent 1 say which test verifies each acceptance criterion, and nothing checked it | Criteria read from the story and mapped to tests; a removal, rename, restriction or limit needs an absence, refusal or rejection step; Agent 2 keeps that step, asserts it, and checks a removed element on a page proven loaded | `core/acceptance_coverage.py`, `validators/absence_claims.py` |
| 50 | PR #212 (SCRUM-206, PR #211) | A reviewer finding kept a PR blocked after its own scenario passed | The runner rule was whole-run: one unrelated red test (an HTTP 503 from the site; a change story is red by design before deployment) kept every prediction blocking. The finding itself was about a BasePage helper whose docstring says it handles the case, and the reviewer never saw that docstring | A red run refutes each prediction whose own scenario passed (junit report); the prompt shows the docstrings of the BasePage helpers the diff calls | `apply_runner_evidence()`, `runner_evidence_for_head()`, `base_page_helpers_called()` in agents/agent3_reviewer.py |
| 51 | PR #213 | Five of seventeen tests failed on HTTP 503 from the application in one CI run, while the site loaded in a browser | From CI the site refuses some requests in short bursts; `navigate()` failed on the first 503 and nothing re-ran a test whose own request (an add-to-cart call) got one | A 5xx/429 page load is retried with backoff; Agent 4 re-runs a test only when its failure names a 5xx/429; the report keeps each test's final attempt | `BasePage.navigate()`, `agent4_runner.yml`, `scripts/collapse_junit_reruns.py` |
| 52 | F-31 (SCRUM-187, SCRUM-202, SCRUM-206) | 41 of one story's 71 comments were cost bookkeeping, and every report repeated the growing cost table | The story was used as the agents' database: each run posted its machine-read entry as a comment, Agent 5 rendered all of them again, and Agent 0 copied the Impact Review's data onto the story. Data for the agents and text for people shared one channel | Machine-read data in hidden issue properties; people read each fact once - one cost comment per attempt edited in place, a line pointing to it in the report, the outcome and the delta inside the comment of the same event; a re-run with the same results posts nothing | `core/usage_ledger.py`, `agents/agent5_reporter.py` (`report_fingerprint`), `agents/agent0_impact.py` (`_with_delta`, `save_outcome`) |
| 53 | PR #239 (SCRUM-268 to SCRUM-271) | Cart scenarios failed in 4 of 8 runs in one morning with no test change: an add or remove click did nothing | A page reached by a click was acted on as soon as its element showed; the script that handles the control arrived 7.6 s later (trace). `navigate()` waited for the load event, a click-navigation did not - two ways to reach a page, two meanings of "ready" | Every action helper waits for the load event first, bounded and fail-open, with a guard test; `navigate()` needs the document only, then the same bounded wait (its strict load wait had failed a served page on one slow resource); a page never served is an outage; row and hidden waits name the page's requests on failure | `BasePage._wait_for_page_scripts()`, `navigate()`, `_network_evidence_on_failure()` in pages/base_page.py |
| 54 | PR #242 (SCRUM-272 to SCRUM-281) | A night with 17 of 17 failures raised ten defects; the next night all passed | Pages were served without the application's content. The run read only what the TESTS saw; "more than ten failures" was a guess at an outage that switched the retry off, and one failure was enough for a defect | Ask the application directly (pages and elements that are always there, waiting for it to come back); not up - every failure an outage with what was served; up - rerun every failure; a defect only for a test that failed twice | `core/app_probe.py`, `scripts/app_probe.py`, `finalise_junit --app-probe`, `defects.only_after_retry` |
| 55 | PR #244 (SCRUM-276 to SCRUM-280) | Five defects pointed at nothing: "test case: not marked" | Traceability lived in the description text, and only a scenario marker could supply it - while the reference files are kept free of markers on purpose (a marker makes them a revision target) | Real links (blocks the test case, relates to the story) and the story's components; a chain of sources - marker, the feature file's one story, a configured owner for unmarkable files - and an untraced defect labelled and alerted, never silent | `trace_of()`, `_trace()` in core/defects.py; `defects.trace_owners` |
| 56 | PR #263 (SCRUM-284) | Both scenarios timed out clicking a menu link; the reviewer blocked over a method "that may not exist" | The test case said "navigate to the home page, then click"; the generated Background only clicked - every test starts on the browser's empty page. No check read what a scenario's first step does, and the reviewer saw only the diff | Agent 2 rejects a first Given/When step whose first page-object call never navigates; BasePage refuses an action on the empty starting page at once, with a message naming the cause; the review prompt lists every page-object method the step definitions call, with signature and docstring | `validate_scenarios_open_a_page_first()` in validators/opening_step.py; `BasePage._refuse_the_empty_starting_page()`; `page_object_methods_called()` in agents/agent3_reviewer.py |
| 57 | SCRUM-379 (Run H) | A step `When I click the <control>` scrolled the window by script and clicked nothing; the scenario would stay green with the control missing | The inventory had no key for the control and the model stood in for it by producing its outcome; no check compared what a step says it does with what its definition does | Agent 2 rejects a Given/When step worded as a click whose page-object calls never click (through the class and the base class); the prompt says a missing element is left out, never simulated | `validate_click_steps_click()` in validators/action_steps.py; `prompts/agent2_coder_generate.md` rule 15 |

### Gates must agree with each other

Each validator is tested on its own, and that is not enough: in A3 two of them
gave the model opposite instructions for one absence check, so no rewrite
could pass and Agent 2 failed with every individual test green.
`tests/unit/test_gate_remedies_agree.py` runs the real Agent 2 gate on the
canonical shape of each common concern (presence, absence, a waiting reader,
readiness, a row listed or gone, an exact count, "are there any") and on each
known wrong shape, and requires every remedy a gate names to pass the
whole gate. **When you add a validator or change a remedy, add its canonical
shape and its wrong-to-right pair there.**
