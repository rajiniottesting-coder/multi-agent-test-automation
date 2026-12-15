"""The pipeline's jobs, the same on every CI system: `qa job <name>`.

    python -m scripts.qa job agent1                 # run the job
    python -m scripts.qa job agent4-test --phase run
    python -m scripts.qa job agent1 --plan --event manual --input story_key=PRJ-5
    python -m scripts.qa job --list

A CI system's pipeline file (.github/workflows/, a GitLab or Azure pipeline)
keeps what is its own - when the job starts, its secrets, the checkout, its
caches and artifacts - and runs one of these jobs for the rest: which steps
run, in which order, with which arguments and credentials
(core/job_runner.py). So the agents' sequence lives here once, in the
framework, and a project on another CI system writes only the triggers.

What a job reads of the run: what started it (core.ci_env.event_name()),
its inputs (core.ci_env.inputs(): by hand) and payload (core.ci_env.payload():
a tracker rule's), the branch, and the environment the pipeline file hands
it - the tracker's and the project's settings, and the credentials by role
(core/job_runner.py, ROLES).
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.job_runner import ALWAYS, PYTHON, SUCCESS, Ctx, Job, Step  # noqa: E402,F401
from core import job_runner                                          # noqa: E402

def _default_model() -> str:
    """The model a job's agent uses when the project names none - the one
    default, `model_provider.default_model` (integrations.model_provider)."""
    from integrations.model_provider import default_model
    return default_model()


def _first(c: Ctx, names: tuple, default: str) -> str:
    return next((c.var(n) for n in names if c.var(n)), default)


# `fallback_default` when it is the default model (resolved when the step runs).
_DEFAULT = object()


def _model(first=("LLM_MODEL",), fallback=("LLM_MODEL_FALLBACK", "LLM_MODEL"),
           fallback_default=_DEFAULT):
    """An agent's model routing, as its workflow step had it: LLM_MODEL is the
    first of `first` that is set, else the default model; LLM_MODEL_FALLBACK
    the first of `fallback`, else `fallback_default` (the default model)."""
    def env(c: Ctx) -> dict:
        other = _default_model() if fallback_default is _DEFAULT else fallback_default
        return {"LLM_MODEL": _first(c, first, _default_model()),
                "LLM_MODEL_FALLBACK": _first(c, fallback, other)}
    return env


# Agent 1, Agent 2's exploration, the coverage map, heal and the triage: the
# lighter model; Agents 0, 2, 3 and the review fix: LLM_MODEL.
LIGHT = _model(first=("LLM_MODEL_LIGHT", "LLM_MODEL"))
AGENT2_MODEL = _model(fallback=("LLM_MODEL_FALLBACK", "LLM_MODEL_LIGHT"), fallback_default="")


def _project_dir(c: Ctx) -> str:
    """The project's folder (QA_DIR, set when the run is for a project in a
    folder - scripts/qa_project.py), else the checkout."""
    return c.var("QA_DIR") or "."


def _not_dry(c: Ctx) -> bool:
    return c.input("dry_run") != "true"


# ── Agent 1: test cases from a story ──────────────────────────────

def _agent1(c: Ctx) -> list:
    dry = ["--dry-run"] if c.input("dry_run") == "true" else []
    if c.input("story_key"):
        return [PYTHON, "-m", "agents.agent1_analyst", "--story", c.input("story_key"), *dry]
    sprint = ["--sprint", c.input("sprint")] if c.input("sprint") else []
    return [PYTHON, "-m", "agents.agent1_analyst", "--scan", *dry, *sprint]


def _agent1_mode(c: Ctx) -> str:
    if c.input("story_key"):
        return f"Mode: single story ({c.input('story_key')}) — manual trigger"
    return ("Mode: scan (process up to max_stories_per_run from config.yaml)\n"
            f"Trigger: {c.event}")


def _restart(agent: str):
    """Start the agent again while stories wait for it (core/handoff.py). A
    one-story run is not judged by what waited before it (it took only its
    own story)."""
    def argv(c: Ctx) -> list:
        waited = ([] if c.input("story_key")
                  else ["--waiting-before", "reports/handoff_waiting.json"])
        return [PYTHON, "-m", "scripts.start_agent", "--agent", agent,
                "--previous-chain", c.input("chain"), *waited]
    return argv


AGENT1 = Job("agent1", "Agent 1: test cases from a story, or a scan", [
    # The restart below starts this agent again only if the run took one of
    # these: a story it skips (a blocked one) stays waiting (core/handoff.py).
    Step("record_waiting", "Record the stories waiting before the run",
         [PYTHON, "-m", "scripts.start_agent", "--agent", "agent1_analyst",
          "--record-waiting", "reports/handoff_waiting.json"],
         when=lambda c: SUCCESS(c) and _not_dry(c), allow_failure=True),
    Step("agent1", "Run Agent 1", _agent1, cwd=_project_dir, creds=("llm",),
         env=LIGHT, say=_agent1_mode),
    # More stories waited than max_stories_per_run, or the run was red because
    # one story needs a person: the next run starts now (core/handoff.py);
    # handoff.max_chain bounds it.
    Step("restart", "Start Agent 1 again while stories wait", _restart("agent1_analyst"),
         when=lambda c: ALWAYS(c) and _not_dry(c), allow_failure=True, creds=("run",)),
])


# ── Agent 2: code from approved test cases ────────────────────────

def _agent2(c: Ctx) -> list:
    dry = ["--dry-run"] if c.input("dry_run") == "true" else []
    if c.input("story_key"):
        return [PYTHON, "-m", "agents.agent2_coder", "--story", c.input("story_key"), *dry]
    sprint = ["--sprint", c.input("sprint")] if c.input("sprint") else []
    return [PYTHON, "-m", "agents.agent2_coder", "--scan", *dry, *sprint]


def _agent2_mode(c: Ctx) -> str:
    if c.input("story_key"):
        return f"Mode: single story ({c.input('story_key')})"
    return "Mode: scan (process all stories matching config.yaml selection)"


def _explore_requests(c: Ctx) -> str:
    return f"{_project_dir(c)}/reports/explore_requests.json"


def _explore_needed(c: Ctx) -> bool:
    """Agent 2 refused a story for pages the inventory lacks and asked for
    them to be explored (reports/explore_requests.json) - also after a red run."""
    return c.exists(_explore_requests(c))


AGENT2 = Job("agent2", "Agent 2: code from approved test cases, as a pull request", [
    Step("record_waiting", "Record the stories waiting before the run",
         [PYTHON, "-m", "scripts.start_agent", "--agent", "agent2_coder",
          "--record-waiting", "reports/handoff_waiting.json"],
         when=lambda c: SUCCESS(c) and _not_dry(c), allow_failure=True, phase="code"),
    Step("agent2", "Run Agent 2", _agent2, cwd=_project_dir, creds=("llm", "agent"),
         env=lambda c: {**AGENT2_MODEL(c),
                        "EXPLORE_REQUESTS_FILE": "reports/explore_requests.json"},
         say=_agent2_mode, phase="code"),
    # Between the phases the pipeline file restores the browser cache and
    # hands on the application's logins - when `explore` says so.
    Step("browser", "Install Playwright browsers",
         lambda c: ["bash", f"{c.var('QA_FRAMEWORK_ROOT')}/scripts/install_browser.sh", "chromium"],
         when=lambda c: ALWAYS(c) and _explore_needed(c) and c.var("QA_IN_IMAGE") != "true",
         phase="explore"),
    Step("explore", "Explore the pages refused stories need",
         lambda c: [PYTHON, "-m", "scripts.explore_missing_pages", "--requests",
                    "reports/explore_requests.json",
                    *(["--dry-run"] if c.input("dry_run") == "true" else [])],
         when=lambda c: ALWAYS(c) and _explore_needed(c), cwd=_project_dir,
         creds=("llm", "agent", "app"),
         env=lambda c: {**LIGHT(c), "DRY_RUN": c.input("dry_run"), "CI": "true"},
         phase="explore"),
    Step("restart", "Start Agent 2 again while stories wait", _restart("agent2_coder"),
         when=lambda c: ALWAYS(c) and _not_dry(c), allow_failure=True, creds=("run",),
         phase="explore"),
], exports={"explore": lambda c: "true" if _explore_needed(c) else "false"})


# ── Agent 3: review a pull request ────────────────────────────────

AGENT3 = Job("agent3", "Agent 3: review a pull request", [
    Step("agent3", "Run Agent 3 (Reviewer)", [PYTHON, "-m", "agents.agent3_reviewer"],
         cwd=_project_dir, creds=("llm", "run"),
         env=lambda c: {**AGENT2_MODEL(c), "PR_NUMBER": c.input("pr_number")}),
])


def _refuse(message: str):
    """A `do=` step that stops the job with `message` as the CI system's
    error annotation (printed to stdout, where every CI system reads it)."""
    def refuse(c: Ctx) -> int:
        from core import ci_env
        print(ci_env.annotation("error", message), flush=True)
        return 1
    return refuse


# ── Agent 2: the fix a pull request's reviewer asked for ──────────

def _fix_asked(c: Ctx) -> bool:
    asked = c.review()
    return bool(asked["review_id"] or asked["comment_id"])


def _review_fix(c: Ctx) -> Optional[list]:
    asked = c.review()
    dry = ["--dry-run"] if c.input("dry_run") == "true" else []
    if not _fix_asked(c):
        return None                     # the "refuse" step before it said why
    which = (["--review-id", asked["review_id"]] if asked["review_id"]
             else ["--comment-id", asked["comment_id"]])
    return [PYTHON, "-m", "agents.agent2_review_fix", "--pr", asked["pr"], *which, *dry]


def _review_fix_env(c: Ctx) -> dict:
    text = c.review()["text"]
    return {**AGENT2_MODEL(c),
            # the review's or comment's own text: data, never part of a command
            "REVIEW_FIX_TEXT": text}


AGENT2_FIX = Job("agent2-fix", "Agent 2: the fix a pull request's reviewer asked for", [
    Step("refuse", "Refuse a run that names no review", None,
         when=lambda c: SUCCESS(c) and not _fix_asked(c), do=_refuse("Give a review id or a /fix comment id.")),
    Step("fix", "Run Agent 2 (review fix)", _review_fix, creds=("llm", "agent"),
         when=lambda c: SUCCESS(c) and _fix_asked(c),
         env=_review_fix_env),
])


# ── Story Done: a merged pull request's story, notes and resumed stories ──

def _dry(c: Ctx) -> list:
    return ["--dry-run"] if c.input("dry_run") == "true" else []


def _merged_branch(c: Ctx) -> str:
    return c.pr_branch() or c.input("branch")


STORY_DONE = Job("story-done", "Story Done: move a merged pull request's story to Done", [
    Step("done", "Move story to Done",
         lambda c: [PYTHON, "-m", "scripts.close_merged_story", "--branch", _merged_branch(c),
                    "--merged", "true" if c.event == "manual" else c.pr_merged(),
                    *(["--pr", c.pr()] if c.pr() else []), *_dry(c)],
         cwd=_project_dir, creds=("run",)),
    Step("notes", "Propose the notes the story adds",
         lambda c: [PYTHON, "-m", "scripts.propose_context_addition", "--branch",
                    _merged_branch(c), *_dry(c)],
         when=lambda c: SUCCESS(c) and c.out("done", "story_code") != "false",
         cwd=_project_dir, creds=("llm", "agent"), env=AGENT2_MODEL),
    Step("resume", "Start Agent 2 again on a story whose page was added",
         lambda c: [PYTHON, "-m", "scripts.resume_explored_story", "--pr", c.pr()],
         when=lambda c: SUCCESS(c) and c.event == "pull_request",
         cwd=_project_dir, creds=("run",)),
])


# ── Agent 1: the coverage map for existing test cases ─────────────

def _coverage_asked(c: Ctx) -> bool:
    return bool(c.input("stories")) or c.input("all") == "true"


def _coverage(c: Ctx) -> Optional[list]:
    args = []
    if c.input("stories"):
        args += ["--story", c.input("stories")]
    for flag in ("all", "force", "dry_run"):
        if c.input(flag) == "true":
            args.append("--" + flag.replace("_", "-"))
    if c.input("limit"):
        args += ["--limit", c.input("limit")]
    if not _coverage_asked(c):
        return None                     # the "refuse" step before it said why
    return [PYTHON, "-m", "agents.agent1_coverage", *args]


COVERAGE = Job("agent1-coverage", "Agent 1: the coverage map for existing test cases", [
    Step("refuse", "Refuse a run that names no story", None, when=lambda c: SUCCESS(c) and not _coverage_asked(c),
         do=_refuse("Name the stories, or tick 'all'.")),
    Step("map", "Map the stories", _coverage, creds=("llm",), env=LIGHT,
         when=lambda c: SUCCESS(c) and _coverage_asked(c)),
])


# ── Defects for a pull request labelled raise-defect ──────────────

RAISE_DEFECTS = Job("raise-defects", "Defects for a pull request labelled raise-defect", [
    Step("raise", "Raise the defects",
         lambda c: [PYTHON, "-m", "scripts.raise_pr_defects", "--pr", c.pr()], creds=("run",)),
])


# ── A deployment: tell the tracker, remind the stories' people ───

def _deployed(c: Ctx) -> str:
    """By hand: the input; a deployment's webhook: its payload's stories."""
    import json
    return c.input("stories") or json.dumps(c.payload.get("stories"))


DEPLOYMENT = Job("deployment-signal", "Tell the tracker which stories were deployed", [
    Step("signal", "Record the deployment and remind",
         lambda c: [PYTHON, "-m", "scripts.deployment_signal", "--stories", _deployed(c)],
         creds=("agent",)),
])


# ── housekeeping and health ───────────────────────────────────────

DELETE_ISSUES = Job("delete-issues", "Delete closed throw-away issues (test-data only)", [
    Step("delete", "Delete",
         lambda c: [PYTHON, "-m", "scripts.delete_issues", "--keys", c.input("keys"),
                    "--confirm", c.input("confirm")], summary=True),
])

REVERT_WRITES = Job("revert-writes", "Undo the agents' writes on an issue", [
    Step("revert", "Revert",
         lambda c: [PYTHON, "-m", "scripts.revert_issue_writes", "--issue", c.input("issue"),
                    "--comments", c.input("comments"),
                    "--delete-properties", c.input("delete_properties"),
                    "--set-properties", c.input("set_properties"),
                    "--confirm", c.input("confirm")], summary=True),
])

SWEEPER = Job("sweep", "Re-run a stalled pull request's review or test run", [
    Step("sweep", "Run sweeper",
         lambda c: [PYTHON, "-m", "scripts.sweep_stalled_prs", *_dry(c)], creds=("agent",)),
])


def _models_to_check(c: Ctx) -> str:
    """The models the health check calls: the light one, the fallback, the
    main one (as its workflow listed them, empty entries included)."""
    return ",".join((c.var("LLM_MODEL_LIGHT"), c.var("LLM_MODEL_FALLBACK"),
                     c.var("LLM_MODEL") or _default_model()))


PIPELINE_HEALTH = Job("health", "The pipeline health check and the tracker watch", [
    Step("health", "Run the health check",
         lambda c: [PYTHON, "-m", "scripts.pipeline_health_check", *_dry(c)],
         creds=("agent", "llm"),
         # it calls each model itself: no fallback (its workflow set none)
         env=lambda c: {"LLM_MODEL": _first(c, ("LLM_MODEL_LIGHT", "LLM_MODEL"), _default_model()),
                        "LLM_MODEL_FALLBACK": "",
                        "LLM_MODELS_TO_CHECK": _models_to_check(c)}),
    Step("watch", "Watch stories, test cases and agent PRs",
         lambda c: [PYTHON, "-m", "scripts.watch_tracker", *_dry(c)],
         when=ALWAYS, creds=("agent",)),
])

ARTIFACT_CLEANUP = Job("cleanup-artifacts", "Delete old CI run artifacts", [
    Step("cleanup", "Delete old artifacts",
         lambda c: [PYTHON, "-m", "scripts.cleanup_artifacts", "--older-than-days",
                    c.input("older_than_days") or "2",
                    *([] if c.input("dry_run") == "true" else ["--yes"])], creds=("run",)),
])


# ── the setup check, the inventory draft ──────────────────────────

def _where(c: Ctx) -> str:
    return c.var("QA_PROJECT_PATH") or "root project"


SETUP = Job("setup", "Set up a project, or check it is", [
    # Which settings are set reaches the check as SET_<NAME> (true/false, never
    # a value) and the logins as APP_SECRET_NAMES - the pipeline file's own.
    Step("check", "Check the setup (scripts/setup.py)",
         lambda c: [PYTHON, "-m", "scripts.setup", "--from-environment",
                    *(["--apply"] if c.input("apply") == "true" else [])],
         cwd=_project_dir, creds=("run",), summary=lambda c: f"Setup check ({_where(c)})"),
])


def _show_draft(c: Ctx) -> int:
    """The draft on the run's summary page and in the log, when there is one."""
    from core import ci_env
    draft = Path(_project_dir(c)) / "reports" / "inventory.draft.json"
    if draft.is_file():
        text = draft.read_text(encoding="utf-8")
        ci_env.add_summary(f"## Inventory draft ({_where(c)})\n\n````json\n{text}\n````")
        print(text)
    return 0


