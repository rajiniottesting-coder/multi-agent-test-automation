"""GitHub's REST API with the standard library only - the light half of the
GitHub adapter.

Some steps run before the framework's dependencies are installed (choosing a
run's project from a pull request's files), or on a person's machine with
nothing installed (copying the reports to a folder), or need only a few calls
(deleting old CI artifacts). They reach the repository host through
integrations.repo_host.light(), which returns this module for `repo_host.type:
github`; another host provides its own module with the same functions, or
leaves out those it has no equivalent for (the caller says so).

    repository(repo=None) -> name               the repository the others use
    pr_files(pr, repo=None, include_removed=True) -> [path]
                                                a pull request's changed files
    pr_labels(pr, repo=None) -> [name]          its labels, read now
    branch_archive(branch, repo=None) -> bytes  a branch as a zip archive
    list_artifacts() -> [dict]                  the CI run artifacts kept
    active_run_ids() -> {run id}                runs still queued or running
    pipeline_runs(pipeline) -> [dict]           one pipeline's latest runs (id, status, event, head_branch)
    delete_artifact(artifact_id) -> None
    identity_status(secrets, variables) -> (level, detail, fix)
                                                which identity the agents act as (setup)

Credentials: GITHUB_TOKEN (or GH_TOKEN, as a workflow gives the gh CLI); the repository: `repo` when a function takes one,
else GITHUB_REPO, else the CI run's own (core.ci_env), else this checkout's
`origin` remote.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.github.com"


def repository(repo: str | None = None) -> str:
    """owner/name of the repository: `repo` when given."""
    name = (repo or os.getenv("GITHUB_REPO") or "").strip()
    if name:
        return name
    from core import ci_env
    if ci_env.system() == "github" and ci_env.repository():
        return ci_env.repository()
    try:
        url = subprocess.run(["git", "remote", "get-url", "origin"], capture_output=True,
                             text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        url = ""
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?$", url)
    if not m:
        raise ValueError("set GITHUB_REPO (owner/name): origin is not a GitHub repository")
    return m.group(1)


def _request(path: str, method: str = "GET", params: dict | None = None,
             accept: str = "application/vnd.github+json", timeout: int = 30):
    url = API + path + (("?" + urllib.parse.urlencode(params)) if params else "")
    req = urllib.request.Request(url, method=method,
                                 headers={"Accept": accept, "User-Agent": "qa-agents-framework",
                                          "X-GitHub-Api-Version": "2022-11-28"})
    token = (os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN") or "").strip()
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    return urllib.request.urlopen(req, timeout=timeout)


def _json(path: str, params: dict | None = None):
    with _request(path, params=params) as resp:
        return json.load(resp)


def pr_files(pr, repo: str | None = None, include_removed: bool = True) -> list[str]:
    """The paths a pull request changes (without the ones it deletes when
    `include_removed` is False)."""
    repo, files, page = repository(repo), [], 1
    while True:
        batch = _json(f"/repos/{repo}/pulls/{int(pr)}/files", {"per_page": 100, "page": page})
        files += [f["filename"] for f in batch
                  if include_removed or f.get("status") != "removed"]
        if len(batch) < 100:
            return files
        page += 1


def pr_labels(pr, repo: str | None = None) -> list[str]:
    """The labels on a pull request, read now (not from the event)."""
    repo = repository(repo)
    return [label["name"] for label in _json(f"/repos/{repo}/issues/{int(pr)}/labels",
                                             {"per_page": 100})]


def branch_archive(branch: str, repo: str | None = None) -> bytes:
    """The branch as a zip archive (one top-level folder)."""
    repo = repository(repo)
    with _request(f"/repos/{repo}/zipball/{urllib.parse.quote(branch, safe='/')}",
                  timeout=120) as resp:
        return resp.read()


def list_artifacts() -> list[dict]:
    """Every artifact kept: {"id", "name", "created_at", "expired", "workflow_run": {"id"}}."""
    repo, out, page = repository(), [], 1
    while True:
        batch = _json(f"/repos/{repo}/actions/artifacts",
                      {"per_page": 100, "page": page}).get("artifacts", [])
        out += batch
        if len(batch) < 100:
            return out
        page += 1


def active_run_ids() -> set[int]:
    """Runs still queued or in progress: their artifacts may not be read yet."""
    repo, ids = repository(), set()
    for status in ("queued", "in_progress"):
        runs = _json(f"/repos/{repo}/actions/runs",
                     {"status": status, "per_page": 100}).get("workflow_runs", [])
        ids |= {r["id"] for r in runs}
    return ids


def pipeline_runs(pipeline: str) -> list[dict]:
    """The latest runs of one pipeline (a workflow file): id, status, event
    and branch each - Agent 4's turn-taking (scripts/e2e_turn.py). The event
    is the framework's word (core.ci_env.neutral_event: manual, not
    workflow_dispatch)."""
    from core.ci_env import neutral_event
    repo = repository()
    runs = _json(f"/repos/{repo}/actions/workflows/{pipeline}/runs",
                 {"per_page": 100}).get("workflow_runs", [])
    return [{"id": r.get("id"), "status": r.get("status"),
             "event": neutral_event(r.get("event"), "github"),
             "head_branch": r.get("head_branch")} for r in runs]


def delete_artifact(artifact_id) -> None:
    repo = repository()
    with _request(f"/repos/{repo}/actions/artifacts/{int(artifact_id)}", method="DELETE"):
        pass


# ── the results store's git branch, and a run's whole artifact (Reports) ──

def git_http_auth(token: str) -> tuple:
    """(git config key, value) that lets git fetch and push this host's
    repositories over HTTPS with `token` (scripts/reports_store.py)."""
    import base64
    auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return "http.https://github.com/.extraheader", f"AUTHORIZATION: basic {auth}"


def git_identity() -> tuple:
    """(name, email) the pipeline's own commits are made as."""
    return "github-actions[bot]", "41898282+github-actions[bot]@users.noreply.github.com"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401, ARG002
        return None


