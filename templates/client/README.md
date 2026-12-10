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
.github/                      the framework's pipeline: its workflows and actions (synced, never edited)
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
   python -m scripts.client_sync --root .        # copy the runtime files and the pipeline, write .framework-version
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

## The pipeline

This repository runs the framework's whole pipeline - the same workflow files
the framework's own repository runs, copied into `.github/` by
`python -m scripts.client_sync --root .` (in a git repository's root it copies
them by default; the list is the framework's `pipelines.client_files`
setting) and hash-checked like `base_page.py`: Agent 0's impact analysis,
Agents 1, 2 and 3, Agent 4's test selection, turn-taking and browser run (the
workers and browsers `test_run` lists, `QA_ENV` from the repository variable),
Agent 5's report on the story and defects from failures on main, the hand-off
between agents, *story Done on merge*, the sweeper, the health checks, the
inventory checks and the reports. Each job checks out the framework release
`.framework-version` names into `.qa-framework/`
(`.github/actions/qa-framework`); Agent 4 fails a run whose synced file was
edited - the fix belongs in the framework. The release-only workflows
(release, container image, security scans, prompt regression) stay the
framework's. To try the framework before a release is tagged, add
`"framework_ref": "<commit or tag>"` to `.framework-version` (kept by the
sync; remove it to go back to the release).

The **Setup check** workflow (Actions tab, *Run workflow*) lists every
setting below that is missing, and what each one is for.

## Repository settings

| Setting | Tab | Read by |
|---|---|---|
| `QA_FRAMEWORK_REPO` | variable | every job: the framework repository (`owner/name`) |
| `QA_FRAMEWORK_TOKEN` | secret | every job: reads it (a private framework repository) |
| `QA_ENV` | variable, optional | Agent 4: the `environments` profile to test |
| `APP_USER_<ROLE>`, `APP_PASSWORD[_<ROLE>]` | secret | the browser runs, the inventory checks, Agent 2: one per login role the features name (`_W<n>` per worker with `per_worker`); handed on by their names, no workflow lists them |
| `GH_APP_CLIENT_ID` (variable), `GH_APP_PRIVATE_KEY` (secret) | both | the agents' identity on the repository (the framework's GUIDE, "The agents' GitHub App") |
| `JIRA_URL`, `JIRA_PROJECT_KEY`, `JIRA_BOARD_ID`, `OPENAI_API_BASE`, `LLM_MODEL`, `LLM_MODEL_LIGHT` | variable | the agents |
| `JIRA_EMAIL`, `JIRA_API_TOKEN`, `OPENAI_API_KEY` | secret | the agents |

The full list, with what each one does, is the framework's GUIDE ("CI
secrets"); the Setup check reads it from the workflows themselves.

## Another CI system

The pipeline files here are GitHub Actions. On another CI system, run the
framework's container image (`ghcr.io/<owner>/qa-agents-framework:<version>`)
with the project mounted at `/project`: `python -m scripts.qa <command>`
(examples in the framework's `templates/ci/`).

## Upgrade the framework

Read the framework's `docs/UPGRADING.md` and the CHANGELOG section of the new
version, check out the new tag at `.qa-framework/`, then run
`python -m scripts.client_sync --root .` and commit the changed runtime and
pipeline files with `.framework-version`. `python -m scripts.onboarding_check --root .` names
any config key the new schema no longer accepts.
