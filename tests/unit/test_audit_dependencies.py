"""The dependency audit decides each finding by SECURITY.md's acceptance table
(scripts/audit_dependencies.py): an acceptance "until a fixed release" ends by
itself when the fix is published (11 Dec 2026: four orjson advisories with no
fixed release, accepted that way)."""
from pathlib import Path

from scripts import audit_dependencies as ad

ROOT = Path(__file__).resolve().parents[2]

TABLE = """# Security
### Accepted vulnerabilities

| Id | Package | Why accepted | Accepted until |
|---|---|---|---|
| GHSA-aaaa-bbbb-cccc (CVE-2026-1) | lib 1.0 | why | a dependency is upgraded |
| PYSEC-2026-9 (GHSA-dddd-eeee-ffff) | other 2.0 | why | A fixed release |
| PYSEC-2026-77 | gone 1.0 | why | A fixed release |

## Next section
| PYSEC-2026-5 | not | in | the table |
"""


def _report(*vulns):
    return {"dependencies": [{"name": n, "version": v, "vulns": [
        {"id": i, "aliases": a, "fix_versions": f}]} for n, v, i, a, f in vulns]}


def test_the_table_is_read_with_ids_and_aliases_and_stops_at_the_next_section():
    rows = ad.acceptances(TABLE)
    assert [sorted(r["ids"]) for r in rows] == [
        ["CVE-2026-1", "GHSA-AAAA-BBBB-CCCC"], ["GHSA-DDDD-EEEE-FFFF", "PYSEC-2026-9"],
        ["PYSEC-2026-77"]]
    assert rows[1]["until"] == "A fixed release"


def test_each_finding_is_decided_by_its_row():
    accepted = ad.acceptances(TABLE)
    found = ad.findings(_report(
        ("lib", "1.0", "PYSEC-2026-1", ["GHSA-aaaa-bbbb-cccc"], ["1.1"]),   # alias; condition row holds
        ("other", "2.0", "PYSEC-2026-9", [], []),                            # until a fix: none yet
        ("new", "3.0", "PYSEC-2026-50", [], ["3.1"]),                        # no row
    ))
    failures, ok, stale = ad.decide(found, accepted)
    assert len(ok) == 2 and stale == ["PYSEC-2026-77"]
    assert len(failures) == 1 and "PYSEC-2026-50 (fixed in 3.1): not accepted" in failures[0]


def test_an_acceptance_until_a_fixed_release_ends_when_the_fix_is_out():
    found = ad.findings(_report(("other", "2.0", "PYSEC-2026-9", [], ["2.1"])))
    failures, ok, _ = ad.decide(found, ad.acceptances(TABLE))
    assert ok == [] and "accepted until a fixed release, and 2.1 is out" in failures[0]


def test_this_repository_accepts_only_in_security_md():
    rows = ad.acceptances((ROOT / "SECURITY.md").read_text(encoding="utf-8"))
    assert rows and all(r["why"] and r["until"] for r in rows)
    workflow = (ROOT / ".github" / "workflows" / "security.yml").read_text(encoding="utf-8")
    assert "--ignore-vuln" not in workflow and "scripts.audit_dependencies" in workflow
