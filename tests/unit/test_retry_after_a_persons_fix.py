"""A refused story runs again by itself once a person's fix is merged to main.

A refusal a person fixes on main - a method added to a reserved page object, a
page or element added to the inventory - left the story skipped on every scan
until someone ran Agent 2 by key: the story's text had not changed, and nothing
linked the person's pull request to the story. Worse, a fix branch named after
the story moved it to Done on merge, though none of its tests existed.

core/blocked.py now records where the fix lives (`remedy:` on the blocked
comment's first line, a digest of NAMES on main); the scan runs the story again
once that differs (agents/agent2_coder.py `_refused_before`); a story branch
that is not Agent 2's moves the story to Done only when it changes one of the
story's scenarios (scripts/close_merged_story.py).

Generic names only; no network, no model.
"""
import os

for v in ("OPENAI_API_KEY", "JIRA_URL", "JIRA_EMAIL", "JIRA_API_TOKEN",
          "JIRA_PROJECT_KEY", "GITHUB_TOKEN", "GITHUB_REPO"):
    os.environ.setdefault(v, "stub")

import sys
import textwrap
from pathlib import Path

import pytest

from core import blocked

ROOT = Path(__file__).resolve().parents[2]


def _reserved_err(method="read_status", path="pages/widget_page.py"):
    return (f"Method resolution error in 'tests/step_defs/test_widgets.py': line 9 calls "
            f"`widget_page.{method}()`, but `WidgetPage` does not define `{method}`. "
            f"`{path}` is a RESERVED file - Agent 2 must not modify it.")


_ELEMENT_ERR = ("Selector inventory error in 'pages/x_page.py': class XPage calls "
                "self.sel('gone_key'), but 'gone_key' is not an element on inventory page "
                "'widgets', nor on any other page in the inventory.")

PAGE = textwrap.dedent('''\
    class WidgetPage:
        def open_widgets(self):
            return self.sel("a")
    ''')

INVENTORY = {"pages": {"widgets": {"url": "/w", "elements": {"status": "#s", "list": "ul"}}}}


class Tracker:
    def __init__(self):
        self.comments = []

    def get_comments(self, key):
        return list(self.comments)

    def add_comment(self, key, body):
        self.comments.append(body)


# ─────────────────────────────────────────────────────────────
# Where the fix lives, by cause
# ─────────────────────────────────────────────────────────────
def test_each_cause_names_the_part_of_main_its_fix_changes():
    assert blocked.remedy_specs([_reserved_err(), _reserved_err("b_two")]) == \
        ["methods:pages/widget_page.py"]
    assert blocked.remedy_specs([_ELEMENT_ERR, _reserved_err()]) == ["inventory:widgets"], \
        "a missing element: only its page"
    missing_page = ("Selector inventory error in 'pages/g_page.py': class GPage sets "
                    "INVENTORY_PAGE = 'gadgets', which is not a page in the app inventory.")
    assert blocked.remedy_specs([missing_page]) == ["inventory-pages"], "a missing page: the pages"
    assert blocked.remedy_specs(["Action step error in 'f.feature': x"]) == ["inventory"]
    assert blocked.remedy_specs(["Step fidelity error in 't.py': x"]) == ["inventory"]
    assert blocked.remedy_specs(["Skipped: AB-2 -- the badge is not in the app inventory"]) == \
        ["inventory"]
    assert blocked.remedy_specs(["a rule the test case asks for"]) == [], \
        "a reworded test case is the fix: the input fingerprint covers it"


def test_a_method_added_changes_the_digest_and_an_edited_body_does_not(tmp_path):
    (tmp_path / "pages").mkdir()
    page = tmp_path / "pages" / "widget_page.py"
    page.write_text(PAGE, encoding="utf-8")
    spec = "methods:pages/widget_page.py"
    before = blocked.remedy_digest(spec, tmp_path)
    page.write_text(PAGE.replace('"a"', '"b"'), encoding="utf-8")
    assert blocked.remedy_digest(spec, tmp_path) == before, "a body edit is no fix"
    page.write_text(PAGE + "\n    def read_status(self):\n        return 1\n", encoding="utf-8")
    assert blocked.remedy_digest(spec, tmp_path) != before
    assert blocked.remedy_digest("methods:pages/none.py", tmp_path) == blocked._digest([])


