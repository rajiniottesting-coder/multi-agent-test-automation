"""Suggested methods for a reserved page object (E289).

The final gate refuses a story whose steps call a method a RESERVED page
object does not define: Agent 2 may never edit that file, so no repair can add
the method, and the blocked comment tells a person to add it. It named the
method and nothing more, so the person wrote it from nothing.

Here ONE light model call drafts each missing method from what the run already
has: the reserved file itself (its conventions and its methods), the step
function that calls the method, the page's elements in the app inventory and
the inherited BasePage helpers. A draft is shown only when

  - it is one `def` with the name and a signature that takes the call the
    step makes,
  - the code-safety check finds nothing in it, and
  - the static checks the repair loop runs on generated page objects find
    nothing NEW in the reserved file with the draft added (an unknown
    inventory key, a helper no class defines, a duplicate, a bare-verb name,
    a reader that does not wait ...).

A draft is TEXT ONLY: it goes into the blocked comment and the run log, never
into a file, a branch or a pull request. A person copies it in or ignores it.

Best-effort: a failed call, a draft that fails a check or the switch turned
off (`agents.agent2_coder.suggest_reserved_methods`) leaves the blocked
comment as it was. Generic: nothing here names an application, a page or a
method.
"""
from __future__ import annotations

import ast
import logging
import re
import textwrap
from pathlib import Path
from core.fences import fenced

logger = logging.getLogger(__name__)

# What one draft may be, and how much of each input the prompt carries.
MAX_DRAFT_LINES = 60
MAX_DRAFT_CHARS = 3000
_MAX_SITE_LINES = 40
_MAX_FILE_CHARS = 14000
_MAX_ELEMENTS = 80
_MAX_NOTE_CHARS = 300
_MAX_ELEMENT_NOTE_CHARS = 200
_MAX_MISSING_CHARS = 160
# Text that would end the comment's code block early (Markdown, or the
# tracker's own markup the Markdown is turned into).
_FENCE_BREAKERS = ("```", "{code", "{noformat")
_LINE_NO = re.compile(r"\bline \d+")


def _print(line: str) -> None:
    print(line, flush=True)


def _plain(text, limit: int) -> str:
    """Model text shown outside the code block: one line, no fence and no
    braces the tracker's markup would read as a macro."""
    text = " ".join(str(text or "").split()).replace("```", "")
    return text.replace("{", "(").replace("}", ")")[:limit]


# The page-object rules of the generation prompt (prompts/agent2_coder_generate.md)
# that the checks below enforce, by heading. Shown to the drafting call so a
# draft meets them first time: there is no repair call. One source of truth -
# a test fails when a heading here is no longer in that prompt.
PAGE_OBJECT_RULES = (
    "## If generating a page object `.py` file:",
    "### Locator discipline",
    "## A page-object method must say what it acts on",
    "## Method names must say WHAT",
    "## A reader must return what its NAME promises",
    "## A method a test asserts on must WAIT",
    "## A waiting predicate's docstring must say it waits",
    "## Never negate a WAITING probe",
    "### RULE: asserting that something is ABSENT",
    "### RULE: a selector that can match more than one element",
    "## Acting on ONE member of a family",
    "## A method that clicks its way to another page must confirm it arrived",
    "## confirm_arrival() belongs where you ARRIVE",
    "## A method that FILLS must first reach its own page",
)
_MAX_RULES_CHARS = 24000
_HEADING = re.compile(r"(?m)^#{1,4} ")
_PLACEHOLDER = re.compile(r"(?m)^\{[a-z_]+\}\s*$\n?")


def page_object_rules(generation_prompt: str, headings=PAGE_OBJECT_RULES) -> str:
    """The named sections of the generation prompt, each up to the next
    heading, placeholders removed, at most _MAX_RULES_CHARS."""
    text = generation_prompt or ""
    starts = [m.start() for m in _HEADING.finditer(text)] + [len(text)]
    out = []
    for heading in headings:
        i = text.find("\n" + heading)
        i = 0 if text.startswith(heading) else (i + 1 if i >= 0 else -1)
        if i < 0:
            continue
        end = next(s for s in starts if s > i)
        out.append(_PLACEHOLDER.sub("", text[i:end]).strip())
    joined = "\n\n".join(out)
    return joined[:_MAX_RULES_CHARS]


# ── what is needed, and where it is called ──────────────────────────────

