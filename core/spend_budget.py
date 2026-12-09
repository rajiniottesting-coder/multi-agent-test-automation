"""Model spend budgets: per story and per day (F-24).

WHY
    Nothing limited what the pipeline could spend. A story stuck in a
    regenerate loop, or a busy day, ran until the provider's key budget was
    exhausted - twice ($30, then $15 caps) - and then EVERY agent stopped,
    including the reviews of unrelated pull requests.

WHAT (config.yaml `budget`, core/ops_settings.py)
    per_story_usd   a story's model cost since its ledger's last reset (the
                    usage ledger, core/usage_ledger.py) plus this run's.
    per_day_usd     the whole pipeline's cost today (`timezone`): EVERY model
                    call counts - story agents, reviews of framework PRs,
                    context and inventory proposals, Agent 0, the health check.
    warn_at         a pipeline health alert when the day passes this share;
                    Agent 5's cost line marks a story past it.

    Checked before EVERY model call (core.llm_client.LLMClient
    ._call_with_quota_check). Over a limit, BudgetExceeded is raised before the
    call - nothing is spent - and the message says which limit, how much, and
    what to do.

    BudgetExceeded derives from BaseException on purpose: the agents retry,
    repair and record failures with `except Exception`, and a budget stop
    caught there would be retried (each retry stopped again at no cost) and
    then reported as the wrong problem - a gate failure, a blocked story. Only
    the places that know what a stop means catch it: story_usage, the scan
    loops and the agents' entry points.

    A story over its budget is labelled `hold_label` (every agent's selection
    excludes it) with one `[budget:hold]` comment saying how much it spent.
    Removing the label allows it one more `per_story_usd`. A day over its
    budget opens a health alert; scans stop starting stories (green - the
    alert is the notice) and resume the next day.

    How the day is counted: each process records its spend at exit as one
    append-only record on the pipeline health issue
    (`spend.<YYYYMMDD>.<micro-USD>.<unique>`), so a day's total is one listing
    of keys and two runs never overwrite each other. A process reads the day's
    total once, at its first model call, and adds its own spend; runs going on
    at the same time are not seen until they finish, so the limit can be
    passed by what concurrent runs spend - bounded by one run each.

WHEN IT APPLIES
    In CI (GITHUB_ACTIONS=true) and never inside a pytest test, unless
    PIPELINE_BUDGET=on (force, e.g. a local run) or =off (disable). Without
    pricing (LLM_PRICE_*_PER_1M) no cost is known: nothing is enforced, and the
    log says so once.
"""
from __future__ import annotations

import atexit
import datetime as _dt
import logging
import math
import os
import re
import sys

from core.ops_settings import section

logger = logging.getLogger(__name__)

HOLD_MARKER = "[budget:hold]"
SPEND_PREFIX = "spend"
_HOLD_RE = re.compile(r"^\[budget:hold\]\s+spent:\s*([\d.]+)", re.M)


class BudgetExceeded(BaseException):
    """A model call was stopped by a spend budget. See the module docstring
    for why this is not an Exception."""

    def __init__(self, scope: str, message: str, story: str | None = None,
                 spent: float | None = None, limit: float | None = None):
        super().__init__(message)
        self.scope, self.story, self.spent, self.limit = scope, story, spent, limit

    @property
    def stops_the_run(self) -> bool:
        """No later model call of this run can succeed: the day's budget is
        reached (`day`), or the model provider refuses every call because its
        own key's credit is used up (`provider`, core.llm_client). A `story`
        stop holds that story only."""
        return self.scope in ("day", PROVIDER)


# The model provider refused the call for money (HTTP 402, or its budget /
# credit message): the key's own budget, outside this pipeline's. Every later
# call is refused too, so the run stops like a day stop - but red, because a
# person must act with the provider (raising per_day_usd changes nothing).
PROVIDER = "provider"


def _fresh_state() -> dict:
    return {"tracker": None, "tracker_failed": False, "day": None, "day_prior": None,
            "day_base": 0.0, "story": None, "recorded": 0.0, "registered": False,
            "warned": set(), "alerted": set()}


_state = _fresh_state()


def reset() -> None:
    """For tests: forget everything this process learned (and record nothing
    at exit)."""
    atexit.unregister(record_run)
    _state.clear()
    _state.update(_fresh_state())


