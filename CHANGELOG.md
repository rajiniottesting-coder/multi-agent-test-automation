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

## [1.0.0-rc.5.2] - 2027-01-02

Fixes found by running rc.5.1 for two weeks and auditing the image for a
project that has nothing but the image: the image carries the framework's
manual, the nightly inventory update passes its own self-test again and adds
only elements with a handle of their own and a name that says what they are,
a phase is handed only the tokens its steps name, and Inventory Health says
when its check never ran.

### Changed

- The container image now carries the framework's manual at
  `/opt/qa-framework/docs/`: the guide, the quick start, the reuse guide, the
  inventory reference, the user and admin guides, data handling, known
  limits, the legal notes and the upgrade notes. Only the upgrade notes were
  in it, so a project using the image alone - no access to this repository -
  had no guide to the files it must provide; the client template's README
  says where the manual is and how to copy it out. This repository's own
  history and plans (the decisions log, the backlog, the validation track)
  stay out, and the image's release check now requires the guide, the reuse
  guide and the inventory reference. Four lines of the guide and the quick
  start that named this repository's own application are neutral.

### Fixed

- A failed scenario with a blank or quoted example value lost the run's whole
  test report: its screenshot's file name carried the value (`""`), the
  artifact store refused the upload, and Agent 5 had nothing to report. File
  names keep letters, digits, `_`, `.` and `-`. The evidence of a test with
  parameters is now also attached to the Allure report; it never was.
- GitHub held a client project's scheduled runs as possibly malicious until a
  person approved each workflow, the owner's own included: every settings step
  was handed all of the repository's secrets. `sync` now writes a project's
  workflows with the secrets named one by one - what its tracker and model
  adapters declare and the logins of `test_run.login_roles` (new, in
  config.yaml) - and nothing else. The framework's own workflows still name no
  tracker, provider or role. The Setup check reports a role without its
  secret and a login secret without its role.
- A link with no name, label or text was named by its kind alone, so the
  nightly update proposed carousel controls as the family `links`; a link
  whose visible text was its own URL was named from the URL
  (`https_<host>_api_links`) - Agent 3 on nightly updates #781 and #784. Such
  a link is now named by where it goes: its fragment, else its last wordy
  path segment, else the start page (or, for an absolute link to a site's
  root, that site). A record id, a hash or a script makes no name.

- A unit test of the family-read rule took the inventory's first family; a
  nightly update put a conditional family first, whose one-time read is
  legal, and the test failed every update's self-test. It takes a family
  that is always there.

