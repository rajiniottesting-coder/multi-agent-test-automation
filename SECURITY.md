# Security

How to report a vulnerability, what the framework defends against, and how
its dependencies are kept safe. What leaves the pipeline is in
[docs/DATA_HANDLING.md](docs/DATA_HANDLING.md).

## Reporting a vulnerability

Report it privately: open a **draft security advisory** on this repository
(*Security -> Advisories -> New draft security advisory*), or write to the
repository owner. Do not open a public issue or pull request for it. Include
what is affected, how to reproduce it and what an attacker gains. You get an
answer within five working days.

**Supported versions:** the latest release and `main`. Fixes are not
back-ported to older releases.

## Trust boundaries

People with write access to the tracker project or the repository are trusted
to the extent of their role; everything a model writes is **untrusted until a
person merges it**. No agent merges, approves or closes its own work.

| Input | Who controls it | Reaches | Controls | What remains |
|---|---|---|---|---|
| Story text, acceptance criteria, bug reports | Anyone who can edit the tracker project | Agent 0 and Agent 1 prompts, then test cases | Test cases need `human-approved` from a listed approver (R5); Agent 2's code passes the code-safety gate (S1) | A crafted story can make Agent 1 draft misleading test cases - the approver reads them |
| Test case text | Tracker editors | Agent 2's prompt, then code | S1: generated code may only call the page objects - no process, network, file, environment or dynamic-code access, Python only under `pages/` and `tests/step_defs/`; Agent 4 checks it again before the browser run | A test can still type text into the application (L56) |
| Review comments, `/fix` | Repository owners, members and collaborators only (`author_association` in `agent2_review_fix.yml`) | Agent 2's review fix | Same gate as a new story; pushes only if every check passes | - |
| Pull request diffs | Anyone who opens a PR | Agent 3's prompt | Agent 3 can only comment; no `pull_request_target` trigger, so a fork's PR runs without the repository's secrets | A crafted diff can mislead the review comment - a person still reviews and merges |
| Live application pages | The application under test | Exploration (PW1) and selector healing (PW2) prompts; the inventory | The model picks among the links or elements read (or none); the result is a pull request a person merges; destructive paths are never opened | - |
| Model answers | The model provider | Code, test cases, comments | Pydantic schemas, the 37-check validator gate, S1, Agent 3's review, a person's merge | A plausible but wrong test reaches a reviewer |
| Errors quoted back to people | Any service | Tracker comments, PR notes, health alerts | `core.redaction.redact` on every posted text | - |
| Credentials in any of the above | - | Prompts | `core.redaction.secrets_removed` on every message before each model call | - |
| App notes and other prompt text a pull request changes (`prompts/app_context/`, the notes-addition and context-update PRs, `prompts/*.md`) | Whoever merges the PR; the notes PRs are written by a model from a merged story | Every later story's prompts - a lasting path, unlike a story's own text | Only by a merged pull request: Agent 3 reviews it, CODEOWNERS asks the maintainer, nothing is written to main without a person | A reviewer must read a notes PR as a prompt change: an instruction slipped into the notes steers every later draft until it is removed |
| Workflow inputs (`project`, `client_payload.project`, `story_key`, `pr_number`) | People who can start a workflow; a tracker rule's token | Paths, the tracker scope, the story picked | `scripts/qa_project.py` accepts only a folder holding `config/config.yaml` (no `..`, a safe name); story keys must match the tracker's key shape (`tracker.key_pattern`); `pr_number` is typed | - |
| Links in what the agents post | The model writes the comment text | Tracker comments, PR bodies | Redaction; comments come from the agents' own identity, so readers know a model wrote them | A model can write a link to any `https` host into a comment - read agent comments as untrusted text |

### Prompt injection: the threat review (P0-7)

The question is what a person who can write any text a model reads - a story, a
test case, a review comment, a page of the application, a merged note - can
make the pipeline DO. The table above answers it row by row; in short:

