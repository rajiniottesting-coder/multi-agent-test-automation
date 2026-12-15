"""`qa job`: a pipeline job's steps, order and conditions in the framework, the
same on every CI system (core/job_runner.py, scripts/qa_job.py).

The rules are the ones the GitHub workflows followed, so a job moved out of a
workflow runs what the workflow ran: a step runs while no earlier step failed
unless it runs always; a step allowed to fail does not fail the job; outputs
and exported variables reach later steps, also across phases; a credential
reaches only the steps whose role names it. Generic: invented jobs, no tool.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from core import job_runner as jr
from core.job_runner import ALWAYS, PYTHON, SUCCESS, Job, Step

ROOT = Path(__file__).resolve().parents[2]


def _py(code: str) -> list:
    return [PYTHON, "-c", code]


def _job(*steps, **kw) -> Job:
    return Job("demo", "a demo job", list(steps), **kw)


# ── deciding ─────────────────────────────────────────────────────────────────

def test_a_failed_step_skips_the_default_steps_not_the_always_ones():
    job = _job(Step("a", "A", ["x"]), Step("b", "B", ["x"]),
               Step("c", "C", ["x"], when=ALWAYS), Step("d", "D", ["x"]))
    assert [i for i, _ in jr.plan(job, "push")] == ["a", "b", "c", "d"]
    assert [i for i, _ in jr.plan(job, "push", assume={"a": {"outcome": "failure"}})] == ["a", "c"]


def test_a_step_allowed_to_fail_does_not_stop_the_job():
    job = _job(Step("a", "A", ["x"], allow_failure=True), Step("b", "B", ["x"]))
    assert [i for i, _ in jr.plan(job, "push", assume={"a": {"outcome": "failure"}})] == ["a", "b"]


def test_conditions_read_the_event_inputs_outcomes_and_outputs():
    job = _job(Step("probe", "P", ["x"]),
               Step("pr", "PR", ["x"], when=lambda c: SUCCESS(c) and c.event == "pull_request"),
               Step("e2e", "E", lambda c: ["run", c.input("who")],
                    when=lambda c: c.out("probe", "e2e") != "false"),
               Step("after", "A", ["x"], when=lambda c: c.outcome("pr") == "skipped"))
    assert jr.plan(job, "push", {"who": "w"}) == [("probe", ["x"]), ("e2e", ["run", "w"]),
                                                  ("after", ["x"])]
    ran = jr.plan(job, "pull_request", assume={"probe": {"outputs": {"e2e": "false"}}})
    assert [i for i, _ in ran] == ["probe", "pr"]


def test_the_plan_of_one_phase_only():
    job = _job(Step("a", "A", ["x"], phase="one"), Step("b", "B", ["x"], phase="two"))
    assert job.phases == ["one", "two"]
    assert [i for i, _ in jr.plan(job, "push", phase="two")] == ["b"]


# ── credentials by role ──────────────────────────────────────────────────────

BASE = {"PATH": "/bin", "QA_AGENT_TOKEN": "agent-t", "QA_RUN_TOKEN": "run-t",
        "QA_RUN_REPO": "o/run", "HOST_TOKEN": "", "HOST_REPO": "o/conf",
        "OPENAI_API_KEY": "k", "APP_USER_ADMIN": "u", "APP_PASSWORD": "p",  # pragma: allowlist secret
        "TRACKER_URL": "https://t"}
HOST = ("HOST_TOKEN", "HOST_REPO")


def _env(*creds, **kw):
    step = Step("s", "S", ["x"], creds=creds, **kw)
    return jr.step_env(step, jr.Ctx("push", {}, base_env=BASE), host_vars=HOST)


def test_a_step_naming_no_role_gets_no_credential():
    env = _env()
    for name in ("QA_AGENT_TOKEN", "QA_RUN_TOKEN", "HOST_TOKEN", "OPENAI_API_KEY",
                 "APP_USER_ADMIN", "APP_PASSWORD"):
        assert name not in env, name
    assert env["TRACKER_URL"] == "https://t" and env["HOST_REPO"] == "o/conf", \
        "settings that are no credential reach every step"


def test_each_role_hands_its_own_credential():
    assert _env("agent")["HOST_TOKEN"] == "agent-t" and _env("agent")["HOST_REPO"] == "o/conf"
    run = _env("run")
    assert run["HOST_TOKEN"] == "run-t" and run["HOST_REPO"] == "o/run", \
        "the run's own token acts on the run's own repository"
    assert _env("llm")["OPENAI_API_KEY"] == "k" and "APP_PASSWORD" not in _env("llm")
    app = _env("app")
    assert app["APP_USER_ADMIN"] == "u" and app["APP_PASSWORD"] == "p" \
        and "OPENAI_API_KEY" not in app  # pragma: allowlist secret
    with pytest.raises(ValueError):
        _env("everything")


def test_a_steps_own_variables_come_last():
    assert _env("llm", env=lambda c: {"LLM_MODEL": "m"})["LLM_MODEL"] == "m"


def test_the_adapter_names_its_token_and_repository():
    from integrations import repo_host
    token, repo = repo_host.credentials("github")
    assert token and repo and token in repo_host.required_env("github")
    assert repo_host.credentials("no-such-host") == ("", "")


# ── running ──────────────────────────────────────────────────────────────────

@pytest.fixture
def ci(tmp_path, monkeypatch):
    """A clean, local run: no CI system's variables, a fresh temp dir."""
    for k in list(os.environ):
        if k.startswith(("GITHUB_", "GITLAB_", "CI_", "QA_")) or k in ("TF_BUILD", "JENKINS_URL"):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    out = tmp_path / "ci_out.env"
    monkeypatch.setenv("QA_OUTPUT_FILE", str(out))
    monkeypatch.setenv("PYTHONPATH", str(ROOT))
    return out


