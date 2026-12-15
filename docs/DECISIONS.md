# Architecture Decision Records

Consolidated ADRs, newest first. Each section is an immutable decision record; later notes are appended, history is not rewritten.

ADR-001 to ADR-007 were recorded before this file existed and were not carried
over. Where a record below cites one, the current description is in GUIDE.md:
ADR-004 (choreography over orchestration) under [Architecture](./GUIDE.md#architecture),
ADR-005 (the Jira label state machine) under [State management deep-dive](./GUIDE.md#state-management-deep-dive).

---

## ADR-026 — A story starts only if it can finish within the budget left

### Status

Accepted (2026-12).

### Context

The spend budgets (ADR-023, F-24) are checked before every model call, so a
story that runs out stops at the call that crosses the limit - in the middle of
Agent 2's coding, leaving a half-made pull request and a person who learns the
budget was short only from the hold. Each agent's runs cost about the same, so
the cost of a story's remaining steps is knowable before they start.

### Decision

Before Agent 1 drafts and before Agent 2 codes, the step and every later step
until the report (Agent 2, Agent 3, Agent 5) are estimated - the 75th
percentile of each step's recent successful runs, recorded on the pipeline
health issue, else `budget.estimates_usd` - and compared with what is left:

- the story's budget cannot cover the rest: not started, held with one
  `[budget:preflight]` comment (estimate, what is left, what to raise);
- today's budget cannot cover the step: it waits for tomorrow - not held, not
  red - with one comment a day and one health alert.

A person can ask the same question at any time: `scripts/budget_estimate.py`.

### Consequences

- No story stops half-way for a budget its estimate could have predicted; the
  call-time check stays as the backstop for runs that cost more than estimated.
- The hold is the existing one: removing the label allows one more budget.
- Estimates follow the pipeline's real costs without configuration; the
  defaults only cover the first runs of each step.

---

## ADR-025 — The agents write as their own identity: a GitHub App, set up in the job

### Status

Accepted (2026-10).

### Context

The agents wrote to the repository with `GH_PAT`, the token of the person who
reviews their work (ADR-008 chose a personal token because the built-in
`GITHUB_TOKEN`'s pull requests do not trigger workflows). GitHub records the
token's owner as the author, and lets no author request changes on or approve
their own pull request (N10, seen on PR #221): the reviewer had to use `/fix`,
merging needed a ruleset bypass, and a required approval (F-26) could not be
enforced. A personal token also expires and must be rotated by that person.

### Decision

1. **The agents' writes come from a GitHub App**: an installation token per
   job, for this repository only, asking for exactly what the agents do
   (contents and pull requests write, issues write for conversation comments,
   actions read). Its pull requests trigger workflows like a personal token's;
   they are `<app>[bot]`'s, so a person reviews them as a colleague's work.
2. **Identity is a credential, not code.** One step,
   `.github/actions/agent-identity`, makes the token; every job that writes as
   the agents uses it, and `agents/` is unchanged. On another repository host
   the same place holds that host's bot identity (REUSE_FOR_NEW_PROJECT).
3. **Fallback only when the App is not configured**, never when it fails: an
   App that cannot make a token fails the run, because a quiet fallback would
   turn the agents back into a person unnoticed. Until the App exists,
   `GH_PAT` works as before, with a warning in every run.
4. **Trusted code holds the key**: the step is always taken from `main` or a
   pull request's base, never from the pull request being analysed.
5. **No expiry to watch**: a per-run token is not an expiry alert; what can
   break is the App itself, and that fails the run.

### Consequences

- Request changes starts the review fix; Approve and a required approval
  work; the owner no longer needs to bypass rulesets to merge agent work.
- The App must be on the branch ruleset's bypass list to create branches.
- A job must finish inside the token's hour; every agent job ends within 30
  minutes, and a test fails a longer timeout.
- Agent 3's review and Agent 5's report keep the built-in token
  (`github-actions[bot]`): they need no review of their own.
- Supersedes ADR-008's choice of a personal token for the agents' writes; its
  reason - the cascade - is kept.

---

## ADR-024 — A story says each thing once: agents' data hidden, one cost comment per attempt

### Status

Accepted (2026-10).

### Context

The story was the agents' database as well as the place people read (N11).
Every agent run posted its machine-read cost entry as a comment, and Agent 5's
report rendered all of them again - a table that grew by one row per run and
was repeated in every report. On SCRUM-187, 41 of 71 comments were
`[LLM-USAGE]` / `[LEDGER-RESET]`. Agent 0's report on a change story copied
the Impact Review's data block onto the story; a re-analysis posted its delta
and its report as two comments; the no-Component note repeated the report's
own line; Agent 0's outcome was a second comment at the moment Agent 5
reported. Watchers were emailed for each.

### Decision

1. **Data the agents read back is kept apart from what people read**: hidden
   issue properties (append-only keys with the time, so two runs never
   overwrite each other). People read each fact once.
2. **One cost comment per attempt, edited in place** - not a comment per run,
   and not a table in every report. It is current after every run, so a story
   that stops early still shows its cost; Agent 5's report points to it in one
   line. A new attempt closes the old comment with a line saying why; nothing
   is deleted. A refused edit never becomes a new comment per run.
3. **What happens in one event is one comment**: a re-analysis's delta is part
   of its report; the outcome of Agent 0's prediction is a line of Agent 5's
   report; the no-Component advice is in the report's own line.
4. **Repeating the same thing is not reporting**: Agent 5 posts nothing for
   the same commit with the same results.
5. **Only duplicates go.** A note that is the only record of a check (the
   context update's "no update needed") stays; the change story's report keeps
   its table, because the review does not show the scenarios or the tests not
   judged.
6. **The tracker decides, not the code paths**: with issue properties and
   comment editing (optional capabilities) the property ledger is used;
   without them, or with `usage_ledger.store: comments`, everything works as
   before. Stories costed before keep their comments, counted until their next
   reset.

### Consequences

- A story's comments are its events: reports, decisions, blocks, and one cost
  comment per attempt. SCRUM-202's 14 comments would have been 4.
- The figures live in properties a person does not see in the issue view; the
  cost comment, Agent 5's line and the tracker's REST API show them.
- Editing without notifying needs a Jira project administrator; otherwise each
  edit notifies, as each comment did. Two runs opening an attempt at the same
  moment can post two cost comments (L43).

---

## ADR-023 — Production readiness: a watched health issue, a nightly run with defects, flakes recorded, spend budgets

### Status

Accepted (2026-10).

### Context

The pipeline could fail without anyone being told (N1-N4, L14, L22): no run
tested `main` unless a pull request opened; a test failing on `main` reached
nobody; a scheduled agent failing run after run, or an expired credential, was
visible only as red runs in the Actions tab; nothing limited model spend, and
a spent provider budget stopped every agent at once. A failure caused by the
application being down read like a test failure, and a test that failed one run
in ten turned PRs red with no record of it.

### Decision

1. **One tracker issue, watched, that only speaks on a change.** Alerts open
   and close with one comment each; the description is the current picture.
   People are told by the tracker's own watch notifications - no new channel
   to configure. The one problem it cannot report, the tracker's own
   credentials, fails the health check's run so GitHub notifies its owner.
2. **The suite runs on `main` every night**, takes its turn on the live
   application, and its failures become defects - one per test and cause,
   updated on a repeat without a comment, flagged once when the test passes
   again. A person closes a defect; the pipeline never does.
3. **What the run learned is written into `junit.xml` once** (`outage`,
   `flaky`, `outage_recovered`, `retried`) and every reader asks the same
   helper, so the summary, Agent 5, Agent 3 and the triage never disagree.
   An outage is neither a pass nor a failure; a pass only on the retry counts
   as passed, is recorded, refutes no prediction and is not "passing again".
4. **A failed test is retried once**, and the job's result is decided after
   the retry; quarantine stays a person's decision.
5. **Spend is limited before it is spent.** Every model call asks the budget
   first; the stop is a `BaseException` so no recovery path can swallow it and
   report a different problem. A day's total is the sum of append-only records
   (one hidden issue property per run), so concurrent runs never overwrite each
   other. A story over budget is held by a label a person removes.
6. **Tracker features beyond the Protocol are optional capabilities**: an
   adapter without them keeps every existing behaviour.

### Consequences

- A person watches one issue instead of the Actions tab.
- The nightly run costs browser minutes, no model calls; the health check
  costs one short call per model the agents use (or none with `model_check:
  models`); it asks the output room the agents ask, so a provider that refuses
  a request its remaining credit cannot cover refuses the probe too (#291).
- Concurrent runs can overshoot the daily budget by what each spends (L36);
  stopping earlier would need a lock the tracker does not offer.
- A test failing with a new cause opens a new defect; the old one waits for a
  person (L37). A real failure that coincides with an unrecovered 5xx reads as
  an outage, the same rule as the re-run (L41).
- Agent 3's runner wait may end before a run with retries (L39): the
  prediction then keeps blocking - the safe side.

---

## ADR-022 — Story state and scans: each story's cost, one scan budget, nothing revised twice, a closed PR sets the story back

### Status

Accepted (2026-10).

### Context

Running several stories in one scan, and several changes at once, left six
gaps (G1, G2, G8, M1, M2, M3): a failed story's model cost landed on the next
story; up to six stories were started in a 10-minute job; an edit no plan named,
or a pull request opened during generation, was not checked against the other
open PRs; two change stories could revise one test case before either had a
PR; Agent 3 gave up on a runner result still queued for the browser; and a new
story whose PR was closed unmerged stayed coded and In Review.

### Decision

1. **Each story pays for itself.** Every story an agent runs is wrapped
   (`story_usage`): the counter starts at zero, and what a failed run spent is
   posted on that story as `<agent> (failed)`.
2. **A scan finishes what it starts.** `max_stories_per_run` is one budget for
   the three passes; no story starts after `scan_deadline_minutes`; the job
   timeout is sized from measured run times. The rest wait for the next scan.
3. **The last check sees every file.** Right before the branch, a fresh look at
   the open PRs against every file the run commits, whoever wrote it.
4. **One test, one change at a time.** A review row is blocked by any change in
   progress (open PR, handed over, or an open review listing it), and the
   hand-over refuses a test another change is still revising - it waits and
   retries by itself rather than asking a person to remember.
5. **The reviewer waits as long as the queue can.** Agent 3's wait is Agent 4's
   turn cap plus one run, tied to the workflows by a test.
6. **A rejected PR is a decision, not a retry.** A new story whose PR closed
   unmerged is set back with its approval removed - it is not coded again by
   itself; re-approval is the retry. Its test cases are kept.

### Consequences

- Cost per story is exact, failures included; scans never die mid-story.
- A wait found at the last check has spent generation calls (L6).
- Agent 3 can take up to 30 minutes on a PR whose only blocker is a predicted
  failure; most reviews never wait.
- A closed PR needs a person to re-approve before the story is coded again.

---

## ADR-021 — Planned inventory entries, new pages, shared elements listed once

### Status

Accepted (2026-10).

### Context

The inventory comes from crawling the live application, and Agent 2 may use
inventory keys only. A test for an element not deployed yet could not be
automated (L19); a new page was not crawled at all, and nothing said it
existed (L25). The first nightly inventory-update PR (#228) also showed the
crawl counting an element as covered only by its own page's selectors: a
footer field already in the inventory under one page's key was proposed again
on four other pages under a new name (G14).

### Decision

1. **Planned entries are declared, not guessed.** A person adds an element - or
   a page - from the design with the selector it promises
   (`scripts.plan_inventory`); it is declared `planned` (a page also
   `planned_page`, with at least one planned element). Agent 2 may use it and
   its PR names it; every checker reads it as not live yet, never drift.
2. **Deployment confirms it, nothing else.** The nightly update confirms a
   planned key the crawl finds; it never removes one, and does not touch a
   planned page until one of its planned keys is found - a 404, a redirect or
   a placeholder at the url is not the page. A confirmed planned page is
   crawled like any other, so its other live elements arrive the same night.
3. **One element, one key.** The crawl marks what other pages' live keys cover,
   with the owner's name; such an element is listed with that key, never added
   again. A new element found on every page checked (at least
   `layout_min_pages`) is a shared section no key covers yet: listed once, not
   added to each page. Moving a shared section to an `always` page stays a
   person's call.
4. **New pages are listed, not invented.** Same-origin links to paths no
   inventory url matches are listed; adding the entry is a person's decision.

### Consequences

- Tests can be written before deployment; they are red until it, and the PR says so.
- The nightly PR stops proposing duplicates of shared sections.
- Limits: L32 (a page nothing links to is not found), L33 (a planned selector the
  deployment does not match stays planned), L34 (a shared element reachable from
  one page object until moved to an `always` page).

---

## ADR-020 — No approved test case is dropped in silence

### Status

Accepted (2026-10).

### Context

When Agent 2 could not automate an approved test case - an element missing
from the inventory, a step the page cannot show, a scenario it could not pair
with its test case - the model left it out and said so in the plan's `notes`,
which were printed only in a dry run. The story still got `ai-coded`, and the
board said it was coded. The duplicate check's title clash (a test case titled
like another test case's scenario) and `ai-update`'s unmarked match were only
logged. A change story's splice checked its revisions; nothing checked a new
story.

### Decision

1. **Coverage is read from the files**, not from the model: after generation,
   every approved test case the run was given must have a scenario carrying
   its marker (`agents/agent2_coverage.py`). The same rule runs in `run()`
   (new, regenerate and change stories) and `run_update()`.
2. **A partial result still ships, and says so.** The pull request opens with
   what was automated; its body and one `[agent2:incomplete]` story comment
   name each uncovered test case with the plan's reason, and the story gets
   `ai-incomplete` beside `ai-coded`. Refusing the whole story instead would
   throw away the automated part and leave nothing to review while a person
   fixes one test case.
3. **Nothing automated, nothing opened.** A run that would cover none of the
   story's new test cases is refused by the final gate (`core.blocked`).
4. **The gap is filled by the existing flow:** after the cause is fixed and the
   PR merged, `ai-update` appends only the missing scenarios; the run that
   leaves none uncovered removes `ai-incomplete`.
5. **Covered is not the same as fine:** an outdated scenario, a scenario with no
   marker, and a scenario no test case pairs with are listed for a person, but
   do not make the story incomplete.

### Consequences

- The board can be queried for partly automated stories (`ai-incomplete`).
- A test case keyed in a shape no marker can hold (not `PROJ-123`) is reported
  with that cause rather than shipping untraceable.
- One scenario covering two test cases (allowed before) now lists the second as
  not automated: a marker holds one key, so it could never be maintained.
- Limits: L30 - the reason is only as good as the plan's `Skipped:` line; L31 - a
  marker on the wrong scenario counts as coverage (pairing is by title).

---

## ADR-019 — The app notes follow every story, and stay small

### Status

Accepted (2026-10).

### Context

Agent 1 learns the application from `prompts/app_context/`; Agent 0's context
update was the only writer, and only at a change story's hand-over, and only
to replace wording or rewrite a passage the story made untrue. A new feature
never reached the notes; a removed element stayed "stale" in the inventory for
ever; the rewrite call read every module whatever the story touched; and
nothing measured how large the notes - which go into every prompt - had grown.

### Decision

1. **One selection rule** (`core.app_context.select_note_modules`) for every
   reader: `core.md` plus the story's Component modules, all of them when none
   match. The rewrite call reads only that, and the pages those Components
   select; a rewrite of a file it was not shown is dropped.
2. **Additions when a story merges** (Story Done on merge): its feature is live
   and tested, so its facts - rules, limits, messages, flow, test data - are
   proposed for its Component modules (a new module for a new Component). Every
   line the notes already state is dropped by a deterministic check, not by the
   model. A reviewed pull request, once per content of the story and its test
   cases (an update that edits only the test cases is proposed again).
3. **A removed element is declared, not left stale.** The hand-over adds it to
   the page's `removed` list; every checker reads missing as expected and
   present again as drift; the nightly inventory update deletes the key once no
   code names it.
4. **A size budget per module**, enforced by the unit suite; repetition is
   reported. Condensing stays with a person: no model rewrites a whole module.

### Consequences

- The notes keep up with what ships, one reviewed PR per merged story at most.
- A removed element costs nothing at night once its change is deployed.
- A notes PR that grows a module past its budget cannot merge green until the
  module is condensed.
- Limits: L27 (condensing by hand), L28 (two notes PRs on one module), L29 (a
  removed key still offered to Agent 2).
- Two more schemas (26): `NoteAddition`, `NoteAdditions`; `NoteRewrites` gains
  `removed`.

---

## ADR-018 — The nightly crawl proposes the inventory update as one pull request

### Status

Accepted (2026-10).

### Context

Every agent reads the page inventory, and the nightly drift job already
measured what was wrong with it - stale selectors, live elements no selector
covers - but nothing in the pipeline wrote it back. A new feature's elements
never reached the inventory, so Agent 2 (which may use inventory keys only)
left those test cases out; dead keys stayed; a changed selector waited for a
person to run scripts by hand.

### Decision

1. **A pull request, never a direct write.** The inventory is a claim about the
   application; a person merges it after checking the names and Agent 4's run
   on the PR (the suite runs against the updated inventory).
2. **Selective edits, never a regeneration.** Curated notes, families and
   conditionals stay; only the keys below change.
3. **Every rule errs toward leaving the inventory alone.** A stale selector is
   replaced only when the crawl finds the element the generator names the same,
   with a durable selector; a stale key is removed only when no code names it -
   any string literal under `code_dirs` on `main` (over-wide on purpose) or on
   an added line of an open pull request (a story in flight) - and it is not
   the row family; when the open pull requests cannot be read, nothing is
   removed. A key code names is kept and listed (a page object needs a
   selector, or an absence test needs the key). A page with most selectors
   stale is not edited at all: an error page, an outage or a redesign is a
   person's call. A crawl that measured no page, or a report older than
   `uncovered_max_age_hours`, proposes and closes nothing.
4. **Additions follow the existing proposal rules** (`refusal_reason`), with the
   generator's own names, selectors **and declarations** (`multi_match`,
   `conditional` - without them an added family reads as ambiguous and a hidden
   element as stale the next night), capped per page. Elements the generator
   flags for review (no durable handle, `>> nth=` members, hidden when crawled)
   are listed, never added - since 15 Dec 2026 a member of a shared selector is
   first given a handle of its own (a runtime-id link family as one
   `multi_match` key, otherwise its own text), so only what has none is pinned
   by position; so is an element gone when the crawl reads the page
   a second time (content that rotates per visit, such as an ad slot - added 1 Dec
   2026 after one such button was proposed on a different page each night).
5. **One proposal at a time, never by deleting branches.** An untouched
   proposal is closed (`RepoHost.close_pull_request`, a new operation) when a
   fresher one replaces it or nothing is left; each proposal has its own dated
   branch, so a repository that forbids branch deletion still works (old
   branches are deleted best-effort). A proposal a person committed to - or
   any PR on the prefix without the marker - is never touched and no second one
   is opened; it gets one comment per new finding. The body records the hash of
   the file it wrote, which is how the two are told apart.

### Consequences

- The inventory keeps up with the live application with one review a night at
  most; Agent 2 sees a new feature's elements once the PR is merged.
- A renamed element arrives as an added key plus a removed or kept old key
  (L26), and a new page is not discovered (L25): both stay with a person.
- The manual proposals route stays for one-off use; both share one refusal rule.
- `RepoHost` gains `close_pull_request` (20 operations).

---

## ADR-017 — Agent 2 fixes what a pull request's reviewer asks for

### Status

Accepted (2026-10).

### Context

No workflow listened to pull request reviews or comments, so a person's review
comment on an Agent 2 pull request was read by no agent. The reviewer either
fixed the code by hand - and the validators that every generated file passes
never saw the edit until Agent 4's run - or added `ai-regenerate`, which throws
away the whole pull request for a one-line change.

### Decision

1. **Agent 2 owns the fix, not Agent 3.** Agent 2 has the prompt context, the
   repair loop and the final gate; Agent 3 stays an independent reviewer and
   never grades its own fix.
2. **Explicit trigger only:** a "Request changes" review on an `auto/*` pull
   request, or a comment starting with `/fix`. Ordinary comments and approvals
   are conversation, not instructions.
3. **Only people with write access, never a bot** (author association in the
   workflow), so no agent can start it - Agent 2's own summary comment
   included.
4. **The approved test cases are the specification.** One model call decides
   fix / decline / no_change per comment; a comment asking to verify something
   the test cases do not state is declined and pointed at the test case and
   `ai-regenerate`. A feature file must keep its scenarios, titles and markers.
5. **Only the story's own files** - those the pull request added, the feature
   files whose every scenario marker is one of the story's test cases (with
   their step definitions; an `ai-regenerate` or `ai-update` pull request
   modifies files that already existed), and page objects it extends.
   Ownership is read from the markers, not the file status. A file holding
   another story's scenario (a change story splices them) and reserved or
   framework files are never regenerated.
6. **The same gate as a new pull request:** the repair loop, then
   `_validate_generated_files()`. Anything failing, or a repair reaching a file
   that is not editable: nothing is pushed and the reviewer is told why, rule by rule.
7. **Push to the same branch**, so Agents 3, 4 and 5 run again; reply in each
   comment's thread; one `[agent2:review-fix] <review|comment> <id>` summary
   that also stops a second run on the same review.

### Why not the alternatives

- **Act on every comment:** questions and praise would trigger model calls and
  pushes; a reviewer could not discuss without changing the code.
- **Open a new pull request per fix:** the review thread and Agent 4's history
  would split across pull requests for a one-line change.
- **Let Agent 3 apply its own suggested fixes:** a reviewer that edits what it
  reviews loses its independence, and its findings are not instructions.

### Consequences

- Two more `RepoHost` operations (19): `get_review_comments` (read) and
  `reply_to_review_comment` (write); a new adapter implements both.
- Two more schemas (24): `ReviewFixDecision`, `ReviewFixPlan`.
- A tenth workflow, `agent2_review_fix.yml`, checked out from `main` like
  Agent 3, pushing with `GH_PAT`; one fix at a time per pull request, at job
  level so the events it skips (Agent 2's own replies) never cancel a waiting
  `/fix`.
- The fix's cost is posted to the story as "Agent 2 (Coder, review fix)".

---

## ADR-016 — Agent 3: a predicted failure is judged on its own scenario

### Status

Accepted (2026-10, PR #212).

### Context

Agent 3 blocks only for a named failure, and a green Agent 4 run on the same
commit refutes a predicted failure (PR #149/#162, #200). The rule was whole-run:
any red test kept every prediction blocking. On PR #211 one test failed on an
HTTP 503 from the application, and a change story's PR is red by design until
the change is deployed (its absence test fails, ADR-015). The finding that
blocked predicted a failure in a scenario that passed. It was also about a
BasePage helper whose docstring says it handles the case - a file the reviewer
is told not to speculate about, but was never shown.

### Decision

1. A finding names the scenario it predicts a failure in (`scenario`, optional;
   or quoted in its failure scenario).
2. For a red run, Agent 3 reads the run's junit report and refutes a prediction
   whose scenario passed - every run of it, for an outline. A green run refutes
   every prediction, as before.
3. No scenario, no match, or no readable report: the whole run decides, exactly
   as before. No evidence is never treated as good evidence.
4. The prompt shows the signature and docstring of every BasePage helper the
   pull request's added page-object lines call.

### Why not the alternatives

- **Ignore red runs caused by outages only**: covers the 503, not a change
  story's expected red before deployment.
- **Let Agent 5 re-judge Agent 3's findings**: two agents would own one verdict.
- **Show all of BasePage**: ~90 helpers of docstrings in every review, for the
  handful a diff calls.

### Consequences

- One more read operation on `RepoHost` (17); a new adapter implements it or
  returns None (Agent 3 then judges the whole run).
- A finding that names no scenario, or names it wrongly, keeps blocking on a red
  run: a false block costs a person a look; a false refute would hide a defect.

---

## ADR-015 — Every acceptance criterion is verified by a test that can fail

### Status

Accepted (2026-10, PR #209, after validation story SCRUM-206).

### Context

A change story removed a field. Agent 0 found the three tests that used it, a
person approved two and retired one, and Agent 1 revised the two so that they
stopped using the field. It added one new test for the story's other new
behaviour. No test asserted the field was gone, so every test passed against an
application that still had it: a green run that proved nothing about the first
criterion. Agent 1 had been told to add tests "only for criteria no revised
test covers", but nothing made it say which criterion each test covers, and
nothing checked the answer. A removal is the easiest criterion to skip: once the
old tests stop using the thing, they all look as if they cover the story.

### Decision

1. **The criteria are read from the story, not from the model**
   (`core/acceptance_coverage.py`). A criterion the model forgets would never be
   checked.
2. **Agent 1 returns a coverage map** (`coverage` on `TestCaseList` and
   `ImpactAwareDraft`): every criterion with the test case(s) of the answer that
   verify it. A missing criterion or an unknown citation sends the draft back
   once, then writes nothing - the existing test-case rule mechanism.
3. **Some criteria can only be verified by watching something not happen**, and
   carry an obligation: removed, replaced, renamed, hidden or "no longer" -> a
   step asserting the old thing is absent, naming it; only X can / Y cannot -> a
   step showing the refusal; a limit or validation rule -> a step showing the
   violation rejected. In impact-aware mode a revision counts only if it carries
   that step; an unchanged existing scenario may be cited only for a criterion
   without an obligation.
4. **One definition of "states absence"** (`validators/absence_claims.py`), used
   by Agent 1 to accept the step and by Agent 2 to keep it: a scenario must carry
   its test case's absence step, a Then step worded as absence must assert
   absence, and an absence predicate on a permanent element (not `conditional`
   in the inventory) proves its page is loaded first.
5. **The removed element's inventory key stays**: it is how the absence test
   finds what must be gone (F-11 marks it instead of deleting it).

### Why not the alternatives

- **A prompt rule alone**: the prompt already said to cover the criteria; the
  model satisfied it by impression. A rule nothing checks is a suggestion.
- **Let the model list the criteria**: the criterion it skips is exactly the one
  it would also leave out of its own list.
- **A model call to judge coverage**: a second model checking the first can
  share its blind spot, costs a call per story, and cannot be pinned by a unit
  test the way a deterministic check is.
- **Check Agent 2's code only**: by then the approved test case has no absence
  step to carry; the gap starts in the test design.

### Consequences

- A change story's absence test fails until the change is deployed - the
  correct red, tracked with the other pre-deployment failures (L20, F-17).
- The obligation is read from the wording; a criterion phrased without the
  usual words is checked only for being mapped (L24). The `[agent1:coverage]`
  comment shows the map at the approval gate.
- A draft that misses an obligation costs one more Agent 1 call; a scenario
  that drops an absence step costs one more scenario call or a repair attempt.

---

## ADR-014 — Stories in flight: wait for the other pull request, and take turns on the live app

### Status

Accepted (2026-10, PR #201; the pull-request browser gate it relies on is #200).

### Context

Every story branches from `main`, and Agent 2 writes whole files. Two stories
whose pull requests are open at the same time cannot see each other's work:
both may rewrite one page object (a merge conflict, or the second merge silently
drops the first one's methods), create one new file, or generate one scenario
(duplicate detection reads `main`, where neither is yet). Their E2E runs also
share one live application and its accounts, so persistent state such as a cart
leaked between them and produced flaky failures.

### Decision

1. **Wait, never merge or rebase.** A story whose plan writes a file another
   open PR changes, or whose test cases another open PR already adds as
   scenarios, waits: nothing is generated or committed, labels are unchanged,
   one `[agent2:waiting]` comment says why, and the next scan retries
   (`core/in_flight.py`). The scenario check runs before the plan, so it costs
   no model call; the file check needs the plan. `ai-update` checks its files
   before any model call.
2. **The story's own branches never count** (`auto/KEY-…`, `-updateN`,
   `context-update/key`), so a re-run is never blocked by itself.
3. **Fail open.** If the open PRs cannot be read, the story proceeds as before:
   the guard prevents a conflict, and must not stop work on an API hiccup.
4. **Browser runs take turns**, first come first served by run id
   (`scripts/e2e_turn.py`), polled every 30 s and capped at 900 s, then the run
   proceeds. A shared concurrency group was rejected: GitHub cancels a pending
   run when a newer one queues, and the sweeper reads a cancelled run as a
   stalled PR.

### Why not the alternatives

- **Generate onto the other PR's branch** (stacked PRs): couples two stories'
  review and merge, and a rejection of the first strands the second.
- **Rebase and regenerate after the other PR merges**: what waiting achieves,
  without generating code that is thrown away.
- **A lock in Jira**: another state store to keep consistent; the open PRs
  already are the lock.

### Consequences

- One story at a time remains the path validated end to end. Several stories
  per scan have open gaps, recorded for a later change: a failed story's model
  cost is charged to the next story in the same scan (Agents 1 and 2 reset the
  usage counter only after a success); Agent 2's 10-minute job timeout does not
  allow for `max_stories_per_run` applying to each of its three passes; Agent 3
  waits 8 minutes for a runner result that can take longer behind the browser
  queue (a predicted failure then stays blocking - safe, less accurate); and the
  900 s turn cap covers about four queued PRs before runs overlap again.
- A waiting story spends its plan call again on the retry; it is posted as
  `Agent 2 (Coder, waiting)`.
- The limits of a file-level guard (two different scenarios of one file wait;
  reworded duplicates; a person's PR opened later; clashes across different
  files) are recorded in [KNOWN_LIMITATIONS.md](./KNOWN_LIMITATIONS.md); gaps
  still to fix are in [BACKLOG.md](./BACKLOG.md).

*Later note (P2, ADR-022):* the several-stories gaps listed above - a failed
story's cost charged to the next, the per-pass cap in a 10-minute job, the
8-minute runner wait - are closed; the burst limit of the turn cap (M4) stays,
documented.

---

## ADR-013 — Agent 0: graph-first impact analysis, a human Impact Review, undo by snapshot

### Status

Accepted (2026-10, PRs #126–#139 phases A–E, #163 live mode, #166 context
update, #172–#173 validation findings).

### Context

A story that changes existing behaviour silently invalidates tests other
stories own. Finding them by hand is slow and incomplete, and a test revised
for a change that is later rejected leaves Jira describing behaviour that never
shipped. The pipeline needed a step before Agent 1 that answers "which tests
does this change touch?" without letting a model rewrite tests on its own.

### Decision

1. **Graph first, model second, formula last.** A deterministic impact graph
   (scenario → step → method → selector, built from `# JIRA:` markers and the
   code) and component/text relevance produce the candidates; one model call
   names the change (`ChangeSeeds`) and one judges each candidate
   (`ImpactAssessment`); a weighted score sets the tier. The model's verdict is
   the ceiling (since #173), so structure alone never promotes a test the model
   judged *review* or *unaffected*.
2. **Evidence or nothing.** A verdict that cites no real graph path or verbatim
   step is dropped, and an element key not in the inventory is dropped and
   reported. A graph gap is reported as *unknown*, never as *not impacted*.
3. **Off, then shadow, then live.** The framework default is off. Shadow mode
   posts reports only and Agent 5 scores every prediction, so Agent 0 is
   measured before it writes anything.
4. **A person decides each test.** Live mode opens an Impact Review sub-task;
   nothing is revised until it is Done. Approve, reject and retire are per test.
5. **State in labels and marker comments**, like the rest of the pipeline —
   `impact-check → impact-proposed → ai-ready → impact-applied →
   (merged | impact-reverted)`, with `[agent0:…]` comments as memory.
6. **Undo by snapshot.** Agent 1 snapshots each test before revising it.
   Reconcile restores a snapshot only where the text is still what the change
   wrote; a test edited since is left for a person. A closed PR is acted on
   only when the same close is seen on two scans (`reconcile.closed_scans`, default 2), and reconcile is its own
   job, because the sweeper restarts stalled PRs by closing and reopening them
   and two concurrent runs must not count as two scans.
7. **Leave an undone story ready to retry** (since #173): its own unshipped
   tests are retired, the pipeline labels reset, the card moved to To Do, and
   the retry steps posted.
8. **Reference material changes through a separate PR.** Wording the story
   replaces and passages it makes untrue are proposed for the inventory and
   `prompts/app_context/` as a context-update PR whose branch carries no issue
   key. A wording change is applied wherever the old text appears, a selector
   that matches on it included; a passage rewrite never touches a selector. It
   is merged after deployment.

### Alternatives considered

- **Model-only analysis** — no recall guarantee and no evidence to check; a
  model can name a test that does not exist.
- **Embeddings over scenarios** — adds infrastructure and fuzziness where the
  graph gives exact paths.
- **Undo on the `pull_request: closed` event** — the sweeper's close-and-reopen
  emits the same event and would trigger false undos.
- **One PR for code and context** — the context must wait for deployment while
  the test code must not; one PR would block one or break the other.

### Consequences

- Agent 0 is only as good as the scenario markers and the inventory's
  `components`; `scripts/onboarding_check.py` and `scripts/backfill_markers.py`
  exist for that.
- A change story can produce two PRs. Only the story's own PR closes it.
- An undo takes two scans (`reconcile.closed_scans`, default 2) — the next weekday's scheduled run, or two manual
  runs.
- The graph builder is per test-stack language (`register_graph_builder`); the
  rest of Agent 0 carries over to another stack unchanged.

**Note (2026-10-13).** Validation re-run A3 showed decision 7's retry did not
work: the undone review still counted, earlier PRs were settled against the
new attempt, and the context marker outlived the attempt. Since then the undo
renames the review `[undone PR #N] …`, reconcile only settles PRs opened after
Agent 1's `Change applied at:` stamp, and the context marker carries the story
hash and counts only after the latest undo.

**Note (2026-10-15).** Two refinements from the validation stories. A
context-update marker that opened a pull request stands only while that PR is
open (#185), so a closed proposal no longer suppresses a retry's update.
Decision 1's seeds now distinguish using from changing (#186): a story the
model classifies `new_behaviour` keeps no element seeds and no changed
behaviours (enforced in `validate_requirement_seeds()`), and a *review* verdict
must name what the scenario does that the change makes different.

---

## ADR-012 — Shared step definitions live in `tests/step_defs/conftest.py`

### Status

Accepted (2026-07). Supersedes the cross-file step-reuse assumption documented
in `gherkin_analyzer.py` (2026-05-10).

### Context

Agent 2 generated `features/login_edge_validation.feature` whose scenarios reuse
`Given I am on the SauceDemo login page` — a step already defined in the
reference module `tests/step_defs/test_login.py`. Every validator passed and a PR
was opened. Agent 4 then failed at collection:

```
pytest_bdd.exceptions.StepDefinitionNotFoundError:
Step definition is not found: Given "I am on the SauceDemo login page"
```

The step-coverage validator had been written on the belief that *"pytest-bdd
allows the same step decorator to be defined in any module that pytest collects —
the decorator registers the step globally for the test session… no import or
conftest required."* **That belief is false.**

pytest-bdd implements step definitions as **pytest fixtures**. Fixtures are
module-scoped: a step defined in one step-def module is invisible to every other
module. Verified empirically — a step in a sibling module raises
`StepDefinitionNotFoundError`; the identical step moved to `conftest.py` passes.

This is the "validator passes, runtime fails" class of defect the validator was
explicitly built to prevent (the PR #9 scenario).

### Decision

- **Shared steps and shared page-object fixtures live in
  `tests/step_defs/conftest.py`.** This is pytest's only supported cross-module
  sharing mechanism, and it is mandatory for every application — the failure is a
  property of pytest-bdd, not of any particular app.
- **Location is `tests/step_defs/`, not `tests/`.** Both validators discover
  on-disk step definitions with `tests/step_defs/*.py`. Shared steps in
  `tests/conftest.py` would run correctly but be invisible to the validator,
  producing phantom "missing decorator" errors. Only
  `tests/step_defs/conftest.py` satisfies pytest *and* the validators.
- **Two conftest files, split on the engine/app boundary.** `tests/conftest.py`
  holds Playwright lifecycle and CI plumbing (`browser`, `page`, `base_url`,
  screenshot hook) and is reused unchanged across projects.
  `tests/step_defs/conftest.py` holds the application's step vocabulary and is
  rewritten per app. pytest merges conftests hierarchically, so the step-def
  conftest inherits `page`/`base_url` without redefining them. Both are
  human-owned (`reserved_paths`).
- **Move, do not copy.** Since both validator globs include `conftest.py`,
  keeping duplicate copies of a step in `conftest.py` and `test_login.py` would
  trip the duplicate step-definition guard — even though pytest itself tolerates
  it (module definitions shadow conftest).
- **The reference module keeps at least one locally-defined step.** After moving
  the shared steps out, `test_login.py` would have been a bare `scenarios()`
  call — a poor style exemplar, since it is injected into every Agent 2 prompt. A
  fourth scenario (error dismissal) was added to `login.feature` so the reference
  still demonstrates real step authoring: page-object calls only, no selectors,
  assertion messages, single-line decorators.

### Alternatives Considered

- **Have Agent 2 redefine every step in each generated file.** Works at runtime
  (module-scoped definitions don't collide), but duplicates code, inflates
  tokens, and fights the duplicate-step guard.
- **Put shared steps in `tests/conftest.py`.** Correct for pytest, invisible to
  the validators. Rejected.
- **Import steps between modules.** Not how pytest-bdd resolves steps; fragile
  and non-idiomatic.

### Consequences

- Onboarding a new app gains one mandatory file (REUSE guide, Change 5).
- The rule Agent 2 must follow: *needed by more than one feature → conftest;
  specific to one feature → the paired module.* Documented in the reference
  file's docstring, which is injected into the prompt.
- **Open follow-up:** the step-coverage validator still treats decorators found
  in arbitrary sibling step-def files as available. It should count only
  `conftest.py` plus the paired module, otherwise it can still green-light a file
  that relies on a sibling's step and Agent 4 will catch it at runtime.

### References

- `tests/step_defs/conftest.py`, `tests/step_defs/test_login.py`
- `agents/gherkin_analyzer.py` — "CROSS-FILE STEP REUSE" block (now superseded)
- REUSE_FOR_NEW_PROJECT.md → Change 5

**Note (2026-10) — superseded in part.** The code moved on from the decision
above; the record is kept as it was.

- **Step definitions are self-contained.** Every generated step-definition
  module declares every step its own feature uses (generation prompt, rule 14).
  Declaring a phrase another module also declares is safe: each module resolves
  its own copy. This is the first alternative above, chosen after all.
- **`tests/step_defs/conftest.py` holds fixtures only** and is app-agnostic:
  one fixture per `BasePage` subclass in `pages/` is registered automatically
  (`SearchResultsPage` → `search_results_page`), and `credentials` resolves a
  login role from `APP_USER_<ROLE>` / `APP_PASSWORD_<ROLE>` (else
  `APP_PASSWORD`). It is reused unchanged for a new application.
- **The duplicate-step guard flags only the same phrase twice in ONE file**
  (`validate_no_duplicate_step_definitions()`): there the second definition
  silently shadows the first. Cross-module duplicates are harmless.
- **A re-defined Then step keeps its meaning** (#190): it may not assert more
  than the committed definition of the same phrase, and since #193 the
  generation prompt shows that definition.
- The **open follow-up** above is closed: `validate_step_definitions_complete()`
  counts only the paired module and the applicable `conftest.py` files
  (batch or disk). Sibling modules — committed or in the same batch — never count.

---

## ADR-011 — App-agnostic inventory tooling, page-level errors, and component filtering

### Status

Accepted (2026-07)

### Context

Three related needs surfaced as the framework matured toward genuine reuse across
applications:

1. **Bootstrapping an inventory by hand is slow and error-prone.** A new app needs
   an `app_inventory/<app>.json` describing every page's selectors. Writing it from
   scratch — and keeping it in sync as the app changes — is tedious and drifts.
2. **A flat top-level `common_errors` block doesn't scale.** On a large app it
   becomes a dumping ground, and it's injected into *every* Agent 2 prompt
   regardless of which component the story touches.
3. **Any tooling we add must not re-couple the framework to SauceDemo**, or it adds
   no value for the next project.

### Decision

- **Inventory generation + staleness (`inventory_tools/` + two CLIs).**
  `generate_inventory.py` crawls the live app and emits a draft inventory;
  `check_inventory_staleness.py` diffs the committed inventory against the live DOM.
  The testable logic (selector ranking, naming, family-collapse, diff) is a pure,
  browser-free module; a thin Playwright layer drives the browser.
- **Machine fills only what it can know.** Draft entries populate url, ranked
  selectors, and a page-object guess, and leave `elements_notes`, `key_methods`,
  page-level `errors`, and `components` as *visible stubs* — a crawler cannot infer
  behaviour, intended API, or exact error strings. The staleness checker warns on
  pages missing `elements_notes` (make gaps visible, not silent).
- **Page-level `errors`.** Page-specific error strings live under each page's
  `errors` field instead of a flat `common_errors`. This keeps messages next to the
  screen that raises them and lets them ride the 2.2 component filter automatically.
  `common_errors` is retained for genuinely global errors. Backward compatible —
  nothing in the framework parses errors; the whole inventory is passed to the LLM
  as text.
- **Component-wise filtering (2.2).** `filter_inventory_by_components` injects only
  the pages (and their errors) whose `components` match the story, shrinking prompt
  tokens on large apps. No/unknown components → full inventory (safe default).
- **Zero app coupling.** The test-id attribute set is a configurable `TEST_ID_ATTRS`
  constant (default covers `data-test`, `data-testid`, `data-cy`, and more;
  override with `--test-attrs`); login fields auto-detect by input *type* with
  explicit-selector overrides. Audited: no `saucedemo`/`standard_user`/`secret_sauce`
  or element-name assumptions in any generic file.

### Alternatives Considered

- **A Playwright-MCP generator that reasons about the most stable selector.** More
  powerful, but it breaks the property that only Agent 4 touches the application
  (matters for VPN-restricted clients). Deferred until a plain script sets a
  baseline.
- **Keep a single `common_errors`.** Simpler, but doesn't localise or ride the 2.2
  filter; poor fit for large apps.
- **Hardcode `data-test` (SauceDemo's attribute).** Rejected — defeats reuse.

### Consequences

- New apps bootstrap an inventory in minutes and can gate CI on drift
  (`--fail-on-drift`).
- Large apps pay fewer prompt tokens (pages + errors filter together).
- The generator produces a *draft*, never a finished inventory — human review of
  the stub fields is mandatory and documented.
- Suite grew to 259 unit tests (introspection covers `data-cy`/`data-test` DOMs).

### References

- `inventory_tools/introspect.py`, `inventory_tools/browser.py`
- `scripts/generate_inventory.py`, `scripts/check_inventory_staleness.py`
- `agents/app_context.py :: filter_inventory_by_components` (now `core/app_context.py`)
- docs/INVENTORY.md (the inventory JSON, formerly in REUSE_FOR_NEW_PROJECT.md)

---

## ADR-010 — Sweeper for stalled event-driven agents

### Status

Accepted (2026-07). Builds on ADR-008 (PAT cascade).

### Context

Cron-driven agents (1, 2) self-heal — a failed run retries on the next tick.
Event-driven agents are different: Agent 3 (review) and Agent 4/5 (run + report)
fire on the one-shot `pull_request` event. If that run is cancelled (or never
starts — a throttled runner, an infra blip), the PR is **stranded**: opened but
never reviewed, tested, or reported, with no retry. Recovery was a manual nudge.

### Decision

An hourly workflow (`sweeper.yml` → `scripts/sweep_stalled_prs.py`) lists open
`auto/*` PRs and, for each, checks whether the required workflows
(`agent3-reviewer.yml`, `agent4_runner.yml`) have a **settled** run for the current
head commit. "Settled" = a run that reached a real verdict (success / failure /
timed_out). A stalled PR (no run, or a cancelled/skipped run) is re-triggered.

Two non-obvious choices:

- **Re-trigger = reopen, not `workflow_dispatch`.** Agent 5's report job is gated on
  `github.event_name == 'pull_request'`, so a dispatch re-run would run the tests
  but *skip* the report. Closing-and-reopening emits a real `pull_request:reopened`
  event, re-running the whole chain.
- **Use the PAT (`GH_PAT`), not the built-in token.** GitHub deliberately suppresses
  workflow events triggered by the built-in `GITHUB_TOKEN`, so a reopen with it
  would be a no-op for Agents 3/4. The PAT is user-equivalent (same reason Agent 2
  uses it — see ADR-008).

### Alternatives Considered

- **Push an empty commit** to fire `synchronize`. Works, but pollutes history with
  no-op commits. Reopen leaves the branch clean.
- **Treat any non-success as stalled** and retry. Rejected — a red test suite is a
  *real result* Agent 5 should report, not a stall; retrying it would loop.

### Consequences

- Weekend/overnight stalls self-heal within the hour instead of going unnoticed.
- Loop-safe: settled runs are left alone, and a commit-SHA marker comment
  (`<!-- sweeper:nudged:{sha} -->`) prevents nudging the same commit twice.
- Requires the `GH_PAT` / `GH_REPO` secrets already present for Agent 2.
- 14 unit tests cover the settled/stalled classification logic.

### References

- `.github/workflows/sweeper.yml`, `scripts/sweep_stalled_prs.py`
- ADR-008 (PAT cascade), `tests/unit/test_sweeper.py`

---

## ADR-009 — Agent 2 deduplication engine

### Status

Accepted (2026-05-06)

### Context

Agent 2 (Coder) generates Playwright + pytest-bdd test code from approved
Jira Test Cases. During end-to-end testing on PR #7, two distinct
architectural problems were discovered:

#### Problem 1: No awareness of existing tests

When SCRUM-5 was reprocessed, Agent 2 generated `test_login_validation.py`
alongside the existing `test_login.py`. Agent 2 had no mechanism to
recognize that some of the approved test cases were already covered by
existing scenarios in `features/login.feature`. This led to:

- **Duplicate code generation** — wasted LLM tokens on tests already covered
- **PR clutter** — multiple feature files for what should be a single feature area
- **Test suite bloat** — same end-state asserted multiple times in different files
- **Maintenance burden** — when SauceDemo's login UI changes, multiple
  test files need updating

#### Problem 2: No way to handle modified test cases

The natural solution to Problem 1 — "skip if already covered" — has its
own flaw: if a user modifies a Jira Test Case (adding new validations,
correcting assertions), the dedup logic would silently skip it because
the title still matches an existing scenario. The user's modifications
would never reach the code.

The system needs both:
- A way to **prevent duplicate first-time generation** (Problem 1)
- A way to **explicitly trigger regeneration** when test cases change (Problem 2)

These are related but architecturally distinct concerns.

### Decision

We implement **two separate mechanisms** addressing each concern, both
driven by Jira labels (consistent with the existing label state machine
established in ADR-005).

#### Mechanism 1: Title-Based Deduplication (skip-if-already-coded)

Before invoking the LLM, Agent 2 scans the `features/` directory and
extracts all existing scenario titles. Each approved Test Case from Jira
is compared against this inventory:

- **Match found** → record as "skipped" with reference to existing scenario
- **No match** → add to "new" list for code generation
- **All cases match** → skip PR creation entirely; mark `ai-coded` for idempotency

Matching is by **normalized title** (case-insensitive, whitespace-collapsed).
We deliberately do NOT use semantic matching (e.g., LLM similarity scoring)
because:

1. **Cost** — every dedup check would require an LLM call
2. **Determinism** — title matching is reproducible and debuggable
3. **Conservative bias** — when in doubt, treat as "new" (don't lose work)

#### Mechanism 2: Explicit Regeneration via `ai-regenerate` Label

A new Jira label `ai-regenerate` signals "the test cases under this story
were modified — please regenerate code from scratch."

When Agent 2 sees a story with `ai-regenerate`:

1. **Bypass dedup** — pass empty inventory to filter, so all cases are "new"
2. **New branch** — append `-revN` suffix (rev2, rev3, ...) to preserve old PR
3. **Generate fresh code** — full Stage 1 + Stage 2 LLM flow
4. **Cleanup** — remove `ai-regenerate` label after success (one-shot signal)
5. **Mark complete** — add `ai-coded` label as usual

The `-revN` branch suffix means each regeneration creates a NEW pull
request rather than amending the old one. This:

- Preserves git history (old PR remains as historical record)
- Avoids force-push complications
- Makes review easier (clear "this is iteration 2" semantics)
- Mirrors the pattern used by Renovate, Dependabot, and other production bots

Old PRs are NOT auto-closed. The user reviews, decides which iteration
to merge, and closes obsolete PRs manually.

### Architecture Diagram

```
┌──────────────────────────────────────────────────────────────────┐
│                AGENT 2 SCAN (--scan mode)                        │
└──────────────────────────────────────────────────────────────────┘

                ┌───────────────────────────┐
                │ Read config.yaml          │
                │  - selection              │
                │  - regenerate_selection   │
                └───────────┬───────────────┘
                            │
                ┌───────────▼───────────────┐
                │ Pass 1: Normal stories    │
                │ JQL: ai-processed +       │
                │      human-approved +     │
                │      NOT ai-coded +       │
                │      NOT ai-skip +        │
                │      NOT ai-regenerate    │
                └───────────┬───────────────┘
                            │
                ┌───────────▼───────────────┐
                │ Pass 2: Regen stories     │
                │ JQL: ai-processed +       │
                │      human-approved +     │
                │      ai-regenerate +      │
                │      NOT ai-skip          │
                └───────────┬───────────────┘
                            │
                ┌───────────▼───────────────┐
                │ For each story:           │
                │   run(key,                │
                │       is_regenerate=...)  │
                └───────────────────────────┘


┌──────────────────────────────────────────────────────────────────┐
│            run(story_id, is_regenerate=False)                    │
└──────────────────────────────────────────────────────────────────┘

  Fetch test cases from Jira
            │
            ▼
  ┌─────────────────────────┐    is_regenerate=True
  │   is_regenerate?        ├──────────────────────┐
  └─────────┬───────────────┘                      │
            │ False                                │
            ▼                                      ▼
  ┌─────────────────────────┐         ┌────────────────────────┐
  │ scan_features_dir()     │         │ Skip dedup; treat all  │
  │ filter_duplicate()      │         │ test cases as "new"    │
  └─────────┬───────────────┘         └─────────┬──────────────┘
            │                                    │
            ▼                                    │
  ┌─────────────────────────┐                   │
  │ All duplicates?         │                   │
  │  YES → mark ai-coded    │                   │
  │       return early      │                   │
  └─────────┬───────────────┘                   │
            │ NO                                 │
            └──────────────┬─────────────────────┘
                           │
                           ▼
                ┌──────────────────────┐
                │ LLM generates code   │
                │ for new_test_cases   │
                └──────────┬───────────┘
                           │
                           ▼
                ┌──────────────────────┐
                │ validate_filename_   │
                │   consistency()      │
                │   FAIL → raise       │
                └──────────┬───────────┘
                           │
                           ▼
              is_regenerate=True?
                ┌──────────┴──────────┐
                │                     │
                ▼ YES                 ▼ NO
       ┌───────────────────┐   ┌────────────────┐
       │ Branch += -revN   │   │ Branch as-is   │
       └────────┬──────────┘   └────────┬───────┘
                │                        │
                └────────────┬───────────┘
                             ▼
                ┌──────────────────────┐
                │ Create branch        │
                │ Commit files         │
                │ Open PR              │
                └──────────┬───────────┘
                           │
                           ▼
                ┌──────────────────────┐
                │ jira.add_label(      │
                │   ai-coded)          │
                └──────────┬───────────┘
                           │
              is_regenerate=True?
                ┌──────────┴──────────┐
                │                     │
                ▼ YES                 ▼ NO
       ┌───────────────────┐         (done)
       │ jira.remove_label │
       │   (ai-regenerate) │
       └───────────────────┘
```

### Alternatives Considered

#### A. Semantic similarity matching (rejected)

Use an LLM call to compare each new test case against existing scenarios.
A match would skip generation, no match would proceed.

**Why rejected:**
- Cost: every dedup decision = one LLM call (~$0.001 per call)
- Non-determinism: same input could yield different match decisions
- Over-matching risk: LLM might consider "Login fails" and "Login succeeds"
  as similar (they're not — they test opposite behaviors)
- Hard to debug when wrong

#### B. Hash-based equivalence detection (deferred)

Compute a hash of (title + steps + expected outcomes) for each test case.
Store the hash in Jira (custom field or metadata file in repo). On re-scan,
compare current hash against stored value.

**Why deferred:**
- Requires new infrastructure (where to store the hash?)
- Doesn't help when code drifts from generated form (manual edits)
- More moving parts to maintain
- Title-based dedup + explicit ai-regenerate is sufficient for v1

#### C. Auto-detect modifications via Gherkin step diffing (deferred)

Compare the generated `.feature` file's steps against the current Test
Case's steps. If they differ, regenerate that one scenario in-place.

**Why deferred:**
- Editing existing feature files is risky (LLM might break unrelated scenarios)
- Step matching is fuzzy (Given/When/Then phrasing varies)
- Would require partial-file generation in Agent 2 (not currently supported)
- Adds complexity for a small UX gain over explicit `ai-regenerate`

#### D. Always create new branch, never edit existing PR (chosen for Phase 6)

When ai-regenerate is detected, always create a NEW branch with `-revN`
suffix instead of trying to push to an existing open PR.

**Why chosen:**
- Avoids force-push complications (when histories diverge)
- Makes review easier ("rev2 = my second iteration")
- Preserves audit trail (old PRs left untouched)
- Mirrors industry-standard bot patterns (Renovate, Dependabot)
- Simpler to implement and test

### Consequences

#### Positive

- **Cost reduction** — duplicate cases skipped entirely; no LLM tokens spent
- **Cleaner test suite** — one feature file per feature area (instead of fragmented duplicates)
- **Explicit intent** — `ai-regenerate` makes "redo this" a deliberate user action
- **Idempotent scans** — re-running Agent 2 on the same approved story is now safe (skips)
- **Defense-in-depth** — filename validator catches LLM drift even when prompts fail
- **Audit trail** — old PRs preserved as history; new PRs clearly numbered
- **Architectural clarity** — two distinct mechanisms for two distinct concerns

#### Negative

- **Title fragility** — renaming a Test Case in Jira makes Agent 2 think it's new
  (workaround: add ai-regenerate to force regeneration, or accept the new code)
- **No partial regeneration** — ai-regenerate redoes ALL test cases for a story,
  not just the modified ones (acceptable trade-off for simplicity)
- **PR pollution risk** — frequent regeneration creates many PRs (mitigated by
  manual closure of obsolete PRs)
- **Two separate JQL queries** in scan mode (slightly slower, but more explicit
  than a complex OR-clause)

#### Neutral

- **No change to LLM prompts** for the dedup logic itself (prompts only changed
  for the filename consistency fix in Phase 4)
- **Backwards compatible** — stories without `ai-regenerate` behave exactly as before
- **No external dependencies added** — pure Python regex parsing for Gherkin
  (avoids gherkin-official package)

### Implementation

The implementation is split across six logical phases:

| Phase | Component | Files |
|-------|-----------|-------|
| 1 | Inventory utility | `agents/gherkin_analyzer.py` (scan_features_dir, normalize, find_match) |
| 2 | Dedup filter | `agents/gherkin_analyzer.py` (filter_duplicate_test_cases) |
| 3 | Agent 2 integration | `agents/agent2_coder.py` (run() with dedup check) |
| 4 | Filename validator + prompt fix | `agents/gherkin_analyzer.py` (validate_filename_consistency), `prompts/agent2_coder_plan.md` |
| 5 | Comprehensive test suite | `tests/unit/test_validators.py`, `tests/unit/test_agent2_dedup_integration.py` |
| 6 | ai-regenerate label support | `config/config.yaml`, `agents/agent2_coder.py` (is_regenerate param), `agents/jira_client.py` (remove_label), `agents/github_client.py` (branch_exists) |

### User Workflow

#### First-time coding (existing flow, now with dedup)

```
1. PM creates story SCRUM-5 with label `ai-ready`
2. Agent 1 generates Test Cases, marks parent `ai-processed`
3. User reviews Test Cases on Jira, adds `human-approved`
4. Agent 2 picks up SCRUM-5:
   - Reads test cases from Jira
   - Scans features/ for existing scenarios
   - Filters out duplicates (if any)
   - Generates code for new cases
   - Validates filename consistency
   - Opens PR
   - Marks `ai-coded`
```

#### Modified test cases (new flow with ai-regenerate)

```
1. User edits Test Case SCRUM-9 on Jira (adds new validation step)
2. User adds `ai-regenerate` label to parent story SCRUM-5
3. Agent 2 picks up SCRUM-5 in regen pass:
   - Skips dedup check
   - Generates fresh code for ALL test cases
   - Validates filename consistency
   - Creates branch `auto/SCRUM-5-login-rev2`
   - Opens new PR
   - Removes `ai-regenerate` label
   - Adds `ai-coded` label (back to normal)
4. User reviews new PR, decides to merge it or close prior PRs
```

#### Permanent skip (existing flow, unchanged)

```
1. User decides this story isn't a good AI candidate
2. User adds `ai-skip` label
3. Agent 2 ignores the story in both normal and regen passes
```

### Test Coverage

The test suite covers:

| Module / Behavior | Tests |
|-------------------|-------|
| Title normalization | 8 tests covering case, whitespace, punctuation, edge cases |
| Gherkin parsing | 12 tests covering Scenario, Scenario Outline, Background, comments, tags, indentation, real-world feature file |
| Directory scanning | 7 tests including missing dir, non-feature files, subdirectories |
| Match lookup | 9 tests covering exact match, case-insensitive, whitespace-insensitive, no-match, edge cases |
| Dedup filter | 9 tests covering all-new, all-duplicate, mixed, empty, malformed input, ordering |
| Filename validator | 10 tests covering PR #7 bug pattern, correct naming, non-step-def files, multi-error reporting |
| Phase 6 integration | 7 tests covering run() signature, regen logic, branch -revN, label cleanup |
| Module-level | 4 import sanity checks |

**Total: 75 tests**, all passing in <3 seconds.

### Verification

After applying this change, verify with:

```bash
## Unit tests pass
python -m pytest tests/unit/ -v
## Expected: 75 passed

## Existing BDD tests still collect
python -m pytest --collect-only -q tests/step_defs/
## Expected: 3 tests collected

## All modules import
python -c "import agents.agent2_coder, validators.gherkin_analyzer, integrations.jira_client, integrations.github_client"
## Expected: no errors

## Agent 2 CLI works
python -m agents.agent2_coder --help
## Expected: usage message
```

### Future Work

This design intentionally keeps scope tight. Future iterations may add:

- **Hash-based change detection** (Alternative B above) to auto-trigger regeneration
- **Partial regeneration** — regenerate only the modified Test Case's scenario
- **PR auto-closure** — close obsolete `-revN-1` PRs when `-revN` opens
- **Cross-story dedup** — detect when SCRUM-5 and SCRUM-12 cover the same scenario
- **Semantic dedup as fallback** (Alternative A above) — only when title doesn't match
  but content might overlap; gated behind a config flag

These are deferred until concrete user feedback shows they're needed.

### References

- ADR-005: Jira label state machine (foundation for this work)
- PR #7: The failed PR that triggered this design effort
- `prompts/agent2_coder_plan.md`: Updated to enforce snake_case for files
- `agents/gherkin_analyzer.py`: Implementation of all dedup primitives

**Note (2026-10).** `gherkin_analyzer.py` now lives in `validators/`. Agent 2's
dedup classifies by scenario marker first and title second
(`classify_against_index()` in `agents/agent2_coder.py`), so a renamed test
case whose scenario carries its marker is no longer treated as new.
Alternatives B and C were later built as the `ai-update` flow: the
`# JIRA: KEY (hash: h)` marker holds the hash, and `run_update()` splices only
the scenarios whose test case changed.

---

## ADR-008 — GitHub PAT for cross-workflow cascade

### Status

Accepted (2026-05-06). *Note (2026-10): the agents' writes now come from a GitHub App's per-job token, `GH_PAT` only until the App is set up - ADR-025. This record's reason, the cascade, still holds: an App's pull requests trigger workflows like a personal token's.*

### Context

Agent 2 (Coder) opens pull requests on the project's GitHub repository as
the final step of its workflow. Those PRs are intended to trigger three
downstream workflows:

- **Agent 3 (Reviewer)** — runs on `pull_request: opened/synchronize`
- **Agent 4 (Runner)** — runs on `pull_request: opened/synchronize`
- **Agent 5 (Reporter)** — runs as a job within Agent 4's workflow

This event-driven cascade is the core of the system's choreography
pattern (ADR-004). Without it, the human must manually trigger Agents
3/4/5 after every Agent 2 run, defeating the purpose of automation.

#### The problem we hit

During end-to-end testing on PR #7 and PR #8, we observed that **no
downstream workflows were firing** after Agent 2 successfully opened
a PR. The PR appeared correctly on GitHub, but the "Checks 0" tab
remained empty — Agents 3/4/5 never got the `pull_request` event.

Investigation revealed this is **deliberate GitHub behavior**, not a
bug in our code. From GitHub's official documentation:

> When you use the repository's GITHUB_TOKEN to perform tasks, events
> triggered by the GITHUB_TOKEN, with the exception of workflow_dispatch
> and repository_dispatch, will not create a new workflow run. This
> prevents you from accidentally creating recursive workflow runs.

In plain terms: **GitHub deliberately suppresses workflow events when a
PR is opened by the built-in `GITHUB_TOKEN`** to prevent infinite
recursion (where Workflow A could open a PR, triggering Workflow B,
which opens another PR, triggering Workflow A...).

This is a useful safety mechanism for general-purpose automation, but
our system architecturally REQUIRES the cascade to fire.

### Decision

Replace `secrets.GITHUB_TOKEN` with a fine-grained Personal Access Token
stored as `secrets.GH_PAT` in Agent 2's workflow. GitHub treats PAT-based
PR creation as user-equivalent (because PATs are owned by users), so
PR events fire normally and downstream workflows trigger as expected.

#### PAT Specification

| Aspect | Choice |
|---|---|
| Token type | **Fine-grained PAT** (modern, principle of least privilege) |
| Repository scope | **`multi-agent-test-automation` only** (single repo) |
| Permissions | **Contents: Read and write** (create branches, commit files) |
|  | **Pull requests: Read and write** (open PRs) |
|  | **Metadata: Read** (auto-included, required by GitHub) |
| Expiration | **Subject to user choice; rotation reminder set in calendar** |
| Storage | **GitHub repo secret named `GH_PAT`** |

We deliberately do NOT grant:
- `Workflows: Write` — Agent 2 doesn't modify `.github/workflows/*`
  files. If the LLM ever tried to, the existing `RESERVED_PATHS` check
  in agent2_coder.py would block it. Failing safe is good.
- `Issues: Write` — Agent 2 only operates on PRs, not issues.
- `Actions: Write` — Agent 2 doesn't trigger workflows directly; the
  cascade is event-driven through PR creation.
- Org/admin access — single-repo scope is sufficient.

#### Implementation

Single-line change in `.github/workflows/agent2_coder.yml`:

```yaml
## BEFORE (cascade suppressed):
GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}

## AFTER (cascade fires):
GITHUB_TOKEN: ${{ secrets.GH_PAT }}
```

The Python code (`agents/github_client.py`) is unchanged — it reads
`GITHUB_TOKEN` from env, we just feed it a different value.

### Alternatives Considered

#### A. Empty-commit workaround (rejected)

After Agent 2 opens a PR, manually push an empty commit from a user
account. The push (from the user's PAT) re-triggers `pull_request:
synchronize` events, firing the cascade.

**Why rejected:**
- Manual, not scalable
- Requires a human to babysit every Agent 2 run
- Defeats the purpose of automation
- "Empty commit to trigger CI" is an anti-pattern; reviewers shouldn't
  see commits with no semantic value

#### B. GitHub App authentication (deferred)

Create a GitHub App with explicit permissions, install on the repo, use
its short-lived installation token. Apps are treated as user-equivalent
for event firing.

**Why deferred:**
- ~2 hours of setup vs ~5 minutes for PAT
- More secure (auto-rotating tokens, scoped install) but overkill for
  a single-developer side project
- Better suited if/when this project becomes multi-developer or
  organization-owned

#### C. Scheduled trigger instead of event-driven (rejected)

Replace the `pull_request` triggers on Agents 3/4/5 with `schedule:`
(cron) triggers that periodically scan for new PRs.

**Why rejected:**
- Adds latency (5+ minute delay vs near-instant)
- Wastes runner minutes on no-op scans
- Loses the choreography pattern's benefits
- Polling is an inferior pattern to events

#### D. Continue with GITHUB_TOKEN + accept manual triggers (rejected)

Document the limitation: "after Agent 2 opens a PR, manually trigger
Agent 3 from the Actions UI."

**Why rejected:**
- Operationally bad
- Removes the multi-agent automation story from the architecture
- Not architect-quality

### Consequences

#### Positive

- **Cascade fires automatically** — Agents 3/4/5 trigger on every Agent 2 PR
- **Demonstrates production-grade event-driven architecture** in portfolio
- **Single-line change** with clear documentation trail
- **Rolling back is trivial** if PAT causes issues (revert to GITHUB_TOKEN)
- **Aligns with industry pattern** — Renovate, Dependabot, and similar
  bots also use PATs/Apps for the same reason

#### Negative

- **PR attribution shifts** — PRs now appear as opened by the PAT owner
  (the human user) rather than `github-actions[bot]`. Mitigated by:
  - The PR body explicitly states "*This PR was automatically generated
    by Agent 2 (Coder) from SCRUM-X.*"
  - Commit messages are prefixed `[Agent 2]` for clarity
  - In a team setting, this would be a reason to prefer GitHub Apps
    (Alternative B); for single-developer, it's acceptable
- **Token rotation responsibility** — PATs expire (max 1 year for
  fine-grained). A calendar reminder is set ~2 weeks before expiry to
  prevent silent breakage.
- **Compromise blast radius** — A leaked PAT grants write access to the
  scoped repo. Mitigated by:
  - Repository-scoped (not all-repos)
  - Minimum permissions (Contents + PRs only)
  - Stored as a GitHub secret (encrypted at rest, not visible to
    workflow code)

#### Neutral

- **GitHub permissions:** Repository setting "Allow GitHub Actions to
  create and approve pull requests" is still required (separate setting).
  Both must be enabled.
- **No code changes required** — Python code is portable across token types.

### Rotation Strategy

| When | What |
|---|---|
| At PAT creation | Set calendar reminder 2 weeks before expiry |
| 2 weeks before expiry | Generate new PAT with same permissions |
| Day of rotation | Update `GH_PAT` secret in repo, verify Agent 2 still works |
| Day after rotation | Revoke old PAT in GitHub UI |

If a rotation is missed and the PAT expires:
- Agent 2's workflow fails on the GitHub API call (clear error in logs)
- The system fails CLOSED (no broken PRs created)
- Rotate and re-run — no data loss

### Verification

After applying this ADR's changes:

1. `secrets.GH_PAT` exists in the repo
2. `agent2_coder.yml` references `secrets.GH_PAT` (not `GITHUB_TOKEN`)
3. Repo setting "Allow GitHub Actions to create and approve PRs" is enabled
4. Trigger Agent 2 on a test story
5. Confirm PR opens AND check tab shows Agent 3/4 starting within ~30 seconds
6. Confirm Agent 5 posts comment to Jira after Agent 4 completes

### References

- ADR-004: Choreography over orchestration (the pattern this fix preserves)
- GitHub docs: [Triggering a workflow from a workflow](https://docs.github.com/en/actions/using-workflows/triggering-a-workflow#triggering-a-workflow-from-a-workflow)
- Renovate documentation on PAT requirements (similar architecture)
- PR #7 and PR #8: Real-world incidents that motivated this ADR