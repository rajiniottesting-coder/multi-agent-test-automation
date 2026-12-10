"""Tracker abstraction — the pipeline's contract with an issue tracker.

WHY THIS EXISTS
---------------
The agents need twenty-three operations from a tracker: read a story, find work,
create and update a test case, read the test cases a story owns and the ones
it impacts (and the reverse), list every test case, link and unlink issues, create a story,
create and read review sub-tasks, render and rewrite test case text, and move state
markers (labels/comments) around. Nothing more.

Every one of those exists in Jira, Xray, TestRail, Azure DevOps and Linear —
under different names, with different query languages. Depending on
`JiraClient` directly meant a different client's deployment needed edits in
five agent files. Depending on this Protocol means it needs one new adapter.

WHAT BELONGS BEHIND AN ADAPTER
------------------------------
Anything tracker-shaped: JQL and other query languages, issue types, link
types, field names, pagination, auth. If an agent can name it, the abstraction
has leaked.

WHAT THE AGENTS MAY ASSUME
--------------------------
Only what is in `Tracker` below, and that stories/test cases come back as plain
dicts with the keys documented on each method. No tracker objects escape the
adapter.

ADDING A TRACKER
----------------
1. Write a class implementing `Tracker` (no inheritance needed — this is a
   structural Protocol, so a class matching the shape simply *is* a Tracker).
2. Register it: `register_adapter("<name>", factory, required_env=[...],
   optional_env=[...], issue_url=(variable, template))`, in a module of the
   PROJECT that config.yaml names (`tracker.adapter_module`: a path from the
   project root or a dotted name - integrations/project_adapters.py). The
   framework imports it before any lookup, so a project consuming a release
   or the container image adds a tracker without editing the framework.
3. Set `tracker.type` in config.yaml.
4. The variables it declares reach every job by their names
   (.github/actions/tracker-settings, scripts/tracker_settings.py) and the
   setup check asks for them: no workflow names a tracker's settings.
5. If the tracker's issue ids are not PROJ-123, set `tracker.key_pattern` in
   config.yaml (key_pattern() below): branch names, scenario markers, coverage
   maps, reports and scripts all read keys through key_regex().

Nothing in agents/, core/ or the workflows changes.

TEXT IS MARKDOWN
----------------
The framework writes every text it stores in a tracker - comments, issue
descriptions, the Impact Review table, the JSON data blocks it reads back - as
Markdown (pipe tables, ```json fences), and turns it into the tracker's own
markup only through `tracker_text()` / `add_markdown_comment()`, which call the
adapter's `render_markdown`. A tracker that takes Markdown needs no
`render_markdown`. Nothing outside the adapter writes a tracker's markup
(Jira's `{code}`, `||` table headers, `h3.`); tests/unit/test_tracker_abstraction.py
fails the build if something does.

Reading back, the framework accepts Markdown and the forms the built-in Jira
adapter returns (wiki tables and `{code}` blocks - core/json_block.py,
core/impact_review.py). An adapter whose tracker returns another format (HTML,
a rich-text document) converts it to Markdown or plain text in its reads
(get_story, get_comments, get_subtasks): the framework never parses HTML.

A NOTE ON LABELS
----------------
The pipeline's state machine is labels (`ai-ready` -> `ai-processed` -> ...).
Jira has them natively. A tracker without labels (TestRail) should implement
`add_label`/`remove_label`/`get_labels` over whatever it does have — a custom
field, a tag list, a status. The agents only require that a marker can be set,
cleared and read back; they never assume it is literally a Jira label.

OPTIONAL CAPABILITIES
---------------------
Some features need more than the Protocol, and an adapter may not offer it.
They are looked up with `capability(tracker, name)`; without one, the feature
that needs it is off and says so once in the log - nothing else changes, and
an adapter written before them stays valid.

    render_markdown(markdown) -> str          comment markup (add_markdown_comment)
    create_issue(issue_type, summary, description, labels=None) -> key
                                              pipeline health issue, defects
    set_property(issue_key, key, value)       hidden JSON values on an issue:
    get_property(issue_key, key) -> value     flaky-test records, the day's
    property_keys(issue_key) -> [key]         spend, a story's model-cost
    delete_property(issue_key, key)           ledger (append-only keys, so two
    properties(issue_key, prefix) -> {k: v}   runs never overwrite each other);
                                              `properties` reads them in one call
    update_comment(issue_key, ref, body)      edit a comment in place, without
                                              notifying where allowed (`ref` = what
                                              add_comment returned); LookupError
                                              when it is gone: the cost comment
    check_access() -> {"ok", "who"}           the credential check
    set_components(issue_key, components)     replace an issue's components:
                                              a defect takes its story's
    issues_for_report(issue_type, open_only=True, labels=None) -> [dict]
                                              issues of one type for the reports
                                              (scripts/build_site.py): open
                                              defects, whoever raised them
    changelog(issue_key) -> [{"at","by","items"}] | None
                                              every change, oldest first
                                              (Group B: R2 story edits, R5 who
                                              approved)
    user_groups(account_id) -> [name] | None  (R5 approver groups)
    issue_state(issue_key) -> dict | None     status, category, resolution;
                                              None when deleted (R4)
    set_fields(issue_key, {"priority": ..., "environment": ...})
                                              (D5)
    defects_for_history(issue_type, updated_since=None, open_only=False)
        -> [dict] | None                      every defect, or those changed
                                              since, for the defect history
                                              (core/defect_ledger.py, D7)
    get_active_sprint() -> {"id","name","start","end"}
                                              the sprint the PDF summary covers
    get_comments_dated(issue_key) -> [{"at","body"}] | None
                                              comments with their time: the
                                              reports date stops and spend
    sprints_of([issue_key]) -> {key: [sprint name]} | None
                                              the traceability sprint filter
    delete_closed_issue(issue_key, required_label=None)
        -> {"key","summary","type","deleted","reason"}
                                              delete one CLOSED issue for good,
                                              only with `required_label` when
                                              given (scripts/delete_issues.py)
    setup_facts() -> {"issue_types": [name], "link_types": [name]}
                                              what the project offers, checked
                                              against the config (scripts/setup.py)
    delete_comment(issue_key, comment_id) -> bool
                                              delete one comment of THIS issue;
                                              False when it has no such comment
                                              (scripts/revert_issue_writes.py)
    add_attachment(issue_key, path, name=None) -> markup
                                              attach a file; the markup shows it
                                              in a comment (the sprint summary's
                                              PDF, Agent 5's trend chart)

A link to an issue in a browser is built without a connection, by
issue_url(key): add the adapter's base-URL variable and template to
_ISSUE_URLS.
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any, Optional, Protocol, runtime_checkable

logger = logging.getLogger(__name__)


@runtime_checkable
class Tracker(Protocol):
    """The complete set of tracker operations the pipeline uses.

    SIGNATURES ARE THE CONTRACT, not just the names. These were derived from
    the real call sites in agents/ - a new adapter must match them exactly,
    parameter names included, because some call sites use keyword arguments.
    `tests/unit/test_tracker_abstraction.py` compares this Protocol against
    every registered adapter and fails the build on any drift.
    """

    # ── identity ─────────────────────────────────────────────
    @property
    def project_key(self) -> str:
        """Project/board identifier, used in branch names and logs."""
        ...

    # ── reading work ─────────────────────────────────────────
    def get_story(self, issue_key: str) -> dict:
        """One story as {"key", "summary", "description", "labels", "components"}."""
        ...

    def find_stories_to_process(self, selection_config: dict,
                                max_results: int = 5,
                                sprint_override: Optional[str] = None) -> list[dict]:
        """Stories matching a selection rule from config.yaml.

        `selection_config` carries issue_type / required_labels /
        excluded_labels / allowed_statuses / sprint. Translating that into a
        query is the adapter's job - the agents never build one.
        """
        ...

    def get_parent_story_key(self, issue_key: str) -> Optional[str]:
        """Parent story of a test case, or None if `issue_key` is a story."""
        ...

    # ── test cases ───────────────────────────────────────────
    def create_test_case(self, test_case: Any, parent_story_key: str,
                         components: list[str] | None = None) -> Any:
        """Create a test case and link it to the parent story.

        `components` (optional): the story's components, to carry over to the
        test case. An adapter whose tool has no such concept ignores it; agents
        pass it only when the story has components.

        NOTE the argument ORDER: test_case first. agent1_analyst calls this as
        `create_test_case(tc, parent_story_key=story_id)` - a keyword - so both
        the order AND the name `parent_story_key` are part of the contract.
        """
        ...

    def get_linked_test_cases(self, story_key: str) -> list[dict]:
        """The test cases this story OWNS, as [{"key", "summary", "description"}, ...].

        Only the ownership link counts (`link_types.owns`), and retired test
        cases (`retired_label`) are left out. A test case another story merely
        impacts is not returned here - see `get_impacted_test_cases`.
        """
        ...

    def count_linked_test_cases(self, story_key: str) -> int:
        """How many test cases this story owns (same filter as
        `get_linked_test_cases`). Must return 0 on lookup failure so a
        tracker outage never blocks the pipeline."""
        ...

    def get_all_test_cases(self) -> list[dict]:
        """Every non-retired test case in the project, as
        [{"key", "summary", "description", "owner"}, ...] where `owner` is the
        owning story's key or None. Used by the marker backfill and by
        Agent 0's whole-suite analysis."""
        ...

    def get_impacted_test_cases(self, story_key: str,
                                include_retired: bool = False) -> list[dict]:
        """The test cases this story IMPACTS - owned by other stories, revised
        by this one (`link_types.impacts`). Same dict shape as
        `get_linked_test_cases`. Retired test cases are left out unless
        `include_retired`; then every dict also carries "retired": bool
        (Agent 2 needs them to remove the retired scenarios)."""
        ...

    def get_impacting_stories(self, test_case_key: str) -> list[str]:
        """Keys of the stories whose Impacts link points at this test case -
        the reverse of get_impacted_test_cases. Agent 0's in-flight guard (D4)
        uses it to find another open change to the same test."""
        ...

    def update_test_case(self, issue_key: str, test_case: Any) -> None:
        """Rewrite an existing test case's summary and description, formatted
        exactly as `create_test_case` formats them, so the scenario marker's
        hash stays comparable. Links and labels are untouched."""
        ...

    # ── links ────────────────────────────────────────────────
    def link_issues(self, from_key: str, to_key: str, kind: str) -> None:
        """Create a link reading `from_key <kind> to_key`.

        `kind` is a pipeline concept, never a tracker link name:
          "owns"    - story `from_key` owns test case `to_key`
          "impacts" - story `from_key` changed `to_key` (a test case, or the
                      story that owns it)
          "defect_of"    - defect `from_key` is about test case `to_key`
          "defect_story" - defect `from_key` concerns story `to_key`
        The adapter maps the kind to its configured link type and direction.
        Idempotent: an existing identical link is left alone.
        """
        ...

    def unlink_issues(self, from_key: str, to_key: str, kind: str) -> None:
        """Remove the `kind` link between the two issues. No-op if absent."""
        ...

    def create_story(self, summary: str, description: str,
                     components: list[str], labels: list[str]) -> str:
        """Create a story and return its key. Used for maintenance work that
        no requirement story stands behind."""
        ...

    # ── review sub-tasks ─────────────────────────────────────
    def create_subtask(self, parent_key: str, summary: str, description: str) -> str:
        """Create a sub-task under `parent_key` (the Impact Review) and return
        its key. Its type comes from agents.agent0_impact.review.issue_type."""
        ...

    def get_subtasks(self, parent_key: str) -> list[dict]:
        """Sub-tasks of an issue as [{"key", "summary", "status",
        "description"}, ...], oldest first."""
        ...

    def set_description(self, issue_key: str, description: str,
                        summary: Optional[str] = None) -> None:
        """Replace an issue's description, and its summary when given.
        Used to restore a test case's earlier text verbatim (C7)."""
        ...

    def render_test_case(self, test_case: Any) -> dict:
        """{"summary", "description"} exactly as create_test_case and
        update_test_case would store them - so a caller can hash the new text
        BEFORE writing it (snapshots, re-run skips)."""
        ...

    # ── state markers ────────────────────────────────────────
    def add_label(self, issue_key: str, label: str) -> None: ...
    def remove_label(self, issue_key: str, label: str) -> None: ...

    # ── board position ───────────────────────────────────────
    def transition_status(self, issue_key: str, status: str) -> bool:
        """Move an issue to `status` (a board column). True if it moved.

        Board columns are STATUSES, not labels - a label marks pipeline state,
        a status is where the card sits. Both matter: labels drive the agents,
        statuses tell a human at a glance what is happening.

        MUST return False rather than raise when the status does not exist or
        the transition is not permitted. Board hygiene is cosmetic; it must
        never fail a pipeline run. Adapters for trackers without a workflow
        (a flat task list) may return False always.
        """
        ...

    # ── audit trail ──────────────────────────────────────────
    def add_comment(self, issue_key: str, body: str) -> str:
        """Post a comment. Returns a URL/identifier for it where available."""
        ...

    def get_comments(self, issue_key: str) -> list:
        """All comment bodies on the issue."""
        ...


