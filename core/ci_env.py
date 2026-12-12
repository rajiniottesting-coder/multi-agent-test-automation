"""Facts about the CI run, whatever the CI system runs it.

The framework's Python code reads the run it is part of - its id and link,
the commit, the pull request, the workspace - and hands values to the
pipeline's later steps (outputs, environment, a job summary). Every CI system
names these differently, so nothing outside this module reads a CI system's
own variables: the build fails when something does
(tests/unit/test_repo_host_abstraction.py).

    system()              github | gitlab | azure | jenkins | local
    in_ci()               True inside any of the four
    run_id(), run_attempt(), run_number(), run_url(), workflow(), job()
    commit_sha(), repository(), branch(), pr_head_branch(), pull_request_number()
    workspace(), event()  (event: GitHub's event payload; {} elsewhere)
    event_name()          what started the run, the same word on every system
    neutral_event(raw, system)   a system's own word for it, as that word
    inputs(), payload()   a run's inputs (by hand) and payload (a tracker rule's)
    review_request()      a review asking for changes, or a /fix comment
    pr_merged()           whether the closed pull request was merged
    set_outputs({name: value})   a step's outputs for later steps
    export_env({name: value})    environment variables for later steps
    add_summary(markdown)        the job summary

GitHub Actions is what this repository's workflows run on. The GitLab CI,
Azure Pipelines and Jenkins columns map each fact to that system's documented
predefined variable; they are unit-tested, not yet run on those systems
(docs/KNOWN_LIMITATIONS.md, L73). Where a system has no channel for outputs or
environment (GitLab, Jenkins), the values go to the dotenv file named by
QA_OUTPUT_FILE / QA_ENV_FILE, which the pipeline then reads (GitLab:
`artifacts: reports: dotenv`); without one they are printed to the log.

Inside `qa job` (scripts/qa_job.py) each step's outputs and environment go to
the files the job names (QA_STEP_OUTPUT_FILE / QA_STEP_ENV_FILE) on every
system: the job reads them for its later steps, and hands on to the CI system
only what the pipeline itself reads.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

# fact -> {system: variable}. A fact a system does not define is absent.
_VARS = {
    "run_id": {"github": "GITHUB_RUN_ID", "gitlab": "CI_PIPELINE_ID", "azure": "BUILD_BUILDID",
               "jenkins": "BUILD_ID"},
    # Which attempt of the run this is: a re-run keeps run_id (GitLab: a
    # retried job is a new job). Jenkins builds anew, so it has none.
    "run_attempt": {"github": "GITHUB_RUN_ATTEMPT", "gitlab": "CI_JOB_ID",
                    "azure": "SYSTEM_JOBATTEMPT"},
    "run_number": {"github": "GITHUB_RUN_NUMBER", "gitlab": "CI_PIPELINE_IID",
                   "azure": "BUILD_BUILDNUMBER", "jenkins": "BUILD_NUMBER"},
    "run_url": {"gitlab": "CI_PIPELINE_URL", "jenkins": "BUILD_URL"},
    "workflow": {"github": "GITHUB_WORKFLOW", "gitlab": "CI_PIPELINE_NAME",
                 "azure": "BUILD_DEFINITIONNAME", "jenkins": "JOB_NAME"},
    "job": {"github": "GITHUB_JOB", "gitlab": "CI_JOB_NAME", "azure": "AGENT_JOBNAME",
            "jenkins": "STAGE_NAME"},
    "commit_sha": {"github": "GITHUB_SHA", "gitlab": "CI_COMMIT_SHA",
                   "azure": "BUILD_SOURCEVERSION", "jenkins": "GIT_COMMIT"},
    "repository": {"github": "GITHUB_REPOSITORY", "gitlab": "CI_PROJECT_PATH",
                   "azure": "BUILD_REPOSITORY_NAME"},
    "branch": {"github": "GITHUB_REF_NAME", "gitlab": "CI_COMMIT_REF_NAME",
               "azure": "BUILD_SOURCEBRANCHNAME", "jenkins": "BRANCH_NAME"},
    "pr_head_branch": {"github": "GITHUB_HEAD_REF",
                       "gitlab": "CI_MERGE_REQUEST_SOURCE_BRANCH_NAME",
                       "azure": "SYSTEM_PULLREQUEST_SOURCEBRANCH", "jenkins": "CHANGE_BRANCH"},
    "pull_request": {"gitlab": "CI_MERGE_REQUEST_IID",
                     "azure": "SYSTEM_PULLREQUEST_PULLREQUESTID", "jenkins": "CHANGE_ID"},
    "workspace": {"github": "GITHUB_WORKSPACE", "gitlab": "CI_PROJECT_DIR",
                  "azure": "BUILD_SOURCESDIRECTORY", "jenkins": "WORKSPACE"},
    # The commit the branch pointed at before this push (GitHub: the event's
    # `before`). Azure defines none.
    "before_sha": {"gitlab": "CI_COMMIT_BEFORE_SHA", "jenkins": "GIT_PREVIOUS_COMMIT"},
}


# GitHub Actions' own run variables: a step that receives one of them (a
# container given GITHUB_OUTPUT, say) runs for GitHub Actions even without
# GITHUB_ACTIONS - as the framework read them before this module.
_GITHUB_RUN_VARS = ("GITHUB_RUN_ID", "GITHUB_SHA", "GITHUB_OUTPUT", "GITHUB_ENV",
                    "GITHUB_STEP_SUMMARY", "GITHUB_EVENT_PATH")


def system() -> str:
    """Which CI system runs this process, from the variable each always sets."""
    env = os.environ
    if env.get("GITHUB_ACTIONS") == "true":
        return "github"
    if env.get("GITLAB_CI") == "true":
        return "gitlab"
    if (env.get("TF_BUILD") or "").lower() == "true":
        return "azure"
    if env.get("JENKINS_URL"):
        return "jenkins"
    if any(env.get(name) for name in _GITHUB_RUN_VARS):
        return "github"
    return "local"


def in_ci() -> bool:
    return system() != "local"


_NAMES = {"github": "GitHub Actions", "gitlab": "GitLab CI", "azure": "Azure Pipelines",
          "jenkins": "Jenkins", "local": "local"}


def system_name() -> str:
    """The CI system's name for people (reports, summaries)."""
    return _NAMES.get(system(), system())