def test_an_element_or_page_added_changes_the_digest_and_a_selector_edit_does_not():
    before = blocked.remedy_digest("inventory", inventory=INVENTORY)
    moved = {"pages": {"widgets": {"url": "/w", "elements": {"status": "#other", "list": "ol"}}}}
    assert blocked.remedy_digest("inventory", inventory=moved) == before
    added = {"pages": {"widgets": {"url": "/w", "elements": {"status": "#s", "list": "ul",
                                                            "badge": ".b"}}}}
    assert blocked.remedy_digest("inventory", inventory=added) != before
    page = dict(INVENTORY["pages"], gadgets={"url": "/g", "elements": {}})
    assert blocked.remedy_digest("inventory", inventory={"pages": page}) != before
    assert blocked.remedy_digest("inventory", inventory={}) is None
    assert blocked.remedy_digest("unknown-spec") is None
    assert blocked.remedy_digest("inventory-other", inventory=INVENTORY) is None
    # narrower specs: a key on another page, or a page's element, changes nothing else
    one = blocked.remedy_digest("inventory:widgets", inventory=INVENTORY)
    names = blocked.remedy_digest("inventory-pages", inventory=INVENTORY)
    assert blocked.remedy_digest("inventory:widgets", inventory={"pages": page}) == one
    assert blocked.remedy_digest("inventory:widgets", inventory=added) != one
    assert blocked.remedy_digest("inventory-pages", inventory=added) == names
    assert blocked.remedy_digest("inventory-pages", inventory={"pages": page}) != names


# ─────────────────────────────────────────────────────────────
# The comment carries it; a refusal with nothing on main to fix keeps its form
# ─────────────────────────────────────────────────────────────
def test_the_first_line_carries_the_remedy_and_says_the_scan_will_retry(monkeypatch):
    monkeypatch.setattr(blocked, "remedy_digest", lambda spec, *a, **k: "1a2b3c4d")
    tracker = Tracker()
    assert blocked.post_blocked_once(tracker, "AB-1", "f" * 16, [_reserved_err()])
    head = tracker.comments[0].splitlines()[0]
    assert head.endswith(" remedy: methods:pages/widget_page.py=1a2b3c4d")
    assert "**Agent 2 starts again by itself:** once that change is merged" in tracker.comments[0]
    other = Tracker()
    blocked.post_blocked_once(other, "AB-1", "f" * 16, ["a rule the test case asks for"])
    assert other.comments[0].splitlines()[0] == (
        f"{blocked.BLOCKED_MARKER} inputs: {'f' * 16} "
        f"reasons: {blocked._reasons_digest(['a rule the test case asks for'])}")
    assert "starts again by itself" not in other.comments[0]


def test_the_head_line_reads_back_through_the_tracker_s_markup():
    from integrations.jira_markup import markdown_to_jira_wiki
    head = (f"{blocked.BLOCKED_MARKER} inputs: {'a' * 16} reasons: 1234abcd remedy: "
            "methods:pages/two_word_widget_page.py=1a2b3c4d,inventory=9f8e7d6c")
    stored = markdown_to_jira_wiki(head + "\nAgent 2 could not code AB-1")
    assert blocked.remedy_changed(stored.splitlines()[0], lambda s: "00000000") == \
        ["methods:pages/two_word_widget_page.py", "inventory"]


# ─────────────────────────────────────────────────────────────
# The scan
# ─────────────────────────────────────────────────────────────
@pytest.fixture
def a2():
    import agents.agent2_coder as a2
    return a2


def test_the_scan_skips_until_the_fix_merges_then_runs_once(a2, monkeypatch, caplog):
    main = {"methods:pages/widget_page.py": "aaaaaaaa"}
    monkeypatch.setattr(blocked, "remedy_digest", lambda spec, *a, **k: main.get(spec))
    tracker, fp = Tracker(), "c" * 16
    blocked.post_blocked_once(tracker, "AB-1", fp, [_reserved_err()])
    assert a2._refused_before(tracker, "AB-1", fp) is True, "nothing changed: skipped"
    main["methods:pages/widget_page.py"] = "bbbbbbbb"            # the person's fix merged
    with caplog.at_level("WARNING"):
        assert a2._refused_before(tracker, "AB-1", fp) is False, "runs again by itself"
    assert "what its fix needed has changed on main" in caplog.text
    # refused again for the same reasons: said again with main as it is now,
    # so the next scan skips - one retry per change, never a loop
    assert blocked.post_blocked_once(tracker, "AB-1", fp, [_reserved_err()]) is True
    assert a2._refused_before(tracker, "AB-1", fp) is True
    assert blocked.post_blocked_once(tracker, "AB-1", fp, [_reserved_err()]) is False


