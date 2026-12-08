"""F-24: model spend budgets per story and per day, checked before every call.

Before: nothing limited spend. A looping story or a busy day ran until the
provider key's own budget was exhausted (twice), and then every agent stopped,
reviews of unrelated pull requests included.

Now core/spend_budget.py is asked before EVERY model call
(LLMClient._call_with_quota_check). Over `budget.per_story_usd` the story is
held (label + one comment; removing the label allows one more budget); over
`budget.per_day_usd` - counted from every process's recorded spend on the
pipeline health issue - a health alert opens and scans stop until the day ends.
The stop is a BaseException so no `except Exception` recovery path swallows it.

Sandbox: the real JiraClient over a fake Jira; model calls are simulated by
adding usage to the real counters (input price $1 per 1M tokens, so 1,000,000
tokens = $1). Generic names only.
"""
import datetime as dt
import sys
from types import SimpleNamespace

import pytest

from core import llm_client
from core import pipeline_health as ph
from core import spend_budget as sb
from core import usage_ledger as ul
from tests.sandbox.fake_jira import FakeJira, jira_client_over

STORY = "SBX-40"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setenv("PIPELINE_BUDGET", "on")
    monkeypatch.setenv("LLM_PRICE_INPUT_PER_1M", "1")
    monkeypatch.setenv("LLM_PRICE_OUTPUT_PER_1M", "0")
    sb.reset()
    ph.reset_cache()
    llm_client.reset_usage()
    llm_client._lifetime.reset()
    yield
    sb.reset()
    ph.reset_cache()
    llm_client.reset_usage()
    llm_client._lifetime.reset()


@pytest.fixture(params=["comments", "auto"])
def world(monkeypatch, request):
    """Both ledger stores (F-31): [LLM-USAGE] comments, and issue properties."""
    monkeypatch.setattr(ul, "_store_setting", lambda: request.param)
    fake = FakeJira()
    fake.add("Story", "A shopper pays", key=STORY, labels=["ai-processed", "human-approved"])
    jira = jira_client_over(fake, monkeypatch)
    monkeypatch.setattr("integrations.tracker.get_tracker", lambda *a, **k: jira)
    return fake, jira


def spend(usd: float):
    llm_client._tracker.add(int(round(usd * 1_000_000)), 0)


def _limits(monkeypatch, **over):
    real = sb.section("budget")
    monkeypatch.setattr(sb, "settings", lambda: {**real, **over})


def _alerts(fake):
    key = next((k for k, d in fake.issues.items() if "pipeline-health" in d["labels"]), None)
    return [c.splitlines()[0] for c in fake.comments.get(key, [])] if key else []


def _today():
    return sb.day_of(dt.datetime.now(dt.timezone.utc))


# ── when it applies ──────────────────────────────────────────

def test_off_in_tests_unless_forced(monkeypatch):
    monkeypatch.delenv("PIPELINE_BUDGET")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert sb.active() is False, "PYTEST_CURRENT_TEST is set: a unit test never enforces"
    monkeypatch.setenv("PIPELINE_BUDGET", "off")
    assert sb.active() is False


def test_disabled_in_config(monkeypatch, world):
    _limits(monkeypatch, enabled=False)
    spend(100)
    sb.check_before_call()


def test_without_pricing_nothing_is_enforced(monkeypatch, world, caplog):
    monkeypatch.delenv("LLM_PRICE_INPUT_PER_1M")
    spend(100)
    sb.check_before_call()
    sb.check_before_call()
    assert caplog.text.count("no budget is enforced") == 1


def test_the_stop_is_not_an_exception():
    stop = sb.BudgetExceeded("day", "x")
    assert not isinstance(stop, Exception)
    with pytest.raises(sb.BudgetExceeded):
        try:
            raise stop
        except Exception:                              # a recovery path must not swallow it
            pytest.fail("caught by except Exception")


# ── the day ──────────────────────────────────────────────────

def test_the_day_counts_every_recorded_run_and_this_one(monkeypatch, world):
    fake, jira = world
    _limits(monkeypatch, per_day_usd=12.0)
    ph.record(jira, "spend", [_today(), 7_000_000], {})
    ph.record(jira, "spend", [_today(), 3_000_000], {})
    ph.record(jira, "spend", ["20000101", 50_000_000], {})     # another day
    spend(1.5)
    sb.check_before_call()                                    # 7 + 3 + 1.5 = 11.5
    spend(0.5)
    with pytest.raises(sb.BudgetExceeded) as stop:
        sb.check_before_call()                                # 12.0
    assert stop.value.scope == "day" and "per_day_usd" in str(stop.value)
    assert f"[health:open] budget-day-{_today()}" in _alerts(fake)
    with pytest.raises(sb.BudgetExceeded):
        sb.check_before_call()
    assert _alerts(fake).count(f"[health:open] budget-day-{_today()}") == 1