def capability(tracker, name: str):
    """The tracker's optional operation `name` (see OPTIONAL CAPABILITIES), or
    None when the adapter does not offer it."""
    fn = getattr(tracker, name, None) if tracker is not None else None
    return fn if callable(fn) else None


def tracker_text(tracker, markdown: str) -> str:
    """Framework text, written in Markdown, in the tracker's own markup: the
    adapter's `render_markdown` when it has one, else the Markdown as is (a
    tracker that renders Markdown itself). A renderer that fails or returns
    something other than text leaves the Markdown unchanged - a comment in the
    wrong markup is better than none. Not redacted: use add_markdown_comment
    for notices that may quote an error."""
    render = capability(tracker, "render_markdown")
    if render is None:
        return markdown
    try:
        rendered = render(markdown)
    except Exception:                                              # noqa: BLE001
        return markdown
    return rendered if isinstance(rendered, str) else markdown


def add_markdown_comment(tracker, issue_key: str, markdown: str) -> str:
    """Post a comment written in Markdown, in the tracker's own comment markup.

    11 Nov 2026: the agents' notices - a refused story, a wait, a hold, a
    coverage gap - were written in Markdown and posted as they were, so Jira
    (wiki markup) showed `**KEY**` and backticks literally, and a quoted step
    pattern turned into a broken image. Every Markdown comment goes through
    here; a tracker without `render_markdown` receives the Markdown as is.
    A body written in the tracker's own markup is posted with add_comment.

    The text is redacted first (core.redaction): a notice can quote a gate
    error or an exception, which can quote what it was given."""
    from core.redaction import redact
    return tracker.add_comment(issue_key, tracker_text(tracker, redact(markdown)))