def _crawl(c: Ctx) -> list:
    args = ["--output", "reports/inventory.draft.json"]
    if c.input("urls"):
        args += ["--urls", c.input("urls")]
    else:
        args += ["--crawl", "--max-pages", c.input("max_pages") or "20"]
    if c.input("no_login") == "true":
        args.append("--no-login")
    return [PYTHON, "-m", "scripts.generate_inventory", *args]


INVENTORY_DRAFT = Job("inventory-draft", "Draft an inventory from the live application", [
    Step("browser", "Install Playwright browsers",
         lambda c: ["bash", f"{c.var('QA_FRAMEWORK_ROOT')}/scripts/install_browser.sh", "chromium"],
         when=lambda c: SUCCESS(c) and c.var("QA_IN_IMAGE") != "true"),
    Step("crawl", "Crawl the application", _crawl, cwd=_project_dir, creds=("app",),
         env=lambda c: {"CI": "true"}, dirs=("reports",)),
    Step("show", "Show the draft in the run's summary", None, when=ALWAYS, do=_show_draft),
])


def _pipelines() -> dict:
    """The pipeline's own names (core/ops_settings.py `pipelines`): another
    CI system's pipeline names its own."""
    from core.ops_settings import section
    return section("pipelines")


def _pipeline(key: str) -> str:
    return _pipelines()["files"][key]