def _fact(name: str) -> str:
    var = _VARS[name].get(system())
    return (os.environ.get(var) or "").strip() if var else ""


def run_id() -> str:
    return _fact("run_id")


def run_attempt() -> str:
    return _fact("run_attempt")


def run_number() -> str:
    return _fact("run_number")


def workflow() -> str:
    return _fact("workflow")


def job() -> str:
    return _fact("job")


def commit_sha() -> str:
    return _fact("commit_sha")


def repository() -> str:
    """owner/name (GitHub), the project path (GitLab), the repository name (Azure)."""
    return _fact("repository")


def branch() -> str:
    return _fact("branch")


def workspace() -> str:
    return _fact("workspace")


def run_url() -> str:
    """The link to this run, or "" outside CI."""
    sys_ = system()
    env = os.environ
    if sys_ == "github":
        server = env.get("GITHUB_SERVER_URL") or "https://github.com"
        repo, rid = env.get("GITHUB_REPOSITORY"), env.get("GITHUB_RUN_ID")
        return f"{server}/{repo}/actions/runs/{rid}" if repo and rid else ""
    if sys_ == "azure":
        base = env.get("SYSTEM_TEAMFOUNDATIONCOLLECTIONURI") or ""
        project, rid = env.get("SYSTEM_TEAMPROJECT") or "", env.get("BUILD_BUILDID") or ""
        return (f"{base.rstrip('/')}/{project}/_build/results?buildId={rid}"
                if base and project and rid else "")
    return _fact("run_url")


def event() -> dict:
    """The event that started the run (GitHub's event payload), else {}."""
    path = os.environ.get("GITHUB_EVENT_PATH") if system() == "github" else None
    if not path:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def pull_request_number() -> int | None:
    """The pull/merge request this run is for, or None."""
    if system() == "github":
        ev = event()
        number = (ev.get("pull_request") or {}).get("number") or ev.get("number")
    else:
        number = _fact("pull_request")
    try:
        return int(number) if number else None
    except (TypeError, ValueError):
        return None


def before_sha() -> str:
    """The commit the pushed branch pointed at before this push, or "" when
    unknown (a new branch: all zeros, returned as "")."""
    sha = (event().get("before") or "") if system() == "github" else _fact("before_sha")
    sha = str(sha).strip()
    return "" if not sha or set(sha) == {"0"} else sha


