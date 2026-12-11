"""The pipeline must depend on the RepoHost Protocol, not on GitHub.

A client on GitLab / Azure Repos / Bitbucket should write one adapter and change
one config line - never edit agents/. These tests pin that, including the two
failure modes that bit the tracker refactor:

  1. name-only conformance (signatures must match too)
  2. provider objects leaking through return values
"""
import inspect
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from integrations.repo_host import RepoHost, get_repo_host, register_adapter

ROOT = Path(__file__).resolve().parents[2]
CALLERS = sorted((ROOT / "agents").glob("agent*.py")) + sorted((ROOT / "agents" / "agent2").glob("*.py")) + [
    ROOT / "scripts" / "sweep_stalled_prs.py"]


def _params(func):
    return [p for p in inspect.signature(func).parameters if p != "self"]


# ── the contract ─────────────────────────────────────────────

def test_protocol_covers_every_operation_the_callers_use():
    used = set()
    for f in CALLERS:
        used |= set(re.findall(r"\b(?:gh|host)\.([a-z_]+)\(", f.read_text(encoding="utf-8")))
    declared = {m for m in dir(RepoHost) if not m.startswith("_")}
    missing = used - declared
    assert not missing, f"callers use these, but RepoHost does not declare them: {missing}"


def test_github_adapter_matches_the_protocol_signature_exactly():
    """Name-only conformance is not enough - parameter names and order are
    part of the contract wherever a caller uses keyword arguments."""
    from integrations.github_client import GitHubClient
    mismatches = []
    for member in (m for m in dir(RepoHost) if not m.startswith("_")):
        proto = getattr(RepoHost, member, None)
        impl = getattr(GitHubClient, member, None)
        assert impl is not None, f"GitHubClient is missing {member}"
        if not (callable(proto) and callable(impl)):
            continue
        if _params(proto) != _params(impl):
            mismatches.append(f"{member}: {_params(proto)} != {_params(impl)}")
    assert not mismatches, "GitHubClient drifts from RepoHost:\n  " + "\n  ".join(mismatches)


# ── no provider objects, no provider APIs ────────────────────

def test_callers_never_touch_pygithub():
    """A raw PyGithub call cannot be pointed at GitLab."""
    offenders = []
    for f in CALLERS:
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("#"):
                continue
            if re.search(r"\.repo\.|from github import|\bPyGithub\b|pr\.edit\(", line):
                offenders.append(f"{f.name}: {line.strip()[:70]}")
    assert not offenders, "PyGithub leaked into callers:\n" + "\n".join(offenders)


def test_callers_never_instantiate_a_concrete_host():
    offenders = [f.name for f in CALLERS if "GitHubClient()" in f.read_text(encoding="utf-8")]
    assert not offenders, f"these bypass the factory: {offenders}"


def test_pr_lookups_return_plain_dicts_not_provider_objects():
    """The regression that made a GitLab adapter impossible: agents read
    `.number` / `.head.ref` off a PyGithub PR."""
    from integrations.github_client import GitHubClient
    # Agent 2 is agent2_coder.py and its parts in agents/agent2/ (P1-10)
    src = "\n".join(p.read_text(encoding="utf-8") for p in
                    [ROOT / "agents" / "agent2_coder.py", *sorted((ROOT / "agents" / "agent2").glob("*.py"))])
    assert "existing_pr.number" not in src
    assert "existing_pr.head" not in src
    assert 'existing_pr["number"]' in src

    pr = MagicMock()
    pr.head.ref, pr.head.sha, pr.number = "auto/S-1-x", "abc123", 7
    pr.html_url, pr.title = "u", "t"
    gh = GitHubClient.__new__(GitHubClient)
    repo = MagicMock(); repo.get_pulls.return_value = [pr]
    with patch.object(GitHubClient, "repo", new_callable=lambda: property(lambda s: repo)):
        out = gh.find_open_pr_for_story("S-1")
    assert isinstance(out, dict)
    assert set(out) == {"number", "head_ref", "head_sha", "url", "title"}


# ── the factory ──────────────────────────────────────────────

def test_unknown_host_names_the_available_ones():
    with pytest.raises(ValueError, match="Unknown repo host"):
        get_repo_host("bitbucket", fresh=True)