def run_artifact_zip(run_id, name: str) -> bytes | None:
    """The zip of the newest unexpired artifact `name` of run `run_id`, or
    None. The download redirects to storage, which is fetched without the
    token (the signed link is its own credential)."""
    repo = repository()
    found = [a for a in _json(f"/repos/{repo}/actions/runs/{int(run_id)}/artifacts",
                              {"name": name, "per_page": 10}).get("artifacts", [])
             if not a.get("expired")]
    if not found:
        return None
    newest = max(found, key=lambda a: str(a.get("created_at") or ""))
    req = urllib.request.Request(newest["archive_download_url"],
                                 headers={"Accept": "application/vnd.github+json",
                                          "User-Agent": "qa-agents-framework"})
    token = (os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN") or "").strip()
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=60) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
            with urllib.request.urlopen(e.headers["Location"], timeout=120) as resp:
                return resp.read()
        raise


def identity_status(secrets, variables) -> tuple[str, str, str]:
    """(level, detail, fix) - "ok", "warn" or "fail" - for the identity the
    agents act as, from the NAMES of the repository's secrets and variables
    (scripts/setup.py): the agents' GitHub App, else a personal token. No
    value is read."""
    secrets, variables = set(secrets or ()), set(variables or ())
    if "GH_APP_CLIENT_ID" in variables and "GH_APP_PRIVATE_KEY" in secrets:
        return "ok", "the agents' GitHub App (GH_APP_CLIENT_ID, GH_APP_PRIVATE_KEY)", ""
    if "GH_PAT" in secrets:
        return ("warn", "a personal token (GH_PAT): the agents act as a person, and the "
                        "token expires",
                "Set up the agents' GitHub App (GUIDE.md 'Agent identity') and add "
                "GH_APP_CLIENT_ID (variable) and GH_APP_PRIVATE_KEY (secret).")
    return ("fail", "neither the GitHub App nor GH_PAT is set: no agent can push a branch, "
                    "open a pull request or start another workflow",
            "Set up the agents' GitHub App (GUIDE.md 'Agent identity').")


# The settings identity_status() reads: the setup check leaves them to it.
IDENTITY_SETTINGS = ("GH_APP_CLIENT_ID", "GH_APP_PRIVATE_KEY", "GH_PAT")


# ─────────────────────────────────────────────────────────────
# A project's copy of the pipeline: its secrets by name
# ─────────────────────────────────────────────────────────────

# The settings actions (.github/actions/) and the group of names each needs.
_SETTINGS_ACTIONS = dict(zip(("tracker-settings", "model-settings", "app-secrets"),
                             ("tracker", "model_provider", "application")))
_USES = re.compile(r"^\s*(?:- )?uses:\s*\./(?:[\w.-]+/)*?\.github/actions/([\w-]+)\s*(?:#.*)?$")
_ALL_SECRETS = re.compile(r"^(\s*)secrets:\s*\$\{\{\s*toJSON\(secrets\)\s*\}\}\s*$")
_NEW_STEP = re.compile(r"^\s*- ")
# GitHub refuses a workflow with an expression over 21,000 characters; a value
# written with several counts as one.
_LONGEST_INPUT = 18_000


def name_the_secrets(text: str, names: dict) -> str:
    """A workflow with the settings actions handed the secrets in `names`
    ({"tracker": [...], "model_provider": [...], "application": [...]}), one by
    one, in place of every secret of the repository (`toJSON(secrets)`).

    The framework's own workflows cannot name them - another project's adapter
    declares others - but a project's copy is written for that project
    (scripts/client_sync.py). Each action then gets what its adapter reads and
    nothing else, and GitHub does not hold the workflow as possibly malicious:
    it held every schedule of four client workflows, the owner's included,
    from 15 Dec 2026 until each was approved by hand. A group whose names are
    not known (None, or absent) keeps the whole object, and so does one with
    more names than GitHub takes in one input. A secret that is not set reads
    as null, as absent to the script that gets it."""
    out, action = [], ""
    for line in text.splitlines(keepends=True):
        bare = line.rstrip("\r\n")
        if _NEW_STEP.match(bare):
            action = ""
        used = _USES.match(bare)
        if used:
            action = used.group(1)
        whole = _ALL_SECRETS.match(bare)
        wanted = names.get(_SETTINGS_ACTIONS.get(action, "")) if whole else None
        if wanted is None:
            out.append(line)
            continue
        bad = [n for n in wanted if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", n)]
        if bad:
            raise ValueError(f"not a secret's name: {', '.join(bad)}")
        pad, end = whole.group(1), line[len(bare):]
        if not wanted:
            out.append(f'{pad}secrets: "{{}}"{end}')
            continue
        pairs = [f'"{n}": ${{{{ toJSON(secrets.{n}) }}}}' for n in wanted]
        named = (f"{pad}secrets: >-{end}{pad}  {{" + f",{end}{pad}  ".join(pairs)
                 + f"{end}{pad}  }}{end}")
        out.append(named if len(named) <= _LONGEST_INPUT else line)
    return "".join(out)
