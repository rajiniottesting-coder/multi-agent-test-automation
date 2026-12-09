"""Budget preflight: a story starts a drafting or coding step only if the step
- and, for the story, the rest of its pipeline - fits what is left.

Before: the budgets stopped a run at the model call that crossed a limit, in
the middle of the work (Agent 2 held half-way), and a person learned the budget
was short only from the hold. Now, before Agent 1 drafts and before Agent 2
codes, the step is estimated (the 75th percentile of its recent successful
runs, else budget.estimates_usd): too little left of the story's budget - the
story is held with one `[budget:preflight]` comment saying the estimate, what
is left and what to raise; too little left of today's - it waits for tomorrow
(not held, not red), with one comment a day and a health alert.

Sandbox: the real JiraClient over a fake Jira, as test_spend_budget.py.
Generic names only.
"""
import sys
from types import SimpleNamespace

import pytest

from core import llm_client
from core import pipeline_health as ph
from core import spend_budget as sb
from core import usage_ledger as ul
from tests.sandbox.fake_jira import FakeJira, jira_client_over

STORY = "SBX-70"
ESTIMATES = {"agent1": 0.15, "agent2_initial": 1.10, "agent2_regenerate": 1.10,
             "agent2_update": 0.80, "agent3": 0.20, "agent5": 0.02}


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
    monkeypatch.setattr(ul, "_store_setting", lambda: request.param)
    fake = FakeJira()
    fake.add("Story", "A shopper pays", key=STORY, labels=["ai-processed", "human-approved"])
    jira = jira_client_over(fake, monkeypatch)
    monkeypatch.setattr("integrations.tracker.get_tracker", lambda *a, **k: jira)
    return fake, jira


def _limits(monkeypatch, **over):
    real = sb.section("budget")
    monkeypatch.setattr(sb, "settings", lambda: {**real, "estimates_usd": dict(ESTIMATES),
                                                 **over})


def _ledger(fake, usd, agent="Agent 2 (Coder, initial)"):
    fake.comments.setdefault(STORY, []).append(ul.format_usage_comment(
        agent, {"llm_calls": 1, "input_tokens": 1, "output_tokens": 1,
                "estimated_cost_usd": usd}))


def _code(jira, agent="Agent 2 (Coder, initial)"):
    with ul.story_usage(STORY, agent, jira=jira):
        sb.check_before_call()


def _comments(fake, marker):
    return [c for c in fake.comments.get(STORY, []) if c.startswith(marker)]


# ── the estimate ─────────────────────────────────────────────

def test_the_estimate_is_the_75th_percentile_of_recent_runs_else_the_default(monkeypatch):
    _limits(monkeypatch, preflight_samples=4, preflight_min_samples=3)
    keys = [f"runcost.2026120{d}.{int(u * 1e6)}.agent2_initial.x{d}"
            for d, u in [(1, 0.5), (2, 0.9), (3, 0.7), (4, 2.0), (5, 0.6)]]
    keys.append("runcost.20261205.9000000.agent3.y")             # another step
    usd, src = sb.estimate("agent2_initial", keys)
    # the last 4 by day: 0.6, 2.0, 0.7, 0.9 -> 75th percentile, nearest rank
    assert usd == 0.9 and "last 4 runs" in src
    assert sb.estimate("agent1", keys) == (0.15, "budget.estimates_usd")
    assert sb.estimate("agent3", keys) == (0.20, "budget.estimates_usd")   # 1 < 3 runs


def test_a_successful_run_is_recorded_for_the_estimates_and_a_failed_one_is_not(world):
    fake, jira = world
    ul.post_usage_to_story(STORY, "Agent 2 (Coder, initial)", {"estimated_cost_usd": 0.84},
                           jira=jira)
    ul.post_usage_to_story(STORY, "Agent 2 (Coder, initial) (failed)",
                           {"estimated_cost_usd": 0.3}, jira=jira)
    ul.post_usage_to_story(STORY, "Agent 0 (Impact Analyst)", {"estimated_cost_usd": 0.2},
                           jira=jira)
    keys = ph.record_keys(jira, sb.RUNCOST_PREFIX)
    assert [k.split(".")[2:4] for k in keys] == [["840000", "agent2_initial"]]
    # P2-19: each cost record names the framework version that spent it
    from core.version import __version__
    if ul.mode(jira) == "properties":                   # comments mode keeps no record
        entries = ul.read_properties(jira, STORY, ul.PROP_USAGE).values()
        assert entries and all(e.get("version") == __version__ for e in entries)


def test_nothing_is_recorded_when_the_budget_is_off(monkeypatch, world):
    fake, jira = world
    monkeypatch.setenv("PIPELINE_BUDGET", "off")
    assert sb.record_stage_cost(jira, "Agent 1 (Test Designer)", 0.1) is False


# ── the story ────────────────────────────────────────────────

