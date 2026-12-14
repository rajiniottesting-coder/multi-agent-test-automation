# Data handling: what leaves the pipeline, and where it goes

The framework sends text to three places: the **model gateway** (to draft,
generate, review and summarise), the **issue tracker** (Jira) and the
**repository host** (GitHub). This page lists what each agent sends to the
model, what is removed first, and what an organisation adopting the framework
must decide. It describes the code on `main`; `SECURITY.md` covers the
controls, `docs/LEGAL.md` the licence questions.

## The model gateway

Every model call goes through one client (`core/llm_client.py`) to the
configured model provider (config.yaml `model_provider`; the built-in
`openai_compatible` one sends it to the endpoint in `OPENAI_API_BASE`) - the model named in
`LLM_MODEL`, `LLM_MODEL_LIGHT` or, during a provider outage,
`LLM_MODEL_FALLBACK`. The framework sends **text only**: no screenshot, video,
trace or file is ever sent to a model.

| Agent or step | What the prompt carries |
|---|---|
| Agent 0 - impact analysis | The story's summary and description; inventory element keys and page names; the candidate scenarios' titles, steps and graph paths |
| Agent 0 - context update, notes addition | The story, the selected app-notes modules (`prompts/app_context/`), the merged change's step and page-object text |
| Agent 1 - test design | The story (summary, description, acceptance criteria, Components), `core.md` and the selected notes modules, existing scenario titles in scope; for a change story, the impacted test cases |
| Agent 1 - coverage map | The story's acceptance criteria and its test cases |
| Agent 2 - code generation | The approved test cases, the inventory entries in scope (pages, elements, selectors, notes), page-object signatures, the reference feature, steps and page object, validator errors during repairs |
| Agent 2 - review fix | The reviewer's comments, the story's files and their validator errors |
| Agent 2 - exploration and method drafts | The story, its test cases, the refusal, the links found on the application's pages (PW1); a reserved page object's signatures |
| Agent 3 - review | The pull request's changed files (test code whole, docs as diffs), the BasePage helpers and page-object methods they call |
| Agent 5 - report | Test names, results, durations, first error lines, the story's summary |
| Triage - selector healing | The failing step, the stale key, the live page's element names and selectors (PW2) |
| Pipeline health - model check | A fixed one-line prompt |

**Removed before every call.** The value of every credential the workflows
pass (the model provider's declared credentials - `OPENAI_API_KEY` for the
default one - `GITHUB_TOKEN`, `GH_PAT`, `GH_APP_PRIVATE_KEY`,
`JIRA_API_TOKEN`, `JIRA_EMAIL`, every `APP_USER_<ROLE>` and `APP_PASSWORD`), any
private-key block and any token-shaped string (`core.redaction.secrets_removed`,
applied in the model client to every message). Test data the prompt carries
on purpose - an email address or a product name in `core.md` - is sent as is.

**Not controlled by the framework.** How long the gateway or the model
provider keeps prompts and answers, whether they are used for training, and
in which region they are processed: these are the gateway's and the
provider's terms. Prompt caching (`LLM_PROMPT_CACHE`, on by default) asks the
provider to keep the static prompt prefix for a few minutes; set it to `0` to
send nothing for caching.

## The issue tracker and the repository host

- **Tracker:** test cases, review sub-tasks, defects, comments, labels and
  hidden issue properties (cost ledger, coverage, failed-scan counts, Agent 3's
  review summary, flaky-test and run-cost records on the pipeline health
  issue). Every comment is redacted first (`core.redaction.redact`: credentials,
  token-shaped strings, credential headers, signed-URL tokens and email
  addresses).
- **Repository host:** branches, pull requests, review comments, and CI
  artifacts (JUnit, HTML and Allure reports, screenshots, videos and traces of
  the application under test, kept 3 days) and the GitHub Pages reports site.
  Screenshots and videos show whatever the application showed: run the
  pipeline against a test environment with test data, never production data.
  A failed test's Playwright trace records what was typed and the requests
  the page sent, so every login and credential value in it is replaced with
  `[redacted]` before it is kept (`core.redaction.scrub_file`; a trace that
  cannot be cleaned is not kept). A screenshot or video still shows a login's
  user name if the page showed it; a password field is masked. In a public
  repository anyone signed in to GitHub can download the artifacts.
- **CI logs:** every log record the agents and scripts write is redacted
  before it is written - its message, its arguments and its traceback
  (`core.redaction.redact_log_records`, installed when `core` is imported).
  GitHub masks only the secret values it was given; an error quoting another
  key, a token or an e-mail address is masked here. Text a step prints
  without the logger (a tool's own output) is not covered.

## A support bundle

`python -m scripts.support_bundle` writes a zip on the machine that runs it
and sends nothing anywhere: the version, which settings are set (names only),
the redacted config and, with `--run <id>`, the redacted job logs of one CI
run. It leaves only when a person shares it - read it first: an
application's own data in a log (a name, an order number) is not a secret and
stays in.

## What an adopting organisation decides

1. Which gateway and model provider may receive the prompts above, under
   which data-processing terms and region.
2. That `prompts/app_context/` and the inventory hold no personal or
   confidential data beyond what the provider may receive - test accounts and
   test data only. Credentials go in the repository's secrets, never in notes.
3. Who may read the CI artifacts and the GitHub Pages site (repository
   visibility; a Pages site can be read by anyone with its address - also for
   a private repository on a paid plan - unless GitHub Enterprise Cloud's
   private Pages is used). Without Pages the reports stay on the store branch,
   readable by whoever can read the repository.
4. Retention: CI artifacts at most 3 days (`retention-days: 3`; the daily
   *Artifact cleanup* deletes them after 2), the reports store 90 days
   (`reporting.keep_days`), a closed defect in the history 730 days
   (`reporting.defect_keep_days`), day-spend records 35 days
   (`pipeline_health.spend_keep_days`), tracker comments as the tracker keeps
   them.
