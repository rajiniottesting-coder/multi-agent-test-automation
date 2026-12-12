"""The Reports pipeline's results store and pages: its git branch, the latest
run's Allure report, the pages kept on the branch (RP1, RP2).

    python -m scripts.reports_store open --store store      # the branch, checked out
    python -m scripts.reports_store take-allure --store store --site site
    python -m scripts.reports_store keep-pages --store store --site site
    python -m scripts.reports_store save --store store      # one snapshot commit, pushed

The store is a branch of the project's own repository (`reporting.
store_branch`), checked out as a git worktree and saved as a single orphan
commit - history is the files, not the commits. The repository host says how
git signs in (`git_http_auth`) and who the commits are by (`git_identity`),
and fetches a run's artifact (`run_artifact_zip`) - its dependency-free module
(integrations.repo_host.light()). Its token is the variable the host's adapter
reads (integrations.repo_host.credentials()).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import io
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import ci_env                                          # noqa: E402

NOT_KEPT = ("<!doctype html><meta charset=utf-8><title>Allure report</title><p>The Allure "
            "report of the latest recorded run is no longer available: a run's report is kept "
            "for 3 days. It returns with the next run. <a href='../index.html'>Back to the "
            "dashboard</a></p>")


def _git(*args: str, cwd=None, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, check=check, text=True, capture_output=False)


def _branch() -> str:
    from core.ops_settings import section
    return section("reporting")["store_branch"]


def _host():
    from integrations import repo_host
    module = repo_host.light()
    if module is None:
        raise SystemExit("the repository host has no dependency-free module: no results store")
    return repo_host, module


def open_store(store: Path) -> int:
    repo_host, host = _host()
    for need in ("git_http_auth", "git_identity"):
        if not hasattr(host, need):
            raise SystemExit(f"the repository host cannot {need}: no results store")
    branch = _branch()
    ci_env.set_outputs({"branch": branch})
    token = os.environ.get(repo_host.credentials()[0] or "", "")
    key, value = host.git_http_auth(token)
    ci_env.mask(value.split()[-1])
    _git("config", "--local", key, value)
    name, email = host.git_identity()
    _git("config", "--global", "user.name", name)
    _git("config", "--global", "user.email", email)
    if subprocess.run(["git", "ls-remote", "--exit-code", "--heads", "origin", branch],
                      stdout=subprocess.DEVNULL).returncode == 0:
        _git("fetch", "--depth", "1", "origin", f"{branch}:refs/remotes/origin/{branch}")
        _git("worktree", "add", "-B", branch, str(store), f"origin/{branch}")
    else:
        print(f"No {branch} branch yet: starting an empty store.")
        _git("worktree", "add", "--orphan", "-b", branch, str(store))
    return 0


def take_allure(store: Path, site: Path) -> int:
    """The latest recorded run's one-file Allure report on the site, and its
    history kept on the store; a note page when its artifact is gone."""
    from core.ops_settings import section
    from core.results_store import read_runs
    (site / "allure").mkdir(parents=True, exist_ok=True)
    runs = read_runs(store)
    run = str(runs[-1]["run_id"]) if runs else ""
    data = None
    if run:
        _repo_host, host = _host()
        prefix = section("pipelines")["agent4_report"]["artifact_prefix"]
        try:
            data = host.run_artifact_zip(run, f"{prefix}{run}") \
                if hasattr(host, "run_artifact_zip") else None
        except Exception as e:                                     # noqa: BLE001
            from core.redaction import error_text
            print(f"The artifact of run {run} could not be read: {error_text(e)}")
    if data:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                zipfile.ZipFile(io.BytesIO(data)).extractall(tmp)
            except (zipfile.BadZipFile, OSError) as e:
                # A cut or corrupt artifact is one more way it is not
                # available: the note page, and the store is still saved.
                print(f"The artifact of run {run} is not a readable zip: {e}")
            single = Path(tmp) / "allure-single" / "index.html"
            if single.is_file():
                shutil.copyfile(single, site / "allure" / "index.html")
                print(f"Allure report of run {run} taken.")
                history = Path(tmp) / "allure-report" / "history"
                if history.is_dir():
                    shutil.rmtree(store / "allure-history", ignore_errors=True)
                    shutil.copytree(history, store / "allure-history")
                return 0
    ci_env.annotate("notice", "The latest run's Allure report is not available "
                              "(its artifact lasts 3 days).")
    (site / "allure" / "index.html").write_text(NOT_KEPT, encoding="utf-8")
    return 0


def keep_pages(store: Path, site: Path) -> int:
    """A copy of the pages on the store (latest/): readable where no site is
    published."""
    latest = store / "latest"
    shutil.rmtree(latest, ignore_errors=True)
    latest.mkdir(parents=True)
    for f in sorted([*site.glob("*.html"), site / "summary.pdf", site / "data.json"]):
        if f.is_file():
            shutil.copyfile(f, latest / f.name)
    print("\n".join(sorted(p.name for p in latest.iterdir())))
    return 0


def save(store: Path) -> int:
    branch = _branch()
    _git("add", "-A", cwd=store)
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=store).returncode == 0:
        print("Store unchanged.")
        return 0
    _git("checkout", "-q", "--orphan", "store-snapshot", cwd=store)
    stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    _git("commit", "-q", "-m", f"Test results and reports ({stamp})", cwd=store)
    _git("push", "-q", "--force", "origin", f"HEAD:refs/heads/{branch}", cwd=store)
    files = subprocess.run(["git", "ls-files"], cwd=store, capture_output=True, text=True).stdout
    size = sum(p.stat().st_size for p in store.rglob("*") if p.is_file() and ".git" not in p.parts)
    print(f"Store saved: {len(files.splitlines())} file(s), {size // 1024} KB.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m scripts.reports_store",
                                 description=__doc__.split("\n")[0])
    ap.add_argument("action", choices=("open", "take-allure", "keep-pages", "save"))
    ap.add_argument("--store", type=Path, default=Path("store"))
    ap.add_argument("--site", type=Path, default=Path("site"))
    args = ap.parse_args(argv)
    if args.action == "open":
        return open_store(args.store)
    if args.action == "take-allure":
        return take_allure(args.store, args.site)
    if args.action == "keep-pages":
        return keep_pages(args.store, args.site)
    return save(args.store)


if __name__ == "__main__":
    sys.exit(main())
