"""Feature files and their scenario markers: parse, splice, append and remove
scenarios; the marker index; markers written onto generated feature files;
step-definition text helpers.

Part of Agent 2 (Coder), moved out of agents/agent2_coder.py with no change
(P1-10); agent2_coder re-exports every name, so callers keep using it."""
from __future__ import annotations

import logging
import ast
import hashlib
import re
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional
from core.schemas import GeneratedFile
from validators.gherkin_analyzer import _extract_feature_steps, _extract_decorator_phrases, _phrase_matches
from integrations.tracker import key_pattern as _key_pattern
from agents.agent2.context import extract_code_from_response

logger = logging.getLogger("agent2_coder")   # the same log name as before


_KEY = _key_pattern()
# The marker's label: tracker.marker_label, read with the default JIRA too.
from integrations.tracker import marker_label as _marker_label                  # noqa: E402
from integrations.tracker import marker_label_pattern as _marker_label_pattern  # noqa: E402
_LABEL = _marker_label_pattern()


_JIRA_MARKER_RE = re.compile(
    rf"^\s*#\s*{_LABEL}:\s*({_KEY})\s*\(hash:\s*([0-9a-f]{{8}})\s*\)"
    rf"(?:\s+owner:\s*({_KEY}))?"
    rf"(?:\s+impacted-by:\s*({_KEY}(?:\s*,\s*{_KEY})*))?\s*$",
    re.IGNORECASE,
)


# Keywords that start a top-level block within a feature file.
# Order matters: "Scenario Outline" must be checked before "Scenario".
_GHERKIN_BLOCK_KEYWORDS = (
    "Scenario Outline:",
    "Scenario:",
    "Background:",
    "Examples:",
)


def compute_description_hash(description: str) -> str:
    """Stable 8-char hex hash of a Test Case description.

    Whitespace is normalized before hashing so trivial reformatting in
    Jira (extra blank lines, trailing spaces) doesn't trigger spurious
    updates.
    """
    if description is None:
        description = ""
    normalized = re.sub(r"\s+", " ", description).strip()
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    return digest[:8]


def format_marker(jira_key: str, description: str, owner: Optional[str] = None,
                  impacted_by=()) -> str:
    """Build a JIRA marker comment line (no trailing newline).

    `owner` and `impacted_by` are written only when known, so a marker for a
    test case with no owner information is exactly the format it always was.
    """
    h = compute_description_hash(description)
    marker = f"# {_marker_label()}: {jira_key} (hash: {h})"
    if owner:
        marker += f" owner: {owner.upper()}"
    seen: list = []
    for key in impacted_by or ():
        key = key.upper()
        if key not in seen and key != (owner or "").upper():
            seen.append(key)
    if seen:
        marker += f" impacted-by: {','.join(seen)}"
    return marker


def parse_marker(line: str) -> Optional[tuple[str, str]]:
    """Parse a single line as a JIRA marker.

    Returns (jira_key, hash) if the line is a marker, else None.
    """
    m = _JIRA_MARKER_RE.match(line or "")
    if not m:
        return None
    return m.group(1).upper(), m.group(2).lower()


def parse_marker_fields(line: str) -> Optional[dict]:
    """{"key", "hash", "owner", "impacted_by"} for a marker line, else None."""
    m = _JIRA_MARKER_RE.match(line or "")
    if not m:
        return None
    impacted = tuple(k.strip().upper() for k in (m.group(4) or "").split(",") if k.strip())
    return {"key": m.group(1).upper(), "hash": m.group(2).lower(),
            "owner": m.group(3).upper() if m.group(3) else None, "impacted_by": impacted}


@dataclass
class ScenarioBlock:
    """A parsed block of lines from a feature file.

    Lines include their trailing newline so they can be reassembled
    losslessly via "".join(b.lines).
    """
    kind: str
    lines: list[str] = field(default_factory=list)
    jira_key: Optional[str] = None
    jira_hash: Optional[str] = None
    marker_line_index: Optional[int] = None
    owner: Optional[str] = None
    impacted_by: tuple = ()

    def text(self) -> str:
        return "".join(self.lines)


def _starts_block(line: str) -> bool:
    stripped = line.lstrip()
    return any(stripped.startswith(kw) for kw in _GHERKIN_BLOCK_KEYWORDS)


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _keyword_index(lines: list[str]) -> Optional[int]:
    """Index of the first line in `lines` that starts a block, or None."""
    return next((i for i, line in enumerate(lines) if _starts_block(line)), None)


