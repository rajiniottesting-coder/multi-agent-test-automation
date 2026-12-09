# Backlog

Everything still to build, in one place, agreed with the owner on 12 Nov 2026
after the live validation (271 checks, 254 proven). Accepted behaviour that is
*not* planned to change is in [KNOWN_LIMITATIONS.md](./KNOWN_LIMITATIONS.md).

**Rules**
- An item is built in a pull request with its unit tests, and adds its live
  check rows to [TEST_TRACK.md](./TEST_TRACK.md) (*Built in* names the item ID).
- Status: *Open* -> *Done (#PR)* when merged; the item stays here until its
  live check passes, then it is removed (the PR keeps the history).
  *On hold (who, date)*: the owner paused it - not started, not dropped.
- *Was* gives the older gap or fix ID (L-, N-, G-, F-) that code comments and
  earlier pull requests use.
- Cost group (model spend to build and prove it): **A** no model at runtime
  (PR reviews and one light run), **B** light agent runs (Agents 0, 1, 5),
  **C** code generation by Agent 2.

## Readiness

Ready for a pilot on one ongoing project: a web application tested through the
browser, with Jira and GitHub and one environment. The P1 items below come
before a real project; P2 and P3 before a wider rollout.

## Items

### Reporting and metrics

| ID | Item | Today (gap) | Priority | Cost | Was | Status |
|---|---|---|---|---|---|---|

### Security

| ID | Item | Today (gap) | Priority | Cost | Was | Status |
|---|---|---|---|---|---|---|

### Defects

| ID | Item | Today (gap) | Priority | Cost | Was | Status |
|---|---|---|---|---|---|---|
| D8 | A defect's module: tracker component, else `reporting.modules` over its feature file | The project has no components; no defect had a module | P2 | A | | Done (#478) |

### Requirements lifecycle

| ID | Item | Today (gap) | Priority | Cost | Was | Status |
|---|---|---|---|---|---|---|

### Execution and scale

| ID | Item | Today (gap) | Priority | Cost | Was | Status |
|---|---|---|---|---|---|---|
| X3 | Environment profiles in config (base URL and credentials per environment) and an optional browser matrix in Agent 4 | One base URL, Chromium only | P3 | C | N8, F-28 | Done (#629) |

### Operations

| ID | Item | Today (gap) | Priority | Cost | Was | Status |
|---|---|---|---|---|---|---|

### Coverage

| ID | Item | Today (gap) | Priority | Cost | Was | Status |
|---|---|---|---|---|---|---|
| C1 | API, accessibility, visual and performance tests, chosen per project | UI tests only | P3 | C | | Open |
| C4 | Coverage maps for stories whose test cases already exist (Agent 1 coverage-only mode), and the matrix reads a change story's map | Stories drafted before maps existed, or by a person, showed every criterion as "not mapped"; a change story's map (in its impact draft, citing keys) was not read | P1 | A | | Done (#523) |
| C2 | Validator for snapshot-count and snapshot-membership assertions in signed-in tests | Not rejected by Agent 2's gate | P3 | A | L11, F-6 | Done (#468) |

### Live browser (Playwright CLI)

Our agents learn the application from the pre-built inventory, not by driving
a browser, which keeps a story at about $1.70. A live-browser step pays off in
two places; Playwright's CLI costs about a quarter of Playwright MCP's tokens
(about 27k against 114k per test in published benchmarks).

Built (#527) on the framework's own Python Playwright rather than the Playwright
CLI: the same browser install, sign-in and page reading as the nightly check
(Inventory Health), so no new tool and no agent loop. The token saving the CLI
offers comes from sending the model only what it must judge - the links to
pages the inventory lacks (PW1), the live elements no selector matches (PW2) -
and a model call is made only when a name match cannot decide.

| ID | Item | Today (gap) | Priority | Cost | Was | Status |
|---|---|---|---|---|---|---|
| PW1 | Explore a page missing from the inventory live (Playwright CLI) and propose its inventory entry, instead of refusing the story | A story needing an unknown page is refused until a person adds the page | P2 | B | | Done (#527) |

### Rollout

| ID | Item | Today (gap) | Priority | Cost | Was | Status |
|---|---|---|---|---|---|---|
| P1 | Package the framework (a versioned package or submodule) separately from a project's content | Framework and the application's tests share one repository; a fix does not reach another project | P1 when more than one project uses it | A | | On hold (owner, 15 Nov 2026) |
| P3 | Adapters for other trackers and repository hosts, when a project needs one | Jira and GitHub only (the adapter pattern is in place) | P3 | A | | On hold (owner, 17 Nov 2026) |

## Estimated model spend to build and prove it

Built and proven live on 13 Nov 2026 (removed above; the pull requests keep
the history): RP1, RP2, RP3, RP4 (#464, #467), RP7, RP9, RP10 (#465), X7
(#468). The estimate below is the one of 12 Nov.

Added and built on 13 Nov 2026 at the owner's request (group A, no model
spend): D7, D8, D9, D10, RP12 (#478) - the defect history, trend and density;
RP13 (#487, 14 Nov) - who found each defect and the detection rate.
Group B, batch B1 (14 Nov 2026, #491): R1-R5, D1, D2, D4, D5, X5 - all
proven live the same day with #492, #497, #498 and #500 (removed above).
Group B, batch B2 (14 Nov 2026, #502): RP5, X1, D6, X4 - all proven live the
same day with #504, #506 and #508 (removed above).
B3 (PW1, PW2) built on 17 Nov 2026 (#527); the live run found and fixed five gaps (#528-#530, #532, #536) and proved the rest the same day (#537): a missing page explored and proposed (#531), Agent 2 started again on merge, two changed selectors healed in one pull request (#534) with no defect raised. PW2's last checks proven 1 Dec with throw-away window V (#556, #560): a key no live element matches got a defect, not a heal (E255), and the nightly update left a healed element to its open heal pull request (E254) - PW2 proven in full and removed (#561). PW1's last checks (E246, E257, E270) wait for events.
S1 built on 17 Nov 2026 (#540): Agent 2's gate and repair, the plan's path rule, Agent 4's check before the browser run, and BasePage's navigation and upload guards; E258 proven live the same day with throw-away #541 (and the run summary's explanation of a refusal, #542, E261); E259 proven by the D3 check's Agent 2 run (#545, 17 Nov); E260's nightly half by the scheduled Agent 4 run of 18 Nov (26/26, no host refused) - S1 proven in full and removed (#554). P1 and P3 on hold (owner).
C3 and D3 built together on 17 Nov 2026 (#543) and proven live the same day with throw-away bugs (#544 fixed the one gap found: EXP refs unread by the coverage check; evidence #548): D3's prompt change was the first one C3 replayed.
C4 added on 15 Nov 2026 at the owner's request (old stories showed "not mapped";
a project adopting the framework would see it on every story) and built in #523.
RP14-RP25 added on 14 Nov 2026 at the owner's request (the reports pages, all of
them, before the planned backlog), built in #516 with fixes #519 and #521, and
proven live the same night (#522, removed above).
X10 added on 14 Nov 2026 at the owner's request (the drift crawl and Inventory
Health read the same pages twice) and built with X6 as batch A (#512). X6 is
proven live (#514, #515 - removed above): Run Tests is a required check on `main`.
X10 is proven live on the scheduled nights of 15 and 16 Nov 2026 (#526, removed
above); the 16 Nov night showed a page not read for a moment seeding Agent 0,
fixed in the same pull request (only a page that answers "not found" is a change).
X9 (Inventory Health probes the application and retries once) proven in full on 1 Dec
2026 with throw-away branches: a failing first reading read again with the application
up (Inventory Health 46594206755), and an application not up raising the
app-unavailable alert instead of a red run, closed by the next run with it up
(46607989319, 46608728360) - removed (#577).
X11 (budget preflight, #578) added on 1 Dec 2026 at the owner's request and proven
live the same day on a throw-away story: a story whose rest did not fit its budget
held with the estimate and what to raise, started once raised; a day short of
budget made it wait (green, one comment, one alert); the estimate CLI and the run
cost record - removed (#582). Its housekeeping (#581: past days' preflight alerts
close, run-cost samples bounded) waits for E284.
D7 and D10 are proven live (#481, removed above). On 14 Nov 2026 RP6, RP8,
RP11, RP12, RP13, D9 and X8 were proven live too (#490, removed above); D8
waits for its tracker-component check (the project has no components).
X2 and X3 built on 9 Dec 2026 (#629, P1-11 and P1-12). X2 is proven live the same day
(#641, removed above): TodoMVC's 12 tests ran in two workers in Chromium, Firefox and
WebKit - 36 passed - without waiting its turn (#639, run 48256076264), and this
repository's own project ran as before. X3's browser matrix is proven with it; its
environment profiles wait for E336 (the repository variable QA_ENV).

At the pipeline's configured price ($5 per million input tokens, $25 per
million output; scale if the model's real price differs). Calibrated on 3-12
Nov 2026: $182 for about 105 fixes and 250 live checks; a clean story costs
about $1.70 end to end, an Agent 2 code run $1.10, a PR review $0.18.

| Group | Items | Range | Likely |
|---|---|---|---|
| A - no model at runtime | RP1-RP4, RP6-RP11, X6-X9, P1, P3, C2 (17) | $15-40 | $24 |
| B - light agent runs | R1-R5, D1, D2, D4-D6, X1, X4, X5, RP5, PW1, PW2 (16) | $30-85 | $50 |
| C - code generation | S1, D3, X2, X3, C1, C3 (6) | $64-118 | $88 |
| **Total** | **39 items** | **$109-243** | **about $162** |

C1 and C3 are the largest; without them about $62-158, likely about $97. The $100 daily budget
covers the work over 2-3 working days; keep the model key's own credit above
about $250.

## Suggested order

1. RP1 + RP2 + RP8 (results store, published Allure, severity and links); RP3-RP7 read RP1.
2. The P1 safety items: S1, D1, R1, R4, R5, X8 (and P1 before a second project).
3. RP3 + RP4 (dashboard, traceability matrix), then the P2 items, PW1 and PW2 with them.