def test_the_warning_opens_once(monkeypatch, world):
    fake, _ = world
    _limits(monkeypatch, per_day_usd=10.0, warn_at=0.5)
    spend(4.9)
    sb.check_before_call()
    assert _alerts(fake) == []
    spend(0.2)
    sb.check_before_call()
    sb.check_before_call()
    assert _alerts(fake) == [f"[health:open] budget-warn-{_today()}"]


def test_an_unreadable_day_counts_this_run_only(monkeypatch, caplog):
    tracker = SimpleNamespace(find_stories_to_process=lambda *a, **k: [{"key": "X-1"}],
                              get_comments=lambda k: [], add_comment=lambda *a: None)
    monkeypatch.setattr("integrations.tracker.get_tracker", lambda *a, **k: tracker)
    _limits(monkeypatch, per_day_usd=2.0)
    spend(1.0)
    sb.check_before_call()
    assert "only this run's own spend" in caplog.text
    spend(1.0)
    with pytest.raises(sb.BudgetExceeded):
        sb.check_before_call()


def test_a_run_records_its_spend_once_and_then_only_more(world):
    fake, jira = world
    spend(0.25)
    sb.check_before_call()
    assert sb.record_run() is True
    keys = ph.record_keys(jira, "spend")
    assert len(keys) == 1 and keys[0].startswith(f"spend.{_today()}.250000.")
    assert sb.record_run() is False, "nothing new"
    spend(0.5)
    assert sb.record_run() is True
    assert sb.day_spent(jira, _today()) == pytest.approx(0.75)


def test_recording_is_off_when_inactive_and_never_raises(monkeypatch, world):
    spend(1)
    monkeypatch.setenv("PIPELINE_BUDGET", "off")
    assert sb.record_run() is False
    monkeypatch.setenv("PIPELINE_BUDGET", "on")
    monkeypatch.setattr(ph, "record", lambda *a: (_ for _ in ()).throw(OSError("down")))
    assert sb.record_run() is False


def test_when_the_day_turns_the_earlier_spend_stays_with_yesterday(monkeypatch, world):
    _limits(monkeypatch, per_day_usd=5.0)
    spend(4.0)
    sb.check_before_call()
    sb._state["day"] = "20000101"                           # the process began yesterday
    spend(2.0)
    sb.check_before_call()                                  # the day turned: yesterday keeps 6
    assert sb._state["day_base"] == pytest.approx(6.0)
    spend(4.9)
    sb.check_before_call()
    spend(0.2)
    with pytest.raises(sb.BudgetExceeded):
        sb.check_before_call()


def test_reset_records_nothing_at_exit(world, monkeypatch):
    # Its own limits: with the shipped per_day_usd under $1 (a validation
    # window, 12 Nov 2026) the check below stopped the day instead (E95).
    _limits(monkeypatch, per_story_usd=float("inf"), per_day_usd=float("inf"))
    spend(1)
    sb.check_before_call()
    assert sb._state["registered"]
    import atexit
    registered = []
    monkey = atexit.unregister
    try:
        atexit.unregister = lambda fn: registered.append(fn)
        sb.reset()
    finally:
        atexit.unregister = monkey
    assert registered == [sb.record_run] and not sb._state["registered"]


def test_an_unknown_time_zone_counts_in_utc(monkeypatch, caplog):
    _limits(monkeypatch, timezone="Mars/Olympus")
    now = dt.datetime(2026, 10, 27, 23, 30, tzinfo=dt.timezone.utc)
    assert sb.day_of(now) == "20261027" and "is unknown" in caplog.text
    _limits(monkeypatch, timezone="Asia/Kolkata")
    assert sb.day_of(now) == "20261028"


# ── the story ────────────────────────────────────────────────

def _ledger(fake, usd):
    fake.comments.setdefault(STORY, []).append(ul.format_usage_comment(
        "Agent 2 (Coder, initial)", {"llm_calls": 1, "input_tokens": 1, "output_tokens": 1,
                                     "estimated_cost_usd": usd}))


def _story_run(jira, usd):
    with ul.story_usage(STORY, "Agent 2 (Coder, regenerate)", jira=jira):
        spend(usd)
        sb.check_before_call()


