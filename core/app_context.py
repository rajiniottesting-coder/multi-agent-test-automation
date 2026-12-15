"""
Application Under Test (AUT) — centralized config loader.

This module is the SINGLE place where agents read information about the
application being tested. It reads the `app_under_test` block from
config.yaml and exposes typed accessors for:
  - reference files (feature/step-def/page-object the LLM mimics)
  - reserved paths (files Agent 2 must never overwrite)
  - the page inventory JSON (selectors, methods, pages)
  - the base URL and app name

Why this module exists:
    Before this refactor, agent code had hardcoded paths like
    "features/login.feature" and "app_inventory/<app>.json" baked
    into Python files. That made the framework specific to one application.

    Now those values come from config, and any agent that needs them
    calls into this module. To onboard a new app, you edit config.yaml
    — never agent code.

Usage:
    from core.app_context import AppContext
    ctx = AppContext.load()
    ref_files = ctx.load_reference_files()       # {feature, step_def, page_object}
    inv = ctx.load_page_inventory_json()         # raw JSON string for prompts
    paths = ctx.reserved_paths_normalized()      # set of "feat/x.feature" strings
    name = ctx.name                              # "MyApp" / "AcmePortal" / etc.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from core import yaml_io

from config.paths import CONFIG_YAML, PAGES_DIR, PROJECT_ROOT

logger = logging.getLogger(__name__)


def discover_page_objects(pages_dir: Path, project_root: Path,
                          reserved: set[str]) -> list[str]:
    """Page objects already committed, as project-relative paths (sorted).

    A page object that exists has methods other stories' step definitions
    call. Regenerating it whole for a new story can drop one of them and
    break those tests. Every existing page object is therefore extendable:
    a later story may ADD methods but never recreate the file.

    Left out: reserved files (never touched at all) and `*base_page.py`,
    which holds the universal helpers every page inherits.
    """
    if not pages_dir.is_dir():
        return []
    found = []
    for path in sorted(pages_dir.glob("*_page.py")):
        if path.name.endswith("base_page.py"):
            continue
        rel = _normalize_path(path.relative_to(project_root).as_posix())
        if rel not in reserved:
            found.append(rel)
    return found


def _normalize_path(p: str) -> str:
    """Convert backslashes to forward slashes and strip leading ./ — for
    case-insensitive comparison against LLM-generated file paths.

    This is the same normalization Agent 2 used to inline; pulled here
    so reserved-path checks always use the same logic.
    """
    return p.replace("\\", "/").lstrip("./")


def _norm_component(name: str) -> str:
    """Normalize a component name for case/space/hyphen-insensitive matching.

    Same normalization used by Agent 1's module-wise app-context loader
    (backlog 2.1), so a story's Jira Components select inventory pages and
    app-context modules identically. "User Management" -> "user_management".
    """
    return name.strip().lower().replace(" ", "_").replace("-", "_")


# ─────────────────────────────────────────────────────────────
# Component names: one resolver for every reader and writer
# ─────────────────────────────────────────────────────────────
#
# A story's Jira Components choose the notes modules (prompts/app_context/),
# the inventory pages and the impact candidates, and name the notes file a
# merged story's facts go to and a new inventory page's `components`. Matched
# letter for letter, a Component spelt `Invoice` (or `invoce`) beside a notes
# file `invoices.md` and inventory pages tagged `Invoices` selected nothing:
# every module and page was read, and the notes addition offered a second file
# named after the misspelling. Every place now resolves the story's names
# through resolve_component_names(): first against the notes modules, then
# against the inventory's Component names; the project's own spelling wins.

#: How each name was resolved. `exact` differs at most in letter case, spaces,
#: hyphens or underscores; `plural` also in singular/plural; `alias` by the
#: `components.aliases` table in config.yaml; `typo` is the one clearly closest
#: known name. Nothing is guessed for `uncertain` (close to a known name, or to
#: two, but not clearly one of them) or `new` (far from every known name).
RESOLVED = ("exact", "plural", "alias", "typo")


def _singular(word: str) -> str:
    """One English plural rule, applied to both names compared, so only that
    they agree matters: categories/category, boxes/box, addresses/address,
    invoices/invoice; status, analysis, access keep their s."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("sses", "shes", "ches", "xes", "zes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def _component_key(name: str) -> str:
    """The key two Component names are compared by: _norm_component (letter
    case, spaces, hyphens) with every word singular."""
    return "_".join(_singular(w) for w in _norm_component(str(name or "")).split("_") if w)


