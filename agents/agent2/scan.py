"""Scan and publish helpers: the dry-run preview, open pull requests and
unchanged files, revision branches, the blocked-story skip, PR titles and
notes, in-flight waits and the scan summary.

Part of Agent 2 (Coder), moved out of agents/agent2_coder.py with no change
(P1-10); agent2_coder re-exports every name, so callers keep using it."""
from __future__ import annotations

import logging
import re
from core.schemas import CodeGenerationOutput

logger = logging.getLogger("agent2_coder")   # the same log name as before


def _print_dry_run_preview(output: CodeGenerationOutput) -> None:
    """ASCII-safe preview of generated code (Windows cp1252 compatible)."""
    print("\n" + "=" * 60)
    print("DRY RUN -- Generated code preview")
    print("=" * 60)
    print(f"\n[Branch]    {output.branch_name}")
    print(f"[PR Title]  {output.pr_title}")
    print(f"[Feature]   {output.feature_name}")

    print(f"\n[PR Body]")
    print("-" * 60)
    print(output.pr_body.encode("ascii", "replace").decode("ascii"))

    if output.notes:
        print(f"\n[Notes from LLM]")
        print("-" * 60)
        print(output.notes.encode("ascii", "replace").decode("ascii"))

    for f in output.files:
        print(f"\n{'=' * 60}")
        status = "NEW" if f.is_new_file else "UPDATE"
        print(f"[FILE]  {f.file_path}  ({status})")
        if f.purpose:
            print(f"   Purpose: {f.purpose.encode('ascii', 'replace').decode('ascii')}")
        print(f"   Size: {len(f.content)} chars")
        print(f"   Preview (first 30 lines):")
        print(f"{'-' * 60}")
        lines = f.content.split("\n")
        for i, line in enumerate(lines[:30], 1):
            safe_line = line.encode("ascii", "replace").decode("ascii")
            print(f"   {i:3} | {safe_line}")
        if len(lines) > 30:
            print(f"   ... (and {len(lines) - 30} more lines)")


_CALL = re.compile(r"\.(\w+)\s*\(")


def methods_called_in_open_prs(host, dirs=("tests/", "pages/")) -> set | None:
    """Every method name an open pull request's added lines call (`.name(`),
    in its step definitions and page objects. None when the open pull
    requests cannot be read - the caller then orphans nothing."""
    found: set = set()
    try:
        for pr in host.list_open_prs(strict=True):
            for f in host.get_pr_changed_files(pr["number"]) or []:
                if not str(f.get("filename", "")).startswith(dirs):
                    continue
                for line in (f.get("patch") or "").splitlines():
                    if line.startswith("+") and not line.startswith("+++"):
                        found |= set(_CALL.findall(line))
    except Exception as e:                                         # noqa: BLE001
        logger.warning(f"Open pull requests could not be read ({e}); no page method "
                       "is orphaned this run.")
        return None
    return found


def unchanged_files_dropped(host, files) -> tuple:
    """(files to commit, paths left out): an existing file whose generated
    content equals main's is left out. A file that cannot be read is kept."""
    keep, unchanged = [], []
    for f in files:
        if not f.is_new_file:
            try:
                if host.get_file_content(f.file_path, branch="main") == f.content:
                    unchanged.append(f.file_path)
                    logger.info(f"{f.file_path}: generated exactly as on main - not committed")
                    continue
            except Exception:                                      # noqa: BLE001
                pass
        keep.append(f)
    return keep, unchanged


def unchanged_section(paths) -> str:
    """The pull request's note on planned files that needed no change."""
    if not paths:
        return ""
    return ("\n\n---\n## Planned, but unchanged\n\n"
            "The plan named these files; each already had everything this story needs, "
            "so they are not part of this pull request (any description of a change to "
            "them above does not apply):\n"
            + "".join(f"- `{p}`\n" for p in paths))