def test_a_story_over_its_budget_is_held_once(monkeypatch, world):
    fake, jira = world
    _limits(monkeypatch, per_story_usd=8.0, per_day_usd=1000.0, preflight=False)
    _ledger(fake, 5.0)
    _story_run(jira, 2.0)                                    # 7.0: fine
    with pytest.raises(sb.BudgetExceeded) as stop:
        _story_run(jira, 1.5)                                # 7.0 + 1.5
    assert stop.value.scope == "story" and stop.value.story == STORY
    assert "budget-hold" in fake.issues[STORY]["labels"]
    holds = [c for c in fake.comments[STORY] if c.startswith(sb.HOLD_MARKER)]
    assert len(holds) == 1 and "remove the label" in holds[0]
    assert ("Agent 2 (Coder, regenerate) (failed)", 1) in [
        (e["agent"], e["calls"]) for e in ul.story_ledger(STORY, jira)["entries"]], \
        "the stopped run's cost is still on the ledger"
    with pytest.raises(sb.BudgetExceeded):
        _story_run(jira, 0.0)                                # still held: stopped at once
    assert len([c for c in fake.comments[STORY] if c.startswith(sb.HOLD_MARKER)]) == 1


def test_removing_the_label_allows_one_more_budget(monkeypatch, world):
    fake, jira = world
    _limits(monkeypatch, per_story_usd=8.0, per_day_usd=1000.0, preflight=False)
    _ledger(fake, 9.0)
    with pytest.raises(sb.BudgetExceeded):
        _story_run(jira, 0.0)
    fake.issues[STORY]["labels"].remove("budget-hold")
    _story_run(jira, 7.0)                                    # 9 + 7 = 16 < 9 + 8
    with pytest.raises(sb.BudgetExceeded):
        _story_run(jira, 1.0)                                # 17 >= 17
    assert len([c for c in fake.comments[STORY] if c.startswith(sb.HOLD_MARKER)]) == 2


def test_a_hold_before_the_ledger_reset_is_forgotten(monkeypatch, world):
    fake, jira = world
    _limits(monkeypatch, per_story_usd=8.0, per_day_usd=1000.0)
    fake.comments[STORY] = [f"{sb.HOLD_MARKER} spent: 9.0000 limit: 8.00", ul.format_reset_comment("x")]
    sb.begin_story(STORY, jira)
    assert sb._state["story"]["allowance"] == 8.0 and sb._state["story"]["prior"] == 0.0


def test_no_story_no_story_limit(monkeypatch, world):
    _limits(monkeypatch, per_story_usd=1.0, per_day_usd=1000.0)
    spend(5)
    sb.check_before_call()


def test_a_dry_run_neither_counts_the_story_nor_holds_it(monkeypatch, world):
    fake, jira = world
    _limits(monkeypatch, per_story_usd=1.0, per_day_usd=1000.0)
    _ledger(fake, 5.0)
    with ul.story_usage(STORY, "Agent X", jira=jira, dry_run=True):
        spend(1)
        sb.check_before_call()
    assert "budget-hold" not in fake.issues[STORY]["labels"]


def test_the_story_is_forgotten_after_its_run(monkeypatch, world):
    fake, jira = world
    _limits(monkeypatch, per_story_usd=8.0, per_day_usd=1000.0)
    _story_run(jira, 0.1)
    assert sb._state["story"] is None


# ── the call itself ──────────────────────────────────────────

def test_the_check_comes_before_the_call(monkeypatch):
    called = []
    monkeypatch.setattr(sb, "check_before_call",
                        lambda: (_ for _ in ()).throw(sb.BudgetExceeded("day", "stop")))
    client = llm_client.LLMClient.__new__(llm_client.LLMClient)
    client.model_name = "m"
    with pytest.raises(sb.BudgetExceeded):
        client._call_with_quota_check(lambda: called.append(1))
    assert called == [], "nothing is spent"


def test_the_lifetime_counter_survives_the_per_story_reset():
    spend(1.0)
    llm_client.reset_usage()
    spend(0.5)
    assert llm_client.lifetime_cost_usd() == pytest.approx(1.5)
    assert llm_client.get_usage_summary()["estimated_cost_usd"] == pytest.approx(0.5)


def test_an_uncaught_stop_prints_its_reason(capsys):
    sb._install_excepthook()
    sys.excepthook(sb.BudgetExceeded, sb.BudgetExceeded("day", "Daily model budget reached"), None)
    assert "[BUDGET] Daily model budget reached" in capsys.readouterr().err


# ── the agents ───────────────────────────────────────────────

def _scan_agent2(monkeypatch, run):
    import agents.agent2_coder as a2
    tracker = SimpleNamespace(find_stories_to_process=lambda *a, **k: [])
    stories = iter([[{"key": "A-1"}, {"key": "A-2"}], [], []])
    tracker.find_stories_to_process = lambda *a, **k: next(stories)
    monkeypatch.setattr(a2, "get_tracker", lambda: tracker)
    monkeypatch.setattr(a2, "validate_required_env", lambda *a: None)
    monkeypatch.setattr(a2, "run", run)
    summary = []
    monkeypatch.setattr(a2, "_print_scan_summary", lambda r: summary.extend(r))
    monkeypatch.setattr(sys, "argv", ["agent2", "--scan"])
    code = 0
    try:
        a2.main()
    except SystemExit as e:
        code = e.code or 0
    return {r["story_id"]: r["status"] for r in summary}, code