def _is_preamble_line(line: str, keyword_indent: int) -> bool:
    """True for a tag or comment line that belongs to the block below it.

    A JIRA marker always qualifies. Any other tag or comment qualifies only
    when it is indented no deeper than the block keyword, so a commented-out
    step at the end of the previous scenario stays where it is.
    """
    stripped = line.strip()
    if not (stripped.startswith("@") or stripped.startswith("#")):
        return False
    if parse_marker(line):
        return True
    return _indent_of(line) <= keyword_indent


def _take_preamble(source_lines: list[str], keyword_indent: int) -> list[str]:
    """Detach and return the tag/comment lines directly above the next block.

    `source_lines` is the end of the previous block (or the file header).
    Blank lines between that run and the keyword travel with it; blank lines
    with no run above them stay behind as the separator of the previous
    block. Mutates `source_lines`.
    """
    j = len(source_lines)
    while j > 0 and source_lines[j - 1].strip() == "":
        j -= 1
    k = j
    while k > 0 and _is_preamble_line(source_lines[k - 1], keyword_indent):
        k -= 1
    if k == j:
        return []
    moved = source_lines[k:]
    del source_lines[k:]
    return moved


def _build_block(lines: list[str]) -> ScenarioBlock:
    if not lines:
        return ScenarioBlock(kind="header", lines=[])
    k = _keyword_index(lines)
    first = lines[k].lstrip() if k is not None else ""
    if first.startswith("Scenario Outline:") or first.startswith("Scenario:"):
        kind = "scenario"
    elif first.startswith("Background:"):
        kind = "background"
    elif first.startswith("Examples:"):
        kind = "examples"
    else:
        kind = "header"
    return ScenarioBlock(kind=kind, lines=list(lines))


def _find_marker(block: ScenarioBlock) -> None:
    """Record the JIRA marker that sits in the block's preamble, if any."""
    for idx, line in enumerate(block.lines):
        if _starts_block(line):
            return
        fields = parse_marker_fields(line)
        if fields:
            block.jira_key, block.jira_hash = fields["key"], fields["hash"]
            block.owner, block.impacted_by = fields["owner"], fields["impacted_by"]
            block.marker_line_index = idx
            return


def _preamble_tag_lines(block: ScenarioBlock) -> list[str]:
    """The tag lines (`@...`) above the block keyword."""
    k = _keyword_index(block.lines)
    if k is None:
        return []
    return [line for line in block.lines[:k] if line.strip().startswith("@")]


def _place_marker_above_keyword(block: ScenarioBlock) -> None:
    """Put the block's JIRA marker directly above its keyword, indented like it.

    The layout every generated feature file uses (tags, then the marker, then
    `Scenario:`). A single scenario from the model arrives with the marker
    first and unindented, so a splice that added the old tags after it wrote
    the marker at column 0 ABOVE the tags. It parsed, but the file no longer
    looked like its neighbours. Mutates the block.
    """
    _find_marker(block)
    k = _keyword_index(block.lines)
    m = block.marker_line_index
    if m is None or k is None or m > k:
        return
    keyword = block.lines[k]
    indent = keyword[:len(keyword) - len(keyword.lstrip(" \t"))]
    marker = block.lines.pop(m)
    k -= 1
    ending = "\n" if marker.endswith("\n") else ""
    block.lines.insert(k, indent + marker.strip() + ending)
    _find_marker(block)


def _trailing_blank_lines(lines: list[str]) -> list[str]:
    j = len(lines)
    while j > 0 and lines[j - 1].strip() == "":
        j -= 1
    return lines[j:]


def parse_feature_file(content: str) -> tuple[list[str], list[ScenarioBlock]]:
    """Split a feature file's content into (header_lines, blocks).

    Each block owns everything that describes it: the tags, comments and
    JIRA marker directly above its keyword, its body, and - for a Scenario
    Outline - its Examples tables. Removing or replacing a block therefore
    takes its tags and examples with it and never touches a neighbour.

    The original content can be reassembled losslessly:
        "".join(header_lines) + "".join(b.text() for b in blocks)
    """
    if not content:
        return [], []
    lines = content.splitlines(keepends=True)
    first_block_idx = _keyword_index(lines)
    if first_block_idx is None:
        return lines, []
    header = lines[:first_block_idx]
    body = lines[first_block_idx:]
    block_starts = [i for i, line in enumerate(body) if _starts_block(line)]
    blocks: list[ScenarioBlock] = []
    for idx, start in enumerate(block_starts):
        end = block_starts[idx + 1] if idx + 1 < len(block_starts) else len(body)
        segment = body[start:end]
        source = blocks[-1].lines if blocks else header
        preamble = _take_preamble(source, _indent_of(segment[0]))
        block = _build_block(preamble + segment)
        if block.kind == "examples" and blocks and blocks[-1].kind == "scenario":
            # Examples belong to the outline above them.
            blocks[-1].lines.extend(block.lines)
            continue
        _find_marker(block)
        blocks.append(block)
    return header, blocks


