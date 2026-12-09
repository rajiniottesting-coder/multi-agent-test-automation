"""Repo-host abstraction — the pipeline's contract with a code-hosting platform.

WHY THIS EXISTS
---------------
Agents 2, 3 and 5 plus the sweeper need a fixed set of operations from wherever
the code lives: create a branch, commit files, open a PR, read a PR's metadata
and changed files, comment on it, and ask whether CI has settled. All of that
exists in GitHub, GitLab, Azure Repos and Bitbucket under different names.

Depending on `GitHubClient` directly meant a client on GitLab needed edits in
three agents and the sweeper. Depending on this Protocol means one new adapter.

SIGNATURES ARE THE CONTRACT
---------------------------
These were derived from the REAL call sites, not from what the API ought to
look like. `tests/unit/test_repo_host_abstraction.py` compares this Protocol
against every adapter parameter-by-parameter and fails the build on drift.

PLAIN DICTS ONLY — AND THE KEYS ARE PART OF THE CONTRACT
--------------------------------------------------------
No method returns a provider object. `find_open_pr_for_story` used to hand back
a PyGithub PR and agents read `.number` / `.head.ref` off it — which would have
forced a GitLab adapter to impersonate PyGithub's object shape. Every PR is
now {"number", "head_ref", "head_sha", "url", "title"}.

Every dict-returning method documents its exact keys below. A missing key is a
KeyError in an agent, not a graceful degradation, so an adapter must supply all
of them. `test_repo_host_abstraction.py` asserts the documented keys against a
sample adapter.

WHAT DOES NOT BELONG HERE
-------------------------
The `pull_request` EVENT that triggers Agents 3/4/5 is a workflow-level concern
(.github/workflows/*.yml), not an API call. A GitLab deployment replaces those
workflow files with `.gitlab-ci.yml`; this Protocol covers the API surface the
Python code uses, not the CI wiring.

ADDING A HOST
-------------
1. Write a class implementing `RepoHost` (structural Protocol — no inheritance).
2. `register_adapter("gitlab", GitLabHost)`.
3. Set `repo_host.type` in config.yaml.
4. Replace the credential env vars in the three workflows that talk to the
   repo host: agent2_coder, agent3-reviewer and sweeper.

Nothing in agents/ changes — but note that step 4 is the *cheap* case, and it
only applies if CI stays on GitHub Actions. Moving the code to another host
normally moves CI too, and all six workflow files use GitHub Actions-specific
constructs (actions/checkout, actions/setup-python, github.event.*). Those are
rewritten, not edited. See "WHAT DOES NOT BELONG HERE" above.

One further obligation on a new adapter, not enforced by this Protocol:
`get_workflow_runs()` returns {"status", "conclusion", "head_sha"} — the KEYS
are contractual but the VALUES are not. scripts/sweep_stalled_prs.py compares
them against GitHub Actions vocabulary (_SETTLED_CONCLUSIONS, _ACTIVE_STATUSES).
A non-GitHub adapter must map its own statuses onto those strings, or the
sweeper will treat every pipeline as unsettled and re-trigger it forever.

OPTIONAL CAPABILITY: `list_closed_prs(branch_prefix, limit=100) -> [{"number",
"head_ref", "url", "merged", "body"}]` - closed pull requests on a prefix, newest
first; a proposal a person closed without merging is not proposed again
(core/selector_heal.py, core/page_explore.py). A host without it: such a
proposal may be made again.

OPTIONAL CAPABILITY: `check_access() -> {"ok", "who", "expires"}` proves the
credentials work and, where the host says, when they expire (the pipeline
health check). Without it the repo host's credentials are checked by the first
real call that needs them.

OPTIONAL CAPABILITY: `workflow_created_at(workflow_file) -> str | None` is when
the host first knew the workflow (ISO time), or None. The health check judges
whether a schedule starts only once the workflow has existed for the whole
window; without it a workflow added an hour ago reads as "no scheduled run in
24 hours".

OPTIONAL CAPABILITY: `dispatch_workflow(workflow_file, ref, inputs) -> None`
starts a workflow run (core/handoff.py: an agent starting the next one).
Without it no agent starts another; the schedules still run them.

OPTIONAL CAPABILITY: `pr_sync_state(pr_number) -> {"base", "conflict",
"behind_by", "overlap", "conflict_files"}` is how a PR stands against its
base (core/tracker_watch.py, X5). A host without it is not checked.

OPTIONAL CAPABILITY: `run_logs(run_id) -> {"run": {...}, "jobs": [{"name",
"conclusion", "log"}]}` - a CI run and its jobs' logs, for the support bundle
(scripts/support_bundle.py, P2-19). Without it the bundle holds no run logs.

OPTIONAL CAPABILITIES (scripts/setup.py, P2-16): `actions_setting_names() ->
{"secrets": [name], "variables": [name]}` (names only), `label_names() ->
[name]` and `create_label(name, description)`. A host without them: setup says
those checks were not run.

OPTIONAL CAPABILITY: `remove_pr_label(pr_number, label) -> bool` takes a label
off a pull request (scripts/raise_pr_defects.py, D6: the one-shot
`raise-defect` label). Without it the label stays and a person removes it.
"""
from __future__ import annotations

