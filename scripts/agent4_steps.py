"""Agent 4's pipeline steps as commands any CI system runs.

Agent 4 (the Runner) decides whether a change needs the browser tests, refuses
unsafe test code, chooses the tests, waits for its turn on the live
application, runs and retries them, and builds the Allure report. Those steps
were shell inside the GitHub Actions workflow (agent4_runner.yml); here they
are one module, so GitHub Actions, GitLab CI, Azure Pipelines or Jenkins run
the same logic (KNOWN_LIMITATIONS L73): the CI file keeps only its trigger,
its conditions and its caches.

    python -m scripts.agent4_steps test-run              workers, browsers, takes_turns, ...
    python -m scripts.agent4_steps push-changes          inventory=true|false
    python -m scripts.agent4_steps pr-changes --pr N     e2e=true|false
    python -m scripts.agent4_steps safety --pr N         exit 1 on unsafe test code
    python -m scripts.agent4_steps select --pr N         file=reports/selection.json
    python -m scripts.agent4_steps wait --branch B       waits for earlier runs
    python -m scripts.agent4_steps run                   exit_code=<pytest's>
    python -m scripts.agent4_steps retry                 the failed tests once more
    python -m scripts.agent4_steps allure-history        the trend, from the store
    python -m scripts.agent4_steps allure                the report (and its link)

Outputs go through core.ci_env (GITHUB_OUTPUT, an Azure variable, or the
QA_OUTPUT_FILE dotenv); the run, commit, pull request and branch come from
core.ci_env too, and the repository host through its dependency-free module
(integrations.repo_host.light()). Every decision fails OPEN - when a fact
cannot be read the browser tests run: over-running costs minutes, skipping
ships an untested change. `push-changes` and `pr-changes` run before the
dependencies are installed: standard library only there.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import ci_env                                          # noqa: E402

# Files READ WHILE A TEST RUNS. Changing any of them changes what the existing
# browser tests do, with no code change at all:
#   app_inventory/       BasePage.sel() resolves every selector here
#   config/config.yaml   base_url, browser.timeout, headless
#   pages/base_page.py   every page object inherits it
#   tests/**conftest.py  the browser, the fixtures, the credentials
# Deliberately ABSENT: prompts/ and core/app_context.py - inputs to the AGENTS,
# not to a test run: they shape what is generated next, not code that exists.
# The criterion is "is this read at test runtime", not "is this an agent input".
PUSH_RUNTIME = re.compile(r"^(app_inventory/|config/config\.yaml|pages/base_page\.py|"
                          r"tests/conftest\.py|tests/step_defs/conftest\.py)")

# pytest re-runs a test whose failure is the application's own HTTP 5xx/429
# (a transient server error), twice, 20 s apart.
RERUN_ARGS = ["--reruns", "2", "--reruns-delay", "20", "--only-rerun", r"HTTP (5[0-9][0-9]|429)\b"]

ALLURE_VERSION = "2.30.0"
# The release archive's SHA-256: a download that differs is refused, as the
# Python dependencies are installed with --require-hashes.
ALLURE_SHA256 = {"2.30.0": "8d87629caee2b76303c2b5999b13c747962a661855228daf3190c25f7f3e8a05"}  # pragma: allowlist secret
ALLURE_URL = ("https://github.com/allure-framework/allure2/releases/download/"
              "{v}/allure-{v}.tgz")


def _say(text: str) -> None:
    print(text, flush=True)


def _project_relative(paths: list[str]) -> list[str]:
    """Paths as the project sees them: QA_PROJECT_PATH stripped, files outside
    the project dropped (scripts/qa_project.py); the root project keeps all."""
    from scripts.pr_files import project_relative
    return project_relative(paths, os.environ.get("QA_PROJECT_PATH", ""))


def _host():
    from integrations.repo_host import light
    return light()


def pr_files(pr, without_removed: bool = False) -> list[str] | None:
    """The pull request's changed paths, or None when the host could not say."""
    host = _host()
    if host is None or not hasattr(host, "pr_files"):
        return None
    try:
        return list(host.pr_files(pr, include_removed=not without_removed))
    except Exception as e:                                         # noqa: BLE001
        _say(f"could not read pull request {pr}: {type(e).__name__}: {e}")
        return None


def pr_labels(pr) -> list[str]:
    host = _host()
    try:
        return list(host.pr_labels(pr)) if host is not None and hasattr(host, "pr_labels") else []
    except Exception:                                              # noqa: BLE001
        return []


# ── does this change need the browser tests? ────────────────────