def test_a_new_host_needs_no_caller_changes():
    class GitLabLikeHost:
        def __init__(self): self.branches, self.prs, self.comments = set(), {}, {}
        def create_branch(self, branch_name, from_branch="main"): self.branches.add(branch_name)
        def branch_exists(self, branch_name): return branch_name in self.branches
        def delete_branch(self, branch_name):
            self.branches.discard(branch_name); return True
        def create_or_update_file(self, path, content, commit_message, branch): pass
        def get_file_content(self, path, branch="main"): return ""
        def list_files_in_directory(self, path, branch="main"): return []
        def open_pull_request(self, title, body, head_branch, base_branch="main"):
            n = len(self.prs) + 1
            self.prs[n] = {"number": n, "head_ref": head_branch, "head_sha": "s",
                           "url": f"gitlab://mr/{n}", "title": title}
            return self.prs[n]["url"]
        def find_open_pr_for_story(self, story_id, branch_prefix="auto/"):
            want = f"{branch_prefix}{story_id}-"
            return next((p for p in self.prs.values() if p["head_ref"].startswith(want)), None)
        def list_open_prs(self, branch_prefix=""):
            return [p for p in self.prs.values() if p["head_ref"].startswith(branch_prefix)]
        def find_prs_for_story(self, story_id, branch_prefix="auto/"):
            want = f"{branch_prefix}{story_id}-"
            return [dict(p, state="open", merged=False, updated_at="")
                    for p in self.prs.values() if p["head_ref"].startswith(want)]
        def get_pr_metadata(self, pr_number): return self.prs[pr_number]
        def get_pr_changed_files(self, pr_number): return []
        def reopen_pull_request(self, pr_number): pass
        def close_pull_request(self, pr_number): pass
        def post_pr_comment(self, pr_number, body):
            self.comments.setdefault(pr_number, []).append(body)
        def get_pr_comments(self, pr_number): return self.comments.get(pr_number, [])
        def get_workflow_runs(self, workflow_file, branch, limit=20): return []
        def get_run_artifact_file(self, run_id, artifact_prefix, filename): return None
        def get_review_comments(self, pr_number, review_id=None): return []
        def reply_to_review_comment(self, pr_number, comment_id, body): pass
        def get_pr_reviews(self, pr_number): return []
        def get_pr_comment_records(self, pr_number): return []

    register_adapter("gitlab_like", GitLabLikeHost)
    host = get_repo_host("gitlab_like", fresh=True)
    assert isinstance(host, RepoHost)

    host.create_branch("auto/S-1-login")
    assert host.branch_exists("auto/S-1-login")
    url = host.open_pull_request("t", "b", "auto/S-1-login")
    assert url.startswith("gitlab://")
    found = host.find_open_pr_for_story("S-1")
    assert found["head_ref"] == "auto/S-1-login"
    host.post_pr_comment(found["number"], "review")
    assert host.get_pr_comments(found["number"]) == ["review"]

def test_a_project_in_a_folder_of_its_repository_keeps_project_relative_paths(monkeypatch):
    """P0-1: the project may sit in a folder of a repository (`qa/`, an
    example app). Every agent reads and writes project-relative paths; the
    adapter alone adds and strips the folder, and a pull request's files
    outside the project are left out of its changed files."""
    from types import SimpleNamespace
    from integrations import github_client as gc
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("GITHUB_REPO", "o/r")
    monkeypatch.setattr("config.paths.PROJECT_PATH_IN_REPO", "examples/shop")
    host = gc.GitHubClient()
    written, read = [], []
    files = [SimpleNamespace(filename="examples/shop/features/a.feature", status="added",
                             additions=1, deletions=0, patch="+x"),
             SimpleNamespace(filename="core/x.py", status="modified", additions=1,
                             deletions=0, patch="+y")]

    class Repo:
        def get_contents(self, path, ref):
            read.append(path)
            if path.endswith("/features"):
                return [SimpleNamespace(path="examples/shop/features/a.feature", type="file")]
            raise gc.GithubException(404, "missing", None)

        def create_file(self, path, **k):
            written.append(path)

        def get_pull(self, n):
            return SimpleNamespace(get_files=lambda: files, head=SimpleNamespace(ref="b"))
    host._repo = Repo()
    host.create_or_update_file("pages/x_page.py", "c", "m", "b")
    assert written == ["examples/shop/pages/x_page.py"]
    assert host.list_files_in_directory("features") == ["features/a.feature"]
    monkeypatch.setattr(host, "_read", lambda path, branch: read.append(path) or "content")
    changed = host.get_pr_changed_files(7)
    assert [f["filename"] for f in changed] == ["features/a.feature"]
    assert read[-1] == "examples/shop/features/a.feature"
    assert host._to_repo(".github/workflows/x.yml") == ".github/workflows/x.yml"
    monkeypatch.setattr("config.paths.PROJECT_PATH_IN_REPO", "")
    top = gc.GitHubClient()
    assert top._to_repo("pages/x.py") == "pages/x.py" and top._from_repo("core/x.py") == "core/x.py"


