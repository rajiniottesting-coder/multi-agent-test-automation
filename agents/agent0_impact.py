"""
Agent 0 - Impact Analyst.

Role:
    Before a change is built, find the EXISTING tests it affects, so they are
    revised in the same change instead of failing after it.

Position in pipeline:
    [Agent 0: Impact] -> Agent 1 -> Agent 2 -> Agent 3 -> Agent 4 -> Agent 5

Triggers (design section 7, stage 0):
    requirement   a story labelled impact-check (the scan)
    code change   a pull request touching pages/ or app_inventory/
    drift         the nightly inventory staleness report

Stages:
    0 guard         stop if this exact content was already analysed
    1 graph         core.impact_graph, built from the repository, cached per commit
    2 seeds         ChangeSeeds (one model call) for a requirement; code diff or
                    drift report otherwise - no model
    3 layer 1       structural candidates           (core.impact_analysis)
    4 layer 2       semantic candidates + the short-list rule
    5 layer 3       ImpactAssessment (one model call per max_candidates), every
                    reason checked against supplied evidence
    6 rank          deterministic score and tier
    7 publish       shadow: a report comment only. Live: an Impact Review
                    sub-task (C2's table) and impact-check -> impact-proposed
    8-9             the review, once Done, is handed over (core.impact_handover)
    10              the outcome line, recorded by Agent 5 when the change
                    story's pull request runs (record_outcome); reconcile
                    (core.impact_reconcile, scheduled on its own)

Safety:
    agents.agent0_impact.enabled false  -> the scan does nothing
    shadow_mode true                    -> reports only: no review, no label,
                                           no hand-over (the trigger label is
                                           consumed; outcomes are still measured)
    reconcile (C7) runs in its own job (scripts.impact_reconcile), whatever
    these two say: it acts only on stories a hand-over labelled impact-applied

Usage:
    python -m agents.agent0_impact --scan
    python -m agents.agent0_impact --story PRJ-210 --dry-run
    python -m agents.agent0_impact --code-change --base <dir> --head <dir> [--pr 12]
    python -m agents.agent0_impact --drift-report reports/drift.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import subprocess
import sys
from pathlib import Path

# Started as `python -m agents.agent0_impact`, this file is `__main__`; a module
# importing it by name must get this module, not a second copy with its own
# classes and state (see tests/unit/test_entry_module_single_copy.py).
if __name__ == "__main__":
    sys.modules.setdefault("agents.agent0_impact", sys.modules[__name__])

from core import impact_analysis as ia
from core import impact_review
from core.impact_settings import impact_settings
from integrations.tracker import get_tracker, tracker_text

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                    datefmt="%H:%M:%S")
logger = logging.getLogger("agent0_impact")

REPORT = "[agent0:report]"
DELTA = "[agent0:delta]"
NO_COMPONENT = "[agent0:no-component]"
OUTCOME = "[agent0:outcome]"

_GRAPHS: dict = {}


# ─────────────────────────────────────────────────────────────
# Stage 1 - the graph, cached per commit
# ─────────────────────────────────────────────────────────────

def graph_sha(root: Path) -> str:
    try:
        return subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True,
                              text=True, check=True).stdout.strip()[:12]
    except Exception:                                          # noqa: BLE001
        return "worktree"


def load_graph(root: Path):
    from core.impact_graph import build_impact_graph
    root = Path(root)
    sha = graph_sha(root)
    key = (str(root.resolve()), sha)
    if sha == "worktree" or key not in _GRAPHS:
        _GRAPHS[key] = build_impact_graph(root)
    return _GRAPHS[key], sha


# ─────────────────────────────────────────────────────────────
# Shared helpers
# ─────────────────────────────────────────────────────────────

def _story_text(story: dict) -> str:
    return f"Title: {story['summary']}\n\nDescription:\n{story.get('description') or ''}"


def _owners_and_blocks(tracker, host, story_key: str, candidates: list,
                       settings: dict | None = None) -> None:
    """Owner per candidate (marker first, tracker second) and the in-flight
    guard (D4): a test is blocked while another story that impacts it, or its
    owning story, still has an open pull request - or is a change in progress
    (F-2): handed over and not finished (`impact-applied`, no PR yet), or with
    an open Impact Review that lists the test (`impact-proposed`: no Impacts
    link exists before the hand-over, so its report is what says so)."""
    settings = settings or impact_settings()
    applied = settings["labels"]["applied"]
    open_pr: dict = {}
    in_change: dict = {}

    def has_open_pr(story: str) -> bool:
        if host is None:
            return False
        if story not in open_pr:
            open_pr[story] = host.find_open_pr_for_story(story) is not None
        return open_pr[story]

    def change_in_progress(story: str) -> bool:
        if story not in in_change:
            try:
                in_change[story] = applied in (tracker.get_story(story).get("labels") or [])
            except Exception as e:                             # noqa: BLE001
                logger.warning("Could not read %s's labels (%s) - not counted as in "
                               "progress.", story, e)
                in_change[story] = False
        return in_change[story]

    claims = _claimed_by_open_reviews(tracker, story_key, settings) if candidates else {}
    for c in candidates:
        if not c.test_case_key:
            continue
        c.owner = c.owner or tracker.get_parent_story_key(c.test_case_key)
        others = [s for s in tracker.get_impacting_stories(c.test_case_key) if s != story_key]
        if c.owner and c.owner != story_key:
            others.append(c.owner)
        c.blocked_by = sorted({s for s in others if has_open_pr(s) or change_in_progress(s)}
                              | set(claims.get(c.test_case_key, ())))


def _proposed_selection(settings: dict) -> dict:
    """The change stories with an Impact Review in progress: labelled
    `impact-proposed` AND in a status a story is analysed in
    (`selection.allowed_statuses`). 10 Nov 2026: the query had no status, so a
    change a person dropped - the story closed, its review left as it was -
    went on claiming its tests in every other story's in-flight guard, and a
    Done review on it would still have been handed over (ai-ready, test cases
    revised) for a change nobody makes any more."""
    selection = {"issue_type": "Story", "required_labels": [settings["labels"]["proposed"]]}
    statuses = (settings.get("selection") or {}).get("allowed_statuses")
    return {**selection, "allowed_statuses": statuses} if statuses else selection


def _claimed_by_open_reviews(tracker, story_key: str, settings: dict) -> dict:
    """{test case key: [change story]} - the rows of every OTHER story's open
    Impact Review (`impact-proposed`). Read from each story's latest report;
    a story whose report cannot be read claims nothing. Fails open."""
    claims: dict = {}
    try:
        stories = tracker.find_stories_to_process(_proposed_selection(settings), max_results=50)
    except Exception as e:                                     # noqa: BLE001
        logger.warning("Could not list the open Impact Reviews (%s) - not checked.", e)
        return claims
    for s in stories:
        if s["key"] == story_key:
            continue
        try:
            report, _review = _previous_report(tracker, s["key"], settings)
        except Exception as e:                                 # noqa: BLE001
            logger.warning("Could not read %s's report (%s).", s["key"], e)
            continue
        for row in (report or {}).get("ranked") or []:
            if row.get("key"):
                claims.setdefault(row["key"], []).append(s["key"])
    return claims


def _previous_report(tracker, story_key: str, settings: dict):
    """(report, review) from the latest review or report comment, if any."""
    prefix = settings["review"]["summary_prefix"]
    reviews = [s for s in tracker.get_subtasks(story_key) if s["summary"].startswith(prefix)]
    if reviews:
        report = ia.extract(reviews[-1]["description"])
        if report is None:
            logger.warning("%s: the Agent 0 data in %s cannot be read - the repeat check, "
                           "the delta and the outcome measurement will treat the story as "
                           "never analysed.", story_key, reviews[-1]["key"])
        return report, reviews[-1]
    for body in reversed(tracker.get_comments(story_key)):
        if body.startswith(REPORT):
            if " - review " in body.split("\n", 1)[0]:
                # The report of a review that no longer counts (undone by
                # reconcile): the story has no current analysis.
                return None, None
            report = ia.extract(body)
            if report is None:
                logger.warning("%s: the Agent 0 data in the latest report comment cannot "
                               "be read.", story_key)
            return report, None
    return None, None


def requirement_hash(story: dict) -> str:
    """Stage 0: what a requirement analysis depends on - the story's text and
    Components. Computed before any model call, so a repeat is free."""
    return ia.content_hash(story["summary"], story.get("description") or "",
                           sorted(story.get("components") or []))


def _already_analysed(tracker, story_key: str, chash: str, settings: dict) -> bool:
    """Stage 0 guard: this exact content was already published.

    In live mode a report published in SHADOW mode does not count: it created
    no review, so switching shadow mode off must give the story a real one."""
    previous, review = _previous_report(tracker, story_key, settings)
    if not previous or previous.get("content_hash") != chash:
        return False
    if settings["shadow_mode"] or review:
        return True
    last = next((b for b in reversed(tracker.get_comments(story_key)) if b.startswith(REPORT)), "")
    return "(shadow mode)" not in last.split("\n", 1)[0]


def analyse_and_publish(tracker, story_key: str, llm, settings: dict, root: Path,
                        host=None, dry_run: bool = False, uncovered: dict | None = None,
                        force: bool = False) -> dict:
    """The requirement trigger, stage 0 first: an unchanged story costs no
    model call. Its impact-check label is consumed either way.

    `force` (one story, by hand) skips stage 0 and analyses anyway: without
    it an unchanged story can never be analysed again - after a framework
    change, or to check a result - short of editing the story's text.

    `uncovered` (the nightly uncovered-element snapshot) feeds the optional
    hint. It is not part of the stage-0 hash: a new snapshot alone does not
    re-analyse a story, because that would cost model calls every night."""
    _start_usage()
    story = tracker.get_story(story_key)
    labels = settings.get("labels") or {}
    reverted = labels.get("reverted", "impact-reverted")
    if reverted in (story.get("labels") or []):
        # Undone by reconcile: a retry is a person's decision (remove the
        # label, add impact-check). Analysed anyway, a story being undone got
        # a second Impact Review (15 Dec 2026: a one-story run analysed it
        # while the same run's reconcile undid it).
        logger.info("%s is labelled %s - undone; to retry, remove the label and add %s.",
                    story_key, reverted, labels.get("check", "impact-check"))
        return {"story": story_key, "action": "undone"}
    if not force and _already_analysed(tracker, story_key, requirement_hash(story), settings):
        if not dry_run:
            tracker.remove_label(story_key, settings["labels"]["check"])
        return {"story": story_key, "action": "unchanged"}
    if not dry_run:
        _restart_budget_for_a_new_attempt(tracker, story_key)
    report = analyse_requirement(tracker, story_key, llm, settings, root, host,
                                 uncovered=uncovered)
    result = publish(tracker, story_key, report, settings, dry_run=dry_run, force=force)
    if result.get("action") == "nothing-to-review":
        # Released straight to ai-ready: no hand-over will follow, so the
        # context update is proposed now.
        result.update(_propose_context(tracker, host, llm, story_key, settings, root,
                                       report=report, force=force))
    if not dry_run:
        _post_usage(tracker, story_key)
    return result


def _start_usage() -> None:
    """Per-story numbers: nothing from an earlier story in this process counts."""
    from core.llm_client import reset_usage
    reset_usage()


def _restart_budget_for_a_new_attempt(tracker, story_key: str) -> None:
    """A change story analysed again after later agents worked on it starts a
    new attempt (_post_usage records the boundary once the analysis is done).
    Its budget starts from the new attempt BEFORE the analysis: 10 Nov 2026, a
    story held for the earlier attempt's spend was refused the re-analysis
    that would have started it again. Best-effort; never raises."""
    try:
        from core import spend_budget
        from core.usage_ledger import IMPACT_ANALYST, has_usage
        if has_usage(story_key, tracker, ignore_agents=(IMPACT_ANALYST,)):
            spend_budget.ledger_reset(story_key)
            logger.info("%s: analysed again after later agents - a new attempt; its budget "
                        "starts from zero.", story_key)
    except Exception as e:                                     # noqa: BLE001
        logger.warning("Budget restart for %s not checked: %s", story_key, e)


def _post_usage(tracker, story_key: str, opens_attempt: bool = True) -> None:
    """Put this story's Agent 0 model cost on the story's ledger, so Agent 5's
    end-to-end table includes the analysis. Best-effort; never raises.

    Agent 0 opens a change story's attempt. If the ledger (after the last
    reset) already holds entries from agents that run AFTER it, those belong
    to an earlier attempt - a retry after an undo, or a story re-analysed
    once drafted - so a reset boundary goes first. Agent 0's own entries from
    re-analyses within one attempt accumulate, as rework on an attempt does.

    `opens_attempt` False: the model calls belong to the attempt in progress
    and never open a new one - a context update retried by a later scan
    (retry_context_updates) runs after Agent 1 may have drafted, and a reset
    there moved the draft's cost into a finished attempt and restarted the
    story's budget although nothing was analysed again."""
    from core.llm_client import log_usage_summary, reset_usage
    from core.usage_ledger import (
        IMPACT_ANALYST,
        has_usage,
        post_reset_to_story,
        post_usage_to_story,
    )
    try:
        usage = log_usage_summary(f"story {story_key} (impact analysis)")
        reset_usage()
        if not usage.get("llm_calls"):
            return                       # stage 0 or nothing judged: no cost to record
        if opens_attempt and has_usage(story_key, tracker, ignore_agents=(IMPACT_ANALYST,)):
            post_reset_to_story(story_key, reason="change story analysed again",
                                jira=tracker)
        post_usage_to_story(story_key, IMPACT_ANALYST, usage, jira=tracker)
    except Exception as e:                                     # noqa: BLE001
        logger.warning("Usage ledger for %s not posted: %s", story_key, e)


