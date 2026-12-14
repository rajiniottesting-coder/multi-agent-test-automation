"""
Agent 2 - review fix: change an open pull request the way its reviewer asked.

Until this existed, a person's review comment on a pull request was read by no
agent: the reviewer made the fix by hand, or regenerated the whole story.

Trigger (.github/workflows/agent2_review_fix.yml): a person with write access
submits a "Request changes" review on an `auto/*` pull request, or comments
`/fix <what to change>` on it - that text plus every inline review comment not
handled yet (`/fix` alone: those inline comments). Bots never trigger it, so agents cannot loop on each other.

What it does, in order:
  1. Guard    the PR is open and on `<branch_prefix><STORY>-...`; this review
              or comment was not handled before (marker comment); the feature
              is enabled.
  2. Read     the review's inline comments (file, line, text) and the review
              or `/fix` text; every code file of the PR from its branch; the
              story and its approved test cases.
  3. Decide   one model call (ReviewFixPlan): fix / decline / no_change per
              comment. Code enforces that a fix names only editable files.
  4. Change   per file, Stage 2's generator in review mode: the current file
              and the comments that concern it. A feature file must keep its
              scenarios, titles and markers; a degraded answer is discarded.
  5. Gate     the repair loop, then the final gate, over every code file of
              the PR - the same checks a new pull request passes - and the
              step fidelity audit over each step the fix added or changed. Anything
              still failing, or a repair that reaches a file that is not
              editable: nothing is pushed, and the reviewer is told why.
  6. Push     each changed file to the SAME branch, so Agents 3, 4 and 5 run
              again; a reply in each comment's thread; one summary comment
              carrying the marker; the cost on the story's ledger.

Editable: the story's own files - those this PR ADDED, the feature files it
MODIFIED whose every scenario marker is one of this story's test cases (an
`ai-regenerate` or `ai-update` pull request rewrites files that already
existed), their step definitions, and page objects it adds or extends. A
feature or step-definition file holding any other story's scenario was only
spliced into (a change story) and is never regenerated here. Reserved
reference files and framework files never are.

The approved test cases are the specification. A comment about HOW the code
checks them is fixed; a comment asking to check something else is declined
with the way to get it: change the test case, then add `ai-regenerate`.

Usage:
    python -m agents.agent2_review_fix --pr 215 --review-id 123456
    python -m agents.agent2_review_fix --pr 215 --comment-id 7890   # a /fix comment
    python -m agents.agent2_review_fix --pr 215 --review-id 1 --dry-run
The review's or comment's own text comes from the REVIEW_FIX_TEXT environment
variable (the workflow passes the event's text there, never on a command line).
"""
from __future__ import annotations

import argparse
import ast
import logging
import os
import re
import sys
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

MARKER = "[agent2:review-fix]"
# A run the model budget stopped: it records nothing as handled, so the same
# review re-run, or a later `/fix`, does the work (3 Nov 2026, PRJ-283).
NOT_DONE_MARKER = "[agent2:review-fix:not-done]"
AGENT_NAME = "Agent 2 (Coder, review fix)"
_CODE_DIRS = ("features/", "tests/step_defs/", "pages/")
_FRAMEWORK_FILES = {"pages/base_page.py", "tests/step_defs/conftest.py", "tests/conftest.py"}
_SCENARIO_LINE = re.compile(r"^\s*Scenario(?: Outline)?:\s*(.+?)\s*$", re.M)
_HANDLED_IDS = re.compile(r"comments:\s*([\d,\s]+)")
_ALSO_HANDLED = re.compile(re.escape(MARKER) + r" also handled: ([^\n]+)")

# Who may steer Agent 2: the same list as the workflow's `if`
# (.github/workflows/agent2_review_fix.yml) - people with write access. The
# workflow checked who STARTED a run, but every line comment was taken, so on
# a public repository anyone could steer a fix by commenting before a reviewer
# typed `/fix`.
WRITE_ACCESS = ("OWNER", "MEMBER", "COLLABORATOR")


@dataclass
class Item:
    """One thing the reviewer asked: an inline comment, or the review's text."""
    n: int
    body: str
    comment_id: int | None = None
    path: str | None = None
    line: int | None = None
    # A reply in a thread: the thread's first comment. GitHub answers a
    # thread through its first comment, so Agent 2 replies there.
    thread: int | None = None
    # The text of an earlier review or `/fix` no run handled ("review 12").
    source: str | None = None

    def where(self) -> str:
        if not self.path:
            return f"the pull request ({self.source})" if self.source else "the pull request"
        return f"{self.path}:{self.line}" if self.line else self.path


@dataclass
class Outcome:
    item: Item
    action: str
    reason: str
    files: list = field(default_factory=list)
    # The comment asks to change comments or docstrings alone (the triage's
    # documentation_only): a change that touches nothing else is its fix.
    documentation: bool = False