def test_a_story_that_cannot_finish_is_held_before_it_starts(monkeypatch, world):
    fake, jira = world
    _limits(monkeypatch, per_story_usd=8.0, per_day_usd=1000.0)
    _ledger(fake, 7.0)                                     # 1.00 left; coding needs 1.32
    with pytest.raises(sb.BudgetPreflight) as stop:
        _code(jira)
    assert stop.value.level == "story" and not stop.value.waits
    assert stop.value.needed == pytest.approx(1.32) and stop.value.left == pytest.approx(1.0)
    assert llm_client.lifetime_calls() == 0, "nothing was spent"
    assert "budget-hold" in fake.issues[STORY]["labels"]
    (notice,) = _comments(fake, sb.PREFLIGHT_MARKER)
    assert "estimated at $1.32" in notice and "$1.00 is left" in notice
    assert "Agent 2 coding them: $1.10" in notice and "Agent 3 reviewing" in notice
    assert "remove the label" in notice and "budget" in notice.split("remove the label")[1][:30]
    # held like any hold: the next run stops at once, and no second notice
    with pytest.raises(sb.BudgetExceeded):
        _code(jira)
    assert len(_comments(fake, sb.PREFLIGHT_MARKER)) == 1


def test_removing_the_label_allows_one_more_budget_and_the_story_starts(monkeypatch, world):
    fake, jira = world
    _limits(monkeypatch, per_story_usd=8.0, per_day_usd=1000.0)
    _ledger(fake, 7.0)
    with pytest.raises(sb.BudgetPreflight):
        _code(jira)
    fake.issues[STORY]["labels"].remove("budget-hold")
    _code(jira)                                            # 7 spent of 7 + 8: fits


def test_a_story_one_budget_cannot_finish_says_to_raise_the_limit(monkeypatch, world):
    fake, jira = world
    _limits(monkeypatch, per_story_usd=1.0, per_day_usd=1000.0)
    with pytest.raises(sb.BudgetPreflight) as stop:
        _code(jira)                                        # needs 1.32, one budget is 1.00
    assert "raise budget.per_story_usd ($1.00) to at least $1.32" in str(stop.value)
    (notice,) = _comments(fake, sb.PREFLIGHT_MARKER)
    assert "raise budget.per_story_usd to at least $1.32 first" in notice


def test_drafting_a_story_costed_before_starts_a_new_attempt(monkeypatch, world):
    """Agent 1 drafting a story again restarts its ledger: the previous
    attempt's $9 must not hold it before it starts."""
    fake, jira = world
    _limits(monkeypatch, per_story_usd=8.0, per_day_usd=1000.0)
    _ledger(fake, 9.0)
    a = sb.assess(STORY, "agent1", jira)
    assert a["story_spent"] == 0.0 and a["story_allowance"] == 8.0 and a["fits_story"]
    assert [st for st, _u, _s in a["breakdown"]] == ["agent1", "agent2_initial", "agent3",
                                                     "agent5"]
    assert a["needed_story"] == pytest.approx(1.47)


def test_only_drafting_and_coding_are_preflighted(monkeypatch, world):
    fake, jira = world
    _limits(monkeypatch, per_story_usd=8.0, per_day_usd=1000.0)
    _ledger(fake, 7.9)
    with ul.story_usage(STORY, "Agent 0 (Impact Analyst)", jira=jira):
        pass                                               # no preflight for Agent 0
    assert not _comments(fake, sb.PREFLIGHT_MARKER)


def test_preflight_off_or_a_dry_run_changes_nothing(monkeypatch, world):
    fake, jira = world
    _limits(monkeypatch, per_story_usd=8.0, per_day_usd=1000.0, preflight=False)
    _ledger(fake, 7.5)
    _code(jira)
    _limits(monkeypatch, per_story_usd=8.0, per_day_usd=1000.0)
    with ul.story_usage(STORY, "Agent 2 (Coder, initial)", jira=jira, dry_run=True):
        pass
    assert "budget-hold" not in fake.issues[STORY]["labels"]


def test_an_unlimited_story_budget_always_fits(monkeypatch, world):
    fake, jira = world
    _limits(monkeypatch, per_story_usd=float("inf"), per_day_usd=float("inf"))
    _ledger(fake, 500.0)
    _code(jira)


# ── the day ──────────────────────────────────────────────────

def test_a_story_today_cannot_cover_waits_for_tomorrow(monkeypatch, world):
    fake, jira = world
    _limits(monkeypatch, per_story_usd=8.0, per_day_usd=10.0)
    day = sb.day_of(sb._now())
    ph.record(jira, sb.SPEND_PREFIX, [day, 9_500_000], {"usd": 9.5})   # $0.50 left today
    with pytest.raises(sb.BudgetPreflight) as stop:
        _code(jira)
    assert stop.value.level == "day" and stop.value.waits and not stop.value.stops_the_run
    assert stop.value.needed == pytest.approx(1.10)        # the step only, not the story
    assert "budget-hold" not in fake.issues[STORY]["labels"], "waiting is not a hold"
    (notice,) = _comments(fake, sb.PREFLIGHT_MARKER)
    assert f"day: {day}" in notice and "Waits for tomorrow" in notice
    assert "raise budget.per_day_usd" in notice
    alerts = [c.splitlines()[0] for k, d in fake.issues.items() if "pipeline-health" in d["labels"]
              for c in fake.comments.get(k, [])]
    assert f"[health:open] budget-preflight-{day}" in alerts
    # the same day: no second comment on the story
    sb.reset()
    with pytest.raises(sb.BudgetPreflight):
        _code(jira)
    assert len(_comments(fake, sb.PREFLIGHT_MARKER)) == 1