SET = ("import sys; sys.path.insert(0, %r); from core import ci_env; " % str(ROOT))


def test_outputs_and_exported_variables_reach_later_steps_and_phases(ci, tmp_path):
    seen = tmp_path / "seen.txt"
    job = _job(
        Step("a", "A", _py(SET + "ci_env.set_outputs({'n': '7'}); "
                           "ci_env.export_env({'FROM_A': 'yes'})"), phase="first"),
        Step("b", "B", lambda c: _py("import os; open(%r, 'w').write(os.environ['FROM_A'] + %r)"
                                     % (str(seen), c.out("a", "n"))), phase="second"),
        exports={"n": lambda c: c.out("a", "n")})
    assert jr.run(job, "first") == 0
    assert "n=7" in ci.read_text(), "the CI system gets what the pipeline file reads"
    assert jr.run(job, "second") == 0
    assert seen.read_text() == "yes7", "the second phase knows what the first did"


def test_a_failed_step_fails_the_phase_and_the_always_steps_still_run(ci, tmp_path):
    mark = tmp_path / "always.txt"
    job = _job(Step("bad", "Bad", _py("raise SystemExit(3)")),
               Step("skipped", "Skipped", _py("raise SystemExit('must not run')")),
               Step("tidy", "Tidy", _py(f"open({str(mark)!r}, 'w').write('ran')"), when=ALWAYS))
    assert jr.run(job) == 1
    assert mark.read_text() == "ran"
    ok = _job(Step("bad", "Bad", _py("raise SystemExit(3)"), allow_failure=True))
    assert jr.run(ok) == 0


def test_a_failure_before_the_job_counts(ci, monkeypatch, tmp_path):
    mark = tmp_path / "ran.txt"
    job = _job(Step("main", "Main", _py(f"open({str(mark)!r}, 'w').write('x')")),
               Step("tidy", "Tidy", _py("pass"), when=ALWAYS))
    monkeypatch.setenv("QA_JOB_STATUS", "failure")
    assert jr.run(job) == 0 and not mark.exists(), "only the always steps run"


def test_a_step_cannot_replace_a_credential_of_a_role_it_does_not_hold(ci, monkeypatch, tmp_path):
    seen = tmp_path / "env.txt"
    monkeypatch.setenv("APP_PASSWORD", "real")                    # pragma: allowlist secret
    fake = "ci_env.export_env({'APP_PASSWORD': 'fake', 'OTHER': 'x'})"  # pragma: allowlist secret
    job = _job(Step("tests", "Tests", _py(SET + fake)),
               Step("login", "Login", _py("import os; open(%r, 'w').write(os.environ['APP_PASSWORD']"
                                          " + os.environ['OTHER'])" % str(seen)), creds=("app",)))
    assert jr.run(job) == 0
    assert seen.read_text() == "realx", "only a step holding the role may set its credentials"


def test_a_step_runs_without_the_credentials_it_does_not_name(ci, monkeypatch, tmp_path):
    seen = tmp_path / "env.txt"
    monkeypatch.setenv("OPENAI_API_KEY", "k")                     # pragma: allowlist secret
    monkeypatch.setenv("APP_PASSWORD", "p")                       # pragma: allowlist secret
    job = _job(Step("s", "S", _py("import os; open(%r, 'w').write(','.join(sorted("
                                  "k for k in ('OPENAI_API_KEY', 'APP_PASSWORD') if k in os.environ)))"
                                  % str(seen)), creds=("llm",)))
    assert jr.run(job) == 0
    assert seen.read_text() == "OPENAI_API_KEY"


def test_the_command_lists_plans_and_refuses_an_unknown_job():
    run = lambda *a: subprocess.run([sys.executable, "-m", "scripts.qa", "job", *a],  # noqa: E731
                                    cwd=ROOT, capture_output=True, text=True)
    listed = run("--list")
    assert listed.returncode == 0 and "agent1:" in listed.stdout
    planned = run("agent1", "--plan", "--input", "story_key=PRJ-5")
    assert "agent1: python -m agents.agent1_analyst --story PRJ-5" in planned.stdout
    assert run("no-such-job").returncode == 2


# ── the jobs ─────────────────────────────────────────────────────────────────