def test_agent2_scan_stops_for_the_day_without_failing(monkeypatch):
    def run(key, **kw):
        if key == "A-2":
            raise sb.BudgetExceeded("day", "day over")
        return {"story_id": key, "status": "pr_opened"}
    statuses, code = _scan_agent2(monkeypatch, run)
    assert statuses == {"A-1": "pr_opened", "A-2": "deferred"} and code == 0


def test_agent2_scan_reports_a_held_story_and_goes_on(monkeypatch):
    def run(key, **kw):
        if key == "A-1":
            raise sb.BudgetExceeded("story", "held", story="A-1")
        return {"story_id": key, "status": "pr_opened"}
    statuses, code = _scan_agent2(monkeypatch, run)
    assert statuses == {"A-1": "failed", "A-2": "pr_opened"} and code == 1


def test_agent1_scan_stops_for_the_day(monkeypatch, capsys):
    import agents.agent1_analyst as a1
    tracker = SimpleNamespace(find_stories_to_process=lambda *a, **k: [
        {"key": "A-1", "status": "To Do", "summary": "s"},
        {"key": "A-2", "status": "To Do", "summary": "s"}])
    monkeypatch.setattr(a1, "get_tracker", lambda: tracker)
    monkeypatch.setattr(a1, "validate_required_env", lambda *a: None)
    ran = []

    def run(key, dry_run=False):
        ran.append(key)
        raise sb.BudgetExceeded("day", "day over")
    monkeypatch.setattr(a1, "run", run)
    monkeypatch.setattr(sys, "argv", ["agent1", "--scan"])
    try:
        a1.main()
    except SystemExit as e:
        assert not e.code
    assert ran == ["A-1"] and "[BUDGET] day over" in capsys.readouterr().out


def test_agent0_scan_stops_for_the_day_before_hand_overs(monkeypatch):
    import agents.agent0_impact as a0
    tracker = SimpleNamespace(find_stories_to_process=lambda *a, **k: [{"key": "A-1"}, {"key": "A-2"}])
    monkeypatch.setattr(a0, "analyse_and_publish",
                        lambda *a, **k: (_ for _ in ()).throw(sb.BudgetExceeded("day", "day over")))
    monkeypatch.setattr(a0, "hand_over_decided", lambda *a, **k: pytest.fail("not reached"))
    out = a0.scan(tracker, None, None, {"enabled": True, "shadow_mode": False, "selection": {}},
                  root=".")
    assert out == [{"story": "A-1", "action": "budget", "error": "day over"}]


def test_agent3_says_why_nothing_was_reviewed():
    from agents.agent3_reviewer import failure_note
    note = failure_note(sb.BudgetExceeded("day", "Daily model budget reached: $12.10 of $12.00"))
    assert "Not reviewed: model budget reached" in note and "$12.10 of $12.00" in note
    assert "Re-run the job once the budget allows it" in note


def test_agent5_reports_without_the_model(monkeypatch, tmp_path, capsys):
    import agents.agent5_reporter as a5
    from core.schemas import RunReport, TestResult as Result
    report = RunReport(total=2, passed=1, failed=1, results=[
        Result(name="test_a", classname="tests.step_defs.test_m", status="passed"),
        Result(name="test_b", classname="tests.step_defs.test_m", status="failed",
               failure_message="AssertionError: got 2")], pr_number=7)
    monkeypatch.setattr(a5, "parse_junit_xml", lambda p: report)
    monkeypatch.setattr(a5, "get_repo_host", lambda: SimpleNamespace(
        get_pr_changed_files=lambda n: []))
    monkeypatch.setattr(a5, "load_prompt", lambda: "{run_report_json}")

    class LLM:
        def __init__(self, *a, **k):
            pass

        def invoke_structured(self, **k):
            raise sb.BudgetExceeded("day", "Daily model budget reached")
    monkeypatch.setattr(a5, "LLMClient", LLM)
    result = a5.run("S-1", tmp_path, dry_run=True)
    out = capsys.readouterr().out
    assert result["title"] == "1 of 2 tests failed"
    assert "`test_m::test_b`" in out and "AssertionError: got 2" in out   # dry run prints ASCII
    assert "Summary written without the model: Daily model budget reached" in out


def test_agent5_fallback_all_passed():
    import agents.agent5_reporter as a5
    from core.schemas import RunReport
    d = a5.fallback_draft(RunReport(total=3, passed=3, failed=0, duration_seconds=2), Exception("x"))
    assert d.body_markdown.startswith("✅ **All 3 tests passed** in 2.00s")


