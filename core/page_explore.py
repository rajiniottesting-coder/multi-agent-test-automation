"""A page the inventory lacks, explored live and proposed - not a refusal (PW1).

WHY
    Agent 2 may use inventory keys only, and the inventory is curated. A story
    whose test cases need a page the inventory does not have was refused: the
    final gate (or the plan) named the page, the blocked comment told a person
    to add it by hand (scripts.plan_inventory), and nothing moved until
    someone did. Such a page is usually live already - linked from the
    application's own menu - and the nightly crawl reads only the pages the
    inventory lists, so it never finds it either.

WHAT
    When Agent 2 refuses a story for a page the inventory lacks, it records a
    request (core.blocked -> record_request) and the run's next step
    (scripts/explore_missing_pages.py), for each request:
      1. signs in as the nightly check does and collects the same-origin links
         on the inventory's pages that lead to no inventory page - never one
         whose path looks destructive (`explore_never_visit`: sign-out,
         delete ...), which is not visited, only listed;
      2. picks the link that opens the page: by name when the page Agent 2
         named matches exactly one link's path, else ONE light model call that
         reads the story, its test cases and the refusal against the links -
         and may answer that none fits;
      3. reads that page live with the nightly check itself
         (check_inventory_staleness --inventory <inventory + the page>
         --page <page> --compare): its elements, named and declared by the
         generator's own rules, signed in as the tests are;
      4. keeps them as the nightly inventory update keeps a new page's
         elements (core.inventory_update.build_update): the same refusal rules,
         no element without a durable handle, at most `explore_max_elements`;
      5. opens ONE pull request adding the page (never a second one for a
         story or page with one open, nor again for a story whose proposal a
         person closed without merging), and says so on the story.
    Merging that pull request starts Agent 2 on the story again
    (scripts/resume_explored_story.py, run by "Story Done on merge"). Nothing
    is merged by an agent: a person reviews the proposed page, as they review
    the nightly inventory update.

    A missing ELEMENT of a page the inventory has (the validator's unknown
    key, or a plan reason placing it "on <a known page>") is explored the same
    way, without the link step: that page is read live and the elements the
    nightly update would add - plus its headings and its template's list items
    - are proposed for it, in one pull request; merging it starts Agent 2 again.

    THE INVENTORY'S OWN SHAPE. A proposed page carries what the inventory's
    other pages carry: `url`, `components` (the story's Jira Components; else
    the words of the link that opened the page - the name the application's
    own menu gives it, as the other pages' components are named; else the page
    name in words), `elements`, and `multi_match` / `conditional` with their
    `multi_match_note` / `conditional_note` when it declares any. Keys added to
    a known page keep that page's entry as it is and only add to it.

    Not explored: a page no link leads to (reached only by a form or a
    script) - the story comment says so, and the hand route stays.

Pure logic here; the browser, the tracker and the repository host are in the
scripts. Nothing here names an application, a page or an element.
"""
from __future__ import annotations

import copy
import json
import logging
import re
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

MARKER = "[inventory-explore]"
_BODY = re.compile(re.escape(MARKER) + r" story: (\S+) page: ([a-z][a-z0-9_]*)")
REQUESTS_FILE = "reports/explore_requests.json"
_PAGE_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
_SKIP_HREF = ("#", "mailto:", "tel:", "javascript:")


# ── settings ────────────────────────────────────────────────────────────

def settings() -> dict:
    """`live_browser` in config.yaml over its defaults. A branch prefix holding
    an issue key is refused: merging it would move that story to Done."""
    from config import extract_jira_key
    from core.ops_settings import section
    s = section("live_browser")
    for key in ("explore_branch_prefix", "heal_branch_prefix"):
        if extract_jira_key(str(s.get(key) or "")):
            raise ValueError(f"live_browser.{key} {s[key]!r} contains an issue key: merging "
                             "it would close or report on that story")
    return s


# ── what a refusal asks for ─────────────────────────────────────────────

def _words(name: str) -> list:
    """A page name as a reason may write it: `order_history`, `order history`."""
    return [name, name.replace("_", " ")]


