"""The engine behind `qa job`: a pipeline job's steps, their order and their
conditions, run the same way on every CI system (scripts/qa_job.py has the jobs).

A CI system's pipeline file keeps only what is its own - the triggers, the
secrets, the checkout, its caches and artifacts - and runs `qa job <name>`
for the rest. The order of the steps, which run, and what each passes to the
next are decided here, once, so a fix to a job reaches every CI system with
the framework (its release or its container image).

The rules are GitHub Actions' own, which the jobs were written for:

- a step runs when no earlier step failed, unless its condition says
  otherwise (`always`); a step allowed to fail (`allow_failure`, GitHub's
  continue-on-error) records its outcome but does not fail the job;
- a step's outputs (core.ci_env.set_outputs) and environment
  (core.ci_env.export_env) reach the later steps of the job;
- a job in phases (a CI system's own step - a cache, an artifact - between
  two of them) keeps its state between the phases in a file, so the second
  phase knows what the first did.

`plan()` decides the steps without running any of them: the unit tests pin
each job's steps for each way it starts (tests/unit/test_qa_jobs.py), and
`qa job <name> --plan` prints them.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Union

from core import ci_env

PYTHON = "python"          # argv[0] for the framework's own Python (sys.executable)


class Ctx:
    """What a step's condition and command read: the run (event, inputs,
    branch), the steps so far, and the environment the job has built."""

    def __init__(self, event: str, inputs: dict, branch: str = "",
                 steps: Optional[dict] = None, failed: bool = False,
                 env: Optional[dict] = None, base_env: Optional[dict] = None,
                 payload: Optional[dict] = None, files: Optional[dict] = None):
        self.event = event
        # plan(): which files exist is assumed, never read (None: read them)
        self.files = files
        self.inputs = dict(inputs or {})
        self.payload = dict(payload or {})
        self.branch = branch
        self.steps: dict = dict(steps or {})        # id -> {"outcome", "outputs"}
        self.failed = failed
        self.env: dict = dict(env or {})            # what steps exported
        self.base_env = dict(os.environ if base_env is None else base_env)

    # inputs and the environment
    def input(self, name: str) -> str:
        return str(self.inputs.get(name) or "")

    def var(self, name: str) -> str:
        """An environment variable as the job sees it now (exported by an
        earlier step, else the job's own environment)."""
        return str(self.env.get(name, self.base_env.get(name, "")) or "")

    # earlier steps
    def outcome(self, step_id: str) -> str:
        """success, failure or skipped; "" for a step not reached."""
        return (self.steps.get(step_id) or {}).get("outcome", "")

    def out(self, step_id: str, name: str) -> str:
        return str(((self.steps.get(step_id) or {}).get("outputs") or {}).get(name, ""))

    @property
    def planning(self) -> bool:
        """plan(): nothing is read from the run or the disk."""
        return self.files is not None

    def review(self) -> dict:
        """The review or /fix comment that started the run
        (core.ci_env.review_request); planned: from the inputs (pr_number,
        review_id, comment_id, text)."""
        if self.planning:
            return {"pr": self.input("pr_number"), "review_id": self.input("review_id"),
                    "comment_id": self.input("comment_id"), "text": self.input("text")}
        return ci_env.review_request()

    def pr(self) -> str:
        """The pull request the run is for (core.ci_env.pull_request_number);
        planned: the input pr_number."""
        if self.planning:
            return self.input("pr_number")
        number = ci_env.pull_request_number()
        return str(number) if number else ""

    def pr_branch(self) -> str:
        """Its source branch; planned: the input pr_branch."""
        return self.input("pr_branch") if self.planning else ci_env.pr_head_branch()

    def pr_merged(self) -> str:
        return self.input("merged") if self.planning else ci_env.pr_merged()

    def read_json(self, path: str):
        """A JSON file a step left, or None (missing, unreadable); planned:
        the content given in `files`."""
        if self.planning:
            got = self.files.get(path)
            return got if isinstance(got, (dict, list)) else None
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def exists(self, path: str) -> bool:
        """A file a step left (relative to the checkout)."""
        if self.files is not None:
            return bool(self.files.get(path))
        return Path(path).is_file()

    @property
    def on_main(self) -> bool:
        return self.branch == "main" and self.event != "pull_request"

    def state(self) -> dict:
        return {"event": self.event, "inputs": self.inputs, "payload": self.payload,
                "branch": self.branch,
                "steps": self.steps, "failed": self.failed, "env": self.env}


def SUCCESS(c: Ctx) -> bool:   # noqa: N802 - GitHub's success()
    return not c.failed


def ALWAYS(c: Ctx) -> bool:    # noqa: N802 - GitHub's always() / !cancelled()
    return True


Argv = Union[list, Callable[[Ctx], Optional[list]]]


@dataclass
class Step:
    """One step. `run`: the argv (argv[0] PYTHON is the framework's Python),
    or a function of the context returning it (None: nothing to run, the step
    succeeds). `when`: the step's condition; the default runs it while no
    earlier step failed. `env`: variables only this step gets."""
    id: str
    name: str
    run: Argv
    when: Callable[[Ctx], bool] = SUCCESS
    allow_failure: bool = False
    cwd: Optional[Callable[[Ctx], str]] = None
    env: Optional[Callable[[Ctx], dict]] = None
    phase: str = "main"
    creds: tuple = ()
    say: Optional[Callable[[Ctx], str]] = None
    # Its output also goes to the run's summary page: True as it is, or a
    # function of the context giving a heading (the output then in a block).
    summary: Union[bool, Callable[[Ctx], str]] = False
    # A step done by the framework itself, in the job's process (a file shown
    # on the summary page, say): returns the exit code; `run` is then unused.
    do: Optional[Callable[[Ctx], int]] = None
    dirs: tuple = ()               # folders made (in its working directory) before it runs
    remove: tuple = ()             # files removed before it runs
    log: Optional[str] = None      # its output (with errors) also written to this file
    # The step's exit code is its output `code` and the step succeeds whatever
    # it is (a later step decides on it) - GitHub's `set +e ... code=$?`.
    record_code: bool = False
    timeout_s: Optional[int] = None  # the step fails when it runs longer
    # It runs code the pull request brings (tests), not the framework's: its
    # phase must start with no credential the step's roles do not name - a
    # same-user process can read its parent's environment (/proc/<pid>/environ),
    # so leaving it out of the step's own environment is not enough. The
    # runner refuses the phase otherwise (untrusted_exposure()).
    untrusted: bool = False


@dataclass
class Job:
    """A job: its steps in order, and the values it hands to the CI system's
    pipeline file (job outputs, a later CI step's condition) - `exports`:
    name -> function of the context, set after the phase that can know it."""
    name: str
    what: str
    steps: list
    exports: dict = field(default_factory=dict)
    forward_env: tuple = ()

    @property
    def phases(self) -> list:
        seen: list = []
        for s in self.steps:
            if s.phase not in seen:
                seen.append(s.phase)
        return seen


# ── credentials, by role ────────────────────────────────────────
#
# A step gets a credential only when it names the role that needs it - as
# each workflow step was given only its own (`creds`):
#
#   agent  the agents' identity (QA_AGENT_TOKEN): the repository host's
#          token variable is set to it
#   run    the CI run's own token (QA_RUN_TOKEN) and repository (QA_RUN_REPO)
#   llm    the model provider's secret variables (model_provider.credentials())
#   app    the application's logins (APP_USER_*, APP_PASSWORD*) - never a
#          step before the code it runs was checked
#
# The pipeline file hands the job these under the role names; which variable
# the configured host's adapter reads comes from the adapter
# (integrations.repo_host.credentials()).
ROLES = ("agent", "run", "llm", "app")
AGENT_TOKEN, RUN_TOKEN, RUN_REPO = "QA_AGENT_TOKEN", "QA_RUN_TOKEN", "QA_RUN_REPO"
# The channels a step's process writes its outputs and environment to
# (core/ci_env.set_outputs / export_env read them), and the job's own status.
OUTPUT_FILE, ENV_FILE, JOB_STATUS = "QA_STEP_OUTPUT_FILE", "QA_STEP_ENV_FILE", "QA_JOB_STATUS"
# Every variable the runner itself sets or reads for a step: a process that is
# not one of the job's steps (a test suite a step starts, say) must not
# inherit them as if it were.
RUNNER_VARS = (AGENT_TOKEN, RUN_TOKEN, RUN_REPO, OUTPUT_FILE, ENV_FILE, JOB_STATUS)


def _llm_keys() -> tuple:
    """The model provider's secret variables - the `llm` role
    (integrations.model_provider.credentials()); () when it cannot be read
    (the guards then fall back to the credential naming rule)."""
    try:
        from integrations import model_provider
        return tuple(model_provider.credentials())
    except Exception:                                              # noqa: BLE001
        return ()


def _app_names(env: dict) -> list:
    import re
    pattern = re.compile(r"^APP_(USER_[A-Z0-9_]+|PASSWORD(_[A-Z0-9_]+)?)$")
    return [k for k in env if pattern.match(k)]


def credential_roles(name: str, token_var: str = "") -> tuple:
    """The roles a variable is a credential of; () for any other variable."""
    if name == AGENT_TOKEN:
        return ("agent",)
    if name in (RUN_TOKEN, RUN_REPO):
        return ("run",)
    if name in _llm_keys():
        return ("llm",)
    if _app_names({name: ""}):
        return ("app",)
    if token_var and name == token_var:
        return ("agent", "run")
    return ()


def _tracker_vars() -> Optional[set]:
    """Every variable the configured tracker's adapter declares (its URL and
    account as well as its token): no step holds them by role, so none may be
    in reach of the pull request's code. None (and said in the log) when the
    adapter cannot be read - the guards then fail closed."""
    try:
        from integrations import tracker
        return set(tracker.required_env()) | set(tracker.optional_env())
    except Exception as e:                                         # noqa: BLE001
        print(f"qa job: the tracker's variables could not be read ({type(e).__name__}: {e})",
              file=sys.stderr, flush=True)
        return None


def _foreign(name: str, step: "Step", token_var: str) -> bool:
    """`name` is a credential `step` does not hold: one of a runner role it
    does not name, or any variable named like a credential (core.redaction)
    that no role of the step covers - so a tool's token is caught even when
    its adapter cannot say its name."""
    from core.redaction import is_credential_name
    roles = credential_roles(name, token_var)
    if roles:
        return not set(roles) & set(step.creds)
    return is_credential_name(name)


def untrusted_exposure(step: "Step", env: dict) -> list:
    """The credentials of a role `step` does not hold - and the tracker's
    settings - that the job's process, and so the pipeline step that started
    it, holds, when the step runs the pull request's code ([] otherwise)."""
    if not step.untrusted:
        return []
    host, tracker = _host_vars(), _tracker_vars()
    unread = [f"(the {what}'s variables could not be read)"
              for what, got in (("repository host", host), ("tracker", tracker)) if got is None]
    token_var = host[0] if host else ""
    return unread + sorted(k for k, v in env.items() if v and (
        k in (tracker or ()) or _foreign(k, step, token_var)))


def _refuse_foreign_credentials(step: "Step", exported: dict) -> dict:
    """What a step hands on, without the credentials of a role it does not
    hold: a step without the role never had them, so a value it sets is not
    the job's (12 Dec 2026, PR #721: the unit gate's test values for
    APP_PASSWORD reached the browser run and replaced the real logins)."""
    host = _host_vars()
    token_var = host[0] if host else ""
    refused = sorted(k for k in exported if _foreign(k, step, token_var))
    if refused:
        print(f"{step.name}: not handed on - {', '.join(refused)}: a credential of a role "
              f"this step does not hold", flush=True)
    return {k: v for k, v in exported.items() if k not in refused}


def _host_vars() -> Optional[tuple]:
    """(token variable, repository variable) of the configured repository
    host's adapter. None when it cannot be told - said in the log - and the
    guards then fail closed: no step gets a variable named like a credential
    that its roles do not cover (no tool's names are guessed here)."""
    try:
        from integrations import repo_host
        return repo_host.credentials()
    except Exception as e:                                         # noqa: BLE001
        print(f"qa job: the repository host's credential variables could not be read "
              f"({type(e).__name__}: {e}) - no step gets a credential its roles do not "
              f"cover", file=sys.stderr, flush=True)
        return None


# Set in a step's environment: the credentials the job holds that the step's
# roles do not name, by name only (step_env).
WITHHELD = "QA_WITHHELD_SETTINGS"


def step_env(step: Step, c: Ctx, host_vars: Optional[tuple] = None) -> dict:
    """The environment `step` runs with: the job's, without every credential
    its roles do not name, plus its own variables."""
    unknown = set(step.creds) - set(ROLES)
    if unknown:
        raise ValueError(f"step {step.id}: unknown credential role(s) {sorted(unknown)}")
    host = host_vars if host_vars is not None else _host_vars()
    token_var, repo_var = host if host else ("", "")
    env = {**c.base_env, **c.env}
    held = {AGENT_TOKEN: env.pop(AGENT_TOKEN, ""), RUN_TOKEN: env.pop(RUN_TOKEN, ""),
            RUN_REPO: env.pop(RUN_REPO, "")}
    host_token = env.pop(token_var, "") if token_var else ""
    llm = {k: env.pop(k) for k in _llm_keys() if k in env}
    app = {k: env.pop(k) for k in _app_names(env)}
    if "llm" in step.creds:
        env.update(llm)
    if "app" in step.creds:
        env.update(app)
    # The names - never the values - of the credentials the job holds and
    # this step does not get: a step that only checks a setting is set (the
    # Setup check) sees it without holding it.
    withheld = sorted(k for k, v in {**({} if "llm" in step.creds else llm),
                                     **({} if "app" in step.creds else app)}.items() if v)
    if withheld:
        env[WITHHELD] = ",".join(withheld)
    if token_var:
        if "agent" in step.creds:
            env[token_var] = held[AGENT_TOKEN] or host_token
        elif "run" in step.creds:
            env[token_var] = held[RUN_TOKEN] or host_token
            if repo_var and held[RUN_REPO]:
                env[repo_var] = held[RUN_REPO]
    if host is None:
        # Fail closed: the host's token cannot be told from the rest, so every
        # variable named like a credential that the step's roles do not cover
        # goes - the tracker's settings stay when its adapter names them.
        tracker = _tracker_vars() or set()
        env = {k: v for k, v in env.items()
               if k in tracker or k in llm or k in app or not _foreign(k, step, "")}
    env.update((step.env(c) if step.env else {}) or {})
    return {k: str(v) for k, v in env.items() if v is not None}


def argv_of(step: Step, c: Ctx) -> Optional[list]:
    argv = step.run(c) if callable(step.run) else list(step.run)
    return [str(a) for a in argv] if argv is not None else None


def show(argv: list) -> str:
    """argv as one line for a person (the plan, the log)."""
    import shlex
    return " ".join(shlex.quote(a) for a in argv)


# ── deciding ────────────────────────────────────────────────────

def plan(job: Job, event: str, inputs: Optional[dict] = None, branch: str = "",
         assume: Optional[dict] = None, phase: Optional[str] = None,
         env: Optional[dict] = None, payload: Optional[dict] = None,
         files: Optional[dict] = None) -> list:
    """The steps the job runs - [(step id, argv or None)] in order - when it
    starts on `event` with `inputs`. `assume`: {step id: {"outcome": ...,
    "outputs": {...}}} for the steps whose result a later condition reads
    (a step not named succeeds with no outputs); `files`: {path: True} for
    the files steps left (none is read from the disk)."""
    assume = assume or {}
    c = Ctx(event, inputs or {}, branch, base_env=env or {}, payload=payload,
            files=dict(files or {}))
    ran = []
    for step in job.steps:
        if phase and step.phase != phase:
            continue
        if not step.when(c):
            c.steps[step.id] = {"outcome": "skipped", "outputs": {}}
            continue
        ran.append((step.id, None if step.do else argv_of(step, c)))
        got = assume.get(step.id) or {}
        outcome = got.get("outcome", "success")
        c.steps[step.id] = {"outcome": outcome, "outputs": dict(got.get("outputs") or {})}
        c.env.update(got.get("env") or {})
        if outcome == "failure" and not step.allow_failure:
            c.failed = True
    return ran


# ── running ─────────────────────────────────────────────────────

def _state_path(job: Job) -> Path:
    """One run attempt's phase state: a re-run on a reused runner keeps the
    run id, never the attempt."""
    run = ci_env.run_id() or "local"
    attempt = ci_env.run_attempt() or "1"
    return Path(tempfile.gettempdir()) / f"qa-job-{job.name}-{run}-{attempt}.json"


def _read_dotenv(path: Path) -> dict:
    values: dict = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return values
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            values[k.strip()] = v
    return values


def _kill_group(proc) -> None:
    """Stop the step and everything it started (pytest-xdist's workers, say):
    each step runs in a process group of its own."""
    import signal
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, AttributeError):          # gone already, or no process groups
        proc.kill()