def test_review_fix_stops_before_pushing(monkeypatch):
    from tests.unit import test_agent2_review_fix as t
    import agents.agent2_review_fix as rf
    monkeypatch.setattr(rf, "settings", lambda: {"enabled": True, "command": "/fix",
                                                 "branch_prefix": "auto/", "max_files": 6})

    class StoppedLLM(t.FakeLLM):
        def invoke_structured(self, **k):
            raise sb.BudgetExceeded("day", "Daily model budget reached")
    host = t.FakeHost(inline=[t._inline()])
    out = t._run(host, StoppedLLM([]))
    # not_done (#257): a stop decides nothing and records nothing as handled -
    # it used to read "nothing_to_fix", and the review was never taken again.
    assert out["status"] == "not_done" and host.pushed == {}
    assert "Not attempted - the model budget is reached" in host.comments[-1]


# ── configuration and the report line ───────────────────────

def test_every_agent_selection_skips_a_held_story():
    import yaml
    from config.paths import CONFIG_YAML
    cfg = yaml.safe_load(CONFIG_YAML.read_text(encoding="utf-8"))
    hold = cfg["budget"]["hold_label"]
    selections = [(name, key, block) for name, agent in cfg["agents"].items()
                  if isinstance(agent, dict) for key, block in agent.items()
                  if isinstance(block, dict) and "required_labels" in block]
    assert len(selections) >= 5
    for name, key, block in selections:
        assert hold in block.get("excluded_labels", []), f"{name}.{key} would pick a held story"


def test_the_budget_block_is_shipped():
    import yaml
    from config.paths import CONFIG_YAML
    from core.ops_settings import DEFAULTS
    shipped = yaml.safe_load(CONFIG_YAML.read_text(encoding="utf-8"))["budget"]
    assert set(shipped) == set(DEFAULTS["budget"])
    # The values are a project's to tune (raised for a validation, say): the
    # test checks they are usable, never what they are (E95).
    assert all(isinstance(shipped[k], (int, float)) and shipped[k] > 0
               for k in ("per_story_usd", "per_day_usd"))
    assert shipped["per_story_usd"] <= shipped["per_day_usd"]
    assert 0 < shipped["warn_at"] <= 1


def test_agent5_cost_line():
    agg = ul.aggregate_story_usage([ul.format_usage_comment("A", {
        "llm_calls": 1, "input_tokens": 1, "output_tokens": 1, "estimated_cost_usd": 4.4})])
    line = ul.format_e2e_section(agg, {"enabled": True, "per_story_usd": 8, "warn_at": 0.5})
    assert "⚠ Story budget: $4.40 of $8.00 (55%" in line
    assert "⚠" not in ul.format_e2e_section(agg, {"enabled": True, "per_story_usd": 10,
                                                   "warn_at": 0.5})
    assert "Story budget" not in ul.format_e2e_section(agg, {"enabled": False})
    assert ul.format_e2e_section(agg) == ul.format_e2e_section(agg, None)


# ── the health issue ─────────────────────────────────────────

def test_the_health_view_and_housekeeping(monkeypatch, world):
    from scripts import pipeline_health_check as script
    fake, jira = world
    _limits(monkeypatch, per_day_usd=12.0)      # independent of the shipped value
    now = dt.datetime.now(dt.timezone.utc)
    ph.record(jira, "spend", [_today(), 7_500_000], {})
    ph.record(jira, "spend", ["20000101", 1], {})
    ph.raise_alert(jira, "budget-day-20000101", "old day")
    ph.raise_alert(jira, f"budget-warn-{_today()}", "today")
    # opened today under a lower limit: $7.50 is below today's $12 limit (F32)
    ph.raise_alert(jira, f"budget-day-{_today()}", "today, under a lower limit")
    script.housekeeping(jira, now)
    assert set(ph.open_alerts(jira)) == {f"budget-warn-{_today()}"}, \
        "past 50% of $12 it still holds; the day limit does not"
    assert [k.split(".")[1] for k in ph.record_keys(jira, "spend")] == [_today()]
    ph.refresh_view(jira, now)
    assert "$7.50 of the $12.00 daily budget" in fake.issues[ph.issue_key(jira)]["description"]
    _limits(monkeypatch, per_day_usd=50.0)                   # raised again: the warning goes too
    script.housekeeping(jira, now)
    assert set(ph.open_alerts(jira)) == set()