# The plan writes "needs <the element> on <page>, not in the app inventory" -
# or, in the model's own words, "... on the products page, neither of which is
# in the app inventory". The page is what follows the LAST "on" before the
# words that deny the inventory has it (core.blocked.says_not_in_inventory's
# reading, so the two never disagree): 17 Nov 2026, a reason in the second
# form was read as naming no page, so the element gap was never explored.
_ON = re.compile(r"\bon\s+(?:the\s+|its\s+|this\s+|that\s+|an?\s+)?", re.I)


def _on_phrase(text: str) -> str | None:
    """The words after the last "on" before the inventory-denial, lower-cased;
    None when the reason denies nothing or places it on nothing."""
    from core.blocked import denial_start
    t = str(text or "")
    end = denial_start(t)
    if end is None:
        return None
    ons = list(_ON.finditer(t[:end]))
    if not ons:
        return None
    return t[ons[-1].end():end].strip(" ,;:-").lower() or None
def _phrase_starts(phrase: str) -> list:
    """Where a page name may start in an on-phrase: the phrase itself, and -
    when its first word is a path the model wrote the code's way
    (`pages/orders`, `orders/archive`, `pages/orders_page.py`) - each of that
    path's segments, a page object's `_page` / `.py` ending left off (10 Dec
    2026: "... on pages/products, none of which are in the app inventory" was
    read as naming no page)."""
    out = [phrase]
    head, sep, rest = phrase.partition(" ")
    if "/" in head:
        for seg in (s for s in head.split("/") if s):
            seg = re.sub(r"(?:_page)?\.py$|_page$", "", seg)
            out.append(f"{seg}{sep}{rest}".strip())
    return out


# A page name the reason writes the code's way (`order_history`), which the link's
# path may carry: chosen by name, without a model call.
_SNAKE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")


def _names_known_page(text: str, pages) -> bool:
    """Does the reason place the missing thing on a page the inventory has?
    Read from the page it names ("... on <page>, not in the app inventory"):
    a known page at its start is a missing ELEMENT of that page. Without that
    phrase, any known page named anywhere counts - the cautious reading."""
    phrase = _on_phrase(text)
    if phrase:
        return any(re.match(rf"{re.escape(w)}(?![a-z0-9_])", start)
                   for start in _phrase_starts(phrase)
                   for p in pages for w in _words(str(p).lower()))
    low = (text or "").lower()
    return any(re.search(rf"(?<![a-z0-9_]){re.escape(w)}(?![a-z0-9_])", low)
               for p in pages for w in _words(str(p).lower()))


def known_page_of(text: str, pages) -> str | None:
    """The inventory page a reason places the missing thing on ("... on <page>,
    not in the app inventory", or any wording that denies the inventory has it),
    the longest name first; None when it names no known page there."""
    phrase = _on_phrase(text)
    if not phrase:
        return None
    for start in _phrase_starts(phrase):
        for p in sorted(pages, key=lambda n: -len(str(n))):
            if any(re.match(rf"{re.escape(w)}(?![a-z0-9_])", start)
                   for w in _words(str(p).lower())):
                return p
    return None


def requested(errors, inventory: dict) -> dict | None:
    """{"pages", "reasons", "known_pages"} when a refusal is for something the
    inventory lacks, else None.

    `pages`: the page names generated code used that the inventory does not
    have (the method-resolution validator's own reading - not a misspelling of
    a page it has). `reasons`: the plan's "not in the app inventory" reasons
    that name no page the inventory has. `known_pages`: {page the inventory has:
    [what is missing on it]} - a key the validator found on no page (not a
    misspelling), or a plan reason placing the missing thing on that page."""
    from core.blocked import says_not_in_inventory
    from validators.method_resolution_validator import (elements_missing_from_inventory,
                                                        pages_missing_from_inventory)
    pages = (inventory or {}).get("pages") or {}
    names = list(pages)
    errors = [str(e) for e in errors or []]
    wanted = pages_missing_from_inventory(errors, pages=names)
    reasons = [e[:400] for e in errors
               if says_not_in_inventory(e) and not _names_known_page(e, names)]
    known: dict = {}
    for item in elements_missing_from_inventory(errors, pages=pages):
        page, _, key = item.partition(".")
        if page in pages and key not in known.get(page, []):
            known.setdefault(page, []).append(key)
    for e in errors:
        page = known_page_of(e, names) if says_not_in_inventory(e) else None
        if page:
            known.setdefault(page, []).append(e[:300])
    if not wanted and not reasons and not known:
        return None
    return {"pages": wanted, "reasons": reasons, "known_pages": known}