def _run_plain(argv: list, env: dict, cwd, timeout: Optional[int] = None) -> int:
    """subprocess.run's exit code, with the step's whole process group
    stopped at its timeout (subprocess.TimeoutExpired raised) or when the job
    itself is interrupted."""
    proc = subprocess.Popen(argv, env=env, cwd=cwd, start_new_session=True)
    try:
        return proc.wait(timeout=timeout)
    except BaseException:
        _kill_group(proc)
        proc.wait()
        raise


def _tee(argv: list, env: dict, cwd, log: Optional[Path] = None,
         timeout: Optional[int] = None) -> tuple:
    """Run argv, printing its output as it comes (and writing it to `log`);
    (exit code, the output). `timeout`: seconds, as subprocess.run's - the
    process is stopped and subprocess.TimeoutExpired raised, so a step that
    keeps its output stops like one that does not."""
    import threading
    lines, stopped = [], threading.Event()
    out = open(log, "w", encoding="utf-8") if log else None
    try:
        with subprocess.Popen(argv, env=env, cwd=cwd, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, bufsize=1,
                              start_new_session=True) as proc:
            def _stop():
                stopped.set()
                _kill_group(proc)
            watchdog = threading.Timer(timeout, _stop) if timeout else None
            if watchdog:
                watchdog.daemon = True
                watchdog.start()
            try:
                for line in proc.stdout:
                    print(line, end="", flush=True)
                    lines.append(line)
                    if out:
                        out.write(line)
                proc.wait()
            except BaseException:
                _kill_group(proc)
                raise
            finally:
                if watchdog:
                    watchdog.cancel()
    finally:
        if out:
            out.close()
    if stopped.is_set():
        raise subprocess.TimeoutExpired(argv, timeout, output="".join(lines))
    return proc.returncode, "".join(lines)