def splice_scenario(
    original_content: str,
    jira_key: str,
    new_scenario_text: str,
    new_hash: str,  # the hash the marker should carry; a mismatch is warned
) -> str:
    """Replace the scenario block owned by `jira_key` with new content.

    Returns the modified file content. If jira_key is not found, returns
    the original content unchanged (callers should treat as 'append').

    The replaced block's tags are kept when the replacement carries none,
    and its trailing blank separator is kept so the next scenario does not
    run into the new one.

    Raises ValueError if `new_scenario_text` doesn't carry a marker
    matching jira_key — refusing to splice unmarkered content prevents
    orphan scenarios.
    """
    header, blocks = parse_feature_file(original_content)

    # Sanity-check the replacement before mutating anything
    if new_scenario_text and not new_scenario_text.endswith("\n"):
        new_scenario_text += "\n"
    new_block_lines = new_scenario_text.splitlines(keepends=True)
    new_block = _build_block(new_block_lines)
    _find_marker(new_block)
    if new_block.jira_key != jira_key:
        raise ValueError(
            f"Replacement scenario text claims JIRA key {new_block.jira_key!r} "
            f"but caller asked to splice {jira_key!r}. Refusing to splice — "
            "this would create an orphan scenario."
        )
    # The caller's sanity check: the marker should carry the hash of the text
    # the caller just generated from. A mismatch means the model rewrote the
    # marker line. Warned, not refused - ai-update has always accepted it, and
    # a change-story run fails its coverage gate on it anyway (C4).
    if new_hash and new_block.jira_hash != new_hash:
        logger.warning(
            f"{jira_key}: the replacement marker carries hash {new_block.jira_hash!r}, "
            f"expected {new_hash!r} - the marker line was not kept as given.")

    target_idx = next(
        (i for i, b in enumerate(blocks) if b.jira_key == jira_key), None
    )
    if target_idx is None:
        logger.warning(
            f"Cannot splice scenario for {jira_key}: no existing block "
            "with that JIRA marker found. Caller should append, not splice."
        )
        return original_content

    old_block = blocks[target_idx]
    old_tags = _preamble_tag_lines(old_block)
    if old_tags and not _preamble_tag_lines(new_block):
        k = _keyword_index(new_block.lines)
        if k is not None:
            new_block.lines[k:k] = old_tags
            _find_marker(new_block)
    _place_marker_above_keyword(new_block)
    if not _trailing_blank_lines(new_block.lines):
        new_block.lines.extend(_trailing_blank_lines(old_block.lines))

    blocks[target_idx] = new_block
    return "".join(header) + "".join(b.text() for b in blocks)


def append_scenario(original_content: str, new_scenario_text: str) -> str:
    """Append a brand-new scenario block to the end of a feature file."""
    if not original_content.endswith("\n"):
        original_content += "\n"
    block = _build_block(new_scenario_text.splitlines(keepends=True))
    if block.kind == "scenario":
        _place_marker_above_keyword(block)
        new_scenario_text = block.text()
    if not new_scenario_text.startswith("\n"):
        new_scenario_text = "\n" + new_scenario_text
    return original_content + new_scenario_text


def remove_scenario(original_content: str, jira_key: str) -> str:
    """Remove the scenario block owned by `jira_key`, with its tags and
    examples. No-op if absent."""
    header, blocks = parse_feature_file(original_content)
    survivors = [b for b in blocks if b.jira_key != jira_key]
    if len(survivors) == len(blocks):
        logger.info(f"remove_scenario: no block found for {jira_key}, no-op.")
        return original_content
    result = "".join(header) + "".join(b.text() for b in survivors)
    # Removing the last scenario leaves the previous one's blank separator
    # at the end of the file; end the file with exactly one newline.
    if result.strip():
        result = result.rstrip() + "\n"
    return result