def _propose_context(tracker, host, llm, story_key: str, settings: dict, root: Path,
                     report: dict | None = None, force: bool = False) -> dict:
    """The context-update pull request (core.context_update). Never fails the
    hand-over it follows: that is already done and must stand.

    `report` is the story's Agent 0 report when the caller holds it; otherwise
    the published one is read back. Its change_type tells the update whether
    the story changes anything that exists (see propose_for_story)."""
    if host is None or llm is None or not (settings.get("context_update") or {}).get("enabled"):
        return {}                         # off: the result keeps its usual shape
    from core.context_update import propose_for_story
    try:
        if report is None:
            try:
                report, _review = _previous_report(tracker, story_key, settings)
            except Exception as e:                                 # noqa: BLE001
                # Unread, the update runs as it did before change_type was kept.
                logger.warning("context update for %s: the Agent 0 report could not be "
                               "read (%s) - change type unknown.", story_key, e)
                report = None
        out = propose_for_story(tracker, host, llm, story_key, settings, Path(root),
                                change_type=(report or {}).get("change_type"),
                                seeds=(report or {}).get("seeds"), force=force)
        return {"context": out.get("context"), "context_pr": out.get("url")}
    except Exception as e:                                         # noqa: BLE001
        logger.error("context update for %s failed: %s", story_key, e, exc_info=True)
        # The next scan proposes it again (retry_context_updates).
        label = settings.get("labels", {}).get("context_retry")
        if label:
            try:
                tracker.add_label(story_key, label)
            except Exception as e2:                                # noqa: BLE001
                logger.warning("Could not mark %s for a context retry: %s", story_key, e2)
        return {"context": "error", "context_error": str(e)}


