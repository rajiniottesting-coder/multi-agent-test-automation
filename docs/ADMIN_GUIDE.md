# Admin guide

For whoever runs the pipeline: keeps it set up, watches it, pays for it and
upgrades it. The full reference for each topic is linked; [QUICK_START.md](./QUICK_START.md)
covers the first setup, [USER_GUIDE.md](./USER_GUIDE.md) what story writers and
approvers do.

## Keep it set up

| Check | How |
|---|---|
| Settings, identity, labels, tracker types, inventory | `python -m scripts.setup`, or **Actions -> Setup check** (names only: no value is read) |
| Project readiness | `python -m scripts.onboarding_check` |
| Secrets and variables | [CI secrets](./GUIDE.md#ci-secrets): credentials on the Secrets tab, identifiers on the Variables tab |
| The agents' identity | [Agent identity](./GUIDE.md#agent-identity-the-agents-github-app-f-30): the GitHub App; `GH_PAT` only until it is set up |
| Who may approve a story | `agents.agent2_coder.approver_groups` / `approvers` ([Who may approve](./GUIDE.md#who-may-approve-r5)) |

## Watch it

- **The pipeline health issue** - watch it in Jira. It gets a comment when a
  problem starts and when it ends; its description is the current picture
  (open alerts, flaky tests, today's spend).
  [The pipeline health issue](./GUIDE.md#the-pipeline-health-issue-f-23).
- **The admin page** (`admin.html` on the reports site, or on the store branch's
  `latest/` when the repository has no Pages - `python -m scripts.pull_reports --to <folder>`): spend per day against
  the budget, stories held, open alerts, stories in flight by stage.
  [Reports](./GUIDE.md#reports-history-dashboard-traceability-pdf-rp1-rp4-rp6-rp8).
- **The nightly run** on `main` raises defects for failures it can trace, and
  closes the loop when they pass again.
  [The nightly run and defects](./GUIDE.md#the-nightly-run-and-defects-f-21-f-22).
- **Scheduled runs** GitHub did not start: the health check notices.
  [Scheduled runs that do not start](./GUIDE.md#scheduled-runs-that-do-not-start-x8).

## Pay for it

- `budget.per_story_usd` and `budget.per_day_usd` are checked before every
  model call. A story over its budget gets `budget-hold`: **remove the label
  to allow it one more per-story budget**. A day over its budget opens a
  health alert; scans resume the next day, or raise `per_day_usd`.
  [Spend budgets](./GUIDE.md#spend-budgets-f-24).
- Prices per model: `pricing.models`; which models were tested:
  [TESTED_MODELS.md](./TESTED_MODELS.md).

## When a story is stuck

| What you see | What to do |
|---|---|
| `budget-hold` | Remove the label to allow one more per-story budget |
| `ai-retry-hold` and a `[scan:held]` comment | The same failure 3 scans in a row: fix what the comment names, then remove the label |
| A refusal comment from Agent 1 or Agent 2 | It says what is missing (acceptance criteria, an inventory entry, an approver); fix that and add the trigger label again |
| A red check on an agent's pull request | [Reading a test failure](./GUIDE.md#reading-a-test-failure); every failure path: [When something fails](./GUIDE.md#when-something-fails-retries-the-fallback-model-and-held-stories) |

## Change and clean up

- Which route a change takes (agent-written, a person's fix, a framework
  change): [Making a change](./GUIDE.md#making-a-change-which-route-to-take).
- Throw-away issues only: label them `test-data`, close them, then **Actions
  -> Delete closed issues**. A real defect is closed, never deleted.
  [Deleting closed issues](./GUIDE.md#deleting-closed-issues-by-hand).
- Undo a validation's comments and properties on one issue: **Actions ->
  Revert issue writes** (same section).
- Tests that fail until a change is deployed: label the story
  `awaiting-deployment`. [Waiting for a deployment](./GUIDE.md#waiting-for-a-deployment-x4).

## Upgrade

Read [UPGRADING.md](./UPGRADING.md) and the CHANGELOG section of the new
version. A project in its own repository checks out the new tag, then runs
`python -m scripts.client_sync --root .` and commits the synced files with
`.framework-version`. [Packaging, versions and releases](./GUIDE.md#packaging-versions-and-releases-upgradingmd).

## Ask for help

`python -m scripts.qa version` names the code; every agent's log and job
summary start with it. Open a **Problem report** issue and attach a support
bundle: `python -m scripts.support_bundle --run <id>` - redacted, settings by
name only; read it before you share it. [Troubleshooting](./GUIDE.md#troubleshooting).