# ── Inventory Health: every selector checked on the live application ──

DRIFT, PROBE = "reports/drift.json", "reports/app_probe.json"


def _staleness(c: Ctx) -> list:
    page = ["--page", c.input("page")] if c.input("page") else []
    return [PYTHON, "-m", "scripts.check_inventory_staleness", "--compare", "--fail-on-breakage",
            "--json", DRIFT, *page]


def _app_up(c: Ctx):
    """True / False as the probe found the application; None: not known."""
    found = c.read_json(PROBE)
    return found.get("available") if isinstance(found, dict) else None


def _second_reading(c: Ctx):
    """A second reading only when the application is known to be up."""
    return _staleness(c) if _app_up(c) is True else None


def _keep_only_when_up(c: Ctx) -> int:
    if Path(DRIFT).is_file() and _app_up(c) is False:
        Path(DRIFT).unlink()
        print("The application was not up: the report is not kept or handed on.")
    return 0


def _whole_inventory(c: Ctx) -> bool:
    """A run for one page hands nothing to Agent 0."""
    return not c.input("page")


def _hand_to_agent0(c: Ctx):
    if not c.exists(DRIFT):
        return None
    from core import ci_env
    return [PYTHON, "-m", "scripts.qa_job", "--start-pipeline", _pipeline("agent0_impact"),
            "--ref", "main", "--input", "mode=drift",
            "--input", f"drift_report_run={c.input('run_id') if c.planning else ci_env.run_id()}",
            "--if-agent0-enabled"]