def settings() -> dict:
    return section("budget")


def active() -> bool:
    forced = (os.getenv("PIPELINE_BUDGET") or "").strip().lower()
    if forced in ("off", "0", "false", "no"):
        return False
    if not settings().get("enabled", True):
        return False
    if forced in ("on", "1", "true", "yes"):
        return True
    return os.getenv("GITHUB_ACTIONS") == "true" and "PYTEST_CURRENT_TEST" not in os.environ


def _warn_once(key: str, message: str, *args) -> None:
    if key not in _state["warned"]:
        _state["warned"].add(key)
        logger.warning(message, *args)


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def day_of(now: _dt.datetime) -> str:
    """YYYYMMDD of `now` in the budget's time zone (UTC when unknown)."""
    tz_name = settings().get("timezone") or "UTC"
    try:
        from zoneinfo import ZoneInfo
        return now.astimezone(ZoneInfo(tz_name)).strftime("%Y%m%d")
    except Exception:                                              # noqa: BLE001
        _warn_once("tz", "budget.timezone %r is unknown; the day is counted in UTC.", tz_name)
        return now.astimezone(_dt.timezone.utc).strftime("%Y%m%d")


def _lifetime():
    from core import llm_client
    return llm_client.lifetime_cost_usd()


def _tracker():
    if _state["tracker"] is None and not _state["tracker_failed"]:
        try:
            from integrations.tracker import get_tracker
            _state["tracker"] = get_tracker()
        except Exception as e:                                     # noqa: BLE001
            _state["tracker_failed"] = True
            _warn_once("tracker", "Spend budget: no tracker (%s) - the day's spend is not "
                       "counted or recorded.", e)
    return _state["tracker"]


def current_tracker():
    """The tracker the budget reads and records with (built when needed)."""
    return _tracker()


def use_tracker(tracker) -> None:
    """Let the budget use the caller's tracker instead of building one."""
    if tracker is not None and _state["tracker"] is None:
        _state["tracker"] = tracker


# ── the day ───────────────────────────────────────────────────

def _micro(key: str, prefix: str) -> int:
    try:
        return int(key[len(prefix):].split(".")[1])
    except (IndexError, ValueError):
        return 0


def day_spent(tracker, day: str, issue: str | None = None) -> float | None:
    """USD recorded for `day` on the health issue, or None when unreadable."""
    from core import pipeline_health
    issue = issue or pipeline_health.issue_key(tracker, create=False)
    if issue is None:
        return 0.0
    from integrations.tracker import capability
    if capability(tracker, "property_keys") is None:
        return None
    prefix = f"{SPEND_PREFIX}.{day}."
    keys = pipeline_health.record_keys(tracker, SPEND_PREFIX, issue)
    return sum(_micro(k, SPEND_PREFIX + ".") for k in keys if k.startswith(prefix)) / 1_000_000


def spend_by_day(tracker, now: _dt.datetime, days: int = 7) -> list | None:
    """[{"day": "YYYY-MM-DD", "spent": USD}] for the last `days` days, oldest
    first, from ONE listing of the health issue's spend records (the admin
    page, P2-17). None when the records cannot be read."""
    from core import pipeline_health
    from integrations.tracker import capability
    if capability(tracker, "property_keys") is None:
        return None
    issue = pipeline_health.issue_key(tracker, create=False)
    keys = pipeline_health.record_keys(tracker, SPEND_PREFIX, issue) if issue else []
    totals: dict = {}
    for k in keys:
        part = k[len(SPEND_PREFIX) + 1:].split(".")[0]
        totals[part] = totals.get(part, 0) + _micro(k, SPEND_PREFIX + ".")
    out = []
    for back in range(days - 1, -1, -1):
        day = day_of(now - _dt.timedelta(days=back))
        out.append({"day": f"{day[:4]}-{day[4:6]}-{day[6:]}", "spent": totals.get(day, 0) / 1_000_000})
    return out


def day_summary(tracker, issue: str, now: _dt.datetime) -> dict | None:
    """{"day", "spent", "limit"} for the health issue's description."""
    s = settings()
    if not s.get("enabled", True):
        return None
    day = day_of(now)
    spent = day_spent(tracker, day, issue)
    if spent is None:
        return None
    return {"day": f"{day[:4]}-{day[4:6]}-{day[6:]}", "spent": spent,
            "limit": float(s["per_day_usd"])}


