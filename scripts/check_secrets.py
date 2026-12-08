"""Secrets in the tracked files, against the audited baseline (SECURITY.md).

`detect-secrets-hook --baseline` also rewrites the baseline's line numbers and
fails when they moved, so a pull request that only added lines above a known
finding (a fixture's fake key in a test, a sample in the guide) turned the
Security check red. This compares what a fresh scan finds with the baseline
by file and secret hash - never by line - and fails only on a finding the
baseline does not hold.

    python -m scripts.check_secrets            # exit 1 on a new finding

Needs detect-secrets (requirements-security.lock); reads, never writes.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / ".secrets.baseline"


def new_findings(scan: dict, baseline: dict) -> list[str]:
    """`file:line type` for every finding of `scan` whose (file, hash) the
    baseline does not hold."""
    known = {(f, s["hashed_secret"]) for f, items in baseline.get("results", {}).items()
             for s in items}
    return [f"{f}:{s.get('line_number')} {s.get('type')}"
            for f, items in sorted(scan.get("results", {}).items()) for s in items
            if (f, s["hashed_secret"]) not in known]


def main() -> int:
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, check=True, capture_output=True,
                           text=True).stdout.split()
    excluded = [f["pattern"] for f in baseline.get("filters_used", [])
                if f.get("path") == "detect_secrets.filters.regex.should_exclude_file"]
    args = ["detect-secrets", "scan", *files]
    for pattern in excluded:
        args += ["--exclude-files", pattern if isinstance(pattern, str) else "|".join(pattern)]
    scan = json.loads(subprocess.run(args, cwd=ROOT, check=True, capture_output=True,
                                     text=True).stdout)
    found = new_findings(scan, baseline)
    for item in found:
        print(f"new secret-like finding: {item}")
    if found:
        print("Remove and rotate a real secret; mark a false finding audited in "
              ".secrets.baseline (`detect-secrets scan --baseline .secrets.baseline`, then "
              "`detect-secrets audit .secrets.baseline`).")
        return 1
    print(f"no new finding ({len(files)} tracked files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
