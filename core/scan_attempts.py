"""Failed scan attempts per story (G8, 8 Dec 2026).

The scheduled scans (Agents 0, 1 and 2) retry a story that failed on the next
scan. A failure the next scan would only repeat - a bug, a story the code
cannot handle - was retried every 30 minutes until the story's spend budget
held it, with nothing on the story to say so. Each agent now counts a story's
failed scans in a row (a tracker property, one entry per agent); after
`scan_retries.max_failures` the story is held with `scan_retries.hold_label`
and one comment saying why. A person removes the label to retry.

An outage is not the story's fault and is never counted: the model provider
down (also after its fallback model), a dropped connection, a timeout, an
HTTP 5xx from the tracker or the repository host. A success clears the count.
Every function here is best-effort and never raises.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

PROPERTY = "ai-scan-failures"
HELD = "[scan:held]"


def settings() -> dict:
    from core.ops_settings import section
    return section("scan_retries")


def selection_without_held(selection: dict) -> dict:
    """`selection` with the hold label excluded - enforced here, so a
    deployment whose config predates it still skips a held story."""
    s = settings()
    label = s.get("hold_label")
    if not label or int(s.get("max_failures") or 0) <= 0:
        return selection
    excluded = list((selection or {}).get("excluded_labels") or [])
    if label not in excluded:
        excluded.append(label)
    return {**(selection or {}), "excluded_labels": excluded}


def _chain(error: BaseException):
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        yield error
        error = error.__cause__ or error.__context__


def is_outage(error: BaseException) -> bool:
    """A failure of a service the story does not control."""
    from core.llm_client import ModelUnavailableError, is_transient_provider_error
    if isinstance(error, ModelUnavailableError) or is_transient_provider_error(error):
        return True
    for e in _chain(error):
        if isinstance(e, (ConnectionError, TimeoutError)):
            return True
        try:
            import requests
            if isinstance(e, (requests.exceptions.ConnectionError, requests.exceptions.Timeout)):
                return True
        except ImportError:                                        # pragma: no cover
            pass
        status = getattr(e, "status_code", None)
        status = status if status is not None else getattr(e, "status", None)
        if isinstance(status, int) and status >= 500:
            return True
    return False


def _memory(tracker, story: str) -> tuple:
    """(memory dict, setter) - (None, None) when the tracker keeps no properties."""
    from integrations.tracker import capability
    get, put = capability(tracker, "get_property"), capability(tracker, "set_property")
    if get is None or put is None:
        return None, None
    value = get(story, PROPERTY)
    return (value if isinstance(value, dict) else {}), put


def record_failure(tracker, story: str, agent: str, error: BaseException,
                   dry_run: bool = False) -> bool:
    """Count a failed scan of `story` by `agent`; hold it at max_failures.
    True when it was held now."""
    s = settings()
    limit, label = int(s.get("max_failures") or 0), s.get("hold_label")
    if dry_run or limit <= 0 or not label or is_outage(error):
        return False
    try:
        memory, put = _memory(tracker, story)
        if memory is None:
            return False
        from core.redaction import redact
        reason = redact(f"{type(error).__name__}: {error}")
        reason = reason if len(reason) <= 400 else reason[:397].rstrip() + "..."
        count = int((memory.get(agent) or {}).get("count", 0)) + 1
        if count < limit:
            memory[agent] = {"count": count, "last": reason}
            put(story, PROPERTY, memory)
            logger.warning("%s: %s failed %d scan(s) in a row (held at %d).",
                           story, agent, count, limit)
            return False
        # Cleared before the hold: removing the label starts a fresh count.
        memory.pop(agent, None)
        put(story, PROPERTY, memory)
        tracker.add_label(story, label)
        from integrations.tracker import add_markdown_comment
        add_markdown_comment(tracker, story, (
            f"{HELD} {agent} failed on this story in {count} scans in a row and will not "
            f"retry it on its own: the same failure keeps coming back.\n\n"
            f"Last error: {reason}\n\nThe run logs say more. Remove `{label}` to retry."))
        logger.error("%s: held with %s after %d failed scans by %s.", story, label, count, agent)
        return True
    except Exception as e:                                         # noqa: BLE001
        logger.warning("Failed scan of %s not counted: %s", story, e)
        return False


def record_success(tracker, story: str, agent: str, dry_run: bool = False) -> None:
    """A success clears `agent`'s count for `story`."""
    if dry_run or int(settings().get("max_failures") or 0) <= 0:
        return
    try:
        memory, put = _memory(tracker, story)
        if memory and agent in memory:
            memory.pop(agent)
            put(story, PROPERTY, memory)
    except Exception as e:                                         # noqa: BLE001
        logger.warning("Scan count of %s not cleared: %s", story, e)
