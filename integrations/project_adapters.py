"""A project's own tracker, repository-host or model-provider adapter, loaded by configuration.

The framework ships one adapter per kind (Jira, GitHub). A project on another
tool writes an adapter (the `Tracker` / `RepoHost` Protocol) and registers it
with `register_adapter`. Where that call runs must not be the framework's own
code: a client project consumes a release - a checkout pinned by
`.framework-version`, or the container image with the project mounted at
/project - and never edits it. So the project names its module in its own
config.yaml and the framework imports it before it resolves the tool:

    tracker:
      type: "linear"
      adapter_module: "adapters/linear_tracker.py"   # or a dotted name: adapters.linear_tracker
    repo_host:
      type: "gitlab"
      adapter_module: "adapters/gitlab_host.py"

A path is read relative to the project root (config.paths.PROJECT_ROOT); a
dotted name is imported with the project root on sys.path. The module's import
calls `integrations.tracker.register_adapter(...)` /
`integrations.repo_host.register_adapter(...)` with the type's name.

Loaded once per process and per section. Never raises: a module that cannot
be found or imported is logged and the lookup then fails as before ("Unknown
tracker type ... Available: ..."), naming the module that did not load.
"""
from __future__ import annotations

import importlib
import importlib.util
import logging
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

SECTIONS = ("tracker", "repo_host", "model_provider")
_loaded: dict[tuple, str] = {}        # (section, root) -> "" (none named / loaded) or the error


def configured_module(section: str, root: Path | None = None) -> str:
    """`<section>.adapter_module` from config.yaml (the project's, or the one
    under `root`), or "". Read as text when no YAML parser is installed yet (a
    step before the dependencies)."""
    try:
        from config.paths import CONFIG_YAML
        if root is not None:
            CONFIG_YAML = Path(root) / "config" / "config.yaml"
    except Exception:                                              # noqa: BLE001
        return ""
    try:
        from core import yaml_io
        data = yaml_io.load_file(CONFIG_YAML) or {}
        return str((data.get(section) or {}).get("adapter_module") or "").strip()
    except ImportError:
        try:
            text = Path(CONFIG_YAML).read_text(encoding="utf-8")
        except OSError:
            return ""
        return _child_from_text(text, section, "adapter_module")
    except Exception:                                              # noqa: BLE001
        return ""


def _child_from_text(text: str, section: str, key: str) -> str:
    """`<section>.<key>` read from YAML text without a parser."""
    inside, child = False, None
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        if indent == 0:
            if inside:
                return ""
            inside = line.split("#")[0].strip() == f"{section}:"
            continue
        if inside:
            child = indent if child is None else child
            name, _, value = line.strip().partition(":")
            if indent == child and name == key:
                return value.split("#")[0].strip().strip("\"'")
    return ""


def _root() -> Path:
    from config.paths import PROJECT_ROOT
    return Path(PROJECT_ROOT)


def _import(spec: str, root: Path) -> None:
    if spec.endswith(".py") or "/" in spec or "\\" in spec:
        path = Path(spec)
        path = path if path.is_absolute() else root / path
        if not path.is_file():
            raise FileNotFoundError(f"{path} does not exist")
        name = "qa_project_adapter_" + "_".join(path.with_suffix("").parts[-2:])
        module_spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(module_spec)
        sys.modules[name] = module
        module_spec.loader.exec_module(module)
        return
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    importlib.import_module(spec)


def ensure(section: str, root: Path | str | None = None) -> str:
    """Import the project's adapter module for `section` once - the project's
    (config.paths), or the one at `root` (the onboarding check of another
    folder). Returns "" when it loaded or none is named, else why it did not
    load (also logged)."""
    base = Path(root) if root is not None else _root()
    key = (section, str(base.resolve()))
    if key in _loaded:
        return _loaded[key]
    spec = configured_module(section, base if root is not None else None)
    # Marked before the import and the log line: logging runs redaction, which
    # asks the adapters for their names - a call made meanwhile returns at
    # once instead of importing the module again.
    _loaded[key] = ""
    why = ""
    if spec:
        try:
            _import(spec, base)
        except Exception as e:                                     # noqa: BLE001
            why = f"{section}.adapter_module {spec!r} did not load: {type(e).__name__}: {e}"
        _loaded[key] = why
        if why:
            logger.error(why)
        else:
            logger.info("%s adapter module loaded: %s", section, spec)
    return why


def reset() -> None:
    """Forget what was loaded (tests)."""
    _loaded.clear()
