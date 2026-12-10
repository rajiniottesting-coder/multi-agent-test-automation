"""A pull request's changed files, or its labels - from the repository host.

    python -m scripts.pr_files --pr 12                     every changed path
    python -m scripts.pr_files --pr 12 --without-removed   not the deleted ones
    python -m scripts.pr_files --pr 12 --project           as the project sees them
    python -m scripts.pr_files --pr 12 --labels            its labels, comma separated

One path per line on stdout. `--project`: paths relative to the run's project
folder (QA_PROJECT_PATH, scripts/qa_project.py), files outside it dropped; the
root project keeps every path.

Through the host's dependency-free module (integrations.repo_host.light();
GitHub: integrations/github_rest.py), so it runs before the dependencies are
installed and on any CI: a pipeline calls this command instead of the host's
API (9 Dec 2026, tool neutrality). Exit 1 when the host could not be read -
the caller decides what that means (Agent 4 runs every test).
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if __name__ == "__main__":                    # one module, however it is imported
    sys.modules.setdefault("scripts.pr_files", sys.modules[__name__])


def project_relative(paths: list[str], project: str) -> list[str]:
    """`paths` relative to the project folder `project` ("" - the root: all)."""
    project = project.strip().strip("/")
    if not project:
        return list(paths)
    prefix = project + "/"
    return [p[len(prefix):] for p in paths if p.startswith(prefix)]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pr", required=True, help="the pull request's number")
    ap.add_argument("--without-removed", action="store_true", help="leave out deleted files")
    ap.add_argument("--project", action="store_true",
                    help="relative to QA_PROJECT_PATH; files outside it dropped")
    ap.add_argument("--labels", action="store_true", help="print its labels instead")
    args = ap.parse_args(argv)
    from integrations.repo_host import configured_type, light
    host = light()
    wanted = "pr_labels" if args.labels else "pr_files"
    if host is None or not hasattr(host, wanted):
        print(f"the repository host {configured_type()!r} offers no {wanted} here",
              file=sys.stderr)
        return 1
    try:
        if args.labels:
            print(",".join(host.pr_labels(args.pr)))
            return 0
        files = host.pr_files(args.pr, include_removed=not args.without_removed)
    except Exception as e:                                         # noqa: BLE001
        print(f"could not read pull request {args.pr}: {type(e).__name__}: {e}",
              file=sys.stderr)
        return 1
    if args.project:
        files = project_relative(files, os.environ.get("QA_PROJECT_PATH", ""))
    for path in files:
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