# ─────────────────────────────────────────────────────────────
# Factory
# ─────────────────────────────────────────────────────────────

def _jira_adapter():
    from integrations.jira_client import JiraClient
    return JiraClient()


# name -> zero-arg callable returning a Tracker. Imports are deferred so an
# unused adapter's dependency never has to be installed.
_ADAPTERS: dict[str, Any] = {
    "jira": _jira_adapter,
}

def _project_adapter() -> str:
    """The project's own adapter module (`tracker.adapter_module`), imported
    once before any lookup; "" or why it did not load
    (integrations/project_adapters.py)."""
    from integrations import project_adapters
    return project_adapters.ensure("tracker")


_cached: dict[str, Tracker] = {}

# How each tracker shows one issue in a browser, built from its environment
# alone - no connection, so a test run can link its report to the tracker
# (core/allure_labels.py) without credentials. name -> (env var, template).
_ISSUE_URLS: dict[str, tuple[str, str]] = {
    "jira": ("JIRA_URL", "{base}/browse/{key}"),
}


def issue_url(key: str, tracker_type: Optional[str] = None) -> Optional[str]:
    """The browser link of issue `key`, or None when it cannot be built (no
    key, an unknown tracker, or its base URL not set). Never raises."""
    _project_adapter()
    try:
        kind = (tracker_type or _configured_type()).strip().lower()
        env, template = _ISSUE_URLS.get(kind, (None, None))
        base = (os.getenv(env) or "").rstrip("/") if env else ""
        if not key or not base:
            return None
        return template.format(base=base, key=key)
    except Exception:                                              # noqa: BLE001
        return None