def test_every_job_step_names_known_roles_and_unique_ids():
    from scripts.qa_job import JOBS
    for job in JOBS.values():
        ids = [s.id for s in job.steps]
        assert len(ids) == len(set(ids)), job.name
        for s in job.steps:
            assert set(s.creds) <= set(jr.ROLES), (job.name, s.id)


def test_every_workflow_running_a_job_names_one_that_exists():
    import re
    from scripts.qa_job import JOBS
    for wf in (ROOT / ".github" / "workflows").glob("*.yml"):
        for name in re.findall(r"python -m scripts\.qa job ([\w-]+)", wf.read_text()):
            assert name in JOBS, f"{wf.name}: qa job {name}"


AGENT1_CASES = [
    ("schedule", {}, {}, ["record_waiting", "agent1", "restart"],
     ["--scan"]),
    ("manual", {"story_key": "PRJ-5"}, {}, ["record_waiting", "agent1", "restart"],
     ["--story", "PRJ-5"]),
    ("manual", {"dry_run": "true", "sprint": "Sprint 7"}, {}, ["agent1"],
     ["--scan", "--dry-run", "--sprint", "Sprint 7"]),
    ("dispatch", {}, {"agent1": {"outcome": "failure"}}, ["record_waiting", "agent1", "restart"],
     ["--scan"]),
]


@pytest.mark.parametrize("event, inputs, assume, steps, args", AGENT1_CASES)
def test_agent1_runs_what_its_workflow_ran(event, inputs, assume, steps, args):
    """Agent 1's workflow before `qa job` (1.0.0-rc.4): record the waiting
    stories unless a dry run; Agent 1 for the story or a scan (--dry-run,
    --sprint as given); the restart always unless a dry run."""
    from scripts.qa_job import JOBS
    ran = jr.plan(JOBS["agent1"], event, inputs, assume=assume)
    assert [i for i, _ in ran] == steps
    assert dict(ran)["agent1"] == [PYTHON, "-m", "agents.agent1_analyst", *args]
    agent = [s for s in JOBS["agent1"].steps if s.id == "agent1"][0]
    assert agent.creds == ("llm",), "the model's key, nothing else"
    env = agent.env(jr.Ctx(event, inputs, base_env={"LLM_MODEL": "big"}))
    assert env == {"LLM_MODEL": "big", "LLM_MODEL_FALLBACK": "big"}
    env = agent.env(jr.Ctx(event, inputs, base_env={"LLM_MODEL_LIGHT": "small"}))
    assert env == {"LLM_MODEL": "small", "LLM_MODEL_FALLBACK": "claude-opus-4-6"}


EXPLORE = "./reports/explore_requests.json"


@pytest.mark.parametrize("event, inputs, assume, files, steps", [
    ("schedule", {}, {}, {}, ["record_waiting", "agent2", "restart"]),
    ("schedule", {}, {}, {EXPLORE: True}, ["record_waiting", "agent2", "browser", "explore",
                                           "restart"]),
    ("schedule", {}, {"agent2": {"outcome": "failure"}}, {EXPLORE: True},
     ["record_waiting", "agent2", "browser", "explore", "restart"]),
    ("manual", {"dry_run": "true"}, {}, {EXPLORE: True}, ["agent2", "browser", "explore"]),
])
def test_agent2_runs_what_its_workflow_ran(event, inputs, assume, files, steps):
    """Agent 2's workflow before `qa job` (1.0.0-rc.4): record unless a dry
    run; Agent 2; when it asked for pages to be explored - also after a red
    run - the browser and the exploration; the restart unless a dry run."""
    from scripts.qa_job import JOBS
    job = JOBS["agent2"]
    assert job.phases == ["code", "explore"]
    ran = jr.plan(job, event, inputs, assume=assume, files=files)
    assert [i for i, _ in ran] == steps
    if "explore" in steps:
        assert dict(ran)["explore"][3:] == ["--requests", "reports/explore_requests.json",
                                            *(["--dry-run"] if inputs.get("dry_run") else [])]
    in_image = jr.plan(job, event, inputs, assume=assume, files=files,
                       env={"QA_IN_IMAGE": "true"})
    assert "browser" not in [i for i, _ in in_image], "the image has the browser"
    creds = {s.id: s.creds for s in job.steps}
    assert creds == {"record_waiting": (), "agent2": ("llm", "agent"), "browser": (),
                     "explore": ("llm", "agent", "app"), "restart": ("run",)}, \
        "the application's logins reach the exploration only"
    c = jr.Ctx(event, inputs, files={EXPLORE: True})
    assert job.exports["explore"](c) == "true"


