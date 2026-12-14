"""One command for every agent and tool, for any CI system or a terminal (P1-9).

    python -m scripts.qa <command> [its own arguments]
    python -m scripts.qa agent1 --scan
    python -m scripts.qa agent2 --story PROJ-5 --dry-run
    python -m scripts.qa version

Each command runs the same module a GitHub workflow runs (`python -m
agents.agent1_analyst ...`), with the same arguments, the same exit code and
the same output - this is a name for it, not a second implementation. So the
agents run the same way from a terminal, a GitHub Actions job, GitLab CI,
Azure Pipelines, Jenkins or the container image (Dockerfile), wherever the
framework is on PYTHONPATH and the project is the working directory
(QA_PROJECT_ROOT, docs/UPGRADING.md).

The scheduling, the triggers and the secrets stay with the CI system: its job
sets the same environment variables a workflow sets (docs/GUIDE.md, the
environment table) and runs the command.
"""
from __future__ import annotations

import runpy
import sys

if __name__ == "__main__":                    # one module, however it is imported
    sys.modules.setdefault("scripts.qa", sys.modules[__name__])

# command -> (module, what it does). Every module is the one its workflow runs.
COMMANDS = {
    "agent0": ("agents.agent0_impact", "Agent 0: impact of a change story, PR code-change and drift checks"),
    "agent1": ("agents.agent1_analyst", "Agent 1: test cases from a story"),
    "agent1-coverage": ("agents.agent1_coverage", "Agent 1: coverage map for existing test cases"),
    "agent2": ("agents.agent2_coder", "Agent 2: code from approved test cases, as a pull request"),
    "agent2-fix": ("agents.agent2_review_fix", "Agent 2: the fix a pull request's reviewer asked for"),
    "agent3": ("agents.agent3_reviewer", "Agent 3: review a pull request (PR_NUMBER)"),
    "agent5": ("agents.agent5_reporter", "Agent 5: report a test run's results to the story"),
    "job": ("scripts.qa_job", "A pipeline job's steps, the same on every CI system (--list, --plan)"),
    "handoff": ("scripts.start_agent", "Start an agent's workflow while stories wait for it"),
    "done": ("scripts.close_merged_story", "Move a merged story to Done"),
    "setup": ("scripts.setup", "Set up a project, or check it is: settings, identity, labels, tracker, inventory"),
    "onboard": ("scripts.onboarding_check", "Check a project is ready (config, layout, inventory, notes)"),
    "sync": ("scripts.client_sync", "Copy the framework's runtime files into a project, or --check them"),
    "inventory": ("scripts.generate_inventory", "Draft an inventory from the live application"),
    "verify-inventory": ("scripts.check_inventory_staleness", "Check the inventory against the live application"),
    "health": ("scripts.pipeline_health_check", "The pipeline health check"),
    "safety": ("scripts.check_code_safety", "Refuse unsafe generated test code"),
    "select-tests": ("scripts.select_tests", "The tests a pull request's changes need"),
    "agent4-step": ("scripts.agent4_steps", "Agent 4's pipeline steps: test-run, push-changes, pr-changes, "
                                            "safety, select, wait, run, retry, allure-history, allure"),
    # Agent 4's run, after the browser: the report, the verdict and the triage
    "collapse-reruns": ("scripts.collapse_junit_reruns", "Agent 4: keep each re-run test's final attempt"),
    "app-probe": ("scripts.app_probe", "Agent 4: is the application up (gates the retry)"),
    "finalise": ("scripts.finalise_junit", "Agent 4: mark the run's flaky and unavailable tests; the verdict"),
    "run-summary": ("scripts.run_summary", "Agent 4: the run's summary"),
    "heal-selectors": ("scripts.heal_selectors", "Agent 4: propose a fix for a selector that changed"),
    "triage": ("scripts.triage_failures", "Agent 4: defects for failures on main"),
    "raise-defects": ("scripts.raise_pr_defects", "Defects for a pull request labelled raise-defect"),
    # Agent 0's reconciler and proposals, Agent 2's exploration
    "reconcile": ("scripts.impact_reconcile", "Agent 0: settle stories labelled impact-applied"),
    "propose-inventory": ("scripts.propose_inventory_update", "Agent 0: the inventory update a drift needs, as a pull request"),
    "explore": ("scripts.explore_missing_pages", "Agent 2: explore the pages refused stories need"),
    # the state flows after a merge
    "propose-notes": ("scripts.propose_context_addition", "Story Done: the notes a merged story adds, as a pull request"),
    "resume-explored": ("scripts.resume_explored_story", "Story Done: resume a story whose pages were explored"),
    "sweep": ("scripts.sweep_stalled_prs", "Re-run a stalled pull request's review or test run"),
    "watch-tracker": ("scripts.watch_tracker", "Health: stories stuck in a state"),
    "deployment-signal": ("scripts.deployment_signal", "Tell the tracker a story was deployed"),
    # the inventory checks and the reports
    "verify-locators": ("scripts.verify_locators", "Check every inventory selector on the live application"),
    "inventory-report": ("scripts.inventory_health_report", "The inventory health report and its alert"),
    "record-results": ("scripts.record_results", "Reports: record a run's results in the store"),
    "build-site": ("scripts.build_site", "Reports: build the reports site"),
    # housekeeping (throw-away issues, the agents' writes, old artifacts)
    "delete-issues": ("scripts.delete_issues", "Delete closed throw-away issues (test-data only)"),
    "revert-writes": ("scripts.revert_issue_writes", "Undo the agents' writes on an issue"),
    "cleanup-artifacts": ("scripts.cleanup_artifacts", "Delete old CI run artifacts"),
}


def _usage() -> str:
    width = max(map(len, COMMANDS))
    rows = "\n".join(f"  {name.ljust(width)}  {what}" for name, (_, what) in COMMANDS.items())
    return ("usage: python -m scripts.qa <command> [arguments]\n\n"
            f"commands:\n{rows}\n  {'test'.ljust(width)}  Agent 4: the project's browser tests (pytest tests/step_defs ...); also `agent4`\n"
            f"  {'version'.ljust(width)}  The framework's version and the project it runs on\n\n"
            "Each command takes its module's own arguments: python -m scripts.qa <command> --help")


def version_lines() -> list[str]:
    from config.paths import FRAMEWORK_ROOT, PROJECT_PATH_IN_REPO, PROJECT_ROOT
    from core.version import __version__
    return [f"qa-agents-framework {__version__}",
            f"framework: {FRAMEWORK_ROOT}",
            f"project:   {PROJECT_ROOT}" + (f" ({PROJECT_PATH_IN_REPO} in its repository)"
                                            if PROJECT_PATH_IN_REPO else "")]


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(_usage())
        return 0 if argv else 2
    command, rest = argv[0], argv[1:]
    if command in ("version", "--version"):
        print("\n".join(version_lines()))
        return 0
    if command in ("test", "agent4"):       # Agent 4 is the test run (its workflow runs pytest)
        import pytest
        return int(pytest.main(rest or ["tests/step_defs"]))
    if command not in COMMANDS:
        print(f"unknown command {command!r}\n\n{_usage()}", file=sys.stderr)
        return 2
    module = COMMANDS[command][0]
    sys.argv = [module, *rest]
    try:
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    except SystemExit as e:
        code = e.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        print(code, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