def _resolve_unused_revision_branch(gh, base_branch: str) -> str:
    """Find the lowest unused -revN suffix for a regeneration branch.

    Starts from rev2 (rev1 = original). Used so the original PR stays open
    as historical record while the regen creates a new branch + PR.
    """
    rev_n = 2
    while gh.branch_exists(f"{base_branch}-rev{rev_n}"):
        rev_n += 1
    return f"{base_branch}-rev{rev_n}"


# ---------------------------------------------------------------------------
# Incremental update flow (ai-update label) — surgical scenario splicing
# ---------------------------------------------------------------------------
def _find_unused_update_branch(gh, base_branch: str) -> str:
    """Find the lowest unused -updateN suffix for an incremental-update branch."""
    n = 2
    while gh.branch_exists(f"{base_branch}-update{n}"):
        n += 1
    return f"{base_branch}-update{n}"


def _refused_before(jira, story_id: str, input_fp: str) -> bool:
    """Did the final gate refuse this exact input before - with main unchanged
    where that refusal's fix lives? Jira reads only, no model call; fails open
    (an unreadable story runs).

    A refusal a person fixes on main (a method added to a reserved page
    object, a page or element added to the inventory) left the story skipped
    on every scan until someone ran Agent 2 by key: the story's text had not
    changed, and nothing linked the person's pull request to it. The blocked
    comment records that part of main (core.blocked.remedy_token); once it
    differs, the story runs again here as a normal first run."""
    from core import blocked
    try:
        comments = jira.get_comments(story_id)
        if not blocked.blocked_on(comments, input_fp):
            return False
        changed = blocked.remedy_changed(blocked.latest_head(comments, input_fp),
                                         blocked.remedy_digest)
        if changed:
            logger.warning(
                f"{story_id}: the final gate refused this input before, and what its fix "
                f"needed has changed on main since ({', '.join(changed)}). Running it "
                f"again as a first run.")
            return False
        logger.warning(
            f"{story_id}: the final gate refused this story and neither it nor "
            f"its test cases have changed since ({blocked.BLOCKED_MARKER} "
            f"inputs: {input_fp}), nor what its fix needs on main. Skipped - no model "
            f"call. Edit a test case or the story, merge the fix it names, or run "
            f"Agent 2 with its key, to try again.")
        return True
    except Exception as e:                                     # noqa: BLE001
        logger.warning(f"Could not read {story_id}'s comments ({e}); running it.")
    return False


# ---------------------------------------------------------------------------
# Core agent workflow
# ---------------------------------------------------------------------------
def title_for_story(title: str, story_id: str) -> str:
    """A pull request title names the story it belongs to, and no other key.

    The model picks keys from its input, where test-case keys outnumber the
    story's. Any other issue key in the title is removed (with the brackets or
    separators it leaves behind) and the story key is appended if absent, so
    the title, the branch and the board all name the same owner.
    """
    from integrations.tracker import key_regex
    keys = key_regex()
    text = title or ""
    for key in set(keys.findall(text)) - {story_id}:
        text = re.sub(rf"(?<![A-Za-z0-9_]){re.escape(key)}(?![A-Za-z0-9_])", "", text)
    text = re.sub(r"\(\s*[,;/&]*\s*\)|\[\s*[,;/&]*\s*\]", "", text)   # emptied brackets
    text = re.sub(r"([(\[])\s*[,;/&]\s*", r"\1", text)                  # leading separator
    text = re.sub(r"\s*[,;/&]\s*([)\]])", r"\1", text)                  # trailing separator
    text = re.sub(r"\s{2,}", " ", text).strip(" -:,;")
    if story_id not in keys.findall(text):
        text = f"{text} ({story_id})" if text else story_id
    return text


