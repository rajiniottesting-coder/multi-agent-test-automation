"""Copy the framework's runtime files into a client project, or check them (P0-1).

A client project (templates/client/) holds only the application's files -
config, inventory, notes, features, page objects, step definitions - and runs
the agents from a framework release. A few framework files must sit inside the
project's own tree, because Python and pytest find them there:

    pages/base_page.py            every page object's base class
    pages/__init__.py
    tests/__init__.py
    tests/conftest.py             the browser, config and base-URL fixtures
    tests/step_defs/__init__.py
    tests/step_defs/conftest.py   login roles and the page-object fixtures

This copies them from the framework (FRAMEWORK_ROOT) into the project
(--root, else QA_PROJECT_ROOT) and records the framework version and each
file's hash in `.framework-version`. `--check` fails when a copy differs from
the framework's - an edited copy, or a framework upgrade not synced yet - so a
client never runs page objects against an older BasePage than its agents
expect. Run in this repository (the framework's own project) it changes
nothing: the files are the framework's.

    python -m scripts.client_sync --root /path/to/client           # copy
    python -m scripts.client_sync --root /path/to/client --check   # exit 1 on a difference
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

RUNTIME_FILES = (
    "pages/__init__.py",
    "pages/base_page.py",
    "tests/__init__.py",
    "tests/conftest.py",
    "tests/step_defs/__init__.py",
    "tests/step_defs/conftest.py",
)
RECORD = ".framework-version"


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


def differences(project: Path, framework: Path) -> list[str]:
    """The runtime files whose copy in `project` is not the framework's."""
    if project.resolve() == framework.resolve():
        return []
    return [rel for rel in RUNTIME_FILES
            if _digest(project / rel) != _digest(framework / rel)]


def sync(project: Path, framework: Path, version: str) -> list[str]:
    """Copy every runtime file that differs; write the record. Returns the
    files copied."""
    if project.resolve() == framework.resolve():
        return []
    copied = []
    for rel in differences(project, framework):
        target = project / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((framework / rel).read_bytes())
        copied.append(rel)
    (project / RECORD).write_text(json.dumps(
        {"framework_version": version,
         "files": {rel: _digest(framework / rel) for rel in RUNTIME_FILES}},
        indent=2) + "\n", encoding="utf-8")
    return copied


def main(argv=None) -> int:
    from config.paths import FRAMEWORK_ROOT, PROJECT_ROOT
    from core.version import __version__
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", type=Path, default=PROJECT_ROOT,
                    help="the client project's root (default: QA_PROJECT_ROOT)")
    ap.add_argument("--check", action="store_true",
                    help="exit 1 when a copy differs from the framework's")
    args = ap.parse_args(argv)
    if args.check:
        stale = differences(args.root, FRAMEWORK_ROOT)
        for rel in stale:
            print(f"differs from framework {__version__}: {rel}")
        if stale:
            print("Run: python -m scripts.client_sync --root <project>  (an edit to a "
                  "framework file belongs in the framework, not in the copy)")
            return 1
        print(f"framework runtime files match framework {__version__}")
        return 0
    copied = sync(args.root, FRAMEWORK_ROOT, __version__)
    print(f"framework {__version__}: {len(copied)} file(s) copied"
          + (": " + ", ".join(copied) if copied else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