def needs(errors, limit: int = 3) -> list:
    """The reserved methods the refusal names (core.blocked.reserved_methods),
    at most `limit`, in the order the errors give them."""
    from core.blocked import reserved_methods
    return reserved_methods(errors)[:max(0, int(limit))]


def _function_at(tree: ast.AST, line: int):
    """The innermost function whose lines (decorators included) hold `line`."""
    best = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            start = min([node.lineno] + [d.lineno for d in node.decorator_list])
            if start <= line <= (node.end_lineno or node.lineno):
                if best is None or start >= best[0]:
                    best = (start, node)
    return best


def _call_shape(tree: ast.AST, line: int, method: str):
    """(positional count, keyword names) of the call to `.method(` on `line`,
    or None when it is not there or passes *args / **kwargs."""
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == method and getattr(node, "lineno", 0) == line):
            if any(isinstance(a, ast.Starred) for a in node.args) \
                    or any(k.arg is None for k in node.keywords):
                return None
            return len(node.args), sorted(k.arg for k in node.keywords)
    return None


def call_site(files, need: dict) -> dict:
    """The step function that makes the call, as the files are NOW:
    {"code": its source (cut), "shape": (positional, keywords) or None}.
    Empty code when the step file is not in the batch or the line holds no
    such call (a repair has rewritten it since)."""
    path, line, method = need.get("step_file"), int(need.get("line") or 0), need.get("method")
    source = next((getattr(f, "content", "") or "" for f in files or []
                   if getattr(f, "file_path", "") == path), "")
    if not (source and line):
        return {"code": "", "shape": None}
    lines = source.splitlines()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {"code": "", "shape": None}
    shape = _call_shape(tree, line, method)
    if shape is None and not re.search(rf"\.{re.escape(method)}\(",
                                       lines[line - 1] if line <= len(lines) else ""):
        return {"code": "", "shape": None}
    found = _function_at(tree, line)
    if found:
        start, node = found
        body = lines[start - 1:node.end_lineno]
    else:
        body = lines[max(0, line - 6):line + 5]
    if len(body) > _MAX_SITE_LINES:
        body = body[:_MAX_SITE_LINES] + ["    # ... (cut)"]
    return {"code": "\n".join(body), "shape": shape}


def record_sites(sites: dict, files, errors) -> None:
    """Keep each reserved call's step function as it was when the error was
    first seen. The repair goes on after it - it may delete the call or stand
    something else in - so by the final gate the line it named may hold other
    code; the draft is made from the step that needed the method."""
    if sites is None:
        return
    from core.blocked import reserved_methods
    for need in reserved_methods(errors):
        key = f"{need['class']}.{need['method']}"
        if key not in sites:
            site = call_site(files, need)
            if site["code"]:
                sites[key] = site


# ── the reserved file and its page ───────────────────────────────────────

def _class_node(tree: ast.AST, name: str):
    return next((n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == name),
                None)


def _inventory_page(cls: ast.ClassDef) -> str:
    for stmt in cls.body:
        if (isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name)
                                                and t.id == "INVENTORY_PAGE" for t in stmt.targets)
                and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)):
            return stmt.value.value
    return ""


def reserved_source(project_root, path: str, files=()) -> str:
    """The reserved file as the run sees it: in the batch if it is there (as
    context), else committed. '' when it cannot be read."""
    for f in files or []:
        if getattr(f, "file_path", "") == path and getattr(f, "content", ""):
            return f.content
    try:
        return (Path(project_root) / path).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return ""


def page_elements(inventory: dict, page: str) -> str:
    """The page's elements for the prompt: key, selector, and the inventory's
    own word on it (conditional, a note), at most _MAX_ELEMENTS."""
    entry = (((inventory or {}).get("pages") or {}).get(page)) or {}
    elements = entry.get("elements") or {}
    if not isinstance(elements, dict) or not elements:
        return "(the app inventory has no elements for this page)"
    conditional = set(entry.get("conditional") or [])
    notes = entry.get("elements_notes") or {}
    out = []
    for key, value in list(elements.items())[:_MAX_ELEMENTS]:
        selector = value.get("selector", "") if isinstance(value, dict) else value
        marks = []
        if isinstance(value, dict) and value.get("status"):
            marks.append(str(value["status"]))
        if key in conditional:
            marks.append("conditional: shown only after an interaction")
        note = " ".join(str(notes.get(key) or "").split())[:_MAX_ELEMENT_NOTE_CHARS]
        line = f"- `{key}`: `{selector}`"
        if marks:
            line += f" [{'; '.join(marks)}]"
        if note:
            line += f" - {note}"
        out.append(line)
    if len(elements) > _MAX_ELEMENTS:
        out.append(f"- ... and {len(elements) - _MAX_ELEMENTS} more")
    return "\n".join(out)


