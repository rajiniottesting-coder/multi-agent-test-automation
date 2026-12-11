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
         env=lambda c: {**_model(fallback=("LLM_MODEL_FALLBACK", "LLM_MODEL_LIGHT"),
                                 fallback_default="")(c),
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
         env=lambda c: {**_model(fallback=("LLM_MODEL_FALLBACK", "LLM_MODEL_LIGHT"),
                                 fallback_default="")(c),
                        "PR_NUMBER": c.input("pr_number")}),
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
    return {**_model(fallback=("LLM_MODEL_FALLBACK", "LLM_MODEL_LIGHT"), fallback_default="")(c),
            # the review's or comment's own text: data, never part of a command
            "REVIEW_FIX_TEXT": text}


AGENT2_FIX = Job("agent2-fix", "Agent 2: the fix a pull request's reviewer asked for", [
    Step("fix", "Run Agent 2 (review fix)", _review_fix, creds=("llm", "agent"),
         env=_review_fix_env),
])


JOBS = {job.name: job for job in (AGENT1, AGENT2, AGENT3, AGENT2_FIX)}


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
