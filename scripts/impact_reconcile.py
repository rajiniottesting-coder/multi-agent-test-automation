"""Settle every change story labelled impact-applied (Agent 0, C7), and every
other coded story whose pull request was closed without merging (F-16).

Merged pull request -> trace line on each owner, impact-applied off.
Closed without merging on two consecutive scans -> revised test cases
restored from their snapshots (unless edited since), links and retired
labels removed, story labelled impact-reverted. See core/impact_reconcile.py.

    python -m scripts.impact_reconcile
    python -m scripts.impact_reconcile --story PRJ-210
    python -m scripts.impact_reconcile --dry-run     # print the writes; make none

Runs whatever agents.agent0_impact.enabled and shadow_mode say: it acts only
on stories labelled impact-applied, which exist only after a hand-over - by a
person (scripts.impact_handover, phase C) or by Agent 0 (D5) - and a closed
pull request must be undone either way. Scheduled by the reconcile job in
.github/workflows/agent0_impact.yml, the one place it runs.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")


def main(argv=None) -> int:
    from dotenv import load_dotenv
    from config.paths import ENV_FILE       # the project's .env (QA_PROJECT_ROOT)
    load_dotenv(ENV_FILE)
    from core.impact_reconcile import reconcile_all, reconcile_one
    from core.impact_settings import impact_settings
    from integrations.repo_host import get_repo_host
    from integrations.tracker import get_tracker

    ap = argparse.ArgumentParser(prog="python -m scripts.impact_reconcile")
    ap.add_argument("--story", help="settle one story only (a change story or a coded one)")
    ap.add_argument("--dry-run", action="store_true",
                    help="run the real reconcile, print every write it would make, make none")
    args = ap.parse_args(argv)

    settings = impact_settings()
    tracker, host = get_tracker(), get_repo_host()
    if args.dry_run:
        from core import dry_run
        tracker, host = dry_run.tracker(tracker), dry_run.repo_host(host)
    results = ([reconcile_one(tracker, host, args.story.upper(), settings)] if args.story
               else reconcile_all(tracker, host, settings))
    for r in results:
        print(f"{r['story']}: {r['action']}" + (f" ({r.get('error')})" if r.get("error") else ""))
    if args.dry_run:
        for line in tracker.describe() + host.describe():
            print(line)
    return 1 if any(r["action"] == "error" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