def _hand_note(c: Ctx) -> str:
    return ("" if c.exists(DRIFT)
            else "No report to hand over (login failed, or the application was not up).")


def _health_report(c: Ctx) -> list:
    from core import ci_env
    return [PYTHON, "-m", "scripts.inventory_health_report", "--code", c.out("verify", "code"),
            "--retry-code", c.out("retry", "code"), "--output", "reports/inventory-health.txt",
            "--app-probe", PROBE, "--alert",
            "--run-url", c.input("run_url") if c.planning else ci_env.run_url()]


INVENTORY_HEALTH = Job("inventory-health", "Check every inventory selector on the live application", [
    Step("browser", "Install Playwright browsers",
         lambda c: ["bash", f"{c.var('QA_FRAMEWORK_ROOT')}/scripts/install_browser.sh", "chromium"],
         when=lambda c: SUCCESS(c) and c.var("QA_IN_IMAGE") != "true", phase="check"),
    Step("verify", "Verify inventory selectors", _staleness, creds=("app",),
         env=lambda c: {"CI": "true"}, dirs=("reports",), log="reports/inventory-health.txt",
         record_code=True, allow_failure=True, phase="check"),
    # Only a reading that ran and found something is read again: after an
    # earlier failure verify is skipped (no code), and a second reading then
    # would be the run's only one, made without what failed (a login, say).
    Step("probe", "Check the application is up",
         [PYTHON, "-m", "scripts.app_probe", "--report", PROBE],
         when=lambda c: ALWAYS(c) and c.out("verify", "code") not in ("", "0"),
         env=lambda c: {"CI": "true"}, allow_failure=True, phase="check"),
    Step("retry", "Verify once more when the application is up", _second_reading,
         when=lambda c: ALWAYS(c) and c.out("verify", "code") not in ("", "0"),
         say=lambda c: ("" if _app_up(c) is True
                        else "The application is not known to be up: no second reading."),
         creds=("app",), env=lambda c: {"CI": "true"}, remove=(DRIFT,),
         log="reports/inventory-health-retry.txt", record_code=True, allow_failure=True,
         phase="check"),
    Step("keep", "Keep the report only when the application was up", None, when=ALWAYS,
         do=_keep_only_when_up, phase="check"),
    # Between: the pipeline file keeps the drift report for Agent 0 (an artifact).
    Step("handoff", "Hand the report to Agent 0", _hand_to_agent0, say=_hand_note,
         when=lambda c: ALWAYS(c) and _whole_inventory(c), creds=("run",), phase="handoff"),
    # Between: the tracker's settings (the report's alert is a tracker issue).
    Step("report", "Report", _health_report, when=ALWAYS, phase="report"),
], exports={"whole": lambda c: "true" if _whole_inventory(c) else "false"})


# ── Agent 4: the tests of a pull request, a push or a full run ────
#
# Who decides what (as agent4_runner.yml did):
#   a push runs the browser only when a runtime-affecting file changed
#   (`changes`), a pull request only when it can change a test result
#   (`pr_changes`); its test code is checked before the browser run
#   (`safety`) and the application's logins reach the browser runs only.

STEP4 = "scripts.agent4_steps"


def _push(c: Ctx) -> bool:
    return c.event == "push"


def _pr(c: Ctx) -> bool:
    return c.event == "pull_request"


def _gate(c: Ctx) -> bool:
    """The browser is due: not a push without a runtime change, not a pull
    request that cannot change a test result."""
    return ((not _push(c) or c.out("changes", "inventory") != "false")
            and c.out("pr_changes", "e2e") != "false")


def _safe(c: Ctx) -> bool:
    return not _pr(c) or c.outcome("safety") == "success"


# Where the devtools step installs the unit tests' dev-only tools.
_DEVTOOLS = str(Path(tempfile.gettempdir()) / "qa-devtools")


def _browser_ok(c: Ctx) -> bool:
    return c.outcome("browser") == "success"


def _browsers(c: Ctx):
    if c.var("QA_IN_IMAGE") == "true":
        return None
    return ["bash", f"{c.var('QA_FRAMEWORK_ROOT')}/scripts/install_browser.sh",
            *(c.out("test_run", "browsers") or "chromium").split()]


def _selection(c: Ctx) -> dict:
    return {"AGENT4_SELECTION": c.out("select", "file"),
            "WORKERS": c.out("test_run", "workers") or "1"}