def classify_test_cases(test_cases: list[dict], feature_content: str) -> dict:
    """Classify each Test Case as unchanged/modified/new + find orphans.

    Returns a dict with keys: unchanged, modified, new (lists of test
    case dicts) and orphan_keys (list of Jira keys present in the file
    but with no matching current Test Case).
    """
    _h, blocks = parse_feature_file(feature_content or "")
    file_hashes: dict[str, str] = {
        b.jira_key: (b.jira_hash or "") for b in blocks if b.jira_key
    }
    unchanged, modified, new = [], [], []
    jira_keys_seen: set[str] = set()

    for tc in test_cases:
        key = tc["key"]
        jira_keys_seen.add(key)
        current_hash = compute_description_hash(tc.get("description", ""))
        if key not in file_hashes:
            new.append(tc)
        elif file_hashes[key] == current_hash:
            unchanged.append(tc)
        else:
            modified.append(tc)

    orphan_keys = sorted(k for k in file_hashes.keys() if k not in jira_keys_seen)
    return {
        "unchanged": unchanged,
        "modified": modified,
        "new": new,
        "orphan_keys": orphan_keys,
    }


_TYPE_TAGS = re.compile(r"^(\s*\[[^\]]*\])+\s*")


def plain_test_case_title(summary: str) -> str:
    """A test case summary without its leading type tags.

    Agent 1 writes summaries as `[Negative] Login fails ...` (sometimes with
    the tag doubled); the scenario Agent 2 writes is titled `Login fails ...`.
    Any comparison of a test case with a scenario title strips the tags first.
    """
    return _TYPE_TAGS.sub("", summary or "").strip()


def _scenario_title(block: ScenarioBlock) -> str:
    for line in block.lines:
        stripped = line.lstrip()
        if stripped.startswith("Scenario Outline:") or stripped.startswith("Scenario:"):
            return stripped.split(":", 1)[1].strip()
    return ""


@dataclass(frozen=True)
class MarkerEntry:
    """One marked scenario: which test case it implements, and where."""
    key: str
    file: str       # filename inside the features directory, e.g. "login.feature"
    hash: str
    title: str
    owner: Optional[str] = None
    impacted_by: tuple = ()


@dataclass
class MarkerIndex:
    """Every scenario in the features directory, by test case key.

    `by_key`      - marked scenarios, keyed by test case key
    `unmarked`    - (file, title) of scenarios with no JIRA marker
    `duplicates`  - keys marked in more than one place: key -> files
    """
    by_key: dict = field(default_factory=dict)
    unmarked: list = field(default_factory=list)
    duplicates: dict = field(default_factory=dict)

    def files_for_keys(self, keys) -> dict:
        """{file: [keys]} for the keys found in the index, in file order."""
        out: dict = {}
        for key in keys:
            entry = self.by_key.get(key)
            if entry is not None:
                out.setdefault(entry.file, []).append(key)
        return dict(sorted(out.items()))


def build_marker_index(features_dir: Path) -> MarkerIndex:
    """Read every feature file once and index its scenarios by marker.

    Identity is the test case key in the `# JIRA:` marker, not the title:
    a revised test case keeps its title, and a renamed one keeps its key.
    A key marked twice is kept at its first location (files in name order)
    and reported in `duplicates`.
    """
    index = MarkerIndex()
    if not features_dir.is_dir():
        return index
    for path in sorted(features_dir.glob("*.feature")):
        try:
            content = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            logger.warning(f"Marker index: could not read {path.name}: {e}")
            continue
        _h, blocks = parse_feature_file(content)
        for block in blocks:
            if block.kind != "scenario":
                continue
            title = _scenario_title(block)
            if not block.jira_key:
                index.unmarked.append((path.name, title))
                continue
            if block.jira_key in index.by_key:
                first = index.by_key[block.jira_key].file
                index.duplicates.setdefault(block.jira_key, [first]).append(path.name)
                continue
            index.by_key[block.jira_key] = MarkerEntry(
                key=block.jira_key, file=path.name,
                hash=block.jira_hash or "", title=title,
                owner=block.owner, impacted_by=block.impacted_by,
            )
    for key, files in index.duplicates.items():
        logger.warning(
            f"Marker index: {key} is marked in more than one place {files}; "
            f"using {files[0]}."
        )
    return index


def _story_scope(story: dict, test_cases):
    """X11: the story's Components, or for a story with none the ones its own
    text and its test cases' text name (core.app_context.story_scope)."""
    from core.app_context import story_scope
    text = "\n".join([str(story.get("summary") or ""), str(story.get("description") or "")]
                     + [f"{tc.get('summary') or ''}\n{tc.get('description') or ''}"
                        for tc in test_cases or [] if isinstance(tc, dict)])
    return story_scope(story.get("components"), text)