FAILED = "[agent0:failed]"
AGENT = "Agent 0 (Impact Analyst)"


def stops_retrying(error: Exception) -> bool:
    """A failure the next scan would only repeat at the same cost: the answer
    did not fit its output room, or the prompt is over the input cap."""
    from core.llm_client import OutputTruncatedError, PromptTooLargeError
    return isinstance(error, (OutputTruncatedError, PromptTooLargeError))


def report_failure(tracker, story_key: str, error: Exception, settings: dict) -> bool:
    """Say on the story why its analysis failed - a failure in the run log
    alone left the story waiting with no word. A failure the next scan would
    repeat takes the story out of the scan (its check label removed; adding it
    again retries); any other is retried by the next scan, and said once per
    kind of failure (the last such comment), not every 30 minutes. True when the story was handed
    back. Never raises."""
    from core.redaction import redact
    check = (settings.get("labels") or {}).get("check") or "impact-check"
    reason = redact(f"{type(error).__name__}: {str(error).split(' To re-run', 1)[0]}")
    if len(reason) > 600:
        reason = reason[:597].rstrip() + "..."
    setting = getattr(error, "setting", None)
    if setting:
        reason += f" For a story that genuinely needs more room, raise {setting} in config.yaml."
    stop = stops_retrying(error)
    if stop:
        body = (f"{FAILED} Agent 0 stopped on this story and will not retry it on its own: the "
                f"next scan would repeat the same failure at the same cost.\n\nReason: "
                f"{reason}\n\nNo report was written. Add `{check}` again to retry.")
    else:
        body = (f"{FAILED} Agent 0 could not analyse this story in this scan; the next scan "
                f"tries again (`{check}` stays).\n\nReason: {reason}")
    try:
        last = next((c for c in reversed(tracker.get_comments(story_key))
                     if c.lstrip().startswith(FAILED)), "")
        if not stop and type(error).__name__ in last:
            return False                  # this kind of failure is already on the story
        if stop:
            tracker.remove_label(story_key, check)
        from integrations.tracker import add_markdown_comment
        add_markdown_comment(tracker, story_key, body)
    except Exception as e:                                         # noqa: BLE001
        logger.warning("Could not report the failure on %s: %s", story_key, e)
    return stop


def retry_context_updates(tracker, host, llm, settings: dict, root: Path,
                          dry_run: bool = False) -> list:
    """A context update that failed is proposed again by the next scan: the
    story carries `labels.context_retry` until one succeeds. Never raises."""
    label = (settings.get("labels") or {}).get("context_retry")
    if not label or dry_run or not (settings.get("context_update") or {}).get("enabled"):
        return []
    out = []
    try:
        stories = tracker.find_stories_to_process(
            {**settings["selection"], "required_labels": [label],
             "excluded_labels": [x for x in settings["selection"].get("excluded_labels", [])
                                 if x != label]}, max_results=10)
    except Exception as e:                                         # noqa: BLE001
        logger.warning("Context updates to retry not read: %s", e)
        return []
    for st in stories:
        result = {"story": st["key"], "action": "context-retry"}
        result.update(_propose_context(tracker, host, llm, st["key"], settings, root))
        if result.get("context") != "error":
            try:
                tracker.remove_label(st["key"], label)
            except Exception as e:                                 # noqa: BLE001
                logger.warning("Could not remove %s from %s: %s", label, st["key"], e)
        _post_usage(tracker, st["key"], opens_attempt=False)   # the same attempt
        out.append(result)
    return out


def failed(results: list) -> list:
    """The stories this scan failed on: an analysis error or a context update
    that failed. A held story or the daily budget is not a failure of the run."""
    return [r for r in results if r.get("action") == "error" or r.get("context") == "error"]


def _render_report(report: dict, title: str, data_in: str | None = None) -> str:
    """The readable report, then the data the agents read back. `data_in`
    names the Impact Review when it holds that data (F-31): the story's comment
    then keeps every readable part - the table with the scenarios, the tests
    not judged, the ones to revise by hand - and points to the review for the
    data, instead of a second copy of it."""
    lines = [f"{REPORT} {title} | hash: {report['content_hash']} | graph: {report['graph_sha']}"]
    if report["no_component"]:
        lines.append(f"No Component: whole-suite analysis, {len(report['not_judged'])} "
                     "tests not judged. Add a Component to the story to focus the analysis "
                     "on the pages it changes.")
    if report.get("not_assessed"):
        na = report["not_assessed"]
        where = ""
        if "ranked" in na:
            where = (f" {na['ranked']} are in the table below, tiered on their evidence alone "
                     f"(reason \"Not assessed by the model\"); {na['not_judged']} scored too low "
                     "to tier and are listed under Not judged.")
        lines.append(f"⚠ Not assessed by the model: {na['count']} candidate(s) - the model call "
                     f"failed ({na.get('error') or 'error'}).{where} None is shown as unaffected. "
                     "Decide them in the review, or re-run the analysis with --force once the "
                     "model answers.")
    if report.get("change_type"):
        lines.append(f"Change type: {report['change_type']}"
                     + (" - nothing that exists today changes." if report["change_type"]
                        == "new_behaviour" else "."))
    lines.append(f"Affected: {len(report['ranked'])}; unaffected: {len(report['unaffected'])}; "
                 f"not judged: {len(report['not_judged'])}.")
    if report.get("by_owner"):
        lines.append("By owning story: " + "; ".join(
            f"{owner}: {', '.join(refs)}" for owner, refs in report["by_owner"].items()))
    if report["seeds"]["dropped"]:
        lines.append("Dropped invented element keys: " + ", ".join(report["seeds"]["dropped"]))
    if report["ranked"]:                       # no rows: no empty table under "Affected: 0"
        lines += ["", "| Tier | Score | Test | Owner | Scenario | Evidence |",
                  "|---|---|---|---|---|---|"]
    for r in report["ranked"]:
        lines.append(f"|{r['tier']}|{r['score']}|{r['key'] or '-'}|{r['owner'] or '-'}|"
                     f"{r['title']}|{short_evidence(r).replace('|', '/')}|")
    if report["not_judged"]:
        lines += ["", "Not judged (beyond max_candidates, or not assessed by the model; never "
                  "shown as unaffected): "
                  + ", ".join(n["key"] or n["ref"] for n in report["not_judged"][:50])]
    lines += _manual_section(report)
    if data_in:
        return "\n".join(lines + ["", f"The decisions, and the data the agents read back, "
                                       f"are in {data_in}."])
    return "\n".join(lines) + "\n\n" + ia.embed(report)