def _summary_reports(c: Ctx) -> str:
    """Which results the summary shows (the framework's own unit gate, the
    application's tests, or none when the browser was not due)."""
    unit, e2e = "reports/junit-unit.xml|Framework Unit Tests", "reports/junit.xml|App Tests (E2E)"
    if c.var("QA_FRAMEWORK_SELF") == "true":
        return unit if (_push(c) or c.out("pr_changes", "e2e") == "false") else f"{unit};{e2e}"
    if ((_push(c) and c.out("changes", "inventory") == "false")
            or c.out("pr_changes", "e2e") == "false"):
        return "none"
    return e2e


def _run_url(c: Ctx) -> str:
    from core import ci_env
    return c.input("run_url") if c.planning else ci_env.run_url()


def _run_id(c: Ctx) -> str:
    from core import ci_env
    return c.input("run_id") if c.planning else ci_env.run_id()


def _turn_branch(c: Ctx) -> str:
    from core import ci_env
    return c.pr_branch() or (c.input("branch") if c.planning else ci_env.branch())


AGENT4_TEST = Job("agent4-test", "Agent 4: run the tests", [
    # before the dependencies (the system's Python): is the browser due?
    Step("changes", "Detect runtime-affecting changes", [PYTHON, "-m", STEP4, "push-changes"],
         when=lambda c: SUCCESS(c) and _push(c), allow_failure=True, phase="detect"),
    Step("pr_changes", "Detect whether this pull request can change a test result",
         lambda c: [PYTHON, "-m", STEP4, "pr-changes", "--pr", c.pr()],
         when=lambda c: SUCCESS(c) and _pr(c), allow_failure=True, creds=("run",),
         phase="detect"),
    # after the dependencies
    Step("sync_check", "A client project's framework files match its release",
         lambda c: [PYTHON, "-m", "scripts.client_sync", "--root", c.var("QA_PROJECT_ROOT"),
                    "--check"],
         when=lambda c: SUCCESS(c) and c.var("QA_FRAMEWORK_SELF") == "false", phase="prepare"),
    Step("test_run", "Read how the tests run (test_run, environments)",
         [PYTHON, "-m", STEP4, "test-run"], cwd=_project_dir, phase="prepare"),
    Step("safety", "Refuse unsafe test code before the browser run",
         lambda c: [PYTHON, "-m", STEP4, "safety", "--pr", c.pr()],
         when=lambda c: SUCCESS(c) and _pr(c) and c.out("pr_changes", "e2e") != "false",
         cwd=_project_dir, creds=("run",), phase="prepare"),
    Step("select", "Choose the tests for this pull request",
         lambda c: [PYTHON, "-m", STEP4, "select", "--pr", c.pr(), "--out",
                    "reports/selection.json"],
         when=lambda c: SUCCESS(c) and _pr(c) and c.out("pr_changes", "e2e") != "false",
         allow_failure=True, cwd=_project_dir, creds=("run",), phase="prepare"),
    # Between: the browser cache (the pipeline file's).
    # "selftest" runs the pull request's own code (its unit tests) BEFORE the
    # job holds the logins, in a pipeline step handed no token: the runner
    # refuses the phase otherwise (Step.untrusted).
    Step("browser", "Install Playwright browsers", _browsers,
         when=lambda c: SUCCESS(c) and _gate(c),
         say=lambda c: ("The framework's image has them already."
                        if c.var("QA_IN_IMAGE") == "true" else ""), phase="selftest"),
    # The framework's own repository in its image (QA_IMAGE): the image leaves
    # out the dev-only tools the unit tests use (the workflow lint), so they
    # are installed - hashed, nothing else - where the image's user can write.
    Step("devtools", "The unit tests' dev-only tools (the framework's image)",
         lambda c: [PYTHON, f"{c.var('QA_FRAMEWORK_ROOT')}/scripts/runtime_lock.py", "--install-dev",
                    "requirements.txt", "requirements.lock", _DEVTOOLS],
         when=lambda c: (SUCCESS(c) and c.var("QA_FRAMEWORK_SELF") == "true"
                         and c.var("QA_IN_IMAGE") == "true"),
         untrusted=True, phase="selftest"),
    # The framework's own repository: its unit gate. It runs the pull
    # request's code - no credential reaches it, nor the process starting it.
    Step("unit", "Framework self-test (unit tests)",
         ["pytest", "tests/unit/", "-n", "auto", "-o", "faulthandler_timeout=240",
          "--durations=15", "--junit-xml=reports/junit-unit.xml", "-v"],
         when=lambda c: SUCCESS(c) and c.var("QA_FRAMEWORK_SELF") == "true",
         env=lambda c: {"UNIT_TESTS_NO_SKIPS": "1",
                        "UNIT_TESTS_BROWSER": "true" if _browser_ok(c) else "false",
                        "QA_PROJECT_ROOT": _workspace(c), "QA_PROJECT_PATH": "",
                        **({"PATH": f"{_DEVTOOLS}/bin:{c.var('PATH')}"}
                           if c.outcome("devtools") == "success" else {})},
         dirs=("reports",), timeout_s=15 * 60, untrusted=True, phase="selftest"),
    # Between: the application's logins (the pipeline file's). "wait" holds
    # the run's token; "run" - the generated tests - holds the logins only.
    Step("wait", "Wait for earlier pull requests' browser runs",
         lambda c: [PYTHON, "-m", STEP4, "wait", "--branch", _turn_branch(c)],
         when=lambda c: (ALWAYS(c) and c.event in ("pull_request", "schedule", "manual")
                         and c.out("pr_changes", "e2e") != "false"
                         and c.out("test_run", "takes_turns") != "false"),
         allow_failure=True, creds=("run",), env=lambda c: {"MAX_WAIT_SECONDS": "900"},
         phase="wait"),
    Step("e2e", "Run app tests (generated E2E)", [PYTHON, "-m", STEP4, "run"],
         when=lambda c: ALWAYS(c) and _gate(c) and _browser_ok(c) and _safe(c),
         cwd=_project_dir, creds=("app",), env=_selection, untrusted=True, phase="run"),
    Step("collapse", "Keep only the final attempt of re-run tests in the report",
         [PYTHON, "-m", "scripts.collapse_junit_reruns", "reports/junit.xml"],
         when=lambda c: ALWAYS(c) and _gate(c), cwd=_project_dir, phase="run"),
    Step("probe", "Check the application is up",
         [PYTHON, "-m", "scripts.app_probe", "--report", "reports/app_probe.json"],
         when=lambda c: ALWAYS(c) and _gate(c) and c.out("e2e", "exit_code") == "1",
         allow_failure=True, cwd=_project_dir, phase="run"),
    Step("retry", "Retry failed tests once", [PYTHON, "-m", STEP4, "retry"],
         when=lambda c: (ALWAYS(c) and _gate(c) and c.out("e2e", "exit_code") == "1"
                         and c.out("probe", "available") != "false" and _browser_ok(c)
                         and _safe(c)),
         cwd=_project_dir, creds=("app",), untrusted=True,
         env=lambda c: {"MAX_RETRIED_TESTS": "100", **_selection(c)}, phase="run"),
    Step("mark", "Mark what the run learned about each test",
         [PYTHON, "-m", "scripts.finalise_junit", "reports/junit.xml", "--retry",
          "reports/junit-retry.xml", "--app-probe", "reports/app_probe.json"],
         when=lambda c: ALWAYS(c) and _gate(c), cwd=_project_dir, phase="run"),
    # Between: the Allure history cache (the pipeline file's).
    Step("allure_history", "Restore Allure history from the results store",
         [PYTHON, "-m", STEP4, "allure-history"],
         when=lambda c: ALWAYS(c) and c.on_main, phase="report"),
    Step("allure", "Generate the Allure report",
         lambda c: [PYTHON, "-m", STEP4, "allure", "--artifact",
                    f"{_pipelines()['agent4_report']['artifact_prefix']}{_run_id(c)}"],
         when=ALWAYS, phase="report"),
    # Between: the report artifact (the pipeline file's).
    Step("summary", "Write test summary to Agent 4's run page", [PYTHON, "-m", "scripts.run_summary"],
         when=ALWAYS, phase="summary",
         env=lambda c: {"SUMMARY_REPORTS": _summary_reports(c),
                        "E2E_UNIT_GATE": c.var("QA_FRAMEWORK_SELF"), "E2E_EVENT": c.event,
                        "E2E_DETECTOR": c.out("changes", "inventory"),
                        "E2E_DETECTOR_OUTCOME": c.outcome("changes"),
                        "E2E_PR_VERDICT": c.out("pr_changes", "e2e"),
                        "E2E_SAFETY": c.outcome("safety"), "E2E_SETUP": c.outcome("browser")}),
    # Between: the tracker's settings (the verdict may raise defects).
    Step("verdict", "Decide the E2E result",
         lambda c: [PYTHON, "-m", "scripts.finalise_junit", "--verdict", "reports/junit.xml",
                    "--exit-code", c.out("e2e", "exit_code"), "--expected-failures"],
         when=lambda c: ALWAYS(c) and _gate(c) and c.outcome("e2e") != "skipped",
         cwd=_project_dir, phase="verdict"),
], exports={
    # the jobs after this one (Agent 5, the triage) and the pipeline file's own steps
    "e2e": lambda c: c.out("pr_changes", "e2e"),
    "push_e2e": lambda c: c.out("changes", "inventory"),
    "browser_due": lambda c: "true" if _gate(c) else "false",
    # The logins reach the job only for a browser run that can follow: the
    # code checked, the browser installed (set by the `selftest` phase).
    "logins": lambda c: "true" if _gate(c) and _safe(c) and _browser_ok(c) else "false",
    "upload": lambda c: "true" if (not _push(c) or c.out("changes", "inventory") != "false")
              else "false",
})