def get_tracker(tracker_type: Optional[str] = None, *, fresh: bool = False) -> Tracker:
    """Return the configured tracker.

    Reads `tracker.type` from config.yaml, defaulting to "jira" so existing
    deployments keep working with no config change.

    Instances are cached per type: agents call this in several places and each
    adapter may hold a connection. Pass `fresh=True` to bypass the cache (used
    by tests).
    """
    if tracker_type is None:
        tracker_type = _configured_type()
    tracker_type = tracker_type.strip().lower()

    if not fresh and tracker_type in _cached:
        return _cached[tracker_type]

    why = _project_adapter()
    if tracker_type not in _ADAPTERS:
        raise ValueError(
            f"Unknown tracker type {tracker_type!r}. "
            f"Available: {', '.join(sorted(_ADAPTERS))}. "
            + (f"{why}. " if why else "")
            + "Write an adapter for the Tracker Protocol (integrations/tracker.py) and "
              "name its module in config.yaml tracker.adapter_module "
              "(docs/REUSE_FOR_NEW_PROJECT.md)."
        )

    instance = _ADAPTERS[tracker_type]()
    if not fresh:
        _cached[tracker_type] = instance
    logger.debug(f"Tracker adapter: {tracker_type}")
    return instance


def _type_from_text(text: str, section: str) -> str:
    """`<section>.type` read from YAML text without a parser: the first
    child key level of a top-level `<section>:` block."""
    child = None
    inside = False
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        if indent == 0:
            if inside:
                return ""
            inside = line.split("#")[0].strip() == f"{section}:"
            continue
        if inside:
            child = indent if child is None else child
            m = re.match(r"type:[ \t]*[\"']?([\w-]+)", line.strip())
            if indent == child and m:
                return m.group(1)
    return ""


