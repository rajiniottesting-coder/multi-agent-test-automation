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
__version__ = "1.0.0-rc.1"