@dataclass(frozen=True)
class ComponentMatch:
    """One Component name as given (the story's), and the project's name for it."""
    given: str
    name: Optional[str]          # the notes module's or inventory's spelling; None if not resolved
    how: str                     # one of RESOLVED, or "uncertain" / "new"
    source: str = ""             # "notes" or "inventory" - which list matched
    candidates: tuple = ()       # the close names, for `uncertain`

    @property
    def resolved(self) -> bool:
        return self.how in RESOLVED

    @property
    def corrected(self) -> bool:
        """Resolved to a name spelt differently from the story's."""
        return self.resolved and self.how != "exact"


def component_settings() -> dict:
    """The `components` block of config.yaml over its defaults (never raises)."""
    from core.ops_settings import section
    s = section("components")
    aliases = s.get("aliases") if isinstance(s.get("aliases"), dict) else {}
    return {"aliases": {str(k): str(v) for k, v in aliases.items() if k and v},
            "typo_similarity": float(s.get("typo_similarity", 0.85)),
            "new_name_below": float(s.get("new_name_below", 0.7)),
            "from_story_text": bool(s.get("from_story_text", True))}


def _edits(a: str, b: str) -> int:
    """Insertions, deletions, substitutions and swaps of two neighbouring
    letters that turn `a` into `b` (optimal string alignment distance)."""
    prev2, prev = None, list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if (prev2 is not None and i > 1 and j > 1 and a[i - 1] == b[j - 2]
                    and a[i - 2] == b[j - 1]):
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        prev2, prev = prev, cur
    return prev[len(b)]


def _similarity(a: str, b: str) -> float:
    """1 - edits / the longer length: one slip in a seven-letter name is 0.86."""
    if not a and not b:
        return 1.0
    return 1.0 - _edits(a, b) / max(len(a), len(b))


def _one_slip(given: str, known: str) -> bool:
    """One letter left out, added, or two neighbours swapped, in a name of five
    letters or more: `logn`, `serch`. Not one letter CHANGED in a short name -
    two different words often differ just so (`dates`/`rates`)."""
    for a, b in ((_component_key(given), _component_key(known)),
                 (_norm_component(given), _norm_component(known))):
        if max(len(a), len(b)) >= 5 and _edits(a, b) == 1 and (
                len(a) != len(b) or sorted(a) == sorted(b)):
            return True
    return False


def _closeness(given: str, known: str) -> float:
    """The better of the two readings - by the singular keys, and by the names
    as written (a slip in a plural ending, `invocies`, would otherwise be
    singularised into something else first)."""
    return max(_similarity(_component_key(given), _component_key(known)),
               _similarity(_norm_component(given), _norm_component(known)))


def _match_in(given: str, names, aliases: dict, typo: float, new_below: float,
              source: str) -> ComponentMatch:
    """`given` against one list of known names (pure)."""
    known: dict = {}
    for n in names or ():
        if str(n or "").strip():
            known.setdefault(_component_key(n), str(n).strip())
    by_norm = {_norm_component(n): n for n in known.values()}
    norm, key = _norm_component(given), _component_key(given)
    if norm in by_norm:
        return ComponentMatch(given, by_norm[norm], "exact", source)
    alias = next((t for a, t in aliases.items() if _component_key(a) == key), None)
    if alias is not None and _component_key(alias) in known:
        return ComponentMatch(given, known[_component_key(alias)], "alias", source)
    if key in known:
        return ComponentMatch(given, known[key], "plural", source)
    if not known or not key:
        return ComponentMatch(given, None, "new", source)
    scored = sorted(((_closeness(given, n), n) for n in known.values()), reverse=True)
    best, best_name = scored[0]
    close = tuple(n for s, n in scored if s >= best - 0.05 and s >= new_below)
    # A typo is one name, clearly the closest; a very short name is never
    # read as a typo, and one slip from a short known name is not new either
    # (`inq` beside `ink`): nothing is guessed.
    if len(close) == 1 and len(key) >= 4 and (best >= typo or _one_slip(given, best_name)):
        return ComponentMatch(given, best_name, "typo", source)
    short = [n for n in known.values()
             if min(len(key), len(_component_key(n))) < 4 and _edits(key, _component_key(n)) <= 1]
    if best >= new_below or short:
        return ComponentMatch(given, None, "uncertain", source, close or tuple(short) or (best_name,))
    return ComponentMatch(given, None, "new", source)


