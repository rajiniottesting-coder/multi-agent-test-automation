"""Deleting closed tracker issues by key (scripts/delete_issues.py).

Deletion cannot be undone, so every guard is tested: the confirm word, open
issues kept, sub-tasks kept, the key format, the run limit, and a run that
kept any key fails."""
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from scripts import delete_issues as di

ROOT = Path(__file__).resolve().parents[2]


def test_keys_are_parsed_once_each_and_checked():
    assert di.parse_keys("prj-1, PRJ-2 PRJ-1") == ["PRJ-1", "PRJ-2"]
    with pytest.raises(ValueError):
        di.parse_keys("PRJ-1, DROP TABLE")


class Tracker:
    def __init__(self):
        self.asked = []

    def delete_closed_issue(self, key, required_label=None):
        self.asked.append(key)
        self.label = required_label
        if key == "PRJ-2":
            return {"key": key, "summary": "open", "deleted": False, "reason": "not closed"}
        return {"key": key, "summary": "s", "type": "Bug", "deleted": True, "reason": ""}


@pytest.fixture
def tracker(monkeypatch):
    t = Tracker()
    monkeypatch.setattr("integrations.tracker.get_tracker", lambda: t)
    monkeypatch.setattr("config._ensure_env_file_loaded", lambda: None)
    return t


def test_nothing_without_the_confirm_word(tracker, capsys):
    assert di.main(["--keys", "PRJ-1"]) == 1
    assert di.main(["--keys", "PRJ-1", "--confirm", "delete"]) == 1
    assert tracker.asked == [] and "Nothing deleted" in capsys.readouterr().out


def test_too_many_keys_delete_nothing(tracker):
    assert di.main(["--keys", "PRJ-1,PRJ-3", "--confirm", "DELETE", "--max", "1"]) == 1
    assert tracker.asked == []


def test_each_key_is_reported_and_a_kept_one_fails_the_run(tracker, capsys):
    assert di.main(["--keys", "PRJ-1, PRJ-2", "--confirm", "DELETE"]) == 1
    out = capsys.readouterr().out
    assert "deleted  PRJ-1" in out and "KEPT     PRJ-2  - not closed" in out
    assert "1 deleted, 1 kept." in out
    assert di.main(["--keys", "PRJ-1", "--confirm", "DELETE"]) == 0


def _jira(category, subtasks=(), labels=()):
    from integrations.jira_client import JiraClient
    c = JiraClient.__new__(JiraClient)
    deleted = []
    issue = SimpleNamespace(key="PRJ-9", delete=lambda: deleted.append("PRJ-9"), fields=SimpleNamespace(
        summary="s", issuetype=SimpleNamespace(name="Bug"), subtasks=list(subtasks),
        labels=list(labels),
        status=SimpleNamespace(name="X", statusCategory=SimpleNamespace(key=category))))
    c._client = SimpleNamespace(issue=lambda key, fields=None: issue)
    return c, deleted


def test_jira_deletes_only_a_closed_issue_without_subtasks():
    c, deleted = _jira("done")
    assert c.delete_closed_issue("PRJ-9")["deleted"] is True and deleted == ["PRJ-9"]
    c, deleted = _jira("indeterminate")
    r = c.delete_closed_issue("PRJ-9")
    assert r["deleted"] is False and "not closed" in r["reason"] and deleted == []
    c, deleted = _jira("done", subtasks=[object()])
    assert c.delete_closed_issue("PRJ-9")["reason"] == "has sub-tasks" and deleted == []


def test_the_workflow_runs_by_hand_only_and_fails_on_a_kept_key():
    """By hand only; the keys and the confirmation are arguments the job
    builds from the inputs (no shell), and the job's exit code - a kept key
    fails it - is the step's, its output also on the summary page."""
    from core import job_runner
    from scripts.qa_job import JOBS
    wf = yaml.safe_load((ROOT / ".github/workflows/delete_issues.yml").read_text())
    on = wf.get(True) or wf.get("on")
    assert list(on) == ["workflow_dispatch"]
    step = wf["jobs"]["delete"]["steps"][-1]
    assert step["run"] == "python -m scripts.qa job delete-issues"
    (delete,) = JOBS["delete-issues"].steps
    assert delete.summary and delete.creds == ()
    planned = dict(job_runner.plan(JOBS["delete-issues"], "manual",
                                   {"keys": "A-1, A-2; rm", "confirm": "DELETE"}))["delete"]
    assert planned[3:] == ["--keys", "A-1, A-2; rm", "--confirm", "DELETE"]


# ── D10: only throw-away issues (13 Nov 2026) ────────────────────────────

