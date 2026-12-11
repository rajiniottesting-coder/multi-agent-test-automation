"""A pull request that changes only what no test reads at runtime (prompts,
docs, Markdown) skips the browser run: the rule (core/test_runtime.py), the
workflow step that applies it and fails open, the steps and report that honour
it, and Agent 3 not reading such a unit-only green run as evidence.
"""

from unittest.mock import MagicMock, patch
import pytest
import yaml
from core.test_runtime import runs_app_tests


@pytest.mark.parametrize("paths, expected", [
    (["prompts/app_context/module.md"], False),                     # notes-only context update
    (["prompts/agent2_coder_generate.md", "docs/GUIDE.md", "README.md"], False),
    (["prompts/app_context/module.md", "app_inventory/app.json"], True),   # inventory is runtime
    (["features/sample.feature"], True),
    (["tests/step_defs/test_sample.py"], True),
    (["pages/sample_page.py"], True),
    (["config/config.yaml"], True),
    (["tests/conftest.py"], True),
    (["requirements.txt"], True),
    (["some/new/kind_of_file.bin"], True),                       # unknown: run
    ([], True), (["", "  "], True),                              # nothing listed: fail open
])
def test_runtime_rule(paths, expected):
    assert runs_app_tests(paths) is expected


def _agent4():
    from config.paths import PROJECT_ROOT
    return yaml.safe_load((PROJECT_ROOT / ".github" / "workflows" / "agent4_runner.yml")
                          .read_text(encoding="utf-8"))


def _detector_step():
    from core import job_runner as jr
    from scripts.qa_job import JOBS
    step = next(s for s in JOBS["agent4-test"].steps if s.id == "pr_changes")
    assert step.allow_failure and step.phase == "detect"
    assert [e for e in ("pull_request", "push", "schedule", "manual")
            if step.when(jr.Ctx(e, {}))] == ["pull_request"]
    return step


def _run_detector(monkeypatch, tmp_path, files) -> str:
    """Run the command the workflow's step runs (scripts/agent4_steps.py
    pr-changes) with the pull request's files faked: `files` is what the
    repository host lists, None when it could not be read."""
    from core import job_runner as jr
    step = _detector_step()
    assert jr.argv_of(step, jr.Ctx("pull_request", {"pr_number": "1"}, files={}))[2:] == \
        ["scripts.agent4_steps", "pr-changes", "--pr", "1"]
    from scripts import agent4_steps
    monkeypatch.setattr(agent4_steps, "pr_files", lambda pr, without_removed=False: files)
    out = tmp_path / "out"
    for k in ("TF_BUILD", "GITLAB_CI", "JENKINS_URL", "QA_OUTPUT_FILE", "QA_PROJECT_PATH"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    assert agent4_steps.main(["pr-changes", "--pr", "1"]) == 0
    return out.read_text()


@pytest.mark.parametrize("files, expected", [
    (["prompts/app_context/module.md"], "e2e=false"),
    (["prompts/app_context/module.md", "app_inventory/app.json"], "e2e=true"),
    (["features/a.feature"], "e2e=true"),
    (None, "e2e=true"),                            # the host could not be read: run
    ([], "e2e=true"),                              # no files listed: run
])
def test_the_workflow_step_applies_the_rule_and_fails_open(monkeypatch, tmp_path, files, expected):
    assert _run_detector(monkeypatch, tmp_path, files).strip() == expected


def test_the_rule_sees_the_projects_own_paths(monkeypatch, tmp_path):
    """A project folder (QA_PROJECT_PATH): paths outside it are dropped, so a
    docs change elsewhere in the repository is not the project's."""
    monkeypatch.setenv("QA_PROJECT_PATH", "examples/x")
    from scripts import agent4_steps
    monkeypatch.setattr(agent4_steps, "pr_files",
                        lambda pr, without_removed=False: ["examples/x/docs/a.md", "core/y.py"])
    assert agent4_steps.pr_changes(1) is False


def test_browser_steps_and_the_report_honour_the_verdict():
    from core import job_runner as jr
    from scripts.qa_job import JOBS
    job = JOBS["agent4-test"]
    jobs = _agent4()["jobs"]
    no = {"pr_changes": {"outputs": {"e2e": "false"}}}
    ran = [i for i, _ in jr.plan(job, "pull_request", {"pr_number": "1"}, assume=no)]
    assert not {"browser", "e2e", "wait", "retry", "verdict"} & set(ran)
    assert job.exports["browser_due"](jr.Ctx("pull_request", {}, steps=no)) == "false", \
        "no browser cache either"
    assert jobs["test"]["outputs"]["e2e"] == "${{ steps.detect.outputs.e2e }}"
    assert "needs.test.outputs.e2e != 'false'" in jobs["report"]["if"]
    # The unit suite always runs in the framework's repository, whatever the
    # verdict; a client project (a synced copy of the workflow) has none.
    unit = next(s for s in job.steps if s.id == "unit")
    for self_, runs in (("true", True), ("false", False)):
        c = jr.Ctx("pull_request", {}, steps=no, base_env={"QA_FRAMEWORK_SELF": self_})
        assert unit.when(c) is runs


def test_agent3_does_not_read_a_unit_only_green_as_evidence(monkeypatch):
    """No app test ran on a prompts/docs-only PR, so Agent 3 must not lower a
    predicted failure on the strength of that run's green conclusion."""
    import agents.agent3_reviewer as a3
    seen = {}

    def fake_postprocess(report, get_runner_result=None, changed_lines=None):
        seen["runner"] = get_runner_result
        return report, 0

    def run_with(files):
        seen.clear()
        gh = MagicMock()
        gh.get_pr_metadata.return_value = {"number": 1, "title": "t", "body": "", "state": "open",
                                           "head_branch": "b", "base_branch": "main",
                                           "author": "a", "url": "u"}
        gh.get_pr_changed_files.return_value = [
            {"filename": f, "status": "modified", "patch": "", "content": "x",
             "additions": 1, "deletions": 0} for f in files]
        llm = MagicMock()
        llm.invoke_structured.return_value = MagicMock(overall_verdict="comment", issues=[])
        with patch.object(a3, "get_repo_host", return_value=gh), \
             patch.object(a3, "LLMClient", return_value=llm), \
             patch.object(a3, "postprocess_review", side_effect=fake_postprocess), \
             patch.object(a3, "format_review_as_markdown", return_value="md"), \
             patch.object(a3, "align_labels_with_verdict", side_effect=lambda r: r):
            try:
                a3.run(1)
            except Exception as e:  # noqa: BLE001
                seen.setdefault("error", repr(e))               # only steps after 3b may fail
        assert "runner" in seen, seen.get("error")
        return seen["runner"]

    assert run_with(["prompts/app_context/module.md"]) is None
    assert callable(run_with(["features/sample.feature"]))
