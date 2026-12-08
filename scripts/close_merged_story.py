"""Move a story to the Done column after its PR is MERGED.

WHY THIS IS SEPARATE FROM THE AGENTS
------------------------------------
Every other board move is made by an agent that just did work: Agent 1 drafted
test cases, Agent 2 opened a PR. Done is different — it means a human read the
code and accepted it. No agent can know that, and no agent should claim it, so
Done is driven by a real merge event rather than a pipeline label.

That also makes the board honest. A card in Done means "a person merged this",
not "the robot thinks it is finished".

MERGED vs CLOSED
----------------
A PR closed WITHOUT merging is a rejection: the work was not accepted, so the
story must NOT move to Done. The workflow that calls this checks
`github.event.pull_request.merged`, and this script rechecks it, because a
closed-unmerged PR silently marked Done would be worse than no automation.

FULL FLAG REFERENCE
-------------------
    python -m scripts.close_merged_story --help

A BUG IS NOT CLOSED BY ITS TEST (D3)
-----------------------------------
With the bug flow on (core/bug_flow.py), a merged pull request whose issue is
a bug - its regression test - leaves the bug where it is and comments once:
the test is in, the fix may not be (`bug_flow.done_on_merge`).

A FIX FOR A STORY IS NOT THE STORY (2 Dec 2026)
-----------------------------------------------
After a refusal, a person fixes main - a method on a reserved page object, a
page or element in the inventory - in their own pull request, and Agent 2
codes the story on a later scan. A branch they name after the story
(`fix/PRJ-5-...`) used to move the story to Done on merge, though none of its
tests existed yet. A story branch that is NOT Agent 2's (`auto/...`) moves it
only when the pull request adds or changes a scenario marked for the story (a
`# JIRA: <test case> ... owner: <story>` marker, or one of its linked test
cases): `changes_story_scenarios()`. A run by hand (`--story`, or `--branch`
without `--pr`) moves it as before.

NOT EVERY MERGED PR IS A STORY
------------------------------
The workflow fires for every merged pull request, including framework work on
branches such as `feature/...` that carry no story key. Those have no card to
move, so they end with exit 0 and a notice. A pipeline branch (`auto/...`) with
no key is different: Agent 2 always names its branches after the story, so a
keyless one is a real fault and still fails with exit 2.

Usage:
    python -m scripts.close_merged_story --branch auto/PRJ-5-login --merged true
    python -m scripts.close_merged_story --story PRJ-5 --merged true
"""
from __future__ import annotations

import argparse
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import extract_jira_key
from core.board_status import load_status_workflow, move_card_on_merge
from integrations.tracker import get_tracker

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

# Branches Agent 2 creates for stories. Same prefix the sweeper and the repo
# host use to recognise pipeline PRs.
PIPELINE_BRANCH_PREFIX = "auto/"


def changes_story_scenarios(changed_files, story_key: str, test_case_keys=(),
                            read=None) -> bool:
    """Does the pull request add or change a scenario marked for this story?
    Read from each changed feature file's added lines (its patch), or, when
    the patch is empty (a large file), from the file as merged (`read(path)`)."""
    from agents.agent2_coder import parse_marker_fields
    story = (story_key or "").upper()
    keys = {k.upper() for k in test_case_keys or ()}
    for f in changed_files or []:
        name = str(f.get("filename") or "")
        if not name.endswith(".feature") or f.get("status") == "removed":
            continue
        patch = f.get("patch") or ""
        if patch:
            lines = [ln[1:] for ln in patch.splitlines()
                     if ln.startswith("+") and not ln.startswith("+++")]
        else:
            try:
                lines = (read(name) if read else "").splitlines()
            except Exception:                                      # noqa: BLE001
                lines = []
        for line in lines:
            m = parse_marker_fields(line)
            if m and (m["owner"] == story or m["key"] in keys):
                return True
    return False


