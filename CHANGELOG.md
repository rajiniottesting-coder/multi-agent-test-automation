# Changelog

Every release of the framework, newest first. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html): what counts as a
breaking change for a client project is in docs/UPGRADING.md.

A release is cut by pushing the tag `v<version>` on main; the release workflow
refuses a tag whose version is not core/version.py's or has no section here
(scripts/release.py). Each section ends with **Upgrade notes**: what a client
project must do, or "Nothing to change".

## [Unreleased]

## [1.0.0-rc.1] - 2026-12-09

The first versioned release: the framework as it runs this repository's own
project, packaged so another application's project can run on it.

### Added
- Six agents: Agent 0 (impact of a change story, PR code-change and nightly
  drift checks), Agent 1 (test cases from a story), Agent 2 (plan, code,
  validators, repair, pull request, review fixes), Agent 3 (AI code review),
  Agent 4 (unit suite and BDD browser run), Agent 5 (verdict and cost back to
  the tracker); people approve test cases and merge pull requests.
- Tracker and repository-host adapters behind Protocols (Jira, GitHub), the
  page inventory and its tools, the app notes, the budget preflight and usage
  ledger, the provider fallback and the failure paths (docs/GUIDE.md).
- Security: locked dependencies with hashes, dependency and secret scanning,
  CODEOWNERS, pinned workflow actions, credentials removed from prompts
  (SECURITY.md, docs/DATA_HANDLING.md, THIRD_PARTY_NOTICES.md).
- config/config.yaml checked against the framework's schema
  (config/config.schema.yaml) when every agent starts.
- Packaging: two roots - the framework (FRAMEWORK_ROOT) and the project
  (QA_PROJECT_ROOT, QA_PROJECT_PATH) - so a project can live outside this
  repository or in a folder of it; the client project template
  (templates/client/), the runtime-file sync (scripts/client_sync.py), the
  release archive and its smoke test (scripts/release.py), this changelog and
  docs/UPGRADING.md.
- A second application: the TodoMVC project in examples/todomvc (no login,
  one page), onboarded and run end to end (SCRUM-472, SCRUM-473, SCRUM-475).
  Several projects share one tracker project through `tracker.scope`; the
  workflows run for a project folder (`.github/actions/qa-project`,
  scripts/qa_project.py) - Agents 1 and 2 by their `project` input, the hand-off
  or a tracker rule's `client_payload.project`, Agents 3, 4, 5 and Story Done by
  the pull request's files; Inventory draft crawls an application from CI.

### Fixed
- A file quoted whole in a prompt can no longer close the prompt's code fence
  (core/fences.py); a model reply's answer is its longest whole JSON object.
- click_in_row hovers the row first when its control shows only on hover.
- Agent 3 reviews a pull request that adds a project's reference files and
  inventory against them, instead of failing on the base branch.
- Agent 2's import gate resolves a project's imports against the framework's
  modules and requirements as well as the project's own.

### Upgrade notes
- First release: start a project from templates/client/ (its README.md), or a
  folder of this repository (docs/REUSE_FOR_NEW_PROJECT.md).
- No licence has been granted yet (LICENSE, docs/LEGAL.md): this is a
  pre-release for internal use until that decision is made.