def _workspace(c: Ctx) -> str:
    from core import ci_env
    return c.input("workspace") if c.planning else (ci_env.workspace() or str(Path.cwd()))


AGENT5 = Job("agent5", "Agent 5: report a pull request's test results to its story", [
    Step("agent5", "Run Agent 5 (Reporter)",
         [PYTHON, "-m", "agents.agent5_reporter", "--reports-dir", "reports/"],
         cwd=_project_dir, creds=("llm", "run"),
         env=lambda c: {**LIGHT(c), "PR_NUMBER": c.pr()}),
])


TRIAGE = Job("agent4-triage", "Agent 4: defects for failures on main, and selector heals", [
    Step("heal_plan", "Find failures a changed selector may explain",
         [PYTHON, "-m", "scripts.heal_selectors", "--reports-dir", "reports", "--plan"],
         allow_failure=True, phase="plan"),
    # Between: the agents' identity and the application's logins, when a heal
    # is needed; the tracker's settings (the pipeline file's).
    Step("browser", "Install Playwright browsers",
         lambda c: ["bash", f"{c.var('QA_FRAMEWORK_ROOT')}/scripts/install_browser.sh",
                    "chromium"],
         when=lambda c: (SUCCESS(c) and c.out("heal_plan", "needed") == "true"
                         and c.var("QA_IN_IMAGE") != "true"), phase="triage"),
    Step("heal", "Heal changed selectors",
         lambda c: [PYTHON, "-m", "scripts.heal_selectors", "--reports-dir", "reports",
                    "--run-url", _run_url(c)],
         when=lambda c: SUCCESS(c) and c.out("heal_plan", "needed") == "true",
         allow_failure=True, creds=("llm", "agent", "app"),
         env=lambda c: {**LIGHT(c), "CI": "true"}, phase="triage"),
    Step("triage", "Triage the run",
         lambda c: [PYTHON, "-m", "scripts.triage_failures", "--reports-dir", "reports",
                    "--run-url", _run_url(c)], phase="triage"),
], exports={"heal": lambda c: "true" if c.out("heal_plan", "needed") == "true" else "false"})


JOBS = {job.name: job for job in (AGENT1, AGENT2, AGENT3, AGENT2_FIX, STORY_DONE, COVERAGE,
                                  RAISE_DEFECTS, DEPLOYMENT, DELETE_ISSUES, REVERT_WRITES,
                                  SWEEPER, PIPELINE_HEALTH, ARTIFACT_CLEANUP, SETUP,
                                  INVENTORY_DRAFT, INVENTORY_HEALTH, AGENT4_TEST, AGENT5,
                                  TRIAGE)}


# ── Agent 0: impact analysis ──────────────────────────────────────

def _impact_enabled(c: Ctx) -> str:
    if c.planning:
        return c.input("enabled") or "true"
    from core.impact_settings import impact_settings
    return str(impact_settings()["enabled"]).lower()