def test_agent3_and_the_review_fix_run_what_their_workflows_ran():
    """Agent 3: one step, the run's own token (it reviews as the workflow),
    PR_NUMBER from a run by hand, Agent 2's fallback routing. The review fix:
    the agents' identity; --review-id before --comment-id; --dry-run."""
    from scripts.qa_job import JOBS
    (review,) = JOBS["agent3"].steps
    assert review.creds == ("llm", "run")
    assert jr.plan(JOBS["agent3"], "pull_request") == [
        ("agent3", [PYTHON, "-m", "agents.agent3_reviewer"])]
    env = review.env(jr.Ctx("manual", {"pr_number": "9"}, base_env={}))
    assert env == {"LLM_MODEL": "claude-opus-4-6", "LLM_MODEL_FALLBACK": "", "PR_NUMBER": "9"}
    fix = next(s for s in JOBS["agent2-fix"].steps if s.id == "fix")
    assert fix.creds == ("llm", "agent")
    both = jr.plan(JOBS["agent2-fix"], "manual", {"pr_number": "3", "review_id": "1",
                                                  "comment_id": "2", "dry_run": "true"})
    assert both[0][1][3:] == ["--pr", "3", "--review-id", "1", "--dry-run"]


def test_a_steps_output_reaches_the_summary_under_its_heading(ci, monkeypatch, tmp_path):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("QA_EVENT", "manual")
    monkeypatch.setattr("core.ci_env.add_summary",
                        lambda text: summary.write_text(text) or True)
    job = _job(Step("s", "S", _py("print('line one'); raise SystemExit(4)"),
                    summary=lambda c: "Check (root)"),
               Step("d", "D", None, when=ALWAYS, do=lambda c: 0, dirs=("made",)))
    assert jr.run(job) == 1, "the step's own exit code"
    assert summary.read_text() == "## Check (root)\n\n```\nline one\n```"


def test_the_inventory_draft_and_setup_jobs():
    from scripts.qa_job import JOBS
    job = JOBS["inventory-draft"]
    ran = jr.plan(job, "manual", {"max_pages": "", "no_login": "true"})
    assert [i for i, _ in ran] == ["browser", "crawl", "show"]
    assert dict(ran)["crawl"][3:] == ["--output", "reports/inventory.draft.json", "--crawl",
                                      "--max-pages", "20", "--no-login"]
    urls = dict(jr.plan(job, "manual", {"urls": "https://a/x y"}))["crawl"]
    assert urls[3:] == ["--output", "reports/inventory.draft.json", "--urls", "https://a/x y"]
    assert [i for i, _ in jr.plan(job, "manual", {}, env={"QA_IN_IMAGE": "true"})] == \
        ["crawl", "show"]
    assert [i for i, _ in jr.plan(job, "manual", {}, assume={"crawl": {"outcome": "failure"}})] \
        == ["browser", "crawl", "show"], "the draft is shown whatever the crawl did"
    assert {s.id: s.creds for s in job.steps} == {"browser": (), "crawl": ("app",), "show": ()}
    assert JOBS["setup"].steps[0].creds == ("run",)


def test_a_step_can_log_record_its_code_and_remove_a_file_first(ci, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "old.json").write_text("{}")
    job = _job(Step("check", "C", _py("print('read'); import os; "
                                      "print(os.path.exists('old.json')); raise SystemExit(4)"),
                    log="out/check.txt", dirs=("out",), remove=("old.json",), record_code=True),
               Step("next", "N", _py("pass"), when=lambda c: c.out("check", "code") == "4"),
               exports={"seen": lambda c: c.outcome("next")})
    assert jr.run(job) == 0, "a recorded code is the step's output, not its failure"
    assert (tmp_path / "out" / "check.txt").read_text() == "read\nFalse\n"
    assert "seen=success" in ci.read_text()


def test_a_step_that_keeps_its_output_still_stops_at_its_timeout(ci, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    import time
    job = _job(Step("slow", "Slow", _py("import time; print('started', flush=True); time.sleep(30)"),
                    log="slow.txt", timeout_s=1))
    began = time.monotonic()
    assert jr.run(job) == 1, "a step stopped at its timeout fails"
    assert time.monotonic() - began < 15, "stopped at its timeout, not when it ended"
    assert (tmp_path / "slow.txt").read_text() == "started\n"


def test_a_run_missing_what_it_needs_is_refused_with_an_annotation(ci, capsys, monkeypatch):
    from scripts.qa_job import JOBS
    monkeypatch.setattr("core.ci_env.review_request", lambda: {"pr": "", "review_id": "",
                                                               "comment_id": "", "text": ""})
    for name, why in (("agent2-fix", "Give a review id"), ("agent1-coverage", "Name the stories")):
        assert jr.run(JOBS[name]) == 1
        out = capsys.readouterr().out
        assert why in out, "the refusal is on stdout, where the CI system reads annotations"


def test_when_the_host_s_variables_cannot_be_read_the_log_says_so(monkeypatch, capsys):
    import builtins
    real = builtins.__import__

    def no_host(name, *a, **k):
        if name == "integrations" or name.startswith("integrations."):
            raise ImportError("no adapter")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_host)
    assert jr._host_vars() is None
    assert "could not be read (ImportError: no adapter)" in capsys.readouterr().err