def resolve_component_names(components, notes_names=(), inventory_names=(),
                            settings: Optional[dict] = None) -> list[ComponentMatch]:
    """[ComponentMatch] for each non-empty Component, in order, duplicates once.

    Check 1 - the notes modules (prompts/app_context/<name>.md); check 2, for a
    name check 1 does not resolve - the inventory pages' `components`. Each
    check ignores letter case, spaces, hyphens and singular/plural, applies the
    `components.aliases` table, and reads a misspelling as the one clearly
    closest name (`components.typo_similarity`). The name returned is the
    inventory's spelling when it has the same name, so a notes module and the
    pages it serves are always named alike. Pure: the callers pass the names."""
    s = settings or component_settings()
    aliases, typo, new_below = s["aliases"], s["typo_similarity"], s["new_name_below"]
    inv_by_key: dict = {}
    for n in inventory_names or ():
        if str(n or "").strip():
            inv_by_key.setdefault(_component_key(n), str(n).strip())
    out, seen = [], set()
    for given in components or ():
        g = str(given or "").strip()
        if not g or g in seen:
            continue
        seen.add(g)
        m1 = _match_in(g, notes_names, aliases, typo, new_below, "notes")
        if m1.resolved:
            name = inv_by_key.get(_component_key(m1.name)) or _words(m1.name)
            out.append(ComponentMatch(g, name, m1.how, "notes"))
            continue
        m2 = _match_in(g, inventory_names, aliases, typo, new_below, "inventory")
        if m2.resolved:
            out.append(m2)
            continue
        if "uncertain" in (m1.how, m2.how):
            close = tuple(dict.fromkeys(
                [_words(c) for c in m1.candidates] + list(m2.candidates)))
            out.append(ComponentMatch(g, None, "uncertain", "", close))
        else:
            out.append(ComponentMatch(g, None, "new", ""))
    return out


def _words(name: str) -> str:
    """A notes module's stem as words when it is all lower case
    (`user_management` -> `User Management`); any other name as it is."""
    text = str(name).strip()
    if text == text.lower():
        return " ".join(w.capitalize() for w in text.replace("-", "_").split("_") if w)
    return text


def matched_names(matches: list[ComponentMatch]) -> list[str]:
    """The names to match pages and modules by: the project's name where one was
    resolved, else the story's own (it then matches what it matched before)."""
    return list(dict.fromkeys(m.name if m.resolved else m.given for m in matches))


def component_notices(matches: list[ComponentMatch], include_new: bool = True) -> list[str]:
    """One line per name a person should look at in Jira (empty when none)."""
    out = []
    for m in matches:
        if m.corrected:
            why = {"plural": "singular/plural", "alias": "components.aliases in config.yaml",
                   "typo": "closest match"}[m.how]
            out.append(f"Component `{m.given}` read as `{m.name}` ({why}) - "
                       f"rename it in the tracker to match.")
        elif m.how == "uncertain":
            out.append(f"Component `{m.given}` is close to "
                       f"{' and '.join(f'`{c}`' for c in m.candidates)} but not clearly one "
                       f"of them - nothing was guessed; check its name in the tracker.")
        elif m.how == "new" and include_new:
            out.append(f"Component `{m.given}` matches no notes module and no inventory "
                       f"Component - read as a new name; check it in the tracker if it is not one.")
    return out


_LOGGED: set = set()


def log_component_notices(matches: list[ComponentMatch], where: str = "") -> None:
    """Each notice once per process (several readers resolve the same story)."""
    for line in component_notices(matches):
        if line not in _LOGGED:
            _LOGGED.add(line)
            logger.warning("%s%s", f"{where}: " if where else "", line)


def notes_module_names(folder: Path) -> list[str]:
    """The notes modules' names (file stems), core.md left out."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    return [p.stem for p in sorted(folder.glob("*.md")) if _norm_component(p.stem) != "core"]


def inventory_component_names(inventory: Optional[dict]) -> list[str]:
    """Every Component name the inventory's pages carry, first spelling kept."""
    pages = (inventory or {}).get("pages") if isinstance(inventory, dict) else None
    out: dict = {}
    for page in (pages or {}).values():
        if isinstance(page, dict):
            for c in page.get("components") or []:
                if str(c or "").strip():
                    out.setdefault(_component_key(c), str(c).strip())
    return list(out.values())


def project_inventory(root: Path) -> Optional[dict]:
    """The configured inventory under `root` (config.yaml's inventory_file,
    relative), or None when it is not there or not readable."""
    import json
    try:
        aut = (yaml_io.load_file(CONFIG_YAML) or {}).get(
            "app_under_test") or {}
        path = Path(root) / str(aut.get("inventory_file") or "")
        if not aut.get("inventory_file") or not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception as e:                                         # noqa: BLE001
        logger.debug("inventory under %s not read for Component names: %s", root, e)
        return None


def resolve_project_components(components, root: Path = PROJECT_ROOT,
                               inventory: Optional[dict] = None) -> list[ComponentMatch]:
    """resolve_component_names() against the project at `root`: its notes
    modules and its inventory (`inventory` when the caller holds it)."""
    root = Path(root)
    if inventory is None:
        inventory = project_inventory(root)
    return resolve_component_names(
        components, notes_module_names(root / "prompts" / "app_context"),
        inventory_component_names(inventory))