def test_a_refusal_without_a_remedy_still_waits_for_an_edit(a2, monkeypatch):
    monkeypatch.setattr(blocked, "remedy_digest", lambda spec, *a, **k: "changed!")
    tracker, fp = Tracker(), "d" * 16
    tracker.comments.append(f"{blocked.BLOCKED_MARKER} inputs: {fp} reasons: 12345678\nold")
    assert a2._refused_before(tracker, "AB-1", fp) is True
    assert blocked.blocked_on(tracker.comments, fp, lambda s: "x") is True


def test_the_latest_refusal_of_the_input_decides(monkeypatch):
    fp = "e" * 16
    old = f"{blocked.BLOCKED_MARKER} inputs: {fp} reasons: 11111111 remedy: inventory=aaaaaaaa"
    new = f"{blocked.BLOCKED_MARKER} inputs: {fp} reasons: 22222222 remedy: inventory=bbbbbbbb"
    other = f"{blocked.BLOCKED_MARKER} inputs: {'0' * 16} reasons: 3 remedy: inventory=cccccccc"
    now = lambda spec: "bbbbbbbb"                                   # noqa: E731
    assert blocked.latest_head([old, new, other], fp) == new
    assert blocked.blocked_on([old, new, other], fp, now) is True
    assert blocked.blocked_on([new, old], fp, now) is False
    assert blocked.remedy_changed(new, lambda spec: None) == [], "unreadable: no retry"


def test_the_remedy_of_the_configured_reserved_page_objects_reads(monkeypatch):
    import yaml
    cfg = yaml.safe_load((ROOT / "config" / "config.yaml").read_text(encoding="utf-8"))
    paths = [p for p in (cfg.get("app_under_test") or {}).get("reserved_paths") or []
             if p.startswith("pages/")]
    if not paths:
        pytest.skip("no reserved page objects configured")
    for path in paths:
        assert len(blocked.remedy_digest(f"methods:{path}") or "") == 8
    assert len(blocked.remedy_digest("inventory") or "") == 8


# ─────────────────────────────────────────────────────────────
# Story Done: a fix for the story is not the story
# ─────────────────────────────────────────────────────────────
MARKER = "  # JIRA: AB-7 (hash: 1234abcd) owner: AB-1"


def _file(name, added=(), status="modified", patch=None):
    if patch is None:
        patch = "@@ -1 +1 @@\n" + "\n".join(f"+{a}" for a in added)
    return {"filename": name, "status": status, "patch": patch}


def test_only_a_change_to_the_story_s_scenarios_is_the_story_s_code():
    from scripts.close_merged_story import changes_story_scenarios as changes
    assert changes([_file("features/w.feature", [MARKER, "  Scenario: x"])], "AB-1")
    assert changes([_file("features/w.feature", ["  # JIRA: AB-7 (hash: 1234abcd)"])],
                   "AB-1", ["AB-7"]), "a marker without owner, by its linked test case"
    assert not changes([_file("pages/widget_page.py", ["    def read_status(self):"])], "AB-1")
    assert not changes([_file("app_inventory/app.json", ['"badge": ".b"'])], "AB-1")
    assert not changes([_file("features/w.feature",
                              ["  # JIRA: AB-9 (hash: 1234abcd) owner: AB-2"])], "AB-1")
    assert not changes([_file("features/w.feature", [MARKER], status="removed")], "AB-1")
    assert not changes([_file("features/w.feature", patch="@@\n-" + MARKER)], "AB-1"), \
        "a marker only removed is not the story coded"
    big = _file("features/w.feature", patch="")
    assert changes([big], "AB-1", read=lambda p: "Feature: w\n" + MARKER)
    assert not changes([big], "AB-1", read=lambda p: 1 / 0)


def _run_done(monkeypatch, tmp_path, argv, is_code):
    import scripts.close_merged_story as done
    moved, read = [], []
    monkeypatch.setattr(done, "get_tracker", lambda: object())
    monkeypatch.setattr(done, "load_status_workflow",
                        lambda: {"enabled": True, "on_merge": "Done"})
    monkeypatch.setattr(done, "move_card_on_merge", lambda t, key: moved.append(key) or True)
    monkeypatch.setattr(done, "_is_the_story_s_code",
                        lambda pr, key, t: read.append((pr, key)) or is_code)
    from core import bug_flow
    monkeypatch.setattr(bug_flow, "enabled", lambda: False)
    out = tmp_path / "out.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setattr(sys, "argv", ["close_merged_story", *argv])
    assert done.main() == 0
    return moved, read, (out.read_text() if out.exists() else "")