_ELEMENT_IN_PATH = re.compile(r"element (\S+:\S+)")
# What else a structural path starts from (core.impact_analysis.structural_candidates):
# a changed page method, a changed shared-base method, a page that is gone.
_METHOD_IN_PATH = re.compile(r"(?:^|; )method (\S+) <-")
_SHARED_IN_PATH = re.compile(r"(?:^|; )shared method (\S+) <-")
_PAGE_IN_PATH = re.compile(r"(?:^|; )page (\S+) <- scenario")
_EVIDENCE_LIMIT = 240


def short_evidence(row: dict) -> str:
    """One readable line per test for the tables a person reads.

    The full structural paths repeat every element a scenario reaches and
    made the Impact Review hard to read; they stay in the embedded data.
    A person needs WHY the test is affected - the model's reason - and which
    of the changed things it touches: elements, page methods, shared-base
    methods, pages. 11 Nov 2026: a pull request changing a selector AND a
    method its tests call showed only the element; the method, which made the
    row must-update on its own, was in the hidden data only.
    """
    paths = row.get("evidence") or ""
    touched = [(label, sorted(set(rx.findall(paths))))
               for label, rx in (("Elements", _ELEMENT_IN_PATH), ("Methods", _METHOD_IN_PATH),
                                 ("Shared methods", _SHARED_IN_PATH), ("Pages", _PAGE_IN_PATH))]
    reason = " ".join((row.get("reason") or "").split())
    parts = []
    if reason:
        parts.append(reason if len(reason) <= _EVIDENCE_LIMIT
                     else reason[:_EVIDENCE_LIMIT - 3].rsplit(" ", 1)[0] + "...")
    parts += [f"{label}: {', '.join(names)}" for label, names in touched if names]
    if not parts:
        text = " ".join((row.get("evidence") or "-").split())
        parts.append(text if len(text) <= _EVIDENCE_LIMIT
                     else text[:_EVIDENCE_LIMIT - 3] + "...")
    return " - ".join(parts)


def _norm_path(path) -> str:
    try:
        from core.app_context import _normalize_path
        return _normalize_path(path or "")
    except Exception:
        return path or ""


def _reserved_paths() -> set:
    try:
        from core.app_context import AppContext
        return set(AppContext.load().reserved_paths_normalized())
    except Exception:                      # no app config (tests, other trackers)
        return set()


def _manual_section(report: dict) -> list:
    """Affected scenarios that have no test case cannot be decided in the
    Impact Review or handed over, so they would otherwise vanish from it.
    They are listed here for a person to revise by hand, with why."""
    unmarked = [r for r in report["ranked"] if not r.get("key")]
    if not unmarked:
        return []
    reserved = _reserved_paths()
    lines = ["", "Revise by hand - affected, but not decidable here (no test case):"]
    for r in unmarked:
        why = ("reserved file: the agents never edit it" if _norm_path(r.get("file")) in reserved
               else "no test case marker: link one and it becomes a review row")
        lines.append(f"- {r['ref']} ({r['tier']}, {r['score']}) - {why}")
    return lines


def _review_rows(report: dict, decided: dict | None = None) -> list:
    rows = []
    for r in sorted(report["ranked"], key=lambda r: (r["owner"] or "~", -r["score"])):
        if not r["key"]:
            continue                     # an unmarked scenario has no test case to decide on
        decision = (decided or {}).get(r["key"])
        if r["blocked_by"]:
            decision = "blocked by " + ",".join(r["blocked_by"])
        rows.append({"key": r["key"], "owner": r["owner"], "tier": r["tier"], "score": r["score"],
                     "evidence": short_evidence(r), "decision": decision})
    return rows


# ─────────────────────────────────────────────────────────────
# Stages 2-6 for each trigger
# ─────────────────────────────────────────────────────────────

NOT_ASSESSED_REASON = ("Not assessed by the model (its call failed): tier from the "
                       "structural and component evidence alone.")


