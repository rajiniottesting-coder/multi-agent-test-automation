"""Agent 0 settings: `agents.agent0_impact` in config.yaml, merged over defaults.

Every label, threshold and switch Agent 0 and its hand-over use comes from
here, so no module hard-codes a label name (A4's rule for link types applies
to labels too). A deployment without the block gets the defaults below, which
leave Agent 0 DISABLED and in SHADOW mode: nothing is written until a person
switches it on.
"""
from __future__ import annotations

import copy

DEFAULTS: dict = {
    "enabled": False,          # master switch: the scan and the workflow do nothing while false
    "shadow_mode": True,       # report only: no Impact Review, no label added, no hand-over
    "uncovered_hint": False,   # E1 follow-up: a named uncovered element adds its page as a review candidate
    "uncovered_max_age_hours": 48,   # an older uncovered snapshot is ignored, never trusted
    "selection": {
        "issue_type": "Story",
        "allowed_statuses": ["To Do", "In Progress", "In Review"],
        "required_labels": ["impact-check"],
        "excluded_labels": ["ai-skip", "budget-hold"],   # budget-hold: F-24
    },
    "labels": {
        "check": "impact-check",
        "proposed": "impact-proposed",
        "applied": "impact-applied",
        "reverted": "impact-reverted",
        "ready": "ai-ready",
        "drift": "inventory-drift",       # marks the one open drift maintenance story
        # A story whose context update failed: the next scan proposes it again.
        "context_retry": "context-update-retry",
    },
    "review": {
        "issue_type": "Subtask",          # a standard type on every Jira plan
        "summary_prefix": "Impact Review",
        "done_status": "Done",
    },
    "weights": {"structural": 0.45, "component": 0.15, "semantic": 0.15, "adjudicated": 0.25},
    "thresholds": {"must_update": 0.6, "review": 0.3},
    "max_candidates": 300,
    "reconcile": {"closed_scans": 2, "no_pr_days": 14,
                  # Pipeline-progress labels a closed-unmerged PR makes untrue:
                  # removed on undo so the story can simply be retried.
                  "reset_labels": ["ai-processed", "human-approved", "ai-coded", "ai-incomplete",
                                   "tests-run"],
                  # A NEW story's PR closed unmerged (F-16): off so it is not
                  # re-coded by itself; its test cases stay approved-in-waiting.
                  "story_reset_labels": ["human-approved", "ai-coded", "ai-incomplete",
                                         "tests-run"]},
    # Live mode only: when a change story is handed over (or has nothing to
    # review), propose the inventory / context-note wording update as a pull
    # request for a person to merge after deployment (core.context_update).
    "context_update": {"enabled": True, "branch_prefix": "context-update/",
                       # When a story's PR merges: the facts its feature adds to
                       # the notes, as a reviewed PR (core.context_update, F-8).
                       "additions": True, "max_addition_chars": 1500,
                       # Each app-context module goes into the prompt of every story
                       # it is selected for: one over this many characters fails
                       # the unit suite and is reported in a notes PR (F-9).
                       "module_budget_chars": 8000},
    # Nightly drift job: the inventory changes the crawl implies, as one rolling
    # pull request for a person to merge (core.inventory_update). A key the
    # code directories name is never removed; a page with more than hold_ratio
    # of its selectors stale is never edited.
    "inventory_update": {"enabled": True, "branch_prefix": "inventory-update/",
                         "max_additions_per_page": 20, "hold_ratio": 0.5,
                         "code_dirs": ["pages", "tests"],
                         # The same new element on every measured page (at least
                         # this many) is a shared section: listed, not added.
                         "layout_min_pages": 3},
}


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def impact_settings(raw: dict | None = None) -> dict:
    """The effective settings. `raw` overrides config.yaml (tests)."""
    if raw is None:
        try:
            from core import yaml_io
            from config.paths import CONFIG_YAML
            data = yaml_io.load_file(CONFIG_YAML) or {}
            raw = (data.get("agents") or {}).get("agent0_impact") or {}
        except Exception:                      # unreadable config -> safe defaults
            raw = {}
    return _merge(DEFAULTS, raw)