def run(job: Job, phase: Optional[str] = None, base_env: Optional[dict] = None) -> int:
    """Run the job (or one of its phases). Exit code 1 when a step not
    allowed to fail failed in this phase, else 0."""
    phases = job.phases
    if phase is not None and phase not in phases:
        print(f"qa job {job.name}: no phase {phase!r} (phases: {', '.join(phases)})",
              file=sys.stderr)
        return 2
    state_file = _state_path(job)
    first = phase is None or phase == phases[0]
    saved = {}
    if first:
        state_file.unlink(missing_ok=True)      # a run that stopped before its end left it
    else:
        try:
            saved = json.loads(state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
    c = Ctx(saved.get("event") or ci_env.event_name(),
            saved.get("inputs") if "inputs" in saved else ci_env.inputs(),
            saved.get("branch") or ci_env.branch(), saved.get("steps"),
            bool(saved.get("failed")), saved.get("env"), base_env,
            saved.get("payload") if "payload" in saved else ci_env.payload())
    # A step of the pipeline file before this phase failed (QA_JOB_STATUS: the
    # CI system's job status, e.g. GitHub's job.status): the phase's steps run
    # as they would after a failed step - only those that run always.
    env_now = os.environ if base_env is None else base_env
    if (env_now.get(JOB_STATUS) or "").strip().lower() == "failure":
        c.failed = True
    failed_here = False
    workdir = Path(tempfile.mkdtemp(prefix=f"qa-job-{job.name}-"))
    for step in job.steps:
        if phase is not None and step.phase != phase:
            continue
        try:
            wanted = step.when(c)
            argv = None if step.do or not wanted else argv_of(step, c)
            note = (step.say(c) if step.say else "") if wanted else ""
        except Exception as e:                                     # noqa: BLE001
            # One step's setup failing fails that step, as GitHub failed one
            # step: the always-steps, the exports and the state still happen.
            print(ci_env.annotation("error", f"qa job {job.name}: '{step.name}' could not be "
                                    f"prepared ({type(e).__name__}: {e})"), flush=True)
            c.steps[step.id] = {"outcome": "failure", "outputs": {}}
            if not step.allow_failure:
                failed_here = c.failed = True
            continue
        if not wanted:
            c.steps[step.id] = {"outcome": "skipped", "outputs": {}}
            continue
        exposed = untrusted_exposure(step, {**dict(env_now), **c.env})
        if exposed:
            print(ci_env.annotation(
                "error", f"qa job {job.name}: '{step.name}' runs the pull request's code, but "
                f"this process holds {', '.join(exposed)} - the pipeline must not hand them to "
                f"the step that runs it. Not run."), flush=True)
            c.steps[step.id] = {"outcome": "failure", "outputs": {}}
            failed_here = c.failed = True
            continue
        print(ci_env.group_start(step.name), flush=True)
        if note:
            print(note, flush=True)
        outcome, outputs, exported = "success", {}, {}
        if step.do:
            try:
                outcome = "success" if step.do(c) == 0 else "failure"
            except Exception as e:                                 # noqa: BLE001
                print(f"{step.name}: {e}", flush=True)
                outcome = "failure"
        elif argv is not None:
            out_file, env_file = workdir / f"{step.id}.out", workdir / f"{step.id}.env"
            try:
                env = {**step_env(step, c), OUTPUT_FILE: str(out_file), ENV_FILE: str(env_file)}
            except Exception as e:                                 # noqa: BLE001
                print(f"{step.name}: could not be prepared ({type(e).__name__}: {e})", flush=True)
                env = None
            if env is not None and step.untrusted:
                # The pull request's code hands nothing on: no environment for
                # later steps, none of the CI system's channels (a variable it
                # set - LD_PRELOAD, PYTHONPATH - would reach steps that hold a
                # token). Its outputs (the framework's own, e.g. exit_code) stay.
                for name in (ENV_FILE, *ci_env.write_channels()):
                    env.pop(name, None)
        if argv is not None and env is None:
            outcome = "failure"
        elif argv is not None:
            real = [sys.executable if argv[0] == PYTHON else argv[0], *argv[1:]]
            print(f"$ {show(argv)}", flush=True)
            cwd = (step.cwd(c) if step.cwd else None) or None
            for folder in step.dirs:
                Path(cwd or ".", folder).mkdir(parents=True, exist_ok=True)
            for name in step.remove:
                Path(cwd or ".", name).unlink(missing_ok=True)
            try:
                if step.summary or step.log:
                    code, text = _tee(real, env, cwd,
                                      Path(cwd or ".", step.log) if step.log else None,
                                      step.timeout_s)
                    if callable(step.summary):
                        text = (f"## {step.summary(c)}\n\n```\n{text}"
                                f"{'' if text.endswith(chr(10)) or not text else chr(10)}```")
                    if step.summary:
                        ci_env.add_summary(text)
                else:
                    code = _run_plain(real, env, cwd, step.timeout_s)
            except subprocess.TimeoutExpired:
                print(f"{step.name}: stopped after {step.timeout_s} s", flush=True)
                code = 124
            except OSError as e:
                print(f"could not start: {e}", flush=True)
                code = 127
            outcome = "success" if code == 0 or step.record_code else "failure"
            outputs = _read_dotenv(out_file)
            exported = ({} if step.untrusted
                        else _refuse_foreign_credentials(step, _read_dotenv(env_file)))
            if step.record_code:
                outputs["code"] = str(code)
        print(ci_env.group_end(), flush=True)
        c.steps[step.id] = {"outcome": outcome, "outputs": outputs}
        c.env.update(exported)
        if outcome == "failure":
            if step.allow_failure:
                print(ci_env.annotation("warning", f"{step.name}: failed (allowed to fail)"),
                      flush=True)
            else:
                print(ci_env.annotation("error", f"{step.name}: failed"), flush=True)
                c.failed = failed_here = True
    # the values the pipeline file reads, and the environment later CI steps need
    known = {}
    for name, fn in job.exports.items():
        try:
            known[name] = fn(c)
        except Exception as e:                                     # noqa: BLE001
            # A value the pipeline file reads that cannot be told (a broken
            # setting, say) fails the job visibly - never a silent default.
            print(ci_env.annotation("error", f"qa job {job.name}: the value '{name}' could not "
                                    f"be read ({type(e).__name__}: {e})"), flush=True)
            failed_here = c.failed = True
    ci_env.set_outputs({k: v for k, v in known.items() if v is not None})
    forwarded = {k: c.env[k] for k in job.forward_env if k in c.env}
    if forwarded:
        ci_env.export_env(forwarded)
    last = phase is None or phase == phases[-1]
    if last:
        try:
            state_file.unlink()
        except OSError:
            pass
    else:
        state_file.write_text(json.dumps(c.state()), encoding="utf-8")
    return 1 if failed_here else 0