def analyse_requirement(tracker, story_key: str, llm, settings: dict, root: Path,
                        host=None, uncovered: dict | None = None) -> dict:
    from core.app_context import AppContext
    from core.schemas import ChangeSeeds, ImpactAssessment
    from core.spend_budget import BudgetExceeded
    from config.paths import PROMPTS_DIR

    story = tracker.get_story(story_key)
    graph, sha = load_graph(root)
    # The project's names for the story's Components (letter case, plural, the
    # aliases table, one clear misspelling): the seeds prompt, the inventory
    # pages and layer 2 all match by them (core.app_context).
    from core.app_context import log_component_notices, matched_names, resolve_project_components
    matches = resolve_project_components(story.get("components") or [], Path(root))
    log_component_notices(matches, f"Agent 0 {story_key}")
    components = matched_names(matches)
    text = _story_text(story)

    # Stage 2: seeds, one model call, checked against the inventory
    prompt = ((PROMPTS_DIR / "agent0_seeds.md").read_text(encoding="utf-8")
              .replace("{story_text}", text)
              .replace("{components}", ", ".join(components) or "(none)")
              .replace("{inventory_json}", AppContext.load().load_page_inventory_json(components)))
    change = llm.invoke_structured(system_prompt="You are a senior QA analyst.",
                                   user_prompt=prompt, output_schema=ChangeSeeds)
    seeds = ia.validate_requirement_seeds(change, graph, components)
    # Uncovered-element hint: review-tier only, and only when switched on AND
    # the live uncovered snapshot was supplied. Off by default.
    if uncovered and settings.get("uncovered_hint", False):
        seeds, hits = ia.with_uncovered_hint(seeds, text, uncovered)
        if hits:
            logger.info("uncovered-element hint for %s: %s", story_key,
                        ", ".join(f"{p}.{e}" for p, e in hits))

    # Stages 3-4: candidates and the short list
    layer1 = ia.structural_candidates(graph, seeds)
    layer2, no_component = ia.semantic_candidates(graph, components, {c.ref for c in layer1})
    judged, not_judged = ia.shortlist(layer1, layer2, text, settings["max_candidates"])
    for c in judged:
        c.component = ia.component_match(c, graph, list(seeds.components))
    _owners_and_blocks(tracker, host, story_key, judged, settings)

    # Stage 5: adjudication, at most max_candidates per call; layer 1 never dropped.
    # A part whose call fails (after the client's retries and its fallback
    # model) does not throw away the parts already judged and paid for: its
    # candidates are ranked on their evidence alone and the report says so.
    judgements, dropped = {}, []
    unassessed, failure = [], None
    template = (PROMPTS_DIR / "agent0_adjudicate.md").read_text(encoding="utf-8")
    for chunk in ia.chunks(judged, settings["max_candidates"]):
        if not chunk:
            continue
        listing = "\n\n".join(
            f"## {c.id} - {c.title} ({c.file})\n"
            + "".join(f"{p['id']}: {p['text']}\n" for p in c.paths)
            + "Steps:\n" + "\n".join(f"  {s}" for s in c.steps) for c in chunk)
        try:
            assessment = llm.invoke_structured(
                system_prompt="You are a senior QA analyst.",
                user_prompt=template.replace("{story_text}", text)
                .replace("{behaviours}", "\n".join(f"- {b}" for b in seeds.behaviours)
                         or "(none)")
                .replace("{candidates}", listing),
                output_schema=ImpactAssessment)
        except BudgetExceeded:
            raise                          # a budget stop is never a partial report
        except Exception as e:                                     # noqa: BLE001
            from core.redaction import redact
            failure = redact(f"{type(e).__name__}: {str(e)[:200]}")
            logger.error("%s: the assessment of %d candidate(s) failed (%s) - they are "
                         "ranked on their evidence alone.", story_key, len(chunk), failure)
            unassessed += chunk
            continue
        kept, lost = ia.checked_assessments(assessment, chunk)
        judgements.update(kept)
        dropped += lost
    if unassessed and len(unassessed) == len(judged):
        # Nothing judged at all: a report would be the evidence alone with the
        # story's label consumed. Fail instead - the next scan tries again.
        raise RuntimeError(f"every candidate assessment failed ({failure})")

    failed_ids = {id(c) for c in unassessed}
    assessed = [c for c in judged if id(c) not in failed_ids]
    ranked = ia.rank(assessed, judgements, settings["weights"], settings["thresholds"])
    extra = {}
    if unassessed:
        rows = ia.rank(unassessed, {}, settings["weights"], settings["thresholds"],
                       signals=("structural", "component", "semantic"))
        for r in rows:
            r["reason"] = NOT_ASSESSED_REASON
        # Never shown as unaffected: not judged is what it is.
        ranked = sorted(ranked + [r for r in rows if r["tier"] != "unaffected"],
                        key=lambda r: (-r["score"], r["ref"]))
        quiet = {r["ref"] for r in rows if r["tier"] == "unaffected"}
        not_judged = list(not_judged) + [c for c in unassessed if c.ref in quiet]
        # Both places a reader finds them, so the banner's count adds up.
        extra = {"not_assessed": {"count": len(unassessed),
                                  "ranked": len(rows) - len(quiet), "not_judged": len(quiet),
                                  "error": failure}}
    report = ia.report_dict(story_key, requirement_hash(story), sha, ranked, not_judged,
                            no_component, seeds, dropped, change_type=change.change_type)
    report.update(extra)
    return report


def analyse_code_change(base_root: Path, head_root: Path, change_ref: str, settings: dict,
                        tracker=None, host=None) -> dict:
    graph, sha = load_graph(base_root)
    seeds = ia.code_change_seeds(Path(base_root), Path(head_root))
    return _structural_report(graph, sha, seeds, change_ref, settings, tracker, host,
                              ia.content_hash(change_ref, sorted(map(str, seeds.methods)),
                                              sorted(map(str, seeds.elements))))


def analyse_drift(drift: dict, root: Path, settings: dict, tracker=None, host=None) -> dict:
    graph, sha = load_graph(root)
    seeds = ia.drift_seeds(drift)
    return _structural_report(graph, sha, seeds, "inventory-drift", settings, tracker, host,
                              ia.content_hash("drift", sorted(map(str, seeds.elements)),
                                              sorted(seeds.pages)))


def _structural_report(graph, sha, seeds, change_ref, settings, tracker, host, chash) -> dict:
    """Code change and drift: stages 2, 3 and 6 only - no model (D1)."""
    layer1 = ia.structural_candidates(graph, seeds)
    judged, _ = ia.shortlist(layer1, [], "", max(settings["max_candidates"], len(layer1)))
    if tracker is not None:
        _owners_and_blocks(tracker, host, change_ref, judged, settings)
    ranked = ia.rank(judged, {}, settings["weights"], settings["thresholds"],
                     signals=("structural",))
    return ia.report_dict(change_ref, chash, sha, ranked, [], False, seeds, [])


# ─────────────────────────────────────────────────────────────
# Stage 7 - publish
# ─────────────────────────────────────────────────────────────

def _delta_text(change: dict | None, note: str = "") -> str | None:
    """D4: what a re-analysis added, removed and re-tiered - None for a first
    analysis, which has nothing to compare."""
    if change is None:
        return None
    if any(change.values()):
        return (f"{DELTA} Re-analysed: added {[r['ref'] for r in change['added']]}, removed "
                f"{[r['ref'] for r in change['removed']]}, tier changed "
                f"{[(t['ref'], t['from'], t['to']) for t in change['tier_changed']]}." + note)
    # A re-analysis runs only because the story changed (stage 0 skips an
    # unchanged one). Without this line a person sees a second report and has
    # to compare it by hand to learn that the edit changed nothing.
    return (f"{DELTA} Re-analysed after the story changed: no change to the affected tests "
            "or their tiers." + note)


def _post_delta(tracker, story_key: str, change: dict | None, note: str = "") -> None:
    """The delta on its own - only where no report comment goes with it (an
    approved review stands and nothing new is to be reviewed). Every other
    path carries it inside its report comment (_with_delta, F-31)."""
    text = _delta_text(change, note)
    if text:
        tracker.add_comment(story_key, text)


def _with_delta(body: str, change: dict | None) -> str:
    """The report comment with the delta as its second line: one comment per
    analysis, and the first line stays the report header the agents read."""
    text = _delta_text(change)
    if not text:
        return body
    head, _sep, rest = body.partition("\n")
    return f"{head}\n{text}\n{rest}" if rest else f"{head}\n{text}"


def _supersede_open_review(tracker, story_key: str, review: dict, report: dict,
                           settings: dict) -> str:
    """An open Impact Review whose rows a newer analysis no longer finds: its
    table emptied with a note (the data block is the new report's), and
    `impact-proposed` off the story, so it claims no test any more."""
    note = (f"Superseded: the analysis with hash {report['content_hash']} finds no "
            "test this change affects - nothing to decide here.")
    superseded = impact_review.render(story_key, [], intro=note) + "\n\n" + ia.embed(report)
    tracker.set_description(review["key"], tracker_text(tracker, superseded))
    tracker.remove_label(story_key, settings["labels"]["proposed"])
    return review["key"]