- **Run code they choose:** no. Generated code is held to the page objects
  (S1) in Agent 2's gate and again before Agent 4 runs it; the browser opens
  only the application's hosts; uploads only project files.
- **Get a change into main:** no. Every model output reaches main only as a
  pull request a person merges; no agent approves, merges or closes its own
  work, and test cases need a listed approver (R5).
- **Read a secret:** no. Credentials are removed from every message before a
  model call and from every text posted for people; a fork's pull request
  runs without the repository's secrets.
- **Spend:** bounded by the story and day budgets (F-24).
- **Mislead a person:** yes, and that is what is left - a misleading test
  case, review comment, note or link. The human gates exist for exactly this,
  and the notes PRs are the one path that lasts, so they are reviewed as
  prompt changes.

## Controls in the code

- **Generated code** stays inside the page objects (S1, `validators/code_safety.py`),
  checked in Agent 2's gate and again by Agent 4 before any browser run.
  `BasePage.navigate()` opens only the application's hosts; `upload_file()`
  only project files.
- **Identity:** the agents write with a GitHub App installation token created
  per job, valid one hour and revoked at the end (F-30); people review the
  agents' pull requests like a colleague's.
- **Approval:** only accounts or groups in `approvers` / `approver_groups` can
  release a story to Agent 2 (R5).
- **Spend:** budgets per story and per day are checked before every model call
  (F-24); a held story waits for a person.
- **Redaction:** both directions - what is posted for people, and what is sent
  to the model.
- **Workflows:** every action is pinned to a commit SHA (its tag in a
  comment); workflows declare the permissions they need. The *Release*
  workflow (`release.yml`) alone writes repository contents - the GitHub
  release - and only for a `v*` tag on a commit of `main` whose version matches
  the code; it publishes an archive that holds no secret and none of this
  repository's own project (`.gitattributes` export-ignore, checked by
  `scripts/release.py --smoke`).
- **Code owners:** `.github/CODEOWNERS` requests the maintainer's review on
  every change; turn on *Require review from Code Owners* in the branch
  protection of `main`.

## Dependencies

- `requirements.txt` is the one file people edit. `requirements.lock` is
  compiled from it with a hash for every package, and every workflow installs
  the lock with `pip install --require-hashes`. To change a dependency:

      pip install pip-tools
      pip-compile --generate-hashes --allow-unsafe --strip-extras \
          --no-emit-index-url --output-file requirements.lock requirements.txt
      pip install --require-hashes -r requirements.lock
      python -m scripts.third_party_notices

  and commit the three files. The unit suite fails when the lock misses a
  requirement, pins another version than an exact pin, or lacks a hash, and
  when THIRD_PARTY_NOTICES.md misses a locked package.
- **Security workflow** (`.github/workflows/security.yml`): `pip-audit` on the
  lock and `detect-secrets` on every tracked file (`scripts/check_secrets.py`:
  compared with the audited baseline by file and secret hash, so a moved line
  is not a new finding), on every pull request, on `main`, weekly and by hand.
  A new finding turns it red; a vulnerability is accepted only in the table
  below, never in the workflow (`scripts/audit_dependencies.py`).