# What started the run -> the framework's word for it. The same words on every
# system, so a job's conditions (scripts/qa_job.py) name no CI system.
_EVENTS = {
    "github": {"pull_request": "pull_request", "pull_request_target": "pull_request",
               "push": "push", "schedule": "schedule", "workflow_dispatch": "manual",
               "repository_dispatch": "dispatch", "pull_request_review": "review",
               "issue_comment": "comment", "pull_request_review_comment": "comment",
               "deployment_status": "deployment", "workflow_run": "pipeline"},
    "gitlab": {"merge_request_event": "pull_request", "push": "push", "schedule": "schedule",
               "web": "manual", "api": "dispatch", "trigger": "dispatch",
               "pipeline": "pipeline"},
    "azure": {"PullRequest": "pull_request", "IndividualCI": "push", "BatchedCI": "push",
              "Schedule": "schedule", "Manual": "manual", "ResourceTrigger": "pipeline"},
}
_EVENT_VARS = {"github": "GITHUB_EVENT_NAME", "gitlab": "CI_PIPELINE_SOURCE",
               "azure": "BUILD_REASON"}


def neutral_event(raw, system_: str) -> str:
    """`raw`, a CI system's own word for what started a run, as the
    framework's word (_EVENTS) - for a repository-host adapter that lists
    runs, so no caller compares a CI system's word. Unknown words pass
    through; None stays ""."""
    raw = "" if raw is None else str(raw).strip()
    return _EVENTS.get(system_, {}).get(raw, raw)


def event_name() -> str:
    """What started the run: pull_request, push, schedule, manual, dispatch,
    review, comment, deployment or pipeline; QA_EVENT when set (a system
    without its own, or a job started by hand); "" when unknown."""
    given = (os.environ.get("QA_EVENT") or "").strip()
    if given:
        return given
    sys_ = system()
    raw = (os.environ.get(_EVENT_VARS.get(sys_, "")) or "").strip() if sys_ in _EVENT_VARS else ""
    return neutral_event(raw, sys_)


def _scalar(v) -> str:
    return "true" if v is True else "false" if v is False else str(v)


_INPUT_PREFIX = "QA_INPUT_"


def inputs() -> dict:
    """The inputs of a run started by hand, as strings: GitHub's
    workflow_dispatch inputs; elsewhere each QA_INPUT_<NAME> variable (the name
    lower-cased)."""
    found: dict = {}
    if system() == "github":
        given = event().get("inputs")
        if isinstance(given, dict):
            found = {str(k): _scalar(v) for k, v in given.items()
                     if v is not None and not isinstance(v, (dict, list))}
    # QA_INPUT_, not QA_IN_: QA_IN_IMAGE is the framework's own flag (the
    # job runs in its image), never a run's input.
    for k, v in os.environ.items():
        if k.startswith(_INPUT_PREFIX) and len(k) > len(_INPUT_PREFIX):
            found[k[len(_INPUT_PREFIX):].lower()] = v
    return found


def payload() -> dict:
    """What a run started from outside (a tracker rule, a deployment) carries:
    GitHub's repository_dispatch client_payload; elsewhere the JSON object in
    QA_PAYLOAD_JSON. {} when none."""
    data = event().get("client_payload") if system() == "github" else None
    if data is None:
        try:
            data = json.loads(os.environ.get("QA_PAYLOAD_JSON") or "{}")
        except ValueError:
            data = {}
    return data if isinstance(data, dict) else {}


def pr_merged() -> str:
    """"true" / "false": whether the pull request whose closing started the
    run was merged; "" when the run is for none. GitHub: the event's
    pull_request.merged; elsewhere QA_INPUT_MERGED."""
    if system() == "github":
        pr = event().get("pull_request")
        if isinstance(pr, dict) and "merged" in pr:
            return "true" if pr.get("merged") else "false"
        return ""
    return (os.environ.get("QA_INPUT_MERGED") or "").strip().lower()


def review_request() -> dict:
    """A person's request on a pull request - a review asking for changes or
    a `/fix` comment: {"pr", "review_id", "comment_id", "text"}, each a
    string ("" when absent). GitHub: the pull_request_review / issue_comment
    event, else the inputs of a run by hand (pr_number, review_id,
    comment_id, text); elsewhere those inputs (QA_INPUT_<NAME>)."""
    ev = event() if system() == "github" else {}
    given = inputs()

    def first(*values) -> str:
        return next((str(v) for v in values if v not in (None, "", 0, False)), "")
    review, comment = ev.get("review") or {}, ev.get("comment") or {}
    return {"pr": first((ev.get("pull_request") or {}).get("number"),
                        (ev.get("issue") or {}).get("number"), given.get("pr_number")),
            "review_id": first(review.get("id"), given.get("review_id")),
            "comment_id": first(comment.get("id"), given.get("comment_id")),
            "text": first(review.get("body"), comment.get("body"), given.get("text"))}


def pr_head_branch() -> str:
    """The pull request's source branch, or "" when the run is for none."""
    return _fact("pr_head_branch")


