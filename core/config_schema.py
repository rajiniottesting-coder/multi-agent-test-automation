"""config/config.yaml checked against the framework's schema (P0-6).

Every block of config.yaml is merged over code defaults, so a misspelt key
(`enable: true` for `enabled`, `per_story_usd` written `per_story_usds`) was
read as absent and the default silently applied, and a wrong type (`"8"` for
a number, `yes` written as a string) failed somewhere later or not at all.

The schema (`config/config.schema.yaml`, framework-owned) names every key the
framework reads and its type. `problems()` compares a config with it:

  - a key of the wrong type                          -> ERROR
  - an unknown key close to a known one (a typo)     -> ERROR, "did you mean"
  - an unknown key the framework's code never names  -> WARNING (ignored)
  - an unknown key the framework's code does name    -> accepted (a setting
    read with a default that the schema does not list yet)

`null` is accepted for every key: it means "use the default". A block named
`"*"` in the schema is a map whose keys are data (aliases, label -> column,
a feature file -> its story), each value checked against the "*" schema.

Agents call `enforce()` at start: an ERROR stops the run with every problem
listed; WARNINGs are logged. `python -m scripts.onboarding_check` reports
both. Generic: the schema names settings, never the application's words.
"""
from __future__ import annotations

import difflib
import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "config" / "config.schema.yaml"
ERROR, WARNING = "error", "warning"
TYPES = {"str", "number", "bool", "list", "map", "any"}
_CODE_DIRS = ("agents", "core", "integrations", "scripts", "validators", "inventory_tools")
_CODE_FILES = ("tests/conftest.py", "tests/step_defs/conftest.py",
               "pages/base_page.py")                   # the framework's runtime files


class ConfigError(Exception):
    """config.yaml has keys of the wrong type, or misspelt keys."""


@dataclass(frozen=True)
class Problem:
    path: str
    severity: str
    message: str

    def __str__(self) -> str:
        return f"{self.severity.upper()} {self.path}: {self.message}"


def load_schema(path: Path = SCHEMA) -> dict:
    from core import yaml_io
    return yaml_io.load_file(path) or {}


@lru_cache(maxsize=1)
def _code_names() -> frozenset:
    """Every quoted identifier-like string in the framework's code: a key the
    code reads with `.get("key", default)` is a setting even when the schema
    does not list it yet."""
    names = set()
    files = [f for d in _CODE_DIRS if (ROOT / d).is_dir() for f in (ROOT / d).rglob("*.py")]
    files += [ROOT / f for f in _CODE_FILES if (ROOT / f).is_file()]
    for f in files:
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        names.update(re.findall(r"""["']([a-z][a-z0-9_]*)["']""", text))
    return frozenset(names)


def _type_of(value) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "str"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "map"
    return "any"


def _accepts(spec, value) -> bool:
    if value is None:
        return True
    if isinstance(spec, dict):
        return isinstance(value, dict)
    allowed = {t.strip() for t in str(spec).split("|")}
    return "any" in allowed or _type_of(value) in allowed


def _expected(spec) -> str:
    return "a mapping" if isinstance(spec, dict) else " or ".join(str(spec).split("|"))


def problems(config: dict, schema: dict | None = None, *, path: str = "") -> list[Problem]:
    """Every problem of `config` against `schema` (default: the framework's)."""
    schema = load_schema() if schema is None else schema
    found: list[Problem] = []
    if not isinstance(config, dict):
        return [Problem(path or "<root>", ERROR, "must be a mapping")]
    wildcard = schema.get("*")
    known = [k for k in schema if k != "*"]
    for key, value in config.items():
        where = f"{path}.{key}" if path else str(key)
        spec = schema.get(key, wildcard)
        if spec is None:
            close = difflib.get_close_matches(str(key), known, n=1, cutoff=0.8)
            if close:
                found.append(Problem(where, ERROR, f"unknown key - did you mean "
                                     f"'{close[0]}'? (as written it is ignored)"))
            elif str(key) not in _code_names():
                found.append(Problem(where, WARNING, "unknown key: the framework does "
                                     "not read it (ignored)"))
            continue
        if not _accepts(spec, value):
            found.append(Problem(where, ERROR, f"expected {_expected(spec)}, got "
                                 f"{_type_of(value)} {value!r}"[:200]))
            continue
        if isinstance(spec, dict) and isinstance(value, dict):
            found += problems(value, spec, path=where)
    return found


def check_file(config_path: Path | None = None, schema_path: Path = SCHEMA) -> list[Problem]:
    """problems() of a config file (default: this project's config.yaml)."""
    from core import yaml_io
    if config_path is None:
        from config.paths import CONFIG_YAML
        config_path = CONFIG_YAML
    try:
        config = yaml_io.load_file(config_path) or {}
    except Exception as e:                                         # noqa: BLE001
        return [Problem(str(config_path), ERROR, f"cannot be read: {e}")]
    return problems(config, load_schema(schema_path))


def enforce(config_path: Path | None = None) -> list[Problem]:
    """At an agent's start: raise ConfigError on any ERROR (every problem
    listed), log each WARNING. Returns the warnings."""
    found = check_file(config_path)
    errors = [p for p in found if p.severity == ERROR]
    warnings = [p for p in found if p.severity == WARNING]
    for w in warnings:
        logger.warning("config.yaml %s", w)
    if errors:
        raise ConfigError("config/config.yaml does not match the framework's schema "
                          "(config/config.schema.yaml):\n  " +
                          "\n  ".join(str(p) for p in found) +
                          "\nFix the keys above; `python -m scripts.onboarding_check` "
                          "checks it without running an agent.")
    return warnings