def push_changes(before: str, head: str, run=None) -> bool:
    """A push: True when a file read at test runtime changed (or it cannot
    be told - no usable before-commit, or one outside a shallow clone)."""
    run = run or subprocess.run             # resolved when called, not at import
    if not before:
        _say("no usable before-commit; running the E2E to be safe")
        return True
    if run(["git", "cat-file", "-e", f"{before}^{{commit}}"], capture_output=True).returncode:
        _say("before-commit outside this shallow clone; running the E2E to be safe")
        return True
    diff = run(["git", "diff", "--name-only", before, head or "HEAD"],
               capture_output=True, text=True)
    if diff.returncode:
        _say("could not diff the push; running the E2E to be safe")
        return True
    hits = [f for f in diff.stdout.splitlines() if PUSH_RUNTIME.search(f)]
    if hits:
        _say("runtime-affecting change - the E2E will run:")
        for f in hits:
            _say(f"    {f}")
        return True
    _say("no runtime-affecting change - unit tests only")
    return False


def pr_changes(pr) -> bool:
    """A pull request: False only when every changed file is one no test
    reads (core/test_runtime.py: prompts, docs, Markdown)."""
    files = pr_files(pr)
    if files is None:
        _say("could not list the pull request's files; running the E2E to be safe")
        return True
    _say("changed files:")
    for f in files:
        _say(f"    {f}")
    try:
        from core.test_runtime import runs_app_tests
        verdict = runs_app_tests(_project_relative(files))
    except Exception as e:                                         # noqa: BLE001
        _say(f"the runtime rule failed ({type(e).__name__}); running the E2E to be safe")
        return True
    _say("a file read at test runtime changed (or none listed) - the E2E will run" if verdict
         else "only prompts, docs or Markdown changed - unit tests only")
    return verdict


# ── S1: refuse unsafe test code before the browser run ──────────

def safety(pr) -> int:
    from scripts import check_code_safety
    files = pr_files(pr, without_removed=True)
    if files is None:
        _say("could not list the pull request's files - checking every test-code file")
        return check_code_safety.main(["--all"])
    # As the paths would arrive on stdin: none listed is "nothing to check".
    import io
    stdin, sys.stdin = sys.stdin, io.StringIO("\n".join(_project_relative(files)))
    try:
        return check_code_safety.main(["--stdin"])
    finally:
        sys.stdin = stdin


# ── the tests this pull request needs ──────────────────────────

def select(pr, out: str = "reports/selection.json") -> str:
    """Writes the selection; returns its path when tests were selected
    (else "" - every test runs). Labels are read now, not from the event:
    adding one and re-running the job must see it."""
    from scripts import select_tests
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    files = _project_relative(pr_files(pr) or [])
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as fh:
        fh.write("\n".join(files) + ("\n" if files else ""))
        changed = fh.name
    try:
        select_tests.main(["--files", changed, "--labels", ",".join(pr_labels(pr)), "--out", out])
    finally:
        os.unlink(changed)
    try:
        import json
        mode = json.loads(Path(out).read_text(encoding="utf-8")).get("mode")
    except (OSError, ValueError):
        mode = None
    return out if mode == "selected" else ""


# ── take turns on the live application ─────────────────────────

def wait_for_turn(me: int, branch: str, max_wait: int = 900, interval: int = 30,
                  runs=None, clock=time.time, sleep=time.sleep) -> str:
    """Waits while an earlier run of this pipeline for another pull request
    (or the nightly run) is still going; gives up after `max_wait` seconds.
    Returns why it stopped: "turn", "timeout", or "unknown" (the runs could
    not be read - never a reason to wait)."""
    from scripts.e2e_turn import runs_ahead
    if runs is None:
        from core.ops_settings import section
        pipeline = section("pipelines")["files"]["agent4_run"]
        host = _host()
        if host is None or not hasattr(host, "pipeline_runs"):
            _say("the repository host lists no pipeline runs here - not waiting")
            return "unknown"
        runs = lambda: host.pipeline_runs(pipeline)              # noqa: E731
    deadline = clock() + max_wait
    while True:
        try:
            ahead = runs_ahead(me, branch, runs())
        except Exception as e:                                     # noqa: BLE001
            _say(f"could not list the runs ({type(e).__name__}: {e}) - not waiting")
            return "unknown"
        if not ahead:
            _say("no earlier pull request is testing - our turn")
            return "turn"
        if clock() >= deadline:
            ci_env.annotate("warning", f"Waited {max_wait}s for run(s) "
                            f"{' '.join(map(str, ahead))}; running the tests anyway.")
            return "timeout"
        _say(f"waiting for earlier run(s): {' '.join(map(str, ahead))}")
        sleep(interval)


# ── how the tests run ──────────────────────────────────────────

