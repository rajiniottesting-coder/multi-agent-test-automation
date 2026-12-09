# User guide

For the people who write stories, review test cases and merge the tests: what
to do in Jira and GitHub, and what the agents do in between. Admins:
[ADMIN_GUIDE.md](./ADMIN_GUIDE.md).

## A new story, start to finish

| Step | You | The pipeline |
|---|---|---|
| 1 | Write the story with an **Acceptance criteria** list; add `ai-ready` | |
| 2 | | Agent 1 drafts the fewest test cases that cover it (Test Case issues linked to the story) and labels it `ai-processed` - the card moves to In Progress |
| 3 | Read every test case: edit it, or add `ai-skip` to the story to stop; when they are right, add `human-approved` | |
| 4 | | Agent 2 writes the feature, page objects and step definitions, opens a pull request and labels the story `ai-coded` - the card moves to In Review |
| 5 | | Agent 3 reviews the pull request; Agent 4 runs the tests; Agent 5 posts the results on the story |
| 6 | Read the review and the results; merge when they are right | The merge moves the story to Done |

Only a person approves (step 3) and only a merge marks a story Done (step 6).
If approvers are configured, `human-approved` from anyone else is removed with
a comment naming who may approve.
[End-to-end flow](./GUIDE.md#end-to-end-flow).

## Labels you add

| Label | When | Effect |
|---|---|---|
| `ai-ready` | A new story is ready | Agent 1 drafts its test cases (removed when done) |
| `human-approved` | You reviewed the test cases | Agent 2 codes them |
| `ai-update` | Test cases of a coded story changed, were added or deleted | Agent 2 updates only what changed (removed when done) |
| `ai-regenerate` | The code should be written again | Agent 2 rewrites it on a new branch (removed when done) |
| `impact-check` | A story changes behaviour that existing tests cover | Agent 0 finds the tests it affects and opens an Impact Review for you to decide |
| `awaiting-deployment` | The change is not live yet | Its failing tests are expected, not defects |
| `ai-skip` | Never process this story | Every agent ignores it |

Every label: [Label semantics table](./GUIDE.md#label-semantics-table).

## What the agents tell you

- Every agent explains itself in a comment on the story: a refused story says
  what to add (acceptance criteria, an approver), a held story says why and
  how to release it.
- The cost of a story's model calls is kept in one cost comment on it.
- A failure on `main` raises a defect linked to its test case and story; it
  is flagged when the test passes again.

## Fixing a test

- Agent 2's code on the current pull request: edit the branch yourself, or ask
  Agent 2 to make the fix. [Route 2b](./GUIDE.md#route-2b--asking-agent-2-to-make-the-fix).
- Which route fits: [Making a change](./GUIDE.md#making-a-change-which-route-to-take).
- Reading a red run: [Reading a test failure](./GUIDE.md#reading-a-test-failure).

## Reports

The reports site (or, without GitHub Pages, the store branch's `latest/` folder): the latest run, history, the Allure report, traceability
(story -> acceptance criterion -> test case -> scenario -> result -> defect),
a PDF summary and an admin page.
[Reports](./GUIDE.md#reports-history-dashboard-traceability-pdf-rp1-rp4-rp6-rp8).
