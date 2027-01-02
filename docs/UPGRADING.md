# Upgrading a project to a new framework release

The framework (agents, validators, prompt templates, the config schema) is
released as a versioned source archive; an application's project (config,
inventory, notes, features, page objects, step definitions) pins one release
and runs on it. This page says what a version number promises and how a
project takes a new one.

## Two kinds of project

| Where the project lives | How it runs the framework |
|---|---|
| Its own repository, made from `templates/client/` | A checkout of a framework tag at `.qa-framework/`, on `PYTHONPATH`, with `QA_PROJECT_ROOT` at the project (templates/client/README.md) |
| Its own repository, its pipeline | The framework's own workflows and actions, copied into `.github/` by `scripts/client_sync.py` with the runtime files; each job checks out the release `.framework-version` names (templates/client/README.md, "The pipeline"). Upgrading re-syncs them. On another CI system: the framework's container image (`ghcr.io/<owner>/qa-agents-framework:<version>`) with the project mounted at `/project`, `templates/ci/` |
| A folder of the framework's repository (`examples/<app>/`) | The repository's own code; the workflows set `QA_PROJECT_ROOT` and `QA_PROJECT_PATH` to the folder (`.github/actions/qa-project`); its runtime files are re-synced in the same pull request as a framework change to them (a unit test fails otherwise) |
| The framework repository's root (this repository's own project) | Nothing to set: both roots are the repository |

`config/paths.py` holds both roots. Repository paths in the code are
project-relative; the repository-host adapter adds and strips the project's
folder (`QA_PROJECT_PATH`, else found from the nearest `.git`), so a pull
request's files outside the project are not the project's.

## What a version promises

`MAJOR.MINOR.PATCH` (core/version.py, CHANGELOG.md):

| Change | Version part | A project must |
|---|---|---|
| A config key renamed, removed or retyped; a runtime file's fixture or method removed or changed; a workflow input, environment variable or secret renamed; an inventory field's meaning changed | MAJOR | follow the release's Upgrade notes |
| A new agent feature, config key (with a default), inventory field or check | MINOR | nothing (re-sync the runtime files) |
| A fix | PATCH | nothing (re-sync the runtime files) |

A pre-release (`1.0.0-rc.1`) promises nothing between its own candidates.

## Upgrading

1. Read the CHANGELOG sections between your version (`.framework-version`)
   and the new one, the **Upgrade notes** above all.
2. Check out the new tag at `.qa-framework/` (or extract its release archive;
   its `.sha256` file is beside it on the release page).
3. Install its locked dependencies:
   `pip install --require-hashes -r .qa-framework/requirements.lock`.
4. Re-sync the runtime files and record the version:
   `python -m scripts.client_sync --root .` - commit the changed files with
   `.framework-version`. Never edit a synced file in the project: the CI check
   (`--check`) fails on an edited copy, and a change belongs in the framework.
5. Check the config against the new schema:
   `python -m scripts.onboarding_check --root .` - an unknown or retyped key
   is an error naming the key (and the closest known one), an unused key a
   warning. Every agent runs the same check when it starts.
6. Run the project's suite against the new release before merging the
   upgrade. In image mode the two checks of the upgrade pull request read two
   versions: Agent 4 runs the pull request's `.framework-version`, Agent 3 the
   base branch's (it runs no code of the pull request). One image holds one
   version, so one of them stops with "The image holds framework ...". With
   `QA_IMAGE` already on the new image that is Agent 3: Agent 4's result is
   the check to read, and Agent 3 works again after the merge.

## Releasing the framework (maintainers)

1. In one pull request: bump `core/version.py`, move the CHANGELOG's
   `[Unreleased]` entries into `## [<version>] - <date>` with its Upgrade
   notes.
2. After the merge, tag the merge commit on main and push the tag:
   `git tag v<version> <commit> && git push origin v<version>`.
3. The Release workflow checks the tag against the code and the CHANGELOG,
   runs the unit suite, builds the archive (`.gitattributes` export-ignore
   leaves out this repository's own project), smoke-tests it as a client
   project and publishes the GitHub release with the archive and its sha256.
   A version with a suffix is a pre-release.