# ── X11: a story's scope, and the scope of each feature file ──────────────
# A story's Components choose the notes modules, the inventory pages and (X11)
# the existing scenarios Agents 1 and 2 are shown. A story with no Component
# used to get all of them, so its prompts grew with the whole application.
# Now its Components are first read from its own text: the inventory pages and
# notes modules it names (`Contact Us`, `contact us page`, `log in` for a
# `login` page). Nothing named - everything, as before. Only ever used to
# choose what to READ: never written to the tracker.

_WORD = re.compile(r"[a-z0-9]+")


def _phrase(name) -> list[str]:
    return [_singular(w) for w in _WORD.findall(str(name or "").lower().replace("_", " "))]


def _phrase_in(phrase: list[str], words: list[str]) -> bool:
    """The phrase's words in the text, in order - or its letters written as
    one to three words (`log in` for `login`, `contactus` for `contact us`)."""
    compact = "".join(phrase)
    if len(compact) < 3:
        return False
    n = len(phrase)
    for i in range(len(words)):
        if words[i:i + n] == phrase:
            return True
        joined = ""
        for j in range(i, min(i + 3, len(words))):
            joined += words[j]
            if joined == compact:
                return True
            if len(joined) >= len(compact):
                break
    return False


def components_named_in(text, inventory: Optional[dict], notes_names=()) -> list[str]:
    """The Components a story's text names: every Component of an inventory
    page whose key or Component it names (`always` pages - the menu - left
    out: every story uses them), then each notes module it names. In
    inventory order; [] when it names none."""
    words = [_singular(w) for w in _WORD.findall(str(text or "").lower())]
    found: list = []
    keys: set = set()

    def add(name):
        k = _component_key(name)
        if k and k not in keys:
            keys.add(k)
            found.append(str(name).strip())

    pages = (inventory or {}).get("pages") if isinstance(inventory, dict) else None
    for key, page in (pages or {}).items():
        if not isinstance(page, dict) or page.get("always"):
            continue
        comps = [c for c in page.get("components") or [] if str(c or "").strip()]
        if any(_phrase_in(_phrase(n), words) for n in [key, *comps]):
            for c in comps:
                add(c)
    for stem in notes_names or ():
        if _phrase_in(_phrase(stem), words):
            add(stem)
    return found


def start_page_components(inventory: Optional[dict]) -> list[str]:
    """The Components of the inventory page at the application's root path
    ("/" or empty), `always` pages left out; [] when there is none."""
    from urllib.parse import urlparse
    pages = (inventory or {}).get("pages") if isinstance(inventory, dict) else None
    for page in (pages or {}).values():
        if not isinstance(page, dict) or page.get("always"):
            continue
        url = str(page.get("url") or "").strip()
        path = urlparse(url).path if "://" in url else url
        if url and path in ("", "/"):
            return [c for c in page.get("components") or [] if str(c or "").strip()]
    return []


@dataclass(frozen=True)
class StoryScope:
    """What a story's prompts are scoped by. `components` () means everything;
    `source`: "tracker" (the story's Components), "story text" (read from its
    text - X11) or "none"."""
    components: tuple
    source: str

    @property
    def names(self) -> Optional[list]:
        return list(self.components) or None


def story_scope(components, text, root: Path = PROJECT_ROOT,
                inventory: Optional[dict] = None) -> StoryScope:
    """The story's Components when it has any; else the ones its text names
    (`components.from_story_text`, on by default); else none - everything."""
    given = tuple(str(c).strip() for c in components or [] if str(c or "").strip())
    if given:
        return StoryScope(given, "tracker")
    if not component_settings().get("from_story_text", True):
        return StoryScope((), "none")
    root = Path(root)
    if inventory is None:
        inventory = project_inventory(root)
    named = components_named_in(text, inventory,
                                notes_module_names(root / "prompts" / "app_context"))
    if named:
        # The start page (the inventory page at "/") comes too: a test opens
        # there whatever page the story is about, and a story seldom names it
        # (replayed on the committed stories, 7 Dec 2026: "open the Test
        # Cases page from the top menu" starts on the home page).
        for c in start_page_components(inventory):
            if _component_key(c) not in {_component_key(n) for n in named}:
                named.append(c)
        logger.info("Story scope: the story has no Component; its text names %s", named)
        return StoryScope(tuple(named), "story text")
    logger.info("Story scope: no Component on the story and none named in its text - "
                "every module, page and scenario is read.")
    return StoryScope((), "none")


_INVENTORY_PAGE = re.compile(r"^\s*INVENTORY_PAGE\s*(?::\s*\w+\s*)?=\s*[\"']([^\"']+)[\"']", re.M)