AGENT0_GATE = Job("agent0-gate", "Agent 0: is it enabled (agents.agent0_impact.enabled)?", [
    Step("read", "Read agents.agent0_impact.enabled", None, do=lambda c: 0),
], exports={"enabled": _impact_enabled})

DRIFT_ARTIFACT = "inventory-drift-report"


def _agent0_scan(c: Ctx) -> list:
    dry = _dry(c)
    snap = ["--uncovered-snapshot", DRIFT] if c.exists(DRIFT) else []
    if c.input("story_key"):
        force = ["--force"] if c.input("force") == "true" else []
        return [PYTHON, "-m", "agents.agent0_impact", "--story", c.input("story_key"), *dry,
                *force, *snap]
    return [PYTHON, "-m", "agents.agent0_impact", "--scan", *dry, *snap]


AGENT0_SCAN = Job("agent0-scan", "Agent 0: analyse change stories, hand over, start Agent 1", [
    # The nightly drift report another run kept, when the host can fetch it:
    # the scan then knows which elements were found missing.
    Step("fetch", "Fetch the latest nightly drift report",
         [PYTHON, "-m", "scripts.qa_job", "--fetch-artifact", DRIFT_ARTIFACT, "drift.json",
          "--to", DRIFT], allow_failure=True, creds=("run",), dirs=("reports",)),
    Step("agent0", "Run Agent 0", _agent0_scan, creds=("llm", "agent"), env=AGENT2_MODEL),
    Step("handoff", "Start Agent 1 when a story waits for it",
         [PYTHON, "-m", "scripts.start_agent", "--agent", "agent1_analyst"],
         when=lambda c: ALWAYS(c) and _not_dry(c), allow_failure=True, creds=("run",)),
])

AGENT0_RECONCILE = Job("agent0-reconcile", "Agent 0: settle stories labelled impact-applied", [
    Step("reconcile", "Settle stories labelled impact-applied",
         lambda c: [PYTHON, "-m", "scripts.impact_reconcile", *_dry(c),
                    *(["--story", c.input("story_key")] if c.input("story_key") else [])],
         creds=("agent",)),
])

AGENT0_CODE_CHANGE = Job("agent0-code-change", "Agent 0: the impact of a pull request's code", [
    # From the base branch's checkout (base/), never the pull request's (head/).
    Step("analyse", "Analyse and comment",
         lambda c: [PYTHON, "-m", "agents.agent0_impact", "--code-change", "--base", ".",
                    "--head", "../head", "--pr", c.pr()],
         cwd=lambda c: "base", creds=("agent",)),
])


def _refuse_story_in_drift(c: Ctx) -> int:
    from core import ci_env
    print(ci_env.annotation("error", f"story_key '{c.input('story_key')}' cannot be used with "
                            "mode = drift: the drift job analyses the inventory, not a story. "
                            "Run again with story_key blank, or with mode = scan to analyse "
                            "that story."))
    return 1


def _from_report_run(c: Ctx) -> bool:
    """Inventory Health handed its report over (it was fetched before)."""
    return bool(c.input("drift_report_run"))


AGENT0_DRIFT = Job("agent0-drift", "Agent 0: the impact of the inventory's drift", [
    Step("refuse", "Refuse a story key in drift mode", None, when=lambda c: bool(c.input("story_key")),
         do=_refuse_story_in_drift, phase="guard"),
    # Between: the report Inventory Health kept (an artifact), the logins and
    # the tracker's settings (the pipeline file's).
    Step("browser", "Install the browser (a run by hand checks the inventory itself)",
         lambda c: ["bash", f"{c.var('QA_FRAMEWORK_ROOT')}/scripts/install_browser.sh", "chromium"],
         when=lambda c: (SUCCESS(c) and not _from_report_run(c)
                         and c.var("QA_IN_IMAGE") != "true"), phase="drift"),
    Step("check", "Check the inventory",
         [PYTHON, "-m", "scripts.check_inventory_staleness", "--compare", "--json", DRIFT],
         when=lambda c: SUCCESS(c) and not _from_report_run(c), allow_failure=True,
         creds=("app",), dirs=("reports",), phase="drift"),
    Step("analyse", "Analyse the drift",
         lambda c: [PYTHON, "-m", "agents.agent0_impact", "--drift-report", DRIFT, *_dry(c)],
         when=lambda c: SUCCESS(c) and c.exists(DRIFT), creds=("llm", "agent"), phase="drift"),
    Step("propose", "Propose the inventory update as a pull request",
         lambda c: [PYTHON, "-m", "scripts.propose_inventory_update", "--drift-report", DRIFT,
                    *_dry(c)],
         when=lambda c: ALWAYS(c) and c.exists(DRIFT), creds=("agent",), phase="drift"),
], exports={"keep": lambda c: "false" if _from_report_run(c) else "true"})


# ── Reports: the results store and the site ──────────────────────

def _publish(c: Ctx) -> bool:
    """Something to publish: a run by hand, or new runs recorded."""
    return c.event == "manual" or c.out("record", "recorded") != "0"


REPORTS = Job("reports", "Reports: record the runs, build and keep the site", [
    Step("store", "Open the results store", [PYTHON, "-m", "scripts.reports_store", "open",
                                             "--store", "store"],
         creds=("agent",), phase="store"),
    Step("record", "Record new runs", [PYTHON, "-m", "scripts.record_results", "--store", "store"],
         creds=("agent",), phase="store"),
    Step("allure", "Take the latest run's Allure report",
         [PYTHON, "-m", "scripts.reports_store", "take-allure", "--store", "store",
          "--site", "site"], when=lambda c: SUCCESS(c) and _publish(c), creds=("run",),
         phase="store"),
    # Between: whether and where the site is published (the pipeline file's).
    Step("build", "Build the site",
         lambda c: [PYTHON, "-m", "scripts.build_site", "--store", "store", "--out", "site",
                    "--site-url", c.var("SITE_URL"), "--sprint-summary",
                    "force" if c.input("sprint_summary") == "true" else "auto"],
         when=lambda c: SUCCESS(c) and _publish(c), phase="site"),
    Step("keep", "Keep a copy of the pages on the store",
         [PYTHON, "-m", "scripts.reports_store", "keep-pages", "--store", "store", "--site", "site"],
         when=lambda c: SUCCESS(c) and _publish(c), phase="site"),
    Step("save", "Save the results store",
         [PYTHON, "-m", "scripts.reports_store", "save", "--store", "store"],
         when=lambda c: SUCCESS(c) and _publish(c), creds=("agent",), phase="site"),
], exports={"publish": lambda c: "true" if _publish(c) else "false",
            "recorded": lambda c: c.out("record", "recorded") or "0"})