def test_a_fix_branch_named_after_the_story_does_not_move_it(monkeypatch, tmp_path):
    moved, read, out = _run_done(monkeypatch, tmp_path,
                                 ["--branch", "fix/AB-1-widget-methods", "--merged", "true",
                                  "--pr", "77"], is_code=False)
    assert moved == [] and read == [(77, "AB-1")] and "story_code=false" in out


def test_the_story_s_code_still_moves_it(monkeypatch, tmp_path):
    moved, _read, out = _run_done(monkeypatch, tmp_path,
                                  ["--branch", "feature/AB-1-by-hand", "--merged", "true",
                                   "--pr", "78"], is_code=True)
    assert moved == ["AB-1"] and out == ""
    moved, read, _out = _run_done(monkeypatch, tmp_path,
                                  ["--branch", "auto/AB-1-widgets", "--merged", "true",
                                   "--pr", "79"], is_code=False)
    assert moved == ["AB-1"] and read == [], "Agent 2's branch is the story's code"
    moved, read, _out = _run_done(monkeypatch, tmp_path,
                                  ["--branch", "fix/AB-1-x", "--merged", "true"], is_code=False)
    assert moved == ["AB-1"] and read == [], "a run by hand moves it as before"


def test_the_workflow_hands_the_pull_request_over_and_waits_with_the_notes():
    """Story Done passes the merged pull request to the closing script (the
    run's own token and repository), and the notes wait for the story's code
    (story_code)."""
    from core import job_runner
    from scripts.qa_job import JOBS
    job = JOBS["story-done"]
    done = job.steps[0]
    assert done.id == "done" and done.creds == ("run",)
    ran = dict(job_runner.plan(job, "pull_request", {"pr_branch": "auto/S-1",
                                                      "pr_number": "4", "merged": "true"}))
    assert ran["done"][3:] == ["--branch", "auto/S-1", "--merged", "true", "--pr", "4"]
    waiting = [i for i, _ in job_runner.plan(
        job, "pull_request", {"pr_branch": "auto/S-1", "pr_number": "4", "merged": "true"},
        assume={"done": {"outputs": {"story_code": "false"}}})]
    assert waiting == ["done", "resume"]
    manual = [i for i, _ in job_runner.plan(job, "manual", {"branch": "auto/S-1"})]
    assert manual == ["done", "notes"], "the resume is for a merged pull request only"


# ─────────────────────────────────────────────────────────────
# The advice says the same as the retry
# ─────────────────────────────────────────────────────────────
_CAUSES = {
    "reserved_method": [_reserved_err()],
    "element": [_ELEMENT_ERR],
    "page": ["Selector inventory error in 'pages/g_page.py': class GPage sets "
             "INVENTORY_PAGE = 'gadgets', which is not a page in the app inventory."],
    "not_in_inventory": ["Skipped: AB-2 -- the badge is not in the app inventory"],
    "stand_in": ["Action step error in 'f.feature': x"],
    "step_fidelity": ["Step fidelity error in 't.py': x"],
    "borrowed_page": ["Selector inventory error in 'pages/x_page.py': class XPage sets "
                      "INVENTORY_PAGE = 'widgets', the page WidgetPage (pages/widget_page.py) "
                      "implements, and resolves none of its elements."],
}


@pytest.mark.parametrize("kind", sorted(_CAUSES))
def test_with_a_remedy_the_advice_never_asks_for_a_run_by_key(kind):
    errors = _CAUSES[kind]
    assert blocked.cause(errors) == kind
    text = blocked.blocked_comment("AB-1", "0" * 16, errors, remedy="inventory=12345678")
    advice, _, retry = text.partition("**Agent 2 starts again by itself:**")
    assert retry, "the retry is said"
    assert "with this story's key" not in advice, advice[-600:]
    assert "merge" in advice
    plain = blocked.blocked_comment("AB-1", "0" * 16, errors)
    assert "with this story's key" in plain and "starts again by itself" not in plain


def test_every_rewording_still_finds_its_advice():
    """A changed advice text must not silently keep asking for a run by key."""
    texts = " ".join(blocked._blocked_comment("AB-1", "0" * 16, e) for e in _CAUSES.values())
    for old, _new in blocked._AUTO_RETRY_WORDING:
        assert old in texts, old