def branch_for_story(name: str, story_id: str, files=()) -> str:
    """The branch Agent 2 pushes names the story it belongs to - always.

    The plan's branch name is the model's, and three shapes reach here:
      - it names the story: kept as it is;
      - it names another key (a test case's - they outnumber the story's in
        the input): that key is replaced by the story's;
      - it names no key at all (a placeholder such as `auto/PRJ-STORY-x`, or
        no key): rebuilt as `<prefix><story>-<slug>`, the slug from the
        feature file the plan writes (else the name's own words), the prefix
        the name's own (`auto/` when it has none).
    A name is never a reason to fail a story whose code is otherwise ready:
    every agent after Agent 2 finds the story by the key in its branch.
    """
    from integrations.tracker import key_regex
    keys = key_regex()
    text = (name or "").strip()
    found = keys.search(text)
    if found:
        key = found.group(1)
        return text if key == story_id else text.replace(key, story_id, 1)
    prefix, _, tail = text.rpartition("/")
    prefix = f"{prefix}/" if prefix else "auto/"
    feature = next((str(getattr(f, "file_path", f)) for f in files or ()
                    if str(getattr(f, "file_path", f)).endswith(".feature")), "")
    words = feature.rsplit("/", 1)[-1][:-len(".feature")] if feature else tail
    slug = re.sub(r"[^a-z0-9]+", "-", words.lower()).strip("-")
    return f"{prefix}{story_id}-{slug}" if slug else f"{prefix}{story_id}"


def _run_notes_section() -> str:
    """What the reviewer must know about how this pull request was made: calls
    that ran on the fallback model, checks that could not run. "" if none."""
    from core.llm_client import fallback_note, skipped_checks_note
    note = fallback_note()
    return (f"\n\n---\n{note}\n" if note else "") + skipped_checks_note()


def _wait_for_in_flight(jira, story_id: str, dry_run: bool, files=(), scenarios=(),
                        inputs: str = "") -> dict:
    """Stop this story for now: another open pull request is changing what it
    needs (core/in_flight.py). Nothing is generated or committed and no label
    changes, so the next scan retries it. One Jira comment says why - posted
    once per reason, not on every 30-minute scan. Any model call already made
    (the plan) is recorded and the counter reset, so it never lands in the
    next story's numbers."""
    from core.in_flight import post_wait_once
    from core.llm_client import log_usage_summary, reset_usage
    files, scenarios = list(files), list(scenarios)
    prs = sorted({c["pr"] for c in files} | {s["pr"] for s in scenarios})
    for c in files:
        logger.warning(f"{story_id} waits: {c['path']} is being changed by open PR #{c['pr']}")
    for s in scenarios:
        logger.warning(f"{story_id} waits: {s['key']} ('{s['scenario']}') is already "
                       f"added by open PR #{s['pr']}")
    usage = log_usage_summary(f"story {story_id} (waiting)")
    reset_usage()
    if not dry_run:
        post_wait_once(jira, story_id, files, scenarios, inputs)
        if usage.get("llm_calls"):
            from core.usage_ledger import post_usage_to_story
            post_usage_to_story(story_id, "Agent 2 (Coder, waiting)", usage, jira=jira)
    return {"story_id": story_id, "status": "waiting_for_open_pr", "waiting_for": prs,
            "files_generated": 0}


def _last_in_flight_check(gh, jira, story_id: str, files, dry_run: bool, inputs: str = ""):
    """The wait result if another open pull request changes ANY file this run is
    about to commit, else None (F-1).

    The earlier checks look at the files the plan names and the owners' feature
    and step files. Other writers add files after them - a regeneration's or a
    change story's orphan cleanup comments methods out of page objects no plan
    named - and generation takes minutes, during which another pull request may
    open. So, right before the branch is created: a fresh snapshot of the open
    pull requests, against every file in the batch. Fails open, like every
    in-flight check."""
    from core import in_flight
    clashes = in_flight.file_conflicts([f.file_path for f in files],
                                       in_flight.snapshot(gh, story_id))
    return (_wait_for_in_flight(jira, story_id, dry_run, files=clashes, inputs=inputs)
            if clashes else None)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