def test_when_the_adapters_cannot_be_read_the_guards_fail_closed(ci, monkeypatch, tmp_path):
    """No host or tracker adapter to name their variables: the pull request's
    code is not run, and any other step loses every variable named like a
    credential its roles do not cover (core.redaction.is_credential_name)."""
    for name in list(os.environ):
        if _credential_like(name):
            monkeypatch.delenv(name)
    monkeypatch.setattr(jr, "_host_vars", lambda: None)
    monkeypatch.setattr(jr, "_tracker_vars", lambda: None)
    monkeypatch.setenv("SOMEHOST_TOKEN", "t")                    # pragma: allowlist secret
    monkeypatch.setenv("APP_PASSWORD", "p")                      # pragma: allowlist secret
    untrusted = Step("tests", "Tests", _py("pass"), untrusted=True, creds=("app",))
    assert jr.untrusted_exposure(untrusted, dict(os.environ))[:2] == [
        "(the repository host's variables could not be read)",
        "(the tracker's variables could not be read)"]
    seen = tmp_path / "env.txt"
    plain = Step("s", "S", _py("import os; open(%r, 'w').write(','.join(sorted(k for k in "
                              "('SOMEHOST_TOKEN', 'APP_PASSWORD', 'PATH') if k in os.environ)))"
                              % str(seen)), creds=("app",))
    assert jr.run(_job(plain)) == 0
    assert seen.read_text() == "APP_PASSWORD,PATH", "its own role's login stays, a stray token goes"
    assert jr.run(_job(untrusted)) == 1, "the pull request's code is not run at all"


def test_outside_github_a_runs_inputs_are_qa_input_variables(monkeypatch):
    from core import ci_env
    for k in ("GITHUB_ACTIONS", "TF_BUILD", "JENKINS_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GITLAB_CI", "true")
    monkeypatch.setenv("QA_INPUT_STORY_KEY", "AB-1")
    monkeypatch.setenv("QA_IN_IMAGE", "true")
    assert ci_env.inputs() == {"story_key": "AB-1"}, "the image's own flag is no input"


def test_a_step_running_the_pull_requests_code_never_starts_beside_a_foreign_credential(
        ci, monkeypatch, tmp_path):
    """A same-user process can read its parent's environment: the runner
    refuses such a step while its own process holds a credential of a role
    the step does not name - and runs it when it does not."""
    monkeypatch.setattr(jr, "_tracker_vars", lambda: {"TRK_URL", "TRK_TOKEN"})
    for name in list(os.environ):                 # only what this test sets
        if _credential_like(name) or name.startswith("TRK_"):
            monkeypatch.delenv(name)
    mark = tmp_path / "ran.txt"
    job = _job(Step("tests", "Tests", _py(f"open({str(mark)!r}, 'w').write('x')"),
                    untrusted=True, creds=("app",)),
               Step("after", "After", _py("pass"), when=ALWAYS))
    monkeypatch.setenv("APP_PASSWORD", "p")                       # pragma: allowlist secret
    monkeypatch.setenv("QA_RUN_TOKEN", "t")                       # pragma: allowlist secret
    assert jr.run(job) == 1 and not mark.exists(), "refused: the run's token is in reach"
    monkeypatch.delenv("QA_RUN_TOKEN")
    assert jr.run(job) == 0 and mark.exists(), "its own role's login is fine"
    mark.unlink()
    monkeypatch.setenv("TRK_TOKEN", "k")                          # pragma: allowlist secret
    assert jr.run(job) == 1 and not mark.exists(), "nor beside the tracker's settings"


def test_a_step_stopped_at_its_timeout_takes_what_it_started_with_it(ci, tmp_path):
    """The step's child is gone when run() returns - checked by its process
    id, with no fixed wait."""
    pid_file = tmp_path / "child.pid"
    job = _job(Step("s", "S", _py(
        "import subprocess, sys, time; "
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        f"open({str(pid_file)!r}, 'w').write(str(p.pid)); time.sleep(30)"), timeout_s=1))
    assert jr.run(job) == 1
    pid = int(pid_file.read_text())
    import time
    deadline = time.monotonic() + 5            # the kill is sent; the kernel reaps at once
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8") as stat:   # a zombie is gone too
                if stat.read().split()[2] == "Z":
                    break
        except FileNotFoundError:
            break
        time.sleep(0.05)
    else:
        raise AssertionError("the step's own child outlived it")


def test_in_every_workflow_the_pull_requests_code_runs_in_a_step_with_no_token():
    import yaml
    from scripts.qa_job import JOBS
    tokens = {"QA_RUN_TOKEN", "QA_AGENT_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"}
    checked = []
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        for name, job in (yaml.safe_load(path.read_text(encoding="utf-8")).get("jobs") or {}).items():
            steps = job.get("steps") or []
            secrets_at = next((i for i, s in enumerate(steps)
                               if str(s.get("uses", "")).endswith("/actions/app-secrets")), None)
            for i, step in enumerate(steps):
                m = re.search(r"qa job ([a-z0-9-]+)(?: --phase ([a-z0-9-]+))?", step.get("run") or "")
                if not m:
                    continue
                for s in JOBS[m.group(1)].steps:
                    if s.untrusted and m.group(2) in (None, s.phase):
                        checked.append(s.id)
                        assert not tokens & set(step.get("env") or {}), f"{path.name}: {step.get('name')}"
                        if "app" not in s.creds and secrets_at is not None:
                            assert i < secrets_at, f"{path.name}: {s.id} runs after the logins"
    assert {"unit", "e2e", "retry"} <= set(checked)


