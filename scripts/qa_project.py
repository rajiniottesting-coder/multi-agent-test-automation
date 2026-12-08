"""Which application project a workflow run is for (P0-4).

This repository holds its own project at the root and other applications'
projects in folders (`examples/<app>/`), each with its own
config/config.yaml. A workflow run is for one of them:

- started by hand or by the hand-off: the `project` input names the folder
  (blank: the root project);
- on a pull request: the folder every changed file sits in, when they all sit
  in one project folder; any other pull request is the root project's (a
  framework change, or this repository's own tests).

The answer goes to $GITHUB_ENV for the job's later steps: QA_DIR (the folder
the agents and the tests run in, "." for the root), and for a folder also
QA_PROJECT_ROOT, QA_PROJECT_PATH and PYTHONPATH (config/paths.py), and
`reports/` at the root becomes a link to the project's, so every step that
reads reports/ reads the project's. For the root nothing else is set and
nothing changes. Standard library only: it runs before the dependencies are
installed.

    python3 scripts/qa_project.py --project examples/todomvc
    python3 scripts/qa_project.py --pr 123            # GITHUB_TOKEN, GITHUB_REPOSITORY
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_SAFE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*$")


def project_folders(root: Path = ROOT) -> list[str]:
    """Every folder below the root holding a config/config.yaml: the projects
    other than the root's (templates/ is a template, not a project)."""
    found = []
    for cfg in root.glob("*/**/config/config.yaml"):
        folder = cfg.parent.parent.relative_to(root).as_posix()
        if not folder.startswith(("templates/", ".")) and "/." not in folder:
            found.append(folder)
    return sorted(found)


def check_folder(folder: str, root: Path = ROOT) -> str:
    """A `project` input, normalised; ValueError when it is not a project."""
    folder = (folder or "").strip().strip("/")
    if not folder or folder == ".":
        return ""
    if not _SAFE.match(folder) or ".." in folder.split("/"):
        raise ValueError(f"project {folder!r}: not a folder name")
    if not (root / folder / "config" / "config.yaml").is_file():
        raise ValueError(f"project {folder!r}: no {folder}/config/config.yaml "
                         f"(projects: {', '.join(project_folders(root)) or 'none'})")
    return folder


def folder_of(files: list[str], folders: list[str]) -> str:
    """The one project folder every file sits in; "" (the root) otherwise."""
    owners = set()
    for path in files:
        owner = next((f for f in sorted(folders, key=len, reverse=True)
                      if path.startswith(f + "/")), "")
        owners.add(owner)
    return owners.pop() if len(owners) == 1 else ""


def pr_files(pr: str, repo: str, token: str) -> list[str]:
    files, page = [], 1
    while True:
        req = urllib.request.Request(
            f"https://api.github.com/repos/{repo}/pulls/{pr}/files?per_page=100&page={page}",
            headers={"Authorization": f"Bearer {token}",
                     "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            batch = json.load(resp)
        files += [f["filename"] for f in batch]
        if len(batch) < 100:
            return files
        page += 1


def environment(folder: str, workspace: Path) -> dict:
    """The variables a run for `folder` sets ("" -> the root: QA_DIR only)."""
    if not folder:
        return {"QA_DIR": "."}
    return {"QA_DIR": folder, "QA_PROJECT_PATH": folder,
            "QA_PROJECT_ROOT": str(workspace / folder), "PYTHONPATH": str(workspace)}


def link_reports(folder: str, workspace: Path) -> None:
    """reports/ at the root -> the project's reports/, for the steps that run
    at the root and read reports/."""
    if not folder:
        return
    target = workspace / folder / "reports"
    target.mkdir(parents=True, exist_ok=True)
    link = workspace / "reports"
    if link.is_symlink() or link.is_file():
        link.unlink()
    elif link.is_dir():
        if any(link.iterdir()):
            raise RuntimeError("reports/ at the root already holds files")
        link.rmdir()
    link.symlink_to(target, target_is_directory=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--project", default="", help="the project folder (blank: the root)")
    ap.add_argument("--pr", default="", help="a pull request: its changed files decide")
    args = ap.parse_args(argv)
    workspace = Path(os.environ.get("GITHUB_WORKSPACE") or ROOT)
    try:
        if args.project.strip():
            folder = check_folder(args.project, workspace)
            why = "named by the run's project input"
        elif args.pr.strip():
            files = pr_files(args.pr, os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
            folder = folder_of(files, project_folders(workspace))
            why = (f"all {len(files)} changed file(s) of #{args.pr} are in it" if folder
                   else f"#{args.pr}'s changes are not all in one project folder")
        else:
            folder, why = "", "no project named"
    except ValueError as e:
        print(f"::error::{e}")
        return 1
    env = environment(folder, workspace)
    link_reports(folder, workspace)
    for out_var, lines in (("GITHUB_ENV", [f"{k}={v}" for k, v in env.items()]),
                           ("GITHUB_OUTPUT", [f"dir={env['QA_DIR']}", f"path={folder}"])):
        target = os.environ.get(out_var)
        if target:
            with open(target, "a", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
    print(f"::notice::project: {folder or 'the root project'} ({why})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
