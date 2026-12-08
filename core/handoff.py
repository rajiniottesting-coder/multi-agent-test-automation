"""An agent that leaves work for another agent starts it (settings: `handoff`).

Agents 1 and 2 were started by their schedules only. GitHub drops or delays
most scheduled runs of a quiet repository: on 3 Nov 2026 none of Agent 1's
scheduled runs had started by 14:00 IST, and over the two weeks before, about
4 of its 19 daily runs started, some hours late. A story released to Agent 1
waited hours, not the 30 minutes the schedule promised.

Now, after its run:
  Agent 0   starts Agent 1 when a story is waiting for it (Agent 0 released
            it, or a person labelled it);
  Agent 1   starts itself again while stories still wait - more than
            max_stories_per_run were waiting;
  Agent 2   the same.

"Waiting" is asked of the tracker with the started agent's OWN selections
(every `*selection` block under agents.<key> in config.yaml), so a start
never happens without work, and the started run scans exactly as its
schedule would. A run is started in scan mode with one input, `chain`: the
number of runs this hand-off has started in a row. At `handoff.max_chain` it
stops - the bound for a story that never leaves the queue. A run whose agent
failed starts nothing (the workflows run this step on success only), so a
failing story is retried by the schedule, as before, not in a loop.

Never fails the run it follows: a refused start is logged and reported, the
schedule still picks the work up. Generic: no application, project or story
name lives here; the workflow files are named in the settings.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def selections(agent_key: str, config: dict | None = None) -> list:
    """Every non-empty `*selection` block of agents.<agent_key>, `selection`
    first: Agent 2's normal, regenerate and update passes; Agent 1's one."""
    if config is None:
        from core import yaml_io
        from config.paths import CONFIG_YAML
        config = yaml_io.load_file(CONFIG_YAML) or {}
    block = ((config.get("agents") or {}).get(agent_key)) or {}
    names = sorted((k for k, v in block.items()
                    if k.endswith("selection") and isinstance(v, dict) and v),
                   key=lambda k: (k != "selection", k))
    return [block[k] for k in names]


def waiting(tracker, agent_key: str, config: dict | None = None, limit: int = 1) -> list:
    """Keys of stories waiting for the agent: up to `limit` per selection."""
    found = []
    for sel in selections(agent_key, config):
        for story in tracker.find_stories_to_process(sel, max_results=limit) or []:
            key = story.get("key") if isinstance(story, dict) else None
            if key and key not in found:
                found.append(key)
    return found


def project_inputs() -> dict:
    """The `project` input of a workflow started for this run's project: its
    folder (examples/<app>, scripts/qa_project.py), none for the root
    project - so the next agent runs on the same project."""
    from config.paths import PROJECT_PATH_IN_REPO
    return {"project": PROJECT_PATH_IN_REPO} if PROJECT_PATH_IN_REPO else {}


def parse_chain(raw) -> int:
    """The `chain` input as given: a schedule or a person gives none (0)."""
    try:
        return max(0, int(str(raw).strip() or 0))
    except (TypeError, ValueError):
        return 0


# Enough to see every story an agent's run could have taken (max_stories_per_run
# is single digits) plus the ones it left: progress is judged on this list.
PROGRESS_LIMIT = 50


_NOT_STARTED = {"queued", "pending", "waiting", "requested"}


def _run_waiting_to_start(host, workflow: str) -> bool:
    """A run of `workflow` the host has not started yet. False when the host
    cannot say - a start then goes ahead, as before."""
    runs = getattr(host, "get_workflow_runs", None)
    if runs is None:
        return False
    try:
        return any((r.get("status") or "") in _NOT_STARTED
                   for r in runs(workflow, "main", limit=10) or [])
    except Exception:                                              # noqa: BLE001
        return False


def start(tracker, host, agent_key: str, previous_chain=0, settings: dict | None = None,
          config: dict | None = None, dry_run: bool = False,
          waiting_before: list | None = None) -> dict:
    """Start `agent_key`'s workflow when stories wait for it.

    `waiting_before` - an agent starting ITSELF again passes what waited when
    its run began. It starts again only if that run took at least one of them
    (it is no longer waiting) and stories still wait: a story the agent skips -
    a blocked one, say - stays waiting, and starting again only repeats the
    skip. 3-4 Nov 2026: a blocked story kept Agent 2 restarting, five empty
    runs per scheduled run, until max_chain stopped it. Agent 0 starting Agent
    1 passes nothing: a story released to it is new work.

    {"started", "why", "chain", "waiting": [keys], "error" when a start was
    due and did not happen}. Never raises."""
    from core.ops_settings import section
    s = settings if settings is not None else section("handoff")
    chain = parse_chain(previous_chain) + 1
    out = {"agent": agent_key, "started": False, "chain": chain, "waiting": []}
    if not s.get("enabled"):
        return {**out, "why": "handoff.enabled is false"}
    workflow = (s.get("workflows") or {}).get(agent_key)
    if not workflow:
        return {**out, "why": f"no workflow for {agent_key} in handoff.workflows"}
    limit = 1 if waiting_before is None else PROGRESS_LIMIT
    try:
        out["waiting"] = waiting(tracker, agent_key, config, limit)
    except Exception as e:                                         # noqa: BLE001
        return {**out, "error": True, "why": f"could not ask the tracker what waits ({type(e).__name__}: {e})"}
    if not out["waiting"]:
        return {**out, "why": "no story waits for it"}
    if _run_waiting_to_start(host, workflow):
        # The repository host keeps ONE waiting run per workflow: a second
        # start replaces the first, cancelled without a word - on 4 Nov 2026
        # a run started by hand for one story was lost that way. The waiting
        # run takes the waiting stories; its own end starts the next.
        return {**out, "why": f"a run of {workflow} is already waiting to start - it takes "
                              "them (a second start would cancel it)"}
    if waiting_before is not None and not set(waiting_before) - set(out["waiting"]):
        return {**out, "why": "the run took none of the stories that waited when it began - "
                              "starting again would only repeat it (a story the agent skips, "
                              "a blocked one say, stays waiting); the schedule tries again"}
    # Asked after what waits: the cap is a warning only when it leaves a story
    # waiting for the schedule - a chain that ends with an empty queue is the
    # normal end (Agent 3's review of #248).
    if chain > int(s.get("max_chain") or 0):
        return {**out, "error": True, "why": f"{chain - 1} run(s) already started in a row "
                              f"(handoff.max_chain {s.get('max_chain')}) - the schedule "
                              "picks up what is left"}
    if dry_run:
        return {**out, "why": f"dry run: would start {workflow}"}
    dispatch = getattr(host, "dispatch_workflow", None)
    if dispatch is None:
        return {**out, "error": True, "why": "the repo host cannot start a workflow"}
    try:
        dispatch(workflow, "main", {"chain": str(chain), **project_inputs()})
    except Exception as e:                                         # noqa: BLE001
        return {**out, "error": True, "why": f"{workflow} not started ({type(e).__name__}: {e})"}
    return {**out, "started": True, "why": f"started {workflow} (run {chain} in a row)"}