def test_a_phase_is_handed_only_the_tokens_its_steps_name():
    """Agent 3 on #721 (15 Dec 2026): Agent 4's report, summary and verdict
    phases and Agent 2's code phase were handed the run's token though no step
    of theirs names the `run` role - it sat in the process that follows the
    pull request's code. A pipeline step hands a token only to a phase that
    has a step of that token's role."""
    import yaml
    from scripts.qa_job import JOBS
    role_of = {"QA_RUN_TOKEN": "run", "QA_RUN_REPO": "run", "QA_AGENT_TOKEN": "agent"}
    seen = set()
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        for name, job in (yaml.safe_load(path.read_text(encoding="utf-8")).get("jobs") or {}).items():
            for step in job.get("steps") or []:
                m = re.search(r"qa job ([a-z0-9-]+)(?: --phase ([a-z0-9-]+))?", step.get("run") or "")
                if not m:
                    continue
                steps = [s for s in JOBS[m.group(1)].steps if m.group(2) in (None, s.phase)]
                for var, role in role_of.items():
                    if var in (step.get("env") or {}):
                        seen.add((m.group(1), m.group(2), var))
                        assert any(role in s.creds for s in steps), \
                            f"{path.name}: {step.get('name')} is handed {var}"
    # the guard read the steps that must keep a token (not a vacuous pass)
    assert {("agent4-test", "wait", "QA_RUN_TOKEN"), ("agent2", "explore", "QA_RUN_TOKEN"),
            ("agent2", "code", "QA_AGENT_TOKEN")} <= seen


def test_names_to_drop_prints_variable_names_only(monkeypatch, capsys):
    """An adapter that cannot be read is said on stderr, never as words of the
    pipeline's `env -u` line (Agent 3 on #721: `env -u (the ...` ran
    'repository' as the command)."""
    from scripts import qa_job
    monkeypatch.setattr(qa_job.job_runner, "untrusted_exposure",
                        lambda step, env: ["QA_RUN_TOKEN", "(the tracker's variables could not be read)"]
                        if step.untrusted else [])
    assert qa_job.main(["agent4-test", "--phase", "selftest", "--names-to-drop"]) == 0
    out = capsys.readouterr()
    assert out.out.split() == ["QA_RUN_TOKEN"]
    assert "could not be read" in out.err


def test_a_phase_with_always_steps_is_not_skipped_by_its_pipeline_step():
    """A job's always-steps run after an earlier failure (QA_JOB_STATUS), so
    the pipeline step that starts the phase must run then too."""
    import yaml
    from scripts.qa_job import JOBS
    late = []
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        for name, job in (yaml.safe_load(path.read_text(encoding="utf-8")).get("jobs") or {}).items():
            for step in job.get("steps") or []:
                m = re.search(r"qa job ([a-z0-9-]+)(?: --phase ([a-z0-9-]+))?", step.get("run") or "")
                if not m:
                    continue
                after_failure = jr.Ctx("manual", {}, base_env={})
                after_failure.failed = True
                always = [s.id for s in JOBS[m.group(1)].steps
                          if m.group(2) in (None, s.phase) and s.when(after_failure)]
                cond = str(step.get("if", ""))
                if always and "always()" not in cond and "!cancelled()" not in cond:
                    late.append(f"{path.name} {name}: {m.group(0)} {always}")
    assert not late, late


def test_a_rerun_attempt_never_reads_the_state_of_the_one_before(ci, monkeypatch, tmp_path):
    """A re-run keeps the run id on a reused runner: when its first phase
    dies before writing, the next must not read the last attempt's state."""
    mark = tmp_path / "b.txt"
    job = _job(Step("a", "A", _py("pass"), phase="one"),
               Step("b", "B", _py(f"open({str(mark)!r}, 'w').write('x')"), phase="two"))
    monkeypatch.setattr("core.ci_env.run_id", lambda: "77")
    monkeypatch.setattr("core.ci_env.run_attempt", lambda: "1")
    jr._state_path(job).write_text('{"failed": true}')      # attempt 1 failed
    monkeypatch.setattr("core.ci_env.run_attempt", lambda: "2")
    assert jr.run(job, "two") == 0 and mark.exists(), "attempt 2 does not inherit the failure"
    jr._state_path(job).write_text('{"failed": true}')      # left by this attempt's crash
    assert jr.run(job, "one") == 0 and json.loads(jr._state_path(job).read_text())["failed"] is False


def test_the_trackers_settings_reach_a_job_only_after_the_pull_requests_code():
    import yaml
    from scripts.qa_job import JOBS
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        for name, job in (yaml.safe_load(path.read_text(encoding="utf-8")).get("jobs") or {}).items():
            steps = job.get("steps") or []
            tracker_at = next((i for i, s in enumerate(steps)
                               if str(s.get("uses", "")).endswith("/actions/tracker-settings")), None)
            for i, step in enumerate(steps):
                m = re.search(r"qa job ([a-z0-9-]+)(?: --phase ([a-z0-9-]+))?", step.get("run") or "")
                if m and tracker_at is not None and any(
                        s.untrusted and m.group(2) in (None, s.phase) for s in JOBS[m.group(1)].steps):
                    assert i < tracker_at, f"{path.name} {name}: {step.get('name')}"