def test_jira_keeps_a_closed_issue_without_the_throw_away_label():
    c, deleted = _jira("done", labels=["ai-defect"])
    r = c.delete_closed_issue("PRJ-9", required_label="test-data")
    assert r["deleted"] is False and r["reason"] == "no 'test-data' label" and deleted == []
    c, deleted = _jira("done", labels=["ai-defect", "test-data"])
    assert c.delete_closed_issue("PRJ-9", required_label="test-data")["deleted"] is True
    c, deleted = _jira("indeterminate", labels=["test-data"])        # still closed only
    assert c.delete_closed_issue("PRJ-9", required_label="test-data")["deleted"] is False


def test_the_script_asks_for_the_configured_label(tracker, capsys, monkeypatch):
    assert di.main(["--keys", "PRJ-1", "--confirm", "DELETE"]) == 0
    assert tracker.label == "test-data"                 # cleanup.delete_label
    tracker.delete_closed_issue = lambda key, required_label=None: {
        "key": key, "summary": "s", "deleted": False, "reason": f"no '{required_label}' label"}
    assert di.main(["--keys", "PRJ-5", "--confirm", "DELETE"]) == 1
    assert "a real defect is closed, not deleted" in capsys.readouterr().out


def test_the_label_can_be_switched_off(tracker, monkeypatch):
    import core.ops_settings as ops
    real = ops.section
    monkeypatch.setattr(ops, "section", lambda n: {"delete_label": ""} if n == "cleanup" else real(n))
    assert di.main(["--keys", "PRJ-1", "--confirm", "DELETE"]) == 0
    assert tracker.label is None



# ── scripts/revert_issue_writes.py: undo a validation run's writes on one issue ──

from scripts import revert_issue_writes as rv  # noqa: E402


def test_nothing_is_reverted_without_every_guard():
    ok = dict(issue="prj-7", comments="101, 102 101", delete_properties="llm.a",
              set_properties='{"llm.comment": {"ref": "c"}}', confirm="REVERT")
    work, why = rv.plan(**ok)
    assert why == "" and work == {"issue": "PRJ-7", "comments": ["101", "102"],
                                  "delete": ["llm.a"], "set": {"llm.comment": {"ref": "c"}}}
    for change, said in ((dict(confirm="revert"), "--confirm REVERT"),
                         (dict(issue="DROP TABLE"), "not an issue key"),
                         (dict(comments="101, x"), "not comment ids"),
                         (dict(set_properties="{not json"), "not JSON"),
                         (dict(set_properties="[1]"), "JSON object"),
                         (dict(set_properties='{"llm.a": 1}'), "both deleted and set"),
                         (dict(comments="", delete_properties="", set_properties=""), "1 to 50")):
        work, why = rv.plan(**{**ok, **change})
        assert work is None and said in why, (change, why)
    assert rv.plan(**{**ok, "comments": ",".join(str(i) for i in range(60))})[0] is None


class _Issue:
    def __init__(self):
        self.comments, self.props, self.done = {"101", "102"}, {"llm.a": 1, "llm.b": 2}, []

    def delete_comment(self, issue, cid):
        if cid not in self.comments:
            return False                 # Jira's 404: a comment of another issue
        self.done.append(("comment", cid))
        return True

    def property_keys(self, issue):
        return list(self.props)

    def delete_property(self, issue, key):
        self.done.append(("delete", key))

    def set_property(self, issue, key, value):
        self.done.append(("set", key, value))


def test_only_what_the_issue_has_is_reverted_and_a_miss_fails_the_run():
    t = _Issue()
    lines, failed = rv.run(t, {"issue": "PRJ-7", "comments": ["101", "999"],
                               "delete": ["llm.a", "llm.zzz"], "set": {"llm.c": {"ref": "x"}}})
    assert t.done == [("comment", "101"), ("delete", "llm.a"), ("set", "llm.c", {"ref": "x"})]
    assert failed == 2 and "KEPT     comment 999 - not a comment of PRJ-7" in lines
    assert "KEPT     property llm.zzz - PRJ-7 has no such property" in lines
    assert lines[-1] == "PRJ-7: 3 done, 2 not done."


def test_the_revert_workflow_is_by_hand_and_passes_every_input_through_the_environment():
    from core import job_runner
    from scripts.qa_job import JOBS
    wf = yaml.safe_load((ROOT / ".github/workflows/revert_issue_writes.yml").read_text())
    trigger = wf.get("on") or wf.get(True)
    assert list(trigger) == ["workflow_dispatch"], "never on a schedule or an event"
    run = wf["jobs"]["revert"]["steps"][-1]
    assert "${{" not in run["run"], "inputs are read as data, never the shell text"
    inputs = {"issue": "A-1", "comments": "1,2", "delete_properties": "p",
              "set_properties": "q=1", "confirm": "REVERT"}
    planned = dict(job_runner.plan(JOBS["revert-writes"], "manual", inputs))["revert"]
    assert planned[3:] == ["--issue", "A-1", "--comments", "1,2", "--delete-properties", "p",
                           "--set-properties", "q=1", "--confirm", "REVERT"]
    assert JOBS["revert-writes"].steps[0].summary