def test_run_settings() -> dict | None:
    """test_run and the QA_ENV profile as step outputs (core/test_run.py);
    None when QA_ENV names no profile - the run stops there."""
    import contextlib
    import io
    from core import test_run
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = test_run.main([])
    text = buf.getvalue()
    _say(text.rstrip())
    if code:
        return None
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


# ── the browser run and its retry ──────────────────────────────

def _parallel(workers) -> list[str]:
    try:
        n = int(workers or 1)
    except (TypeError, ValueError):
        n = 1
    return ["-n", str(n)] if n > 1 else []


def run_tests(workers=1, run=None) -> int:
    """pytest over tests/step_defs (the selection is read from
    AGENT4_SELECTION by the conftest); returns its exit code - the verdict
    is decided later (finalise_junit --verdict), never here."""
    run = run or subprocess.run             # resolved when called, not at import
    cmd = [sys.executable, "-m", "pytest", "tests/step_defs/", *_parallel(workers),
           "--html=reports/pytest-report.html", "--self-contained-html",
           "--junit-xml=reports/junit.xml", *RERUN_ARGS, "-v"]
    code = run(cmd).returncode
    _say(f"pytest exited with {code}")
    return code


def retry_failed(workers=1, max_retried: int = 100, run=None) -> int:
    """Once more, the tests that failed - none when more than `max_retried`
    failed (a broken application, not flaky tests)."""
    run = run or subprocess.run             # resolved when called, not at import
    from scripts.finalise_junit import count_failed
    failed = count_failed(Path("reports/junit.xml"))
    _say(f"failed tests: {failed}")
    if failed < 1 or failed > max_retried:
        _say(f"not retrying ({failed} failed; the limit is {max_retried})")
        return 0
    code = run([sys.executable, "-m", "pytest", "tests/step_defs/", *_parallel(workers),
                "--last-failed", "--last-failed-no-failures", "none",
                "--junit-xml=reports/junit-retry.xml", "-v"]).returncode
    _say(f"the retry exited with {code}")
    return code


# ── the Allure report ──────────────────────────────────────────

def allure_history(run=None) -> str:
    """The trend: history kept by a cache restore, else the results store's
    `allure-history` (reporting.store_branch). Returns where it came from."""
    run = run or subprocess.run             # resolved when called, not at import
    target = Path("reports/allure-report/history")
    if (target / "history-trend.json").is_file():
        _say("History restored from the cache.")
        return "cache"
    try:
        from core.ops_settings import section
        branch = section("reporting").get("store_branch") or ""
    except Exception:                                              # noqa: BLE001
        branch = ""
    if branch and not run(["git", "fetch", "-q", "--depth", "1", "origin", branch],
                          capture_output=True).returncode \
            and not run(["git", "cat-file", "-e", "FETCH_HEAD:allure-history"],
                        capture_output=True).returncode:
        archive = run(["git", "archive", "FETCH_HEAD", "allure-history"], capture_output=True)
        if not archive.returncode:
            with tempfile.TemporaryDirectory() as tmp:
                import io
                with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
                    tar.extractall(tmp, filter="data")
                target.mkdir(parents=True, exist_ok=True)
                shutil.copytree(Path(tmp) / "allure-history", target, dirs_exist_ok=True)
            _say(f"History restored from the {branch} branch.")
            return "store"
    _say("No Allure history yet.")
    return ""


def _allure_cli(version: str = ALLURE_VERSION, root: str | Path | None = None) -> Path:
    """The pinned Allure command line, under `root` - QA_ALLURE_HOME when set
    (the container image installs it at build time, so a run needs no
    download), else the temp folder, where it is fetched once and checked
    against its SHA-256."""
    import urllib.request
    root = Path(root or os.environ.get("QA_ALLURE_HOME") or tempfile.gettempdir())
    home = root / f"allure-{version}"
    cli = home / "bin" / "allure"
    if not cli.is_file():
        import hashlib
        root.mkdir(parents=True, exist_ok=True)
        tgz = root / f"allure-{version}.tgz"
        urllib.request.urlretrieve(ALLURE_URL.format(v=version), tgz)     # noqa: S310
        digest = hashlib.sha256(tgz.read_bytes()).hexdigest()
        if digest != ALLURE_SHA256.get(version):
            tgz.unlink(missing_ok=True)
            raise RuntimeError(f"the Allure {version} archive's SHA-256 is {digest}, "
                               f"not the pinned {ALLURE_SHA256.get(version)} - not used")
        with tarfile.open(tgz) as tar:
            tar.extractall(root, filter="tar")
        tgz.unlink(missing_ok=True)
    return cli