def record_request(story_id: str, request: dict, path: str | Path = REQUESTS_FILE) -> None:
    """Add the story's request to the file the run's explore step reads (one
    entry per story; a later refusal of the same story in the run replaces it).
    Never raises: exploring is an offer, the refusal stands without it."""
    try:
        p = Path(path)
        try:
            entries = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            entries = []
        entries = [e for e in entries if isinstance(e, dict) and e.get("story") != story_id]
        entries.append({"story": story_id, **request})
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")
    except Exception as e:                                         # noqa: BLE001
        logger.warning("Exploration request for %s not recorded: %s", story_id, e)


def read_requests(path: str | Path = REQUESTS_FILE) -> list:
    try:
        entries = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [e for e in entries if isinstance(e, dict) and e.get("story")]


# ── the links ───────────────────────────────────────────────────────────

def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")


def never_visit(path: str, words) -> bool:
    """A path that would change the account or the session when opened."""
    low = _slug(path)
    return any(_slug(w) and _slug(w) in low for w in words or ())


def candidate_links(found: dict, inventory: dict, base_url: str, limit: int = 40,
                    never=()) -> tuple:
    """(candidates, not_visited): the same-origin pages the application links
    to that no inventory page's url (or `{template}`) matches, each
    {"path", "texts", "linked_from"}, most-linked first; and the paths left
    out because opening them would change the session or the account.

    `found`: {inventory page: [{"href", "text", "under"}]} read live on each
    page; a candidate carries "under" (the groups its links sit in) when
    any was read."""
    from inventory_tools.introspect import _ASSET, _path_pattern
    host = urlparse(base_url).netloc
    patterns = [_path_pattern((p or {}).get("url") or "/")
                for p in ((inventory or {}).get("pages") or {}).values()
                if isinstance(p, dict) and (p.get("url") or "").startswith("/")]
    rows: dict = {}
    skipped: set = set()
    for page in sorted(found or {}):
        for link in found[page] or []:
            href = str((link or {}).get("href") or "").strip()
            if not href or href.startswith(_SKIP_HREF):
                continue
            parsed = urlparse(href if "://" in href or href.startswith("//")
                              else base_url.rstrip("/") + "/" + href.lstrip("/"))
            if parsed.netloc and parsed.netloc != host:
                continue
            path = (parsed.path or "/").rstrip("/") or "/"
            if _ASSET.search(path) or any(p.match(path) for p in patterns):
                continue
            if never_visit(path, never):
                skipped.add(path)
                continue
            row = rows.setdefault(path, {"path": path, "texts": [], "linked_from": []})
            text = " ".join(str((link or {}).get("text") or "").split())[:80]
            if text and text not in row["texts"] and len(row["texts"]) < 3:
                row["texts"].append(text)
            # The group the link sits in ("Women" for its "Dress"): two links
            # reading the same text are told apart by it.
            under = " ".join(str((link or {}).get("under") or "").split())[:60]
            if under and under not in row.setdefault("under", []) and len(row["under"]) < 3:
                row["under"].append(under)
            if page not in row["linked_from"]:
                row["linked_from"].append(page)
    out = sorted(rows.values(), key=lambda r: (-len(r["linked_from"]), r["path"]))
    return out[:limit], sorted(skipped)


def names_in(reasons) -> list:
    """snake_case names the reasons write (a page as the code would name it)."""
    out = []
    for r in reasons or []:
        for n in _SNAKE.findall(str(r)):
            if n not in out:
                out.append(n)
    return out


