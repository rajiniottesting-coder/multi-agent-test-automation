"""
Jira client wrapper — handles all Jira API interactions for our agents.
Centralized so we don't repeat boilerplate everywhere.
"""
import os
import re
import logging
from typing import Optional
from jira import JIRA, Issue
from dotenv import load_dotenv
from config.paths import ENV_FILE       # the project's .env (QA_PROJECT_ROOT)

from core.schemas import TestCase
from integrations.tracker import tracker_settings

load_dotenv(ENV_FILE)
logger = logging.getLogger(__name__)


class _DropLinkTypeWarning(logging.Filter):
    """Drops the jira library's false 'link type not present' warning."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "Specified issue link type is not present" not in record.getMessage()


class JiraClient:
    """Thin wrapper around the `jira` library, scoped to our project."""

    def __init__(self):
        self.url = os.getenv("JIRA_URL")
        self.email = os.getenv("JIRA_EMAIL")
        self.token = os.getenv("JIRA_API_TOKEN")
        # JIRA_PROJECT_KEY is REQUIRED (no silent fallback).
        # A misconfigured deployment that quietly defaults to a wrong project
        # is far worse than failing fast with a clear error.
        self.project_key = os.getenv("JIRA_PROJECT_KEY")
        # JIRA_BOARD_ID is OPTIONAL — required only when config.yaml uses
        # sprint: "auto". Set once in .env / GitHub secrets; it never changes
        # unless you move to a different Jira board.
        self.board_id = os.getenv("JIRA_BOARD_ID")
        self._client: Optional[JIRA] = None
        # Cache so multiple scan passes in one run make only one API call.
        self._active_sprint_cache: Optional[str] = None

        if not all([self.url, self.email, self.token, self.project_key]):
            missing = [
                name for name, val in [
                    ("JIRA_URL", self.url),
                    ("JIRA_EMAIL", self.email),
                    ("JIRA_API_TOKEN", self.token),
                    ("JIRA_PROJECT_KEY", self.project_key),
                ] if not val
            ]
            raise RuntimeError(
                f"JiraClient: missing required env var(s): {', '.join(missing)}. "
                f"See .env.example or docs/GUIDE.md (§ Configuration)."
            )

    @property
    def client(self) -> JIRA:
        """Lazy-init the Jira client (only connects when first accessed)."""
        if self._client is None:
            # A bounded request (tracker.request_timeout_s); the library
            # retries a failed one with backoff.
            self._client = JIRA(server=self.url, basic_auth=(self.email, self.token),
                                timeout=self._settings["request_timeout_s"])
        return self._client

    # Link types and the retired label come from config.yaml, so no agent -
    # and no query in this adapter - hard-codes a link type name. Read lazily
    # and cached per instance.
    @property
    def _settings(self) -> dict:
        cached = self.__dict__.get("_settings_cache")
        if cached is None:
            cached = tracker_settings()
            self.__dict__["_settings_cache"] = cached
        return cached

    @property
    def scope(self) -> dict:
        """tracker.scope: the labels that make an issue this project's."""
        return self._settings.get("scope") or {"labels": [], "excluded_labels": []}

    def _project_clause(self) -> str:
        """The JQL every search starts with: this tracker project, narrowed to
        this project's scope (tracker.scope). Without a scope it is the plain
        `project = KEY` it always was."""
        parts = [f"project = {self.project_key}"]
        parts += [f'labels = "{label}"' for label in self.scope["labels"]]
        if self.scope["excluded_labels"]:
            listed = ", ".join(f'"{label}"' for label in self.scope["excluded_labels"])
            # `labels not in (...)` alone drops issues with no label at all
            parts.append(f"(labels is EMPTY OR labels not in ({listed}))")
        return " AND ".join(parts)

    def _scoped_labels(self, labels=None) -> list:
        """`labels` plus this project's scope labels, for an issue it creates."""
        out = list(labels or [])
        return out + [label for label in self.scope["labels"] if label not in out]

    @property
    def link_types(self) -> dict:
        return self._settings["link_types"]

    @property
    def retired_label(self) -> str:
        return self._settings["retired_label"]

    # ─────────────────────────────────────────────────────────────
    # Story selection
    # ─────────────────────────────────────────────────────────────

    # ─────────────────────────────────────────────────────────────
    # Sprint resolution
    # ─────────────────────────────────────────────────────────────

    def get_active_sprint(self) -> Optional[dict]:
        """The board's active sprint: {"id", "name", "start", "end"} (ISO
        times, None when unset), or None (no board, no active sprint, an
        error). Optional capability: the reports mark a sprint's last day."""
        if not self.board_id:
            return None
        try:
            active = self.client.sprints(board_id=int(self.board_id), state="active")
        except Exception as e:                                     # noqa: BLE001
            logger.warning(f"Active sprint not read: {e}")
            return None
        if not active:
            return None
        sp = active[0]
        raw = getattr(sp, "raw", {}) or {}
        return {"id": getattr(sp, "id", None), "name": sp.name,
                "start": raw.get("startDate") or getattr(sp, "startDate", None),
                "end": raw.get("endDate") or getattr(sp, "endDate", None)}

    def get_active_sprint_name(self) -> Optional[str]:
        """Return the name of the currently active sprint on this board.

        Uses jira.sprints(board_id, state="active"). Result is cached for
        the lifetime of this JiraClient instance so Agent 2's three scan
        passes make only one API call.

        Returns None (with a logged warning, never an exception) when:
          - JIRA_BOARD_ID env var is not set
          - the board has no active sprint (sprint not started in Jira)
          - the Jira API call fails
        Callers treat None as "no sprint filter" — degrade gracefully.
        """
        if self._active_sprint_cache is not None:
            return self._active_sprint_cache

        if not self.board_id:
            logger.warning(
                "JIRA_BOARD_ID env var not set — cannot auto-resolve active "
                "sprint. Set JIRA_BOARD_ID (see docs/GUIDE.md § Configuration) or "
                "use an explicit sprint name in config.yaml."
            )
            return None

        try:
            active = self.client.sprints(board_id=int(self.board_id), state="active")
            if not active:
                logger.warning(
                    f"Board {self.board_id}: no active sprint found. "
                    "Has the sprint been started in Jira?"
                )
                return None
            name = active[0].name
            if len(active) > 1:
                logger.warning(
                    f"Board {self.board_id} has {len(active)} active sprints; "
                    f"using the first: {name!r}"
                )
            self._active_sprint_cache = name
            logger.info(f"Auto-resolved active sprint from board {self.board_id}: {name!r}")
            return name
        except Exception as e:
            logger.warning(
                f"Could not fetch active sprint from board {self.board_id}: "
                f"{type(e).__name__}: {e}. Sprint filter will be skipped this run."
            )
            return None

    def get_story(self, issue_key: str) -> dict:
        """Fetch a single story and return its key fields as a dict."""
        issue = self.client.issue(issue_key)
        logger.info(f"Fetched {issue_key}: {issue.fields.summary}")
        # Components drive module-wise app-context selection (backlog 2.1).
        # Absent/empty on most stories — callers must treat [] as "no modules".
        try:
            components = [c.name for c in (issue.fields.components or [])]
        except AttributeError:
            components = []
        # The issue type and whether it is done: a bug (D3, core/bug_flow.py)
        # is drafted, held and merged differently from a story.
        category = getattr(getattr(issue.fields.status, "statusCategory", None), "key", "")
        return {
            "key": issue.key,
            "summary": issue.fields.summary,
            "description": issue.fields.description or "",
            "status": issue.fields.status.name,
            "labels": list(issue.fields.labels),
            "components": components,
            "issue_type": getattr(getattr(issue.fields, "issuetype", None), "name", "") or "",
            "done": category == "done",
        }

    @staticmethod
    def _type_clause(issue_type) -> str:
        """The JQL for a selection's issue type: one type, or several. A
        selection of the story type also takes bugs when the bug flow is on
        (D3, core/bug_flow.py) - every scan, watcher and hand-over then sees a
        bug the way it sees a story - but never the triage's own defects."""
        from core import bug_flow
        types, not_label = bug_flow.widened(issue_type)
        if not isinstance(types, (list, tuple)):
            return f'issuetype = "{types}"'
        if not_label and len(types) == 2:
            story, bug = types
            return (f'(issuetype = "{story}" OR (issuetype = "{bug}" AND '
                    f'(labels is EMPTY OR labels != "{not_label}")))')
        return "issuetype in ({})".format(", ".join(f'"{t}"' for t in types))

    def _effective_sprint(self, selection_config: dict, sprint_override: str | None):
        """The sprint a selection is scoped to, or None for every sprint.
        Priority: CLI override > config value > no filter. Special values:
          "auto"        -> resolve the active sprint from Jira via JIRA_BOARD_ID
          "openSprints" -> Jira's dynamic JQL alias for the active sprint
        Anything else is an exact sprint name (or numeric ID)."""
        effective_sprint = sprint_override or selection_config.get("sprint")
        if effective_sprint and str(effective_sprint).lower() == "auto":
            resolved = self.get_active_sprint_name()
            if resolved:
                effective_sprint = resolved
                logger.info(f"Sprint 'auto' resolved to: {effective_sprint!r}")
            else:
                logger.warning(
                    "Sprint 'auto' could not resolve the active sprint — "
                    "scanning across all sprints this run."
                )
                effective_sprint = None
        return effective_sprint

    def find_stories_to_process(
        self,
        selection_config: dict,
        max_results: int = 50,
        sprint_override: str | None = None,
    ) -> list[dict]:
        """
        Find stories matching ALL criteria in selection_config.

        selection_config example:
            {
                "issue_type": "Story",
                "allowed_statuses": ["To Do", "In Progress"],
                "required_labels": ["ai-ready"],
                "excluded_labels": ["ai-processed", "ai-skip"],
                "sprint": "Sprint 10",   # optional — scope to one sprint
            }

        sprint_override: when provided, takes precedence over the "sprint"
            key in selection_config. Used by the --sprint CLI flag so you
            can change the active sprint without editing config.yaml.

        Sprint JQL notes:
            - Accepts the sprint NAME (e.g. "Sprint 10") or numeric sprint ID.
            - Use the special value "openSprints" to always target the currently
              active sprint — useful when you don't want to update config.yaml
              at every sprint boundary.
            - Omitting the key entirely keeps the old behaviour: all sprints.
        """
        jql_parts = [self._project_clause()]

        # Issue type
        if issue_type := selection_config.get("issue_type"):
            jql_parts.append(self._type_clause(issue_type))

        # Allowed statuses (OR within, AND with rest)
        if statuses := selection_config.get("allowed_statuses"):
            status_list = ", ".join(f'"{s}"' for s in statuses)
            jql_parts.append(f"status in ({status_list})")

        # Required labels (each must be present — AND)
        for label in selection_config.get("required_labels", []):
            jql_parts.append(f'labels = "{label}"')

        # Excluded labels (none may be present — AND NOT)
        for label in selection_config.get("excluded_labels", []):
            jql_parts.append(f'labels != "{label}"')

        # Sprint scoping — priority: CLI override > config value > no filter.
        # Special values:
        #   "auto"        → resolve the active sprint from Jira via JIRA_BOARD_ID
        #   "openSprints" → Jira's dynamic JQL alias for the active sprint
        # Anything else is treated as an exact sprint name (or numeric ID).
        # When absent the query spans all sprints (backward-compatible).
        effective_sprint = self._effective_sprint(selection_config, sprint_override)

        if effective_sprint:
            if str(effective_sprint).lower() == "opensprints":
                jql_parts.append("sprint in openSprints()")
            else:
                jql_parts.append(f'sprint = "{effective_sprint}"')
            logger.info(f"Sprint filter active: {effective_sprint!r}")
        else:
            logger.debug("No sprint filter — scanning across all sprints.")

        jql = " AND ".join(jql_parts)
        logger.info(f"Searching Jira with JQL: {jql}")

        # Use the new search API method (Atlassian removed legacy /rest/api/2/search)
        issues = self.client.enhanced_search_issues(jql, maxResults=max_results)

        results = [
            {
                "key": issue.key,
                "summary": issue.fields.summary,
                "description": issue.fields.description or "",
                "status": issue.fields.status.name,
                "labels": list(issue.fields.labels),
            }
            for issue in issues
        ]
        logger.info(f"Found {len(results)} stories matching criteria")
        return results

    def find_unselected_stories(self, selection_config: dict, sprint_override: str | None = None,
                                max_results: int = 20) -> list[dict]:
        """Stories that carry the selection's trigger labels (and none of its
        excluded ones) but that its status or sprint filter leaves out, each
        with why: [{"key", "status", "why"}]. Optional capability.

        The scan never sees them, so without this nothing says why a labelled
        story is not taken (4 Nov 2026: stories created outside the active
        sprint were released to Agent 1 and silently never drafted)."""
        statuses = list(selection_config.get("allowed_statuses") or [])
        sprint = self._effective_sprint(selection_config, sprint_override)
        if not statuses and not sprint:
            return []
        parts = [self._project_clause()]
        if issue_type := selection_config.get("issue_type"):
            parts.append(self._type_clause(issue_type))
        parts += [f'labels = "{label}"' for label in selection_config.get("required_labels", [])]
        parts += [f'labels != "{label}"' for label in selection_config.get("excluded_labels", [])]
        if not selection_config.get("required_labels"):
            return []
        status_in = "status in ({})".format(", ".join(f'"{x}"' for x in statuses))
        sprint_in = ("sprint in openSprints()" if str(sprint).lower() == "opensprints"
                     else f'sprint = "{sprint}"') if sprint else None
        # Outside the scope = a status not allowed, OR no sprint at all, OR
        # another sprint. `NOT (sprint = X)` never matches an empty sprint in
        # JQL (4 Nov 2026: a backlog story labelled ai-ready - the very case
        # this notice exists for - was not found), so EMPTY is asked for apart.
        outside = []
        if statuses:
            outside.append(f"NOT ({status_in})")
        if sprint_in:
            outside += ["sprint is EMPTY", f"NOT ({sprint_in})"]
        relaxed = " AND ".join(parts)
        found = self.client.enhanced_search_issues(f"{relaxed} AND ({' OR '.join(outside)})",
                                                   maxResults=max_results)
        in_sprint = set()
        if sprint_in and found:
            keys = ", ".join(i.key for i in found)
            in_sprint = {i.key for i in self.client.enhanced_search_issues(
                f"key in ({keys}) AND {sprint_in}", maxResults=max_results)}
        out = []
        for issue in found:
            status = issue.fields.status.name
            whys = []
            if statuses and status not in statuses:
                whys.append(f"its status '{status}' is not one of: {', '.join(statuses)}")
            if sprint_in and issue.key not in in_sprint:
                whys.append(f"it is not in the sprint '{sprint}'")
            if whys:
                out.append({"key": issue.key, "status": status, "why": "; and ".join(whys)})
        return out

    # ─────────────────────────────────────────────────────────────
    # Test case creation
    # ─────────────────────────────────────────────────────────────

    def create_test_case(self, test_case: TestCase, parent_story_key: str,
                         components: list[str] | None = None) -> Issue:
        """Create a 'Test Case' issue in Jira, linked to the parent story.

        `components`: the story's Jira Components, so a test case can be found
        by component like its story. Best-effort: a project that rejects the
        field (no such component, or the field is not on the create screen)
        still gets the test case, created without components and logged.
        """
        description = self._format_test_case_description(test_case)
        summary = self._format_test_case_summary(test_case)

        issue_dict = {
            "project": {"key": self.project_key},
            "summary": summary,
            "description": description,
            "issuetype": {"name": "Test Case"},
        }
        if self._scoped_labels():
            issue_dict["labels"] = self._scoped_labels()
        if components:
            issue_dict["components"] = [{"name": c} for c in components]

        try:
            new_issue = self.client.create_issue(fields=issue_dict)
        except Exception as e:
            # Only a rejection OF THE COMPONENTS is retried: a create that
            # failed for any other reason created nothing and must surface.
            if not components or "component" not in str(e).lower():
                raise
            logger.warning(f"Jira rejected components {components} on a Test Case "
                           f"for {parent_story_key} ({e}); creating it without them.")
            issue_dict.pop("components")
            new_issue = self.client.create_issue(fields=issue_dict)
        logger.info(f"Created Test Case: {new_issue.key} — {test_case.title}")

        self._link_to_story(new_issue.key, parent_story_key)
        return new_issue

    @staticmethod
    def _format_test_case_summary(tc: TestCase) -> str:
        """`[<test_type>] <title>`, without doubling a prefix the LLM already wrote."""
        prefix = f"[{tc.test_type}]"
        return tc.title if tc.title.startswith(prefix) else f"{prefix} {tc.title}"

    def update_test_case(self, issue_key: str, test_case: TestCase) -> None:
        """Rewrite summary and description with the same formatters as
        `create_test_case`, so the marker hash of the revised scenario is
        computed from exactly what Jira holds. Links and labels untouched."""
        issue = self.client.issue(issue_key)
        issue.update(fields={
            "summary": self._format_test_case_summary(test_case),
            "description": self._format_test_case_description(test_case),
        })
        logger.info(f"Updated Test Case: {issue_key} — {test_case.title}")

    def _link_to_story(self, test_case_key: str, story_key: str) -> None:
        """Create the ownership link (`link_types.owns`) between Test Case and Story.

        Note: failures here are NOT silently swallowed. A missing link means
        Agent 2 won't find the test cases later (it queries by linkedIssues).
        We log at ERROR level and re-raise — the caller can decide whether
        to abort the batch or continue with a partial result.
        """
        from jira.exceptions import JIRAError
        try:
            self._create_link(story_key, test_case_key, "owns")
            logger.info(f"Linked {test_case_key} → {story_key}")
        except JIRAError as e:
            logger.error(
                f"Failed to link {test_case_key} → {story_key}: "
                f"{e.status_code} {e.text}. Agent 2 may not find this test "
                f"case when scanning for linked issues."
            )
            raise

    @staticmethod
    def _format_test_case_description(tc: TestCase) -> str:
        """Convert structured TestCase into readable Jira wiki-markup text."""
        lines = [
            f"*Description:* {tc.description}",
            f"*Priority:* {tc.priority}",
            f"*Type:* {tc.test_type}",
            "",
            "*Preconditions:*",
        ]
        if tc.preconditions:
            lines.extend(f"# {p}" for p in tc.preconditions)
        else:
            lines.append("None")

        lines.extend(["", "*Steps:*"])
        for step in tc.steps:
            lines.append(f"# *{step.action}*")
            lines.append(f"   _Expected:_ {step.expected_result}")

        lines.extend(["", f"*Expected Outcome:* {tc.expected_outcome}"])

        if tc.test_data:
            lines.append("")
            lines.append("*Test Data:*")
            for k, v in tc.test_data.items():
                lines.append(f"- *{k}:* {v}")

        return "\n".join(lines)

    # ─────────────────────────────────────────────────────────────
    # Links
    # ─────────────────────────────────────────────────────────────

    def _link_type(self, kind: str) -> dict:
        if kind not in self.link_types:
            raise ValueError(
                f"Unknown link kind {kind!r}; expected one of {sorted(self.link_types)}"
            )
        return self.link_types[kind]

    def _create_link(self, from_key: str, to_key: str, kind: str) -> None:
        """Jira reads a link as `inwardIssue <outward description> outwardIssue`.
        `from_field` in config says which side the `from` issue goes to."""
        lt = self._link_type(kind)
        if lt.get("from_field", "inwardIssue") == "inwardIssue":
            inward, outward = from_key, to_key
        else:
            inward, outward = to_key, from_key
        # The jira library compares the type NAME with its IssueLinkType
        # objects, never equal, so it logs "Specified issue link type is not
        # present" for every valid name (seen on every Agent 1 run). The name
        # comes from config and a wrong one fails the POST itself, so that one
        # message is dropped around this call.
        log = getattr(self.client, "log", None)
        quiet = _DropLinkTypeWarning()
        if log is not None:
            log.addFilter(quiet)
        try:
            self.client.create_issue_link(
                type=lt["name"], inwardIssue=inward, outwardIssue=outward,
            )
        finally:
            if log is not None:
                log.removeFilter(quiet)

    def _find_links(self, from_key: str, to_key: str, kind: str) -> list:
        """Links of type `kind` between the two issues, either direction."""
        name = self._link_type(kind)["name"].lower()
        issue = self.client.issue(from_key, fields="issuelinks")
        found = []
        for link in getattr(issue.fields, "issuelinks", []) or []:
            if (getattr(link.type, "name", "") or "").lower() != name:
                continue
            other = getattr(link, "outwardIssue", None) or getattr(link, "inwardIssue", None)
            if other is not None and other.key == to_key:
                found.append(link)
        return found

    def link_issues(self, from_key: str, to_key: str, kind: str) -> None:
        """Create a `kind` link reading `from_key <kind> to_key`. Idempotent."""
        if self._find_links(from_key, to_key, kind):
            logger.info(f"{from_key} already {kind} {to_key} — skipped")
            return
        self._create_link(from_key, to_key, kind)
        logger.info(f"Linked {from_key} {kind} {to_key}")

    def unlink_issues(self, from_key: str, to_key: str, kind: str) -> None:
        """Remove every `kind` link between the two issues. No-op if absent."""
        links = self._find_links(from_key, to_key, kind)
        for link in links:
            self.client.delete_issue_link(link.id)
        if links:
            logger.info(f"Removed {len(links)} '{kind}' link(s) {from_key} — {to_key}")
        else:
            logger.info(f"No '{kind}' link between {from_key} and {to_key} — nothing to remove")

    def create_story(self, summary: str, description: str,
                     components: list[str], labels: list[str]) -> str:
        """Create a Story and return its key (maintenance work with no
        requirement story behind it)."""
        fields = {
            "project": {"key": self.project_key},
            "summary": summary,
            "description": description,
            "issuetype": {"name": "Story"},
            "labels": self._scoped_labels(labels),
        }
        if components:
            fields["components"] = [{"name": c} for c in components]
        issue = self.client.create_issue(fields=fields)
        logger.info(f"Created Story: {issue.key} — {summary}")
        return issue.key

    # ─────────────────────────────────────────────────────────────
    # Review sub-tasks
    # ─────────────────────────────────────────────────────────────

    def create_subtask(self, parent_key: str, summary: str, description: str) -> str:
        from core.impact_settings import impact_settings
        issue_type = impact_settings()["review"]["issue_type"]
        issue = self.client.create_issue(fields={
            "project": {"key": self.project_key},
            "parent": {"key": parent_key},
            "summary": summary,
            "description": description,
            "issuetype": {"name": issue_type},
            **({"labels": self._scoped_labels()} if self._scoped_labels() else {}),
        })
        logger.info(f"Created {issue_type} {issue.key} under {parent_key}: {summary}")
        return issue.key

    def get_subtasks(self, parent_key: str) -> list[dict]:
        jql = f'parent = "{parent_key}" ORDER BY created ASC'
        issues = self.client.enhanced_search_issues(
            jql, maxResults=False, fields="summary,status,description")
        return [{"key": i.key, "summary": i.fields.summary,
                 "status": i.fields.status.name,
                 "description": i.fields.description or ""} for i in issues]

    def set_description(self, issue_key: str, description: str,
                        summary: Optional[str] = None) -> None:
        fields = {"description": description}
        if summary is not None:
            fields["summary"] = summary
        self.client.issue(issue_key).update(fields=fields)
        logger.info(f"Updated {'summary and ' if summary is not None else ''}"
                    f"description of {issue_key}")

    def render_test_case(self, test_case: TestCase) -> dict:
        return {"summary": self._format_test_case_summary(test_case),
                "description": self._format_test_case_description(test_case)}

    # ─────────────────────────────────────────────────────────────
    # Label management
    # ─────────────────────────────────────────────────────────────

    def add_label(self, issue_key: str, label: str) -> None:
        """Add a label to a Jira issue (preserves existing labels)."""
        issue = self.client.issue(issue_key)
        current_labels = list(issue.fields.labels)
        if label not in current_labels:
            current_labels.append(label)
            issue.update(fields={"labels": current_labels})
            logger.info(f"Added label '{label}' to {issue_key}")
        else:
            logger.info(f"Label '{label}' already on {issue_key} — skipped")

    def remove_label(self, issue_key: str, label: str) -> None:
        """
        Remove a label from a Jira issue (preserves other labels). Idempotent
        — if the label isn't present, this is a no-op rather than an error.

        Used by Phase 6's regeneration flow: after Agent 2 successfully
        regenerates code, we remove the `ai-regenerate` label so it acts
        as a one-shot signal rather than persistent state. Without this
        cleanup, the story would re-trigger regeneration on every scan.
        """
        issue = self.client.issue(issue_key)
        current_labels = list(issue.fields.labels)
        if label in current_labels:
            current_labels.remove(label)
            issue.update(fields={"labels": current_labels})
            logger.info(f"Removed label '{label}' from {issue_key}")
        else:
            logger.info(f"Label '{label}' not on {issue_key} — nothing to remove")

    def issues_for_report(self, issue_type: str, open_only: bool = True,
                          labels: list[str] | None = None,
                          max_results: int = 500) -> list[dict]:
        """Issues of one type for the reports (core/report_data.py), with what
        a report shows: [{"key", "summary", "status", "open", "labels",
        "components", "created", "links"}]. `open` is False for the tracker's
        done category; `links` the keys of every linked issue. Optional
        capability (integrations.tracker.capability); [] when unreadable."""
        parts = [self._project_clause(), f'issuetype = "{issue_type}"']
        if open_only:
            parts.append("statusCategory != Done")
        parts += [f'labels = "{label}"' for label in labels or []]
        try:
            found = self.client.enhanced_search_issues(
                " AND ".join(parts) + " ORDER BY created ASC", maxResults=max_results,
                fields="summary,status,labels,components,created,issuelinks")
        except Exception as e:                                     # noqa: BLE001
            logger.warning(f"Issues for the report not read: {e}")
            return []
        out = []
        for i in found:
            f = i.fields
            links = []
            for link in getattr(f, "issuelinks", None) or []:
                other = getattr(link, "outwardIssue", None) or getattr(link, "inwardIssue", None)
                if other is not None:
                    links.append(other.key)
            category = getattr(getattr(f.status, "statusCategory", None), "key", "")
            out.append({"key": i.key, "summary": f.summary, "status": f.status.name,
                        "open": category != "done", "labels": list(f.labels or []),
                        "components": [c.name for c in (getattr(f, "components", None) or [])],
                        "created": getattr(f, "created", None), "links": links})
        return out

    def defects_for_history(self, issue_type: str, updated_since: str | None = None,
                            open_only: bool = False) -> list[dict] | None:
        """Issues of one type for the defect history (core/defect_ledger.py):
        every one, or those changed since `updated_since` ("YYYY-MM-DD HH:MM"),
        or the open ones. [{"key", "summary", "status", "open", "labels",
        "components", "created", "updated", "resolved", "resolution", "priority",
        "links", "description"}]. None when the tracker cannot be read - the
        history is then left as it is, never emptied. Optional capability."""
        parts = [self._project_clause(), self._type_clause(issue_type)]
        if updated_since:
            parts.append(f'updated >= "{updated_since}"')
        if open_only:
            parts.append("statusCategory != Done")
        try:
            found = self.client.enhanced_search_issues(
                " AND ".join(parts) + " ORDER BY created ASC", maxResults=False,
                fields="summary,status,labels,components,created,updated,resolution,"
                       "resolutiondate,priority,issuelinks,description")
        except Exception as e:                                     # noqa: BLE001
            logger.warning(f"Defects for the history not read: {e}")
            return None
        out = []
        for i in found:
            f = i.fields
            links = []
            for link in getattr(f, "issuelinks", None) or []:
                other = getattr(link, "outwardIssue", None) or getattr(link, "inwardIssue", None)
                if other is not None:
                    links.append(other.key)
            category = getattr(getattr(f.status, "statusCategory", None), "key", "")
            out.append({"key": i.key, "summary": f.summary, "status": f.status.name,
                        "open": category != "done", "labels": list(f.labels or []),
                        "components": [c.name for c in (getattr(f, "components", None) or [])],
                        "created": getattr(f, "created", None),
                        "resolved": getattr(f, "resolutiondate", None),
                        "updated": getattr(f, "updated", None),
                        "resolution": getattr(getattr(f, "resolution", None), "name", None),
                        "priority": getattr(getattr(f, "priority", None), "name", None),
                        "links": links, "description": getattr(f, "description", None) or ""})
        return out

    def changelog(self, issue_key: str) -> list[dict] | None:
        """Every change to an issue, oldest first: [{"at" (ISO), "by":
        {"account_id", "name", "email"}, "items": [{"field", "from", "to"}]}].
        Paged, so a long history is read whole. None when the issue cannot be
        read (deleted, or no permission). Optional capability (Group B: R2,
        R5)."""
        out: list = []
        start = 0
        try:
            while True:
                page = self.client._get_json(f"issue/{issue_key}/changelog",
                                             params={"startAt": start, "maxResults": 100})
                values = page.get("values") or []
                for h in values:
                    a = h.get("author") or {}
                    out.append({"at": h.get("created"),
                                "by": {"account_id": a.get("accountId"),
                                       "name": a.get("displayName"),
                                       "email": a.get("emailAddress")},
                                "items": [{"field": i.get("field"),
                                           "from": i.get("fromString"),
                                           "to": i.get("toString")}
                                          for i in h.get("items") or []]})
                start += len(values)
                if page.get("isLast", True) or not values:
                    return out
        except Exception as e:                                     # noqa: BLE001
            logger.warning(f"Changelog of {issue_key} not read: {e}")
            return None

    def user_groups(self, account_id: str) -> list[str] | None:
        """The names of the groups a person is in; None when not readable.
        Optional capability (Group B: R5 approver groups)."""
        try:
            found = self.client._get_json("user/groups", params={"accountId": account_id})
            return [g.get("name") for g in found or [] if g.get("name")]
        except Exception as e:                                     # noqa: BLE001
            logger.warning(f"Groups of an account not read: {e}")
            return None

    def issue_state(self, issue_key: str) -> dict | None:
        """{"key", "type", "status", "category" (new/indeterminate/done),
        "resolution", "labels", "priority"} - None when the issue does not
        exist any more (deleted or moved). Optional capability (Group B: R4,
        D5)."""
        try:
            i = self.client.issue(issue_key, fields="issuetype,status,resolution,labels,priority")
        except Exception as e:                                     # noqa: BLE001
            if getattr(e, "status_code", None) in (404, 410):
                return None
            raise
        f = i.fields
        return {"key": i.key, "type": getattr(f.issuetype, "name", ""),
                "status": f.status.name,
                "category": getattr(getattr(f.status, "statusCategory", None), "key", ""),
                "resolution": getattr(getattr(f, "resolution", None), "name", None),
                "labels": list(f.labels or []),
                "priority": getattr(getattr(f, "priority", None), "name", None)}

    def set_fields(self, issue_key: str, fields: dict) -> None:
        """Set issue fields by their tracker names - {"priority": "High",
        "environment": "text"}; a field the issue's screen lacks is refused
        (the caller records it). Optional capability (Group B: D5)."""
        values = {}
        for name, value in fields.items():
            if name == "priority":
                values["priority"] = {"name": value}
            else:
                values[name] = value
        self.client.issue(issue_key, fields="summary").update(fields=values)

    def get_comments(self, issue_key: str) -> list:
        """Return the body text of every comment on an issue (oldest first).

        Used by the usage ledger (Agent 5) to aggregate [LLM-USAGE] entries
        posted by earlier agents. Returns [] on any failure — reading the
        ledger is best-effort.
        """
        try:
            issue = self.client.issue(issue_key, fields="comment")
            comments = getattr(issue.fields, "comment", None)
            if comments is None:
                return []
            return [getattr(c, "body", "") or "" for c in comments.comments]
        except Exception as e:
            logger.warning(f"Could not fetch comments for {issue_key}: {e}")
            return []

    def get_comments_dated(self, issue_key: str) -> list | None:
        """Every comment as {"at", "body"}, oldest first ("at": ISO time).
        Optional capability: the reports date the agents' stops and spend
        (RP20, RP21). None when the comments cannot be read."""
        try:
            issue = self.client.issue(issue_key, fields="comment")
            comments = getattr(issue.fields, "comment", None)
            if comments is None:
                return []
            return [{"at": getattr(c, "created", None), "body": getattr(c, "body", "") or ""}
                    for c in comments.comments]
        except Exception as e:                                     # noqa: BLE001
            logger.warning(f"Could not fetch dated comments for {issue_key}: {e}")
            return None

    def sprints_of(self, issue_keys) -> dict | None:
        """{issue key: [sprint names]} for these issues (the board's sprint
        field, found by its schema, not by a site-specific id). Optional
        capability: the traceability matrix's sprint filter (RP14). None
        when the tracker has no sprint field or cannot be read."""
        keys = [k for k in dict.fromkeys(issue_keys or []) if k]
        if not keys:
            return {}
        try:
            field = next((f["id"] for f in self.client.fields()
                          if (f.get("schema") or {}).get("custom")
                          == "com.pyxis.greenhopper.jira:gh-sprint"), None)
            if field is None:
                return None
            out: dict = {}
            for i in range(0, len(keys), 50):
                chunk = keys[i:i + 50]
                found = self.client.search_issues(
                    f"key in ({','.join(chunk)})", fields=field, maxResults=len(chunk))
                for issue in found:
                    value = getattr(issue.fields, field, None) or []
                    names = []
                    for sp in value:
                        name = getattr(sp, "name", None) or (sp.get("name")
                                                             if isinstance(sp, dict) else None)
                        if not name and isinstance(sp, str):
                            m = re.search(r"name=([^,\]]+)", sp)
                            name = m.group(1) if m else None
                        if name:
                            names.append(name)
                    out[issue.key] = names
            return out
        except Exception as e:                                     # noqa: BLE001
            logger.warning(f"Sprints of {len(keys)} issue(s) not read: {e}")
            return None

    def render_markdown(self, markdown: str) -> str:
        """Markdown -> the markup this client's comments render (Jira wiki).

        Optional tracker capability: a caller that authors Markdown asks the
        tracker to render it, and a tracker without the method receives the
        Markdown unchanged. Bodies other callers already write in wiki markup
        never pass through here.
        """
        from integrations.jira_markup import markdown_to_jira_wiki
        return markdown_to_jira_wiki(markdown)

    def add_comment(self, issue_key: str, body: str) -> str:
        """Post a comment on a Jira issue and return the comment URL.

        Used by Agent 5 (Reporter) to post test run summaries.

        Args:
            issue_key: e.g., "PROJ-123" (any Jira project key + number)
            body: Markdown body of the comment. Jira Cloud renders Markdown
                  reasonably well via the v3 API; for v2 APIs, headings and
                  some formatting may render literally.

        Returns:
            URL to the created comment, suitable for logs and the agent's return value.
        """
        comment = self.client.add_comment(issue_key, body)
        # Comment URL format: https://<site>/browse/<issue>?focusedCommentId=<id>
        comment_url = f"{self.url}/browse/{issue_key}?focusedCommentId={comment.id}"
        logger.info(f"Posted comment on {issue_key}: {comment_url}")
        return comment_url

    def transition_status(self, issue_key: str, status: str) -> bool:
        """Move an issue to a named status (board column). True if it moved.

        Jira exposes moves as *transitions*, not direct status writes, and the
        available transitions depend on the workflow and the issue's current
        state. We look up the transition whose target matches `status`.

        Never raises: a missing status, a workflow that forbids the move, or a
        permissions problem all return False. Board position is cosmetic - it
        must not fail a pipeline run that has already done real work.
        """
        try:
            issue = self.client.issue(issue_key, fields="status")
            current = getattr(issue.fields.status, "name", "")
            if current.strip().lower() == status.strip().lower():
                return True                       # already there
            for t in self.client.transitions(issue):
                target = (t.get("to") or {}).get("name", "")
                if target.strip().lower() == status.strip().lower():
                    self.client.transition_issue(issue, t["id"])
                    logger.info(f"{issue_key}: '{current}' -> '{target}'")
                    return True
            available = [(t.get("to") or {}).get("name") for t in self.client.transitions(issue)]
            logger.warning(
                f"{issue_key}: no transition to {status!r} from {current!r}. "
                f"Available: {available}. Leaving the card where it is."
            )
        except Exception as e:
            logger.warning(f"{issue_key}: could not transition to {status!r}: {e}")
        return False

    def _test_case_jql(self, story_key: str, kind: str) -> str:
        """Test cases linked to `story_key` by link kind, retired ones left out.

        `labels != X` in Jira skips issues with NO labels at all, so the
        `labels is EMPTY` half is what keeps unlabelled test cases in.
        """
        query = self._link_type(kind)["query"]
        return (f'{self._project_clause()} AND issuetype = "Test Case" '
                f'AND issue in linkedIssues("{story_key}", "{query}") '
                f'AND (labels is EMPTY OR labels != "{self.retired_label}")')

    def _search_test_cases(self, jql: str) -> list[dict]:
        issues = self.client.enhanced_search_issues(jql, maxResults=100)
        return [
            {"key": i.key,
             "summary": i.fields.summary,
             "description": i.fields.description or ""}
            for i in issues
        ]

    def get_linked_test_cases(self, story_key: str) -> list[dict]:
        """Test Cases this story OWNS, as plain dicts.

        Returns [{"key", "summary", "description"}, ...]. Only the ownership
        link counts: a test case this story merely impacts belongs to another
        story and is returned by `get_impacted_test_cases` instead.

        The JQL lives HERE, not in the agents: JQL is Jira-only, so a caller
        that builds its own query cannot be pointed at Xray, TestRail or Azure
        DevOps without editing the agent. Every tracker-specific detail belongs
        behind this adapter.
        """
        jql = self._test_case_jql(story_key, "owns")
        logger.info(f"Fetching test cases owned by {story_key}: {jql}")
        test_cases = self._search_test_cases(jql)
        logger.info(f"Found {len(test_cases)} test cases owned by {story_key}")
        return test_cases

    def get_impacted_test_cases(self, story_key: str,
                                include_retired: bool = False) -> list[dict]:
        """Test Cases this story IMPACTS (owned by other stories).

        With include_retired, retired ones are returned too and every dict
        carries "retired": bool.
        """
        if not include_retired:
            jql = self._test_case_jql(story_key, "impacts")
            logger.info(f"Fetching test cases impacted by {story_key}: {jql}")
            test_cases = self._search_test_cases(jql)
            logger.info(f"Found {len(test_cases)} test cases impacted by {story_key}")
            return test_cases
        query = self._link_type("impacts")["query"]
        jql = (f'{self._project_clause()} AND issuetype = "Test Case" '
               f'AND issue in linkedIssues("{story_key}", "{query}")')
        issues = self.client.enhanced_search_issues(
            jql, maxResults=100, fields="summary,description,labels")
        return [{"key": i.key, "summary": i.fields.summary,
                 "description": i.fields.description or "",
                 "retired": self.retired_label in (getattr(i.fields, "labels", None) or [])}
                for i in issues]

    def get_impacting_stories(self, test_case_key: str) -> list[str]:
        inverse = self._link_type("impacts")["inverse_query"]
        jql = (f'{self._project_clause()} AND issuetype = "Story" '
               f'AND issue in linkedIssues("{test_case_key}", "{inverse}") ORDER BY key ASC')
        try:
            return [i.key for i in self.client.enhanced_search_issues(
                jql, maxResults=100, fields="summary")]
        except Exception as e:
            logger.warning(f"Could not find stories impacting {test_case_key}: {e}")
            return []

    def count_linked_test_cases(self, story_key: str) -> int:
        """How many Test Case issues this story already OWNS.

        Agent 1 creates Test Cases in a LOOP and only adds `ai-processed`
        afterwards, so a crash mid-loop leaves cases created but the story
        unmarked - and the next run would create the whole set AGAIN. The same
        hole makes `--story` unsafe to run twice by hand.

        Existing owned Test Cases are the evidence that work already happened.
        Impacted ones are not: a change story that revises other stories'
        tests has done none of its own work yet.
        Returns 0 on any lookup failure so a Jira hiccup never blocks a run.
        """
        try:
            jql = self._test_case_jql(story_key, "owns")
            return len(self.client.enhanced_search_issues(jql, maxResults=100))
        except Exception as e:
            logger.warning(f"Could not count test cases for {story_key}: {e}")
            return 0

    def _owner_from_links(self, issuelinks) -> Optional[str]:
        """The owning Story (or, with the bug flow on, Bug - D3) among a test
        case's issue links, or None.

        Only the OWNERSHIP link names the owner. A test case can also carry
        `impacts` links from stories that revised it; following one of those
        would post the owner's report on the change story instead.

        create_test_case() puts the story on `outwardIssue`, so that side is
        checked first; an ownership link a person added from the story's side
        puts it on `inwardIssue`, which is checked second.
        """
        owns_name = self.link_types["owns"]["name"].lower()
        from core import bug_flow
        owners = {t.lower() for t in bug_flow.owner_types()}
        links = [l for l in issuelinks
                 if (getattr(l.type, "name", "") or "").lower() == owns_name]
        for side in ("outwardIssue", "inwardIssue"):
            for link in links:
                other = getattr(link, side, None)
                if other is None:
                    continue
                other_type = getattr(other.fields.issuetype, "name", "") or ""
                if other_type.lower() in owners:
                    return other.key
        return None

    def get_all_test_cases(self) -> list[dict]:
        """Every non-retired Test Case in the project, with its owner.

        Returns [{"key", "summary", "description", "owner"}, ...]; `owner` is
        the owning story's key, or None. Fetches every page of results.
        """
        jql = (f'{self._project_clause()} AND issuetype = "Test Case" '
               f'AND (labels is EMPTY OR labels != "{self.retired_label}") '
               f'ORDER BY key ASC')
        issues = self.client.enhanced_search_issues(
            jql, maxResults=False, fields="summary,description,issuelinks")
        out = [
            {"key": i.key,
             "summary": i.fields.summary,
             "description": i.fields.description or "",
             "owner": self._owner_from_links(getattr(i.fields, "issuelinks", []) or [])}
            for i in issues
        ]
        logger.info(f"Found {len(out)} test cases in project {self.project_key}")
        return out

    def get_parent_story_key(self, issue_key: str) -> Optional[str]:
        """Return the parent Story key for a Test Case, or None if not applicable.

        Used by Agent 5 (Reporter) to ensure run-summary comments land on the
        user-facing Story (e.g. PRJ-20) instead of the implementation-detail
        Test Case (e.g. PRJ-23) extracted from a feature branch name.

        Resolution logic:
          - If `issue_key` itself is a Story (or anything that's not a Test Case),
            return None — caller should keep the original key.
          - If `issue_key` is a Test Case, scan its issuelinks for the ownership
            link (`link_types.owns`) to a Story and return that Story's key.
            Links of any other type - `impacts` above all - are ignored.
          - If the test case has no Story-typed parent, return None and let the
            caller fall back. We never raise here — Agent 5 should still post
            *somewhere* even if link resolution fails.
        """
        try:
            issue = self.client.issue(issue_key, fields="issuetype,issuelinks")
        except Exception as e:
            logger.warning(f"Could not fetch {issue_key} for parent lookup: {e}")
            return None

        issue_type = getattr(issue.fields.issuetype, "name", "") or ""
        if issue_type.lower() != "test case":
            # Already a Story (or Bug, Task, etc.) — no walking needed.
            return None

        owner = self._owner_from_links(getattr(issue.fields, "issuelinks", []) or [])
        if owner:
            logger.info(f"Resolved test-case {issue_key} → parent story {owner}")
            return owner

        logger.info(
            f"{issue_key} is a Test Case but has no ownership link to a Story; "
            f"will comment on {issue_key} itself."
        )
        return None
    # ─────────────────────────────────────────────────────────────
    # Optional capabilities (P3: pipeline health, defects, spend)
    #
    # Not part of the Tracker Protocol: an adapter without them keeps every
    # existing behaviour, and the features that use them say once in the log
    # that they are off (integrations/tracker.py, OPTIONAL CAPABILITIES).
    # ─────────────────────────────────────────────────────────────

    def create_issue(self, issue_type: str, summary: str, description: str,
                     labels: Optional[list] = None) -> str:
        """Create an issue of any type in the project and return its key."""
        issue = self.client.create_issue(fields={
            "project": {"key": self.project_key},
            "summary": summary,
            "description": description,
            "issuetype": {"name": issue_type},
            "labels": self._scoped_labels(labels),
        })
        logger.info(f"Created {issue_type}: {issue.key} — {summary}")
        return issue.key

    def delete_closed_issue(self, issue_key: str, required_label: str | None = None) -> dict:
        """Delete one issue for good - only when it is in the done category
        (scripts/delete_issues.py). Returns {"key", "summary", "type",
        "deleted": bool, "reason"}; never deletes an open issue, never an
        issue with sub-tasks, and - when `required_label` is given - never
        one without that label (D10: a closed defect is history). Optional
        capability."""
        issue = self.client.issue(issue_key, fields="summary,status,issuetype,subtasks,labels")
        f = issue.fields
        out = {"key": issue.key, "summary": f.summary,
               "type": getattr(f.issuetype, "name", ""), "deleted": False, "reason": ""}
        category = getattr(getattr(f.status, "statusCategory", None), "key", "")
        if category != "done":
            out["reason"] = f"not closed (status {f.status.name})"
        elif getattr(f, "subtasks", None):
            out["reason"] = "has sub-tasks"
        elif required_label and required_label not in (getattr(f, "labels", None) or []):
            out["reason"] = f"no '{required_label}' label"
        else:
            issue.delete()
            out["deleted"] = True
        return out

    def delete_comment(self, issue_key: str, comment_id) -> bool:
        """Delete one comment of this issue for good (scripts/revert_issue_writes.py).
        False when the issue has no such comment - Jira answers 404 for a comment
        id of another issue, so a wrong id never deletes someone else's comment.
        Optional capability."""
        try:
            comment = self.client.comment(issue_key, str(comment_id))
        except Exception as e:                                     # noqa: BLE001
            if getattr(e, "status_code", None) == 404:
                return False
            raise
        comment.delete()
        return True

    def add_attachment(self, issue_key: str, path, name: Optional[str] = None) -> str:
        """Attach a file to the issue and return the wiki markup that shows it
        in a comment or description: an image inline (`!name|thumbnail!`),
        any other file as a link (`[^name]`). Optional capability (RP7, RP10);
        raises when the upload is refused - the caller decides."""
        from pathlib import Path as _Path
        p = _Path(path)
        name = name or p.name
        with p.open("rb") as fh:
            self.client.add_attachment(issue=issue_key, attachment=fh, filename=name)
        logger.info(f"Attached {name} to {issue_key}")
        image = p.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".svg")
        return f"!{name}|thumbnail!" if image else f"[^{name}]"

    def set_components(self, issue_key: str, components: list) -> None:
        """Replace the issue's Jira Components (by name) - a defect takes its
        owning story's. Components must exist in the project; the story's do."""
        self.client.issue(issue_key).update(
            fields={"components": [{"name": c} for c in components]})

    def set_property(self, issue_key: str, key: str, value) -> None:
        """Store a JSON value on an issue, out of sight of its comments
        (a Jira issue property: key <= 255 bytes, value <= 32 KB, any number
        per issue; needs edit permission on the issue)."""
        response = self.client.add_issue_property(issue_key, key, value)
        status = getattr(response, "status_code", 200)
        if status >= 400:
            raise RuntimeError(f"setting property {key} on {issue_key}: HTTP {status}")

    def get_property(self, issue_key: str, key: str) -> dict | list | str | int | float | bool | None:
        """The stored value as plain JSON (dict, list, str, number), or None
        when the issue has no such property.

        From the response's raw JSON, not the SDK's `.value`: the jira SDK turns
        an object value into a PropertyHolder - attributes, no .get() - so
        every reader that treats the value as the dict it stored failed or fell
        back silently. Agent 5's second report on a story (4 Nov 2026,
        PRJ-283) crashed on `'PropertyHolder' object has no attribute
        'get'` reading its own last-report fingerprint."""
        try:
            prop = self.client.issue_property(issue_key, key)
        except Exception as e:                                     # noqa: BLE001
            if getattr(e, "status_code", None) == 404:
                return None
            raise
        raw = getattr(prop, "raw", None)
        if isinstance(raw, dict) and "value" in raw:
            return raw["value"]
        return getattr(prop, "value", None)

    def properties(self, issue_key: str, prefix: str = "") -> dict:
        """Every property on the issue whose key starts with `prefix`, with its
        value - one request (GET issue?properties=*all), not one per key."""
        issue = self.client.issue(issue_key, fields="summary", properties="*all")
        found = (getattr(issue, "raw", None) or {}).get("properties") or {}
        return {k: v for k, v in found.items() if k.startswith(prefix)}

    def update_comment(self, issue_key: str, comment_ref: str, body: str) -> str:
        """Replace a comment's body. `comment_ref` is what add_comment returned
        (its URL) or the bare comment id.

        Watchers are not notified where the account may say so: Jira lets only
        a (project) administrator switch the notification off, so when that is
        refused the edit is made with the notification, and later edits go
        straight to it. Raises LookupError when the comment is gone (a person
        deleted it) - the caller posts it anew; any other refusal is raised as is."""
        m = re.search(r"focusedCommentId=(\d+)", str(comment_ref))
        comment_id = m.group(1) if m else str(comment_ref)
        try:
            comment = self.client.comment(issue_key, comment_id)
        except Exception as e:                                     # noqa: BLE001
            if getattr(e, "status_code", None) == 404:
                raise LookupError(f"comment {comment_id} on {issue_key} is gone") from e
            raise
        quiet = not getattr(self, "_edits_notify", False)
        try:
            comment.update(body=body, notify=not quiet)
        except Exception as e:                                     # noqa: BLE001
            if not quiet or getattr(e, "status_code", None) not in (400, 401, 403):
                raise
            logger.info("Editing a comment without notifying needs an administrator - "
                        "editing with the notification (%s).", e)
            self._edits_notify = True
            comment.update(body=body, notify=True)
        return f"{self.url}/browse/{issue_key}?focusedCommentId={comment_id}"

    # The jira SDK has no public call that lists property KEYS without fetching
    # every value, nor one that deletes a property, so these two use its
    # request helpers (_get_json, _get_url, _session). A unit test
    # (test_the_jira_sdk_still_offers_what_the_property_calls_use) fails on an
    # SDK upgrade that drops them, rather than a nightly run discovering it.
    def property_keys(self, issue_key: str) -> list:
        """Every property key on the issue (one request, keys only)."""
        data = self.client._get_json(f"issue/{issue_key}/properties")
        return [k.get("key", "") for k in (data or {}).get("keys", []) if k.get("key")]

    def delete_property(self, issue_key: str, key: str) -> None:
        """Remove a property; one already gone is not an error."""
        url = self.client._get_url(f"issue/{issue_key}/properties/{key}")
        try:
            response = self.client._session.delete(url)
        except Exception as e:                                     # noqa: BLE001
            if getattr(e, "status_code", None) == 404:
                return
            raise
        status = getattr(response, "status_code", 204)
        if status >= 400 and status != 404:
            raise RuntimeError(f"deleting property {key} on {issue_key}: HTTP {status}")

    def setup_facts(self) -> dict:
        """Optional capability (scripts/setup.py, P2-16): the issue types this
        project offers and the link types the site has - names only."""
        project = self.client.project(self.project_key)
        return {"issue_types": [t.name for t in getattr(project, "issueTypes", []) or []],
                "link_types": [t.name for t in self.client.issue_link_types()]}

    def check_access(self) -> dict:
        """Prove the credentials work: who they belong to. Raises when refused."""
        me = self.client.myself() or {}
        return {"ok": True, "who": me.get("displayName") or me.get("accountId") or "?"}
