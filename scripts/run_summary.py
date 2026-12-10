"""Agent 4's run summary: each junit report's result, its failures with their
cause and fix, the outages and flaky tests apart, and why the browser did or
did not run - written to the CI's job summary (core.ci_env; the log where the
CI has none).

    python -m scripts.run_summary

Inputs (environment, set by the pipeline step):
  SUMMARY_REPORTS        "path|Heading" entries separated by ";" (default
                         reports/junit.xml|Test Results)
  E2E_EVENT              push | pull_request | ...
  E2E_DETECTOR           the push's runtime-change verdict (true | false)
  E2E_DETECTOR_OUTCOME   that step's outcome (failure | success | ...)
  E2E_PR_VERDICT         the pull request's verdict (false: unit tests only)
  E2E_SAFETY             the code-safety step's outcome
  E2E_SETUP              the browser set-up step's outcome

Moved out of .github/workflows/agent4_runner.yml (9 Dec 2026, tool
neutrality): the logic is Python any CI runs, not script text inside one CI's
pipeline file. Never fails the job.
"""
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from core import ci_env

try:
    from core import junit_marks
except Exception:
    junit_marks = None

def render(junit_path, scope):
    """Markdown lines for one junit file, plus a one-line console echo.

    Never raises: a missing or corrupt report becomes a reported failure,
    not a traceback that buries the cause it was meant to surface.
    """
    if not junit_path.exists():
        print(f"{scope}: no report at {junit_path}")
        return [f"## \u274c {scope}", "",
                f"**No report found at `{junit_path}`.** That step produced no "
                "report - see its output above for the actual error.", ""]
    try:
        tree = ET.parse(junit_path)
    except ET.ParseError as exc:
        print(f"{scope}: unreadable report {junit_path} ({exc})")
        return [f"## \u274c {scope}", "",
                f"**Unreadable report `{junit_path}`** ({exc}). The run almost "
                "certainly crashed mid-write - see the step output above.", ""]

    root = tree.getroot()
    suites = root.findall("testsuite") if root.tag == "testsuites" else [root]

    total = sum(int(s.get("tests", 0)) for s in suites)
    failures = sum(int(s.get("failures", 0)) for s in suites)
    errors = sum(int(s.get("errors", 0)) for s in suites)
    skipped = sum(int(s.get("skipped", 0)) for s in suites)
    duration = sum(float(s.get("time", 0)) for s in suites)
    passed = total - failures - errors - skipped

    # F-7: a failure marked `outage` (scripts/finalise_junit.py) says
    # the application was unavailable - counted and listed apart, so a
    # 503 burst never reads as N broken tests.
    outage_cases = [c for suite in suites for c in suite.findall("testcase")
                    if junit_marks is not None and junit_marks.is_outage(c)]
    # F-19: passed only when retried once - passed, but named.
    flaky_cases = [c for suite in suites for c in suite.findall("testcase")
                   if junit_marks is not None and junit_marks.is_flaky(c)]
    outage_failed = sum(1 for c in outage_cases if c.find("failure") is not None)
    outage_n = len(outage_cases)
    failures -= outage_failed
    errors -= outage_n - outage_failed

    if total == 0:
        # pytest wrote a report but collected nothing - a collection error or
        # a bad path filter. Never report that as green.
        status_emoji, status_text = "\u26a0\ufe0f", "No tests were collected"
    elif failures == 0 and errors == 0 and outage_n == 0:
        status_emoji, status_text = "\u2705", f"All {total} tests passed"
        if flaky_cases:
            status_text += f" ({len(flaky_cases)} only on the retry - flaky)"
    elif failures == 0 and errors == 0:
        status_emoji = "\u26a0\ufe0f"
        status_text = (f"No test failed, but {outage_n} of {total} could not be "
                       "judged: the application was unavailable")
    else:
        status_emoji = "\u274c"
        status_text = f"{failures + errors} of {total} tests failed"
        if outage_n:
            status_text += (f" ({outage_n} more could not be judged: the "
                            "application was unavailable)")

    lines = [f"## {status_emoji} {scope}", "",
             f"**{status_text}** in {duration:.2f}s", "",
             "| Status | Count |", "|---|---|",
             f"| \u2705 Passed | {passed} |",
             f"| \u274c Failed | {failures} |",
             f"| \U0001f4a5 Errored | {errors} |",
             f"| \u23ed\ufe0f Skipped | {skipped} |"]
    if outage_n:
        lines.append(f"| \U0001f310 Application unavailable | {outage_n} |")
    if flaky_cases:
        lines.append(f"| \u267b\ufe0f Passed on the retry (flaky, in Passed) | "
                     f"{len(flaky_cases)} |")
    lines += [f"| **Total** | **{total}** |", ""]

    failed_cases = []
    for suite in suites:
        for case in suite.findall("testcase"):
            failure = case.find("failure")
            error = case.find("error")
            if failure is None and error is None:
                continue
            if case in outage_cases:
                continue
            issue = failure if failure is not None else error
            msg = (issue.get("message") or issue.text or "").strip()
            first_line = msg.splitlines()[0] if msg else "(no message)"
            if len(first_line) > 200:
                first_line = first_line[:197] + "..."

            # The DISPLAY line stays one line. The text handed to the
            # classifier does not: for the readiness-probe class the
            # message is only `assert False` and the sentence that
            # classifies it is in the captured log, which pytest.ini
            # now routes into <system-out> (junit_logging = log).
            # Reading the message alone reported these "unclassified".
            body = "\n".join(
                part for part in (msg, issue.text or "") if part)
            captured = "\n".join(
                (node.text or "")
                for tag in ("system-out", "system-err")
                for node in case.findall(tag))
            failed_cases.append(
                (f'{case.get("classname", "")}::{case.get("name", "")}',
                 first_line, body, captured))

    if failed_cases:
        # Each failure carries a CAUSE and a FIX, not just a message.
        # A raw Playwright error names what the framework was doing,
        # never what was wrong with the app, so this summary used to
        # say nothing actionable to anyone who had not spent a day
        # reading traces.
        #
        # diagnose_with_context, not diagnose: it widens into the
        # captured log ONLY when the traceback alone came back
        # unclassified, so every reading that is right today is
        # unchanged and the probe class stops falling through.
        try:
            from core.failure_diagnosis import diagnose_with_context
        except Exception as exc:
            diagnose_with_context = None
            import_error = exc
        lines += ["### Failures", ""]
        if diagnose_with_context is None:
            # Say so. A summary that silently drops the Cause/Fix
            # lines looks like a failure nobody could read, which is
            # the exact silence this whole mechanism exists to end.
            lines += [f"> Could not import the failure classifier "
                      f"(`{import_error}`), so the readings below "
                      f"are missing.", ""]
        for test_name, first_line, body, captured in failed_cases:
            lines += [f"- **`{test_name}`**", f"  - {first_line}"]
            if diagnose_with_context is not None:
                d = diagnose_with_context(body, captured)
                lines += [f"    - **Cause ({d.label}):** {d.cause}",
                          f"    - **Fix:** {d.remedy}"]
        lines.append("")

    if outage_cases:
        lines += ["### Application unavailable (not test failures)", "",
                  "These tests failed because the application refused or never "
                  "answered their requests, after the retries. They say nothing "
                  "about the change: check the application, then re-run.", ""]
        for case in outage_cases:
            issue = case.find("failure") if case.find("failure") is not None \
                else case.find("error")
            msg = ((issue.get("message") or issue.text or "").strip().splitlines()
                   or ["(no message)"])[0][:200]
            lines += [f'- **`{case.get("classname", "")}::{case.get("name", "")}`**',
                      f"  - {msg}"]
        lines.append("")

    if flaky_cases:
        lines += ["### Passed only on the retry (flaky)", "",
                  "Failed, then passed when run once more. Counted as passed and "
                  "recorded on the pipeline health issue; a test that keeps "
                  "appearing here is worth fixing.", ""]
        for case in flaky_cases:
            first = ""
            if junit_marks is not None:
                first = junit_marks.props(case).get("first_failure", "")
            lines += [f'- **`{case.get("classname", "")}::{case.get("name", "")}`**'
                      + (f" - first failure: {first[:200]}" if first else "")]
        lines.append("")

    print(f"{scope}: {total} total, {passed} passed, {failures} failed, "
          f"{errors} errored, {skipped} skipped, {outage_n} unavailable, "
          f"{duration:.2f}s")
    return lines