def by_name(wanted, candidates, text: str = "") -> str | None:
    """The one candidate path whose last segment (or whole path) is a page
    name the generated code used, letter case and separators ignored."""
    names = {_slug(w) for w in wanted or () if _slug(w)}
    if not names:
        return None
    hits = [c["path"] for c in candidates or []
            if _slug(c["path"].rstrip("/").rsplit("/", 1)[-1]) in names
            or _slug(c["path"]) in names]
    if len(hits) == 1:
        return hits[0]
    if hits:
        return None
    # A name for a page TEMPLATE (`team_reports` for /team_reports/<x>):
    # every link under that parent is one of its pages. The one read is the
    # record the refusal names (`text`) - the first of them read at random
    # was a record the story does not use, and one the site redirects away
    # from cannot be read at all (10 Dec 2026); none named: no choice here
    # (the model reads the story).
    parents = [c["path"] for c in candidates or []
               if _slug(_parent(c["path"]).rsplit("/", 1)[-1]) in names]
    if not parents or len({_parent(h) for h in parents}) != 1:
        return None
    low = (text or "").lower()
    named = [p for p in parents if _record_named(p, low)]
    return named[0] if len(named) == 1 else None


def _record_named(path: str, low_text: str) -> bool:
    """Does the text name this path's record (its last segment, decoded, as
    whole words)?"""
    from urllib.parse import unquote
    words = " ".join(re.split(r"[\s_+-]+", unquote(path.rstrip("/").rsplit("/", 1)[-1]))).lower()
    return bool(words.strip()) and re.search(
        rf"(?<![a-z0-9]){re.escape(words.strip())}(?![a-z0-9])", low_text) is not None


def _parent(path: str) -> str:
    return (path or "").rstrip("/").rpartition("/")[0]


def family_of(path: str, candidates, min_members: int = 3) -> dict | None:
    """{"url", "sample", "members", "examples"} when `path` is one of several
    linked pages built from ONE template - at least `min_members` links under
    the same parent path, differing only in their last segment
    (/brand/a, /brand/b, ...): one inventory page `/brand/{brand_id}`, read at
    `path` (its `url_sample`), as a page per record is in the inventory
    (`/records/{record_id}`). Proposing one of them as a page of its own named
    after the record would fix the test on that record and leave the others
    unlisted. None for a page of its own (top-level path, or too few links).

    Pure: the links read live decide, no application name."""
    parent = _parent(path)
    if not parent or min_members < 2:
        return None
    members = [c["path"] for c in candidates or [] if _parent(c["path"]) == parent]
    if path not in members or len(members) < min_members:
        return None
    param = (_slug(parent.rsplit("/", 1)[-1]) or "item") + "_id"
    return {"url": f"{parent}/{{{param}}}", "sample": path, "members": len(members),
            "examples": members[:3],
            "second": next((m for m in members if m != path), "")}


def common_to_records(drift: dict, name: str, other: dict | None) -> tuple:
    """(drift, only_first): a page template read at two of its records keeps
    only the elements both readings give with the same selector. The rest -
    the first record's own heading ("<Group> - Acme Reports"), a link naming
    it - would give the template a key that matches one record only (10 Dec
    2026: a template was proposed with a heading key named after the record
    read). `only_first` is [{"element", "selector"}] for the pull request.
    `other` None (the second read failed): the first reading as it is."""
    if not other:
        return drift, []
    first = dict(((drift or {}).get("new_elements") or {}).get(name) or {})
    seconds = {(v.get("selector") if isinstance(v, dict) else v)
               for v in (((other.get("new_elements") or {}).get(name)) or {}).values()}

    def sel(v):
        return v.get("selector") if isinstance(v, dict) else v
    keep = {k: v for k, v in first.items() if sel(v) in seconds}
    only_first = [{"element": k, "selector": sel(v)} for k, v in first.items()
                  if sel(v) not in seconds]
    out = copy.deepcopy(drift)
    out.setdefault("new_elements", {})[name] = keep
    decl = (out.get("new_element_declarations") or {}).get(name)
    if isinstance(decl, dict):
        for k, v in list(decl.items()):
            if isinstance(v, list):
                decl[k] = [n for n in v if n in keep]
    return out, only_first


def link_prompt(template: str, story: dict, test_cases, wanted, reasons, candidates) -> str:
    def case(tc):
        return f"- {tc.get('key', '')} {tc.get('summary', '')}".rstrip()
    links = "\n".join(
        f"{i}. {c['path']} - link text: {', '.join(repr(t) for t in c['texts']) or '(none)'}"
        + (f" (under {', '.join(repr(u) for u in c['under'])})" if c.get("under") else "")
        + f" - on: {', '.join(c['linked_from'])}" for i, c in enumerate(candidates, 1))
    return (template
            .replace("{story_text}", f"Title: {story.get('summary', '')}\n\n"
                                     f"{(story.get('description') or '')[:3000]}")
            .replace("{test_cases}", "\n".join(case(t) for t in test_cases or []) or "(none)")
            .replace("{wanted}", ", ".join(wanted or []) or "(not named)")
            .replace("{reasons}", "\n".join(f"- {r}" for r in reasons or []) or "(none)")
            .replace("{links}", links or "(no link found)"))