def classify_against_index(test_cases: list[dict], index: MarkerIndex) -> dict:
    """Classify test cases by identity first, title second.

    | Test case                                   | Class      |
    |---------------------------------------------|------------|
    | key in the index, hash equal                | unchanged  |
    | key in the index, hash different            | modified   |
    | key not in the index, title matches an      | legacy     |
    |   unmarked scenario                         |            |
    | key not in the index, title matches a       | title_clash|
    |   scenario marked with another key          |            |
    | key not in the index, no title match        | new        |

    Returns {class: [{"test_case", "file", "scenario"}]}; for `new` the
    file and scenario are None. The title fallback protects unmarked
    legacy scenarios from being generated twice.
    """
    from validators.gherkin_analyzer import normalize_scenario_name

    unmarked_by_title: dict = {}
    for filename, title in index.unmarked:
        unmarked_by_title.setdefault(normalize_scenario_name(title), (filename, title))
    marked_by_title: dict = {}
    for entry in index.by_key.values():
        marked_by_title.setdefault(normalize_scenario_name(entry.title), entry)

    result: dict = {c: [] for c in ("unchanged", "modified", "legacy", "title_clash", "new")}
    for tc in test_cases:
        entry = index.by_key.get(tc.get("key"))
        if entry is not None:
            current = compute_description_hash(tc.get("description", ""))
            cls = "unchanged" if entry.hash == current else "modified"
            result[cls].append({"test_case": tc, "file": entry.file, "scenario": entry.title})
            continue
        # The summary carries `[<test_type>]` tags the scenario title does not;
        # compared raw, no test case the pipeline created could ever match.
        norm = normalize_scenario_name(plain_test_case_title(tc.get("summary", "") or ""))
        if norm and norm in unmarked_by_title:
            filename, title = unmarked_by_title[norm]
            result["legacy"].append({"test_case": tc, "file": filename, "scenario": title})
        elif norm and norm in marked_by_title:
            other = marked_by_title[norm]
            result["title_clash"].append({
                "test_case": tc, "file": other.file, "scenario": other.title,
                "other_key": other.key,
            })
        else:
            result["new"].append({"test_case": tc, "file": None, "scenario": None})
    return result


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------
def _normalize_path(p: str) -> str:
    """Convert backslashes to forward slashes and strip leading ./ for comparison."""
    return p.replace("\\", "/").lstrip("./")


# ---------------------------------------------------------------------------
# JIRA marker injection (used by both normal mode and regen mode)
# ---------------------------------------------------------------------------
def _ensure_jira_markers_on_feature_files(
    generated_files: list, test_cases: list[dict]
) -> list:
    """Inject `# JIRA: <KEY> (hash: <H>)` markers above each Scenario in
    every generated feature file. Idempotent: existing markers are
    refreshed in place; new ones are inserted.

    Matching strategy — ORDER-BASED with title-similarity safety check:
        Scenarios generated by the LLM follow the order of the Test Cases
        provided in the prompt. So scenarios[i] maps to test_cases[i].
        This is robust against LLM paraphrasing (e.g., Pro adding "Verify"
        prefixes, dropping articles), which would break exact-string matching.

        For each positional pair we do a token-overlap similarity check
        (≥0.3) as a sanity guard. Low similarity → skip rather than
        guess. This avoids mislabeling.

        If a scenario already carries a marker (e.g., from a previous
        ai-update splice), we refresh by the EXISTING key, not by
        position — so reordered scenarios stay correctly labelled.

    This is framework-generic: no app names, no project-specific keywords.
    """
    if not test_cases:
        return generated_files

    rewritten = []
    for gf in generated_files:
        if not gf.file_path.endswith(".feature"):
            rewritten.append(gf)
            continue
        new_content = _inject_markers_into_feature(gf.content, test_cases)
        if new_content != gf.content:
            logger.info(f"Injected JIRA markers into {gf.file_path}")
        else:
            logger.info(
                f"JIRA marker injection ran on {gf.file_path} but produced "
                "no changes — either markers already present and current, "
                "or positional/similarity matching skipped all scenarios. "
                "Check earlier log for warnings."
            )
        rewritten.append(GeneratedFile(
            file_path=gf.file_path,
            content=new_content,
            is_new_file=gf.is_new_file,
            purpose=gf.purpose,
        ))
    return rewritten