import logging
from typing import Any, Optional, Protocol, runtime_checkable

logger = logging.getLogger(__name__)


@runtime_checkable
class RepoHost(Protocol):
    """Every repo-host operation the pipeline uses."""

    # ── branches ─────────────────────────────────────────────
    def create_branch(self, branch_name: str, from_branch: str = "main") -> None:
        """Create a branch. Idempotent: an existing branch is reused, not an error."""
        ...

    def branch_exists(self, branch_name: str) -> bool: ...

    def delete_branch(self, branch_name: str) -> bool:
        """Delete a branch. True if deleted. Used to discard a partially-written
        branch when no PR exists, so a crashed run cannot leave stale files."""
        ...

    # ── files ────────────────────────────────────────────────
    def create_or_update_file(self, path: str, content: str,
                              commit_message: str, branch: str) -> None: ...

    def get_file_content(self, path: str, branch: str = "main") -> str: ...

    def list_files_in_directory(self, path: str, branch: str = "main") -> list[str]: ...

    # ── pull requests ────────────────────────────────────────
    def open_pull_request(self, title: str, body: str, head_branch: str,
                          base_branch: str = "main") -> str:
        """Open a PR. Returns its URL."""
        ...

    def find_open_pr_for_story(self, story_id: str,
                               branch_prefix: str = "auto/") -> Optional[dict]:
        """Open PR for a story as {"number","head_ref","head_sha","url","title"}."""
        ...

    def list_open_prs(self, branch_prefix: str = "", strict: bool = False) -> list[dict]:
        """All open PRs as dicts, optionally filtered by branch prefix.

        By default a read failure yields what was read so far (callers that
        only want a best-effort view). `strict=True` raises instead - for a
        caller that would otherwise mistake "could not read" for "no open
        pull request" (core.inventory_update)."""
        ...

    def find_prs_for_story(self, story_id: str, branch_prefix: str = "auto/") -> list[dict]:
        """EVERY PR of a story - open, closed and merged - newest first, as
        [{"number", "head_ref", "url", "title", "state", "merged", "updated_at",
        "created_at"}]. `state` is "open" or "closed"; `merged` tells a merge
        from a rejection (get_pr_metadata has no such flag). `updated_at` and
        `created_at` are ISO-8601 text; an adapter that cannot supply
        `created_at` may omit it (reconcile then considers every PR, as before).
        Used by the reconcile scan (Agent 0, C7)."""
        ...

    def get_pr_metadata(self, pr_number: int) -> dict:
        """Full PR detail. MUST return exactly these keys:

            {"number", "title", "body", "head_branch", "base_branch",
             "state", "author", "url"}

        NOTE the key is `head_branch` here, but `head_ref` in
        find_open_pr_for_story / list_open_prs. They mean the same thing; the
        names differ for historical reasons and agent3_reviewer reads
        `head_branch`. An adapter must supply BOTH spellings in their
        respective methods or those callers raise KeyError.
        """
        ...

    def get_pr_changed_files(self, pr_number: int) -> list[dict]:
        """Changed files as [{"filename", "status", "additions", "deletions",
        "patch"}, ...]. `patch` is the unified diff and may be empty for
        binary or very large files."""
        ...

    def reopen_pull_request(self, pr_number: int) -> None:
        """Close then reopen, to re-fire event-driven CI. Provider-specific:
        GitLab would retry a pipeline instead."""
        ...

    def close_pull_request(self, pr_number: int) -> None:
        """Close an open PR without merging it (GitLab: close the merge
        request). The branch stays; deleting it is a separate, best-effort
        step, because a repository may forbid branch deletion. Used to retire
        a superseded proposal (core.inventory_update)."""
        ...

    # ── comments ─────────────────────────────────────────────
    def post_pr_comment(self, pr_number: int, body: str) -> None: ...

    def get_pr_comments(self, pr_number: int) -> list[str]: ...

    def get_review_comments(self, pr_number: int,
                            review_id: Optional[int] = None) -> list[dict]:
        """Inline review comments on a PR - the ones anchored to a file and a
        line - as [{"id", "path", "line", "body", "author", "association",
        "review_id"}, ...],
        oldest first: each thread's first comment and a person's reply in a
        thread (`reply_to`: the thread's first comment); every bot comment is
        left out. With `review_id`,
        only that review's comments. `line` may be None when the diff the
        comment was made on has moved. Used by Agent 2's review fix."""
        ...

    def reply_to_review_comment(self, pr_number: int, comment_id: int,
                                body: str) -> None:
        """Answer an inline review comment in its own thread."""
        ...

    def get_pr_reviews(self, pr_number: int) -> list[dict]:
        """Submitted reviews, oldest first: [{"id", "state", "body", "author",
        "association", "bot"}]. `state` upper case (CHANGES_REQUESTED,
        APPROVED, COMMENTED, DISMISSED); `association` the author's relation
        to the repository (OWNER, MEMBER, COLLABORATOR, CONTRIBUTOR, NONE...).
        Used by Agent 2's review fix to find a request no run handled."""
        ...

    def get_pr_comment_records(self, pr_number: int) -> list[dict]:
        """Conversation comments, oldest first: [{"id", "body", "author",
        "association", "bot"}] - get_pr_comments with who wrote each."""
        ...

    # ── CI status ────────────────────────────────────────────
    def get_workflow_runs(self, workflow_file: str, branch: str,
                          limit: int = 20, strict: bool = False) -> list[dict]:
        """Recent CI runs as [{"id","status","conclusion","head_sha"}, ...],
        newest first. An adapter may add "event" (what started the run:
        "schedule", "push", "pull_request", ...), "created_at" (ISO time) and
        "url"; the pipeline health check needs "event" to find scheduled runs
        and treats a run without it as not scheduled.

        Runs that cannot be read come back as []; with `strict` the adapter
        raises instead - the health check must tell "no runs" from "could not
        read them" (a refused token read as "no scheduled run started").

        "Workflow" is GitHub's word; a GitLab adapter maps this onto pipelines
        and an Azure adapter onto builds.
        """
        ...

    def get_run_artifact_file(self, run_id: int, artifact_prefix: str,
                              filename: str) -> Optional[bytes]:
        """One file from an artifact a CI run uploaded, or None.

        The artifact is the run's first whose name starts with
        `artifact_prefix`; the file is the member whose base name is exactly
        `filename`. None when the run, the artifact or the file cannot be read
        - callers treat that as "no evidence", never as an error.
        """
        ...