# ── the scans ────────────────────────────────────────────────

def _scan_agent2(monkeypatch, run):
    import agents.agent2_coder as a2
    tracker = SimpleNamespace()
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


def _wait(key):
    return sb.BudgetPreflight("day", "waits", story=key, needed=1.1, left=0.5, breakdown=[])


def test_agent2_scan_defers_a_waiting_story_and_codes_the_next(monkeypatch):
    def run(key, **kw):
        if key == "A-1":
            raise _wait(key)
        return {"story_id": key, "status": "pr_opened"}
    statuses, code = _scan_agent2(monkeypatch, run)
    assert statuses == {"A-1": "deferred", "A-2": "pr_opened"} and code == 0


def test_agent1_scan_skips_a_waiting_story_without_failing(monkeypatch):
    import agents.agent1_analyst as a1
    tracker = SimpleNamespace(find_stories_to_process=lambda *a, **k: [
        {"key": "A-1", "status": "To Do", "summary": "s"},
        {"key": "A-2", "status": "To Do", "summary": "s"}])
    monkeypatch.setattr(a1, "get_tracker", lambda: tracker)
    monkeypatch.setattr(a1, "validate_required_env", lambda *a: None)
    ran = []

    def run(key, dry_run=False):
        ran.append(key)
        if key == "A-1":
            raise _wait(key)
        return {"story_id": key, "story_summary": "s", "test_cases_generated": 1,
                "test_case_keys": ["A-3"], "status": "success"}
    monkeypatch.setattr(a1, "run", run)
    monkeypatch.setattr(sys, "argv", ["agent1", "--scan"])
    code = 0
    try:
        a1.main()
    except SystemExit as e:
        code = e.code or 0
    assert ran == ["A-1", "A-2"] and not code


# ── the estimate for a person ────────────────────────────────

def test_the_cli_says_whether_a_story_fits(monkeypatch, world, capsys):
    from scripts import budget_estimate as be
    fake, jira = world
    _limits(monkeypatch, per_story_usd=8.0, per_day_usd=1000.0)
    _ledger(fake, 7.0)
    assert be.main(["--story", STORY, "--stage", "agent2_initial"]) == 1
    out = capsys.readouterr().out
    assert "needed to finish      $1.32" in out and "DOES NOT FIT the story's budget" in out
    assert "budget-hold" not in fake.issues[STORY]["labels"], "the CLI only reads"
    assert be.stage_from_labels(["ai-processed"], {"completion_label": "ai-processed"}, {}) \
        == "agent2_initial"
    assert be.stage_from_labels([], {}, {}) == "agent1"
    assert be.stage_from_labels(["ai-processed", "ai-update"], {}, {}) == "agent2_update"


# ── housekeeping (found after #578: alerts and samples were kept for ever) ─────

def test_only_each_steps_newest_samples_are_kept(monkeypatch, world):
    fake, jira = world
    _limits(monkeypatch, preflight_samples=3)
    for d in range(1, 6):                                   # five agent2_initial runs
        ph.record(jira, sb.RUNCOST_PREFIX, [f"2026110{d}", 1_000_000 + d, "agent2_initial"], {})
    ph.record(jira, sb.RUNCOST_PREFIX, ["20260101", 200_000, "agent3"], {})   # rare, old
    ph.record(jira, "spend", ["20260101", 1], {})                            # not touched
    before = sb.estimate("agent2_initial", ph.record_keys(jira, sb.RUNCOST_PREFIX))
    assert sb.prune_stage_costs(jira) == 2
    keys = ph.record_keys(jira, sb.RUNCOST_PREFIX)
    assert sorted(k.split(".")[1] for k in keys if ".agent2_initial." in k) == \
        ["20261103", "20261104", "20261105"]
    assert any(".agent3." in k for k in keys), "a rarely run step keeps its sample"
    assert ph.record_keys(jira, "spend")
    assert sb.estimate("agent2_initial", keys) == before, "the estimate reads the same runs"


def test_a_past_days_preflight_alert_closes_today_s_stays(monkeypatch, world):
    from scripts import pipeline_health_check as script
    import datetime as dt
    fake, jira = world
    _limits(monkeypatch)
    now = dt.datetime.now(dt.timezone.utc)
    today = sb.day_of(now)
    ph.raise_alert(jira, "budget-preflight-20000101", "old day")
    ph.raise_alert(jira, f"budget-preflight-{today}", "today")
    script.housekeeping(jira, now)
    assert set(ph.open_alerts(jira)) == {f"budget-preflight-{today}"}


def test_pruning_never_raises():
    class Broken:
        def __getattr__(self, name):
            raise RuntimeError("tracker down")
    assert sb.prune_stage_costs(Broken()) == 0