def _load_day(now: _dt.datetime) -> None:
    day = day_of(now)
    if _state["day"] == day:
        return
    # The first day this process sees owns everything it spent; when the day
    # turns while it runs, what it spent before belongs to the day before.
    _state["day_base"] = (_lifetime() or 0.0) if _state["day"] is not None else 0.0
    _state["day"] = day
    tracker = _tracker()
    _state["day_prior"] = day_spent(tracker, day) if tracker is not None else None
    if _state["day_prior"] is None:
        _warn_once("day", "Spend budget: today's spend cannot be read - only this run's own "
                   "spend counts toward budget.per_day_usd.")
    if not _state["registered"]:
        atexit.register(record_run)
        _state["registered"] = True


def record_run() -> bool:
    """Record this process's spend not yet recorded (at exit). Never raises."""
    try:
        spent = _lifetime()
        if spent is None or not active():
            return False
        delta = spent - _state["recorded"]
        if delta <= 0:
            return False
        tracker = _tracker()
        if tracker is None:
            return False
        from core import llm_client, pipeline_health
        value = {"usd": round(delta, 6), "calls": llm_client.lifetime_calls(),
                 "run": os.getenv("GITHUB_RUN_ID", ""), "workflow": os.getenv("GITHUB_WORKFLOW", ""),
                 "job": os.getenv("GITHUB_JOB", "")}
        if pipeline_health.record(tracker, SPEND_PREFIX,
                                  [day_of(_now()), int(round(delta * 1_000_000))], value):
            _state["recorded"] = spent
            return True
    except Exception as e:                                         # noqa: BLE001
        logger.warning("Spend not recorded: %s", e)
    return False


# ── the story ─────────────────────────────────────────────────

def hold_state(comments: list, labels: list, hold_label: str) -> tuple:
    """(spent at the last hold or None, held now?) from the comments after the
    ledger's last reset and the story's labels."""
    from core.usage_ledger import _comments_after_last_reset
    spent = None
    for body in _comments_after_last_reset(comments or []):
        m = _HOLD_RE.search(body or "")
        if m:
            spent = float(m.group(1))
    return spent, hold_label in (labels or [])


def begin_story(story_key: str, tracker=None) -> None:
    """Start counting `story_key`'s budget for the calls that follow."""
    _state["story"] = None
    if not story_key or not active():
        return
    s = settings()
    use_tracker(tracker)
    tracker = _tracker()
    if tracker is None:
        return
    try:
        from core.usage_ledger import aggregate_entries, story_ledger
        ledger = story_ledger(story_key, tracker)      # either store (F-31)
        prior = aggregate_entries(ledger["entries"]).get("total_cost_usd") or 0.0
        labels = (tracker.get_story(story_key) or {}).get("labels") or []
        held_at = ledger["holds"][-1] if ledger["holds"] else None
        held = s["hold_label"] in labels
    except Exception as e:                                         # noqa: BLE001
        logger.warning("Story budget of %s not read (%s); not enforced for it.", story_key, e)
        return
    _state["story"] = {"key": story_key, "prior": float(prior), "base": _lifetime() or 0.0,
                       "allowance": allowance(held_at, held, float(s["per_story_usd"])),
                       "tracker": tracker}


def unlimited(limit) -> bool:
    """True for a budget set to .inf in config.yaml: nothing is enforced and
    nothing reads "$inf" to a person."""
    return math.isinf(float(limit))


def more_after_release(per_story) -> str:
    """What removing the hold label allows, in words."""
    if unlimited(per_story):
        return "spend without a limit (budget.per_story_usd is unlimited)"
    return f"spend another ${float(per_story):.2f} (budget.per_story_usd)"


def allowance(held_at: float | None, held: bool, per_story: float) -> float:
    """What a story may spend now: one per_story budget; after a hold, what it
    had spent then - plus one more budget once a person removed the label."""
    if held_at is None:
        return per_story
    return held_at + (0.0 if held else per_story)


def end_story() -> None:
    _state["story"] = None