_SCAN_MARKERS = {
    "pr_opened": "OK",
    "deferred": "DEFER",
    "skipped_all_duplicates": "SKIP",
    "waiting_for_open_pr": "WAIT",
    "blocked": "BLOCK",
    "failed": "FAIL",
}


def _scan_summary_lines(results: list[dict]) -> list[str]:
    """One line per story, saying what happened and - on failure - why.

    A scan of several stories used to end with `[FAIL] <STORY>: failed`.
    The reason was captured into the result dict by the loop's except clause
    and then never printed, so reading a multi-story run meant scrolling back
    through the log of every OTHER story to find the traceback.

    That matters more the more stories run at once, which is the whole point
    of scanning several.
    """
    counts: dict = {}
    for r in results:
        counts[r.get("status", "unknown")] = counts.get(r.get("status", "unknown"), 0) + 1

    tally = ", ".join(f"{n} {status.replace('_', ' ')}"
                      for status, n in sorted(counts.items()))
    lines = [f"Agent 2 scan finished - {len(results)} story/stories: {tally}"]

    for r in results:
        status = r.get("status", "unknown")
        marker = _SCAN_MARKERS.get(status, "??")
        story = r.get("story_id", "?")
        detail = ""
        if r.get("pr_url"):
            detail = f" -> {r['pr_url']}"
        elif r.get("branch_name"):
            detail = f" (branch {r['branch_name']})"
        lines.append(f"[{marker}] {story}: {status}{detail}")
        if r.get("not_automated"):
            lines.append(f"       not automated: {', '.join(r['not_automated'])} "
                         "(see the story's [agent2:incomplete] comment)")

        # The reason, on the line below, indented. One story's failure should
        # be readable without hunting for it among the others.
        error = (r.get("error") or "").strip()
        if error:
            first = error.splitlines()[0]
            lines.append(f"       {first[:300]}")
    return lines


def _print_scan_summary(results: list[dict]) -> None:
    lines = _scan_summary_lines(results)
    print("\n" + "=" * 60)
    for line in lines:
        print(f"   {line}" if not line.startswith("Agent 2") else f"[OK] {line}")
    print("=" * 60)

    # Also into the CI job summary, where a multi-story run is actually read.
    # Without this the only record is the log, and the log of a five-story
    # scan is long enough that nobody reaches the end of it.
    from core import ci_env

    summary = ["", "## Agent 2 (Coder)", "", lines[0], ""]
    summary += [f"- `{line}`" if line.startswith("[") else f"  - {line.strip()}"
                for line in lines[1:]]
    try:
        ci_env.add_summary("\n".join(summary))
    except Exception:                                     # noqa: BLE001
        logger.debug("could not write the scan summary to the job summary")


def plan_scan(passes, max_stories: int) -> tuple:
    """(to_run, deferred) for one scan (F-4).

    `passes` is [(mode, [story, ...])] in pass order (normal, regenerate,
    update). A story already taken by an earlier pass is not taken again (a
    selection that overlaps is a configuration slip, logged). At most
    `max_stories` are run - the budget is for the whole scan, not per pass;
    the rest are deferred with the reason: their labels are unchanged, so the
    next scan takes them. Returns ([(mode, story)], [(mode, story, why)])."""
    to_run, deferred, seen = [], [], set()
    for mode, stories in passes:
        for story in stories or []:
            if story["key"] in seen:
                logger.warning(
                    f"Skipping {story['key']} in the {mode} pass - already taken by an "
                    "earlier pass. Check config: each selection must require its own label.")
                continue
            seen.add(story["key"])
            if len(to_run) < max(0, int(max_stories)):
                to_run.append((mode, story))
            else:
                deferred.append((mode, story, f"over max_stories_per_run ({max_stories})"))
    return to_run, deferred