# ── no repository host or CI system named outside integrations/ and core/ci_env.py ──
# (a golden rule: another host or CI is an adapter and a mapping, not edits)

_PY = [p for folder in ("agents", "core", "scripts", "config") for p in sorted((ROOT / folder).rglob("*.py"))]
# A CI system's own variables (not an adapter's settings such as GITHUB_TOKEN /
# GITHUB_REPO, which only their adapter and its declared list name).
_CI_VAR = re.compile(r"^(GITHUB_(?!TOKEN$|REPO$)[A-Z_]+|RUNNER_[A-Z_]+|GITLAB_CI|CI_[A-Z_]+"
                     r"|BUILD_[A-Z_]+|SYSTEM_[A-Z_]+|AGENT_[A-Z_]+|TF_BUILD|JENKINS_URL)$")
_CI_COMMAND = re.compile(r"(^|\n)(::(error|warning|notice|group|endgroup|stop-commands)\b|##vso\[|##\[)")
_HOST_API = re.compile(r"api\.github\.com|gitlab\.com/api|dev\.azure\.com|api\.bitbucket\.org")


def _strings(path):
    import ast
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.lineno, node.value


def test_no_ci_variable_is_read_outside_ci_env():
    """Run id, commit, outputs, summaries: core.ci_env maps them for GitHub
    Actions, GitLab CI, Azure Pipelines and Jenkins. A GITHUB_RUN_ID read
    anywhere else is a fact another CI never gives (9 Dec 2026: 20 files)."""
    offenders = [f"{p.relative_to(ROOT)}:{line}: {value}" for p in _PY
                 if p.relative_to(ROOT).as_posix() != "core/ci_env.py"
                 for line, value in _strings(p) if _CI_VAR.match(value)]
    assert not offenders, "CI variables read outside core/ci_env.py:\n" + "\n".join(offenders)


def test_no_ci_log_command_is_written_outside_ci_env():
    """::error::, ::group::, ::stop-commands:: are GitHub Actions' syntax;
    Azure's is ##vso[...]. core.ci_env.annotate / group_start / untrusted_block
    write the running CI's own."""
    offenders = []
    for p in _PY:
        if p.relative_to(ROOT).as_posix() == "core/ci_env.py":
            continue
        for line, value in _strings(p):
            if _CI_COMMAND.search(value):
                offenders.append(f"{p.relative_to(ROOT)}:{line}: {value[:50]!r}")
    assert not offenders, "CI log commands written outside core/ci_env.py:\n" + "\n".join(offenders)


def test_no_host_api_is_called_outside_integrations():
    offenders = [f"{p.relative_to(ROOT)}:{line}" for p in _PY
                 for line, value in _strings(p) if _HOST_API.search(value)]
    assert not offenders, ("a repository host's API called outside integrations/:\n"
                           + "\n".join(offenders))


def test_agents_check_the_configured_adapters_variables():
    """The agents ask the adapters which variables they need: another tool's
    are other names (GITLAB_TOKEN, ...)."""
    offenders = [p.name for p in _PY if p.parts[-2] in ("agents", "agent2", "scripts")
                 and re.search(r"REQUIRED_(GITHUB|JIRA)_ENV_VARS", p.read_text(encoding="utf-8"))]
    assert not offenders, f"these name the built-in adapters' variables: {offenders}"