def ledger_reset(story_key: str) -> None:
    """The story's ledger restarts here ([LEDGER-RESET]): its budget restarts
    too - the discarded run's cost and any hold before it no longer count."""
    story = _state["story"]
    if story and story["key"] == story_key:
        story.update(prior=0.0, base=_lifetime() or 0.0,
                     allowance=float(settings()["per_story_usd"]))


def story_spent() -> float | None:
    """The current story's cost so far (ledger + this run), None when not counted."""
    story = _state["story"]
    spent = _lifetime()
    if not story or spent is None:
        return None
    return story["prior"] + spent - story["base"]


def hold_story(tracker, exc: BudgetExceeded) -> bool:
    """Label the story and post one `[budget:hold]` comment. Never raises."""
    if exc.scope != "story" or not exc.story:
        return False
    s = settings()
    try:
        labels = (tracker.get_story(exc.story) or {}).get("labels") or []
        if s["hold_label"] in labels:
            return False                                   # already held: nothing new to say
        from integrations.tracker import add_markdown_comment
        add_markdown_comment(tracker, exc.story, (
            f"{HOLD_MARKER} spent: {exc.spent:.4f} limit: {exc.limit:.2f}\n"
            f"Model spend for this story reached its budget: ${exc.spent:.2f} of "
            f"${exc.limit:.2f}. No agent works on it while it carries the label "
            f"`{s['hold_label']}`.\n"
            f"To continue: remove the label - the story may then "
            f"{more_after_release(s['per_story_usd'])}. To stop: nothing more to do."))
        tracker.add_label(exc.story, s["hold_label"])
        from core.usage_ledger import record_hold
        record_hold(exc.story, exc.spent, exc.limit, jira=tracker)   # read back with the ledger
        return True
    except Exception as e:                                         # noqa: BLE001
        logger.warning("Budget hold on %s not recorded: %s", exc.story, e)
        return False


# ── the check before every model call ────────────────────────

def _alert(alert_id: str, title: str, detail: str) -> None:
    if alert_id in _state["alerted"]:
        return
    _state["alerted"].add(alert_id)
    tracker = _tracker()
    if tracker is None:
        return
    try:
        from core import pipeline_health
        pipeline_health.raise_alert(tracker, alert_id, title, detail)
    except Exception as e:                                         # noqa: BLE001
        logger.warning("Budget alert %s not posted: %s", alert_id, e)


def check_before_call() -> None:
    """Raise BudgetExceeded when the next model call would start over a limit."""
    if not active():
        return
    spent = _lifetime()
    if spent is None:
        _warn_once("pricing", "Spend budget: LLM_PRICE_INPUT_PER_1M / LLM_PRICE_OUTPUT_PER_1M "
                   "are not set, so no cost is known and no budget is enforced.")
        return
    s = settings()
    now = _now()
    _load_day(now)
    day, per_day = _state["day"], float(s["per_day_usd"])
    # Without a readable day total only this process's own spend counts.
    today = (_state["day_prior"] or 0.0) + spent - _state["day_base"]
    when = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    if today >= per_day:
        _alert(f"budget-day-{day}", f"Daily model budget reached: ${today:.2f} of "
                                    f"${per_day:.2f} ({when})",
               "Agents stop before their next model call until the day ends "
               f"({s.get('timezone') or 'UTC'}); scans resume then. Pull request reviews "
               "wait too. To continue today, raise budget.per_day_usd in config.yaml.")
        _install_excepthook()
        raise BudgetExceeded(
            "day", f"Daily model budget reached: ${today:.2f} of ${per_day:.2f} on {when} "
                   f"(budget.per_day_usd). Runs resume when the day ends "
                   f"({s.get('timezone') or 'UTC'}), or raise budget.per_day_usd.",
            spent=today, limit=per_day)
    if today >= float(s["warn_at"]) * per_day:
        _alert(f"budget-warn-{day}", f"Model spend passed {float(s['warn_at']):.0%} of the "
                                     f"daily budget: ${today:.2f} of ${per_day:.2f} ({when})",
               "Nothing has stopped. At the limit, agents stop before their next model "
               "call until the day ends.")
    story = _state["story"]
    if story:
        total = story["prior"] + spent - story["base"]
        if total >= story["allowance"]:
            _install_excepthook()
            raise BudgetExceeded(
                "story", f"Story {story['key']} reached its model budget: ${total:.2f} of "
                         f"${story['allowance']:.2f} (budget.per_story_usd). It is held "
                         f"(label {s['hold_label']}); remove the label to let it "
                         f"{more_after_release(s['per_story_usd'])}.",
                story=story["key"], spent=total, limit=story["allowance"])


