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
   `pip install --require-hashes -r .qa-framework/requirements.lock` and
   `python -m playwright install chromium`.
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

- Browser tests: `pytest tests/step_defs`
- The CI workflow `.github/workflows/qa-tests.yml` does the same on every pull
  request against the pinned release, and fails when a synced file was edited
  or the config does not match the release's schema.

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