def test_a_registered_host_brings_its_variables_link_and_light_module(monkeypatch):
    import integrations.repo_host as rh
    monkeypatch.setattr(rh, "_ADAPTERS", dict(rh._ADAPTERS))
    monkeypatch.setattr(rh, "_REQUIRED_ENV", dict(rh._REQUIRED_ENV))
    monkeypatch.setattr(rh, "_PR_URLS", dict(rh._PR_URLS))
    monkeypatch.setattr(rh, "_LIGHT", dict(rh._LIGHT))
    rh.register_adapter("gitlab", MagicMock, required_env=["GITLAB_TOKEN", "GITLAB_PROJECT"],
                        pr_url=("GITLAB_PROJECT", "https://gitlab.example/{repo}/-/merge_requests/{number}"),
                        light_module="integrations.github_rest")
    monkeypatch.setenv("GITLAB_PROJECT", "team/app")
    assert rh.required_env("gitlab") == ["GITLAB_TOKEN", "GITLAB_PROJECT"]
    assert rh.pr_url(7, "gitlab") == "https://gitlab.example/team/app/-/merge_requests/7"
    assert rh.light("gitlab").__name__ == "integrations.github_rest"
    assert rh.light("nohost") is None and rh.pr_url(7, "nohost") is None
    from config import host_env_vars
    monkeypatch.setattr(rh, "_configured_type", lambda: "gitlab")
    assert host_env_vars() == ["GITLAB_TOKEN", "GITLAB_PROJECT"]


_CI_RUNS = {
    "github": {"GITHUB_ACTIONS": "true", "GITHUB_RUN_ID": "11", "GITHUB_RUN_NUMBER": "4",
               "GITHUB_SHA": "abc123", "GITHUB_REPOSITORY": "o/r", "GITHUB_REF_NAME": "main",
               "GITHUB_SERVER_URL": "https://github.com", "GITHUB_HEAD_REF": "auto/AB-1"},
    "gitlab": {"GITLAB_CI": "true", "CI_PIPELINE_ID": "11", "CI_PIPELINE_IID": "4",
               "CI_COMMIT_SHA": "abc123", "CI_PROJECT_PATH": "o/r", "CI_COMMIT_REF_NAME": "main",
               "CI_PIPELINE_URL": "https://gitlab.example/o/r/-/pipelines/11",
               "CI_MERGE_REQUEST_IID": "7", "CI_MERGE_REQUEST_SOURCE_BRANCH_NAME": "auto/AB-1"},
    "azure": {"TF_BUILD": "True", "BUILD_BUILDID": "11", "BUILD_BUILDNUMBER": "4",
              "BUILD_SOURCEVERSION": "abc123", "BUILD_REPOSITORY_NAME": "o/r",
              "BUILD_SOURCEBRANCHNAME": "main", "SYSTEM_TEAMFOUNDATIONCOLLECTIONURI": "https://dev.example/org/",
              "SYSTEM_TEAMPROJECT": "p", "SYSTEM_PULLREQUEST_PULLREQUESTID": "7",
              "SYSTEM_PULLREQUEST_SOURCEBRANCH": "auto/AB-1"},
    "jenkins": {"JENKINS_URL": "https://ci.example/", "BUILD_ID": "11", "BUILD_NUMBER": "4",
                "GIT_COMMIT": "abc123", "BRANCH_NAME": "main", "BUILD_URL": "https://ci.example/job/x/11/",
                "CHANGE_ID": "7", "CHANGE_BRANCH": "auto/AB-1"},
}


@pytest.fixture
def no_ci(monkeypatch):
    import os
    for name in list(os.environ):
        if _CI_VAR.match(name) or name in ("GITHUB_ACTIONS", "QA_OUTPUT_FILE", "QA_ENV_FILE"):
            monkeypatch.delenv(name, raising=False)
    return monkeypatch


@pytest.mark.parametrize("ci", sorted(_CI_RUNS))
def test_every_ci_gives_the_same_facts(no_ci, ci):
    from core import ci_env
    for k, v in _CI_RUNS[ci].items():
        no_ci.setenv(k, v)
    assert ci_env.system() == ci and ci_env.in_ci()
    assert (ci_env.run_id(), ci_env.run_number(), ci_env.commit_sha()) == ("11", "4", "abc123")
    assert ci_env.branch() == "main" and ci_env.pr_head_branch() == "auto/AB-1"
    assert ci_env.run_url() == {"github": "https://github.com/o/r/actions/runs/11",
                                "gitlab": "https://gitlab.example/o/r/-/pipelines/11",
                                "azure": "https://dev.example/org/p/_build/results?buildId=11",
                                "jenkins": "https://ci.example/job/x/11/"}[ci]
    if ci != "github":                       # GitHub's comes from the event payload
        assert ci_env.pull_request_number() == 7