- The nightly inventory update proposed a second node of a key pinned
  `>> nth=0` under the bare selector, which then matched both (a link to the
  start page on seven pages beside the menu's key; a link in a note that the
  header's link also matches). The crawl counts every new element's selector
  on its second load of the page: more than one node, and not a declared
  family, is listed as having no durable selector, never added.
- A declared family of links was still added when its selector also matched
  a link a key already covers (Agent 3 on nightly update #779: the links to
  two listings held the menu's own links, pinned `>> nth=0`, and their footer
  copies besides the page's buttons). A link selector - family or not,
  narrowed by its text or not - that also matches a covered link is listed,
  never added; read from the marks the crawl already leaves on covered nodes.

- Every nightly inventory update from 16 Dec 2026 failed its own Agent 4
  self-test: framework examples and unit tests (#747, #752) were built from
  the demo application's category links, and once the crawl coined an
  inventory key from that path the golden-rule guard named them. The
  examples are neutral now, and the guard also reads the URL paths the
  application notes quote, so such an example fails the day it is written,
  not when a nightly update happens to coin the same name.
- The Security check was red from 22 Dec 2026 on a new pillow advisory
  (CVE-2026-137940, no fixed release): accepted in SECURITY.md until a fixed
  release - pillow comes only through the report charts and PDFs, and
  nothing calls `ImageMath`.

- Inventory Health's report said the verifier "crashed" when it never ran
  because an earlier step of the job failed. It now says the inventory was
  not checked and points at the failed step; the run stays red.

- Inventory Health read the application a "second" time after an earlier
  step of its pipeline had failed: its first reading was skipped, so the
  probe and the second reading saw no exit code and ran as the run's only
  reading, without what had failed (a login, say). They now run only after a
  first reading that ran and found something.

- Agent 4's report, summary and verdict phases and Agent 2's code phase were
  handed the run's token though none of their steps uses it; it sat in the
  process that follows the pull request's code. A phase is now handed a token
  only when one of its steps names that role (a guard over every workflow).
- `qa job --names-to-drop` printed a note such as "(the tracker's variables
  could not be read)" among the variable names, so the GitLab template's
  `env -u` line ran a word of it as the command. Only names are printed; the
  note goes to stderr and the runner refuses the step itself.

### Upgrade notes

- A client repository re-syncs (`sync`, or the sync pull request): its
  `.framework-version` names 1.0.0-rc.5.2 and the workflows from
  #758 and with their secrets named. Before the sync, list the login roles
  the features use in config.yaml `test_run.login_roles` (`[]` for none);
  without it nothing breaks, but the workflows that sign in are still handed
  every secret and GitHub may hold them. A
  `QA_IMAGE` project takes the 1.0.0-rc.5.2 image, which refuses a project
  still pinned to 1.0.0-rc.5.1. The manual is in the image at
  `/opt/qa-framework/docs/`.

## [1.0.0-rc.5.1] - 2026-12-15

Fixes found by validating rc.5 end to end with the image package private (a
public and a private round, every agent and workflow, a client project):
the image follows main after every merge, Agent 0 no longer analyses a story
its own run undoes, a deployment signal survives an unreadable key,
explorations propose links by their destination or text and tell same-text
links apart, and a list an explored page shares is declared `multi_match`.

### Changed

- The project check (`onboard`, the Setup check's first section) checks the
  configured model provider like the tracker and the repository host:
  registered, constructed and complete against the `ModelProvider` Protocol;
  a project's own provider (`model_provider.adapter_module`) is loaded first.
- The image check imports every module of the framework the image holds, not
  only the commands' (a job step runs some by `python -m` that no command
  names, such as `scripts.reports_store`), builds the steps of every pipeline
  job (`qa job --plan`, all 25), and loads a project's own model provider
  beside its own tracker and repository host.
- No workflow text names a tracker: Agent 4's reporting job is *Post Results
  to the Tracker* (no required check named the old one), and the comments
  and Agent 1's dry-run description say "the tracker".

### Fixed

- A page proposed by an exploration took a list another page declares a family
  (every item's details link, every buy link) as one key each, without
  `multi_match`, so a test would act on the first match only. Such a key is
  now declared `multi_match` on the new page too when it is the covering
  family's own selector or was read on several elements.

- An exploration could not choose between two links reading the same text in
  two groups ("Dress" under "Women" and under "Kids") and proposed nothing.
  Each link read for an exploration now carries the group it sits under -
  the toggle that opens its container, the container's label, or a labelled
  landmark - and the choice prompt shows it.

- An exploration (and the nightly inventory update) proposed no link found by
  its destination: every `href` handle counted as "no durable selector", and
  elements sharing one selector were pinned by position (`>> nth=N`) and
  refused. Links found by their destination are now durable; links whose
  destination ends in a record number become one family key declared
  `multi_match` (and `conditional` when all its links were hidden, as in a
  collapsed panel); other elements sharing a selector are narrowed by their
  own text (`:text-is(...)`). Only an element with neither is still pinned by
  position - by its place among all the elements sharing the selector - and
  left out. A family any collapse makes is now declared `conditional` when
  every member was hidden; before, the hidden members' names were declared
  and the family was not.

- A deployment signal that named a story the tracker could not read (a
  wrong or deleted key) ended in a traceback and signalled none of the
  others. The story is now named in an error annotation, the other stories
  are still signalled, and the run exits 1.

- The image image mode runs (`ci-main`) was built only by hand, so it ran
  older code after each merge until someone rebuilt it. The Container image
  workflow now also runs on every push to main and pushes `ci-main`: the
  repository's code and the image stay in step.

- A one-story Agent 0 run analysed a change story while the same run's
  reconcile undid it, so the undone story got a second Impact Review. The
  scan now waits for reconcile, and a story labelled `impact-reverted` is not
  analysed (a retry is a person's: remove the label, add `impact-check`).

- `ai-regenerate` on a change story did nothing: regenerate mode skipped the
  change-story work, and a change story owns no test cases of its own, so the
  run ended "no test cases" (Agent 2 49446733734). A regeneration
  now redoes the revisions and retirements from main on a fresh `-revN`
  branch.

- Agent 3 reviewed a change story's pull request against today's inventory,
  so every revised test "could not pass" (#741: request_changes for a
  selector the story's context-update pull request #740 already updates). It
  now reads the inventory as the story's open context-update pull request
  leaves it, and the prompt says the old behaviour stays until deployment.

- A context update's wording change also renamed inventory fields that name
  things rather than show the application's text (#740: the page's
  Component "Test Cases", the tracker's label, became "Test Case
  Catalogue"). Components, addresses, code names and lists of element keys
  are never edited (`NOT_WORDING`).

- Agent 2's gate let a page object read another page object's element
  (`NavPage.sel("...")` in the Test Cases page object, #741), side-stepping
  that page object - a reserved one included; only the repository's unit
  test caught it, after the pull request opened. The gate now refuses it,
  naming the page object whose method the step needs.

- A failure whose comparison already ignored letter case was diagnosed as
  "letter case" (#737: two different headings compared with casefold):
  pytest's explanation prints each text and its casefold,
  which match apart from case. The letter-case reading now needs a comparison
  that did not ignore case.

- `ai-update` on a story with no markered scenario on main (its scenarios
  still in its open pull request) only logged "never been processed with
  markers" and kept the label, so every scan repeated it. It now tells the
  story once - merge the open pull request #N first, or add `ai-regenerate`
  - and takes the label off.

- The tracker watcher told the owners of test cases a change story was
  revising to add `ai-update` (Pipeline health 49373253869: three comments
  while the change story's pull request was updating those scenarios). A
  test case a change story still applies (`impact-applied`) is left to it.

- A story whose test cases need a page the inventory lacks was refused as
  "change the test case" and nothing was explored, when the plan left them
  out in its own skip form ("needs <the element> on <page>") without the
  closing "not in the app inventory". That form is read as the inventory
  lacking it, so the exploration is requested.

- A test case Agent 1 drafted for a throw-away story carried no throw-away
  label; it now carries its story's, like the story's defects.

- A defect raised for a throw-away story (the `cleanup.delete_label` label,
  `test-data`) carried only the triage's label (#737's raise-defect), so the
  clean-up and the reports treated it as a real defect. It now carries
  its story's throw-away label.

- A review fix (`/fix`) that the regeneration did not make in code was still
  pushed and answered as made: on #737 a request for a raw locator in a step
  definition came back as a docstring saying it was not applied, and the
  reply said the step would use the locator. A fix that changes a Python
  file's comments or docstrings only is now declined and nothing is pushed
  for it, unless the comment asked for documentation alone (the triage's new
  `documentation_only`); the triage also declines a request that breaks the
  rules every pull request is checked against, naming the rule.

- Image mode (`QA_IMAGE`) could not pull a private image from ghcr.io: the
  jobs' tokens had no `packages` permission, so the runner's login was
  refused (403) - only a public package worked. Every job that runs in the
  image now holds `packages: read`, so the framework's image works from
  ghcr.io whether its package is public or private (probe: the same private
  image pulled with it, refused without; a Docker Hub image and an empty
  `QA_IMAGE` are unchanged).

- Image mode in the framework's own repository set up Python and ran pip
  inside the container (Sweeper 49311095525: setup-python 'Unable to locate
  executable file: lsb_release'; Artifact cleanup 49311099926: 'pip: cannot
  execute'): the qa-framework action set `QA_IN_IMAGE` only for a client
  project. It now sets it whenever the job runs in the framework's image;
  the checkout's code stays first on PYTHONPATH, and the checkout is the
  project (`QA_PROJECT_ROOT`), not the image's default `/project` (Agent 3
  49313624387 and Inventory Health 49313560947: '/project/config/config.yaml'
  not found). Agent 4's unit gate there installs the dev-only tools the image
  leaves out (`runtime_lock.py --install-dev`: actionlint and ShellCheck,
  hashed, into a temporary folder on the tests' PATH), and the JavaScript
  check uses Playwright's own node when there is no other - the gate refused
  both tests' skips (Agent 4 49316898276). Artifact cleanup's and
  Agent 0's gate's own `pip install` steps are skipped in the image too, and
  the unit test that checks every image-mode job now catches any `pip
  install`, not only the hashed requirements.

- Agent 0's pull-request job (a pull request changing pages/ or the
  inventory) failed 'No module named scripts' since 1.0.0-rc.5 (#721):
  it checks the framework out into base/ and runs `python -m scripts.qa`
  from the workspace's root, and in the framework's own repository nothing
  put base/ on the path. The qa-framework action now exports PYTHONPATH in
  this repository as it does for a release and the image.

- The Setup check in CI reported the model provider's key "not set" though
  it was (Setup run 49263089420): its step holds no model key - the job
  runner gives a credential only to the steps of its role - and the check
  read the value. It now reads the names: model-settings' and
  tracker-settings' lists of what they handed on (`MODEL_ENV_NAMES`,
  `TRACKER_ENV_NAMES`), and the job runner's own list of the credentials it
  held back from the step (`QA_WITHHELD_SETTINGS`, names only - on any CI
  system). Before 1.0.0-rc.5 the workflow handed the check SET_OPENAI_*
  flags instead.

### Upgrade notes

- A client repository re-syncs to take the workflows' new wording; no
  setting changes. A `QA_IMAGE` project takes the 1.0.0-rc.5.1 image; the
  framework repository's own `ci-main` is now rebuilt on every merge.

## [1.0.0-rc.5] - 2026-12-14

The tool-neutral base before GitLab (rc.6) and Azure DevOps (rc.7): every
pipeline job's steps are the framework's own (`qa job`), credentials reach a
step by role, and the model provider is an adapter like the tracker and the
repository host - no tracker, host, CI system or model API is named outside
its adapter, and no workflow names a provider's settings or a model.

### Changed

- Every pipeline job's steps are the framework's: `python -m scripts.qa job
  <name>` runs a job's steps in order, with their conditions, the arguments
  built from the run's inputs and each step's credentials
  (`scripts/qa_job.py`, `core/job_runner.py`; `qa job --list`, `--plan`).
  The 19 synced workflows keep only GitHub's own steps - triggers, secrets,
  checkout, caches, artifacts, Pages - between a job's phases; another CI
  system writes its triggers and runs the same jobs (`templates/ci/`).
- Credentials reach a step by role, never by a tool's name: the pipeline
  hands the job `QA_AGENT_TOKEN` (the agents' identity), `QA_RUN_TOKEN` /
  `QA_RUN_REPO` (the run's own), the model's key and the application's
  logins; each step gets only the roles it names, as the variables the
  repository host's adapter reads. The unit gate and the application probes
  hold none, and a step cannot hand on a credential of a role it does not
  hold: the value is dropped and its name logged. A step that runs the pull
  request's own code (the unit gate, the browser run) is refused while the
  job's process holds a credential its role does not name, the tracker's
  settings or any variable named like one (and when an adapter cannot be
  read, the guards fail closed) - a process can
  read its parent's environment - so Agent 4's unit gate runs in a step of
  its own before the logins, with no token, and the browser run's step holds
  the logins only.
- What a job reads of its run is the same on every CI system
  (`core/ci_env.py`: `event_name()`, `inputs()`, `payload()`,
  `review_request()`, `pr_merged()`, `mask()`), and the steps only GitHub ran
  are repository-host capabilities (`dispatch_workflow`,
  `get_latest_artifact_file`; for the Reports' results store `git_http_auth`,
  `git_identity`, `run_artifact_zip` - `scripts/reports_store.py`).
- The image no longer installs `unzip`: no step calls it.
- The model provider is an adapter, like the tracker and the repository host
  (`integrations/model_provider.py`, config.yaml `model_provider`: `type`,
  `default_model`, `adapter_module`). The built-in `openai_compatible`
  provider (`integrations/openai_compatible.py`) is what every agent used
  before; a project's own module registers another
  (`register_provider(name, factory, required_env, optional_env,
  credentials)`). The provider declares the variables it reads, and nothing
  else names them: the agents' start check (`config.model_env_vars()`), the
  workflows (the new `.github/actions/model-settings`, as `tracker-settings`),
  the job runner's `llm` role, redaction, the Setup check, the support
  bundle and the smoke test. Whether an error is an outage (the fallback
  model answers) is the provider's rule. No workflow or YAML default names a
  model: unset `LLM_MODEL` means `model_provider.default_model`.
- The remaining tool names outside the adapters are gone: the agents'
  identity check is the repository host's (`identity_status` in its
  dependency-free module), the settings the pipeline files read are parsed
  in `core/ci_env.py`, run events from the host are the framework's words
  (`core.ci_env.neutral_event`: `manual`, not `workflow_dispatch`), messages
  name the tracker's marker label (`tracker.marker_label`), and the support
  bundle lists the adapters' declared settings and requirements.txt's
  packages. `config.extract_story_key` is the neutral name of
  `extract_jira_key` (still there).

### Upgrade notes

- A client repository re-syncs (`client_sync`, or `sync` in the image): every
  synced workflow now runs `qa job`, and the new `model-settings` action is
  synced with them. No setting changes: the default provider reads
  `OPENAI_API_KEY` and `OPENAI_API_BASE` as before, from either tab; the
  `model_provider` section is optional (default `openai_compatible`). The
  Setup check also lists `LLM_MODEL` (optional) and the provider's settings.
  `QA_IMAGE` projects take the new image.
- The Reports' results store lists a run started by hand as `manual` from
  now on; runs recorded before keep `workflow_dispatch` (shown only).
- One default model: with `LLM_MODEL` unset, every run - local ones too -
  uses `model_provider.default_model` (`claude-opus-4-6`, what the CI jobs
  already defaulted to). A local run used to fall back to `claude-opus-4-8`;
  set `LLM_MODEL` or `default_model` to keep another.

## [1.0.0-rc.4] - 2026-12-12

The framework delivered as its container image alone: a project runs every
agent's job in the image (image mode), starts from it (`sync --new`) and
takes it as a file from the release, with nothing of the framework's
repository; the image renders Agent 4's Allure report and holds the tools
the pipeline calls. Agent 3's answer room is a setting, and the safety check
of generated code closes the ways round it Agent 3 found.

### Added

- Image mode: a project runs the framework from its container image with
  nothing of the framework's repository. The repository variable `QA_IMAGE`
  makes every job of the synced pipeline run in the image (the job's
  `container`; empty, a job runs on the runner as before);
  `.github/actions/qa-framework` then takes the image's framework, checks
  nothing out and refuses an image of another version than
  `.framework-version` names, and the setup-python, dependency and browser
  steps are skipped (the image has them). `QA_FRAMEWORK_REPO` is then not
  needed - the Setup check says so.
- `sync --new` starts a project from the image alone: the client template,
  the runtime files, the pipeline and `.framework-version`, in an empty
  folder (`docker run --rm -v "<folder>:/project" <image> sync --new`).
- Each release carries the image as one file,
  `qa-agents-framework-<version>-image.tar.gz` with its `.sha256`
  (`docker load -i`), for a project to push to its own registry; the CI
  templates name the project's registry, not this repository's.

### Upgrade notes

- A client repository re-syncs (`client_sync`): every synced workflow job has
  the `container` and `defaults` lines of image mode. Without `QA_IMAGE` the
  jobs run as before.
- The image is built for linux/amd64 (CI runners); an arm64 machine (an
  Apple Silicon Mac) runs it with `docker run --platform linux/amd64`.
- Agent 3's `review.max_output_tokens`: nothing to change - without the key
  the default applies. A model whose output limit is below 16,384 tokens
  sets it lower.
- Generated code that names a variable after a refused builtin (`input`,
  `open`) or formats a computed template is now refused at Agent 2's gate and
  Agent 4's safety step; Agent 2's repair loop is told and renames it. None of
  this repository's page objects or step definitions is affected.

### Fixed

- A line comment a review fix did not take (its author had no write access)
  stays not taken: its id is recorded with the handled ones, so a later
  `/fix` does not take it once the author is given write access - the
  summary had already said someone with write access must repeat it. A
  `/fix` with nothing to act on but such comments now says so too.
  A run stopped by the model budget records them too.
- The container image renders Agent 4's Allure report: it holds a Java
  runtime and the pinned Allure command line (installed at build time, checked
  against its SHA-256, found through `QA_ALLURE_HOME`), so
  `qa agent4-step allure` needs no download and no Java of the project's CI -
  the slim base image had no Java, so the step failed there.
- The container image holds the GitHub CLI (pinned, checked against its
  SHA-256) that the synced Reports, Inventory Health and Agent 0 jobs call:
  in image mode they would have found none.
- Agent 3's room for its answer is a setting, `review.max_output_tokens`
  (default 16,384; this repository 32,768), named by the truncation message.
  It was a fixed 8,192: on a part of about 100,000 prompt tokens a reasoning
  model spent all of it reasoning and nothing was reviewed.
- Generated code's safety check (S1) closes two ways round it that Agent 3
  found: a refused builtin taken as a value or hidden behind a name of the
  code's own (`g = getattr`, `run = eval`, `def open(...)`), and a format
  string that reads attributes at run time (`'{0.__init__.__globals__}'.format(x)`,
  a field nested in a format spec, `.format` on a computed template whether
  called or taken as a value, any `Formatter`, logging configured by the
  code with `{`-style formats). A class's own
  `open()` method and literal templates such as `'{0} of {total}'` stay
  allowed.

## [1.0.0-rc.3] - 2026-12-11

Tool neutrality, the client pipeline and the container image for any project:
a project in its own repository runs the framework's whole pipeline, brings
its own tracker or repository-host adapter by config, and the image carries
every browser and names no application.

### Added
- The container image installs every browser `test_run.browsers` accepts
  (chromium, firefox, webkit; `--build-arg BROWSERS=chromium` for a narrower
  one): a project consuming the image with firefox or webkit in its test run
  found only chromium. *Container image* checks on every run that every
  command the image offers imports with its own dependencies, that a project's
  own tracker and repository-host adapters load in the image, and, by hand
  (`consumer: <owner>/<name>`), runs a project from a repository of its own
  on the image: its readiness checks and Agent 4's steps as commands.
- A project adds a tracker or a repository host of its own without editing
  the framework: `tracker.adapter_module` / `repo_host.adapter_module` in its
  config.yaml name its adapter module (a path from the project root, or a
  dotted name), which the framework imports before it looks the tool up
  (`integrations/project_adapters.py`). Before, `register_adapter` had to be
  called from framework code, which a project consuming a release or the
  container image never edits. A module that does not load is named in the
  error.
- Tool neutrality is a golden rule, and the build enforces it for tracker
  text: the framework writes every comment, description, Impact Review table
  and JSON data block in Markdown, and the adapter renders it
  (`integrations.tracker.tracker_text`). A tracker that takes Markdown needs no
  renderer. Readers accept Markdown and the Jira forms, so stored data still
  reads back. The JSON reader skips other blocks that parse (a defect's quoted
  failure that is itself JSON).
- Tool neutrality for the CI system and the repository host: `core/ci_env.py`
  reads the run (id, link, commit, pull request, branch) and writes outputs,
  environment, the job summary, annotations and log groups for GitHub Actions,
  GitLab CI, Azure Pipelines and Jenkins; nothing else reads a CI system's
  variables or writes its log commands. Adapters declare the variables they
  need (`required_env`, checked by every agent), how to link a pull request
  (`pr_url`) and a dependency-free module (`integrations/github_rest.py`) for
  the steps that run before the dependencies are installed. Untrusted text is
  printed so no line can act as a CI command on either GitHub or Azure.
- Agent 4's run summary is a command (`python -m scripts.run_summary`, 280
  lines that lived inside `agent4_runner.yml`), and the pipelines read a pull
  request's changed files and labels with `python -m scripts.pr_files`
  instead of the host's API. REUSE_FOR_NEW_PROJECT maps every workflow for
  another CI: its trigger, its commands, and what is GitHub's own.
- The scenario marker's label is a setting (`tracker.marker_label`, default
  `JIRA`); markers with either label are read, so a suite keeps its markers
  when it changes (KNOWN_LIMITATIONS L67 removed).
- The pipeline's own names - Agent 3's and Agent 4's workflow files, the
  health check's, Agent 4's report artifact and file - are settings
  (`pipelines` in config.yaml) instead of five copies in code.
- The MIT licence (`LICENSE`, the image's `org.opencontainers.image.licenses`).
- A project in its own repository runs the framework's whole pipeline - Agents
  0 to 5, the hand-off, *story Done on merge*, the sweeper, the health checks,
  the inventory checks and the reports - as the framework's own workflow files:
  `scripts/client_sync.py` copies them (the `pipelines.client_files` setting)
  with the runtime files, and `--check` fails an edited copy. Each job finds
  the framework's code with `.github/actions/qa-framework`: this repository, or
  the release `.framework-version` names (`framework_ref` tries a commit before
  a release). The setup check reads `QA_FRAMEWORK_REPO` and
  `QA_FRAMEWORK_TOKEN` in a client repository only.

### Changed
- The dependency audit decides each finding by SECURITY.md's "Accepted
  vulnerabilities" table (`scripts/audit_dependencies.py`), not by ids listed
  in the workflow. A row accepted until "a fixed release" ends by itself: the
  check fails as soon as the package publishes the fix. Four orjson 3.13.0
  advisories with no fixed release (PYSEC-2026-4403 to 4406) are accepted that
  way: orjson is reached only through LangSmith tracing, which the framework
  never turns on.
- This repository's own project runs its browser tests on 2 parallel
  workers, each signed in as its own account (`test_run.test_data:
  per_worker`, `APP_USER_<ROLE>_W1` / `_W2`); pull requests' runs still
  take turns. Configuration only (E360).
- Agent 4's pipeline steps are commands any CI runs (`python -m scripts.qa
  agent4-step <step>`, `scripts/agent4_steps.py`): reading test_run, whether a
  push or a pull request needs the browser tests, the safety check, the
  selection, the turn on the live application (the host's `pipeline_runs`,
  the `pipelines` setting's file instead of a fixed name), the run, the retry
  and the Allure report were ~180 lines of shell in `agent4_runner.yml`; the
  workflow now runs one command per step, and `templates/ci/gitlab-ci.yml`
  shows Agent 4's merge-request run with the same commands. `core.ci_env`
  knows the commit before a push (`before_sha`).
- The workflows name no tracker: each job hands the agents the variables the
  configured tracker adapter declares (`required_env`, and the new
  `optional_env` - Jira's `JIRA_BOARD_ID`), from the secrets else the
  variables (`.github/actions/tracker-settings`, `scripts/tracker_settings.py`;
  a step that runs a pull request's test code comes before it). Another
  tracker needs only its adapter; the setup check asks the adapter which
  settings to report. The tracker's type is read from config.yaml as text
  when no YAML parser is installed yet.
- The application's login secrets reach the browser runs, the inventory checks
  and Agent 2's exploration by their names (`APP_USER_<ROLE>...`,
  `APP_PASSWORD...`; `.github/actions/app-secrets`, `scripts/app_secrets.py`):
  no workflow lists a login role any more, so a per-worker, per-environment or
  new role's account needs only its secret (KNOWN_LIMITATIONS L69 removed). The
  setup check reports which ones are set.

- No message, help text, prompt or schema description names Jira or GitHub
  outside the adapters (the model repeated it on any tracker): "the tracker",
  "the story", "the CI's secrets". Agent 5's schema is `StoryCommentDraft`
  (`JiraCommentDraft` still imports); its override is `STORY_KEY`
  (`JIRA_STORY_KEY` still read). The Impact Review reads a key at the end of
  any link, not only Jira's; the setup check's identity step is GitHub's only
  on GitHub; the smoke test asks the tracker adapter for its variables.
- The container image installs only the runtime packages of
  `requirements.lock` (`scripts/runtime_lock.py`, with every hash); the
  `@dev-only` lint tools - and the GPL ShellCheck binary - are no longer in it,
  and the image check fails if one is.
- The Reports workflow asks quietly whether GitHub Pages is on and publishes
  only then; only GitHub's "Not Found" means off (#644).
- Version examples in the docs are neutral, not a real release (#643).
- The docs: README's project tree, prerequisites (Python 3.13, the agents'
  GitHub App) and turn-taking (only tests that share accounts take turns);
  KNOWN_LIMITATIONS L64 states what a separate repository does and does not
  get; two duplicated limitation numbers became L71 and L72.

### Removed
- `templates/client/.github/workflows/qa-tests.yml` and `qa-agents.yml`: the
  browser tests and Agents 1-3 only. A client repository syncs the full
  pipeline instead (UPGRADING.md: run `python -m scripts.client_sync --root .`
  and delete the two files).
- A client repository's qa-tests runs as `test_run` says: the browsers it
  lists, its workers, and `QA_ENV` from the repository variable.
- config.yaml names the two Component-match thresholds
  (`components.typo_similarity`, `components.new_name_below`) with their
  defaults.

### Fixed
- The container image names no application of this repository: the agent
  workflows' inputs gave this repository's tracker keys as examples, code
  comments named its application's pages and products, and the image carried
  the manual (README, docs/), which describes this repository's example
  projects. The image keeps only docs/UPGRADING.md of the documentation, and
  both the unit suite and *Container image* fail on any file in it naming an
  application name, host, tracker key prefix or login role of this
  repository's own projects (read from those projects:
  `scripts.release.app_identifiers`).
- An exploration that could not read a known page says so as a sentence on
  the story: "`products`: it loaded but did not render ..." instead of
  "`products` it loaded but did not render ...".
- The page exploration (PW1) says "it loaded but did not render" for a page
  the check could not read because none of its elements appeared, instead of
  "it sent the browser to another page" - a redirect is reported only when
  the page was neither unreachable nor unrendered.
- Every log record the agents and scripts write is redacted before it is
  written: message, arguments and traceback (`core.redaction.redact_log_records`,
  installed on importing `core`). A run's log is as public as the repository,
  and an error quoting a key, a token or an e-mail address was logged as it
  was while the same error was redacted on the pull request.
- The browser tools that need one sign-in (the nightly inventory check, the
  inventory draft, the page exploration, the locator check) sign in again
  when a role has per-worker accounts. With APP_USER_<ROLE>, _W1 and _W2 set
  (`test_run.test_data: per_worker`) they counted three roles, took none and
  ran signed out, and the signed-in menu read as drift. A worker's account and
  an environment profile's account are the same role
  (`core.test_run.login_roles`); the shared account is used, else the first
  worker's. Several real roles still need INVENTORY_USER.
- A context update retried by a later Agent 0 scan (`context-update-retry`)
  no longer opens a new attempt on the story's cost ledger. It recorded
  "change story analysed again" after Agent 1 had drafted, which moved the
  draft's cost into a finished attempt and restarted the story's budget
  although nothing was analysed again; the retry's calls now join the
  attempt in progress.
- The onboarding check and the Setup check now check that every fixture the
  project's own step definitions request exists (`fixtures`) - the check
  Agent 2's gate already ran on generated code. A client project made with
  the reference step definition but not a page object it uses failed every
  browser test that reached it with `fixture '...' not found`; it is now a
  FAIL naming the file, the step and the fixture, before any run.
- Agent 2 no longer fails a story whose code is ready because the model's
  branch name holds no story key (a placeholder such as
  `auto/<PRJ>-STORY-<feature>`): the branch is rebuilt as
  `auto/<story>-<feature>` from the feature file the plan writes, the same way
  a branch named after a test case was already corrected
  (`agents.agent2.scan.branch_for_story`). Before, the strict check raised
  after every file had been generated, so the whole generation was lost.
- A re-run CI run's report is read from its latest attempt: a re-run uploads
  its report under the same name, and the first one listed - the first
  attempt's - was read, so defects were raised (or not) from the attempt
  that did not fail.
- Exploring a page template by its name (PW1) reads the record the refusal
  names, not the first one listed; and a page whose path holds a space is
  read - the browser's percent-encoded path was taken for a redirect, so such
  a page was never read.
- A failed test's Playwright trace no longer carries the application's login:
  every login and credential value is replaced with `[redacted]` in each form
  the trace writes it (typed, JSON-escaped, URL-encoded) before the trace is
  kept as a run artifact, and a trace that cannot be cleaned is not kept. It
  recorded the password a login form was given - downloadable by anyone
  signed in once a repository is public.
- A page template found by exploring (PW1) is read at two of its records and
  only what both have is proposed; a heading naming the record read (a key
  that would match that record only) is listed apart.
- Agent 2's scan reads candidates past its `max_stories_per_run` places, so a
  blocked or waiting story hands its place to one behind it (F27). It read
  exactly as many as it could run, so two blocked stories at the front took
  both places on every scan and the stories behind them were never reached.
- The traceability matrix shows a change story that only revised other
  stories' test cases (found by its Impacts links); it read only stories that
  own a test case on main, so such a story's criteria were missing.
- Exploring a page a refused story needs (PW1): a link that is one of several
  under one parent path (`/brand/a`, `/brand/b`, ...) is proposed as the page
  template `/brand/{brand_id}` read at that link (`url_sample`), not as a page
  named after one record; a component taken from a link's words leaves out a
  count badge (`(6)`) and the capitals CSS shows (links are read by their text
  content); a heading with markup inside it (a word an ad script wrapped in a
  link) is named by the h1/h2 holding its text; a heading another page's key
  already names (a side panel) is not proposed again; a reason placing the gap
  "on pages/<page>" is read as that page.
- `test_run.test_data: per_worker` runs take turns with other runs again, as
  `shared` ones do; their tests still run in parallel inside the run. Worker
  *n* signs in as `APP_USER_<ROLE>_W<n>` in every run, so two pull requests
  (or a pull request and the nightly run) at once used each account twice.
  Only `test_owned` runs skip the wait.
- The release archive and the container image carry the client pipeline (the
  agent workflows and their actions, `pipelines.client_files`); they left out
  `.github` entirely, so a project synced from them got no pipeline and
  nothing said so. `client_sync` now refuses a framework that lacks a file it
  should copy; the release check and the image check sync a project's
  pipeline. Only the framework's own release, image, security and
  prompt-replay workflows (and the repository's own `.env.example`) stay out.
- Every flow a pipeline runs is a `python -m scripts.qa` command, so the
  image's entry point reaches all of them on another CI system.
- No shipped file names this repository's login role: credentials named
  `APP_USER_<ROLE>` / `APP_PASSWORD...` and any `*_EMAIL` are redacted by
  pattern, and the inventory report's login advice names the role's secrets.
- Agent 4's browser runs take turns again: the workflow's token could not list
  its runs (no `actions: read`; HTTP 403 in a private repository), so every
  pull request's wait gave up at once and ran alongside the others. The
  Allure download is checked against its pinned SHA-256.
- Prompt regression reported a model provider's refusal (a used-up key,
  HTTP 402) as "the prompts changed what the agents do": such a replay is now
  "not replayed" (⚠️), the step says so, and the check still fails - nothing
  was verified. A `BudgetExceeded` no longer escapes the replay.
- Redaction removes any variable named like a credential (`*_TOKEN`, `*_PAT`,
  `*_SECRET`, `*_PASSWORD`, `*_API_KEY`, `*_PRIVATE_KEY`), so another tool's
  token is removed with no change.
- A defect names the browser its test ran in (the `[chromium|firefox|webkit]`
  of the test id), not the `BROWSER` variable, which a browser matrix never
  sets.

### Upgrade notes
- Agent 5's manual override is `STORY_KEY`; `JIRA_STORY_KEY` is still read.
- New optional settings: `tracker.marker_label`, `pipelines` (defaults are
  this repository's names; set them only for another tracker or CI).
- Nothing to change. On Jira, what the agents store is unchanged, except that
  Markdown in a model's reason (bold, code) inside the impact tables is now
  rendered instead of shown literally.
- A client project in its own repository: delete
  `.github/workflows/qa-tests.yml` and `qa-agents.yml`, run
  `python -m scripts.client_sync --root .` (it now copies the pipeline too),
  set the repository variable `QA_FRAMEWORK_REPO` (and `QA_FRAMEWORK_TOKEN` for
  a private framework repository), the agents' settings and the
  `APP_USER_<ROLE>` / `APP_PASSWORD` secrets, then run the *Setup check*
  workflow - it lists what is missing.
- This repository: a new login role, per-worker or per-environment account is
  only a secret of that name now; nothing to add to a workflow.
- New optional settings `tracker.adapter_module` and `repo_host.adapter_module`;
  nothing to change while the project uses the built-in Jira and GitHub adapters.

## [1.0.0-rc.2] - 2026-12-09

The P1 and P2 work: how a run is told apart, where it runs, what it costs, and
how a project is set up and supported.

### Added
- The issue-key shape comes from the tracker (`tracker.key_pattern`); a
  hand-picked `--story` that is not a key is refused; workflow inputs reach
  scripts as variables, never spliced into them (P1-8, P0-7).
- Each model call is priced at the model that answered it (`pricing.models`);
  docs/TESTED_MODELS.md records which models the prompt replays hold on (P1-14).
- One command for every agent and tool (`python -m scripts.qa <command>`), the
  framework as a container image (Dockerfile, `ghcr.io/<owner>/qa-agents-framework`),
  the client workflow that runs it, and examples for other CI systems
  (templates/ci/) (P1-9).
- Parallel runs for tests that own their data (`test_run.test_data`,
  `test_run.workers`), a browser matrix (`test_run.browsers`) and environment
  profiles selected by `QA_ENV` (`environments`) (P1-11, P1-12); TodoMVC runs in
  Chromium, Firefox and WebKit on two workers.
- The setup check: `python -m scripts.setup` and Actions -> Setup check (P2-16).
- The admin page on the reports site: spend, held stories, alerts, stories in
  flight (P2-17).
- The version in every run (agent logs and job summaries, the Allure
  environment, each usage-ledger record), a Problem report issue form and a
  redacted support bundle (`python -m scripts.support_bundle`) (P2-19).
- docs/QUICK_START.md, docs/ADMIN_GUIDE.md, docs/USER_GUIDE.md (P1-13).

### Changed
- Agent 2 is split into agents/agent2/ (features, feedback, context, scan);
  agents.agent2_coder keeps every name it had (P1-10).
- Agent 4's browser job runs on ubuntu-24.04, the image the locked Playwright
  supports for every browser (KNOWN_LIMITATIONS L70).

### Fixed
- A model's structured answer is found among the objects its reply quotes, and
  a choice that differs only by case is accepted (core/llm_client.py).
- A cut-off private key takes only itself out of a prompt or a message
  (core/redaction.py).
- Reports records the runs and keeps the pages on the store when GitHub Pages
  is off; only publishing waits for it.

### Upgrade notes
- A project in its own repository: check out the tag at `.qa-framework/`, run
  `python -m scripts.client_sync --root .` and commit the synced runtime files
  (tests/conftest.py, tests/step_defs/conftest.py) with `.framework-version`.
- Every new setting has a default that keeps today's behaviour: no
  `test_run` is shared data, one worker, Chromium; no `environments` and no
  `QA_ENV` is `app_under_test.base_url`; no `pricing.models` is the run's
  price pair; no `tracker.key_pattern` is `PROJ-123`.
- Run `python -m scripts.setup` (or Actions -> Setup check) after upgrading.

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
  one page), onboarded and run end to end (three stories of its own).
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
