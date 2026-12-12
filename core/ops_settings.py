"""Settings of the operational features (P3): one reader for their blocks.

`pipeline_health`, `flaky_tests`, `defects` and `budget` are top-level blocks
of config/config.yaml. Each is merged over its defaults here, so a deployment
whose config predates a block - or whose block is malformed - gets the
defaults instead of an error. Never raises.
"""
from __future__ import annotations

import copy
import logging

logger = logging.getLogger(__name__)

DEFAULTS: dict = {
    # One standing issue people watch: alerts open and close as comments on it,
    # its description is the current picture (core/pipeline_health.py).
    "pipeline_health": {
        "enabled": True,
        "issue_type": "Task",
        "summary": "Pipeline health",
        "label": "pipeline-health",
        # A scheduled workflow is reported after this many failed scheduled
        # runs in a row (scripts/pipeline_health_check.py).
        "consecutive_failures": 3,
        # Warn this many days before a credential expires, where the provider
        # says when (GitHub tokens do; Jira and model keys do not).
        "expiry_warn_days": 14,
        # How the model endpoint is checked: "completion" sends a one-token
        # request (catches a spent key budget, costs a fraction of a cent),
        # "models" only lists models (free, misses a spent budget), "off".
        "model_check": "completion",
        # Day-spend records older than this are deleted by the health check.
        "spend_keep_days": 35,
        # A scheduled workflow whose schedule asked for at least
        # `schedule_min_expected` runs in the last `schedule_window_hours`,
        # none of which the repository host started, is reported.
        "schedule_window_hours": 24,
        "schedule_min_expected": 3,
        # ... and one whose host started fewer than this share of them (X8).
        # 0 switches that half off.
        "schedule_min_share": 0.25,
    },
    # A test that failed and then passed when retried once (F-19).
    "flaky_tests": {
        "enabled": True,
        "window_days": 14,
    },
    # A test failing on main or in the scheduled run raises a defect (F-22).
    "defects": {
        "enabled": True,
        "issue_type": "Bug",
        "label": "ai-defect",
        "passing_label": "ai-defect-passing",
        # Statuses in which a raised defect is still open (board columns
        # before done). A done defect is never updated; a new one is raised.
        "open_statuses": ["To Do", "In Progress", "In Review"],
        # A run with more new failures than this raises this many defects and
        # one health alert, rather than a flood.
        "max_new_per_run": 10,
        # Only a test that failed, was run again (after the application was
        # found up) and failed again is raised as a defect. A failure that was
        # not run again is listed in one health alert instead.
        "only_after_retry": True,
        # Traceability: link each defect to its test case ("blocks") and story
        # ("relates to") - link kinds `defect_of` / `defect_story` in
        # tracker.link_types - and give it the story's components.
        "trace_links": True,
        "copy_components": True,
        # A defect no marker, feature file or trace_owners entry traces.
        "unmapped_label": "ai-defect-unmapped",
        # Feature files that cannot carry `# JIRA:` markers (the reserved
        # reference files) -> the story they belong to: {path: story key}.
        "trace_owners": {},
        # D9: what a closed defect was - a label a person adds when closing
        # it, else the tracker's resolution. Categories: app (a bug in the
        # application), test (the test was wrong), environment, duplicate,
        # not-a-bug. The density counts app defects and the ones nobody
        # categorised; the rest are listed apart.
        "close_categories": {"defect-app": "app", "defect-test": "test",
                             "defect-env": "environment", "defect-duplicate": "duplicate"},
        "resolution_categories": {"Duplicate": "duplicate", "Won't Do": "not-a-bug",
                                  "Cannot Reproduce": "not-a-bug"},
        # D1: a failing test a person's open defect already covers (linked to
        # its test case, else its story) is followed on that defect - linked
        # and commented once - not raised again as a duplicate.
        "reuse_person_defects": True,
        # D2: a person's defect closed since the last run, linked to tests this
        # run ran, gets one comment saying whether they pass, and this label.
        "retest_resolved": True,
        "retested_label": "retested",
        # D6: a person's label on a pull request - its new test found an
        # application bug: the run's failures raise defects (scripts/raise_pr_defects.py).
        "raise_label": "raise-defect",
        "retest_max_per_run": 10,
        # D4: a defect raised for a test whose earlier defect was closed links
        # that one (link kind `recurrence`, else `defect_story`).
        "link_recurrences": True,
        # D5: a raised defect carries a priority - from the scenario's severity
        # tag (reporting.severity_by_tag) via this map, else its story's - and
        # the environment and commit it failed on.
        "priority_by_severity": {"blocker": "Highest", "critical": "High"},
        "priority_from_story": True,
        "record_environment": True,
    },
    # The application health probe (core/app_probe.py): asked by Agent 4 after
    # a run with failures, before anything is retried or raised as a defect.
    # WHAT is checked is application-specific: app_under_test.health_check.
    "app_health": {
        # Wait this long for an application that is not up before calling the
        # run's failures an outage; checks this often meanwhile.
        "wait_minutes": 8,
        "interval_seconds": 60,
        # How long each checked element may take to show.
        "element_timeout_ms": 15000,
    },
    # Hand-off between agents (core/handoff.py). GitHub drops or delays most
    # scheduled runs of a quiet repository (3 Nov 2026: none of Agent 1's
    # ~10 scheduled runs that day had started by 14:00 IST), so an agent that
    # leaves work for another starts it: Agent 0 starts Agent 1 when a story
    # reaches it, and Agents 1 and 2 start themselves again while stories wait
    # past max_stories_per_run. The schedules stay as the safety net.
    "handoff": {
        "enabled": True,
        # Runs one hand-off may start in a row - a bound, never reached by a
        # normal queue (each run takes max_stories_per_run stories).
        "max_chain": 5,
        # Agent config key (agents.<key> in config.yaml) -> its workflow file.
        # Only these agents are ever started.
        "workflows": {"agent1_analyst": "agent1_analyst.yml",
                      "agent2_coder": "agent2_coder.yml"},
    },
    # The pipeline's own names, as the agents find its runs on the repository
    # host: Agent 3 waits for Agent 4's result, the sweeper re-runs a stalled
    # review or test run, the health check leaves itself out, the Reports and
    # the defect triage read Agent 4's report. These are this repository's
    # workflow files; another CI's pipeline sets its own (REUSE_FOR_NEW_PROJECT,
    # "Another CI system").
    "pipelines": {
        "files": {"agent0_impact": "agent0_impact.yml",
                  "agent3_review": "agent3-reviewer.yml",
                  "agent4_run": "agent4_runner.yml",
                  "pipeline_health": "pipeline_health.yml"},
        "agent4_report": {"artifact_prefix": "pytest-report-", "file": "junit.xml"},
        # The pipeline a client project in a repository of its own runs: these
        # files of the framework, copied by scripts/client_sync.py and
        # hash-checked - the same workflows, not a reduced template. This
        # repository's are GitHub Actions; the release-only ones (release,
        # container image, security scans, prompt regression) are not listed.
        # Another CI's pipeline lists its own files here.
        "client_files": [
            *(f".github/workflows/{w}.yml" for w in (
                "agent0_impact", "agent1_analyst", "agent1_coverage_map", "agent2_coder",
                "agent2_review_fix", "agent3-reviewer", "agent4_runner", "artifact_cleanup",
                "delete_issues", "deployment_signal", "inventory_draft", "inventory_health",
                "pipeline_health", "raise_pr_defects", "reports", "revert_issue_writes",
                "setup", "story_done_on_merge", "sweeper")),
            *(f".github/actions/{a}/action.yml" for a in (
                "agent-identity", "app-secrets", "model-settings", "qa-framework", "qa-project",
                "tracker-settings")),
        ],
    },
    # Where a story's model-cost ledger is kept (F-31, core/usage_ledger.py):
    # "auto" - hidden issue properties and one cost comment per attempt, edited
    # in place, when the tracker can; "comments" - one [LLM-USAGE] comment per
    # agent run and the table in every Agent 5 report (the original behaviour).
    "usage_ledger": {
        "store": "auto",
    },
    # Model spend limits (F-24). Costs need LLM_PRICE_INPUT_PER_1M and
    # LLM_PRICE_OUTPUT_PER_1M; without pricing nothing can be enforced.
    "budget": {
        "enabled": True,
        "per_story_usd": 8.0,
        "per_day_usd": 12.0,
        # A health alert when the day's spend passes this share of the limit;
        # Agent 5's cost line marks a story past it.
        "warn_at": 0.5,
        # The day the daily limit counts, as an IANA zone name.
        "timezone": "UTC",
        # A story stopped by its budget carries this label; every agent's
        # selection excludes it. Removing it allows the story one more budget.
        "hold_label": "budget-hold",
        # Preflight: estimate a story's next step (and the rest of its
        # pipeline) and start it only if it fits what is left (see config.yaml).
        "preflight": True,
        "preflight_samples": 20,
        "preflight_min_samples": 3,
        "estimates_usd": {"agent1": 0.15, "agent2_initial": 1.10, "agent2_regenerate": 1.10,
                          "agent2_update": 0.80, "agent3": 0.20, "agent5": 0.02},
    },
    # The model provider (integrations/model_provider.py): which API the
    # agents call, and the model when LLM_MODEL is not set - the one default,
    # read by the model client and the jobs' model routing (scripts/qa_job.py).
    "model_provider": {
        "type": "openai_compatible",
        "default_model": "claude-opus-4-6",
        "adapter_module": "",
    },
    # Agent 3's review (X7): the whole prompt is capped; a larger change is
    # reviewed in parts (more calls), at most `max_parts`; files beyond them
    # are named on the review as not reviewed. `max_output_tokens`: room for
    # one part's answer - a reasoning model's reasoning shares it.
    "review": {
        "max_prompt_tokens": 100_000,
        "max_parts": 3,
        "max_output_tokens": 16_384,
    },
    # Reports beyond one run (core/results_store.py, scripts/build_site.py,
    # .github/workflows/reports.yml): every full run on the default branch is
    # recorded on `store_branch` and published as a site.
    "reporting": {
        "enabled": True,
        # The branch that keeps the history (written by the agents' identity).
        "store_branch": "metrics-data",
        # How far back the dashboard and the PDF look.
        "window_days": 30,
        # Results older than this are deleted from the store - the store
        # branch and a local run's store alike (at least window_days; 0: keep
        # everything).
        "keep_days": 90,
        # Allure severity of a scenario by its tags (the most severe match);
        # every other scenario is `default_severity`.
        "severity_by_tag": {"smoke": "critical"},
        "default_severity": "normal",
        # Dated PDFs kept on the store (the latest is always published, and a
        # sprint's PDF is attached to its summary issue). 0: none.
        "pdf_keep": 0,
        # A sprint's summary on the tracker (RP7): one issue of this type per
        # sprint, the PDF attached, moved to this status (it is a record, not
        # work), made on the sprint's last day or by hand.
        "sprint_summary": True,
        "sprint_summary_issue_type": "Task",
        "sprint_summary_status": "Done",
        # A trend chart on Agent 5's comment (RP10): the story's results over
        # its last runs, once it has at least `story_trend_min_points`.
        "story_trend": True,
        "story_trend_points": 10,
        "story_trend_min_points": 2,
        # D7: the defect history kept on the store (core/defect_ledger.py) -
        # every defect's last known state, so the trend and density survive
        # a defect deleted from the tracker. A closed defect is dropped this
        # many days after it was closed (0: kept for ever).
        "defect_history": True,
        "defect_keep_days": 730,
        # Keys dropped from the history at once: a throw-away issue deleted
        # before it carried cleanup.delete_label stays as 'deleted' otherwise.
        "defect_history_forget": [],
        # D8: the module of a defect: its tracker component when it has one;
        # else the module whose feature-file patterns match its test's (or
        # its test case's) feature file; else the feature file's name.
        # {module name: [feature file patterns]}.
        "modules": {},
        # RP12: the density is a module's product defects per this many
        # scenarios.
        "density_per": 10,
    },
    # Group B watchers (core/tracker_watch.py, run with the pipeline health
    # check): each finding is one comment or label, said once.
    "watch": {
        "enabled": True,
        "story_edits": True,          # R2
        "test_case_changes": True,    # R3
        "retire_cancelled": True,     # R4
        "pr_sync": True,              # X5
        "deployments": True,          # X4: a deployed story's reminder
        "story_type": "Story",
        "test_case_type": "Test Case",
        "story_statuses": ["To Do", "In Progress", "In Review", "Done"],
        "story_edit_days": 14,        # an older edit is history, not news
        "drafted_label": "ai-processed",
        "coded_label": "ai-coded",
        "draft_label": "ai-ready",
        "update_label": "ai-update",
        "regenerate_label": "ai-regenerate",
        "impact_label": "impact-check",
        # A done story with one of these statuses, resolutions or labels was
        # cancelled (a workflow without a cancel status: Done + the label).
        "cancelled": ["Won't Do", "Won't Fix", "Cancelled"],
        "pr_prefix": "auto/",
    },
    # RP5: the AI metrics on the History page and the PDF (core/ai_metrics.py):
    # the stories changed in the reporting window, read by the Reports run.
    "ai_metrics": {
        "enabled": True,
        "story_type": "Story",
        "coded_label": "ai-coded",
    },
    # X4: a change story waits for its deployment (core/deployment.py). Off
    # by default: a project with no deployment step to wait for is unchanged.
    "deployment": {
        "enabled": False,
        "story_type": "Story",
        "pending_label": "awaiting-deployment",   # its failing tests are expected
        "deployed_label": "deployed",             # the signal: the change is live
        "mark_on_handover": True,                 # Agent 0's hand-over adds pending_label
    },
    # D3: a production bug gets a regression test (core/bug_flow.py). Off by
    # default: a project that does not turn it on is unchanged.
    "bug_flow": {
        "enabled": False,
        "bug_type": "Bug",
        "story_type": "Story",
        # The headings of a bug report (any letter case, colon optional).
        "expected_headings": ["expected result", "expected results", "expected behaviour",
                              "expected behavior", "expected outcome", "expected"],
        "steps_headings": ["steps to reproduce", "steps to reproduce the bug",
                           "reproduction steps", "how to reproduce", "steps"],
        "actual_headings": ["actual result", "actual results", "actual behaviour",
                            "actual behavior", "actual outcome", "actual"],
        "mark_pending": True,      # X4: its regression test fails until the fix is live
        "done_on_merge": False,    # merging the test does not close the bug
    },
    # C3: the prompt regression set (scripts/prompt_regression.py) - a fixed
    # set replayed, without writing anything, when Agent 1-3 prompts change.
    "prompt_regression": {
        "enabled": False,
        # Stories Agent 1 drafts again (dry run): each must draft, map every
        # criterion and stay within the test-case range.
        "agent1_stories": [],
        "agent1_min_cases": 1,
        "agent1_max_cases": 7,
        # Stories Agent 2 codes again (regenerate, dry run): each must pass the
        # gate with no test case left out. The costliest replay - keep it short.
        "agent2_stories": [],
        # Pull requests Agent 3 reviews again (dry run): {"<number>": verdict}.
        "agent3_reviews": {},
        # Which changed files replay which agent (path prefixes).
        "triggers": {
            "agent1": ["prompts/agent1_", "agents/agent1_analyst.py", "core/bug_flow.py",
                       "core/acceptance_coverage.py", "core/test_case_rules.py"],
            "agent2": ["prompts/agent2_", "agents/agent2_coder.py", "agents/agent2/"],
            "agent3": ["prompts/agent3_", "agents/agent3_reviewer.py"],
        },
    },
    # D10: scripts/delete_issues.py deletes only closed issues carrying this
    # label - throw-away issues (validation runs, dummy defects). A real
    # defect is closed, never deleted: it is the defect trend's history. The
    # defect history leaves issues with this label out. "" turns it off.
    "cleanup": {
        "delete_label": "test-data",
    },
    # How a story's Jira Components are matched to the notes modules and the
    # inventory's Component names (core/app_context.py resolve_component_names).
    "components": {
        # Story Component -> the project's name, for what no spelling rule can
        # find (a synonym) or to pin one: {"Catalog": "Items"}.
        "aliases": {},
        # A name this similar to exactly one known name is read as that name.
        "typo_similarity": 0.85,
        # Below this similarity to every known name a Component is new: it may
        # name a new notes module and a new inventory page. Between the two:
        # nothing is guessed and the name is reported.
        "new_name_below": 0.7,
        # X11: a story with no Component is scoped by the inventory pages and
        # notes modules its own text names (core.app_context.story_scope);
        # false - it reads everything, as before.
        "from_story_text": True,
    },
    # Provider outages (core/llm_client.py). The transport retries a 5xx, a
    # timeout or a dropped connection with exponential backoff (0.5 s
    # doubling, at most 8 s apart); then, with `fallback` on, the call goes
    # once to the fallback model - LLM_MODEL_FALLBACK, else LLM_MODEL, the
    # first that differs from the client's own model - and what the run posts
    # says so. Quota, credit, truncation and input-cap errors never fall back.
    "model_resilience": {
        "max_retries": 5,             # 0.5+1+2+4+8 s: about 15 s per model
        "request_timeout_s": 600.0,   # one request (a long code generation fits)
        "fallback": True,
    },
    # G8 (core/scan_attempts.py): a story a scheduled scan (Agents 0, 1, 2)
    # fails on this many times in a row is held with `hold_label` and one
    # comment; a person removes the label to retry. Outages (model provider,
    # network, HTTP 5xx) are not counted; a success clears the count. 0: off.
    "scan_retries": {
        "max_failures": 3,
        "hold_label": "ai-retry-hold",
    },
    # PW1 and PW2: the two steps that read the live application in a browser
    # (Playwright, signed in as the nightly check signs in). Each opens a pull
    # request a person reviews; nothing is merged by an agent.
    "live_browser": {
        # PW1 (core/page_explore.py): a story refused for a page the inventory
        # lacks - the page is found by a link on the application's pages and
        # read live, and one pull request adds it; merging it starts Agent 2
        # on the story again.
        "explore_missing_pages": True,
        "explore_branch_prefix": "inventory-explore/",
        "explore_max_pages": 15,      # inventory pages whose links are read
        "explore_max_links": 40,      # candidate links shown to the model
        "explore_max_elements": 30,   # elements a proposed page gets
        "explore_family_min": 3,      # links under one parent path = one page template
        # Links never opened: opening them changes the session or the account.
        "explore_never_visit": ["logout", "log_out", "signout", "sign_out", "delete",
                                "remove", "unsubscribe", "deactivate", "close_account"],
        # PW2 (core/selector_heal.py): a test failing on main because a
        # selector matches nothing - the element is found live with its new
        # selector, one pull request proposes it, and no defect is raised.
        "heal_selectors": True,
        "heal_branch_prefix": "inventory-heal/",
        "heal_max_pages": 5,          # pages read live per triage
        # The failure readings (core/failure_diagnosis.py labels) a changed
        # selector can explain: an element that never appeared.
        "heal_failure_kinds": ["element never appeared - probably the wrong page",
                               "element never appeared", "readiness probe returned False"],
    },
}


def section(name: str) -> dict:
    """The `name` block of config.yaml merged over DEFAULTS[name]."""
    merged = copy.deepcopy(DEFAULTS.get(name, {}))
    try:
        from core import yaml_io
        from config.paths import CONFIG_YAML
        data = yaml_io.load_file(CONFIG_YAML) or {}
        block = data.get(name)
    except Exception as e:                                         # noqa: BLE001
        logger.debug("config %s unreadable (%s); defaults used.", name, e)
        return merged
    if block is None:
        return merged
    if not isinstance(block, dict):
        logger.warning("config %s is not a mapping; defaults used.", name)
        return merged
    for key, value in block.items():
        default = merged.get(key)
        # bool is an int in Python: `true` is no number of runs or dollars.
        wrong_bool = isinstance(value, bool) and not isinstance(default, bool)
        if default is not None and value is not None and (wrong_bool or (
                not isinstance(value, type(default))
                and not (isinstance(default, float) and isinstance(value, int)))):
            logger.warning("config %s.%s=%r is not a %s; default %r used.",
                           name, key, value, type(default).__name__, default)
            continue
        merged[key] = float(value) if isinstance(default, float) else value
    return merged