def publish(tracker, story_key: str, report: dict, settings: dict, dry_run: bool = False,
            force: bool = False) -> dict:
    """Shadow: one report comment. Live: the Impact Review (or ai-ready when
    there is nothing to review), with D4's delta against an earlier report."""
    labels = settings["labels"]
    if not force and _already_analysed(tracker, story_key, report["content_hash"], settings):
        if not dry_run:                                              # stage 0 guard
            tracker.remove_label(story_key, labels["check"])
        return {"story": story_key, "action": "unchanged"}
    previous, review = _previous_report(tracker, story_key, settings)
    if dry_run:
        print(_render_report(report, f"Impact report for {story_key} (dry run)"))
        return {"story": story_key, "action": "dry-run"}

    # A story with no Component: the report's own "No Component" line says so
    # and how to focus the analysis (F-31: no separate comment repeating it).
    title = f"Impact report for {story_key}"
    if settings["shadow_mode"]:
        # Shadow mode creates no review and adds no label, but it consumes the
        # trigger: Agent 1 skips impact-check (C1), so leaving it would hold
        # the story back for good and re-run the analysis on every scan.
        tracker.add_comment(story_key, tracker_text(
            tracker, _render_report(report, title + " (shadow mode)")))
        tracker.remove_label(story_key, labels["check"])
        return {"story": story_key, "action": "shadow-report", "affected": len(report["ranked"])}

    change = ia.delta(previous, report) if previous else None
    rows = _review_rows(report)
    prefix = settings["review"]["summary_prefix"]
    done = settings["review"]["done_status"].strip().lower()
    if not rows:
        tracker.add_comment(story_key, tracker_text(
            tracker, _with_delta(_render_report(report, title), change)))
        tracker.remove_label(story_key, labels["check"])
        settled = None
        if review and review["status"].strip().lower() != done:
            # An OPEN review from an earlier analysis: its rows no longer
            # hold. Left as it was, the story kept impact-proposed - which
            # Agent 1 skips - beside ai-ready, and approving the stale rows
            # later would hand over revisions nothing calls for (4 Nov 2026,
            # a story analysed again).
            settled = _supersede_open_review(tracker, story_key, review, report, settings)
        tracker.add_label(story_key, labels["ready"])
        out = {"story": story_key, "action": "nothing-to-review"}
        return {**out, "review_superseded": settled} if settled else out

    if review and review["status"].strip().lower() != done:
        # An open review: replace it, keeping decisions already made on rows
        # that did not change.
        decided = impact_review.parse(review["description"])
        tracker.set_description(review["key"], tracker_text(tracker, impact_review.render(
            story_key, _review_rows(report, decided))
            + "\n".join(_manual_section(report)) + "\n\n" + ia.embed(report)))
        review_key, action = review["key"], "review-updated"
    else:
        if review and change:
            # An approved review stands; the new one lists only what changed.
            # Removed tests are not rows - there is nothing left to decide on
            # them - so they are reported in the DELTA comment below, which is
            # posted on every path, including when no row remains.
            changed = {r["ref"] for r in change["added"]} | {t["ref"] for t in change["tier_changed"]}
            rows = [r for r in rows if any(x["ref"] in changed for x in report["ranked"]
                                           if x["key"] == r["key"])]
        if rows:
            description = (impact_review.render(story_key, rows, intro="Grouped by owning story.")
                           + "\n".join(_manual_section(report)) + "\n\n" + ia.embed(report))
            review_key = tracker.create_subtask(story_key, f"{prefix}: {story_key}",
                                                tracker_text(tracker, description))
            action = "review-created"
        else:
            review_key, action = review["key"], "no-new-impact"
    if action == "no-new-impact":
        _post_delta(tracker, story_key, change,
                    f" Nothing new to review; the approved review {review_key} stands.")
    else:
        # Stage 7: the ranked report on the change story itself, next to the
        # requirement. Its data block is in the Impact Review, where the agents
        # read it; the story no longer carries a second copy of it (F-31).
        body = _render_report(report, f"{title} - review {review_key}", data_in=review_key)
        tracker.add_comment(story_key, tracker_text(tracker, _with_delta(body, change)))
    # impact-check comes off on every path, or the next scan would analyse the
    # story again. With no new review the story keeps the labels it had.
    tracker.remove_label(story_key, labels["check"])
    if action != "no-new-impact":
        tracker.add_label(story_key, labels["proposed"])
    return {"story": story_key, "action": action, "review": review_key}


# ─────────────────────────────────────────────────────────────
# Stages 8-10 - hand-over, reconcile, outcome
# ─────────────────────────────────────────────────────────────

def hand_over_decided(tracker, settings: dict, host=None, llm=None,
                      root: Path | None = None, dry_run: bool = False) -> list:
    """Hand over every story whose Impact Review is Done and fully decided.

    dry_run: the real hand-over runs against a tracker that performs no
    writes (core.dry_run) and prints the writes it would make; the context
    update is not proposed, so a dry run costs no model call."""
    from core.impact_handover import HandoverRefused, decisions_from_review, handover
    out = []
    for s in tracker.find_stories_to_process(_proposed_selection(settings), max_results=50):
        _start_usage()
        try:
            review_key, decisions = decisions_from_review(tracker, s["key"], settings)
            if dry_run:
                from core import dry_run as dry
                recorder = dry.tracker(tracker)
                handover(recorder, s["key"], decisions, review_key=review_key, settings=settings)
                for line in recorder.describe():
                    print(line)
                out.append({"story": s["key"], "action": "would-hand-over", "review": review_key,
                            "writes": len(recorder.writes)})
                continue
            handover(tracker, s["key"], decisions, review_key=review_key, settings=settings)
            result = {"story": s["key"], "action": "handed-over", "review": review_key}
        except HandoverRefused as e:
            out.append({"story": s["key"], "action": "waiting", "why": str(e)})
            continue
        if root is not None:
            result.update(_propose_context(tracker, host, llm, s["key"], settings, root))
        _post_usage(tracker, s["key"])           # the context update's model calls
        out.append(result)
    return out


def _outcome_property(ref: str) -> str:
    """The issue property holding the outcome of one pull request (F-31)."""
    return f"agent0.outcome.{hashlib.sha1(str(ref).encode()).hexdigest()[:12]}"


def outcome_recorded(tracker, story_key: str, ref: str) -> bool:
    """The outcome of this pull request is already on the story: as an
    `[agent0:outcome]` comment (before F-31, or a tracker without issue
    properties) or as its hidden property."""
    head = f"{OUTCOME} pr: {ref} "
    if any(c.startswith(head) for c in tracker.get_comments(story_key)):
        return True
    from integrations.tracker import capability
    get = capability(tracker, "get_property")
    if get is None:
        return False
    try:
        return get(story_key, _outcome_property(ref)) is not None
    except Exception:                                              # noqa: BLE001
        return False