def _install_excepthook() -> None:
    """An uncaught budget stop prints its reason, not a traceback."""
    if getattr(sys.excepthook, "_budget", False):
        return
    previous = sys.excepthook

    def hook(kind, value, tb):
        if isinstance(value, BudgetExceeded):
            print(f"[BUDGET] {value}", file=sys.stderr)
            return
        previous(kind, value, tb)
    hook._budget = True
    sys.excepthook = hook


# ── preflight: will the story fit what is left? ──────────────
#
# WHY
#     The budgets above stop a run at the model call that crosses a limit - in
#     the middle of the work. Agent 2 held half-way leaves a story coded in
#     part and a person learning the budget was short only from the hold. A
#     story's cost is known well enough in advance (each agent's runs cost
#     about the same), so before Agent 1 drafts and before Agent 2 codes, the
#     run - and, for the story, every later step - is estimated and compared
#     with what is left. Not enough: the work does not start, and the person
#     is told the estimate, what is left and what to raise.
#
# THE ESTIMATE
#     Every successful run of a step records its cost on the pipeline health
#     issue (`runcost.<day>.<micro-USD>.<step>.<unique>`, keys only - one
#     listing reads them all). A step's estimate is the 75th percentile of its
#     last `preflight_samples` runs within `pipeline_health.spend_keep_days`;
#     with fewer than `preflight_min_samples`, `budget.estimates_usd`. Generic:
#     the steps are the pipeline's own agents, nothing names an application.

RUNCOST_PREFIX = "runcost"
PREFLIGHT_MARKER = "[budget:preflight]"
PREFLIGHT_PROPERTY = "budget.preflight"
PREFLIGHT = "preflight"

# The agent names the usage ledger records, by step.
STAGES = {
    "agent1": "Agent 1 (Test Designer)",
    "agent2_initial": "Agent 2 (Coder, initial)",
    "agent2_regenerate": "Agent 2 (Coder, regenerate)",
    "agent2_update": "Agent 2 (Coder, incremental update)",
    "agent3": "Agent 3 (Reviewer)",
    "agent5": "Agent 5 (Reporter)",
}
STAGE_WORDS = {
    "agent1": "Agent 1 drafting the test cases",
    "agent2_initial": "Agent 2 coding them",
    "agent2_regenerate": "Agent 2 regenerating the code",
    "agent2_update": "Agent 2 updating the code",
    "agent3": "Agent 3 reviewing the pull request",
    "agent5": "Agent 5 reporting the results",
}
# What follows a step until the story's pull request is reported.
AFTER = {"agent1": ["agent2_initial", "agent3", "agent5"],
         "agent2_initial": ["agent3", "agent5"],
         "agent2_regenerate": ["agent3", "agent5"],
         "agent2_update": ["agent3", "agent5"]}


class BudgetPreflight(BudgetExceeded):
    """A step not started: its estimate does not fit what is left.

    `level` "story": the story's budget cannot cover the step and the rest of
    its pipeline - held, a person decides. `level` "day": today's budget
    cannot cover the step - it waits for tomorrow (`waits`), not held."""

    def __init__(self, level: str, message: str, story: str, needed: float, left: float,
                 breakdown: list, spent: float | None = None, limit: float | None = None):
        super().__init__(PREFLIGHT, message, story=story, spent=spent, limit=limit)
        self.level, self.needed, self.left, self.breakdown = level, needed, left, breakdown

    @property
    def waits(self) -> bool:
        return self.level == "day"


def stage_of(agent_name: str) -> str | None:
    return next((k for k, v in STAGES.items() if v == agent_name), None)