# ── handing values to later steps ──────────────────────────────

def _append(path: str, lines: list[str]) -> bool:
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write("".join(line + "\n" for line in lines))
        return True
    except OSError:
        return False


def _single_line(value) -> str:
    return str(value).replace("\r", " ").replace("\n", " ")


# Files and variables through which a step's process changes what LATER
# steps get (outputs, environment, PATH, the summary) - per CI system, and the
# framework's own fallback. A step running the pull request's code gets none.
_WRITE_CHANNELS = {"github": ("GITHUB_ENV", "GITHUB_OUTPUT", "GITHUB_PATH",
                              "GITHUB_STEP_SUMMARY", "GITHUB_STATE")}


def write_channels() -> tuple:
    """The variables naming this CI system's (and the framework's) channels
    to later steps. Azure's are logging commands on stdout: none to remove."""
    return (*_WRITE_CHANNELS.get(system(), ()), "QA_OUTPUT_FILE")


def set_outputs(values: dict) -> None:
    """The step's outputs, for the pipeline's later steps. One line each."""
    if not values:
        return
    lines = [f"{k}={_single_line(v)}" for k, v in values.items()]
    if os.environ.get("QA_STEP_OUTPUT_FILE") and _append(os.environ["QA_STEP_OUTPUT_FILE"], lines):
        return
    sys_ = system()
    if sys_ == "github" and os.environ.get("GITHUB_OUTPUT"):
        if _append(os.environ["GITHUB_OUTPUT"], lines):
            return
    elif sys_ == "azure":
        for k, v in values.items():
            print(f"##vso[task.setvariable variable={k};isOutput=true]{_single_line(v)}")
        return
    elif os.environ.get("QA_OUTPUT_FILE") and _append(os.environ["QA_OUTPUT_FILE"], lines):
        return
    # Reached also when the system's channel could not be written: the values
    # then go to the log, where a person can still find them.
    if sys_ != "local":
        print("\n".join(lines))


def export_env(values: dict, secret: bool = False) -> bool:
    """Environment variables for the job's later steps. False when they could
    not be handed on. `secret`: the values are credentials - they never go to
    the log (where a channel is missing only their names are printed), and on
    Azure Pipelines they are set as secret variables."""
    if not values:
        return True
    lines = [f"{k}={_single_line(v)}" for k, v in values.items()]
    if os.environ.get("QA_STEP_ENV_FILE") and _append(os.environ["QA_STEP_ENV_FILE"], lines):
        return True
    sys_ = system()
    if sys_ == "github" and os.environ.get("GITHUB_ENV"):
        if _append(os.environ["GITHUB_ENV"], lines):
            return True
    elif sys_ == "azure":
        flag = ";issecret=true" if secret else ""
        for k, v in values.items():
            print(f"##vso[task.setvariable variable={k}{flag}]{_single_line(v)}")
        return True
    elif os.environ.get("QA_ENV_FILE") and _append(os.environ["QA_ENV_FILE"], lines):
        return True
    if secret:
        print("not handed on (no channel for the job's environment): " + ", ".join(values))
    elif sys_ != "local":
        print("\n".join(lines))
    return False


def add_summary(markdown: str) -> bool:
    """Add Markdown to the job's summary. False where the system has none (the
    caller has already logged what it says)."""
    if not markdown:
        return False
    sys_ = system()
    if sys_ == "github" and os.environ.get("GITHUB_STEP_SUMMARY"):
        return _append(os.environ["GITHUB_STEP_SUMMARY"], [markdown])
    if sys_ == "azure" and os.environ.get("AGENT_TEMPDIRECTORY"):
        path = Path(os.environ["AGENT_TEMPDIRECTORY"]) / f"qa-summary-{time.time_ns()}.md"
        if _append(str(path), [markdown]):
            print(f"##vso[task.uploadsummary]{path}")
            return True
    return False


# ── the log: annotations and folded groups ────────────────────

def annotation(level: str, message: str, file: str | None = None,
               line: int | None = None) -> str:
    """`message` as a log line the CI system shows as an annotation
    (`level`: error, warning or notice); a plain prefixed line elsewhere."""
    level = level if level in ("error", "warning", "notice") else "notice"
    message = _single_line(message)
    sys_ = system()
    if sys_ == "github":
        where = ",".join(p for p in ((f"file={file}" if file else ""),
                                     (f"line={line}" if line else "")) if p)
        return f"::{level}{' ' + where if where else ''}::{message}"
    if sys_ == "azure":
        kind = "error" if level == "error" else "warning"
        # Each property carries its own leading ";" - Azure's syntax is
        # ##vso[task.logissue type=..;sourcepath=..;linenumber=..]message.
        where = "".join(p for p in ((f";sourcepath={file}" if file else ""),
                                    (f";linenumber={line}" if line else "")))
        return (f"##vso[task.logissue type={kind}{where}]{message}" if level != "notice"
                else message)
    where = f"{file}:{line}: " if file and line else (f"{file}: " if file else "")
    return f"{level.upper()}: {where}{message}" if level != "notice" else f"{where}{message}"