def choose_link(llm, prompt: str, candidates) -> tuple:
    """(path, why) from one structured call; an answer naming no listed path
    is no answer."""
    from core.schemas import LinkChoice
    answer = llm.invoke_structured(
        system_prompt="You are a meticulous QA engineer mapping an application's pages.",
        user_prompt=prompt, output_schema=LinkChoice)
    path = (answer.path or "").strip()
    if path and path not in {c["path"] for c in candidates or []}:
        return "", f"the answer named {path!r}, which is not one of the links"
    return path, (answer.why or "").strip()


# ── the page ────────────────────────────────────────────────────────────

def page_name(wanted, path: str, inventory: dict, family: dict | None = None) -> str:
    """The name Agent 2's code used when it named exactly one, else one made
    from the path's last segment - for a page template (family_of), from its
    parent segment, never from the one record read; never a name the
    inventory has."""
    pages = set(((inventory or {}).get("pages") or {}))
    if len(wanted or []) == 1 and _PAGE_NAME.match(wanted[0]):
        base = wanted[0]
    elif family:
        base = _slug(_parent(family["url"]).rsplit("/", 1)[-1]) or "page"
    else:
        base = _slug((path or "").rstrip("/").rsplit("/", 1)[-1]) or "page"
        if not base[0].isalpha():
            base = f"page_{base}"
    name, n = base, 2
    while name in pages:
        name, n = f"{base}_{n}", n + 1
    return name


def with_page(inventory: dict, name: str, path: str, components=(), sample: str = "") -> tuple:
    """(inventory with an empty page `name` at `path`, refusal). The page is
    read live into it next; nothing else changes. A templated `path`
    (`/x/{x_id}`) carries `sample`, the concrete page it is read at."""
    from core.inventory_planned import _url_taken
    if not _PAGE_NAME.match(name or ""):
        return inventory, "page name must be lowercase snake_case"
    if name in ((inventory or {}).get("pages") or {}):
        return inventory, f"page {name!r} already exists"
    if not (path or "").startswith("/"):
        return inventory, "url must be a path starting with '/'"
    if "{" in path and not (sample or "").startswith("/"):
        return inventory, "a url template needs a concrete sample page"
    taken = _url_taken(inventory, path)
    if taken:
        return inventory, f"url {path!r} is already page {taken!r}"
    out = copy.deepcopy(inventory)
    entry = {"url": path, "components": list(components or []), "elements": {}}
    if "{" in path:
        entry["url_sample"] = sample
    out.setdefault("pages", {})[name] = entry
    return out, ""


def template_content(drift: dict, name: str, inventory: dict) -> tuple:
    """(drift with the page's template content among its new elements, rows).

    The nightly check lists an element another page's key already covers as
    shared, never added (a footer on every page). For a page read for the first
    time that is wrong when the covering key is a FAMILY (`multi_match`) of a
    page not declared `always`: the new page is built from the same template
    as that page - the same list markup - and the element is its own content.
    A page object reaches only its own page's keys, so without them the page
    was proposed with nothing a test needs (17 Nov 2026: every item of a
    list page read as shared with another page's list). Such elements are
    added under the generator's own names and selectors; a single key that
    covers them (a header, a form field) still marks shared chrome. One that
    is itself a family on this page - its selector read on several elements
    (`count`), or the covering family's own selector - is declared
    `multi_match` here too (15 Dec 2026: every item's details link,
    added as one key, was not)."""
    import copy as _copy
    out = _copy.deepcopy(drift or {})
    pages = (inventory or {}).get("pages") or {}
    declared = ((out.get("new_element_declarations") or {}).get(name) or {})
    shared = dict(declared.get("shared") or {})
    new = (out.setdefault("new_elements", {})).setdefault(name, {})
    rows = []
    for element, row in sorted(shared.items()):
        owner_page, _, owner_key = str((row or {}).get("covered_by") or "").partition(".")
        owner = pages.get(owner_page) or {}
        if owner.get("always") or owner_key not in set(owner.get("multi_match") or []):
            continue
        if element in new or not row.get("selector"):
            continue
        new[element] = row["selector"]
        shared.pop(element)
        family_selector = (owner.get("elements") or {}).get(owner_key)
        if int(row.get("count") or 1) > 1 or row["selector"] == family_selector:
            mm = declared.setdefault("multi_match", [])
            if element not in mm:
                mm.append(element)
        rows.append({"element": element, "selector": row["selector"],
                     "covered_by": row["covered_by"]})
    if rows:
        declared["shared"] = shared
        out.setdefault("new_element_declarations", {})[name] = declared
    return out, rows