def settings() -> dict:
    from agents.agent2_coder import load_agent_config
    cfg = load_agent_config().get("review_fix") or {}
    return {"enabled": bool(cfg.get("enabled", True)),
            "command": str(cfg.get("command") or "/fix"),
            "branch_prefix": str(cfg.get("branch_prefix") or "auto/"),
            "max_files": int(cfg.get("max_files") or 6)}


def _norm(path: str) -> str:
    return (path or "").replace("\\", "/").lstrip("./")


def _file_type(path: str) -> str:
    if path.endswith(".feature"):
        return "feature"
    if path.startswith("tests/step_defs/"):
        return "step_definitions"
    if path.startswith("pages/"):
        return "page_object"
    return "other"


def feature_owned_by(content: str, story_key: str, test_case_keys: set) -> bool:
    """True when every scenario marker in a feature file is this story's.

    A marker is this story's when its key is one of the story's test cases and
    it names no other story as owner. A file with no marker, or with one
    marker of another story (a file this story only spliced into), is not.
    """
    from agents.agent2_coder import parse_marker_fields
    markers = [m for m in (parse_marker_fields(line) for line in (content or "").splitlines()) if m]
    keys = {k.upper() for k in test_case_keys}
    return bool(markers) and all(
        m["key"] in keys and (m["owner"] is None or m["owner"] == story_key.upper())
        for m in markers)


def owned_by_story(changed: list[dict], read, story_key: str, test_case_keys: set) -> set:
    """The PR's modified feature and step files that belong to this story alone.

    An `ai-regenerate` or `ai-update` pull request rewrites the story's own
    existing files, so they arrive as "modified", not "added". Ownership is
    read from the scenario markers on the PR's branch (`read(path)`); a step
    file `tests/step_defs/test_<stem>.py` follows its feature `<stem>.feature`
    (the pairing Agent 2 writes).
    """
    statuses = {_norm(f.get("filename", "")): f.get("status", "") for f in changed or []}

    def owns(path: str) -> bool:
        try:
            return feature_owned_by(read(path), story_key, test_case_keys)
        except Exception:                                          # noqa: BLE001
            return False

    features = {p for p, s in statuses.items() if p.endswith(".feature") and s != "removed"}
    owned = {p for p in features if statuses[p] == "added" or owns(p)}
    by_stem = {p.rsplit("/", 1)[-1][: -len(".feature")]: p for p in features}
    for path, status in statuses.items():
        if status != "modified" or _file_type(path) != "step_definitions":
            continue
        name = path.rsplit("/", 1)[-1]
        if not (name.startswith("test_") and name.endswith(".py")):
            continue
        stem = name[len("test_"):-len(".py")]
        feature = by_stem.get(stem)
        if feature in owned or (feature is None and owns(f"features/{stem}.feature")):
            owned.add(path)
    return {p for p in owned if statuses.get(p) == "modified"}


def classify_files(changed: list[dict], reserved: set, owned: set = frozenset()) -> tuple[dict, dict]:
    """(editable, protected): {path: status} and {path: reason} for the PR's code files.

    `owned`: modified files that are this story's own (`owned_by_story`).
    """
    editable, protected = {}, {}
    for f in changed or []:
        path, status = _norm(f.get("filename", "")), f.get("status", "")
        if status == "removed" or not path.endswith((".feature", ".py")) \
                or not path.startswith(_CODE_DIRS) or path.endswith("__init__.py"):
            continue
        if path in reserved:
            protected[path] = "a reserved reference file"
        elif path in _FRAMEWORK_FILES:
            protected[path] = "a framework file"
        elif _file_type(path) == "page_object" or status == "added" or path in owned:
            editable[path] = status
        else:
            protected[path] = ("another story's file - this pull request changes it only "
                               "by splicing approved scenarios")
    return editable, protected


def review_key(review_id: int | None, comment_id: int | None) -> str:
    return f"review {review_id}" if review_id else f"comment {comment_id}"


def handled(comments: list[str], key: str) -> bool:
    """True when a summary comment for this review or comment already exists -
    its own, or another run's that took its text (`also handled`)."""
    for c in comments:
        c = c or ""
        if f"{MARKER} {key} comments:" in c:
            return True
        if any(key in [k.strip() for k in m.split(",")] for m in _ALSO_HANDLED.findall(c)):
            return True
    return False


