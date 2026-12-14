"""Known vulnerabilities in the locked dependencies, against SECURITY.md.

Runs pip-audit on the lock (JSON report) and decides each finding by the table
"Accepted vulnerabilities" in SECURITY.md - the one place an acceptance is
written, with its reason. A finding fails the check when:

  - no row of the table names it (by its id or any alias), or
  - its row is accepted "until a fixed release" and a fixed release now
    exists: the acceptance ends by itself, so an upgrade cannot be forgotten.

A row accepted until something else (a named condition, e.g. "when
pytest-playwright is upgraded") holds until a person removes it. A row that
names no current finding is reported as stale (not a failure): the upgrade has
happened and the row can go.

    python -m scripts.audit_dependencies                     # runs pip-audit on requirements.lock
    python -m scripts.audit_dependencies --report audit.json # decides a saved pip-audit -f json report

Exit 0 when every finding is accepted and still within its acceptance, 1
otherwise, 2 when pip-audit could not produce a report. Standard library only:
it runs before the project's dependencies are installed.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECURITY_MD = ROOT / "SECURITY.md"
UNTIL_FIX = re.compile(r"^\s*a fixed release\b", re.I)
_ID = re.compile(r"\b(?:GHSA(?:-[0-9a-z]{4}){3}|PYSEC-\d{4}-\d+|CVE-\d{4}-\d+|OSV-\d{4}-\d+)\b", re.I)


def acceptances(text: str) -> list[dict]:
    """Rows of the "Accepted vulnerabilities" table: {ids, package, why, until}."""
    rows, inside, header = [], False, None
    for line in text.splitlines():
        if line.strip().lower().startswith("### accepted vulnerabilities"):
            inside = True
            continue
        if inside and line.startswith("#"):
            break
        if not inside or not line.lstrip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if header is None:
            header = [c.lower() for c in cells]
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        row = dict(zip(header, cells))
        ids = {i.upper() for i in _ID.findall(row.get("id", ""))}
        if ids:
            rows.append({"ids": ids, "package": row.get("package", ""),
                         "why": row.get("why accepted", ""),
                         "until": row.get("accepted until", row.get("review when", ""))})
    return rows


def findings(report: dict) -> list[dict]:
    """Each vulnerability in a pip-audit JSON report, once per (package, id)."""
    seen, out = set(), []
    for dep in report.get("dependencies", []):
        for v in dep.get("vulns", []) or []:
            key = (dep.get("name"), v.get("id"))
            if key in seen:
                continue
            seen.add(key)
            out.append({"package": dep.get("name", ""), "version": dep.get("version", ""),
                        "id": v.get("id", ""), "aliases": list(v.get("aliases") or []),
                        "fix": list(v.get("fix_versions") or [])})
    return out


def decide(found: list[dict], accepted: list[dict]) -> tuple[list[str], list[str], list[str]]:
    """(failures, accepted lines, stale rows)."""
    failures, ok, used = [], [], set()
    for f in found:
        names = {f["id"].upper(), *(a.upper() for a in f["aliases"])}
        label = f"{f['package']} {f['version']} {f['id']}"
        row = next((i for i, r in enumerate(accepted) if r["ids"] & names), None)
        if row is None:
            fix = f" (fixed in {', '.join(f['fix'])})" if f["fix"] else " (no fixed release yet)"
            failures.append(f"{label}{fix}: not accepted in SECURITY.md - upgrade, or accept it "
                            "there with its reason")
            continue
        used.add(row)
        r = accepted[row]
        if UNTIL_FIX.match(r["until"]) and f["fix"]:
            failures.append(f"{label}: accepted until a fixed release, and {', '.join(f['fix'])} "
                            "is out - upgrade, then remove its row from SECURITY.md")
        else:
            ok.append(f"{label}: accepted ({r['until'] or 'see SECURITY.md'})")
    stale = [", ".join(sorted(r["ids"])) for i, r in enumerate(accepted) if i not in used]
    return failures, ok, stale


def run_pip_audit(requirements: str) -> dict:
    cmd = [sys.executable, "-m", "pip_audit", "-f", "json", "--progress-spinner", "off",
           "--require-hashes", "--disable-pip", "-r", requirements]
    done = subprocess.run(cmd, capture_output=True, text=True)
    try:
        return json.loads(done.stdout)
    except ValueError:
        sys.stderr.write(done.stderr[-2000:])
        raise SystemExit(2)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--requirements", default="requirements.lock")
    ap.add_argument("--report", help="a saved `pip-audit -f json` report instead of a run")
    ap.add_argument("--security-md", default=str(SECURITY_MD))
    args = ap.parse_args(argv)
    report = (json.loads(Path(args.report).read_text(encoding="utf-8")) if args.report
              else run_pip_audit(args.requirements))
    accepted = acceptances(Path(args.security_md).read_text(encoding="utf-8"))
    failures, ok, stale = decide(findings(report), accepted)
    try:
        from core.ci_env import annotate
    except Exception:                                              # noqa: BLE001
        def annotate(level, message, **_):
            print(f"{level.upper()}: {message}")
    for line in ok:
        print(f"[ACCEPTED] {line}")
    for row in stale:
        annotate("warning", f"SECURITY.md accepts {row}, which no locked dependency has now: "
                            "remove its row")
    for line in failures:
        annotate("error", line)
    print(f"{len(failures)} failing, {len(ok)} accepted, {len(stale)} stale acceptance(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
