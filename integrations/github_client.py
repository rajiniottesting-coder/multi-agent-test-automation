"""
GitHub client wrapper — handles all GitHub API interactions.
Same Adapter pattern as the tracker: agents never call PyGithub directly.

Day 4: branches, files, pull requests
Day 5: PR reading (changed files, diffs) and comment posting for Agent 3
"""
import os
import logging
import base64
from typing import Optional
from github import Github, Repository, GithubException
from dotenv import load_dotenv
from config.paths import ENV_FILE       # the project's .env (QA_PROJECT_ROOT)

load_dotenv(ENV_FILE)
logger = logging.getLogger(__name__)


class GitHubClient:
    """Thin wrapper around PyGithub, scoped to our project repo."""

    # The project's folder in the repository; "" (the top) unless __init__
    # reads another from config.paths - so an instance made without __init__
    # (a test double) maps nothing.
    path_prefix: str = ""

    def __init__(self):
        self.token = os.getenv("GITHUB_TOKEN")
        self.repo_full_name = os.getenv("GITHUB_REPO")
        if not self.token or not self.repo_full_name:
            raise RuntimeError("GITHUB_TOKEN and GITHUB_REPO must be set in .env")
        self._client: Optional[Github] = None
        self._repo: Optional[Repository.Repository] = None
        # The project's folder in the repository ("" at the top, P0-1): every
        # path the agents pass or receive is project-relative; this adapter
        # alone maps it to and from the repository.
        from config.paths import PROJECT_PATH_IN_REPO
        self.path_prefix = PROJECT_PATH_IN_REPO

    def _to_repo(self, path: str) -> str:
        """A project-relative path as a repository path (`.github/` is the
        repository's own, never the project's)."""
        path = path.lstrip("/")
        if not self.path_prefix or path.startswith(".github/"):
            return path
        return f"{self.path_prefix}/{path}"

    def _from_repo(self, path: str) -> Optional[str]:
        """A repository path as a project-relative one; None when it lies
        outside the project's folder."""
        if not self.path_prefix:
            return path
        head = self.path_prefix + "/"
        return path[len(head):] if path.startswith(head) else None

    @property
    def client(self) -> Github:
        if self._client is None:
            self._client = Github(self.token)
        return self._client

    @property
    def repo(self) -> Repository.Repository:
        if self._repo is None:
            self._repo = self.client.get_repo(self.repo_full_name)
        return self._repo

    # ─────────────────────────────────────────────────────────
    # Branch operations
    # ─────────────────────────────────────────────────────────

    def create_branch(self, branch_name: str, from_branch: str = "main") -> None:
        """Create a new branch from another (default: main). Idempotent — skips if exists."""
        try:
            existing = self.repo.get_branch(branch_name)
            logger.info(f"Branch '{branch_name}' already exists at {existing.commit.sha[:7]}")
            return
        except GithubException as e:
            if e.status != 404:
                raise

        source = self.repo.get_branch(from_branch)
        ref = f"refs/heads/{branch_name}"
        self.repo.create_git_ref(ref=ref, sha=source.commit.sha)
        logger.info(f"Created branch '{branch_name}' from {from_branch} ({source.commit.sha[:7]})")

    def find_open_pr_for_story(self, story_id: str,
                               branch_prefix: str = "auto/") -> Optional[dict]:
        """Return an OPEN PR belonging to `story_id` as a PLAIN DICT, or None.

        Returns {"number", "head_ref", "head_sha", "url", "title"}.

        Deliberately NOT a provider object: agents used to read `.number` and
        `.head.ref` off a PyGithub PR, which forced any future GitLab / Azure
        Repos adapter to impersonate PyGithub's object shape. Plain dicts keep
        the boundary honest - every provider returns the same five keys.

        Guards the crash window between open_pull_request() and add_label():
        if the runner dies in there, the story keeps its pre-work labels and
        the next tick would redo the whole story.

        Matches `<prefix><STORY>-...` so it also finds -updateN / -revN
        branches, which belong to the same story.
        """
        want = f"{branch_prefix}{story_id}-"
        try:
            for pr in self.repo.get_pulls(state="open"):
                if pr.head.ref.startswith(want):
                    return {
                        "number": pr.number,
                        "head_ref": pr.head.ref,
                        "head_sha": pr.head.sha,
                        "url": pr.html_url,
                        "title": pr.title,
                    }
        except Exception as e:                      # never block on a lookup
            logger.warning(f"Could not check for an existing PR: {e}")
        return None

    def list_open_prs(self, branch_prefix: str = "", strict: bool = False) -> list[dict]:
        """All open PRs as plain dicts, optionally filtered by branch prefix.

        Same five keys as find_open_pr_for_story. Used by the sweeper, which
        previously iterated raw PyGithub objects. A read failure is logged and
        what was read so far returned - unless `strict`, which re-raises (the
        inventory update must not mistake an unreadable list for an empty one).
        """
        out: list[dict] = []
        try:
            for pr in self.repo.get_pulls(state="open"):
                if branch_prefix and not pr.head.ref.startswith(branch_prefix):
                    continue
                out.append({"number": pr.number, "head_ref": pr.head.ref,
                            "head_sha": pr.head.sha, "url": pr.html_url,
                            "title": pr.title})
        except Exception as e:
            if strict:
                raise
            logger.warning(f"Could not list open PRs: {e}")
        return out

    def find_prs_for_story(self, story_id: str, branch_prefix: str = "auto/") -> list[dict]:
        """Every PR of the story, open, closed and merged, newest first.

        Scans the 200 most recently updated PRs: the reconcile scan runs
        daily, so a change story's PR is always among the recent ones.
        """
        want = f"{branch_prefix}{story_id}-"
        out: list[dict] = []
        try:
            pulls = self.repo.get_pulls(state="all", sort="updated", direction="desc")
            for n, pr in enumerate(pulls):
                if n >= 200:
                    break
                if not pr.head.ref.startswith(want):
                    continue
                out.append({"number": pr.number, "head_ref": pr.head.ref,
                            "url": pr.html_url, "title": pr.title, "state": pr.state,
                            "merged": bool(pr.merged),
                            "updated_at": pr.updated_at.isoformat() if pr.updated_at else "",
                            "created_at": pr.created_at.isoformat() if pr.created_at else ""})
        except Exception as e:                      # never block on a lookup
            logger.warning(f"Could not list PRs for {story_id}: {e}")
        return out

    def list_closed_prs(self, branch_prefix: str, limit: int = 100) -> list[dict]:
        """Closed PRs on `branch_prefix` among the `limit` most recently updated,
        newest first: [{"number", "head_ref", "url", "merged", "body"}]. A
        read failure yields what was read so far."""
        out: list[dict] = []
        try:
            pulls = self.repo.get_pulls(state="closed", sort="updated", direction="desc")
            for n, pr in enumerate(pulls):
                if n >= limit:
                    break
                if not pr.head.ref.startswith(branch_prefix):
                    continue
                out.append({"number": pr.number, "head_ref": pr.head.ref, "url": pr.html_url,
                            "merged": bool(pr.merged), "body": pr.body or ""})
        except Exception as e:                      # never block on a lookup
            logger.warning(f"Could not list closed PRs on {branch_prefix}: {e}")
        return out

    def reopen_pull_request(self, pr_number: int) -> None:
        """Close then reopen a PR to re-fire pull_request events.

        The provider-specific way to re-trigger event-driven CI. GitLab would
        implement this differently (or as a no-op plus a pipeline retry), which
        is exactly why it belongs behind the adapter.
        """
        pr = self.repo.get_pull(pr_number)
        pr.edit(state="closed")
        pr.edit(state="open")

    def close_pull_request(self, pr_number: int) -> None:
        """Close a PR without merging. Raises on failure: a caller that
        believes a proposal was retired must not be told so falsely."""
        self.repo.get_pull(pr_number).edit(state="closed")

    def get_workflow_runs(self, workflow_file: str, branch: str,
                          limit: int = 20, strict: bool = False) -> list[dict]:
        """Recent CI runs for a workflow on a branch, as plain dicts.

        Returns [{"id", "status", "conclusion", "head_sha", "event",
        "created_at", "url"}, ...], newest first. "Workflow" is GitHub's word;
        a GitLab adapter would map this onto pipelines. "event" is the
        framework's word for what started the run (core.ci_env.neutral_event:
        manual, not workflow_dispatch), so no caller names a CI system's.
        """
        from itertools import islice
        from core.ci_env import neutral_event
        try:
            wf = self.repo.get_workflow(workflow_file)
            # islice, not [:limit]: slicing a paginated list with no items
            # raises IndexError, which read a workflow that has not run yet
            # as "could not read its runs".
            return [{"id": r.id, "status": r.status, "conclusion": r.conclusion,
                     "head_sha": r.head_sha,
                     "event": neutral_event(getattr(r, "event", None), "github") or None,
                     "created_at": (r.created_at.isoformat()
                                    if getattr(r, "created_at", None) else None),
                     "url": getattr(r, "html_url", None)}
                    for r in islice(wf.get_runs(branch=branch), limit)]
        except Exception as e:
            if strict:
                raise
            logger.warning(f"Could not read runs for {workflow_file}: {e}")
            return []

    def workflow_created_at(self, workflow_file: str) -> Optional[str]:
        """When GitHub first knew the workflow (ISO time), or None."""
        try:
            created = getattr(self.repo.get_workflow(workflow_file), "created_at", None)
            return created.isoformat() if created else None
        except Exception as e:                                     # noqa: BLE001
            logger.warning(f"Could not read workflow {workflow_file}: {e}")
            return None

    def dispatch_workflow(self, workflow_file: str, ref: str = "main",
                          inputs: Optional[dict] = None) -> None:
        """Start a run of a workflow (workflow_dispatch) on `ref`. Raises when
        GitHub refuses - the caller decides whether that matters. The token
        needs `actions: write`; a run started with the built-in GITHUB_TOKEN
        still runs (workflow_dispatch is exempt from its no-recursion rule)."""
        ok = self.repo.get_workflow(workflow_file).create_dispatch(
            ref, {k: str(v) for k, v in (inputs or {}).items()}, throw=True)
        if ok is False:
            raise RuntimeError(f"GitHub refused to start {workflow_file} on {ref}")

    def run_logs(self, run_id: int, max_jobs: int = 30) -> dict:
        """Optional capability (scripts/support_bundle.py, P2-19): a workflow
        run and each job's plain-text log - {"run": {...}, "jobs": [{"name",
        "conclusion", "log"}]}. GitHub has already masked the secrets it
        knows; the bundle redacts again. Raises when the run cannot be read."""
        import requests
        api = f"https://api.github.com/repos/{self.repo_full_name}/actions"
        headers = {"Authorization": f"Bearer {self.token}",
                   "Accept": "application/vnd.github+json"}

        def get(url, **kw):
            resp = requests.get(url, headers=headers, timeout=60, **kw)
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code} reading {url.rsplit('/actions/', 1)[-1]}")
            return resp
        run = get(f"{api}/runs/{int(run_id)}").json()
        jobs = get(f"{api}/runs/{int(run_id)}/jobs", params={"per_page": max_jobs}).json()
        out = []
        for job in (jobs.get("jobs") or [])[:max_jobs]:
            try:
                log = get(f"{api}/jobs/{job['id']}/logs").text
            except Exception as exc:                                 # noqa: BLE001
                log = f"(log not readable: {exc})"
            out.append({"name": job.get("name"), "conclusion": job.get("conclusion"), "log": log})
        return {"run": {k: run.get(k) for k in ("id", "name", "event", "status", "conclusion",
                                                 "head_branch", "head_sha", "html_url",
                                                 "created_at", "run_attempt")},
                "jobs": out}

    def check_access(self) -> dict:
        """Optional capability (the credential check): prove the token can
        read the repository, and say when it expires where GitHub tells us
        (fine-grained and expiring classic tokens carry the date in a response
        header). Raises when the token is refused."""
        import requests
        resp = requests.get(f"https://api.github.com/repos/{self.repo_full_name}", timeout=30,
                            headers={"Authorization": f"Bearer {self.token}",
                                     "Accept": "application/vnd.github+json"})
        if resp.status_code >= 400:
            try:
                message = resp.json().get("message", "")
            except ValueError:
                message = resp.text[:200]
            raise RuntimeError(f"HTTP {resp.status_code}: {message}")
        return {"ok": True, "who": self.repo_full_name,
                "expires": resp.headers.get("github-authentication-token-expiration")}

    def get_run_artifact_file(self, run_id: int, artifact_prefix: str,
                              filename: str) -> Optional[bytes]:
        """One file from an artifact a workflow run uploaded, or None.

        GitHub serves an artifact as a zip behind a redirect to blob storage.
        `requests` drops the Authorization header when the redirect leaves
        api.github.com, which the storage host requires. Any failure -
        expired artifact, missing permission (`actions: read`), no such file -
        is logged and returns None: the caller has no evidence, not an error.
        """
        import io
        import zipfile

        import requests
        try:
            run = self.repo.get_workflow_run(run_id)
            # The NEWEST: a re-run attempt uploads its report under the same
            # name, and the first listed is the first attempt's - 10 Dec 2026,
            # defects were raised from a re-run's first attempt (an outage),
            # not from the attempt that failed.
            matching = [a for a in run.get_artifacts()
                        if a.name.startswith(artifact_prefix) and not a.expired]
            artifact = max(matching, default=None,
                           key=lambda a: (str(getattr(a, "created_at", "") or ""),
                                          getattr(a, "id", 0) or 0))
            if artifact is None:
                logger.info(f"Run {run_id} has no artifact starting with {artifact_prefix!r}")
                return None
            resp = requests.get(artifact.archive_download_url, timeout=60,
                                headers={"Authorization": f"Bearer {self.token}",
                                         "Accept": "application/vnd.github+json"})
            resp.raise_for_status()
            with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
                member = next((n for n in zf.namelist()
                               if n.rsplit("/", 1)[-1] == filename), None)
                if member is None:
                    logger.info(f"Artifact {artifact.name} has no {filename}")
                    return None
                return zf.read(member)
        except Exception as e:                                   # noqa: BLE001
            # error_text: a failed download names the storage host's signed
            # URL, and its signature would let anyone read the artifact.
            from core.redaction import error_text
            logger.warning(f"Could not read {filename} from run {run_id}: {error_text(e)}")
            return None

    def get_latest_artifact_file(self, artifact_name: str, filename: str) -> Optional[bytes]:
        """Optional capability: one file of the newest unexpired artifact named
        `artifact_name` that any run of this repository uploaded (the nightly
        drift report Agent 0's scan reads), or None. Never raises."""
        import io
        import zipfile

        import requests
        headers = {"Authorization": f"Bearer {self.token}",
                   "Accept": "application/vnd.github+json"}
        try:
            listed = requests.get(f"https://api.github.com/repos/{self.repo.full_name}/actions/artifacts",
                                  params={"name": artifact_name, "per_page": 10},
                                  headers=headers, timeout=30)
            listed.raise_for_status()
            alive = [a for a in listed.json().get("artifacts") or [] if not a.get("expired")]
            if not alive:
                logger.info(f"No unexpired artifact named {artifact_name!r}")
                return None
            newest = max(alive, key=lambda a: str(a.get("created_at") or ""))
            resp = requests.get(newest["archive_download_url"], headers=headers, timeout=60)
            resp.raise_for_status()
            with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
                member = next((n for n in zf.namelist() if n.rsplit("/", 1)[-1] == filename), None)
                return zf.read(member) if member else None
        except Exception as e:                                   # noqa: BLE001
            from core.redaction import error_text
            logger.warning(f"Could not read {filename} of artifact {artifact_name!r}: "
                           f"{error_text(e)}")
            return None

    def get_pr_comments(self, pr_number: int) -> list[str]:
        """Comment bodies on a PR."""
        try:
            return [c.body for c in self.repo.get_pull(pr_number).get_issue_comments()]
        except Exception as e:
            logger.warning(f"Could not read comments on PR #{pr_number}: {e}")
            return []

    def get_review_comments(self, pr_number: int,
                            review_id: Optional[int] = None) -> list[dict]:
        """Inline review comments (file + line), oldest first: each thread's
        first comment, and a PERSON's later reply in a thread - a reviewer
        iterates by answering in the thread, and on PRJ-283's pull request
        (4 Nov 2026) such a reply was never seen. A reply carries `reply_to`,
        the thread's first comment. Every bot comment is left out - Agent 2's
        answers in a thread, an agent's own line comment - one rule here, where
        the author is known, instead of one for replies here and another for
        first comments in the caller. Raises when the PR cannot be read: the
        caller must not fix a review it could not see."""
        out = []
        for c in self.repo.get_pull(pr_number).get_review_comments():
            reply_to = getattr(c, "in_reply_to_id", None)
            if self._who(c)["bot"]:
                continue
            if review_id is not None and getattr(c, "pull_request_review_id", None) != review_id:
                continue
            out.append({
                "id": c.id,
                "path": self._from_repo(c.path) or c.path,
                "line": getattr(c, "line", None) or getattr(c, "original_line", None),
                "body": c.body or "",
                "author": getattr(getattr(c, "user", None), "login", ""),
                "association": getattr(c, "author_association", None),
                "review_id": getattr(c, "pull_request_review_id", None),
                "reply_to": reply_to,
            })
        return out

    def reply_to_review_comment(self, pr_number: int, comment_id: int,
                                body: str) -> None:
        """Answer an inline review comment in its own thread."""
        self.repo.get_pull(pr_number).create_review_comment_reply(comment_id, body)

    @staticmethod
    def _who(obj) -> dict:
        user = getattr(obj, "user", None)
        login = getattr(user, "login", "") or ""
        return {"author": login, "association": getattr(obj, "author_association", None),
                "bot": login.endswith("[bot]") or getattr(user, "type", "") == "Bot"}

    def get_pr_reviews(self, pr_number: int) -> list[dict]:
        """Submitted reviews, oldest first. Raises when the PR cannot be read."""
        return [{"id": r.id, "state": (getattr(r, "state", "") or "").upper(),
                 "body": getattr(r, "body", "") or "", **self._who(r)}
                for r in self.repo.get_pull(pr_number).get_reviews()]

    def get_pr_comment_records(self, pr_number: int) -> list[dict]:
        """Conversation comments with their authors, oldest first. Raises when
        the PR cannot be read."""
        return [{"id": c.id, "body": c.body or "", **self._who(c)}
                for c in self.repo.get_pull(pr_number).get_issue_comments()]

    def delete_branch(self, branch_name: str) -> bool:
        """Delete a branch. Returns True if it was deleted, False otherwise.

        Used to discard a PARTIALLY-WRITTEN branch: files are committed one at a
        time, so a crash mid-loop leaves some files present and others missing.
        Reusing that branch is unsafe - the next run may generate a DIFFERENT
        set of files (a test case was deleted, the plan changed), and any file
        from the abandoned attempt would survive, unvalidated, into the PR.

        Only ever called when NO pull request exists for the branch, so nothing
        under review is destroyed.
        """
        try:
            ref = self.repo.get_git_ref(f"heads/{branch_name}")
            ref.delete()
            logger.info(f"Deleted partially-written branch '{branch_name}'")
            return True
        except Exception as e:
            logger.warning(f"Could not delete branch '{branch_name}': {e}")
            return False

    def branch_exists(self, branch_name: str) -> bool:
        """
        Return True if the named branch exists on the remote, False otherwise.

        Used by Phase 6's regeneration logic to find the lowest unused -revN
        suffix when generating fresh code for an already-coded story.

        Distinct from create_branch's silent-skip behavior: callers may want
        to KNOW whether a branch exists without creating one (e.g., to compute
        the next available revision number).
        """
        try:
            self.repo.get_branch(branch_name)
            return True
        except GithubException as e:
            if e.status == 404:
                return False
            raise

    # ─────────────────────────────────────────────────────────
    # File operations
    # ─────────────────────────────────────────────────────────

    def create_or_update_file(
        self,
        path: str,
        content: str,
        commit_message: str,
        branch: str,
    ) -> None:
        """Create a new file or update an existing one on the given branch."""
        path = self._to_repo(path)
        try:
            existing = self.repo.get_contents(path, ref=branch)
            self.repo.update_file(
                path=path,
                message=commit_message,
                content=content,
                sha=existing.sha,
                branch=branch,
            )
            logger.info(f"Updated {path} on {branch}")
        except GithubException as e:
            if e.status == 404:
                self.repo.create_file(
                    path=path,
                    message=commit_message,
                    content=content,
                    branch=branch,
                )
                logger.info(f"Created {path} on {branch}")
            else:
                raise

    def get_file_content(self, path: str, branch: str = "main") -> str:
        """Read a file's content from the repo (`path` project-relative)."""
        return self._read(self._to_repo(path), branch)

    def _read(self, repo_path: str, branch: str) -> str:
        contents = self.repo.get_contents(repo_path, ref=branch)
        return base64.b64decode(contents.content).decode("utf-8")

    def list_files_in_directory(self, path: str, branch: str = "main") -> list[str]:
        """List file paths in a directory. Returns repo-relative paths.

        Used by orphan-cleanup to find sibling step-def files. Returns
        empty list if the directory does not exist on the branch.
        """
        try:
            contents = self.repo.get_contents(self._to_repo(path), ref=branch)
        except Exception as e:
            logger.debug(f"list_files_in_directory({path!r}, {branch!r}) failed: {e}")
            return []
        if not isinstance(contents, list):
            # A single file was returned (path resolved to a file, not dir)
            return [self._from_repo(contents.path) or contents.path]
        return [self._from_repo(c.path) or c.path for c in contents if c.type == "file"]

    # ─────────────────────────────────────────────────────────
    # Pull request operations
    # ─────────────────────────────────────────────────────────

    def open_pull_request(
        self,
        title: str,
        body: str,
        head_branch: str,
        base_branch: str = "main",
    ) -> str:
        """Open a PR. Returns the PR URL."""
        existing_prs = self.repo.get_pulls(state="open", head=f"{self.repo.owner.login}:{head_branch}")
        for pr in existing_prs:
            logger.warning(f"PR already exists for branch '{head_branch}': #{pr.number}")
            return pr.html_url

        pr = self.repo.create_pull(
            title=title,
            body=body,
            head=head_branch,
            base=base_branch,
        )
        logger.info(f"Opened PR #{pr.number}: {pr.html_url}")
        return pr.html_url

    # ─────────────────────────────────────────────────────────
    # PR reading (Day 5 — for Agent 3)
    # ─────────────────────────────────────────────────────────

    def get_pull_request(self, pr_number: int):
        """Fetch a PR by number. Returns the PyGithub PullRequest object."""
        return self.repo.get_pull(pr_number)

    def get_pr_metadata(self, pr_number: int) -> dict:
        """Get high-level PR info: branch, title, body, author, state."""
        pr = self.get_pull_request(pr_number)
        return {
            "number": pr.number,
            "title": pr.title,
            "body": pr.body or "",
            "head_branch": pr.head.ref,
            "base_branch": pr.base.ref,
            "state": pr.state,
            "author": pr.user.login,
            "url": pr.html_url,
        }

    def pr_sync_state(self, pr_number: int) -> dict:
        """How a PR stands against its base (Group B: X5): {"base", "unknown"
        (GitHub has not computed it yet), "conflict" (bool), "behind_by"
        (commits on the base since the branch point),
        "overlap" (files the base changed since then that the PR changes too),
        "conflict_files" (the overlap, when in conflict)}. Read only."""
        import time
        pr = self.get_pull_request(pr_number)
        # GitHub computes mergeability in the background: the first read after
        # main moves is often None (14 Nov 2026: PR #494 read None and was
        # called 'behind' though it conflicted). Ask again briefly; still
        # unknown -> "unknown": the caller says nothing until it is known.
        for wait in (2, 4, 8):
            if pr.mergeable is not None:
                break
            time.sleep(wait)
            pr = self.get_pull_request(pr_number)
        if pr.mergeable is None:
            return {"base": pr.base.ref, "unknown": True, "conflict": False,
                    "behind_by": 0, "overlap": [], "conflict_files": []}
        conflict = pr.mergeable is False or (pr.mergeable_state or "") == "dirty"
        cmp = self.repo.compare(pr.head.sha, pr.base.ref)
        base_files = ({self._from_repo(f.filename) or f.filename for f in cmp.files or []}
                      if cmp.ahead_by else set())
        pr_files = {self._from_repo(f.filename) or f.filename for f in pr.get_files()}
        overlap = sorted(base_files & pr_files)
        return {"base": pr.base.ref, "conflict": conflict, "behind_by": cmp.ahead_by,
                "overlap": overlap, "conflict_files": overlap if conflict else []}

    def get_pr_changed_files(self, pr_number: int) -> list[dict]:
        """List files changed in a PR with their patch (diff) text.

        Returns a list of dicts with keys:
          - filename: project-relative path
          - status: "added", "modified", "removed", "renamed"
          - additions: int (lines added)
          - deletions: int (lines deleted)
          - patch: str (the diff hunk; may be None for binary files)
          - content: str (full file content at the PR's head)
        """
        pr = self.get_pull_request(pr_number)
        files = []
        outside = 0
        for f in pr.get_files():
            name = self._from_repo(f.filename)
            if name is None:              # another project's or the repository's own file
                outside += 1
                continue
            file_info = {
                "filename": name,
                "status": f.status,
                "additions": f.additions,
                "deletions": f.deletions,
                "patch": f.patch,  # may be None for binary or very large files
                "content": None,
            }
            # Fetch full content of the file at the PR's head branch (only for non-removed files)
            if f.status != "removed":
                try:
                    file_info["content"] = self._read(f.filename, pr.head.ref)
                except GithubException as e:
                    logger.warning(f"Could not fetch content for {f.filename}: {e}")
            files.append(file_info)
        logger.info(f"PR #{pr_number}: {len(files)} changed files"
                    + (f" in {self.path_prefix}/ ({outside} outside it left out)" if outside else ""))
        return files

    # ─────────────────────────────────────────────────────────
    # PR commenting (Day 5 — for Agent 3 to post review)
    # ─────────────────────────────────────────────────────────

    def remove_pr_label(self, pr_number: int, label: str) -> bool:
        """Take a label off a pull request; False when it was not there."""
        try:
            self.get_pull_request(pr_number).remove_from_labels(label)
            return True
        except Exception as e:                                   # noqa: BLE001
            logger.info(f"Label {label!r} not removed from PR #{pr_number}: {e}")
            return False

    # ── Setup (P2-16, scripts/setup.py): optional capabilities ──

    def actions_setting_names(self) -> dict:
        """The NAMES of the repository's Actions secrets and variables:
        {"secrets": [...], "variables": [...]}. GitHub never returns a secret's
        value. Raises when the token may not read them."""
        import requests
        out = {}
        for kind in ("secrets", "variables"):
            names, page = [], 1
            while True:
                resp = requests.get(
                    f"https://api.github.com/repos/{self.repo_full_name}/actions/{kind}",
                    params={"per_page": 100, "page": page}, timeout=30,
                    headers={"Authorization": f"Bearer {self.token}",
                             "Accept": "application/vnd.github+json"})
                if resp.status_code >= 400:
                    try:
                        message = resp.json().get("message", "")
                    except ValueError:
                        message = resp.text[:200]
                    raise RuntimeError(f"HTTP {resp.status_code} listing Actions {kind}: {message}")
                batch = [item.get("name", "") for item in resp.json().get(kind, [])]
                names += batch
                if len(batch) < 100:
                    break
                page += 1
            out[kind] = names
        return out

    def label_names(self) -> list:
        """Every label the repository has."""
        return [label.name for label in self.repo.get_labels()]

    def create_label(self, name: str, description: str = "") -> None:
        """Create a repository label (people pick labels from the existing ones)."""
        self.repo.create_label(name=name, color="ededed", description=description[:100])

    def post_pr_comment(self, pr_number: int, body: str) -> str:
        """Post a comment on the PR conversation. Returns the comment URL.

        Note: this is a regular issue comment, not a review comment.
        Review comments require the line number on a specific diff position
        which is more complex. For Agent 3, a top-level conversation comment
        with markdown formatting is sufficient and clearer.
        """
        pr = self.get_pull_request(pr_number)
        comment = pr.create_issue_comment(body)
        logger.info(f"Posted comment on PR #{pr_number}: {comment.html_url}")
        return comment.html_url