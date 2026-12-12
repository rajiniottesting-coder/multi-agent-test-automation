#!/usr/bin/env python3
"""A support bundle: what someone helping with a problem needs, redacted (P2-19).

    python -m scripts.support_bundle                 this installation only
    python -m scripts.support_bundle --run <id>      and a CI run's job logs
    python -m scripts.support_bundle --run <id> --out bundle.zip

Writes one zip:
  README.txt        what is inside, and what was removed
  version.txt       the framework's version and commit, the project, Python,
                    the platform and the key packages' versions
  environment.txt   which settings are set - by NAME only, never a value
  config.yaml       the project's config, redacted
  config-check.txt  config.yaml against the framework's schema
  run.json          the run (with --run): workflow, event, branch, commit, result
  logs/<job>.txt    each job's log (with --run), redacted, the last
                    --max-log-lines lines of each

Redaction (core/redaction.py) removes every credential value the workflows
pass, the login values (APP_USER_*, APP_PASSWORD*), anything token- or
key-shaped, email addresses, credential headers and signed-URL signatures;
GitHub has already masked the secrets it knows in its logs. Read the bundle
before you share it: redaction removes what it can recognise, and an
application's own data in a log (a name, an order number) is not a secret.
Read-only: nothing is written but the zip.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import platform
import re
import sys
import zipfile
from pathlib import Path

if __name__ == "__main__":
    sys.modules.setdefault("scripts.support_bundle", sys.modules[__name__])

from config.paths import CONFIG_YAML

# Settings worth naming (set or not) - names only. The framework's own; every
# tool's are its adapter's (setting_prefixes()), so no tool is named here.
SETTING_PREFIXES = ("LLM_", "APP_USER_", "APP_PASSWORD", "QA_", "BASE_URL",
                    "PIPELINE_BUDGET", "PLAYWRIGHT_")


def setting_prefixes() -> tuple:
    """SETTING_PREFIXES and every variable the configured tracker,
    repository-host and model-provider adapters declare - another tool's
    names are listed too."""
    names: tuple = ()
    for read in ("tracker", "repo_host", "model_provider"):
        try:
            if read == "tracker":
                from integrations import tracker as mod
            elif read == "repo_host":
                from integrations import repo_host as mod
            else:
                from integrations import model_provider as mod
            names += tuple(mod.required_env())
            names += tuple(getattr(mod, "optional_env", lambda: [])())
        except Exception:                                          # noqa: BLE001
            continue
    return SETTING_PREFIXES + names
def packages() -> list:
    """The framework's runtime dependencies, as requirements.txt names them
    (the @dev-only section left out) - each adapter's client library
    included, with no tool named here."""
    from config.paths import FRAMEWORK_ROOT
    from scripts.runtime_lock import _REQ, _norm, dev_only
    try:
        text = (FRAMEWORK_ROOT / "requirements.txt").read_text(encoding="utf-8")
    except OSError:
        return []
    skip = dev_only(text)
    names = []
    for line in text.splitlines():
        if line.lstrip().startswith("#") or not line.strip():
            continue
        m = _REQ.match(line)
        if m and _norm(m.group(1)) not in skip and m.group(1) not in names:
            names.append(m.group(1))
    return names
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def redact(text: str, environ=os.environ) -> str:
    """core.redaction.redact, plus the login values a project may add
    (APP_USER_<ROLE>[_<SUFFIX>|_W<n>], APP_PASSWORD*) that SECRET_ENV does not
    name."""
    from core.redaction import MARK
    from core.redaction import redact as base
    text = str(text or "")
    extra = sorted({(v or "").strip() for k, v in environ.items()
                    if k.startswith(("APP_USER_", "APP_PASSWORD"))}, key=len, reverse=True)
    for value in extra:
        if len(value) >= 4:
            text = text.replace(value, MARK)
    return base(text, environ)


def version_text() -> str:
    from importlib import metadata
    from core.version import stamp
    from scripts.qa import version_lines
    lines = [stamp(), *version_lines()[1:],
             f"python: {platform.python_version()}",
             f"platform: {platform.system()} {platform.release()} ({platform.machine()})",
             f"made: {_dt.datetime.now(_dt.timezone.utc).strftime('%Y-%m-%d %H:%M')} UTC", ""]
    for name in packages():
        try:
            lines.append(f"{name}: {metadata.version(name)}")
        except metadata.PackageNotFoundError:
            lines.append(f"{name}: not installed")
    return "\n".join(lines) + "\n"


def environment_text(environ=os.environ) -> str:
    names = sorted(n for n in environ if n.startswith(setting_prefixes()))
    body = "\n".join(f"{n}: set" if (environ.get(n) or "").strip() else f"{n}: empty"
                     for n in names)
    return ("Settings in the environment, by name only (no value is ever written):\n"
            + (body or "(none)") + "\n")


def config_check_text() -> str:
    from core.config_schema import check_file
    try:
        found = check_file(CONFIG_YAML)
    except Exception as exc:                                       # noqa: BLE001
        return f"not checked: {exc}\n"
    return ("every key known and of its type\n" if not found else
            "\n".join(f"{p.severity}: {p.path}: {p.message}" for p in found) + "\n")


def _tail(text: str, lines: int) -> str:
    parts = text.splitlines()
    if len(parts) <= lines:
        return text
    return f"(the first {len(parts) - lines} lines left out)\n" + "\n".join(parts[-lines:]) + "\n"


def run_part(run_id: int):
    """({"run": ..., "jobs": [...]}, "") or (None, why)."""
    try:
        from integrations.repo_host import get_repo_host
        host = get_repo_host()
    except Exception as exc:                                       # noqa: BLE001
        return None, f"the repository host is not reachable ({type(exc).__name__}: {exc})"
    read = getattr(host, "run_logs", None)
    if not callable(read):
        return None, "the repository host adapter has no run_logs()"
    try:
        return read(run_id), ""
    except Exception as exc:                                       # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


def build(out: Path, run_id: int | None = None, max_log_lines: int = 4000,
          environ=os.environ, run_reader=run_part) -> dict:
    """Write the bundle; {"path", "files", "logs_note"}."""
    files: dict = {"version.txt": version_text(),
                   "environment.txt": environment_text(environ),
                   "config-check.txt": config_check_text()}
    try:
        files["config.yaml"] = redact(Path(CONFIG_YAML).read_text(encoding="utf-8"), environ)
    except OSError as exc:
        files["config.yaml"] = f"# not readable: {exc}\n"
    note = "no CI run asked for (--run)"
    if run_id is not None:
        part, why = run_reader(run_id)
        if part is None:
            note = f"the run's logs could not be read: {redact(why, environ)}"
        else:
            files["run.json"] = redact(json.dumps(part.get("run") or {}, indent=1), environ)
            for i, job in enumerate(part.get("jobs") or [], 1):
                name = _SAFE_NAME.sub("-", str(job.get("name") or f"job-{i}")).strip("-")[:60]
                files[f"logs/{i:02d}-{name}.txt"] = redact(
                    f"job: {job.get('name')} ({job.get('conclusion')})\n\n"
                    + _tail(str(job.get("log") or ""), max_log_lines), environ)
            note = f"{len(part.get('jobs') or [])} job log(s) of run {run_id}"
    files["README.txt"] = (
        "Support bundle - qa-agents-framework\n\n"
        f"Inside: {', '.join(sorted(files))}.\nRun logs: {note}.\n\n"
        "Redacted: every credential value the workflows pass, login values "
        "(APP_USER_*, APP_PASSWORD*), token- and key-shaped strings, email "
        "addresses, credential headers, signed-URL signatures. Settings are "
        "listed by name only.\nRead it before you share it: redaction removes "
        "what it recognises, and an application's own data in a log is not a "
        "secret.\n")
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, text in sorted(files.items()):
            zf.writestr(name, text)
    return {"path": out, "files": sorted(files), "logs_note": note}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Make a redacted support bundle.")
    ap.add_argument("--run", type=int, help="a CI run id: add its jobs' logs")
    ap.add_argument("--out", type=Path, help="the zip to write "
                                              "(default: support-<run or 'local'>-<time>.zip)")
    ap.add_argument("--max-log-lines", type=int, default=4000,
                    help="keep the last N lines of each job's log (default 4000)")
    args = ap.parse_args(argv)
    stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%d-%H%M")
    out = args.out or Path(f"support-{args.run or 'local'}-{stamp}.zip")
    done = build(out, args.run, args.max_log_lines)
    print(f"Support bundle: {done['path']} ({len(done['files'])} file(s); {done['logs_note']}).")
    print("Read it before you share it.")
    return 0 if args.run is None or "could not" not in done["logs_note"] else 1


if __name__ == "__main__":
    sys.exit(main())