# Stopwords for token-overlap similarity. Generic English filler words,
# nothing app-specific.
_TITLE_STOPWORDS = frozenset({
    "the", "a", "an", "is", "to", "of", "in", "on", "at", "and", "or",
    "for", "from", "with", "after", "before", "i", "be", "should", "will",
    "can", "able", "as", "by", "into", "out", "that", "this", "these",
    "those", "it", "its", "verify", "test", "ensure", "check",
})


def _title_similarity(a: str, b: str) -> float:
    """Token-overlap similarity in [0, 1]. Framework-generic.

    Compares normalized token sets (Jaccard index). Handles paraphrasing
    where content words are preserved but connectives change.
    """
    def _tokens(s: str) -> set[str]:
        s = re.sub(r"[^a-z0-9 ]", " ", (s or "").lower())
        return {t for t in s.split() if t and t not in _TITLE_STOPWORDS}

    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def greedy_title_pairing(titles: dict, test_cases: list[dict]) -> tuple[dict, set]:
    """Pair scenario titles with test cases by best title match.

    `titles` maps any hashable scenario id to its title. Every scenario is
    scored against every test case's `summary` (`_title_similarity`); the
    scenario whose best score is highest picks first, and each test case is
    claimed at most once.

    Returns ({scenario id: (score, test case)}, {indexes of claimed cases}).
    No floor is applied here: callers decide what score is good enough.
    Shared by marker injection and the marker backfill (scripts/backfill_markers.py),
    so both pair the same way.
    """
    pairing: dict = {
        sid: sorted(
            ((_title_similarity(title, c.get("summary", "")), i)
             for i, c in enumerate(test_cases)),
            key=lambda pair: -pair[0],
        )
        for sid, title in titles.items()
    }
    claimed: set = set()
    chosen: dict = {}
    ranked = sorted(
        ((scores[0][0], sid) for sid, scores in pairing.items() if scores),
        key=lambda pair: -pair[0],
    )
    for _, sid in ranked:
        for score, i in pairing[sid]:
            if i not in claimed:
                claimed.add(i)
                chosen[sid] = (score, test_cases[i])
                break
    return chosen, claimed


def _bare_key_comment_above(lines: list, scenario_idx: int, key: str):
    """Index of a hash-less "# JIRA: <key>" comment in the scenario's preamble
    (tags, comments, blank lines above it), else None."""
    bare = re.compile(rf"^\s*#\s*{_LABEL}:\s*{re.escape(key)}\s*$", re.IGNORECASE)
    keyword_indent = _indent_of(lines[scenario_idx])
    j = scenario_idx - 1
    while j >= 0 and (lines[j].strip() == "" or _is_preamble_line(lines[j], keyword_indent)):
        if bare.match(lines[j]):
            return j
        j -= 1
    return None