def unhandled_requests(host, pr_number: int, key: str, earlier: list[str],
                       command: str) -> list[tuple[str, str]]:
    """[(key, text)] of every "Request changes" review and `/fix` comment, by
    a person with write access, that no run handled - other than `key`.

    GitHub keeps one WAITING run per pull request: with a fix running, a
    second reviewer's request waits, and a third's cancels it. The cancelled
    run's line comments were taken by the next run (they are not marked
    handled), but its own text - the review's summary, the words after `/fix`
    - was lost. Each run now takes what such a request said. A request with
    no text of its own is listed too: this run takes every line comment not
    handled, which is all it asked for."""
    out: list = []
    for name, kind in (("get_pr_reviews", "review"), ("get_pr_comment_records", "comment")):
        read = getattr(host, name, None)
        if read is None:
            continue
        try:
            records = read(pr_number) or []
        except Exception as e:                                     # noqa: BLE001
            logger.warning("Could not read the %ss of PR #%s: %s", kind, pr_number, e)
            continue
        for r in records:
            # Stricter than collect_items on purpose: a line comment from a
            # host that cannot say who wrote it is trusted, as before #265; a
            # recovered request is new, so it is taken only when its author's
            # access can be checked. GitHub always reports it.
            if r.get("bot") or (r.get("association") or "") not in WRITE_ACCESS:
                continue
            body = (r.get("body") or "").strip()
            if kind == "review":
                if (r.get("state") or "").upper() != "CHANGES_REQUESTED":
                    continue
                text = body
            else:
                if not body.lower().startswith(command.lower()):
                    continue
                text = strip_command(body, command)
            k = review_key(r.get("id"), None) if kind == "review" else review_key(None, r.get("id"))
            if k != key and not handled(earlier, k) and k not in [x for x, _t in out]:
                out.append((k, text))
    return out


def handled_comment_ids(comments: list[str]) -> set:
    ids: set = set()
    for c in comments:
        if MARKER not in (c or ""):
            continue
        m = _HANDLED_IDS.search(c)
        if m:
            ids |= {int(x) for x in re.findall(r"\d+", m.group(1))}
    return ids


def strip_command(text: str, command: str) -> str:
    text = (text or "").strip()
    if text.lower().startswith(command.lower()):
        text = text[len(command):]
    return text.strip()


def collect_items(host, pr_number: int, review_id: int | None, text: str,
                  already: set, ignored: list | None = None,
                  ignored_ids: list | None = None) -> list[Item]:
    """A review: its inline comments, then every earlier inline comment not
    handled before, then its own text. A `/fix` comment: every inline comment
    not handled before, then the comment's own text, if any.

    A reviewer leaves comments on the lines and then writes `/fix please address
    these`: the text must not hide the comments it refers to. The same holds
    for a review: GitHub's "Add single comment" posts each line comment as a
    review of its own, and the "Request changes" that follows carries only its
    text - on PRJ-283's pull request (3 Nov 2026) the two line comments
    were never seen.

    A comment by someone without write access is not taken (WRITE_ACCESS);
    its author is added to `ignored` and its id to `ignored_ids`, which the
    summary records as settled: the host reports who someone is NOW, so the
    same comment would be taken by a later run once its author is given write
    access - after the summary told the reviewers it was not taken and that
    someone with write access must repeat it (PR #700, 11 Dec 2026). A host
    that cannot say (no `association`) is trusted, as before.
    """
    inline = host.get_review_comments(pr_number, review_id)
    if review_id is not None:
        own = {c.get("id") for c in inline}
        inline = inline + [c for c in host.get_review_comments(pr_number, None)
                           if c.get("id") not in own and c.get("id") not in already]
    items: list[Item] = []
    for c in inline:
        if (c.get("author") or "").endswith("[bot]") or not (c.get("body") or "").strip():
            continue
        if review_id is None and c.get("id") in already:
            continue
        if c.get("association") is not None and c.get("association") not in WRITE_ACCESS:
            if ignored is not None:
                ignored.append(c.get("author") or "?")
            if ignored_ids is not None and c.get("id") is not None:
                ignored_ids.append(c.get("id"))
            continue
        items.append(Item(len(items) + 1, c["body"].strip(), c.get("id"),
                          _norm(c.get("path") or "") or None, c.get("line"),
                          c.get("reply_to")))
    if text.strip():
        items.append(Item(len(items) + 1, text.strip()))
    return items


def scenario_identity(content: str) -> list:
    """(marker key, marker hash, title) of each scenario, in order."""
    from agents.agent2_coder import parse_feature_file
    _h, blocks = parse_feature_file(content or "")
    out = []
    for b in blocks:
        if b.kind != "scenario":
            continue
        m = _SCENARIO_LINE.search(b.text())
        out.append((b.jira_key, b.jira_hash, m.group(1) if m else ""))
    return out


def _drops_an_approved_assertion(new: str, prior: str, path: str, test_cases, a2) -> str:
    """What an approved test case asserts that `new` no longer checks and
    `prior` did ("" when nothing). A review comment cannot remove a check the
    test cases state - only the test case can (PRJ-283, 4 Nov 2026: "reword
    the step" dropped the test case's "no login prompt is shown", and the
    repair that restored it rewrote the whole file)."""
    from core.schemas import GeneratedFile
    def errors(content):
        return set(a2._absence_claim_errors(
            [GeneratedFile(file_path=path, content=content)], test_cases))
    try:
        added = errors(new) - errors(prior)
    except Exception as e:                                         # noqa: BLE001
        logger.warning("Absence check on the review change to %s skipped: %s", path, e)
        return ""
    return "; ".join(sorted(e.split(": ", 1)[-1][:200] for e in added))