def page_fixtures(root: Path) -> dict:
    """{page-object fixture name: inventory page} - class `XyzPage` <-> fixture
    `xyz_page`, the page from the class's INVENTORY_PAGE."""
    import ast
    out: dict = {}
    for py in sorted((Path(root) / "pages").glob("*.py")):
        try:
            source = py.read_text(encoding="utf-8")
            tree = ast.parse(source)
        except (OSError, SyntaxError):
            continue
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                m = _INVENTORY_PAGE.search(ast.get_source_segment(source, node) or "")
                if m:
                    out[re.sub(r"(?<!^)(?=[A-Z])", "_", node.name).lower()] = m.group(1)
    return out


def step_file_fixtures(path: Path) -> set:
    """Every argument name of every function in a step-definition file."""
    import ast
    try:
        tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return set()
    return {a.arg for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            for a in node.args.args}


def components_of_pages(inventory: dict, names) -> tuple[list, list]:
    """(Components, pages): the inventory `components` of each named page, in
    order, and the pages that gave them. `always` pages (the menu - every
    story uses them) and names that are not inventory pages are left out."""
    page_map = (inventory or {}).get("pages") or {}
    pages, comps = [], []
    for name in names or []:
        spec = page_map.get(name) if name else None
        if not isinstance(spec, dict) or spec.get("always"):
            continue
        pages.append(name)
        comps += [c for c in spec.get("components") or [] if c and c not in comps]
    return comps, sorted(set(pages))


def feature_components(root: Path = PROJECT_ROOT, inventory: Optional[dict] = None) -> dict:
    """{feature file name: its Components}, read from what its steps use:
    tests/step_defs/test_<stem>.py, its page-object fixtures, their inventory
    pages' `components`. [] for a feature whose pages cannot be read."""
    root = Path(root)
    if inventory is None:
        inventory = project_inventory(root)
    by_fixture = page_fixtures(root)
    out: dict = {}
    for path in sorted((root / "features").glob("**/*.feature")):
        fixtures = step_file_fixtures(root / "tests" / "step_defs" / f"test_{path.stem}.py")
        out[path.name] = components_of_pages(
            inventory, [by_fixture.get(fx) for fx in sorted(fixtures)])[0]
    return out


def feature_files_in_scope(components, root: Path = PROJECT_ROOT,
                           inventory: Optional[dict] = None) -> Optional[set]:
    """The feature files a story scoped by `components` is shown the
    scenarios of: each whose Components share one with the story's, and each
    whose Components cannot be read (never hidden for want of a reading).
    None - every file - when there are no Components, or no feature file has
    any of them (a Component the tests do not use yet hides nothing)."""
    if not components:
        return None
    root = Path(root)
    if inventory is None:
        inventory = project_inventory(root)
    keys = {_component_key(n) for n in matched_names(
        resolve_project_components(list(components), root, inventory))}
    keys.discard("")
    if not keys:
        return None
    by_file = feature_components(root, inventory)
    sharing = {name for name, comps in by_file.items()
               if any(_component_key(c) in keys for c in comps)}
    if not sharing:
        return None
    return sharing | {name for name, comps in by_file.items() if not comps}


def select_note_modules(folder: Path, components: Optional[list[str]] = None) -> list[Path]:
    """The app-context modules a story's Components select - the one rule for
    every reader of `prompts/app_context/` (Agent 1's draft, Agent 0's context
    update):

      - `core.md` always, first, when it exists;
      - plus one `<component>.md` per Component, resolved by
        resolve_component_names() against the modules, then the inventory's
        Component names (letter case, spaces, hyphens, singular/plural, the
        aliases table, one clear misspelling: `Invoice` and `invoce` both select
        invoices.md);
      - a story with no Components, or whose Components match no module, gets
        ALL modules - a safe default that never silently drops context.

    Unmatched Components beside matched ones are logged and skipped."""
    import logging as _logging
    log = _logging.getLogger(__name__)
    module_files = {_component_key(p.stem): p for p in sorted(Path(folder).glob("*.md"))}
    selected: list[Path] = []
    core = module_files.pop("core", None)
    if core is not None:
        selected.append(core)
    root = Path(folder).parent.parent
    matches = resolve_component_names(
        [c for c in (components or []) if c], notes_module_names(folder),
        inventory_component_names(project_inventory(root)))
    log_component_notices(matches, "notes modules")
    requested = [_component_key(n) for n in matched_names(matches)]
    matched = [module_files[r] for r in requested if r in module_files]
    if matched:
        unmatched = [r for r in requested if r not in module_files]
        if unmatched:
            log.info("Module context: no file for component(s) %s — using matched "
                     "modules only (%s).", unmatched, [p.stem for p in matched])
        chosen = selected + list(dict.fromkeys(matched))
    else:
        if requested:
            log.info("Module context: story components %s matched no files — using all "
                     "modules as a safe default.", requested)
        chosen = selected + list(module_files.values())
    # The one line that shows what a reader was given: without it a run's log
    # said nothing when every Component matched, so which notes reached the
    # prompt could only be inferred.
    log.info("Module context: Components %s -> %s", [m.given for m in matches] or "none",
             ", ".join(p.name for p in chosen) or "no module")
    return chosen