def _configured_type() -> str:
    """`tracker.type` from config.yaml, or "jira". Also before the
    dependencies are installed (no YAML parser yet: a CI step handing the job
    the tracker's settings, scripts/tracker_settings.py), when the line is
    read as text - else such a step would take the default tracker."""
    try:
        from config.paths import CONFIG_YAML
    except Exception:                      # noqa: BLE001
        return "jira"
    try:
        from core import yaml_io
        data = yaml_io.load_file(CONFIG_YAML) or {}
        return (data.get("tracker") or {}).get("type", "jira")
    except ImportError:
        try:
            text = open(CONFIG_YAML, encoding="utf-8").read()
        except OSError:
            return "jira"
        return _type_from_text(text, "tracker") or "jira"
    except Exception:                      # missing/rewritten config -> default
        return "jira"


# ─────────────────────────────────────────────────────────────
# Link and label settings shared by every adapter
# ─────────────────────────────────────────────────────────────

LINK_KINDS = ("owns", "impacts", "defect_of", "defect_story")

# Used when config.yaml has no `tracker.link_types` block, so an existing
# deployment keeps today's behaviour: every test case is owned through the
# link type it has always been created with.
_DEFAULT_LINK_TYPES: dict[str, dict] = {
    "owns": {"name": "Relates", "query": "relates to",
             "inverse_query": "relates to", "from_field": "outwardIssue"},
    "impacts": {"name": "Impacts", "query": "impacts",
                "inverse_query": "is impacted by", "from_field": "inwardIssue"},
    # A defect the triage raised (core/defects.py) and the test case whose
    # test fails: "<defect> blocks <test case>", so the test case reads
    # "is blocked by <defect>".
    "defect_of": {"name": "Blocks", "query": "blocks",
                  "inverse_query": "is blocked by", "from_field": "inwardIssue"},
    # ... and the story that owns the test: the story shows the defect.
    "defect_story": {"name": "Relates", "query": "relates to",
                     "inverse_query": "relates to", "from_field": "inwardIssue"},
}
_DEFAULT_RETIRED_LABEL = "ai-retired"