def _code_of(text: str):
    """A Python file's code without its comments and docstrings, or None
    when it does not parse."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if (isinstance(body, list) and body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str)):
            node.body = body[1:] or [ast.Pass()]
    return ast.dump(tree)


def documentation_only(new: str, prior: str, path: str) -> bool:
    """True when a regenerated Python file differs from the prior one in its
    comments or docstrings only. On PR #737 (14 Dec 2026) a `/fix` asking for a
    raw locator in a step definition came back as a docstring saying it was not
    applied - pushed, and answered as if the code had changed."""
    if not path.endswith(".py") or new == prior:
        return False
    code = _code_of(new)
    return code is not None and code == _code_of(prior)


def degraded(new: str, prior: str, path: str) -> bool:
    """Stage 2's degraded-output test, without its absolute size floor for a
    file that was already below it: a short page object is not a stub."""
    from agents import agent2_coder as a2
    if len(prior or "") >= a2._DEGRADED_OUTPUT_CHAR_THRESHOLD:
        return a2._is_degraded_regeneration(new, prior, path)
    if not new or len(new) < 0.3 * len(prior or ""):
        return True
    if path.endswith(".feature"):
        return "Feature:" not in new or not re.search(r"Scenario( Outline)?:", new)
    try:
        ast.parse(new)
    except SyntaxError:
        return True
    return False


def decide(llm, items: list[Item], story: dict, test_cases: list, editable: dict,
           protected: dict):
    from agents.agent2_coder import format_test_cases_for_prompt, load_prompt
    from core.schemas import ReviewFixPlan
    prompt = (load_prompt("agent2_review_triage.md")
              .replace("{story_text}", f"{story.get('summary', '')}\n\n{story.get('description') or ''}")
              .replace("{test_cases_text}", format_test_cases_for_prompt(test_cases) or "(none)")
              .replace("{editable_files}", "\n".join(f"- {p} ({_file_type(p)})" for p in editable) or "(none)")
              .replace("{protected_files}", "\n".join(f"- {p} - {why}" for p, why in protected.items())
                       or "(none)")
              .replace("{comments}", "\n\n".join(f"{i.n}. On {i.where()}:\n{i.body}" for i in items)))
    return llm.invoke_structured(
        system_prompt="You are the coder who wrote this pull request, deciding how to answer its review.",
        user_prompt=prompt, output_schema=ReviewFixPlan)


def enforce(plan, items: list[Item], editable: dict, protected: dict) -> list[Outcome]:
    """The model's decisions, held to what code can check."""
    by_n = {d.comment: d for d in getattr(plan, "decisions", []) or []}
    out = []
    for item in items:
        d = by_n.get(item.n)
        if d is None:
            out.append(Outcome(item, "decline", "No decision was returned for this comment; "
                                                "nothing was changed for it."))
            continue
        if item.path and item.path in protected and d.action == "fix":
            out.append(Outcome(item, "decline", f"{item.path} is {protected[item.path]}, so it is "
                                                "not regenerated here."))
            continue
        if d.action != "fix":
            out.append(Outcome(item, d.action, d.reason))
            continue
        files = [p for p in (_norm(f) for f in d.files) if p in editable]
        if item.path and item.path in editable and item.path not in files:
            files.insert(0, item.path)
        if not files:
            out.append(Outcome(item, "decline", "The change needs a file this pull request may not "
                                                f"change here. {d.reason}"))
            continue
        out.append(Outcome(item, "fix", d.reason, files,
                           bool(getattr(d, "documentation_only", False))))
    return out


def _plan_for(head: str, title: str, contents: dict, statuses: dict, story_key: str,
              test_cases: list):
    from core.schemas import CodePlan, FilePlan
    keys = [tc["key"] for tc in test_cases]
    files = [FilePlan(file_path=p, file_type=_file_type(p), is_new_file=statuses.get(p) == "added",
                      purpose=f"Review fix for {story_key}", related_test_cases=keys)
             for p in contents]
    return CodePlan(feature_name=head.split("/", 1)[-1], branch_name=head, pr_title=title,
                    pr_body="", files_to_create=files, notes="")


