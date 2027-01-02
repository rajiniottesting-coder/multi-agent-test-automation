# <Your application> - QA project

This repository holds one application's test project for the multi-agent QA
framework: its configuration, page inventory, notes, features, page objects
and step definitions. The framework itself (the agents, validators, prompt
templates and the config schema) is not copied here; it runs from the
framework's container image (no access to the framework's repository needed),
or from a release checkout - pinned by `.framework-version` either way.

```
config/config.yaml            the application's settings (checked against the framework's schema)
app_inventory/app.json        pages, element keys and selectors (the framework's docs/INVENTORY.md)
prompts/app_context/core.md   the notes Agent 1 and Agent 2 read; one module per Component
features/                     Gherkin features (Agent 2 writes them; one is your reference)
pages/                        page objects; base_page.py is the framework's (synced, never edited)
tests/step_defs/              step definitions; conftest.py is the framework's (synced, never edited)
.github/                      the framework's pipeline: its workflows and actions (synced, never edited)
.framework-version            the framework release and the hash of each synced file
```

## The framework's manual

The image holds it at `/opt/qa-framework/docs/` - the guide (`GUIDE.md`), the
quick start, the reuse guide (`REUSE_FOR_NEW_PROJECT.md`: every file this
project must provide, and why), the inventory reference (`INVENTORY.md`), the
user and admin guides, data handling, known limits, the legal notes and the
upgrade notes. Copy it out next to this project (the folder is yours to keep
or ignore):

```bash
docker run --rm -v "$PWD:/project" --entrypoint cp qa-agents-framework:<version> -r /opt/qa-framework/docs /project/framework-docs
```

A release checkout has the same files in `.qa-framework/docs/`. Below, "the
framework's GUIDE" and the like name those files.

## Set up from the container image (recommended)

The image holds the framework, its Python packages, the browsers, git, Java
and the Allure report tool. You need Docker, and the image as a registry
name or as a file (`qa-agents-framework-<version>-image.tar.gz`).

1. Load it, if you have the file, and put it where your CI can pull it -
   your own registry:

   ```bash
   docker load -i qa-agents-framework-<version>-image.tar.gz     # -> qa-agents-framework:<version>
   docker tag qa-agents-framework:<version> <your-registry>/qa-agents-framework:<version>
   docker push <your-registry>/qa-agents-framework:<version>
   ```
2. Start the project in an empty folder (the new repository's root):

   ```bash
   docker run --rm -v "$PWD:/project" qa-agents-framework:<version> sync --new
   ```
   This writes this template, the framework's runtime files and its pipeline
   (`.github/`), and `.framework-version`. On Windows use `-v "%cd%:/project"`.
3. Fill `config/config.yaml`, `prompts/app_context/core.md` and `.env`, as
   below (steps 4 to 7); every framework command runs the same way:
   `docker run --rm -v "$PWD:/project" --env-file .env qa-agents-framework:<version> <command>`
   - `onboard`, `inventory`, `agent1`, `job agent4-test`... (`--help` lists them;
     `job --list` the pipeline's jobs, which run the same on every CI system).
4. On GitHub, set the repository variable `QA_IMAGE` to the image's name in
   your registry (`<your-registry>/qa-agents-framework:<version>`). Every job
   of the pipeline then runs in the image; `QA_FRAMEWORK_REPO` is not needed.
   GitHub's own registry (ghcr.io) works public or private: every job holds
   `packages: read`, and the runner signs in with the job's token. A private
   package must let this repository read it (the package's settings, *Manage
   Actions access*; a package the repository pushed itself already can).
   Another registry must let the runner pull without a login (public, or a
   runner that is already logged in). On another CI system, use the image as
   the job's image (the framework's `templates/ci/`).
5. Upgrade: load the new version, run `sync` again with it (the image's
   version must be the one `.framework-version` names - a job refuses
   another), and set `QA_IMAGE` to it.

## Set up from a release checkout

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
| `QA_IMAGE` | variable | every job runs in the framework's image (`<registry>/qa-agents-framework:<version>`); the image route |
| `QA_FRAMEWORK_REPO` | variable | every job: the framework repository (`owner/name`); the release-checkout route only |
| `QA_FRAMEWORK_TOKEN` | secret | every job: reads it (a private framework repository); the release-checkout route only |
| `QA_ENV` | variable, optional | Agent 4: the `environments` profile to test |
| `APP_USER_<ROLE>`, `APP_PASSWORD[_<ROLE>]` | secret | the browser runs, the inventory checks, Agent 2: one per login role the features name (`_W<n>` per worker with `per_worker`). List the roles in `test_run.login_roles` (config.yaml) and run `sync`: it names their secrets in this project's workflows; a role not listed is handed to no run |
| `GH_APP_CLIENT_ID` (variable), `GH_APP_PRIVATE_KEY` (secret) | both | the agents' identity on the repository (the framework's GUIDE, "The agents' GitHub App") |
| `JIRA_URL`, `JIRA_PROJECT_KEY`, `JIRA_BOARD_ID`, `OPENAI_API_BASE`, `LLM_MODEL`, `LLM_MODEL_LIGHT` | variable | the agents |
| `JIRA_EMAIL`, `JIRA_API_TOKEN`, `OPENAI_API_KEY` | secret | the agents |

`JIRA_*` and `OPENAI_*` are the default adapters' names (the Jira tracker, the
openai_compatible model provider). Another tracker or model provider declares
its own; the workflows hand on whichever the configured adapter declares
(`tracker-settings`, `model-settings`), so they need no edit.

The full list, with what each one does, is the framework's GUIDE ("CI
secrets"); the Setup check reads it from the workflows themselves.

## Another CI system

The pipeline files here are GitHub Actions. On another CI system, run the
framework's container image (`<your-registry>/qa-agents-framework:<version>`)
with the project mounted at `/project`: `python -m scripts.qa <command>`
(examples in the framework's `templates/ci/`, also in the image at
`/opt/qa-framework/templates/ci/`).

## Upgrade the framework

Read the framework's `docs/UPGRADING.md` and the CHANGELOG section of the new
version, check out the new tag at `.qa-framework/`, then run
`python -m scripts.client_sync --root .` and commit the changed runtime and
pipeline files with `.framework-version`. `python -m scripts.onboarding_check --root .` names
any config key the new schema no longer accepts.
