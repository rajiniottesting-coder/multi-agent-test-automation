# <Your application> - QA project

This repository holds one application's test project for the multi-agent QA
framework: its configuration, page inventory, notes, features, page objects
and step definitions. The framework itself (the agents, validators, prompt
templates and the config schema) is not copied here; it runs from a release
checkout, pinned by `.framework-version`.

```
config/config.yaml            the application's settings (checked against the framework's schema)
app_inventory/app.json        pages, element keys and selectors (docs/INVENTORY.md in the framework)
prompts/app_context/core.md   the notes Agent 1 and Agent 2 read; one module per Component
features/                     Gherkin features (Agent 2 writes them; one is your reference)
pages/                        page objects; base_page.py is the framework's (synced, never edited)
tests/step_defs/              step definitions; conftest.py is the framework's (synced, never edited)
.framework-version            the framework release and the hash of each synced file
```

## Set up

1. Get the framework release named in the framework's CHANGELOG (a tag
   `v<version>`), as a checkout or its release archive, at `.qa-framework/`
   (ignored by git).
2. Install its locked dependencies:
   `pip install --require-hashes -r .qa-framework/requirements.lock` (Python
   3.13), then the browsers `test_run.browsers` lists:
   `bash .qa-framework/scripts/install_browser.sh chromium firefox` (the names
   it lists).
3. Point Python at the framework and the framework at this project, from this
   folder:

   ```bash
   export PYTHONPATH="$PWD/.qa-framework" QA_PROJECT_ROOT="$PWD"
   python -m scripts.client_sync --root .        # copy the runtime files, write .framework-version
   ```
4. Replace every `<placeholder>` in `config/config.yaml` and
   `prompts/app_context/core.md`; copy `.env.example` to `.env` and fill it.
5. Build the inventory with the framework's inventory tools
   (`python -m scripts.generate_inventory`), then curate it.
6. Write one reference feature, step-definition file and page object by hand
   and name them in `app_under_test.reference_files`.
7. Check readiness: `python -m scripts.onboarding_check --root .` - every
   FAIL names what to do.

## Run

- Browser tests: `pytest tests/step_defs`. How they run comes from
  `test_run` in `config/config.yaml`: `test_data` (`shared` accounts,
  `test_owned` data, or an account set `per_worker`), `workers` and
  `browsers`. `python -m core.test_run` prints what it resolves to.
- Another environment: `QA_ENV=<profile>` picks a profile from
  `environments` in `config/config.yaml` (its base URL and its own
  credentials); unset, the top-level settings apply.
- The CI workflow `.github/workflows/qa-tests.yml` does the same on every pull
  request against the pinned release - the workers and browsers `test_run`
  lists, and `QA_ENV` from the repository variable - and fails when a synced
  file was edited or the config does not match the release's schema.

## Repository settings

| Setting | Tab | Read by |
|---|---|---|
| `QA_FRAMEWORK_REPO` | variable | qa-tests: the framework repository (`owner/name`) |
| `QA_FRAMEWORK_IMAGE` | variable | qa-agents: `ghcr.io/<owner>/qa-agents-framework:<version>` |
| `QA_FRAMEWORK_TOKEN` | secret | both: reads the framework repository and its image (private) |
| `QA_ENV` | variable, optional | qa-tests: the `environments` profile to test |
| `APP_USER_<ROLE>`, `APP_PASSWORD` | secret | qa-tests: one per login role (`_W<n>` per worker with `per_worker`) |
| `QA_AGENT_TOKEN` | secret | qa-agents: writes branches and pull requests (a GitHub App token or a PAT) |
| `JIRA_URL`, `JIRA_PROJECT_KEY`, `JIRA_BOARD_ID`, `OPENAI_API_BASE`, `LLM_MODEL`, `LLM_MODEL_LIGHT` | variable | qa-agents |
| `JIRA_EMAIL`, `JIRA_API_TOKEN`, `OPENAI_API_KEY` | secret | qa-agents |

A repository of its own gets the browser tests and Agents 1-3, not the whole
pipeline (the framework's `docs/KNOWN_LIMITATIONS.md`, L64).

## The agents

`.github/workflows/qa-agents.yml` runs Agents 1, 2 and 3 from the framework's
container image (`ghcr.io/<owner>/qa-agents-framework:<version>`, the version
in `.framework-version`): by hand, from a tracker rule (`repository_dispatch`
with the agent as event type), and on every pull request (Agent 3). Its header
lists the variables and secrets it needs. On another CI system, run the same
image with the project mounted at `/project`: `python -m scripts.qa <agent>`
(examples in the framework's `templates/ci/`).

## Upgrade the framework

Read the framework's `docs/UPGRADING.md` and the CHANGELOG section of the new
version, check out the new tag at `.qa-framework/`, then run
`python -m scripts.client_sync --root .` and commit the changed runtime files
with `.framework-version`. `python -m scripts.onboarding_check --root .` names
any config key the new schema no longer accepts.
