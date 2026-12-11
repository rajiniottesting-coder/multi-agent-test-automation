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

A client project in a repository of its own also runs the framework's
pipeline - Agents 0 to 5, the hand-off, the sweeper, the health checks, the
reports - as the SAME workflow files the framework runs, not a reduced copy: the
agent workflows and the composite actions they use.
Which files: the `pipelines.client_files` setting (core/ops_settings.py).
Their jobs find the framework's code through .github/actions/qa-framework
(this repository, or the release `.framework-version` names - or its
`framework_ref`, a commit or tag to try before a release - checked out into
.qa-framework/). They are copied when the project is a repository's root
(a `.git` there) or `--pipeline` is given; a project folder inside the
framework's repository (examples/<app>) runs the framework's own workflows
and gets none. The release-only workflows (release, container image,
security scans, prompt regression) stay the framework's.

This copies them from the framework (FRAMEWORK_ROOT) into the project
(--root, else QA_PROJECT_ROOT) and records the framework version and each
file's hash in `.framework-version`. `--check` fails when a copy differs from
the framework's - an edited copy, or a framework upgrade not synced yet - so a
client never runs page objects against an older BasePage than its agents
expect. Run in this repository (the framework's own project) it changes
nothing: the files are the framework's.

    python -m scripts.client_sync --root /path/to/client           # copy
    python -m scripts.client_sync --root /path/to/client --check   # exit 1 on a difference
    python -m scripts.client_sync --root /path/to/new --new        # start a project: the template, then the copy

From the container image, with no framework repository at hand:
    docker run --rm -v "<folder>:/project" <image> sync --new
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
def pipeline_files() -> tuple:
    """The pipeline a client repository runs: the framework's own files,
    copied (core.ops_settings `pipelines.client_files` - this repository's
    are GitHub Actions; another CI's pipeline lists its own)."""
    from core.ops_settings import section
    return tuple(section("pipelines").get("client_files") or ())


RECORD = ".framework-version"


def _recorded(project: Path) -> dict:
    try:
        data = json.loads((project / RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def with_pipeline(project: Path, wanted: bool | None = None) -> bool:
    """Does `project` carry the pipeline files? `wanted` when given; else
    what its record says; else whether it is a repository's root."""
    if wanted is not None:
        return wanted
    record = _recorded(project)
    if "pipeline" in record:
        return bool(record["pipeline"])
    return (project / ".git").exists()


def synced_files(project: Path, wanted: bool | None = None) -> tuple:
    return RUNTIME_FILES + (pipeline_files() if with_pipeline(project, wanted) else ())


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


def missing_in_framework(project: Path, framework: Path, pipeline: bool | None = None) -> list[str]:
    """Files to sync that the framework itself does not have - a release
    archive or image built without them. Never skipped quietly: a project
    synced from it would lack them (its pipeline, say) and nothing would say so."""
    return [rel for rel in synced_files(project, pipeline) if not (framework / rel).is_file()]


def differences(project: Path, framework: Path, pipeline: bool | None = None) -> list[str]:
    """The synced files whose copy in `project` is not the framework's."""
    if project.resolve() == framework.resolve():
        return []
    return [rel for rel in synced_files(project, pipeline)
            if _digest(project / rel) != _digest(framework / rel)]


def sync(project: Path, framework: Path, version: str,
         pipeline: bool | None = None) -> list[str]:
    """Copy every runtime file that differs; write the record. Returns the
    files copied."""
    if project.resolve() == framework.resolve():
        return []
    pipeline = with_pipeline(project, pipeline)
    missing = missing_in_framework(project, framework, pipeline)
    if missing:
        raise FileNotFoundError("the framework at " f"{framework} has no {', '.join(missing)}")
    copied = []
    for rel in differences(project, framework, pipeline):
        target = project / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((framework / rel).read_bytes())
        copied.append(rel)
    record = {"framework_version": version}
    ref = _recorded(project).get("framework_ref")
    if ref:                                 # a commit or tag tried before a release: kept
        record["framework_ref"] = ref
    if pipeline:
        record["pipeline"] = True
    record["files"] = {rel: _digest(framework / rel) for rel in synced_files(project, pipeline)}
    (project / RECORD).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return copied


def start_project(project: Path, framework: Path) -> list[str]:
    """templates/client/ into `project`: every template file not there yet (a
    file the project has is never overwritten). Returns the files written."""
    template = framework / "templates" / "client"
    written = []
    for path in sorted(template.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        rel = path.relative_to(template)
        target = project / rel
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())
        written.append(rel.as_posix())
    return written


def main(argv=None) -> int:
    from config.paths import FRAMEWORK_ROOT, PROJECT_ROOT
    from core.version import __version__
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", type=Path, default=PROJECT_ROOT,
                    help="the client project's root (default: QA_PROJECT_ROOT)")
    ap.add_argument("--check", action="store_true",
                    help="exit 1 when a copy differs from the framework's")
    ap.add_argument("--pipeline", dest="pipeline", action="store_true", default=None,
                    help="also the pipeline (workflows and actions) - the default for a "
                         "repository's root")
    ap.add_argument("--no-pipeline", dest="pipeline", action="store_false",
                    help="the runtime files only")
    ap.add_argument("--new", action="store_true",
                    help="start a project: copy the client template first (files the folder "
                         "has are kept), then the runtime files and the pipeline")
    args = ap.parse_args(argv)
    if args.new:
        if args.root.resolve() == FRAMEWORK_ROOT.resolve():
            print("--new starts a project in a folder of its own, not in the framework", file=sys.stderr)
            return 1
        args.root.mkdir(parents=True, exist_ok=True)
        written = start_project(args.root, FRAMEWORK_ROOT)
        print(f"client template: {len(written)} file(s) written")
        if args.pipeline is None:
            args.pipeline = True
    missing = missing_in_framework(args.root, FRAMEWORK_ROOT, args.pipeline)
    if missing and args.root.resolve() != FRAMEWORK_ROOT.resolve():
        print(f"the framework at {FRAMEWORK_ROOT} has no {', '.join(missing)} - "
              "take its release archive, image or tag checkout whole", file=sys.stderr)
        return 1
    if args.check:
        stale = differences(args.root, FRAMEWORK_ROOT, args.pipeline)
        for rel in stale:
            print(f"differs from framework {__version__}: {rel}")
        if stale:
            print("Run: python -m scripts.client_sync --root <project>  (an edit to a "
                  "framework file belongs in the framework, not in the copy)")
            return 1
        print(f"framework {'runtime and pipeline' if with_pipeline(args.root, args.pipeline) else 'runtime'}"
              f" files match framework {__version__}")
        return 0
    copied = sync(args.root, FRAMEWORK_ROOT, __version__, args.pipeline)
    print(f"framework {__version__}: {len(copied)} file(s) copied"
          + (": " + ", ".join(copied) if copied else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