def _reply(host, pr_number: int, outcome: Outcome, pushed: bool) -> None:
    if outcome.item.comment_id is None:
        return
    if outcome.action == "fix":
        text = (f"Agent 2: changed {', '.join(outcome.files)} - {outcome.reason}" if pushed else
                f"Agent 2: not changed - the fix did not pass the checks; see the summary comment. "
                f"{outcome.reason}")
    else:
        text = f"Agent 2: not changed - {outcome.reason}"
    try:
        host.reply_to_review_comment(pr_number, outcome.item.thread or outcome.item.comment_id,
                                     text)
    except Exception as e:                                         # noqa: BLE001
        logger.warning("Could not reply to review comment %s: %s", outcome.item.comment_id, e)


def summary_comment(key: str, outcomes: list[Outcome], pushed: list, problem: str = "",
                    not_done: bool = False, also: list = (), ignored: list = (),
                    ignored_ids: list = ()) -> str:
    """`not_done`: the run was stopped before deciding or changing anything
    (the model budget) - nothing is recorded as handled, so a re-run of the
    same review, or a later `/fix`, takes every comment again.

    `ignored_ids`: line comments not taken (no write access) are recorded
    with the handled ones, so no later run takes them - also when the run is
    stopped by the budget, on a line of their own."""
    ids = ",".join([str(o.item.comment_id) for o in outcomes if o.item.comment_id is not None]
                   + [str(i) for i in ignored_ids])
    first = (f"{NOT_DONE_MARKER} {key}" if not_done
             else f"{MARKER} {key} comments: {ids or '-'}")
    lines = [first]
    if not_done and ignored_ids:            # still settled: never taken by a later run
        lines.append(f"{MARKER} not taken comments: {','.join(str(i) for i in ignored_ids)}")
    if also and not not_done:
        lines.append(f"{MARKER} also handled: {', '.join(also)}")
    lines += ["", "## 🤖 Agent 2 - review fix", ""]
    if pushed:
        lines.append(f"Pushed {len(pushed)} file(s) to this branch: {', '.join(pushed)}. "
                     "Agents 3, 4 and 5 run again on the new commit.")
    elif problem:
        lines.append(f"Nothing was pushed. {problem}")
    else:
        lines.append("Nothing needed a code change.")
    lines += ["", "| # | On | Action | Reason |", "|---|---|---|---|"]
    for o in outcomes:
        reason = o.reason.replace("|", "/").replace("\n", " ")
        lines.append(f"| {o.item.n} | {o.item.where()} | {o.action} | {reason} |")
    if ignored:
        names = ", ".join(dict.fromkeys(ignored))
        lines += ["", f"_Not taken: {len(ignored)} line comment(s) by people without write access "
                      f"to this repository ({names}). Someone with write access can repeat what "
                      "they ask._"]
    if not_done:
        lines += ["", "_Nothing was recorded as handled: re-run this workflow run, or comment "
                      "`/fix`, once the budget allows - every comment above is taken again._"]
    else:
        lines += ["", "_A comment that asks the tests to check something the approved test cases "
                      "do not state is declined: update the test case, then add `ai-regenerate`._"]
    return "\n".join(lines)


