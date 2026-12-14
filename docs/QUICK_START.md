# Quick start

From nothing to the first story tested. Each step links to the full reference
in [GUIDE.md](./GUIDE.md); [ADMIN_GUIDE.md](./ADMIN_GUIDE.md) is for running
the pipeline day to day, [USER_GUIDE.md](./USER_GUIDE.md) for the people who
write and approve stories.

## What you need

- A Jira project (the tracker) and an account with an API token.
- A GitHub repository with Actions, and the agents' GitHub App
  ([Agent identity](./GUIDE.md#agent-identity-the-agents-github-app-f-30);
  a personal token, `GH_PAT`, only until the App is set up).
- An OpenAI-compatible model endpoint and key (`OPENAI_API_BASE`,
  `OPENAI_API_KEY` - the default `model_provider`; another provider declares
  its own); prices per model in `pricing` ([TESTED_MODELS.md](./TESTED_MODELS.md)).
- Python 3.13 and a browser the tests can reach the application from.

## 1. Choose where the project lives

| Your situation | Start from |
|---|---|
| Trying the framework | This repository: its own project (Automation Exercise) at the root, TodoMVC in `examples/todomvc/` |
| A new application in this repository | A folder with its own `config/config.yaml` ([Where the new application's project lives](./REUSE_FOR_NEW_PROJECT.md#where-the-new-applications-project-lives)) |
| A new application in its own repository | [templates/client/](../templates/client/README.md): the project files, and the framework's own pipeline copied into it (`scripts/client_sync.py`) - Agents 0 to 5 on a pinned release |

## 2. Install and configure

```bash
pip install --require-hashes -r requirements.lock
python -m playwright install chromium
cp .env.example .env            # fill in the tracker, model and login values
```

Edit `config/config.yaml` - the application, its base URL, the tracker
project - as [REUSE_FOR_NEW_PROJECT.md](./REUSE_FOR_NEW_PROJECT.md#what-you-must-change-project-specific-touch-points)
lists (the six changes, ranked). Every agent checks the file against the
schema when it starts; a misspelt or mistyped key stops it with the fix.

## 3. Set the repository up

Add the secrets and variables ([CI secrets](./GUIDE.md#ci-secrets) -
credentials on the Secrets tab, identifiers on the Variables tab), then check
everything in one go:

```bash
python -m scripts.setup            # project, settings, identity, labels, tracker, inventory
python -m scripts.setup --apply    # also creates the repository labels people add
```

On GitHub: **Actions -> Setup check** does the same where the settings are.
Every FAIL names what to do.

## 4. Give the agents the application

1. Draft the page inventory from the live application - **Actions ->
   Inventory draft**, or `python -m scripts.setup --crawl` - then curate it
   ([INVENTORY.md](./INVENTORY.md)).
2. Write the notes the agents read: `prompts/app_context/core.md`.
3. Write one reference test by hand (a feature, its step definitions, a page
   object) and name it in `app_under_test.reference_files`.

`python -m scripts.onboarding_check` says what is still missing.

## 5. The first story

1. In Jira, write a story with an **Acceptance criteria** list and add the
   label `ai-ready`.
2. Agent 1 drafts linked Test Case issues (on its weekday schedule, or
   **Actions -> Agent 1 - Test Designer** by hand) and labels the story
   `ai-processed`.
3. Read the test cases; when they are right, add `human-approved`.
4. Agent 2 writes the code and opens a pull request; Agent 3 reviews it,
   Agent 4 runs the tests, Agent 5 posts the results on the story.
5. Read the review and the results, then merge: the merge moves the story
   to Done.

The whole flow: [End-to-end flow](./GUIDE.md#end-to-end-flow). One story by
hand, without CI: [Local dev](./GUIDE.md#local-dev-one-story-at-a-time)
(every agent takes `--dry-run`).

## Something went wrong

[Troubleshooting](./GUIDE.md#troubleshooting), then a **Problem report**
issue with `python -m scripts.qa version` and a support bundle
(`python -m scripts.support_bundle --run <id>`).