def splice(source: str, class_name: str, code: str) -> str:
    """`source` with `code` (one method, any indentation) added at the end of
    `class_name`'s body, indented like that body. '' when the class is not
    there or the source does not parse."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return ""
    cls = _class_node(tree, class_name)
    if cls is None or not cls.body:
        return ""
    indent = " " * cls.body[0].col_offset
    method = textwrap.indent(textwrap.dedent(code).strip("\n"), indent)
    lines = source.splitlines()
    end = cls.end_lineno or len(lines)
    return "\n".join(lines[:end] + ["", method] + lines[end:]) + "\n"


# ── the check a draft passes before anyone sees it ───────────────────────

def _first_sentences(text, limit: int) -> str:
    """`text` on one line, cut after the last full sentence within `limit`."""
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = cut.rfind(". ")
    return (cut[:end + 1] if end > 0 else cut.rstrip() + "...")


def _as_method(raw: str) -> str:
    """The draft with its `def` at column 0. A model that drops the first
    line's indent but keeps the body's (def at 0, body at 8) gets the body
    moved back by 4, so it shows as written inside a class."""
    lines = raw.split("\n")
    rest = [ln for ln in lines[1:] if ln.strip()]
    if (lines and lines[0] == lines[0].lstrip() and rest
            and all(len(ln) - len(ln.lstrip()) >= 8 for ln in rest)):
        return "\n".join([lines[0]] + [ln[4:] if ln.strip() else ln for ln in lines[1:]])
    return textwrap.dedent(raw)


def _without_line(error) -> str:
    """An error as compared before and after the draft: line numbers move."""
    return _LINE_NO.sub("line N", str(error))


def check(draft_code: str, need: dict, site: dict, source: str, collect, allow=()) -> tuple:
    """(code to show, problem). The code is the method indented as inside its
    class; the problem is '' when every check passed, else why it is not
    shown. `collect(files) -> errors` is the repair loop's static checks."""
    from validators.code_safety import unsafe_calls
    from validators.method_resolution_validator import _bindable_signatures, _call_binds
    raw = (draft_code or "").strip("\n")
    if not raw.strip():
        return "", "no code was drafted"
    if any(b in raw for b in _FENCE_BREAKERS):
        return "", "it contains a code-block fence"
    code = _as_method(raw)
    if len(code.splitlines()) > MAX_DRAFT_LINES or len(code) > MAX_DRAFT_CHARS:
        return "", f"it is longer than {MAX_DRAFT_LINES} lines or {MAX_DRAFT_CHARS} characters"
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return "", f"it does not parse ({e.msg}, line {e.lineno})"
    if len(tree.body) != 1 or not isinstance(tree.body[0], (ast.FunctionDef,
                                                            ast.AsyncFunctionDef)):
        return "", "it is not exactly one method"
    fn = tree.body[0]
    if fn.name != need["method"]:
        return "", f"it defines `{fn.name}`, not `{need['method']}`"
    if fn.decorator_list:
        return "", "it has a decorator; the step calls a plain method"
    if not fn.args.args or fn.args.args[0].arg != "self":
        return "", "its first parameter is not `self`"
    unsafe = unsafe_calls(code, allow)
    if unsafe:
        return "", f"the code-safety check refuses it: line {unsafe[0][0]} {unsafe[0][1]}"
    shape = (site or {}).get("shape")
    if shape is not None:
        sig = (_bindable_signatures("class _Draft:\n" + textwrap.indent(code, "    "))
               .get("_Draft", {}).get(fn.name))
        n, keywords = shape
        if sig is not None and not _call_binds(sig, n, set(keywords)):
            words = f"{n} argument(s)" + (f", keywords {', '.join(keywords)}" if keywords else "")
            return "", f"its parameters do not take the call the step makes ({words})"
    spliced = splice(source, need["class"], code)
    if not spliced:
        return "", f"`{need['class']}` was not found in `{need['file']}`"
    from core.schemas import GeneratedFile
    before = collect([GeneratedFile(file_path=need["file"], content=source, is_new_file=False)])
    after = collect([GeneratedFile(file_path=need["file"], content=spliced, is_new_file=False)])
    known = {_without_line(e) for e in before or []}
    new = [e for e in after or [] if _without_line(e) not in known]
    if new:
        return "", f"a check on the page object refuses it: {_first_sentences(new[0], 300)}"
    shown = textwrap.indent(code, " " * 4)
    return shown, ""


