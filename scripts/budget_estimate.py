"""Will a story's next step - and the rest of it - fit the model budget?

The same assessment the budget preflight makes before Agent 1 drafts and
before Agent 2 codes (core/spend_budget.py), printed for a person: the estimate
of each remaining step (the 75th percentile of its last successful runs, or
budget.estimates_usd), what is left of the story's budget and of today's, and
whether it fits. Reads only; posts and labels nothing.

    python -m scripts.budget_estimate --story PRJ-12
    python -m scripts.budget_estimate --story PRJ-12 --stage agent2_initial

Without --stage the step is chosen from the story's labels: not yet drafted
-> agent1; drafted -> agent2_initial; ai-update -> agent2_update;
ai-regenerate -> agent2_regenerate.

Exit codes: 0 it fits, 1 it does not, 2 the story or the tracker cannot be read.
"""
from __future__ import annotations

import argparse
import sys


def stage_from_labels(labels: list, agent1: dict, agent2: dict) -> str:
    labels = set(labels or [])
    if agent2.get("update_label", "ai-update") in labels:
        return "agent2_update"
    if agent2.get("regenerate_label", "ai-regenerate") in labels:
        return "agent2_regenerate"
    drafted = agent1.get("completion_label", "ai-processed")
    return "agent2_initial" if drafted in labels else "agent1"


def render(story_key: str, a: dict) -> str:
    from core.spend_budget import STAGE_WORDS

    def usd(v):
        return "unlimited" if v is None else f"${v:.2f}"
    lines = [f"Budget estimate for {story_key} - next step: {STAGE_WORDS[a['stage']]}", ""]
    lines += [f"  {STAGE_WORDS.get(st, st):<40} ${u:>6.2f}   ({src})"
              for st, u, src in a["breakdown"]]
    lines += ["",
              f"  needed now            {usd(a['needed_now'])}",
              f"  needed to finish      {usd(a['needed_story'])}",
              f"  story: spent {usd(a['story_spent'])} of {usd(a['story_allowance'])}"
              f" - left {usd(a['story_left'])}",
              f"  today: spent {usd(a['day_spent'])} of {usd(a['day_limit'])}"
              f" - left {usd(a['day_left'])}",
              ""]
    if not a["fits_story"]:
        lines.append("  DOES NOT FIT the story's budget: the preflight would hold it.")
    elif not a["fits_day"]:
        lines.append("  DOES NOT FIT today's budget: the preflight would make it wait for "
                     "tomorrow.")
    else:
        lines.append("  FITS: the step can start.")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog="example:\n  python -m scripts.budget_estimate --story PRJ-12")
    ap.add_argument("--story", required=True, help="the story's key")
    ap.add_argument("--stage", choices=["agent1", "agent2_initial", "agent2_regenerate",
                                        "agent2_update"],
                    help="the next step (default: from the story's labels)")
    args = ap.parse_args(argv)
    try:
        from dotenv import load_dotenv
        from config.paths import ENV_FILE       # the project's .env (QA_PROJECT_ROOT)
        load_dotenv(ENV_FILE)
    except Exception:                                              # noqa: BLE001
        pass
    from core import spend_budget
    try:
        from integrations.tracker import get_tracker
        tracker = get_tracker()
        story = tracker.get_story(args.story) or {}
    except Exception as e:                                         # noqa: BLE001
        print(f"[FAIL] the story or the tracker cannot be read: {type(e).__name__}: {e}")
        return 2
    stage = args.stage
    if stage is None:
        from core import yaml_io
        from config.paths import CONFIG_YAML
        agents = (yaml_io.load_file(CONFIG_YAML) or {}).get("agents") or {}
        stage = stage_from_labels(story.get("labels") or [], agents.get("agent1_analyst") or {},
                                  agents.get("agent2_coder") or {})
    a = spend_budget.assess(args.story, stage, tracker)
    print(render(args.story, a))
    return 0 if a["fits_story"] and a["fits_day"] else 1


if __name__ == "__main__":
    sys.exit(main())