def test_outputs_and_annotations_in_each_ci(no_ci, tmp_path, capsys):
    from core import ci_env
    assert ci_env.system() == "local" and ci_env.run_url() == ""
    ci_env.set_outputs({"a": "1"})
    ci_env.annotate("warning", "careful")
    assert capsys.readouterr().out == "WARNING: careful\n"           # local: nothing but the log

    out = tmp_path / "out"
    no_ci.setenv("GITHUB_ACTIONS", "true")
    no_ci.setenv("GITHUB_OUTPUT", str(out))
    ci_env.set_outputs({"a": "1", "b": "two\nlines"})
    assert out.read_text() == "a=1\nb=two lines\n"
    assert ci_env.annotation("error", "x", file="f.py", line=2) == "::error file=f.py,line=2::x"
    no_ci.delenv("GITHUB_ACTIONS")
    no_ci.delenv("GITHUB_OUTPUT")

    no_ci.setenv("TF_BUILD", "True")
    ci_env.set_outputs({"a": "1"})
    assert capsys.readouterr().out == "##vso[task.setvariable variable=a;isOutput=true]1\n"
    assert ci_env.annotation("warning", "x") == "##vso[task.logissue type=warning]x"
    block = ci_env.untrusted_block("t", "##vso[task.setvariable variable=x]evil")
    assert not any(line.startswith("##vso") for line in block[1].split("\n"))
    no_ci.delenv("TF_BUILD")

    dotenv = tmp_path / "out.env"
    no_ci.setenv("GITLAB_CI", "true")
    no_ci.setenv("QA_OUTPUT_FILE", str(dotenv))
    ci_env.set_outputs({"a": "1"})
    assert dotenv.read_text() == "a=1\n"


def test_github_untrusted_text_cannot_run_commands(no_ci):
    from core import ci_env
    no_ci.setenv("GITHUB_ACTIONS", "true")
    block = ci_env.untrusted_block("t", "::set-output name=x::y")
    token = block[1].split("::stop-commands::")[1]
    assert block[0] == "::group::t" and block[3] == f"::{token}::" and block[-1] == "::endgroup::"


# ── a pull request's files and labels: one command any CI calls ──

def test_pr_files_are_read_through_the_host_module(monkeypatch, capsys):
    from integrations import github_rest
    from scripts import pr_files
    monkeypatch.setattr(github_rest, "pr_files", lambda pr, include_removed=True:
                        ["examples/shop/pages/a.py", "README.md"] + ([] if not include_removed
                                                                     else ["gone.py"]))
    monkeypatch.setattr(github_rest, "pr_labels", lambda pr: ["run-all-tests", "x"])
    monkeypatch.setenv("QA_PROJECT_PATH", "examples/shop")
    assert pr_files.main(["--pr", "3"]) == 0
    assert capsys.readouterr().out.split() == ["examples/shop/pages/a.py", "README.md", "gone.py"]
    assert pr_files.main(["--pr", "3", "--without-removed", "--project"]) == 0
    assert capsys.readouterr().out.split() == ["pages/a.py"]
    assert pr_files.main(["--pr", "3", "--labels"]) == 0
    assert capsys.readouterr().out.strip() == "run-all-tests,x"

    def down(*a, **k):
        raise OSError("refused")
    monkeypatch.setattr(github_rest, "pr_files", down)
    assert pr_files.main(["--pr", "3"]) == 1                     # the caller then runs everything
    assert pr_files.project_relative(["a", "b/c"], "") == ["a", "b/c"]


def test_workflows_list_pull_request_files_through_the_command():
    """The pipeline calls `scripts.pr_files`, not the host's API, so another
    CI runs the same step (9 Dec 2026: four `gh api .../files` calls)."""
    offenders = [f"{p.name}: {line.strip()[:70]}"
                 for p in sorted((ROOT / ".github" / "workflows").glob("*.yml"))
                 for line in p.read_text(encoding="utf-8").splitlines()
                 if re.search(r"gh api\S* \S*pulls/\$\w+/files|issues/\$\w+/labels", line)]
    assert not offenders, "\n".join(offenders)