# The notes every inventory page with these declarations carries (they are
# sent to the agents with the page).
MULTI_MATCH_NOTE = ("Keys whose selector matches SEVERAL elements - one per list item. Read "
                    "them with get_all_texts / get_count; to act on ONE member use "
                    "click_in_row(). Never click, fill or assert on the family as a whole.")
CONDITIONAL_NOTE = ("Hidden when the page was read: shown only after an interaction (an "
                    "expanded panel, an opened dialog). A tool that only navigates reads them "
                    "as absent - that is its reach, not a broken selector.")


def components_for(story_components, link_texts, name: str, inventory: dict | None = None,
                   root=None) -> list:
    """The page's `components`, named as the inventory's other pages are: the
    story's Components; else the words of the link that opened the page (the
    name the application's own menu gives it); else the page name in words.
    Never empty - a page without one widens Agent 0's layer 2 to the whole
    suite and is flagged by the onboarding check.

    With the `inventory` (and the project `root` for its notes modules), each
    story Component is resolved first (core.app_context.resolve_component_names):
    a misspelt, plural or aliased name is written as the project spells it, a
    new name as the story spells it, and one close to a known name but not
    clearly it is not written at all - a Jira typo never becomes an inventory
    name, where every later story would match it as correct."""
    named = [str(c).strip() for c in story_components or [] if str(c).strip()]
    if named and (inventory is not None or root is not None):
        matches = _resolve(named, inventory, root)
        named = [m.name if m.resolved else m.given for m in matches if m.how != "uncertain"]
    if named:
        return list(dict.fromkeys(named))
    for text in link_texts or []:
        words = link_words(text)
        if words and len(words) <= 40 and re.search(r"[A-Za-z]", words):
            return [words if any(ch.isupper() for ch in words) else words.title()]
    return [" ".join(w.capitalize() for w in name.split("_"))]


_COUNT = re.compile(r"[(\[]\s*\d+\s*[)\]]|(?<![\w.])\d+(?![\w.])")


def link_words(text) -> str:
    """A link's words as a name: a count badge the application prints next to
    it - `(6)`, `[12]`, a bare number - is not part of the name (10 Dec 2026: a
    page was named `(6) ACME`), and an all-capitals text written so only by
    CSS reads in title case."""
    words = " ".join(_COUNT.sub(" ", str(text or "")).split())
    if words.isupper() and len(words) > 3:
        words = words.title()
    return words


def _resolve(named, inventory, root) -> list:
    from core.app_context import (inventory_component_names, notes_module_names,
                                  resolve_component_names)
    notes = notes_module_names(Path(root) / "prompts" / "app_context") if root is not None else []
    return resolve_component_names(named, notes, inventory_component_names(inventory))


def component_notices_for(story_components, inventory: dict | None, root=None) -> list:
    """The lines the exploration pull request carries about the story's
    Components: each correction, each name not written, each new name."""
    from core.app_context import component_notices
    named = [str(c).strip() for c in story_components or [] if str(c).strip()]
    if not named:
        return []
    matches = _resolve(named, inventory, root)
    return component_notices(matches, include_new=False) + [
        f"Component `{m.given}` is new to the inventory - written as the story spells it; "
        f"check the spelling before merging." for m in matches if m.how == "new"]


