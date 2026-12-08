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

### Upgrade notes
- First release: start a project from templates/client/ (its README.md).
- No licence has been granted yet (LICENSE, docs/LEGAL.md): this is a
  pre-release for internal use until that decision is made.