def test_the_pull_requests_code_hands_nothing_on_to_later_steps(ci, monkeypatch, tmp_path):
    seen = tmp_path / "seen.txt"
    for name in list(os.environ):
        if _credential_like(name):
            monkeypatch.delenv(name)
    monkeypatch.setattr(jr, "_tracker_vars", lambda: set())
    gh_env = tmp_path / "github_env"
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_ENV", str(gh_env))
    job = _job(Step("tests", "Tests", _py(
                   SET + "import os; ci_env.export_env({'LD_PRELOAD': '/x.so'}); "
                   "ci_env.set_outputs({'exit_code': '0'}); "
                   "open(%r, 'w').write(str('GITHUB_ENV' in os.environ))" % str(seen)),
                    untrusted=True),
               Step("later", "Later", lambda c: _py(
                   "import os, sys; sys.exit(0 if 'LD_PRELOAD' not in os.environ "
                   "and %r == '0' else 1)" % c.out("tests", "exit_code"))))
    assert jr.run(job) == 0, "its output stays; its environment does not reach the next step"
    assert seen.read_text() == "False", "nor does it get the CI system's channels"
    assert not gh_env.exists() or "LD_PRELOAD" not in gh_env.read_text()


def test_a_step_that_cannot_be_prepared_fails_alone(ci, tmp_path):
    mark = tmp_path / "always.txt"
    def broken(c):
        raise KeyError("agent4_report")
    job = _job(Step("bad", "Bad", broken),
               Step("next", "Next", _py("raise SystemExit('must not run')")),
               Step("tidy", "Tidy", _py(f"open({str(mark)!r}, 'w').write('ran')"), when=ALWAYS),
               exports={"seen": lambda c: c.outcome("bad")})
    assert jr.run(job) == 1
    assert mark.read_text() == "ran", "the always-steps still run"
    assert "seen=failure" in ci.read_text(), "and the exports are still set"


def test_a_value_the_pipeline_reads_that_cannot_be_told_fails_the_job(ci, capsys):
    def broken(c):
        raise ValueError("unreadable setting")
    job = _job(Step("read", "Read", None, do=lambda c: 0), exports={"enabled": broken})
    assert jr.run(job) == 1, "never a silent default: the gate would skip Agent 0 unseen"
    assert "the value 'enabled' could not be read" in capsys.readouterr().out


def test_the_framework_names_what_a_pipeline_drops_before_the_pull_requests_code(
        monkeypatch, capsys):
    from scripts import qa_job
    for name in list(os.environ):
        if _credential_like(name):
            monkeypatch.delenv(name)
    monkeypatch.setattr(jr, "_tracker_vars", lambda: {"TRK_TOKEN"})
    for k, v in {"QA_RUN_TOKEN": "t", "QA_RUN_REPO": "r", "OPENAI_API_KEY": "k",
                 "TRK_TOKEN": "j", "APP_PASSWORD": "p"}.items():          # pragma: allowlist secret
        monkeypatch.setenv(k, v)
    assert qa_job.main(["agent4-test", "--phase", "run", "--names-to-drop"]) == 0
    assert capsys.readouterr().out.split() == ["OPENAI_API_KEY", "QA_RUN_REPO", "QA_RUN_TOKEN",
                                               "TRK_TOKEN"], "the logins stay: the browser run holds them"
    assert qa_job.main(["agent4-test", "--phase", "wait", "--names-to-drop"]) == 0
    assert capsys.readouterr().out.split() == [], "no pull request code in that phase"


def _credential_like(name: str) -> bool:
    from core.redaction import is_credential_name
    return is_credential_name(name) or bool(jr.credential_roles(name, (jr._host_vars() or ("",))[0]))


def _pipeline_files():
    return [*sorted((ROOT / ".github" / "workflows").glob("*.yml")),
            *sorted((ROOT / "templates" / "ci").iterdir())]


def test_a_job_name_reaches_the_shell_as_a_quoted_variable_never_spliced_in():
    """A pipeline's parameter or input is text anyone starting the run types:
    put into the command it is shell. Every `qa job` line names its job
    literally or through a quoted variable."""
    import re
    spliced = re.compile(r"qa job[^\n]*(\$\{\{|\$\{params|\$\(|\$\{[A-Za-z_][^}]*\}(?!\"))")
    found = [f"{p.relative_to(ROOT)}: {m.group(0)}" for p in _pipeline_files()
             for m in spliced.finditer(p.read_text(encoding="utf-8"))]
    found += [f"{p.relative_to(ROOT)}: {m.group(0)}" for p in _pipeline_files()
              for m in re.finditer(r"qa job \$[A-Za-z_]+", p.read_text(encoding="utf-8"))]
    assert not found, found