JOBS.update({job.name: job for job in (AGENT0_GATE, AGENT0_SCAN, AGENT0_RECONCILE,
                                       AGENT0_CODE_CHANGE, AGENT0_DRIFT, REPORTS)})


def fetch_artifact(argv: list) -> int:
    """`--fetch-artifact NAME FILE --to PATH`: FILE of the newest artifact NAME
    any run kept, through the repository host (get_latest_artifact_file)."""
    ap = argparse.ArgumentParser(prog="qa job --fetch-artifact")
    ap.add_argument("name")
    ap.add_argument("filename")
    ap.add_argument("--to", required=True)
    args = ap.parse_args(argv)
    from integrations.repo_host import get_repo_host
    from integrations.tracker import capability
    fetch = capability(get_repo_host(), "get_latest_artifact_file")
    data = fetch(args.name, args.filename) if fetch else None
    if data is None:
        print(f"No {args.filename} from an artifact {args.name!r} "
              + ("(none kept, or expired)." if fetch else "(the host cannot fetch one)."))
        return 0
    target = Path(args.to)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    print(f"{args.to}: {len(data)} bytes from the latest {args.name!r}.")
    return 0


# ── starting another pipeline (the repository host's dispatch) ────

def start_pipeline(argv: list) -> int:
    """`--start-pipeline NAME [--ref REF] [--input k=v ...] [--if-agent0-enabled]`:
    start the pipeline NAME through the repository host
    (RepoHost.dispatch_workflow)."""
    ap = argparse.ArgumentParser(prog="qa job --start-pipeline")
    ap.add_argument("name")
    ap.add_argument("--ref", default="main")
    ap.add_argument("--input", action="append")
    ap.add_argument("--if-agent0-enabled", action="store_true",
                    help="only when agents.agent0_impact.enabled (else say so, start nothing)")
    args = ap.parse_args(argv)
    if args.if_agent0_enabled:
        from core.impact_settings import impact_settings
        if not impact_settings()["enabled"]:
            print("Agent 0 is off (agents.agent0_impact.enabled): the report is kept, "
                  "not analysed.")
            return 0
    from integrations.repo_host import get_repo_host
    from integrations.tracker import capability
    host = get_repo_host()
    dispatch = capability(host, "dispatch_workflow")
    if dispatch is None:
        print(f"the repository host cannot start {args.name}: nothing started", file=sys.stderr)
        return 1
    dispatch(args.name, args.ref, _pairs(args.input, "--input"))
    print(f"{args.name} started on {args.ref}.")
    return 0


# ── the command ───────────────────────────────────────────────────

def _pairs(items: list, what: str) -> dict:
    out = {}
    for item in items or []:
        if "=" not in item:
            raise SystemExit(f"{what} {item!r}: expected name=value")
        k, v = item.split("=", 1)
        out[k] = v
    return out


def _assumed(items: list) -> dict:
    """--assume step=failure, --assume step.name=value (an output)."""
    assume: dict = {}
    for k, v in _pairs(items, "--assume").items():
        step, _, name = k.partition(".")
        entry = assume.setdefault(step, {"outcome": "success", "outputs": {}})
        if name:
            entry["outputs"][name] = v
        else:
            entry["outcome"] = v
    return assume


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--start-pipeline"]:
        return start_pipeline(argv[1:])
    if argv[:1] == ["--fetch-artifact"]:
        return fetch_artifact(argv[1:])
    ap = argparse.ArgumentParser(prog="qa job", description=__doc__.split("\n")[0])
    ap.add_argument("name", nargs="?", help="the job (--list: the jobs)")
    ap.add_argument("--phase", help="run one phase of a job in phases")
    ap.add_argument("--list", action="store_true", help="the jobs and their phases")
    ap.add_argument("--plan", action="store_true",
                    help="print the steps the job would run, run none")
    ap.add_argument("--event", default="manual", help="--plan: what starts the run")
    ap.add_argument("--branch", default="main", help="--plan: the branch")
    ap.add_argument("--input", action="append", help="--plan: an input, name=value")
    ap.add_argument("--assume", action="append",
                    help="--plan: an earlier step's result: step=failure or step.output=value")
    ap.add_argument("--names-to-drop", action="store_true",
                    help="print the variables this environment holds that a step of the job "
                         "(or --phase) running the pull request's code must not be beside - for "
                         "a pipeline that starts it with `env -u`")
    args = ap.parse_args(argv)
    if args.list or not args.name:
        for job in JOBS.values():
            phases = f" (phases: {', '.join(job.phases)})" if len(job.phases) > 1 else ""
            print(f"{job.name}: {job.what}{phases}")
        return 0 if args.list else 2
    job = JOBS.get(args.name)
    if job is None:
        print(f"qa job: no job {args.name!r} (qa job --list)", file=sys.stderr)
        return 2
    if args.names_to_drop:
        import os
        names, unread = set(), set()
        for step in job.steps:
            if args.phase in (None, step.phase):
                for n in job_runner.untrusted_exposure(step, dict(os.environ)):
                    (names if n.isidentifier() else unread).add(n)
        # Only variable names reach the pipeline's `env -u`: a note such as
        # "(the tracker's variables could not be read)" would become words of
        # that command line. It goes to stderr; the runner then refuses the
        # step itself with its own annotation (fail closed).
        for note in sorted(unread):
            print(f"qa job: {note}", file=sys.stderr)
        print("\n".join(sorted(names)))
        return 0
    if args.plan:
        for step_id, step_argv in job_runner.plan(
                job, args.event, _pairs(args.input, "--input"), args.branch,
                _assumed(args.assume), args.phase):
            print(f"{step_id}: {job_runner.show(step_argv) if step_argv else '(no command)'}")
        return 0
    return job_runner.run(job, args.phase)


if __name__ == "__main__":
    sys.exit(main())