def run(pr_number: int, review_id: int | None = None, comment_id: int | None = None,
        text: str = "", dry_run: bool = False, host=None, tracker=None, llm=None,
        ctx=None) -> dict:
    """Handle one review (or one `/fix` comment) on one pull request."""
    from agents import agent2_coder as a2
    from config import extract_jira_key
    from core.llm_client import LLMClient, log_usage_summary, reset_usage

    cfg = settings()
    key = review_key(review_id, comment_id)
    result = {"pr": pr_number, "key": key}
    if not cfg["enabled"]:
        return {**result, "status": "disabled"}

    if host is None:
        from integrations.repo_host import get_repo_host
        host = get_repo_host()
    if tracker is None:
        from integrations.tracker import get_tracker
        tracker = get_tracker()
    recorders: list = []
    if dry_run:
        from core import dry_run as dry
        host, tracker = dry.repo_host(host), dry.tracker(tracker)
        recorders = [host, tracker]

    meta = host.get_pr_metadata(pr_number)
    head = meta.get("head_branch") or ""
    if (meta.get("state") or "open") != "open":
        return {**result, "status": "skipped", "reason": "pull request is not open"}
    if not head.startswith(cfg["branch_prefix"]):
        return {**result, "status": "skipped",
                "reason": f"branch {head!r} is not one Agent 2 opened ({cfg['branch_prefix']}*)"}
    story_key = extract_jira_key(head)
    if not story_key:
        return {**result, "status": "skipped", "reason": f"no story key in branch {head!r}"}

    earlier = host.get_pr_comments(pr_number)
    if handled(earlier, key):
        return {**result, "status": "skipped", "reason": f"{key} was handled before"}

    ignored: list = []
    ignored_ids: list = []
    items = collect_items(host, pr_number, review_id, strip_command(text, cfg["command"]),
                          handled_comment_ids(earlier), ignored, ignored_ids)
    also = unhandled_requests(host, pr_number, key, earlier, cfg["command"])
    for k, t in also:
        if t:
            items.append(Item(len(items) + 1, t, source=k))
    if not items:
        if ignored_ids:                     # say so, and record them as settled
            host.post_pr_comment(pr_number, summary_comment(
                key, [], [], also=[k for k, _t in also], ignored=ignored, ignored_ids=ignored_ids))
            for recorder in recorders:      # --dry-run: show the write it would make
                for line in recorder.describe():
                    print(line)
        return {**result, "status": "skipped", "reason": "nothing to act on"}

    if ctx is None:
        from core.app_context import AppContext
        ctx = AppContext.load()
    story = tracker.get_story(story_key)
    test_cases = a2.load_test_cases_for_story(tracker, story_key)
    changed_files = host.get_pr_changed_files(pr_number)
    owned = owned_by_story(changed_files, lambda p: host.get_file_content(p, branch=head),
                           story_key, {tc["key"] for tc in test_cases})
    editable, protected = classify_files(changed_files,
                                         {_norm(p) for p in ctx.reserved_paths_normalized()},
                                         owned)
    contents = {p: host.get_file_content(p, branch=head) for p in [*editable, *protected]}
    from core.spend_budget import BudgetExceeded, begin_story, hold_story
    if not dry_run:
        begin_story(story_key, tracker)             # F-24: within the story's budget
    llm = llm or LLMClient(temperature=0.2, input_cap_setting="agents.agent2_coder.max_input_tokens")

    not_done = False
    stopped = ""
    try:
        outcomes = enforce(decide(llm, items, story, test_cases, editable, protected),
                           items, editable, protected)
    except BudgetExceeded as stop:
        if not dry_run:
            hold_story(tracker, stop)
        not_done = True
        stopped = (f"Not attempted - the model budget is reached: {stop} Nothing was decided "
                   "or changed.")
        outcomes = [Outcome(i, "decline", f"Not attempted - the model budget is reached: {stop}")
                    for i in items]
    to_fix: dict = {}
    for o in outcomes:
        if o.action == "fix":
            for p in o.files:
                to_fix.setdefault(p, []).append(o)

    pushed: list = []
    problem = ""
    if len(to_fix) > cfg["max_files"]:
        problem = (f"The review asks for changes in {len(to_fix)} files; review fix handles at most "
                   f"{cfg['max_files']} at once (`review_fix.max_files`). Split the review.")
        for o in outcomes:
            if o.action == "fix":
                o.action, o.reason = "decline", f"Not attempted: {problem}"
        to_fix = {}

    try:
        pushed = _fix(host, pr_number, key, head, meta, contents, editable, protected, to_fix,
                      outcomes, story, story_key, test_cases, ctx, llm, a2)
    except _Refused as refused:
        problem = refused.problem
    except BudgetExceeded as stop:
        # Nothing is pushed: pushing comes after every generation and check.
        if not dry_run:
            hold_story(tracker, stop)
        problem = f"Stopped before any change was pushed - the model budget is reached: {stop}"
        not_done = True
        for o in outcomes:
            if o.action == "fix":
                o.action, o.reason = "decline", "Not attempted - the model budget is reached."
    problem = problem or stopped

    for o in outcomes:
        _reply(host, pr_number, o, bool(pushed))
    from core.llm_client import fallback_note
    note = fallback_note()                  # which model made the fix, if not the main one
    host.post_pr_comment(pr_number, summary_comment(key, outcomes, pushed, problem, not_done,
                                                    [k for k, _t in also], ignored, ignored_ids)
                         + (f"\n\n{note}" if note else ""))

    usage = log_usage_summary(f"PR #{pr_number} review fix")
    reset_usage()
    if not dry_run:
        from core.usage_ledger import post_usage_to_story
        post_usage_to_story(story_key, AGENT_NAME, usage, jira=tracker)

    status = ("not_done" if not_done else
              "fixed" if pushed else ("refused" if problem else "nothing_to_fix"))
    out = {**result, "status": status, "story": story_key, "pushed": pushed,
           "outcomes": [(o.item.n, o.action) for o in outcomes]}
    for recorder in recorders:
        for line in recorder.describe():
            print(line)
    return out


class _Refused(Exception):
    """The changed files did not pass the checks: `problem` says why."""

    def __init__(self, problem: str):
        super().__init__(problem)
        self.problem = problem


_FIDELITY_STEP = re.compile(r"in '([^']+)': the step `\w+ (.*?)` - ")