def _inject_markers_into_feature(content: str, test_cases: list[dict]) -> str:
    """Add/refresh JIRA markers above each scenario. Returns new content.

    Algorithm:
      1. Scan the file for scenario start lines, and detect any existing
         markers above each.
      2. For each (scenario, test_case) position-pair:
         - If existing marker present → refresh hash (preserve key).
         - Else verify title-similarity >= 0.3, then insert marker.
         - Else log warning and skip (safer than mislabeling).
      3. Apply edits to a copy of the lines (refreshes in place, inserts
         done in reverse order so indices stay valid).
    """
    lines = content.splitlines(keepends=True)

    # First pass: locate scenario lines and any existing markers above them
    scenario_starts: list[int] = []
    existing_marker_above: dict[int, tuple[int, tuple[str, str]]] = {}
    # maps scenario_line_idx -> (marker_line_idx, (key, hash))

    for i, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith("Scenario Outline:") or stripped.startswith("Scenario:"):
            scenario_starts.append(i)
            # Search the scenario's whole preamble - tags, comments and
            # blank lines above it - so a marker written above the tags
            # (`# JIRA ...` / `@smoke` / `Scenario:`) is found, not doubled.
            j = i - 1
            keyword_indent = _indent_of(line)
            while j >= 0 and (lines[j].strip() == ""
                              or _is_preamble_line(lines[j], keyword_indent)):
                parsed = parse_marker(lines[j])
                if parsed:
                    existing_marker_above[i] = (j, parsed)
                    break
                j -= 1

    if not scenario_starts:
        return content

    n_scenarios = len(scenario_starts)
    n_cases = len(test_cases)
    if n_scenarios != n_cases:
        logger.warning(
            f"Feature file has {n_scenarios} scenarios but {n_cases} test case(s) "
            f"were provided. Will pair the first {min(n_scenarios, n_cases)} positionally."
        )

    out_lines = list(lines)
    refreshes: list[tuple[int, str]] = []   # (line_idx, new_line)
    inserts: list[tuple[int, str]] = []     # (insert_at_idx, marker_line)

    # Pair each scenario with the test case it MATCHES, not the one at the same
    # index.
    #
    # Positional pairing assumes the feature file lists scenarios in the order
    # the test cases arrived. A run arrived with the two lists exactly
    # reversed - scenario 1 opposite the last case, scenario 4 opposite the
    # first - so every pair scored under 0.07, every marker was skipped, and
    # the feature file shipped with no traceability at all. `ai-update` cannot
    # splice a scenario that has no marker, so that story lost incremental
    # updates permanently over a sort order.
    #
    # Greedy best-match, highest score first, each case claimed once. When the
    # orders already agree the best match IS the positional one, so nothing
    # changes for a run that was working. The 0.3 floor still applies to the
    # best available pair: a scenario with no plausible case stays unmarkered
    # rather than mislabelled, which was the right call and stays the default.
    _chosen, _claimed = greedy_title_pairing(
        {
            _idx: lines[_idx].lstrip().partition(":")[2].strip()
            for _idx in scenario_starts[:min(n_scenarios, n_cases)]
            if _idx not in existing_marker_above   # keeps its own key; handled below
        },
        test_cases,
    )

    for k in range(min(n_scenarios, n_cases)):
        scenario_idx = scenario_starts[k]
        tc = test_cases[k]

        if scenario_idx in existing_marker_above:
            # Already-markered scenario: refresh hash by EXISTING key (not
            # by position), so an ai-update reorder doesn't relabel.
            marker_idx, (existing_key, _existing_hash) = existing_marker_above[scenario_idx]
            matching_tc = next((t for t in test_cases if t["key"] == existing_key), None)
            if matching_tc is None:
                # Key no longer in Jira — leave the orphan marker alone.
                # The ai-update flow can detect and remove orphans later.
                continue
            old_line = out_lines[marker_idx]
            indent = old_line[: len(old_line) - len(old_line.lstrip())]
            # Keep the owner and impacted-by the marker already records: a
            # hash refresh must never erase the trace (C6).
            old = parse_marker_fields(old_line) or {}
            new_marker = format_marker(
                matching_tc["key"], matching_tc.get("description", ""),
                owner=old.get("owner") or matching_tc.get("owner"),
                impacted_by=tuple(old.get("impacted_by", ())) + tuple(matching_tc.get("impacted_by", ())))
            refreshes.append((marker_idx, f"{indent}{new_marker}\n"))
            continue

        # No existing marker: best-match, gated by title-similarity.
        scenario_line = lines[scenario_idx]
        title = scenario_line.lstrip().partition(":")[2].strip()
        sim, tc = _chosen.get(scenario_idx, (0.0, tc))

        # If only one pair exists, accept it unconditionally (no ambiguity).
        if min(n_scenarios, n_cases) > 1 and sim < 0.3:
            logger.warning(
                f"Skipping marker for scenario #{k+1} '{title[:60]}' — "
                f"low title similarity ({sim:.2f}) with {tc['key']} "
                f"'{tc.get('summary', '')[:60]}'. Likely scenario reorder; "
                "leave it unmarkered rather than mislabel. ai-update won't "
                "splice this scenario until a marker is added."
            )
            continue

        indent = scenario_line[: len(scenario_line) - len(scenario_line.lstrip())]
        new_marker = format_marker(tc["key"], tc.get("description", ""),
                                   owner=tc.get("owner"), impacted_by=tc.get("impacted_by", ()))
        # The model sometimes writes a bare "# JIRA: KEY" itself. It is not a
        # marker (no hash), so inserting beside it left two JIRA lines on the
        # scenario. Complete that line in place instead.
        bare = _bare_key_comment_above(lines, scenario_idx, tc["key"])
        if bare is not None:
            refreshes.append((bare, f"{indent}{new_marker}\n"))
            continue
        inserts.append((scenario_idx, f"{indent}{new_marker}\n"))

    # Apply edits. Refreshes don't shift indices.
    for idx, new_line in refreshes:
        out_lines[idx] = new_line
    # Inserts shift everything after — go in reverse so earlier indices stay valid.
    for insert_pos, marker_line in sorted(inserts, key=lambda p: -p[0]):
        out_lines.insert(insert_pos, marker_line)

    # Name the test cases that ended up with no scenario.
    #
    # The count mismatch was warned about earlier - "3 scenarios but 4 test
    # case(s)" - and that told nobody WHICH one was left out. The story then
    # opened a pull request claiming four test cases and delivering three,
    # and the gap was invisible until somebody counted.
    #
    # Fewer scenarios than cases is sometimes deliberate: two cases can share
    # one scenario. So this is a warning, not a gate - but it now names the
    # case, so the decision is a decision rather than an oversight. A scenario
    # carries ONE test case's marker, so a shared one leaves the other case
    # untraceable: run() names it in the pull request and on the story
    # (agents/agent2_coverage.py, F-13).
    _unpaired = [tc for _i, tc in enumerate(test_cases) if _i not in _claimed]
    if _unpaired:
        logger.warning(
            "%d test case(s) got no scenario of their own: %s. If that is "
            "deliberate - one scenario covering several cases - say so in the "
            "pull request body. If it is not, the story is shipping less "
            "coverage than it claims.",
            len(_unpaired),
            ", ".join(
                str((tc or {}).get("key") or (tc or {}).get("summary") or tc)[:60]
                for tc in _unpaired
            ),
        )

    return "".join(out_lines)