def _artifact_prefix() -> str:
    """The run report's artifact name (pipelines.agent4_report.artifact_prefix;
    its default when config.yaml cannot be read - a failed set-up has no YAML
    parser)."""
    from core.ops_settings import section
    return section("pipelines")["agent4_report"]["artifact_prefix"]


def main() -> int:
    # WHICH reports to summarise comes from the step env, never from logic here,
    # so this is one code path for every event. Format: "path|Heading" entries
    # separated by ";". The unit gate is listed FIRST on purpose: when it failed
    # on a PR its result was invisible in this summary, which showed only the app
    # tests - a red framework gate hidden behind an app-test verdict.
    spec = os.environ.get("SUMMARY_REPORTS") or "reports/junit.xml|Test Results"
    # `none`: no test was due (a client project's run with no browser test -
    # it has no unit gate). The reasons below still say why.
    if spec.strip().lower() == "none":
        spec = ""
    # The framework's own unit gate ran (its repository) - a client project's
    # copy of the workflow has none, so "only the unit suite ran" would be false.
    unit_gate = (os.environ.get("E2E_UNIT_GATE") or "true").strip().lower() != "false"
    only = "only the unit suite ran" if unit_gate else "no test ran"
    out = []
    for entry in [e.strip() for e in spec.split(";") if e.strip()]:
        path_str, _, scope = entry.partition("|")
        out += render(Path(path_str.strip()), scope.strip() or "Test Results")

    # Evidence pointer: reports/ is uploaded as the run artifact, and the page
    # fixture drops a screenshot, a video and a Playwright trace under
    # failure-evidence/ for every FAILED test. Nothing said so, so nobody looked.
    evidence = Path("reports/failure-evidence")
    shots = sorted(evidence.glob("*.png")) if evidence.is_dir() else []
    if shots:
        out += ["### Failure evidence", "",
                f"{len(shots)} failing test(s) captured a screenshot, a video and a "
                f"Playwright trace. Download the `{_artifact_prefix()}*` artifact from "
                "this run and open `reports/failure-evidence/`; view a trace with "
                "`playwright show-trace <file>.trace.zip`.", ""]

    # ── Why the browser did or did not run ──────────────────────
    # Three distinct cases, and conflating them is how a skipped E2E
    # reads as a passing one.
    event = os.environ.get("E2E_EVENT", "")
    verdict = (os.environ.get("E2E_DETECTOR") or "").strip()
    outcome = (os.environ.get("E2E_DETECTOR_OUTCOME") or "").strip()

    if event == "push":
        if outcome == "failure":
            out += ["> ⚠️ **The change detector failed**, so the app E2E "
                    "was run anyway rather than skipped. Its result is "
                    "above. Check the *Detect runtime-affecting changes* "
                    "step for the error — a force-push is the usual "
                    "cause, since the previous SHA is then unreachable.",
                    ""]
        elif verdict == "false":
            out += ["> ℹ️ **App E2E not run.** No runtime-affecting file "
                    f"changed in this push, so {only}. "
                    "The browser runs when `app_inventory/`, "
                    "`config/config.yaml`, `pages/base_page.py` or either "
                    "`conftest.py` changes — those are read while a test "
                    "runs, so editing them changes what the existing "
                    "tests do.",
                    ""]
        elif verdict == "true":
            out += ["> ✅ A runtime-affecting file changed, so the app "
                    + ("E2E ran as well as the unit suite." if unit_gate else "E2E ran."), ""]
        else:
            # Empty verdict with a non-failure outcome: the step was
            # skipped or produced nothing. The E2E failed open, so say so.
            out += ["> ⚠️ **The change detector produced no verdict**, so "
                    "the app E2E was run rather than skipped.", ""]

    if event == "pull_request" and (os.environ.get("E2E_PR_VERDICT") or "").strip() == "false":
        out += ["> ℹ️ **App E2E not run.** This pull request changes only "
                "prompts, docs or Markdown - nothing a test reads while it "
                f"runs - so {only}, and no result is "
                "posted to the tracker. Any other changed file runs the browser.",
                ""]

    if (os.environ.get("E2E_SAFETY") or "").strip() == "failure":
        out += ["> ⛔ **Unsafe test code refused (S1).** This pull request's test "
                "code reads the environment, starts a process, opens a "
                "connection, touches files or reaches the browser past the page "
                "objects. Nothing else ran - " + ("not the unit gate, " if unit_gate else "")
                + "not the browser "
                "run that has the application's login. Each use is annotated on "
                "its file and line (step *Refuse unsafe test code before the "
                "browser run*); remove it, or allow a reviewed need by name in "
                "`agents.agent2_coder.code_safety.allow`.", ""]

    due = not (event == "push" and verdict == "false") and not (
        event == "pull_request" and (os.environ.get("E2E_PR_VERDICT") or "").strip() == "false")
    if (due and (os.environ.get("E2E_SETUP") or "").strip() in ("failure", "skipped", "cancelled")
            and (os.environ.get("E2E_SAFETY") or "").strip() != "failure"):
        out += ["> ⛔ **App E2E not run: the setup failed.** A step before the "
                "browser run (installing the dependencies or the browser) failed, "
                "so no test ran and nothing was tested - this is not a test "
                "result. Open the failed step for the error and re-run the job.",
                ""]

    out += ["---", "_Generated by Agent 4 (Runner)._"]

    text = "\n".join(out)
    if not ci_env.add_summary(text):
        print(text)                    # no job summary in this CI: the log keeps it
    return 0


if __name__ == "__main__":
    sys.exit(main())