def selected_page_names(data: dict, components: Optional[list[str]] = None) -> set:
    """Names of the inventory pages `filter_inventory_by_components` keeps for
    these Components (same rule: `always` pages plus matching ones; none
    requested or none matching -> every page)."""
    pages = (data or {}).get("pages") if isinstance(data, dict) else None
    if not isinstance(pages, dict):
        return set()
    requested = _requested_page_keys(data, components)
    if not requested:
        return set(pages)
    keep = {name for name, page in pages.items() if isinstance(page, dict) and (
        page.get("always") or requested & {_component_key(c) for c in page.get("components") or []})}
    matched = {name for name in keep if not pages[name].get("always")}
    return keep if matched else set(pages)


def _requested_page_keys(data: dict, components) -> set:
    """The keys of the story's Components as the inventory names them: each
    resolved against the inventory's own Component names (resolve_component_names),
    so `Invoice` or `invoce` selects the pages tagged `Invoices`."""
    matches = resolve_component_names([c for c in (components or []) if c], (),
                                      inventory_component_names(data))
    log_component_notices(matches, "inventory pages")
    return {_component_key(n) for n in matched_names(matches)}


# Internal inventory keys that drive our filtering but are NOT content the LLM
# needs — stripped from the injected string to save tokens.
_INVENTORY_META_KEYS = ("components", "always")


def filter_inventory_by_components(
    data: dict, components: Optional[list[str]] = None
) -> dict:
    """Return a copy of the inventory dict with `pages` filtered to the ones
    relevant to `components` (backlog 2.2), and internal tagging keys stripped.

    Rules (mirror the app-context module selection in backlog 2.1):
      - A page is kept if it is flagged ``"always": true`` (shared pages such as
        the menu) OR any of its ``components`` matches a requested component,
        matched case/space/hyphen-insensitively.
      - ``components`` None/empty -> keep ALL pages (default, unchanged).
      - Requested components that match NO page -> keep ALL pages. Safe default:
        never silently drop context.

    Only the ``pages`` block is filtered; ``test_users``, ``common_errors``,
    ``selector_strategy``, ``test_patterns`` etc. are small and always retained.
    The ``components`` / ``always`` per-page keys and the top-level
    ``_inventory_conventions`` note are removed from the returned dict so they
    are not sent to the LLM. The input dict is not mutated.

    Non-dict inputs or an inventory with no usable ``pages`` map are returned
    with only the meta note stripped — no filtering, no crash.
    """
    if not isinstance(data, dict):
        return data

    out = {k: v for k, v in data.items() if k != "_inventory_conventions"}

    # Same convention at the TOP level. A curated file can carry
    # `_VERIFICATION_STATUS` or `_inventory_conventions`; both are notes to a
    # human and neither should spend tokens in every generation prompt.
    out = {k: v for k, v in out.items() if not k.startswith("_")}

    pages = out.get("pages")
    if not isinstance(pages, dict) or not pages:
        return out

    requested = _requested_page_keys(data, components)

    def _strip(page: dict) -> dict:
        # `components` and `always` are routing metadata - they decide WHICH
        # pages are sent, and repeating them inside the payload is noise.
        #
        # Anything starting with `_` is a REVIEW ARTEFACT from the crawler
        # (_unstable_selectors, _fragile_selectors, _third_party_elements,
        # _selectors_to_improve, _unresolved_selectors...). Those exist to tell
        # a human what to fix before committing. A draft that reaches the LLM
        # with them still attached spends tokens on lists of selectors the
        # model must ignore, and invites it to treat a flagged element as
        # ordinary. Stripping them here means a half-curated inventory degrades
        # to "fewer notes" rather than "actively misleading".
        return {k: v for k, v in page.items()
                if k not in _INVENTORY_META_KEYS and not k.startswith("_")}

    if not requested:
        out["pages"] = {name: _strip(p) for name, p in pages.items()}
        return out

    selected: dict = {}
    for name, page in pages.items():
        if not isinstance(page, dict):
            selected[name] = page
            continue
        if page.get("always") is True:
            selected[name] = _strip(page)
            continue
        page_components = {
            _component_key(c) for c in (page.get("components") or [])
        }
        if page_components & requested:
            selected[name] = _strip(page)

    # Safe default: if the component filter matched nothing meaningful
    # (only "always" pages, or nothing at all), fall back to the full set so
    # the LLM is never starved of context.
    non_always = {
        name for name, page in pages.items()
        if not (isinstance(page, dict) and page.get("always") is True)
    }
    matched_non_always = set(selected) & non_always
    if not matched_non_always:
        logger.info(
            "Inventory filter: components %s matched no page — injecting the "
            "full inventory (safe default).", list(requested),
        )
        out["pages"] = {name: _strip(p) for name, p in pages.items()}
        return out

    logger.info(
        "Inventory filter: components %s selected %d/%d pages: %s",
        list(requested), len(selected), len(pages), list(selected),
    )
    out["pages"] = selected
    return out