_STEP_DECORATOR_NAMES = {"given", "when", "then"}


def _is_parseable_step_def(content: str) -> bool:
    """True if `content` is a real, parseable step-def file we can splice into:
    non-empty, valid Python, and containing at least one step decorator.

    Distinct from `_looks_like_useful_python` (which also enforces a minimum
    size to detect *degraded LLM output*). A legitimate one-scenario step-def
    file can be small, so the splice gate must not reject it on size alone.
    """
    if not content or not content.strip():
        return False
    try:
        ast.parse(content)
    except SyntaxError:
        return False
    return any(dec in content for dec in ("@given", "@when", "@then"))


def _missing_feature_steps(
    feature_content: str, step_def_content: str
) -> list[tuple[str, str]]:
    """Return the (keyword, phrase) steps in `feature_content` that have NO
    matching decorator in `step_def_content`, de-duplicated, order-preserved.

    Uses the same extraction + matching backends as the coverage validator, so
    "covered" here means what pytest-bdd would resolve at runtime.
    """
    required = _extract_feature_steps(feature_content)
    decorators = _extract_decorator_phrases(step_def_content)
    missing: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for keyword, phrase in required:
        if keyword is None:  # malformed And/But with no prior concrete keyword
            continue
        covered = any(
            dec_kind == keyword and _phrase_matches(phrase, dec_phrase, ptype)
            for dec_kind, dec_phrase, ptype in decorators
        )
        key = (keyword, phrase)
        if not covered and key not in seen:
            seen.add(key)
            missing.append(key)
    return missing


def _extract_new_step_functions(snippet: str) -> list[str]:
    """Extract decorated step-definition function blocks (source text, decorators
    included) from an LLM snippet. Returns [] if it doesn't parse or has none."""
    code = extract_code_from_response(snippet)
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    lines = code.splitlines()
    blocks: list[str] = []
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        deco_names: set[str] = set()
        for d in node.decorator_list:
            f = d.func if isinstance(d, ast.Call) else d
            name = getattr(f, "id", None) or getattr(f, "attr", None)
            if name:
                deco_names.add(name)
        if not (deco_names & _STEP_DECORATOR_NAMES):
            continue
        start = min([node.lineno] + [d.lineno for d in node.decorator_list]) - 1
        end = node.end_lineno
        blocks.append("\n".join(lines[start:end]))
    return blocks


def _ensure_parsers_import(content: str) -> str:
    """Insert `from pytest_bdd import parsers` after the last top-level import
    if the content uses `parsers.` but never imports it. Best-effort; returns
    content unchanged if no import anchor is found."""
    lines = content.splitlines()
    last_import = None
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("import ") or s.startswith("from "):
            last_import = i
    if last_import is None:
        return content
    lines.insert(last_import + 1, "from pytest_bdd import parsers")
    return "\n".join(lines)


def _feature_titles(content: str) -> list[str]:
    """Scenario titles of a feature file - the parser core/in_flight.py uses."""
    _h, blocks = parse_feature_file(content)
    return [t for t in (_scenario_title(b) for b in blocks) if t]
