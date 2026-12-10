"""Facts about the CI run, whatever the CI system runs it.

The framework's Python code reads the run it is part of - its id and link,
the commit, the pull request, the workspace - and hands values to the
pipeline's later steps (outputs, environment, a job summary). Every CI system
names these differently, so nothing outside this module reads a CI system's
own variables: the build fails when something does
(tests/unit/test_repo_host_abstraction.py).

    system()              github | gitlab | azure | jenkins | local
    in_ci()               True inside any of the four
    run_id(), run_number(), run_url(), workflow(), job()
    commit_sha(), repository(), branch(), pr_head_branch(), pull_request_number()
    workspace(), event()  (event: GitHub's event payload; {} elsewhere)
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


def set_outputs(values: dict) -> None:
    """The step's outputs, for the pipeline's later steps. One line each."""
    if not values:
        return
    lines = [f"{k}={_single_line(v)}" for k, v in values.items()]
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