def record_stage_cost(tracker, agent_name: str, usd) -> bool:
    """Remember one successful run's cost for the estimates. Never raises."""
    stage = stage_of(agent_name)
    try:
        if (stage is None or usd is None or float(usd) <= 0 or tracker is None
                or not active()):
            return False
        from core import pipeline_health
        done = pipeline_health.record(tracker, RUNCOST_PREFIX,
                                      [day_of(_now()), int(round(float(usd) * 1_000_000)), stage],
                                      {"usd": round(float(usd), 6), "agent": agent_name})
        if done:
            logger.info("Run cost recorded for the budget estimates: %s $%.4f", stage, float(usd))
        return done
    except Exception as e:                                         # noqa: BLE001
        logger.warning("Run cost of %s not recorded: %s", agent_name, e)
        return False


def prune_stage_costs(tracker, keep: int | None = None) -> int:
    """Keep each step's newest `keep` run costs (default
    budget.preflight_samples, the most estimate() reads) and delete the rest,
    so the health issue's record list stays short. By count, not by age: a
    step that runs rarely keeps its samples. Newest is the order estimate()
    reads them in (stage_samples). Never raises; returns how many went."""
    try:
        from core import pipeline_health as ph
        from integrations.tracker import capability
        n = int(keep if keep is not None else (settings().get("preflight_samples") or 20))
        deleter = capability(tracker, "delete_property")
        issue = ph.issue_key(tracker, create=False)
        if deleter is None or not issue:
            return 0
        by_stage: dict = {}
        for k in ph.record_keys(tracker, RUNCOST_PREFIX, issue):
            parts = k[len(RUNCOST_PREFIX) + 1:].split(".")
            if len(parts) >= 3 and parts[0].isdigit() and parts[1].isdigit():
                by_stage.setdefault(parts[2], []).append(((parts[0], int(parts[1])), k))
        gone = 0
        for rows in by_stage.values():
            for _order, k in sorted(rows, reverse=True)[max(n, 0):]:
                try:
                    deleter(issue, k)
                    gone += 1
                except Exception as e:                             # noqa: BLE001
                    logger.warning("Run cost record %s not deleted: %s", k, e)
        return gone
    except Exception as e:                                         # noqa: BLE001
        logger.warning("Run cost records not pruned: %s", e)
        return 0


def stage_samples(keys: list, stage: str) -> list:
    """[(day, usd)] of `stage`'s recorded runs, newest first, from record keys."""
    out = []
    for k in keys:
        parts = k[len(RUNCOST_PREFIX) + 1:].split(".")
        if len(parts) >= 3 and parts[2] == stage and parts[0].isdigit():
            try:
                out.append((parts[0], int(parts[1]) / 1_000_000))
            except ValueError:
                continue
    return sorted(out, reverse=True)


def p75(values: list) -> float:
    """The 75th percentile, nearest rank (a value that was actually spent)."""
    v = sorted(values)
    return v[max(0, math.ceil(0.75 * len(v)) - 1)]


def estimate(stage: str, keys: list | None = None) -> tuple:
    """(USD, where it comes from) for one run of `stage`."""
    s = settings()
    samples = stage_samples(keys or [], stage)[: int(s.get("preflight_samples") or 20)]
    if len(samples) >= int(s.get("preflight_min_samples") or 3):
        return p75([u for _d, u in samples]), f"75th percentile of its last {len(samples)} runs"
    default = float((s.get("estimates_usd") or {}).get(stage) or 0.0)
    return default, "budget.estimates_usd"