def _with_notes(page: dict) -> dict:
    """Drop an empty declaration; give a declared one its note, as every other
    page has."""
    for key, note_key, note in (("multi_match", "multi_match_note", MULTI_MATCH_NOTE),
                                ("conditional", "conditional_note", CONDITIONAL_NOTE)):
        if not page.get(key):
            page.pop(key, None)
        elif not page.get(note_key):
            page[note_key] = note
    return page


def proposed(inventory: dict, updated: dict, name: str) -> dict:
    """The committed inventory with the explored page added - and nothing else
    changed, whatever else the read found."""
    out = copy.deepcopy(inventory)
    page = copy.deepcopy(((updated or {}).get("pages") or {}).get(name) or {})
    out.setdefault("pages", {})[name] = _with_notes(page)
    return out


def with_added(inventory: dict, updated: dict, page: str, rows) -> dict:
    """The committed inventory with only the `rows` the update added to known
    page `page` (their selectors and declarations): its other keys, notes and
    fields stay exactly as they are - no replacement, no removal."""
    out = copy.deepcopy(inventory)
    target = out["pages"][page]
    source = ((updated or {}).get("pages") or {}).get(page) or {}
    for row in rows or []:
        key = row["element"]
        target.setdefault("elements", {})[key] = row["selector"]
        for decl in ("multi_match", "conditional"):
            if key in (source.get(decl) or []) and key not in (target.get(decl) or []):
                target[decl] = list(target.get(decl) or []) + [key]
    _with_notes(target)
    return out


def parse_body(body: str) -> tuple | None:
    """(story, page) from an exploration pull request's body, or None."""
    m = _BODY.search(body or "")
    return (m.group(1), m.group(2)) if m else None


def render_body(story_id: str, name: str, path: str, how: str, upd, *,
                inventory_path: str, not_visited=(), template=(), components=(),
                component_notes=(), one_record=()) -> str:
    """The pull request's description: what was explored, why that page, and
    what was left out."""
    from core.inventory_update import _table
    el = ("Element", lambda r: f"`{r['element']}`")
    sel = ("Selector", lambda r: f"`{r['selector']}`")
    lines = [
        f"{MARKER} story: {story_id} page: {name}",
        "",
        f"## 🤖 A page the inventory lacked, explored live for {story_id}",
        "",
        f"Agent 2 could not code {story_id}: its test cases need a page `{inventory_path}` "
        f"does not have. The application links to it, so it was read live, signed in as "
        f"the tests are, and is proposed here as page `{name}` (`{path}`).",
        "",
        f"**Why this page:** {how}",
        "",
        *([f"**Components:** {', '.join(f'`{c}`' for c in components)}"
           + "".join(f"\n- {n}" for n in component_notes), ""] if components else []),
        "**Before merging:** open the page and check the names and selectors below "
        "(rename a key in this branch if a better name exists; add `components`, notes "
        "or `conditional` elements a crawler cannot see). Merging starts Agent 2 on "
        f"{story_id} again. Close this pull request if it is the wrong page - it is then not "
        "proposed again for this story - and add the page by hand "
        "(`python -m scripts.plan_inventory page ...`).",
        "",
    ]
    lines += _table("Elements added", upd.added, [el, sel])
    if template:
        owners = sorted({r["covered_by"] for r in template})
        lines += [f"**Same template as** {', '.join(f'`{o}`' for o in owners)}: "
                  f"{len(template)} element(s) above are this page's items of the list that "
                  "key covers on its own page. Declare one family key for them if a test "
                  "reads the list as a whole (the family's selector, in `multi_match`).", ""]
    lines += _table("Not added - no durable selector", upd.fragile, [el, sel],
                    "Only a fragile handle (a css fallback, one member pinned by `>> nth=`, "
                    "hidden when read). Add a test-id in the application or write the entry "
                    "by hand.")
    lines += _table("Not added - already covered on another page", upd.shared,
                    [el, sel, ("Covered by", lambda r: f"`{r['covered_by']}`")])
    lines += _table("Not added - over the limit (`live_browser.explore_max_elements`)",
                    upd.over_cap, [el, sel])
    lines += _table("Not added - one record's own (a second record's page has another)",
                    list(one_record), [el, sel],
                    "The page is a template: a key here would match the record read only. "
                    "A test checks such an element with its own record's words (a method "
                    "that takes them).")
    lines += _table("Not added - refused", upd.refused,
                    [el, sel, ("Reason", lambda r: r["refused"])])
    if not_visited:
        lines += ["**Links never opened** (they would change the session or the account, "
                  "`live_browser.explore_never_visit`): "
                  + ", ".join(f"`{p}`" for p in list(not_visited)[:20]), ""]
    lines += ["_Proposed by `scripts.explore_missing_pages` (PW1). Nothing is merged by an "
              "agent._"]
    return "\n".join(lines)