# ── the one call ─────────────────────────────────────────────────────────

def build_prompt(asked: list, sites: dict, sources: dict, inventory: dict,
                 helpers: str, rules: str = "") -> str:
    """The user prompt: each reserved file once, its page's elements, the
    helpers, then each method with the step that calls it."""
    parts = []
    for path, (cls_name, page) in sources["classes"].items():
        text = sources["text"][path]
        if len(text) > _MAX_FILE_CHARS:
            text = text[:_MAX_FILE_CHARS] + "\n# ... (cut)"
        parts += [f"## Reserved file `{path}` (class `{cls_name}`, inventory page "
                  f"`{page or 'none declared'}`)", "", fenced(text, "python"), "",
                  f"### Elements of inventory page `{page}`" if page else
                  "### Elements", "", page_elements(inventory, page) if page else
                  "(the class declares no INVENTORY_PAGE)", ""]
    if helpers:
        parts += [helpers.strip(), ""]
    if rules:
        parts += ["## The page-object rules the checks enforce", "",
                  "(From the code generator's own instructions: the draft is refused "
                  "if it breaks one. Ignore what they say about other files.)", "",
                  rules.strip(), ""]
    parts += ["## Methods to draft", ""]
    for need in asked:
        key = f"{need['class']}.{need['method']}"
        site = sites.get(key) or {}
        shape = site.get("shape")
        how = ""
        if shape is not None:
            n, kws = shape
            how = f" with {n} positional argument(s)" + (f" and keyword(s) {', '.join(kws)}"
                                                        if kws else "")
        parts += [f"### `{key}` (in `{need['file']}`)", "",
                  f"The step calls `{need.get('var') or 'page'}.{need['method']}(...)`{how}."]
        if site.get("code"):
            parts += ["The step function that calls it:", "", fenced(site["code"], "python")]
        else:
            parts += ["(The step function is no longer in the generated files; draft from "
                      "the method's name and the page.)"]
        parts.append("")
    return "\n".join(parts)


def _sources(asked: list, project_root, files) -> dict:
    """Each reserved file once: its text, and its class and inventory page."""
    out = {"text": {}, "classes": {}}
    for need in asked:
        path = need["file"]
        if path in out["text"]:
            continue
        text = reserved_source(project_root, path, files)
        out["text"][path] = text
        page = ""
        try:
            cls = _class_node(ast.parse(text), need["class"]) if text else None
            page = _inventory_page(cls) if cls is not None else ""
        except SyntaxError:
            pass
        out["classes"][path] = (need["class"], page)
    return out


# ── what the person sees ─────────────────────────────────────────────────

def render(results: list, not_drafted=(), limit: int = 0) -> str:
    """The blocked comment's section (Markdown), '' when nothing is to say.
    `not_drafted`: the methods past the per-refusal limit, named so none is
    dropped in silence."""
    if not results:
        return ""
    if any(r.get("code") for r in results):
        lines = ["**Suggested method(s) - drafted by the model, never committed.** Read each "
                 "one before copying it into the reserved file: a draft shown passed the "
                 "static checks generated page objects pass, not a test run. Merge the ones "
                 "the steps need in a pull request; the next scan runs the story again by "
                 "itself.", ""]
    else:
        lines = ["**Suggested method(s) - drafted by the model, none shown.** Each is listed "
                 "with the reason; a person writes the method in a pull request and merges "
                 "it; the next scan runs the story again by itself.", ""]
    for r in results:
        name = f"`{r['class']}.{r['method']}` ({r['file']})"
        if r.get("code"):
            note = f" - {r['note']}" if r.get("note") else ""
            # The first line says where it goes - and keeps the method's own
            # indent: the tracker trims a code block's leading whitespace, and
            # a `def` at column 0 above an indented body cannot be pasted as is.
            lines += [f"{name}{note}", "",
                      fenced(f"# in class {r['class']} ({r['file']})\n{r['code']}", "python"), ""]
        elif r.get("missing_elements"):
            lines += [f"{name} - not drafted: it needs element(s) the app inventory does not "
                      f"have: {'; '.join(r['missing_elements'])}. Add each (`python -m "
                      "scripts.plan_inventory element --page <page> --key <key> --selector "
                      "\"<selector>\"`) in a pull request and merge it; the next scan runs "
                      "the story again by itself.", ""]
        else:
            lines += [f"{name} - no draft shown: {r['problem'].rstrip('.')}. The Agent 2 run "
                      "log has the model's answer.", ""]
    if not_drafted:
        names = ", ".join(f"`{n['class']}.{n['method']}`" for n in not_drafted)
        lines += [f"Not drafted ({len(not_drafted)}, past the {limit} drafted per refusal - "
                  f"`agents.agent2_coder.suggest_reserved_methods_max`): {names}. The names "
                  "can differ between repair attempts for one need; add the ones the steps "
                  "still need.", ""]
    return "\n".join(lines).rstrip()