def _new_stand_ins(llm, batch, contents: dict, ctx, a2) -> list:
    """Step fidelity errors (validators/step_fidelity.py) for the steps this
    fix added or whose code it changed - its body, or a page-object method it
    calls - never for a step it left as it was.

    11 Nov 2026 (validation Run L): a review asked to check that a form is
    shown before it is submitted; the fix added the step and checked it with
    the page's 'loaded' reader of ANOTHER form, because the reserved page
    object has no reader for that one. Every rule passed and the change was
    pushed; only Agent 3 noticed. A new pull request is audited for exactly
    this, so a fix is too. A failed call names nothing (advice-grade)."""
    from validators import step_fidelity
    from validators.gherkin_analyzer import step_functions
    if not a2.load_agent_config().get("step_fidelity_audit", True):
        return []

    def bodies(path, text):
        out = {}
        for _kind, phrase, _ptype, func in step_functions(text or "") or []:
            out[phrase] = ast.get_source_segment(text, func) or ""
        return out

    changed = [f for f in batch if f.content != contents.get(f.file_path)]
    # A step's code is its body AND the page-object methods it calls: a fix
    # that only rewrites a method changes what every step calling it checks
    # (17 Nov 2026, live E158: a /fix pointed a page object's heading reader at
    # another element's key; no step file changed, so nothing was audited and
    # it was pushed - the browser run failed on it).
    changed_methods: set = set()
    for f in changed:
        if f.file_path.startswith("pages/"):
            before_m = _class_methods(contents.get(f.file_path, ""))
            changed_methods |= {n for n, src in _class_methods(f.content).items()
                                if before_m.get(n) != src}
    if not changed_methods and not any(f.file_path.startswith("tests/step_defs/")
                                       for f in changed):
        return []
    in_batch = {f.file_path for f in batch}
    behind = [a2.GeneratedFile(file_path=path, content=text, file_type="step_definitions")
              for path, text in sorted(contents.items())
              if path.startswith("tests/step_defs/") and path not in in_batch
              and _calls(text) & changed_methods]
    from core import inventory_planned as _inventory
    errors = step_fidelity.audit(llm, list(batch) + behind, _inventory.load_inventory(ctx),
                                 a2.load_prompt("agent2_step_fidelity.md"), a2.PROJECT_ROOT)
    fresh = []
    for err in errors:
        hit = _FIDELITY_STEP.search(err)
        if hit:
            path, phrase = hit.group(1), hit.group(2)
            new = next((f.content for f in batch if f.file_path == path),
                       contents.get(path, ""))
            before = bodies(path, contents.get(path, "")).get(phrase)
            after = bodies(path, new).get(phrase)
            if before is not None and before == after and not (_calls(after or "")
                                                               & changed_methods):
                continue          # the step, its code and what it calls are as they were
        fresh.append(err)
    return fresh


def _class_methods(text: str) -> dict:
    """{method name: source} for the methods of the classes in a page object."""
    try:
        tree = ast.parse(text or "")
    except SyntaxError:
        return {}
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out[item.name] = ast.get_source_segment(text, item) or ""
    return out


def _calls(text: str) -> set:
    """The method names a piece of step code calls (`page.method(`)."""
    return set(re.findall(r"\.\s*([A-Za-z_]\w*)\s*\(", text or ""))