def test_an_unlimited_budget_never_reads_inf_to_a_person(monkeypatch, world):
    """A budget set to .inf (no limit for a while) is said in words: no "$inf"
    in the health view, the alert-closing comment, the cost line or a hold."""
    from scripts import pipeline_health_check as script
    fake, jira = world
    inf = float("inf")
    _limits(monkeypatch, per_day_usd=inf, per_story_usd=inf)
    now = dt.datetime.now(dt.timezone.utc)
    ph.record(jira, "spend", [_today(), 7_500_000], {})
    ph.raise_alert(jira, f"budget-day-{_today()}", "today, under the old limit")
    script.housekeeping(jira, now)
    assert set(ph.open_alerts(jira)) == set()
    ph.refresh_view(jira, now)
    view = fake.issues[ph.issue_key(jira)]["description"]
    assert "$7.50 spent - no daily budget is set" in view and "inf" not in view
    closing = fake.comments[ph.issue_key(jira)][-1]
    assert "No daily budget is set now." in closing and "$inf" not in closing
    assert ul.budget_line(3.0, {"enabled": True, "per_story_usd": inf}) == ""
    assert sb.more_after_release(inf) == \
        "spend without a limit (budget.per_story_usd is unlimited)"
    assert sb.more_after_release(8) == "spend another $8.00 (budget.per_story_usd)"
    # a story still held from before keeps its old allowance until released
    assert sb.allowance(4.0, True, inf) == 4.0 and sb.allowance(4.0, False, inf) == inf


def test_the_health_checks_model_probe_is_not_a_credential_alert_when_the_budget_stops_it(
        monkeypatch):
    from core import health_checks as hc

    class Client:
        def __init__(self, *a, **k):
            self.llm = SimpleNamespace(invoke=lambda m: None)

        def _call_with_quota_check(self, fn, *a):
            raise sb.BudgetExceeded("day", "day over")
    monkeypatch.setattr(llm_client, "LLMClient", Client)
    assert hc.check_model("completion") is None


def test_a_ledger_reset_restarts_the_story_budget(monkeypatch, world):
    """Agent 1 re-processes a story: the reset is posted INSIDE its run, after
    the budget was read - the discarded run's cost must stop counting there."""
    fake, jira = world
    _limits(monkeypatch, per_story_usd=8.0, per_day_usd=1000.0)
    _ledger(fake, 7.5)
    with ul.story_usage(STORY, "Agent 1 (Test Designer)", jira=jira):
        ul.post_reset_to_story(STORY, "story reprocessed", jira=jira)
        spend(5.0)
        sb.check_before_call()                           # 5 of a fresh 8, not 12.5
    assert "budget-hold" not in fake.issues[STORY]["labels"]


def test_a_reset_takes_the_hold_label_with_it(monkeypatch, world):
    """E138: the hold belongs to the attempt it stopped. A reset restarted the
    budget but left the label, so every selection kept skipping the story."""
    fake, jira = world
    _limits(monkeypatch, per_story_usd=1.0, per_day_usd=1000.0, preflight=False)
    _ledger(fake, 3.0)
    with pytest.raises(sb.BudgetExceeded):
        _story_run(jira, 0.0)
    assert "budget-hold" in fake.issues[STORY]["labels"]
    ul.post_reset_to_story(STORY, "story reprocessed", jira=jira)
    assert "budget-hold" not in fake.issues[STORY]["labels"]
    _story_run(jira, 0.5)                                # 0.5 of a fresh 1.0


def test_agent0_restarts_the_budget_before_a_new_attempts_analysis(monkeypatch, world):
    """E138: a change story analysed again after later agents worked on it is
    a new attempt; its analysis runs on a fresh budget, not on the held one."""
    import agents.agent0_impact as a0
    fake, jira = world
    _limits(monkeypatch, per_story_usd=1.0, per_day_usd=1000.0)
    _ledger(fake, 3.0)                                    # a later agent's entry
    with ul.story_usage(STORY, ul.IMPACT_ANALYST, jira=jira):
        a0._restart_budget_for_a_new_attempt(jira, STORY)
        spend(0.5)
        sb.check_before_call()                           # 0.5 of a fresh 1.0, not 3.5


def test_a_held_story_is_not_selected_again_until_the_label_goes(monkeypatch, world):
    """Through the real adapter's query: every Agent 2 selection skips it."""
    from agents.agent2_coder import load_agent_config
    fake, jira = world
    _limits(monkeypatch, per_story_usd=8.0, per_day_usd=1000.0)
    _ledger(fake, 9.0)
    selection = load_agent_config()["selection"]
    picked = lambda: [s["key"] for s in jira.find_stories_to_process(selection, max_results=50)]
    assert STORY in picked()
    with pytest.raises(sb.BudgetExceeded):
        _story_run(jira, 0.0)
    assert STORY not in picked()
    fake.issues[STORY]["labels"].remove("budget-hold")
    assert STORY in picked()


# ── F29: the provider refusing for money stops the run, red ─────────────

class _Refused(Exception):
    def __init__(self, msg, status_code=None):
        super().__init__(msg)
        self.status_code = status_code


@pytest.mark.parametrize("error", [
    _Refused("Error code: 402", status_code=402),
    _Refused("Error code: 402 - Payment Required"),
    _Refused("Error code: 400 - {'error': 'Budget has been exceeded! Current cost: 50'}"),
    _Refused("Error code: 429 - insufficient_quota: You exceeded your current quota")])