@dataclass(frozen=True)
class AppContext:
    """Immutable view of the `app_under_test` block in config.yaml.

    Construct via `AppContext.load()` — that handles config reading and
    validation. Direct construction is also supported for tests.
    """
    name: str
    base_url: str
    inventory_file: str
    reference_feature: str
    reference_step_def: str
    reference_page_object: str
    reserved_paths: tuple[str, ...]
    extendable_paths: tuple[str, ...]

    # ─────────────────────────────────────────────────────────────
    # Construction
    # ─────────────────────────────────────────────────────────────

    @classmethod
    def load(cls, config_path: Optional[Path] = None) -> "AppContext":
        """Load the AUT config from config.yaml (or a custom path).

        Raises:
            ValueError: if the `app_under_test` block is missing or
                        required fields are absent.
        """
        path = config_path or CONFIG_YAML
        full_config = yaml_io.load_file(path) or {}

        aut = full_config.get("app_under_test")
        if not aut:
            raise ValueError(
                f"Missing 'app_under_test' block in {path}. "
                f"This block defines the app being tested (name, base_url, "
                f"reference files, reserved paths). See the example config "
                f"in this repo or docs/GUIDE.md 'Onboarding a new app'."
            )

        ref_files = aut.get("reference_files", {})

        # Required fields — fail loudly if any are missing rather than
        # silently producing broken downstream behavior.
        required_str_fields = {
            "name": aut.get("name"),
            "base_url": aut.get("base_url"),
            "inventory_file": aut.get("inventory_file"),
            "reference_files.feature": ref_files.get("feature"),
            "reference_files.step_def": ref_files.get("step_def"),
            "reference_files.page_object": ref_files.get("page_object"),
        }
        missing = [k for k, v in required_str_fields.items() if not v]
        if missing:
            raise ValueError(
                f"Missing required app_under_test field(s) in {path}: "
                f"{', '.join(missing)}. See docs/GUIDE.md 'Onboarding a new app'."
            )

        reserved = aut.get("reserved_paths", []) or []
        if not reserved:
            logger.warning(
                "app_under_test.reserved_paths is empty. Agent 2 will not "
                "protect any reference files from being overwritten by the "
                "LLM. Recommended: include at least your reference files."
            )

        extendable = list(aut.get("extendable_paths", []) or [])
        # Page objects already in the repository are extendable without being
        # listed: listing them by hand after every merge was a step people
        # forgot, and the next story then regenerated the file whole.
        # `auto_extend_page_objects: false` restores list-only behaviour.
        if aut.get("auto_extend_page_objects", True):
            discovered = discover_page_objects(
                PAGES_DIR, PROJECT_ROOT, {_normalize_path(p) for p in reserved})
            extendable = list(dict.fromkeys(
                [_normalize_path(p) for p in extendable] + discovered))
        logger.debug(
            f"AppContext: {len(reserved)} reserved path(s), "
            f"{len(extendable)} extendable path(s)."
        )

        # The QA_ENV profile's base URL when one is selected (P1-12).
        from core.test_run import environment
        profile_url = environment()[1].get("base_url")
        return cls(
            name=aut["name"],
            base_url=profile_url or aut["base_url"],
            inventory_file=aut["inventory_file"],
            reference_feature=ref_files["feature"],
            reference_step_def=ref_files["step_def"],
            reference_page_object=ref_files["page_object"],
            reserved_paths=tuple(reserved),
            extendable_paths=tuple(extendable),
        )

    # ─────────────────────────────────────────────────────────────
    # Path helpers
    # ─────────────────────────────────────────────────────────────

    def reference_file_paths(self) -> dict[str, Path]:
        """Resolve reference file relative paths to absolute Paths."""
        return {
            "feature": PROJECT_ROOT / self.reference_feature,
            "step_def": PROJECT_ROOT / self.reference_step_def,
            "page_object": PROJECT_ROOT / self.reference_page_object,
        }

    def inventory_path(self) -> Path:
        """Absolute path to the page inventory JSON file."""
        return PROJECT_ROOT / self.inventory_file

    def reserved_paths_normalized(self) -> set[str]:
        """Reserved paths as a set of normalized strings, for membership
        tests against LLM-generated file paths."""
        return {_normalize_path(p) for p in self.reserved_paths}

    def extendable_paths_normalized(self) -> set[str]:
        """Extendable paths as a set of normalized strings.

        These are existing files (typically page objects) that the LLM is
        allowed to modify — adding new methods, but not removing or
        breaking existing ones.
        """
        return {_normalize_path(p) for p in self.extendable_paths}

    # ─────────────────────────────────────────────────────────────
    # Content loaders (used by Agent 2 / Agent 3 prompts)
    # ─────────────────────────────────────────────────────────────

    def load_reference_files(self, pending: Optional[dict] = None) -> dict[str, str]:
        """Read the reference files' contents (feature, step_def, page_object).

        Returns a dict matching the prompt template placeholders:
            {"feature": ..., "step_def": ..., "page_object": ...}

        `pending`: project-relative path -> content of files a pull request
        adds, read only for a reference file that is not on disk yet. A
        reviewer checks out the base branch, and the pull request that brings
        a project's reference files is reviewed against them as they will be
        once merged.

        Raises:
            FileNotFoundError: if any reference file is missing on disk and
                not in `pending`. The error message includes the
                config-relative path so the user knows which config entry to fix.
        """
        out = {}
        rel = {"feature": self.reference_feature, "step_def": self.reference_step_def,
               "page_object": self.reference_page_object}
        for key, path in self.reference_file_paths().items():
            added = (pending.get(_normalize_path(rel[key]))
                     if pending and not path.exists() else None)
            if not path.exists() and added is not None:
                out[key] = added
                continue
            if not path.exists():
                raise FileNotFoundError(
                    f"Reference file '{key}' not found at {path}. "
                    f"Configured under app_under_test.reference_files.{key} "
                    f"in config.yaml. Either fix the path or create the file."
                )
            out[key] = path.read_text(encoding="utf-8")
        return out

    def load_page_inventory_json(self, components: Optional[list[str]] = None,
                                 pending: Optional[dict] = None,
                                 overlay: Optional[dict] = None) -> str:
        """Read the page inventory JSON as a raw string (for prompt templates
        that interpolate it directly).

        Two behaviours, chosen by the `components` argument:

        1. **Full inventory (default, unchanged).** `components` None or empty
           → the whole inventory is returned, byte-identical to before. Every
           existing caller that passes no argument keeps its current behaviour.
        2. **Component-filtered (backlog 2.2).** When a story's Jira Components
           are passed, only the pages relevant to those components are injected,
           plus any page flagged `"always": true` (shared pages like the menu).
           This mirrors the module-wise app-context selection (backlog 2.1) and
           cuts Agent 2's inventory-dominated input tokens on a tagged story.

           A page is kept if any of its `components` matches a requested
           component (case/space/hyphen-insensitive) OR it is marked
           `"always": true`. **Safe default:** if the requested components match
           NO page, the full inventory is returned — context is never silently
           dropped, exactly like the app-context loader.

        Either way the internal tagging keys (`components`, `always`, and the
        top-level `_inventory_conventions` note) are stripped from the string
        sent to the LLM — they drive our filtering, they aren't content the
        model needs — and the result is minified (backlog 2.6). Only the
        prompt string changes; the file on disk stays human-readable.

        A file that is not valid JSON falls back to the raw text unchanged
        (identical to pre-2.6 behaviour) so a malformed inventory can never make
        this method start failing. A *missing* file still raises FileNotFoundError,
        unless `pending` holds it (a pull request adding it, as for
        load_reference_files).

        Raises:
            FileNotFoundError: if the inventory file doesn't exist.
        """
        path = self.inventory_path()
        added = (pending.get(_normalize_path(self.inventory_file))
                 if pending and not path.exists() else None)
        if not path.exists() and added is None:
            raise FileNotFoundError(
                f"Page inventory file not found at {path}. "
                f"Configured under app_under_test.inventory_file in "
                f"config.yaml. See docs/INVENTORY.md for the "
                f"required JSON shape."
            )
        # `pending`: the inventory a pull request adds, when it is not on disk
        # yet (see load_reference_files). `overlay`: the inventory as another
        # pull request will leave it (a change story's context update) - read
        # instead of the file on disk.
        changed = overlay.get(_normalize_path(self.inventory_file)) if overlay else None
        raw = changed if changed is not None else (
            path.read_text(encoding="utf-8") if path.exists() else added)

        import json

        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            logger.warning(
                "Page inventory at %s is not valid JSON — injecting raw text "
                "without minification or filtering.", path,
            )
            return raw

        data = filter_inventory_by_components(data, components)
        return json.dumps(data, separators=(",", ":"), ensure_ascii=False)