# ─────────────────────────────────────────────────────────────
# Factory
# ─────────────────────────────────────────────────────────────

def _github_adapter():
    from integrations.github_client import GitHubClient
    return GitHubClient()


_ADAPTERS: dict[str, Any] = {
    "github": _github_adapter,
}

_cached: dict[str, RepoHost] = {}


def get_repo_host(host_type: Optional[str] = None, *, fresh: bool = False) -> RepoHost:
    """Return the configured repo host.

    Reads `repo_host.type` from config.yaml, defaulting to "github" so existing
    deployments keep working with no config change.
    """
    if host_type is None:
        host_type = _configured_type()
    host_type = host_type.strip().lower()

    if not fresh and host_type in _cached:
        return _cached[host_type]

    if host_type not in _ADAPTERS:
        raise ValueError(
            f"Unknown repo host {host_type!r}. "
            f"Available: {', '.join(sorted(_ADAPTERS))}. "
            f"Add an adapter to integrations/repo_host.py to support a new platform."
        )

    instance = _ADAPTERS[host_type]()
    if not fresh:
        _cached[host_type] = instance
    logger.debug(f"Repo-host adapter: {host_type}")
    return instance


def _configured_type() -> str:
    """`repo_host.type` from config.yaml, or "github"."""
    try:
        from core import yaml_io
        from config.paths import CONFIG_YAML
        data = yaml_io.load_file(CONFIG_YAML) or {}
        return (data.get("repo_host") or {}).get("type", "github")
    except Exception:
        return "github"


def register_adapter(name: str, factory) -> None:
    """Register a repo-host adapter at runtime, for a client shipping their own."""
    _ADAPTERS[name.strip().lower()] = factory

def registered_types() -> list[str]:
    """Names of the repo-host adapters that can be constructed by name (E2)."""
    return sorted(_ADAPTERS)


def configured_type() -> str:
    """The repo-host type this deployment is configured for (E2)."""
    return _configured_type()