def _log(results: list, raw: dict, out=_print) -> None:
    """Each draft in the run log, folded; commands off while untrusted text prints."""
    from core import ci_env
    for r in results:
        status = "shown on the story" if r.get("code") else "not shown"
        body = []
        if r.get("problem"):
            body.append(f"Not shown: {r['problem']}")
        if r.get("missing_elements"):
            body.append("Needs element(s) the inventory lacks: " + "; ".join(r["missing_elements"]))
        if r.get("note"):
            body.append(f"Note: {r['note']}")
        body.append(r.get("code") or raw.get(f"{r['class']}.{r['method']}") or "(no code)")
        for line in ci_env.untrusted_block(
                f"Suggested method (not committed, {status}): {r['class']}.{r['method']}",
                "\n".join(body)):
            out(line)


def suggest(errors, files, *, sites=None, project_root, inventory, prompt: str, helpers: str,
            collect, llm_factory, limit: int = 3, allow=(), rules: str = "",
            out=_print) -> str:
    """The blocked comment's suggestions for the reserved methods `errors`
    name (Markdown), after ONE model call; '' when none is named. Raises only
    what the call itself raises (core.blocked catches it)."""
    from core.schemas import ReservedMethodDrafts
    from core.blocked import reserved_methods
    asked = needs(errors, limit)
    if not asked:
        return ""
    not_drafted = reserved_methods(errors)[len(asked):]
    sites = dict(sites or {})
    for need in asked:
        key = f"{need['class']}.{need['method']}"
        if not (sites.get(key) or {}).get("code"):
            site = call_site(files, need)
            if site["code"]:
                sites[key] = site
    sources = _sources(asked, project_root, files)
    user = build_prompt(asked, sites, sources, inventory, helpers, rules)
    answer = llm_factory().invoke_structured(system_prompt=prompt, user_prompt=user,
                                             output_schema=ReservedMethodDrafts)
    drafts = {(d.class_name.strip(), d.method_name.strip()): d
              for d in (answer.drafts or [])}
    # A class written another way (with its module, say) still matches when
    # exactly one draft has the method's name.
    by_method: dict = {}
    for d in answer.drafts or []:
        by_method.setdefault(d.method_name.strip(), []).append(d)
    results, raw = [], {}
    for need in asked:
        key = f"{need['class']}.{need['method']}"
        d = drafts.get((need["class"], need["method"]))
        if d is None and len(by_method.get(need["method"], [])) == 1:
            d = by_method[need["method"]][0]
        r = {"class": need["class"], "method": need["method"], "file": need["file"],
             "code": "", "problem": "", "note": "", "missing_elements": []}
        if d is None:
            r["problem"] = "the model's answer did not include it"
        else:
            r["note"] = _plain(d.note, _MAX_NOTE_CHARS)
            raw[key] = d.code or ""
            missing = [_plain(m, _MAX_MISSING_CHARS) for m in d.missing_elements or []
                       if str(m).strip()][:5]
            if not (d.code or "").strip() and missing:
                r["missing_elements"] = missing
            else:
                source = sources["text"].get(need["file"], "")
                if not source:
                    r["problem"] = f"`{need['file']}` could not be read to check it"
                else:
                    r["code"], r["problem"] = check(d.code, need, sites.get(key), source,
                                                    collect, allow)
        results.append(r)
    _log(results, raw, out)
    shown = sum(1 for r in results if r["code"])
    logger.info("Suggested methods for reserved page objects: %d of %d shown on the story",
                shown, len(results))
    return render(results, not_drafted, limit)
