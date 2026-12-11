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
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.job_runner import ALWAYS, PYTHON, SUCCESS, Ctx, Job, Step  # noqa: E402,F401
from core import job_runner                                          # noqa: E402

# The model a job's agent uses when the project names none (as the workflows did).
DEFAULT_MODEL = "claude-opus-4-6"


def _first(c: Ctx, names: tuple, default: str) -> str:
    return next((c.var(n) for n in names if c.var(n)), default)


def _model(first=("LLM_MODEL",), fallback=("LLM_MODEL_FALLBACK", "LLM_MODEL"),
           fallback_default: str = DEFAULT_MODEL):
    """An agent's model routing, as its workflow step had it: LLM_MODEL is the
    first of `first` that is set, else the default; LLM_MODEL_FALLBACK the
    first of `fallback`, else `fallback_default`."""
    def env(c: Ctx) -> dict:
        return {"LLM_MODEL": _first(c, first, DEFAULT_MODEL),
                "LLM_MODEL_FALLBACK": _first(c, fallback, fallback_default)}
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


# ── Agent 2: the fix a pull request's reviewer asked for ──────────

def _review_fix(c: Ctx) -> list:
    asked = c.review()
    dry = ["--dry-run"] if c.input("dry_run") == "true" else []
    if not asked["review_id"] and not asked["comment_id"]:
        return [PYTHON, "-c", "import sys; from core import ci_env; sys.exit(ci_env.annotation("
                              "'error', 'Give a review id or a /fix comment id.'))"]
    which = (["--review-id", asked["review_id"]] if asked["review_id"]
             else ["--comment-id", asked["comment_id"]])
    return [PYTHON, "-m", "agents.agent2_review_fix", "--pr", asked["pr"], *which, *dry]


def _review_fix_env(c: Ctx) -> dict:
    text = c.review()["text"]
    return {**AGENT2_MODEL(c),
            # the review's or comment's own text: data, never part of a command
            "REVIEW_FIX_TEXT": text}


AGENT2_FIX = Job("agent2-fix", "Agent 2: the fix a pull request's reviewer asked for", [
    Step("fix", "Run Agent 2 (review fix)", _review_fix, creds=("llm", "agent"),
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

def _coverage(c: Ctx) -> list:
    args = []
    if c.input("stories"):
        args += ["--story", c.input("stories")]
    for flag in ("all", "force", "dry_run"):
        if c.input(flag) == "true":
            args.append("--" + flag.replace("_", "-"))
    if c.input("limit"):
        args += ["--limit", c.input("limit")]
    if not c.input("stories") and c.input("all") != "true":
        return [PYTHON, "-c", "import sys; from core import ci_env; sys.exit(ci_env.annotation("
                              "'error', \"Name the stories, or tick 'all'.\"))"]
    return [PYTHON, "-m", "agents.agent1_coverage", *args]


COVERAGE = Job("agent1-coverage", "Agent 1: the coverage map for existing test cases", [
    Step("map", "Map the stories", _coverage, creds=("llm",), env=LIGHT),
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
                     c.var("LLM_MODEL") or DEFAULT_MODEL))


PIPELINE_HEALTH = Job("health", "The pipeline health check and the tracker watch", [
    Step("health", "Run the health check",
         lambda c: [PYTHON, "-m", "scripts.pipeline_health_check", *_dry(c)],
         creds=("agent", "llm"),
         # it calls each model itself: no fallback (its workflow set none)
         env=lambda c: {"LLM_MODEL": _first(c, ("LLM_MODEL_LIGHT", "LLM_MODEL"), DEFAULT_MODEL),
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
    return [PYTHON, "-m", "scripts.qa_job", "--start-pipeline", "agent0_impact.yml",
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
    Step("probe", "Check the application is up",
         [PYTHON, "-m", "scripts.app_probe", "--report", PROBE],
         when=lambda c: ALWAYS(c) and c.out("verify", "code") != "0",
         env=lambda c: {"CI": "true"}, allow_failure=True, phase="check"),
    Step("retry", "Verify once more when the application is up", _second_reading,
         when=lambda c: ALWAYS(c) and c.out("verify", "code") != "0",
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


JOBS = {job.name: job for job in (AGENT1, AGENT2, AGENT3, AGENT2_FIX, STORY_DONE, COVERAGE,
                                  RAISE_DEFECTS, DEPLOYMENT, DELETE_ISSUES, REVERT_WRITES,
                                  SWEEPER, PIPELINE_HEALTH, ARTIFACT_CLEANUP, SETUP,
                                  INVENTORY_DRAFT, INVENTORY_HEALTH)}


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
    if args.plan:
        for step_id, step_argv in job_runner.plan(
                job, args.event, _pairs(args.input, "--input"), args.branch,
                _assumed(args.assume), args.phase):
            print(f"{step_id}: {job_runner.show(step_argv) if step_argv else '(no command)'}")
        return 0
    return job_runner.run(job, args.phase)


if __name__ == "__main__":
    sys.exit(main())