def render_elements_body(story_id: str, upds: dict, *, inventory_path: str, needs: dict,
                         templates: dict) -> str:
    """The pull request's description for elements added to pages the
    inventory has: what each refusal needed, and what each page got."""
    from core.inventory_update import _table
    el = ("Element", lambda r: f"`{r['element']}`")
    sel = ("Selector", lambda r: f"`{r['selector']}`")
    first = sorted(upds)[0]
    lines = [
        f"{MARKER} story: {story_id} page: {first}",
        "",
        f"## 🤖 Elements the inventory lacked, read live for {story_id}",
        "",
        f"Agent 2 could not code {story_id}: its test cases need element(s) of "
        f"{', '.join(f'`{p}`' for p in sorted(upds))} that `{inventory_path}` does not have. "
        "Each page was read live, signed in as the tests are; the elements below are added "
        "by the nightly inventory update's rules (durable selectors only), with the page's "
        "headings and its template's list items. Nothing else on the pages changes.",
        "",
        "**Before merging:** check that the element each test case needs is here and named "
        f"well (rename a key in this branch if needed). Merging starts Agent 2 on {story_id} "
        "again. Close this pull request if none is the element - it is then not proposed "
        "again for this story - and add it by hand (`python -m scripts.plan_inventory "
        "element ...`).",
        "",
    ]
    for page in sorted(upds):
        upd = upds[page]
        lines += [f"### Page `{page}`", "", "**What the refusal needed:**", ""]
        lines += [f"- {n}" for n in needs.get(page) or ["(not named)"]] + [""]
        lines += _table(f"Added to `{page}`", upd.added, [el, sel])
        if templates.get(page):
            owners = sorted({r["covered_by"] for r in templates[page]})
            lines += [f"**Same template as** {', '.join(f'`{o}`' for o in owners)}.", ""]
        lines += _table(f"Not added to `{page}` - no durable selector", upd.fragile, [el, sel])
        lines += _table(f"Not added to `{page}` - refused", upd.refused,
                        [el, sel, ("Reason", lambda r: r["refused"])])
    lines += ["_Proposed by `scripts.explore_missing_pages` (PW1). Nothing is merged by an "
              "agent._"]
    return "\n".join(lines)


def elements_comment(story_id: str, pages, pr_url: str, added: int) -> str:
    return (f"{MARKER} Agent 2 read {', '.join(f'`{p}`' for p in pages)} on the live "
            f"application for the element(s) this story needs: {added} element(s) are "
            f"proposed in {pr_url}. Check them and merge: merging starts Agent 2 on "
            f"{story_id} again. If none is the element, close the pull request and add it by "
            "hand (`python -m scripts.plan_inventory element ...`).")


def story_comment(story_id: str, name: str, path: str, pr_url: str, added: int) -> str:
    return (f"{MARKER} Agent 2 explored the page this story needs on the live application: "
            f"`{path}`, with {added} element(s), is proposed as inventory page `{name}` in "
            f"{pr_url}. Check it and merge it: merging starts Agent 2 on {story_id} again. "
            "If it is the wrong page, close the pull request and add the page by hand.")


def not_found_comment(why: str) -> str:
    return (f"{MARKER} Agent 2 looked for the page this story needs on the live "
            f"application and proposes nothing: {why}. Add the page by hand "
            "(`python -m scripts.plan_inventory page --page <page> --url /<path> "
            "--component \"<Component>\" --element <key>=\"<selector>\"`), then run Agent 2 "
            "with this story's key.")


def elements_not_found_comment(why: str) -> str:
    return (f"{MARKER} Agent 2 read the page(s) this story needs elements of on the live "
            f"application and proposes nothing: {why}. Add each element by hand (`python -m "
            "scripts.plan_inventory element --page <page> --key <key> --selector "
            "\"<selector>\"`), then run Agent 2 with this story's key.")