def save_outcome(tracker, story_key: str, ref: str, result: dict) -> str:
    """Keep the outcome, once per pull request. With the property ledger
    (core.usage_ledger.mode) it is hidden data - a person reads it as the line
    in Agent 5's report of that run (outcome_line); otherwise it is the
    original `[agent0:outcome]` comment. Returns where it went."""
    from core.usage_ledger import mode
    from integrations.tracker import capability
    setter = capability(tracker, "set_property")
    if setter is not None and mode(tracker) == "properties":
        setter(story_key, _outcome_property(ref), {"ref": ref, **result})
        return "property"
    tracker.add_comment(story_key, f"{OUTCOME} pr: {ref} | recall: {result['recall']} "
                                   f"precision: {result['precision']}\n{json.dumps(result)}")
    return "comment"


def outcome_line(result: dict) -> str:
    """The outcome as one line of Agent 5's report (Markdown)."""
    def share(v):
        return "n/a" if v is None else f"{v:.0%}"
    actual = sorted(set(result.get("actual_changed", [])) | set(result.get("actual_failed", [])))
    return (f"**Agent 0's prediction for this pull request:** recall {share(result['recall'])}, "
            f"precision {share(result['precision'])} - predicted "
            f"{len(result.get('predicted', []))} existing test(s) affected "
            f"({', '.join(result.get('predicted', [])) or 'none'}); this run changed or failed "
            f"{len(actual)} ({', '.join(actual) or 'none'}).")


def record_outcome(tracker, story_key: str, settings: dict, changed, failed,
                   ref: str, save: bool = True) -> dict | None:
    """Stage 10: the prediction against what the pull request's run showed,
    once per pull request. Works in shadow mode too - measuring is what the
    shadow period is for (design section 10). Called by Agent 5
    (core.impact_results.record_prediction_outcome).

    save=False measures without keeping it: Agent 5 puts the line in its
    report first, then calls save_outcome - one place for the reader."""
    if outcome_recorded(tracker, story_key, ref):
        return None
    report, _review = _previous_report(tracker, story_key, settings)
    if not report:
        return None                                   # no prediction, nothing to measure
    predicted = [r["key"] for r in report["ranked"] if r["key"]]
    result = ia.outcome(predicted, changed, failed)
    if save:
        save_outcome(tracker, story_key, ref, result)
    return result


def scan(tracker, host, llm, settings: dict | None = None, root: Path | None = None,
         uncovered: dict | None = None, dry_run: bool = False) -> list:
    """The scheduled scan: analyse every impact-check story, then hand over
    decided reviews. dry_run reaches both: reports are printed, not posted,
    and the hand-over prints the writes it would make (no context update)."""
    from config.paths import PROJECT_ROOT
    settings = settings or impact_settings()
    root = Path(root or PROJECT_ROOT)
    if not settings["enabled"] and not dry_run:
        logger.info("agents.agent0_impact.enabled is false - nothing to do.")
        return []
    results = []
    from core.spend_budget import BudgetExceeded
    from core.usage_ledger import IMPACT_ANALYST, story_usage
    from core import scan_attempts
    for s in tracker.find_stories_to_process(
            scan_attempts.selection_without_held(settings["selection"]), max_results=10):
        try:
            # A story that fails part-way posts its own cost (F-3).
            with story_usage(s["key"], IMPACT_ANALYST, jira=tracker, dry_run=dry_run):
                results.append(analyse_and_publish(tracker, s["key"], llm, settings, root,
                                                   host, dry_run=dry_run, uncovered=uncovered))
            scan_attempts.record_success(tracker, s["key"], AGENT, dry_run=dry_run)
        except BudgetExceeded as stop:
            # F-24: a held story is reported; the daily budget stops the scan
            # (the hand-overs below call the model too, so they wait as well).
            logger.error("Agent 0 stopped on %s: %s", s["key"], stop)
            results.append({"story": s["key"], "action": "budget", "error": str(stop)})
            if stop.stops_the_run:
                if stop.scope != "day":
                    raise                  # the provider refuses: main() says so, red
                return results
        except Exception as e:                                 # noqa: BLE001
            logger.error("Agent 0 failed on %s: %s", s["key"], e, exc_info=True)
            # G8: the same failure scan after scan holds the story (its own
            # comment); otherwise one note says why (G3).
            held = (not stops_retrying(e)
                    and scan_attempts.record_failure(tracker, s["key"], AGENT, e, dry_run))
            results.append({"story": s["key"], "action": "error", "error": str(e),
                            "held": held,
                            "handed_back": (not dry_run and not held
                                            and report_failure(tracker, s["key"], e, settings))})
    if settings["shadow_mode"]:
        return results                    # shadow mode never writes past a report
    results += retry_context_updates(tracker, host, llm, settings, root, dry_run=dry_run)
    # Reconcile (C7) is not run here: it has its own scheduled job
    # (scripts.impact_reconcile), which also covers hand-overs a person made
    # and shadow mode. Running it in two places would let two concurrent
    # runs count as the two scans that trigger an undo.
    results += hand_over_decided(tracker, settings, host=host, llm=llm, root=root,
                                 dry_run=dry_run)
    return results


# ─────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    from core.version import announce
    announce("Agent 0 (Impact Analyst)")                 # P2-19: the version this run is
    from dotenv import load_dotenv
    from config.paths import ENV_FILE       # the project's .env (QA_PROJECT_ROOT)
    load_dotenv(ENV_FILE)
    ap = argparse.ArgumentParser(prog="python -m agents.agent0_impact",
                                 description="Agent 0 (Impact Analyst)")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--scan", action="store_true", help="the scheduled scan")
    mode.add_argument("--story", help="analyse one story")
    mode.add_argument("--code-change", action="store_true", help="analyse a pull request's code change")
    mode.add_argument("--drift-report", help="analyse a staleness report (JSON)")
    ap.add_argument("--base", help="--code-change: checkout of the base branch")
    ap.add_argument("--head", help="--code-change: checkout of the pull request")
    ap.add_argument("--pr", type=int, help="--code-change: pull request number to comment on")
    ap.add_argument("--dry-run", action="store_true", help="print the report; write nothing")
    ap.add_argument("--force", action="store_true",
                    help="--story: analyse even when the story is unchanged since its last report")
    ap.add_argument("--uncovered-snapshot", metavar="PATH",
                    help="--scan / --story: a check_inventory_staleness --compare report. "
                         "Used only when uncovered_hint is on and the report is fresh.")
    args = ap.parse_args(argv)
    from core.config_schema import enforce
    enforce()            # a misspelt or mistyped key in config.yaml stops the run here (P0-6)
    if getattr(args, "story", None):      # a key of the tracker's shape, nothing more (P0-7)
        from integrations.tracker import require_key
        try:
            args.story = require_key(args.story)
        except ValueError as e:
            ap.error(str(e))

    settings = impact_settings()
    if args.force and not args.story:
        ap.error("--force is for one story: use it with --story")
    if not settings["enabled"] and not args.dry_run:
        print("agents.agent0_impact.enabled is false - nothing to do (use --dry-run to preview).")
        return 0
    from integrations.repo_host import get_repo_host
    tracker = get_tracker()
    host = get_repo_host()

    uncovered = _uncovered_for(args.uncovered_snapshot, settings)
    from core.spend_budget import BudgetExceeded
    try:
        return _run_mode(args, ap, settings, tracker, host, uncovered)
    except BudgetExceeded as stop:
        # F-24: the reason, not a traceback. The daily budget is not this
        # run's failure (the health alert is the notice); a held story is.
        print(f"[BUDGET] {stop}")
        return 0 if stop.scope == "day" else 1