- **Dependabot** proposes minor and patch updates for the pinned actions weekly; a new major version (which can change an action's inputs) is moved to by a person on purpose.
  GitHub runs a Dependabot pull request's workflows with the **Dependabot**
  secrets, not the Actions secrets: add the same names under *Settings ->
  Secrets and variables -> Dependabot* (`JIRA_EMAIL`, `JIRA_API_TOKEN`,
  `OPENAI_API_KEY`, `APP_USER_<ROLE>`, `APP_PASSWORD`, `GH_APP_PRIVATE_KEY`),
  or its Agent 3 and Agent 4 checks fail for want of them (the Security check
  needs none).

### Accepted vulnerabilities

The Security workflow decides every finding by this table
(`scripts/audit_dependencies.py`): a finding no row names (by its id or an
alias) fails the check. A row accepted until **a fixed release** ends by itself:
the check fails as soon as the package publishes a fixed version, so the
upgrade cannot be forgotten. A row accepted until anything else holds until a
person removes it. A row that names no current finding is reported as stale.

| Id | Package | Why accepted | Accepted until |
|---|---|---|---|
| GHSA-6w46-j5rx-g56g (CVE-2025-71176) | pytest 8.3.3 (fixed in 9.0.3) | A local user on the same machine can pre-create `/tmp/pytest-of-<user>`. The pipeline runs on single-use GitHub-hosted runners; `pytest-playwright` 0.5.2 requires pytest below 9, and moving to it upgrades the whole browser stack. On a shared machine, run pytest with `--basetemp` pointing to a private directory | `pytest-playwright` is upgraded |
| PYSEC-2026-4403 (CVE-2026-111182, GHSA-8w9h-qcf8-jg86) | orjson 3.13.0 (no fixed release; every release from 3.10.6 affected) | Colliding keys in `orjson.loads()` can substitute one JSON object key for another. orjson comes only through the model client (`langchain-openai` -> `langsmith`), whose orjson calls serve LangSmith tracing, which the framework never turns on; each run is on a single-use runner. Accepted 11 Dec 2026 | A fixed release |
| PYSEC-2026-4404 (CVE-2026-111186, GHSA-gxwc-9pfr-x84p) | orjson 3.13.0 (no fixed release) | Heap buffer overflow in `orjson.dumps()` when strings are followed by numbers. Same reach as above: only LangSmith tracing, off | A fixed release |
| PYSEC-2026-4405 (CVE-2026-111189, GHSA-xx49-6mph-j9xm) | orjson 3.13.0 (no fixed release) | Use-after-free in `orjson.loads()` on a released memoryview. Same reach as above | A fixed release |
| PYSEC-2026-4406 (CVE-2026-120506, GHSA-x24x-6cph-g679) | orjson 3.13.0 (no fixed release; 3.10.6 to 3.13.0 affected) | Heap buffer overflow in `orjson.dumps()` when closing nested arrays. Same reach as above | A fixed release |
| CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9) | pillow 13.0.0 (no fixed release) | An integer division or modulo in `ImageMath` on crafted image data can crash the process (denial of service only; local vector). Pillow comes only through `matplotlib` and `reportlab`, which draw the framework's own report charts and PDFs; neither they nor the framework call `ImageMath`, and no run opens an image it did not make; each run is on a single-use runner. Accepted 1 Jan 2027 | A fixed release |

## Secrets

Credentials live only in the repository's Actions secrets and a local `.env`
(never committed: `.gitignore`). A secret found in the tracked files turns the
Security workflow red: remove it, rotate it, and only then mark a false
finding as audited in `.secrets.baseline`.

- **Login accounts:** `APP_USER_<ROLE>` / `APP_PASSWORD`, an environment's own
  (`APP_USER_<ROLE>_<SUFFIX>`, `environments` in config.yaml, chosen by
  `QA_ENV`) and, with `test_run.test_data: per_worker`, one account per worker
  (`APP_USER_<ROLE>_W<n>`). All are secrets; redaction removes their values
  from every comment, log excerpt and support bundle.
- **The setup check** (`python -m scripts.setup`, the *Setup* workflow) names
  settings, never values: in CI the workflow passes `SET_<NAME>=true|false`,
  not the secrets themselves.
- **The support bundle** (`python -m scripts.support_bundle`) lists settings by
  name only and redacts the config and the job logs it collects; read it
  before you share it - redaction removes what it can recognise.

## The container image

`ghcr.io/<owner>/qa-agents-framework:<version>` is built by the *Container*
workflow and published only for a release tag. It holds the runtime packages
of `requirements.lock`, installed with their hashes, and none of the
`@dev-only` lint tools; the image check fails if one is present. It carries
no secrets: every credential is passed at run time. The package is private
while the repository is: pulling it needs a token with `packages: read`.

## Licence

MIT (`LICENSE`); `docs/LEGAL.md` records the open questions.