def assess(story_key: str, stage: str, tracker=None) -> dict:
    """What the story's next step needs and what is left - no side effect.

    {"stage", "breakdown": [(stage, usd, source)], "needed_now", "needed_story",
     "story_spent", "story_allowance", "story_left", "day_spent", "day_limit",
     "day_left", "fits_story", "fits_day"}. A limit that cannot be read, or one
    set to .inf, counts as enough."""
    s = settings()
    tracker = tracker or _tracker()
    from core import pipeline_health
    keys = pipeline_health.record_keys(tracker, RUNCOST_PREFIX) if tracker is not None else []
    breakdown = [(st, *estimate(st, keys)) for st in [stage, *AFTER.get(stage, [])]]
    needed_now = breakdown[0][1]
    needed_story = sum(u for _st, u, _src in breakdown)
    out = {"stage": stage, "breakdown": breakdown, "needed_now": needed_now,
           "needed_story": needed_story, "story_spent": None, "story_allowance": None,
           "story_left": None, "day_spent": None, "day_limit": float(s["per_day_usd"]),
           "day_left": None, "fits_story": True, "fits_day": True}
    story = _state["story"] if (_state["story"] or {}).get("key") == story_key else None
    if stage == "agent1" and tracker is not None:
        # Drafting a story that was costed before restarts its ledger (Agent 1
        # posts the reset inside its run): the new attempt starts from zero,
        # with one budget, and an earlier hold no longer counts.
        try:
            from core.usage_ledger import drafting_starts_a_new_attempt
            if drafting_starts_a_new_attempt(story_key, tracker):
                story = {"prior": 0.0, "base": _lifetime() or 0.0,
                         "allowance": float(s["per_story_usd"]), "key": story_key}
        except Exception as e:                                     # noqa: BLE001
            logger.warning("Story %s: previous attempt not read (%s).", story_key, e)
    if story is None and tracker is not None:
        try:
            from core.usage_ledger import aggregate_entries, story_ledger
            ledger = story_ledger(story_key, tracker)
            labels = (tracker.get_story(story_key) or {}).get("labels") or []
            story = {"prior": float(aggregate_entries(ledger["entries"]).get("total_cost_usd")
                                    or 0.0),
                     "base": 0.0, "allowance": allowance(
                         ledger["holds"][-1] if ledger["holds"] else None,
                         s["hold_label"] in labels, float(s["per_story_usd"]))}
        except Exception as e:                                     # noqa: BLE001
            logger.warning("Story budget of %s not read (%s) - preflight counts it as enough.",
                           story_key, e)
    if story is not None:
        # Counted as check_before_call counts it: the ledger plus this run so far.
        spent = (story["prior"] + (_lifetime() or 0.0) - story["base"] if story.get("key")
                 else story["prior"])
        out.update(story_spent=spent, story_allowance=story["allowance"])
        if not unlimited(story["allowance"]):
            out["story_left"] = story["allowance"] - spent
            out["fits_story"] = needed_story <= out["story_left"]
    if not unlimited(s["per_day_usd"]) and tracker is not None:
        use_tracker(tracker)
        _load_day(_now())               # as check_before_call counts the day
        if _state["day_prior"] is not None:
            today = _state["day_prior"] + (_lifetime() or 0.0) - _state["day_base"]
            out.update(day_spent=today, day_left=float(s["per_day_usd"]) - today)
            out["fits_day"] = needed_now <= out["day_left"]
    return out


def preflight(story_key: str, stage: str, tracker=None) -> dict | None:
    """Raise BudgetPreflight when `stage` should not start on `story_key`;
    return the assessment otherwise (None when the budget is not active).
    Called after begin_story, before the run's first model call."""
    if not active() or not settings().get("preflight", True) or stage not in STAGES:
        return None
    if _lifetime() is None:
        return None                                    # no pricing: nothing is known
    a = assess(story_key, stage, tracker)
    s = settings()
    logger.info("Budget preflight %s (%s): needs $%.2f now, $%.2f to finish the story; "
                "story left %s, day left %s.", story_key, stage, a["needed_now"],
                a["needed_story"],
                "unlimited" if a["story_left"] is None else f"${a['story_left']:.2f}",
                "unlimited" if a["day_left"] is None else f"${a['day_left']:.2f}")
    if not a["fits_story"]:
        short = (f" One budget is less than this story needs from here: raise "
                 f"budget.per_story_usd (${float(s['per_story_usd']):.2f}) to at least "
                 f"${a['needed_story']:.2f} first."
                 if a["needed_story"] > float(s["per_story_usd"]) else "")
        raise BudgetPreflight(
            "story",
            f"Story {story_key} not started: finishing it is estimated at "
            f"${a['needed_story']:.2f}, and ${max(a['story_left'], 0):.2f} is left of its "
            f"budget (${a['story_spent']:.2f} of ${a['story_allowance']:.2f} spent, "
            f"budget.per_story_usd).{short}",
            story=story_key, needed=a["needed_story"], left=a["story_left"],
            breakdown=a["breakdown"], spent=a["story_spent"], limit=a["story_allowance"])
    if not a["fits_day"]:
        raise BudgetPreflight(
            "day",
            f"Story {story_key} waits for tomorrow: {STAGE_WORDS[stage]} is estimated at "
            f"${a['needed_now']:.2f}, and ${max(a['day_left'], 0):.2f} is left of today's "
            f"budget (${a['day_spent']:.2f} of ${a['day_limit']:.2f}, budget.per_day_usd).",
            story=story_key, needed=a["needed_now"], left=a["day_left"],
            breakdown=a["breakdown"], spent=a["day_spent"], limit=a["day_limit"])
    return a