# One tracker request may take this long before it fails (and the client's own
# retries, with backoff, try it again). Without it a hung connection held the
# job until the workflow's own timeout.
_DEFAULT_REQUEST_TIMEOUT_S = 60.0


# The shape of an issue key in the tracker (P1-8). Branch names (auto/<KEY>-...),
# the `# JIRA: <KEY>` scenario markers, coverage maps, Impact Reviews, reports
# and the maintenance scripts all find keys with key_regex(), never with a
# regex of their own, so a tracker whose ids look different (`#12`, `12345`,
# `ENG-7`) is one setting: tracker.key_pattern in config.yaml.
DEFAULT_KEY_PATTERN = r"[A-Z][A-Z0-9_]*-\d+"
_KEY_EDGE = r"A-Za-z0-9_"


def key_pattern() -> str:
    """The configured issue-key pattern (tracker.key_pattern), else the
    default PROJ-123 shape. A pattern that does not compile, has a capturing
    group or matches an empty string falls back to the default, with one
    warning - a broken setting must not stop every agent."""
    raw = None
    try:
        from core import yaml_io
        from config.paths import CONFIG_YAML
        raw = (((yaml_io.load_file(CONFIG_YAML) or {}).get("tracker") or {})
               .get("key_pattern"))
    except Exception:                                              # noqa: BLE001
        raw = None
    if not raw:
        return DEFAULT_KEY_PATTERN
    try:
        compiled = re.compile(str(raw))
        if compiled.groups or compiled.fullmatch(""):
            raise ValueError("it must have no capturing group and match no empty text")
    except (re.error, ValueError) as e:
        _warn_key_pattern(str(raw), str(e))
        return DEFAULT_KEY_PATTERN
    return str(raw)


_WARNED_KEY_PATTERNS: set = set()


def _warn_key_pattern(raw: str, why: str) -> None:
    if raw not in _WARNED_KEY_PATTERNS:
        _WARNED_KEY_PATTERNS.add(raw)
        logging.getLogger(__name__).warning(
            "tracker.key_pattern %r is not usable (%s); using %s", raw, why, DEFAULT_KEY_PATTERN)


# The label of the scenario marker (`# <LABEL>: <KEY> (hash: ...)`) that ties
# a scenario to its test case. JIRA is the default and what every marker
# written so far carries; another tracker sets tracker.marker_label (letters,
# digits, _ or -). Markers are always READ with either label, so a suite
# keeps its existing markers when the label changes.
DEFAULT_MARKER_LABEL = "JIRA"
_LABEL_SHAPE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,19}$")


def marker_label() -> str:
    """The label new scenario markers are written with (tracker.marker_label)."""
    raw = None
    try:
        from core import yaml_io
        from config.paths import CONFIG_YAML
        raw = (((yaml_io.load_file(CONFIG_YAML) or {}).get("tracker") or {})
               .get("marker_label"))
    except Exception:                                              # noqa: BLE001
        raw = None
    raw = str(raw or "").strip()
    return raw if _LABEL_SHAPE.match(raw) else DEFAULT_MARKER_LABEL


def marker_label_pattern() -> str:
    """A regex alternation (no capturing group) that matches the configured
    label and the default one."""
    labels = dict.fromkeys([marker_label(), DEFAULT_MARKER_LABEL])
    return "(?:" + "|".join(re.escape(x) for x in labels) + ")"


def key_regex(whole: bool = False) -> "re.Pattern":
    """A compiled regex for one issue key, its text in group 1.

    whole=False finds a key inside text, not glued to letters or digits
    (`auto/PROJ-5-login` -> PROJ-5); whole=True matches a value that IS a
    key and nothing else."""
    pattern = key_pattern()
    if whole:
        return re.compile(rf"^({pattern})$")
    return re.compile(rf"(?<![{_KEY_EDGE}])({pattern})(?![{_KEY_EDGE}])")


def require_key(value: str, what: str = "--story") -> str:
    """`value` as an issue key of the tracker's shape (as typed, else in
    upper case); ValueError otherwise. A story picked by hand reaches branch
    names, tracker queries and comments, so it must be a key and nothing more."""
    text = (value or "").strip()
    whole = key_regex(whole=True)
    for candidate in (text, text.upper()):
        if whole.match(candidate):
            return candidate
    raise ValueError(f"{what} {value!r} is not an issue key of this tracker "
                     f"(tracker.key_pattern: {key_pattern()})")