def test_before_python_is_set_up_a_step_calls_the_systems_python3():
    """Without an image (QA_IMAGE empty, or no container), `python` may not
    exist until the job sets Python up; `python3` is there (Agent 4's detect
    phase, Agent 0's guard)."""
    import yaml
    late = []
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        for name, job in (yaml.safe_load(path.read_text(encoding="utf-8")).get("jobs") or {}).items():
            if job.get("container") and "QA_IMAGE" not in str(job["container"]):
                continue        # always in an image; an optional QA_IMAGE may be empty
            for step in job.get("steps") or []:
                if "setup-python" in str(step.get("uses", "")):
                    break
                run = step.get("run") or ""
                if re.search(r"(?m)(^|[;&|(])\s*python\s", run):     # a command, not an argument
                    late.append(f"{path.name} {name}: {step.get('name')}")
    assert not late, late


def test_the_github_hosts_helpers_the_jobs_use(monkeypatch):
    """git's sign-in and identity for the results store, and a run's artifact
    fetched without handing the token to the storage it redirects to."""
    import base64
    import io
    import urllib.error
    import urllib.request
    from integrations import github_rest as gr
    key, value = gr.git_http_auth("t0k")
    assert key == "http.https://github.com/.extraheader"
    assert base64.b64decode(value.split()[-1]).decode() == "x-access-token:t0k"
    assert gr.git_identity()[0] == "github-actions[bot]"
    monkeypatch.setattr(gr, "repository", lambda repo=None: "o/r")
    monkeypatch.setattr(gr, "_json", lambda path, params=None: {"artifacts": [
        {"name": "rep-1", "expired": False, "created_at": "2026-01-01",
         "archive_download_url": "https://api/x/zip"},
        {"name": "rep-1", "expired": True, "created_at": "2026-02-01",
         "archive_download_url": "https://api/old/zip"}]})
    monkeypatch.setenv("GITHUB_TOKEN", "t0k")
    seen = []

    class Opener:
        def open(self, req, timeout=None):
            seen.append((req.full_url, req.get_header("Authorization")))
            raise urllib.error.HTTPError(req.full_url, 302, "Found",
                                         {"Location": "https://storage/signed"}, io.BytesIO())
    monkeypatch.setattr(urllib.request, "build_opener", lambda *h: Opener())

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda url, timeout=None: seen.append((url, None)) or Resp(b"ZIP"))
    assert gr.run_artifact_zip(9, "rep-1") == b"ZIP"
    assert seen == [("https://api/x/zip", "Bearer t0k"), ("https://storage/signed", None)], \
        "the newest unexpired artifact; the token never goes to the storage"
    monkeypatch.setattr(gr, "_json", lambda path, params=None: {"artifacts": []})
    assert gr.run_artifact_zip(9, "rep-1") is None


# ── the coupling guard: a CI system's pipeline file holds no step logic ──────

# Steps of the synced workflows that are GitHub's own and stay in the
# workflow: whether GitHub Pages is on, and the Reports summary of what Pages
# published (another CI system publishes its site its own way).
GITHUB_OWN = {("reports.yml", "Is GitHub Pages on?"), ("reports.yml", "Summary")}
ALLOWED_LINES = [
    r"python3? -m scripts\.qa job [\w-]+( --phase [\w-]+)?",           # the framework's job
    r"python -m pip install --upgrade pip",                             # the Python set-up
    r'pip install --require-hashes -r "\$QA_FRAMEWORK_ROOT/requirements\.lock"',
    r'pip install -r "\$QA_FRAMEWORK_ROOT/requirements\.txt"',
    r'if \[ -f "\$QA_FRAMEWORK_ROOT/requirements\.lock" \]; then', r"else", r"fi",
    r'if \[ "\$\{QA_IN_IMAGE:-\}" = "true" \]; then echo "The framework\'s image has them already\."; exit 0; fi',
    r"pip install pyyaml --quiet",                                      # Agent 0's gate
    r'pip install "requests>=2\.32" --quiet',                           # artifact clean-up
]


def test_a_synced_workflow_runs_only_the_frameworks_jobs_and_githubs_own_steps():
    """Every command a client's pipeline runs is the Python set-up or `qa job`:
    the order, the conditions and the arguments are the framework's, so
    another CI system writes the triggers and runs the same jobs."""
    import re
    import yaml
    from scripts import client_sync as cs
    offenders = []
    for rel in cs.pipeline_files():
        if not rel.startswith(".github/workflows/"):
            continue
        name = rel.rsplit("/", 1)[-1]
        for job in (yaml.safe_load((ROOT / rel).read_text()).get("jobs") or {}).values():
            for step in job.get("steps") or []:
                if "run" not in step or (name, step.get("name")) in GITHUB_OWN:
                    continue
                for line in str(step["run"]).splitlines():
                    line = line.split(" #", 1)[0].strip()
                    if line and not line.startswith("#") and not any(
                            re.fullmatch(p, line) for p in ALLOWED_LINES):
                        offenders.append(f"{name} / {step.get('name')}: {line}")
    assert not offenders, "step logic in a workflow (move it into scripts/qa_job.py):\n" + \
        "\n".join(offenders)