def _fix(host, pr_number, key, head, meta, contents, editable, protected, to_fix, outcomes,
         story, story_key, test_cases, ctx, llm, a2) -> list:
    """Generate, check and push the fixes. Returns the pushed paths; raises
    _Refused when the checks refuse the batch (nothing pushed)."""
    from core.schemas import GeneratedFile
    pushed: list = []
    if to_fix:
        statuses = {**editable, **{p: "modified" for p in protected}}
        plan = _plan_for(head, meta.get("title") or "", contents, statuses, story_key, test_cases)
        references = ctx.load_reference_files()
        page_inventory = ctx.load_page_inventory_json(story.get("components"))
        files = {p: GeneratedFile(file_path=p, content=c, is_new_file=statuses.get(p) == "added",
                                  purpose=f"Review fix for {story_key}")
                 for p, c in contents.items()}
        for path, about in to_fix.items():
            feedback = [f"On {o.item.where()}: {o.item.body}" for o in about]
            prior = contents[path]
            fp = next(f for f in plan.files_to_create if f.file_path == path)
            new = a2.generate_file_content(
                llm, fp, plan, test_cases, references, page_inventory, ctx,
                previous_attempt=prior, review_feedback=feedback,
                already_generated=[f for p, f in files.items() if p != path])
            why_not = ""
            if degraded(new, prior, path):
                why_not = "the regenerated file was degraded (much shorter or malformed)"
            elif path.endswith(".feature") and scenario_identity(new) != scenario_identity(prior):
                why_not = ("the change would alter the scenarios, titles or markers, which come "
                           "from the approved test cases")
            elif path.endswith(".feature"):
                dropped = _drops_an_approved_assertion(new, prior, path, test_cases, a2)
                if dropped:
                    why_not = ("the change would drop what an approved test case asserts - "
                               f"{dropped}. To change what is checked, update the test case, "
                               "then add `ai-regenerate`")
            if why_not:
                for o in about:
                    o.action, o.reason = "decline", f"Not changed: {why_not}."
                continue
            if documentation_only(new, prior, path):
                # Only a comment that asked for documentation is answered by it;
                # each other comment on the file is declined, and the file is
                # kept only when one of the first kind remains.
                for o in about:
                    if not o.documentation:
                        o.action, o.reason = "decline", (
                            "Not changed: the regenerated file changed only its comments or "
                            "docstrings, not its code - the change asked for was not made, most "
                            "often because it would break a rule every pull request is checked "
                            "against.")
                if not any(o.documentation for o in about):
                    continue
            files[path] = files[path].model_copy(update={"content": new})

        # A file is pushed only for a comment still being fixed: when one file of
        # a comment's change was refused, its other files are put back too.
        wanted = {p for o in outcomes if o.action == "fix" for p in o.files}
        for p in files:
            if p not in wanted:
                files[p] = files[p].model_copy(update={"content": contents[p]})
        changed = [p for p in files if files[p].content != contents[p]]
        for o in outcomes:
            if o.action == "fix" and not any(p in changed for p in o.files):
                o.action, o.reason = "no_change", ("The regenerated file came back unchanged, "
                                                   "so nothing was changed for this comment.")
        if changed:
            batch = list(files.values())
            try:
                batch = a2._attempt_step_coverage_repair(
                    batch, llm, plan, test_cases, references, page_inventory, ctx)
                reached = [f.file_path for f in batch
                           if f.content != contents.get(f.file_path) and f.file_path not in editable]
                if reached:
                    raise ValueError(f"the repair would change files that are not editable here: "
                                     f"{reached}")
                # The repair loop regenerates whole files in the ordinary mode:
                # on PRJ-283's pull request (4 Nov 2026) it rewrote the
                # feature file after the review change - invented marker
                # hashes, dropped the owner, a new title - and the identity
                # check above, made before the repair, never saw it.
                rewritten = [f.file_path for f in batch
                             if f.file_path.endswith(".feature")
                             and f.file_path in contents
                             and scenario_identity(f.content)
                             != scenario_identity(contents[f.file_path])]
                if rewritten:
                    raise ValueError(
                        "the repair would alter the scenarios, titles or markers of "
                        f"{rewritten}, which come from the approved test cases")
                a2._validate_generated_files(batch, story_key, test_cases)
                stand_ins = _new_stand_ins(llm, batch, contents, ctx, a2)
                if stand_ins:
                    raise a2.GateFailure(
                        "a step the fix added or changed acts on or checks a different element "
                        "than it names - usually one the page object has no reader for (a "
                        "reserved page object is extended by a person)", errors=stand_ins)
            except Exception as e:                                 # noqa: BLE001
                problem = f"The changed files did not pass the checks every pull request passes: {e}"
                errors = getattr(e, "errors", None) or []
                if errors:
                    problem += "\n" + "\n".join(f"- {err}" for err in errors[:10])
                    if len(errors) > 10:
                        problem += f"\n- ... and {len(errors) - 10} more"
                logger.error("Review fix for PR #%s refused: %s", pr_number, e)
                raise _Refused(problem) from e
            for f in batch:
                if f.content != contents.get(f.file_path):
                    host.create_or_update_file(
                        f.file_path, f.content,
                        f"fix(review): {f.file_path} - {key} on PR #{pr_number}", head)
                    pushed.append(f.file_path)
    return pushed


def main(argv=None) -> int:
    from dotenv import load_dotenv
    from config.paths import ENV_FILE       # the project's .env (QA_PROJECT_ROOT)
    load_dotenv(ENV_FILE)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    from core.version import announce
    announce("Agent 2 (review fix)")                 # P2-19: the version this run is
    ap = argparse.ArgumentParser(prog="python -m agents.agent2_review_fix",
                                 description="Agent 2 - fix what a pull request's reviewer asked for")
    ap.add_argument("--pr", type=int, required=True, help="pull request number")
    who = ap.add_mutually_exclusive_group(required=True)
    who.add_argument("--review-id", type=int, help="a submitted review (its inline comments and text)")
    who.add_argument("--comment-id", type=int, help="a `/fix` conversation comment")
    ap.add_argument("--dry-run", action="store_true", help="decide and generate, print the writes, make none")
    args = ap.parse_args(argv)
    from core.config_schema import enforce
    enforce()            # a misspelt or mistyped key in config.yaml stops the run here (P0-6)
    try:
        result = run(pr_number=args.pr, review_id=args.review_id,
                     comment_id=args.comment_id,
                     text=os.getenv("REVIEW_FIX_TEXT", ""),
                     dry_run=args.dry_run)
    except Exception as e:                                         # noqa: BLE001
        logger.error("Review fix failed on PR #%s: %s", args.pr, e, exc_info=True)
        return 1
    print(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