def stop_for_preflight(tracker, exc: BudgetPreflight) -> bool:
    """Tell the person, once. Story: hold the story (label + `[budget:preflight]`
    comment + the hold on the ledger, so removing the label allows one more
    budget, as for any hold). Day: one comment a day on the story and one
    pipeline health alert; the story is not held and is taken again tomorrow.
    Never raises."""
    s = settings()
    try:
        from integrations.tracker import add_markdown_comment, capability
        if exc.level == "story":
            labels = (tracker.get_story(exc.story) or {}).get("labels") or []
            if s["hold_label"] in labels:
                return False
            more = more_after_release(s["per_story_usd"])
            add_markdown_comment(tracker, exc.story, (
                f"{PREFLIGHT_MARKER} needed: {exc.needed:.4f} left: {exc.left:.4f}\n"
                f"Not started: the rest of this story is estimated at ${exc.needed:.2f}, "
                f"and ${max(exc.left, 0):.2f} is left of its model budget "
                f"(${exc.spent:.2f} of ${exc.limit:.2f} spent). Nothing was spent on it now, "
                f"so no step stops half-way. The estimate:\n{_lines_of(exc.breakdown)}\n\n"
                f"To continue: remove the label `{s['hold_label']}` - the story may then {more}"
                + (f"; that is still less than it needs, so raise budget.per_story_usd to at "
                   f"least ${exc.needed:.2f} first" if exc.needed > float(s["per_story_usd"])
                   else "")
                + ". To stop: nothing more to do."))
            tracker.add_label(exc.story, s["hold_label"])
            from core.usage_ledger import record_hold
            # The hold the ledger reads: removing the label allows one more budget.
            add_hold = record_hold(exc.story, exc.spent, exc.limit, jira=tracker)
            if not add_hold:   # comments mode: the ledger reads the hold comment
                add_markdown_comment(tracker, exc.story, (
                    f"{HOLD_MARKER} spent: {exc.spent:.4f} limit: {exc.limit:.2f}\n"
                    f"Held by the budget preflight above."))
            return True
        day = day_of(_now())
        get, put = capability(tracker, "get_property"), capability(tracker, "set_property")
        said = None
        if get is not None:
            try:
                said = (get(exc.story, PREFLIGHT_PROPERTY) or {}).get("day")
            except Exception:                                      # noqa: BLE001
                said = None
        if said != day:
            add_markdown_comment(tracker, exc.story, (
                f"{PREFLIGHT_MARKER} day: {day} needed: {exc.needed:.4f} left: {exc.left:.4f}\n"
                f"Waits for tomorrow: the next step is estimated at ${exc.needed:.2f}, and "
                f"${max(exc.left, 0):.2f} is left of today's model budget "
                f"(${exc.spent:.2f} of ${exc.limit:.2f}). Not started, so nothing stops "
                f"half-way; the first scan after the day ends "
                f"({s.get('timezone') or 'UTC'}) takes it. The estimate:\n"
                f"{_lines_of(exc.breakdown)}\n\nTo run it today: raise budget.per_day_usd."))
            if put is not None:
                put(exc.story, PREFLIGHT_PROPERTY, {"day": day})
        _alert(f"budget-preflight-{day}",
               f"Stories wait for tomorrow's model budget ({day[:4]}-{day[4:6]}-{day[6:]})",
               f"{exc.story} (and any other story found the same way today): the next step "
               f"is estimated at ${exc.needed:.2f}; ${max(exc.left, 0):.2f} is left of "
               f"budget.per_day_usd. They start after the day ends; raise the limit to run "
               f"them today.")
        return True
    except Exception as e:                                         # noqa: BLE001
        logger.warning("Budget preflight notice on %s not posted: %s", exc.story, e)
        return False


def _lines_of(breakdown: list) -> str:
    return "\n".join(f"* {STAGE_WORDS.get(st, st)}: ${usd:.2f} ({src})"
                     for st, usd, src in breakdown)
