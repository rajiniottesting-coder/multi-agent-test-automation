"""The framework's version (semantic versioning; CHANGELOG.md, docs/UPGRADING.md).

MAJOR: a client must change something to upgrade (a config key renamed, a
       runtime file's contract, a workflow input). MINOR: new features,
       nothing to change. PATCH: fixes only. A pre-release carries a suffix
       (`1.0.0-rc.1`) and is published as a pre-release.

The release workflow (.github/workflows/release.yml, scripts/release.py)
refuses a tag that is not `v` + this value, or whose version has no section
in CHANGELOG.md. The framework is released as a source archive, not a wheel:
its top-level packages (config, pages, tests) share names with a project's
own folders, so it runs from a checkout on PYTHONPATH (templates/client/).
"""
__version__ = "1.0.0-rc.2"


def stamp() -> str:
    """The framework's version and, in CI, the commit it ran from:
    `qa-agents-framework 1.0.0-rc.1 (4e52a16)` (P2-19). Every agent run says
    it once (announce), the usage ledger keeps it with each cost record, the
    Allure environment shows it, and the support bundle starts with it - so a
    report can always be matched to the code that made it."""
    import os
    sha = (os.getenv("GITHUB_SHA") or "")[:7]
    return f"qa-agents-framework {__version__}" + (f" ({sha})" if sha else "")


def announce(what: str) -> str:
    """Log the stamp for this run and, in GitHub Actions, add it to the job's
    summary. Never raises; returns the line."""
    import logging
    import os
    line = f"{stamp()} - {what}"
    logging.getLogger("qa-agents-framework").info(line)
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        try:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(f"<sub>{line}</sub>\n\n")
        except OSError:
            pass
    return line
