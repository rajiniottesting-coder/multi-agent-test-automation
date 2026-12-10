"""VALIDATION WINDOW ONLY - never merged (branch validation/agent-paths-injected).

Some TEST_TRACK rows wait for an event that cannot be produced on demand: the
model wording or writing something a particular way, a call failing, an error
quoting a secret, a page answering 521. This module makes exactly that one
thing happen inside a dispatched run of this branch; everything that reacts to
it is the code on main. Rules: validation/window_rules.json, each scoped by the
workflow name (GITHUB_WORKFLOW) and, for one story, its key (IN_STORY_KEY /
STORY_KEY). Every injection is logged with "VALIDATION WINDOW".
"""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

logger = logging.getLogger("validation.window")
_SEEN: dict = {}


def _rules() -> list:
    path = Path(__file__).resolve().parent.parent / "validation" / "window_rules.json"
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("rules", [])
    except (OSError, ValueError):
        return []


def _story() -> str:
    return (os.getenv("IN_STORY_KEY") or os.getenv("STORY_KEY") or "").strip().upper()


def _matching(call: str) -> list:
    wf, story = os.getenv("GITHUB_WORKFLOW", ""), _story()
    out = []
    for r in _rules():
        w = r.get("when", {})
        if w.get("workflow") and w["workflow"] != wf:
            continue
        if w.get("story") and w["story"] != story:
            continue
        if r.get("call") != call:
            continue
        out.append(r)
    return out


def _fill(text: str) -> str:
    """Secret-SHAPED stand-ins, built here so no scanner reads one in a file:
    none is a real credential."""
    token = "sk" + "-validation-" + "0000aaaa1111bbbb2222"
    signed = ("https://productionresultssa32.blob.core.windows.net/actions-results/"
              "0a1b/artifact.zip?rsct=application%2Fzip&se=2026-12-11T00%3A00%3A00Z"
              "&" + "sig=" + "Zx8kP2validationOnlyNotARealSignature0000%3D&sp=r&sv=2025-01-05")
    return (str(text).replace("{TOKEN}", token).replace("{EMAIL}", "qa.lead" + "@example.com")
            .replace("{SIGNED_URL}", signed))


def _nth(r: dict) -> bool:
    key = json.dumps(r, sort_keys=True)
    _SEEN[key] = _SEEN.get(key, 0) + 1
    return _SEEN[key] in set(r.get("n", [1]))


# ── failures ────────────────────────────────────────────────────────────────
def before_call(call: str) -> None:
    """Raise the failure a rule names for this call (`raise` / `budget`)."""
    for r in _matching(call):
        if r.get("do") not in ("raise", "budget") or not _nth(r):
            continue
        msg = _fill(r.get("args", {}).get("message") or f"injected provider failure ({call})")
        logger.error("VALIDATION WINDOW: injected %s for %s: %s", r["do"], call, msg)
        if r["do"] == "budget":
            from core.spend_budget import BudgetExceeded
            raise BudgetExceeded("story", msg, story=_story() or None, spent=8.0, limit=8.0)
        raise RuntimeError(msg)


def artifact_failure() -> None:
    for r in _matching("artifact_download"):
        if _nth(r):
            import requests
            msg = _fill(r["args"]["message"])
            logger.error("VALIDATION WINDOW: injected artifact download failure")
            raise requests.HTTPError(msg)


def unreachable(page_name: str):
    """(status, reason) a rule says this page answers with, else None."""
    for r in _matching("page_status"):
        if r.get("args", {}).get("page") == page_name:
            st = int(r["args"]["status"])
            logger.error("VALIDATION WINDOW: page %s answers HTTP %s", page_name, st)
            return st, f"HTTP {st}"
    return None


def blank_page(page_name: str) -> bool:
    """True when a rule says this page answers an empty document (E369): it
    loads, and none of its keys appear - the page check's NOT RENDERED."""
    for r in _matching("page_blank"):
        if r.get("args", {}).get("page") == page_name:
            logger.error("VALIDATION WINDOW: page %s answers an empty document", page_name)
            return True
    return False


# ── answers ─────────────────────────────────────────────────────────────────
def after_structured(schema: str, result, user_prompt: str = ""):
    for r in _matching(schema):
        if r.get("do") in ("raise", "budget") or not _nth(r):
            continue
        fn = _STRUCTURED.get(r["do"])
        if fn:
            logger.error("VALIDATION WINDOW: %s answer changed by %s", schema, r["do"])
            result = fn(result, user_prompt, r.get("args", {}))
    return result


def _kind(text: str) -> str:
    if re.search(r"^\s*Feature:", text, re.M) and re.search(r"Scenario", text):
        return "text:feature"
    if "pytest_bdd" in text:
        return "text:step_defs"
    if re.search(r"class\s+\w+\(\s*BasePage\s*\)", text):
        return "text:page_object"
    return "text:other"


def after_text(text: str) -> str:
    kind = _kind(text or "")
    for r in _matching(kind):
        if not _nth(r):
            continue
        fn = _TEXT.get(r["do"])
        if fn:
            new = fn(text, r.get("args", {}))
            if new != text:
                logger.error("VALIDATION WINDOW: %s answer changed by %s", kind, r["do"])
            text = new
    return text


# ── structured transforms ───────────────────────────────────────────────────
def _tc_keys(prompt: str) -> list:
    return re.findall(r"^## ([A-Z][A-Z0-9_]*-\d+): ", prompt or "", re.M)


def _plan_refuse(plan, prompt, args):
    keys = _tc_keys(prompt)
    plan.files_to_create = []
    plan.notes = "\n".join(f"Skipped: {k} -- {_fill(args['reason'])}" for k in keys)
    return plan