def allure_report(artifact: str = "", run=None, cli=None) -> int:
    """reports/allure-report (the site) and reports/allure-single (one
    self-contained file), with the trend carried over; a job-summary line
    names the artifact to download."""
    run = run or subprocess.run             # resolved when called, not at import
    results = Path("reports/allure-results")
    if not results.is_dir():
        _say("No allure-results; skipping.")
        return 0
    # conftest copies history into allure-results before the run, but a cache
    # restore lands afterwards - so carry it here too (twice is harmless).
    history = Path("reports/allure-report/history")
    if history.is_dir():
        shutil.copytree(history, results / "history", dirs_exist_ok=True)
    # Only the tests this run reported stay in the history (it reached 11 MB
    # with tests that no longer write Allure results).
    try:
        from scripts.prune_allure_history import main as prune
        prune([str(results)])
    except Exception as e:                                         # noqa: BLE001
        _say(f"history not pruned ({type(e).__name__})")
    allure = str(cli or _allure_cli())
    for out, extra in (("reports/allure-report", []), ("reports/allure-single", ["--single-file"])):
        code = run([allure, "generate", str(results), "-o", out, "--clean", *extra]).returncode
        if code:
            return code
    ci_env.add_summary("### Allure report\n\n"
                       f"Download the **{artifact or 'test report'}** artifact below and open\n"
                       "`allure-single/index.html` - it is self-contained and needs no server.\n")
    return 0


# ── the command line ───────────────────────────────────────────

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="step", required=True)
    sub.add_parser("test-run", help="how the tests run: test_run and the QA_ENV profile")
    p = sub.add_parser("push-changes", help="a push: did a file read at test runtime change?")
    p.add_argument("--before", default=None, help="the commit before the push (default: the CI's)")
    p.add_argument("--head", default=None, help="the pushed commit (default: the CI's)")
    for name, what in (("pr-changes", "can this pull request change a test result?"),
                       ("safety", "refuse unsafe test code (S1)"),
                       ("select", "choose the tests this pull request needs")):
        p = sub.add_parser(name, help=what)
        p.add_argument("--pr", default=None, help="the pull request (default: the CI's)")
        if name == "select":
            p.add_argument("--out", default="reports/selection.json")
    p = sub.add_parser("wait", help="wait while earlier pull requests' browser runs go on")
    p.add_argument("--me", type=int, default=None, help="this run's id (default: the CI's)")
    p.add_argument("--branch", default=None, help="this run's branch (default: the CI's)")
    p.add_argument("--max-wait", type=int, default=int(os.environ.get("MAX_WAIT_SECONDS") or 900))
    for name in ("run", "retry"):
        p = sub.add_parser(name, help="the browser tests" if name == "run" else "the failed tests once more")
        p.add_argument("--workers", default=os.environ.get("WORKERS") or "1")
        if name == "retry":
            p.add_argument("--max-retried", type=int,
                           default=int(os.environ.get("MAX_RETRIED_TESTS") or 100))
    sub.add_parser("allure-history", help="the Allure trend, from a cache or the results store")
    p = sub.add_parser("allure", help="the Allure report")
    p.add_argument("--artifact", default="", help="the artifact the report is uploaded in")
    args = ap.parse_args(argv)

    def pr():
        return args.pr or ci_env.pull_request_number() or os.environ.get("PR_NUMBER")

    if args.step == "test-run":
        found = test_run_settings()
        if found is None:
            return 1
        ci_env.set_outputs(found)
        return 0
    if args.step == "push-changes":
        changed = push_changes(args.before if args.before is not None else ci_env.before_sha(),
                               args.head or ci_env.commit_sha())
        ci_env.set_outputs({"inventory": "true" if changed else "false"})
        return 0
    if args.step == "pr-changes":
        ci_env.set_outputs({"e2e": "true" if pr_changes(pr()) else "false"})
        return 0
    if args.step == "safety":
        return safety(pr())
    if args.step == "select":
        chosen = select(pr(), args.out)
        if chosen:
            ci_env.set_outputs({"file": chosen})
        return 0
    if args.step == "wait":
        me = args.me or int(ci_env.run_id() or 0)
        branch = args.branch or ci_env.pr_head_branch() or ci_env.branch()
        wait_for_turn(me, branch, args.max_wait)
        return 0
    if args.step == "run":
        ci_env.set_outputs({"exit_code": str(run_tests(args.workers))})
        return 0
    if args.step == "retry":
        retry_failed(args.workers, args.max_retried)
        return 0
    if args.step == "allure-history":
        allure_history()
        return 0
    if args.step == "allure":
        return allure_report(args.artifact)
    return 2


if __name__ == "__main__":
    sys.exit(main())