def tracker_settings() -> dict:
    """`tracker.link_types` and `tracker.retired_label` from config.yaml,
    merged over the defaults above. Never raises.

    Returns {"link_types": {kind: {...}}, "retired_label": str,
    "request_timeout_s": float, "scope": {"labels": [...], "excluded_labels": [...]}}.
    """
    raw: dict = {}
    try:
        from core import yaml_io
        from config.paths import CONFIG_YAML
        data = yaml_io.load_file(CONFIG_YAML) or {}
        raw = data.get("tracker") or {}
    except Exception:                      # missing/rewritten config -> defaults
        raw = {}
    configured = raw.get("link_types") or {}
    link_types = {}
    for kind in LINK_KINDS:
        merged = dict(_DEFAULT_LINK_TYPES[kind])
        merged.update(configured.get(kind) or {})
        link_types[kind] = merged
    try:
        timeout = float(raw.get("request_timeout_s") or _DEFAULT_REQUEST_TIMEOUT_S)
    except (TypeError, ValueError):
        timeout = _DEFAULT_REQUEST_TIMEOUT_S
    scope = raw.get("scope") or {}
    return {
        "link_types": link_types,
        "retired_label": raw.get("retired_label") or _DEFAULT_RETIRED_LABEL,
        "request_timeout_s": timeout,
        # This project's slice of the tracker (P0-4): several projects can
        # share one tracker project, each owning the issues that carry its
        # labels. Every search is narrowed to it and every issue the agents
        # create carries `labels`; `excluded_labels` keeps other projects'
        # issues out of a project that has no label of its own.
        "scope": {"labels": [str(x) for x in scope.get("labels") or []],
                  "excluded_labels": [str(x) for x in scope.get("excluded_labels") or []]},
    }


# The variables each built-in adapter reads; a registered one names its own.
_REQUIRED_ENV: dict[str, list] = {
    "jira": ["JIRA_URL", "JIRA_EMAIL", "JIRA_API_TOKEN", "JIRA_PROJECT_KEY"]}
# Variables the adapter reads when they are set (a feature that needs one
# says so when it is missing).
_OPTIONAL_ENV: dict[str, list] = {"jira": ["JIRA_BOARD_ID"]}


def required_env(tracker_type: Optional[str] = None) -> list:
    """The variables the configured tracker adapter needs (empty when it
    declared none)."""
    _project_adapter()
    return list(_REQUIRED_ENV.get((tracker_type or _configured_type()).strip().lower(), []))


def optional_env(tracker_type: Optional[str] = None) -> list:
    """The variables the configured tracker adapter reads when they are set."""
    _project_adapter()
    return list(_OPTIONAL_ENV.get((tracker_type or _configured_type()).strip().lower(), []))


def register_adapter(name: str, factory, required_env: Optional[list] = None,
                     issue_url: Optional[tuple] = None,
                     optional_env: Optional[list] = None) -> None:
    """Register a tracker adapter at runtime.

    For a client shipping their own adapter without editing this file.
    `required_env`: the variables the adapter reads, checked by every agent
    before it starts. `optional_env`: the ones it reads when set. Together
    they are what a CI job hands the agents (scripts/tracker_settings.py), so
    a new tracker's settings reach them without editing a workflow.
    `issue_url`: (base-URL variable, link template with {base} and {key}) for
    issue_url().
    """
    key = name.strip().lower()
    _ADAPTERS[key] = factory
    if required_env is not None:
        _REQUIRED_ENV[key] = list(required_env)
    if optional_env is not None:
        _OPTIONAL_ENV[key] = list(optional_env)
    if issue_url is not None:
        _ISSUE_URLS[key] = tuple(issue_url)

def registered_types() -> list[str]:
    """Names of the tracker adapters that can be constructed by name (E2)."""
    _project_adapter()
    return sorted(_ADAPTERS)


def configured_type() -> str:
    """The tracker type this deployment is configured for (E2)."""
    return _configured_type()