def annotate(level: str, message: str, file: str | None = None, line: int | None = None) -> None:
    """Print annotation(...)."""
    print(annotation(level, message, file, line), flush=True)


def group_start(title: str) -> str:
    """The line that opens a folded section of the log."""
    sys_ = system()
    if sys_ == "github":
        return f"::group::{_single_line(title)}"
    if sys_ == "azure":
        return f"##[group]{_single_line(title)}"
    return f"--- {_single_line(title)}"


def group_end() -> str:
    sys_ = system()
    if sys_ == "github":
        return "::endgroup::"
    if sys_ == "azure":
        return "##[endgroup]"
    return "---"


def mask(value: str) -> None:
    """Keep `value` (a credential) out of the CI system's log from now on;
    nothing on a system without such a command."""
    value = _single_line(value).strip()
    if not value:
        return
    sys_ = system()
    if sys_ == "github":
        print(f"::add-mask::{value}", flush=True)
    elif sys_ == "azure":
        print(f"##vso[task.setsecret]{value}", flush=True)


def runner_os() -> str:
    """The operating system of the machine running the job."""
    import platform
    sys_ = system()
    name = (os.environ.get("RUNNER_OS") if sys_ == "github"
            else os.environ.get("AGENT_OS") if sys_ == "azure" else "")
    return (name or platform.system() or "").strip()


def untrusted_block(title: str, text: str) -> list[str]:
    """Lines that print `text` - generated or quoted, so not trusted - folded
    under `title`, where no line of it can act as a CI command: GitHub Actions
    stops reading commands while it prints (::stop-commands::); Azure
    Pipelines has no such switch, so its command prefixes are broken up."""
    import uuid
    sys_ = system()
    if sys_ == "github":
        token = uuid.uuid4().hex
        return [group_start(title), f"::stop-commands::{token}", text, f"::{token}::",
                group_end()]
    if sys_ == "azure":
        safe = "\n".join(("# #" + line.lstrip()[2:]) if line.lstrip().startswith("##") else line
                         for line in text.split("\n"))
        return [group_start(title), safe, group_end()]
    return [group_start(title), text, group_end()]


# ── the pipeline files' settings (scripts/setup.py) ────────────
# Where a CI system keeps a repository's pipeline files, and how a file reads
# a setting: (kind, NAME) with kind "secrets" or "vars". Only GitHub Actions
# names settings in its files this way; another system's pipeline reads none
# here, and the setup check says so.
_PIPELINE_FILES = {"github": (".github/workflows", "*.y*ml")}
_SETTING_REF = {"github": r"\$\{\{\s*(secrets|vars)\.([A-Za-z0-9_]+)\s*\}\}"}
_SETTING_ENV_REF = {"github": r"^\s*([A-Z][A-Z0-9_]*):\s*\$\{\{\s*(secrets|vars)\.([A-Za-z0-9_]+)"}
# The system's own token, which no project sets.
_OWN_TOKEN = {"github": "GITHUB_TOKEN"}


def pipeline_files(root, system_: str) -> list:
    """The pipeline files of the repository at `root` for `system_`, sorted;
    [] when the system keeps none there."""
    where = _PIPELINE_FILES.get(system_)
    if not where:
        return []
    folder = Path(root) / where[0]
    return sorted(folder.glob(where[1])) if folder.is_dir() else []


def setting_references(text: str, system_: str) -> tuple[list, list]:
    """([(kind, NAME)], [(ENV_NAME, kind, NAME)]) - every setting a pipeline
    file reads, and the environment variables set from one. The system's own
    token is left out."""
    import re
    ref, env_ref = _SETTING_REF.get(system_), _SETTING_ENV_REF.get(system_)
    own = _OWN_TOKEN.get(system_)
    if not ref:
        return [], []
    refs = [(k, n) for k, n in re.findall(ref, text) if n != own]
    envs = []
    for line in text.splitlines():
        m = re.match(env_ref, line)
        if m and m.group(3) != own:
            envs.append((m.group(1), m.group(2), m.group(3)))
    return refs, envs