def _run_mode(args, ap, settings, tracker, host, uncovered) -> int:
    from config.paths import PROJECT_ROOT
    from core.llm_client import LLMClient
    if args.scan:
        results = scan(tracker, host, LLMClient(temperature=0.0), settings, PROJECT_ROOT,
                       uncovered=uncovered, dry_run=args.dry_run)
        for r in results:
            print(r)
        # A story the scan failed on turns the run red, so the pipeline health
        # check sees repeated failures (a green run hid them).
        bad = failed(results)
        if bad:
            print(f"Agent 0 failed on {len(bad)} story(ies): "
                  + ", ".join(r["story"] for r in bad))
        return 1 if bad else 0
    if args.story:
        from core.usage_ledger import IMPACT_ANALYST, story_usage
        with story_usage(args.story.upper(), IMPACT_ANALYST, jira=tracker, dry_run=args.dry_run):
            print(analyse_and_publish(tracker, args.story.upper(), LLMClient(temperature=0.0),
                                      settings, PROJECT_ROOT, host, dry_run=args.dry_run,
                                      uncovered=uncovered, force=args.force))
        return 0
    if args.code_change:
        if not (args.base and args.head):
            ap.error("--code-change needs --base and --head")
        report = analyse_code_change(Path(args.base), Path(args.head), f"PR #{args.pr or '?'}",
                                     settings, tracker, host)
        body = _render_report(report, f"Impact of PR #{args.pr or '?'} (code change)")
        if args.dry_run or not args.pr:
            print(body)
        elif _posted_on_pr(host, args.pr, report["content_hash"]):
            print(f"PR #{args.pr}: unchanged since the last report")   # stage 0
        else:
            host.post_pr_comment(args.pr, for_pull_request(body))
        return 0
    drift = json.loads(Path(args.drift_report).read_text(encoding="utf-8"))
    report = analyse_drift(drift, PROJECT_ROOT, settings, tracker, host)
    body = _render_report(report, "Impact of the nightly inventory drift")
    if args.dry_run or settings["shadow_mode"] or not report["ranked"]:
        print(body)
        if not (args.dry_run or settings["shadow_mode"]):
            print(settle_drift_story(tracker, drift, report, settings))
        return 0
    story = _open_drift_story(tracker, settings)
    if story is None:
        story = tracker.create_story(
            "Maintenance: inventory drift", "The nightly inventory check found drift.\n\n"
            + "\n".join(report["seeds"]["elements"] + report["seeds"]["pages"]),
            _drift_components(report, PROJECT_ROOT),
            [settings["labels"]["check"], settings["labels"]["drift"]])
    print(publish(tracker, story, report, settings))
    return 0


def _uncovered_for(path: str | None, settings: dict) -> dict | None:
    """The uncovered snapshot to pass on, or None. Read only when the hint is
    switched on; every reason it is not used is logged, never raised."""
    if not settings.get("uncovered_hint", False):
        return None
    uncovered, why_not = ia.load_uncovered_snapshot(
        path, settings.get("uncovered_max_age_hours", 48))
    if why_not:
        logger.info("uncovered-element hint not used: %s", why_not)
        return None
    return uncovered


def settle_drift_story(tracker, drift: dict, report: dict, settings: dict) -> dict:
    """The drift is gone: a night that measured pages and found no drift
    affecting a test. 10 Nov 2026: the maintenance story's review, opened for
    a drift since fixed, stayed open with `impact-proposed` - the job returned
    before it reached the story - so its rows were listed as "blocked by" in
    every change story on those tests, for good. Now its open review is
    superseded (as a change story's is when a re-analysis finds nothing) and
    the night's report is posted, so the same drift coming back is analysed
    again. A review already Done (a person decided; the hand-over is theirs)
    and a night that measured no page (site down, login failed - nothing
    known) are left alone."""
    if not (drift.get("pages") or {}):
        return {"drift": "no page measured - drift story left as it is"}
    story = _open_drift_story(tracker, settings)
    if story is None:
        return {"drift": "none"}
    if settings["labels"]["proposed"] not in (tracker.get_story(story).get("labels") or []):
        return {"drift": "none", "story": story}
    _previous, review = _previous_report(tracker, story, settings)
    done = settings["review"]["done_status"].strip().lower()
    if not review or review["status"].strip().lower() == done:
        return {"drift": "none", "story": story, "review": review["key"] if review else None}
    settled = _supersede_open_review(tracker, story, review, report, settings)
    tracker.add_comment(story, tracker_text(tracker, _render_report(
        report, f"Impact report for {story} - no drift affects a test tonight; review "
                f"{settled} superseded")))
    return {"drift": "gone", "story": story, "review_superseded": settled}


def _drift_components(report: dict, root: Path) -> list:
    """The Components of the drifted pages - the maintenance-story template
    (design A1) carries a Component, like any story, so its later analysis
    is focused instead of whole-suite."""
    graph, _sha = load_graph(root)
    pages = {e.split(":", 1)[0] for e in report["seeds"]["elements"]} | set(report["seeds"]["pages"])
    return sorted({c for p in pages for c in graph.page_components.get(p, ())})


def for_pull_request(body: str) -> str:
    """The report for a pull request. It is Markdown already (pipe table,
    ```json data block); the data block is folded away under a summary, so the
    comment shows the table first. The first line, which the repeat check
    reads, is kept as it is."""
    start = body.find("```json")
    end = body.rfind("```")
    if start == -1 or end <= start:
        return body
    return (body[:start] + "<details><summary>Agent 0 data</summary>\n\n"
            + body[start:end + 3] + "\n</details>" + body[end + 3:])


def _posted_on_pr(host, pr_number: int, chash: str) -> bool:
    """Stage 0 for the code-change trigger: every push re-runs the workflow,
    but a report whose content (the seeds) is unchanged is not posted again."""
    return any(c.startswith(REPORT) and f"| hash: {chash} |" in c.split("\n", 1)[0]
               for c in host.get_pr_comments(pr_number))


def _open_drift_story(tracker, settings: dict) -> str | None:
    """The drift maintenance story still open, if any.

    Drift persists until someone fixes the inventory, so the nightly job finds
    it again and again. One story carries it: publish() then treats a repeat
    as a re-analysis (D4) - unchanged drift is skipped by the stage-0 guard, an
    open review is updated in place, an approved one gets a difference-only
    review - instead of a new story every night."""
    found = tracker.find_stories_to_process(
        {"issue_type": "Story", "required_labels": [settings["labels"]["drift"]],
         "allowed_statuses": settings["selection"]["allowed_statuses"]}, max_results=10)
    return found[0]["key"] if found else None


if __name__ == "__main__":
    sys.exit(main())