def test_a_provider_refusing_for_money_stops_the_run(error, monkeypatch):
    """4 Nov 2026: the gateway answered 402 Payment Required to every call; the
    scan failed story after story, each with a traceback."""
    monkeypatch.setattr(sb, "check_before_call", lambda: None)
    client = llm_client.LLMClient.__new__(llm_client.LLMClient)
    client.model_name = "m"
    with pytest.raises(sb.BudgetExceeded) as stop:
        client._call_with_quota_check(lambda: (_ for _ in ()).throw(error))
    assert stop.value.scope == sb.PROVIDER and stop.value.stops_the_run
    assert "raises it with the provider" in str(stop.value)


def test_a_rate_limit_is_still_a_quota_error_and_a_story_stop_does_not_stop_the_run(monkeypatch):
    monkeypatch.setattr(sb, "check_before_call", lambda: None)
    client = llm_client.LLMClient.__new__(llm_client.LLMClient)
    client.model_name = "m"
    with pytest.raises(llm_client.QuotaExhaustedError):
        client._call_with_quota_check(
            lambda: (_ for _ in ()).throw(_Refused("Error code: 429 - rate limit", 429)))
    assert not sb.BudgetExceeded("story", "x").stops_the_run
    assert sb.BudgetExceeded("day", "x").stops_the_run


# ── Provider outage (G1): retries with backoff, then the fallback model once ──

def _http_error(status: int):
    import httpx
    import openai
    response = httpx.Response(status, request=httpx.Request("POST", "http://gateway/v1"))
    cls = {400: openai.BadRequestError, 429: openai.RateLimitError}.get(
        status, openai.InternalServerError)
    return cls(f"Error code: {status}", response=response, body=None)


class _Chat:
    """A ChatOpenAI stand-in: model_copy and invoke, failing for `down` models."""

    def __init__(self, name, down, calls):
        self.model_name, self.down, self.calls = name, down, calls

    def model_copy(self, update):
        return _Chat(update["model_name"], self.down, self.calls)

    def invoke(self, messages):
        self.calls.append(self.model_name)
        if self.model_name in self.down:
            raise self.down[self.model_name]
        return SimpleNamespace(content=f"answer from {self.model_name}")


def _client(monkeypatch, down, fallback_env="alt-model"):
    monkeypatch.setattr(sb, "check_before_call", lambda: None)
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "main-model")
    if fallback_env is None:
        monkeypatch.delenv("LLM_MODEL_FALLBACK", raising=False)
    else:
        monkeypatch.setenv("LLM_MODEL_FALLBACK", fallback_env)
    client = llm_client.LLMClient()
    calls = []
    client.llm = _Chat("main-model", down, calls)
    llm_client.reset_usage()
    return client, calls


