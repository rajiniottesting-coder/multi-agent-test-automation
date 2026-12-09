"""Undo what a validation run wrote on one tracker issue: comments, hidden
issue properties, and properties put back to the values they had.

    python -m scripts.revert_issue_writes --issue PRJ-7 \\
        --comments 101,102 --delete-properties llm.usage.X,llm.reset.Y \\
        --set-properties '{"llm.comment": {"ref": "..."}}' --confirm REVERT

Run by hand only (.github/workflows/revert_issue_writes.yml, or locally with
the tracker's credentials in .env). A live validation proves a change on a
real story, and the story must then be back as it was. Labels and status can
be put back from the tracker's own screen. Comments the agents wrote, and the
hidden properties behind the cost ledger (`llm.*`), the report fingerprints
(`agent5.report`) and the results trend (`trend.*`), cannot. Left behind,
they would count the validation's cost and results on the story from then on.

Guards, each on every item:
  - nothing happens without `--confirm REVERT`;
  - every comment id must be a comment of THIS issue, and every property
    to delete a property it has; anything else is reported and left alone;
  - at most `--max` items (default 50) in one run.
Comments are deleted, never edited. A property is deleted or set to the
exact JSON given; nothing else on the issue changes. Exit 1 when any item
was not done, so a refusal is never mistaken for done. A deleted comment
cannot be restored: record what the run wrote before reverting it.
"""
from __future__ import annotations

import argparse
import json
import re
import sys

# A value that is one issue key, in the tracker's shape (tracker.key_pattern).
from integrations.tracker import key_regex
KEY = key_regex(whole=True)


def _items(text: str) -> list[str]:
    return list(dict.fromkeys(t.strip() for t in re.split(r"[,\s]+", text or "") if t.strip()))


def plan(issue: str, comments: str, delete_properties: str, set_properties: str,
         confirm: str, limit: int = 50) -> tuple[dict | None, str]:
    """(the work, "") or (None, why nothing will be done). Pure."""
    issue = (issue or "").strip().upper()
    if not KEY.match(issue):
        return None, f"not an issue key: {issue or '(none)'}"
    if confirm != "REVERT":
        return None, "pass --confirm REVERT (a deleted comment cannot be restored)"
    ids = _items(comments)
    bad = [c for c in ids if not c.isdigit()]
    if bad:
        return None, f"not comment ids: {', '.join(bad)}"
    try:
        to_set = json.loads(set_properties) if (set_properties or "").strip() else {}
    except json.JSONDecodeError as e:
        return None, f"--set-properties is not JSON: {e}"
    if not isinstance(to_set, dict):
        return None, "--set-properties must be a JSON object {key: value}"
    to_delete = _items(delete_properties)
    both = sorted(set(to_delete) & set(to_set))
    if both:
        return None, f"a property is both deleted and set: {', '.join(both)}"
    total = len(ids) + len(to_delete) + len(to_set)
    if not total or total > limit:
        return None, f"give 1 to {limit} items (got {total})"
    return {"issue": issue, "comments": ids, "delete": to_delete, "set": to_set}, ""


def run(tracker, work: dict) -> tuple[list[str], int]:
    """Do the work against `tracker`. (report lines, items not done)."""
    issue, lines, failed = work["issue"], [], 0
    from integrations.tracker import capability
    needed = [n for n in ("property_keys", "delete_comment", "delete_property", "set_property")
              if capability(tracker, n) is None]
    if needed:
        return [f"the tracker adapter offers no {', '.join(needed)} - nothing reverted"], 1
    keys = set(tracker.property_keys(issue) or [])
    for cid in work["comments"]:
        try:
            if tracker.delete_comment(issue, cid):
                lines.append(f"deleted  comment {cid}")
                continue
            why = f"not a comment of {issue}"
        except Exception as e:                                     # noqa: BLE001
            why = f"{type(e).__name__}: {e}"
        failed += 1
        lines.append(f"KEPT     comment {cid} - {why}")
    for key in work["delete"]:
        if key not in keys:
            failed += 1
            lines.append(f"KEPT     property {key} - {issue} has no such property")
            continue
        try:
            tracker.delete_property(issue, key)
            lines.append(f"deleted  property {key}")
        except Exception as e:                                     # noqa: BLE001
            failed += 1
            lines.append(f"KEPT     property {key} - {type(e).__name__}: {e}")
    for key, value in work["set"].items():
        try:
            tracker.set_property(issue, key, value)
            lines.append(f"set      property {key}")
        except Exception as e:                                     # noqa: BLE001
            failed += 1
            lines.append(f"KEPT     property {key} - {type(e).__name__}: {e}")
    done = len(work["comments"]) + len(work["delete"]) + len(work["set"]) - failed
    lines.append(f"{issue}: {done} done, {failed} not done.")
    return lines, failed


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--issue", required=True)
    ap.add_argument("--comments", default="", help="comment ids to delete")
    ap.add_argument("--delete-properties", default="", help="property keys to delete")
    ap.add_argument("--set-properties", default="", help='JSON object {"key": value} to write')
    ap.add_argument("--confirm", default="", help="must be REVERT")
    ap.add_argument("--max", type=int, default=50)
    args = ap.parse_args(argv)
    work, why = plan(args.issue, args.comments, args.delete_properties,
                     args.set_properties, args.confirm, args.max)
    if work is None:
        print(f"Nothing reverted: {why}.")
        return 1
    from config import _ensure_env_file_loaded
    _ensure_env_file_loaded()
    from integrations.tracker import capability, get_tracker
    tracker = get_tracker()
    missing = [name for name in ("delete_comment", "property_keys", "delete_property",
                                 "set_property") if capability(tracker, name) is None]
    if missing:
        print(f"Nothing reverted: this tracker lacks {', '.join(missing)}.")
        return 1
    lines, failed = run(tracker, work)
    print("\n".join(lines))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