def test_agent4s_summary_is_a_command_not_workflow_script():
    """Its 280 lines of Python lived inside agent4_runner.yml; now any CI
    runs it as a step of `qa job agent4-test` with the same inputs."""
    import yaml
    from scripts.qa_job import JOBS
    wf = yaml.safe_load((ROOT / ".github/workflows/agent4_runner.yml").read_text(encoding="utf-8"))
    runs = [str(s.get("run") or "") for s in wf["jobs"]["test"]["steps"]]
    assert "python -m scripts.qa job agent4-test --phase summary" in runs
    assert any(s.run[2:] == ["scripts.run_summary"] for s in JOBS["agent4-test"].steps
               if isinstance(s.run, list))
    assert not any("PYEOF" in r for r in runs)


def test_the_pipeline_names_are_settings_that_match_the_workflows():
    """Agent 3, the sweeper, the health check, the Reports and the defect
    triage find the pipeline's runs by these names - settings, so another CI's
    pipeline names its own; here they must be the files and artifact that
    exist (9 Dec 2026: five copies of these names in code)."""
    from core.ops_settings import section
    p = section("pipelines")
    for name in p["files"].values():
        assert (ROOT / ".github" / "workflows" / name).is_file(), name
    agent4 = (ROOT / ".github" / "workflows" / p["files"]["agent4_run"]).read_text(encoding="utf-8")
    assert f"name: {p['agent4_report']['artifact_prefix']}${{{{ github.run_id }}}}" in agent4
    import agents.agent3_reviewer as a3
    import scripts.sweep_stalled_prs as sweep
    assert a3.RUNNER_WORKFLOW == p["files"]["agent4_run"]
    assert sweep.REQUIRED_WORKFLOWS == [p["files"]["agent3_review"], p["files"]["agent4_run"]]
    offenders = [f"{f.relative_to(ROOT)}:{line}" for f in _PY
                 if f.relative_to(ROOT).as_posix() != "core/ops_settings.py"
                 for line, value in _strings(f)
                 if value in p["files"].values() or value == p["agent4_report"]["artifact_prefix"]]
    assert not offenders, "pipeline names written outside the settings:\n" + "\n".join(offenders)


def test_agent4s_steps_are_commands_not_workflow_script():
    """L73: Agent 4's decisions - does a change need the browser tests, the
    safety check, the selection, the turn, the run, the retry, the Allure
    report - are scripts/agent4_steps.py commands, so another CI runs the same
    logic; the GitHub workflow keeps one command line per step."""
    import yaml
    wf = yaml.safe_load((ROOT / ".github/workflows/agent4_runner.yml").read_text(encoding="utf-8"))
    long = []
    for s in wf["jobs"]["test"]["steps"]:
        code = [l for l in str(s.get("run") or "").splitlines()
                if l.strip() and not l.strip().startswith("#")]
        if len(code) > 6 and s.get("name") != "Framework self-test (unit tests)":
            long.append(f"{s.get('name')}: {len(code)} lines")
    assert not long, long
    used = set(re.findall(r"agent4_steps (\w[\w-]*)",
                          (ROOT / ".github/workflows/agent4_runner.yml").read_text()))
    ci = (ROOT / "templates/ci/gitlab-ci.yml").read_text()
    used |= set(re.findall(r"agent4-step ([\w-]+)", ci))
    import contextlib
    import io
    from scripts import agent4_steps
    help_text = io.StringIO()
    with contextlib.redirect_stdout(help_text), contextlib.suppress(SystemExit):
        agent4_steps.main(["--help"])
    known = set(re.search(r"\{([\w,-]+)\}", help_text.getvalue()).group(1).split(","))
    assert used <= known and {"pr-changes", "safety", "run", "retry", "wait"} <= used


def test_ci_env_knows_the_commit_before_a_push(monkeypatch):
    from core import ci_env
    for k in ("GITHUB_ACTIONS", "GITLAB_CI", "TF_BUILD", "JENKINS_URL", "GITHUB_EVENT_PATH"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GITLAB_CI", "true")
    monkeypatch.setenv("CI_COMMIT_BEFORE_SHA", "abc")
    assert ci_env.before_sha() == "abc"
    monkeypatch.setenv("CI_COMMIT_BEFORE_SHA", "0" * 40)
    assert ci_env.before_sha() == ""                     # a new branch: unknown