def _is_the_story_s_code(pr_number: int, story_key: str, tracker) -> bool:
    """For a story branch that is not Agent 2's: the merged pull request's
    changed feature files (repo host) against the story's markers and linked
    test cases (tracker). Unreadable: False - a card a person moves by hand
    is better than one moved for a fix that coded nothing."""
    from pathlib import Path
    try:
        from integrations.repo_host import get_repo_host
        files = get_repo_host().get_pr_changed_files(int(pr_number))
        cases = [tc.get("key", "") for tc in tracker.get_linked_test_cases(story_key) or []]
    except Exception as e:                                         # noqa: BLE001
        print(f"::notice::Could not read pull request #{pr_number} or {story_key}'s test "
              f"cases ({e}); the story is not moved.")
        return False
    from config.paths import PROJECT_ROOT
    root = PROJECT_ROOT                  # QA_PROJECT_ROOT, else this repository
    return changes_story_scenarios(
        files, story_key, cases, read=lambda p: (root / p).read_text(encoding="utf-8"))


def _output(name: str, value: str) -> None:
    """A step output for the workflow (GITHUB_OUTPUT); nothing outside it."""
    path = os.getenv("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{name}={value}\n")


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="python -m scripts.close_merged_story",
        description="Move a story to the Done column after its PR is merged.",
        epilog=("examples:\n"
                "  from a branch name   --branch auto/PRJ-5-login --merged true\n"
                "  from a story key     --story PRJ-5 --merged true\n"
                "  rejected PR (no-op)  --branch auto/PRJ-5-login --merged false\n"
                "\nexit codes: 0=done (or correctly skipped, incl. a non-story branch)"
                "\n            2=a pipeline (auto/) branch carries no story key"),
        formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--branch",
                     help="Head branch of the PR; the story key is parsed out of it.")
    src.add_argument("--story", help="Story key directly, e.g. PRJ-5.")
    ap.add_argument("--merged", default="false",
                    help="'true' only if the PR was actually MERGED. A PR closed "
                         "without merging is a rejection and must not move the card.")
    ap.add_argument("--pr", type=int, default=None,
                    help="The merged pull request's number. With it, a story branch that "
                         "is not Agent 2's (auto/...) moves the story only when the pull "
                         "request adds or changes one of its marked scenarios.")
    ap.add_argument("--dry-run", action="store_true",
                    help="Report what would happen; change nothing.")
    args = ap.parse_args()

    merged = str(args.merged).strip().lower() in ("true", "1", "yes")
    if not merged:
        print("PR was closed WITHOUT merging — the work was not accepted. "
              "Leaving the story where it is.")
        return 0

    story_key = args.story or extract_jira_key(args.branch or "")
    if not story_key:
        branch = args.branch or ""
        if not branch.startswith(PIPELINE_BRANCH_PREFIX):
            # Framework or housekeeping work: no story behind it, no card to
            # move. Correctly skipped, so it must not fail the run.
            print(f"::notice::Branch {branch!r} is not a story branch (no story key, "
                  f"not {PIPELINE_BRANCH_PREFIX}...). No card to move.")
            return 0
        print(f"No story key found in branch {branch!r}. "
              f"Expected something like auto/PROJ-123-slug.", file=sys.stderr)
        return 2

    wf = load_status_workflow()
    if not wf.get("enabled") or not wf.get("on_merge"):
        print("status_workflow.on_merge is not configured — nothing to do.")
        return 0

    tracker = get_tracker()
    branch = args.branch or ""
    if (args.pr and not args.story and not branch.startswith(PIPELINE_BRANCH_PREFIX)
            and not _is_the_story_s_code(args.pr, story_key, tracker)):
        print(f"::notice::Branch {branch!r} names {story_key}, but pull request #{args.pr} "
              f"adds or changes none of its scenarios - a fix the story needed, not the "
              f"story's code. {story_key} is not moved (Agent 2 codes it on a later scan).")
        _output("story_code", "false")      # the notes step waits for the code, too
        return 0

    # D3: merging a bug's regression test does not close the bug - the test
    # is in, the fix may not be (bug_flow.done_on_merge). One comment instead.
    from core import bug_flow
    if bug_flow.enabled():
        if args.dry_run:
            print(f"DRY RUN — {story_key}: a bug of the bug flow is not moved; else moved "
                  f"to {wf['on_merge']!r}.")
            return 0
        note = bug_flow.merged_note(tracker, story_key)
        if note is not None:
            print(f"{story_key}: a bug - not moved to {wf['on_merge']!r}; commented: {note}")
            return 0

    if args.dry_run:
        print(f"DRY RUN — would move {story_key} to {wf['on_merge']!r}.")
        return 0

    moved = move_card_on_merge(tracker, story_key)
    print(f"{story_key}: {'moved to ' + wf['on_merge'] if moved else 'not moved (see log)'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())