def test_the_transport_retries_with_backoff_and_bounds_each_request(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    client = llm_client.LLMClient()
    assert client.llm.max_retries == 5 and client.llm.request_timeout == 600.0


def test_a_provider_outage_falls_back_once_and_says_so(monkeypatch):
    """7 Dec 2026: three 503s in 1.3 s failed Agent 2 runs 47889652927 and
    47890084795 - the two default retries came 0.4 s and 0.9 s apart, and
    there was no other model to try."""
    client, calls = _client(monkeypatch, {"main-model": _http_error(503)})
    response = client._call_with_quota_check(client.llm.invoke, ["prompt"])
    assert response.content == "answer from alt-model"
    assert calls == ["main-model", "alt-model"]                      # once each
    used = llm_client.fallbacks_used()
    assert [(u["from"], u["to"]) for u in used] == [("main-model", "alt-model")]
    note = llm_client.fallback_note()
    assert "Model fallback" in note and "`main-model` → `alt-model`" in note and "503" in note
    llm_client.reset_usage()                                          # per story
    assert llm_client.fallback_note() == ""


def test_a_call_not_bound_to_a_model_is_not_repeated(monkeypatch):
    """Agent 3 on #601: the fallback repeats the call as the same method on a
    copy of its model - a plain function has none, so its error stands."""
    client, calls = _client(monkeypatch, {})
    with pytest.raises(type(_http_error(503))):
        client._call_with_quota_check(lambda m: (_ for _ in ()).throw(_http_error(503)), ["p"])
    assert llm_client.fallbacks_used() == []


def test_both_models_down_is_one_clear_error(monkeypatch):
    client, calls = _client(monkeypatch, {"main-model": _http_error(503),
                                          "alt-model": _http_error(502)})
    with pytest.raises(llm_client.ModelUnavailableError, match="both failed") as e:
        client._call_with_quota_check(client.llm.invoke, ["prompt"])
    assert "next run tries again" in str(e.value) and llm_client.fallbacks_used() == []


@pytest.mark.parametrize("status, raised", [(400, "BadRequestError"),
                                            (429, "QuotaExhaustedError")])
def test_a_refused_request_never_falls_back(status, raised, monkeypatch):
    """Another model does not fix a bad request or a quota."""
    client, calls = _client(monkeypatch, {"main-model": _http_error(status)})
    with pytest.raises(Exception) as e:
        client._call_with_quota_check(client.llm.invoke, ["prompt"])
    assert type(e.value).__name__ == raised and calls == ["main-model"]


def test_the_fallback_model_is_the_first_other_model(monkeypatch):
    client, _ = _client(monkeypatch, {}, fallback_env="main-model")   # same: LLM_MODEL
    monkeypatch.setenv("LLM_MODEL", "big-model")
    assert client.fallback_model_name() == "big-model"
    monkeypatch.setenv("LLM_MODEL", "main-model")
    assert client.fallback_model_name() is None                      # no other model
    probe, _ = _client(monkeypatch, {})
    probe.allow_fallback = False                                      # the health probe
    assert probe.fallback_model_name() is None
    monkeypatch.setattr(llm_client, "_resilience",
                        lambda: {"max_retries": 5, "request_timeout_s": 600.0, "fallback": False})
    assert _client(monkeypatch, {})[0].fallback_model_name() is None


def test_a_wrapped_outage_is_still_an_outage():
    """langchain-openai re-raises a 503 as its own subclass, with the
    provider's error as the cause."""
    class Wrapper(RuntimeError):
        pass
    try:
        try:
            raise _http_error(503)
        except Exception as inner:
            raise Wrapper("model call failed") from inner
    except Wrapper as e:
        assert llm_client.is_transient_provider_error(e)
    assert not llm_client.is_transient_provider_error(_http_error(400))


def test_agent5_reports_without_the_model_when_its_call_fails(monkeypatch, tmp_path, capsys):
    """G6: the provider and its fallback down - the results are still reported,
    worded by code, instead of no report at all."""
    import agents.agent5_reporter as a5
    from core.schemas import RunReport
    report = RunReport(total=2, passed=2, failed=0, pr_number=7)
    monkeypatch.setattr(a5, "parse_junit_xml", lambda p: report)
    monkeypatch.setattr(a5, "get_repo_host", lambda: SimpleNamespace(
        get_pr_changed_files=lambda n: []))
    monkeypatch.setattr(a5, "load_prompt", lambda: "{run_report_json}")

    class LLM:
        def __init__(self, *a, **k):
            pass

        def invoke_structured(self, **k):
            raise llm_client.ModelUnavailableError("'m' and its fallback 'n' both failed")
    monkeypatch.setattr(a5, "LLMClient", LLM)
    result = a5.run("S-1", tmp_path, dry_run=True)
    out = capsys.readouterr().out
    assert result["title"] == "All 2 tests passed"
    assert "Summary written without the model: the model call failed (ModelUnavailableError" in out


def test_agent1_scan_stops_red_when_the_provider_refuses(monkeypatch, capsys):
    import agents.agent1_analyst as a1
    tracker = SimpleNamespace(find_stories_to_process=lambda *a, **k: [
        {"key": "A-1", "status": "To Do", "summary": "s"},
        {"key": "A-2", "status": "To Do", "summary": "s"}])
    monkeypatch.setattr(a1, "get_tracker", lambda: tracker)
    monkeypatch.setattr(a1, "validate_required_env", lambda *a: None)
    ran = []

    def run(key, dry_run=False):
        ran.append(key)
        raise sb.BudgetExceeded(sb.PROVIDER, "the provider refuses")
    monkeypatch.setattr(a1, "run", run)
    monkeypatch.setattr(a1, "hand_back", lambda *a, **k: pytest.fail("never handed back"))
    monkeypatch.setattr(sys, "argv", ["agent1", "--scan"])
    with pytest.raises(SystemExit) as out:
        a1.main()
    assert out.value.code and ran == ["A-1"]
    assert "[BUDGET] the provider refuses" in capsys.readouterr().out


def test_agent0_scan_raises_a_provider_refusal_to_main(monkeypatch):
    import agents.agent0_impact as a0
    tracker = SimpleNamespace(find_stories_to_process=lambda *a, **k: [{"key": "A-1"}, {"key": "A-2"}])
    monkeypatch.setattr(a0, "analyse_and_publish", lambda *a, **k: (_ for _ in ()).throw(
        sb.BudgetExceeded(sb.PROVIDER, "the provider refuses")))
    with pytest.raises(sb.BudgetExceeded) as stop:
        a0.scan(tracker, None, None, {"enabled": True, "shadow_mode": False, "selection": {}},
                root=".")
    assert stop.value.scope == sb.PROVIDER