def _plan_keep_all(plan, prompt, args):
    plan.notes = "\n".join(l for l in (plan.notes or "").splitlines()
                           if not l.strip().startswith("Skipped:"))
    return plan


def _plan_drop_files(plan, prompt, args):
    plan.files_to_create = [f for f in plan.files_to_create
                            if f.file_path not in set(args["paths"])]
    return plan


def _plan_set_files(plan, prompt, args):
    """The plan writes these files for every test case (the model skipped them all)."""
    from core.schemas import FilePlan
    keys = _tc_keys(prompt)
    plan.files_to_create = [FilePlan(file_path=f["path"], file_type=f["type"], is_new_file=True,
                                     purpose=f["purpose"], related_test_cases=keys)
                            for f in args["files"]]
    plan.notes = ""
    return plan


def _rewrites_add_invented(result, prompt, args):
    """Two rewrites of one real passage (args.path, the line holding
    args.contains): one quoting only what the story states, one adding a
    quote nobody states - the first is applied, the second must be refused."""
    from core.schemas import NoteRewrite
    root = Path(__file__).resolve().parent.parent
    line = next((l.strip() for l in (root / args["path"]).read_text(encoding="utf-8").splitlines()
                 if args["contains"] in l), "")
    if not line:
        return result
    good = line.replace(args["replace"][0], args["replace"][1])
    result.rewrites = list(result.rewrites) + [
        NoteRewrite(path=args["path"], old=line, new=good, reason=args["reason"]),
        NoteRewrite(path=args["path"], old=line, new=good + " " + args["sentence"],
                    reason=args["reason"])]
    return result


def _fix_plan_force(result, prompt, args):
    for d in result.decisions:
        d.action = "fix"
        if args.get("files"):
            d.files = list(args["files"])
    return result


_STRUCTURED = {"plan_refuse": _plan_refuse, "plan_keep_all": _plan_keep_all,
               "plan_set_files": _plan_set_files,
               "plan_drop_files": _plan_drop_files,
               "rewrites_add_invented": _rewrites_add_invented,
               "fix_plan_force": _fix_plan_force}


# ── text transforms (the code inside a fence, if any) ───────────────────────
def _in_code(text: str, fn) -> str:
    m = re.search(r"```[a-zA-Z]*\n(.*?)```", text, re.S)
    if m:
        return text[:m.start(1)] + fn(m.group(1)) + text[m.end(1):]
    return fn(text)


def _first_step_func(code: str, param_like: str | None = None):
    for m in re.finditer(r"^(\s*)def (\w+)\(([^)]*)\)[^:]*:\s*$", code, re.M):
        params = [p.split(":")[0].split("=")[0].strip() for p in m.group(3).split(",")]
        if param_like is None or any(re.fullmatch(param_like, p) for p in params):
            return m, params
    return None, []


def _insert_after_def(code: str, m, line: str) -> str:
    indent = m.group(1) + "    "
    return code[:m.end()] + "\n" + indent + line + code[m.end():]


def _add_param(code: str, m, name: str) -> tuple:
    start, end = m.start(3), m.end(3)
    params = code[start:end]
    new = (params + (", " if params.strip() else "") + name)
    code = code[:start] + new + code[end:]
    m2 = re.compile(r"^(\s*)def (\w+)\(([^)]*)\)[^:]*:\s*$", re.M).search(code, m.start())
    return code, m2


def _feature_table(text, args):
    def fn(code):
        lines = code.split("\n")
        in_scn = False
        for i, l in enumerate(lines):
            if re.match(r"\s*Scenario", l):
                in_scn = True
                continue
            if in_scn and re.match(r"\s*(Given|When|Then|And)\b", l):
                ind = re.match(r"(\s*)", l).group(1) + "  "
                return "\n".join(lines[:i + 1] + [f"{ind}| field | value |",
                                                  f"{ind}| {args.get('field', 'name')} | "
                                                  f"{args.get('value', 'Jane Doe')} |"]
                                 + lines[i + 1:])
        return code
    return _in_code(text, fn)


def _step_sel(text, args):
    def fn(code):
        m, params = _first_step_func(code, r"\w+_page")
        if not m:
            return code
        fx = next(p for p in params if re.fullmatch(r"\w+_page", p))
        key = args.get("keys", {}).get(fx) or args.get("key", "heading")
        return _insert_after_def(code, m, f'{fx}.sel("{key}")')
    return _in_code(text, fn)


def _step_call(text, args):
    """A call to `fixture.method()` in the first step function (the fixture
    added to its parameters when missing)."""
    def fn(code):
        m, params = _first_step_func(code, args.get("only_with") or r".*")
        if not m:
            return code
        if args["fixture"] not in params:
            code, m = _add_param(code, m, args["fixture"])
        return _insert_after_def(code, m, f'{args["fixture"]}.{args["method"]}()')
    return _in_code(text, fn)


def _step_snapshot(text, args):
    def fn(code):
        m, params = _first_step_func(code, re.escape(args["fixture"]))
        if not m:
            return code
        return _insert_after_def(code, m, args["line"])
    return _in_code(text, fn)


def _po_no_inventory_page(text, args):
    return _in_code(text, lambda c: re.sub(r"^\s*INVENTORY_PAGE\s*=.*\n", "", c, flags=re.M))


_TEXT = {"feature_table": _feature_table, "step_sel": _step_sel, "step_call": _step_call,
         "step_snapshot": _step_snapshot, "po_no_inventory_page": _po_no_inventory_page}
