"""
Central path resolution: where the FRAMEWORK lives, and where the PROJECT is.

Two roots (P0-1, the framework packaged in place):

- FRAMEWORK_ROOT - this code: agents, core, validators, scripts, the agents'
  prompt templates (prompts/*.md), the config schema. Derived from this
  file's location, so it is CWD-independent.
- PROJECT_ROOT - the application's project: config/config.yaml, the
  inventory, the app notes (prompts/app_context/), features, page objects,
  step definitions, reports, .env. `QA_PROJECT_ROOT` names it; unset, it is
  FRAMEWORK_ROOT, so a repository holding both (this one) works as before.

A client repository (templates/client/) runs the framework from a checkout
of a framework release with QA_PROJECT_ROOT set to its own root.

Usage:
    from config.paths import FEATURES_DIR, PROMPTS_DIR
    feature_file = FEATURES_DIR / "login.feature"
"""
import os
from pathlib import Path

# === Anchors ===
# This file lives at <framework_root>/config/paths.py.
FRAMEWORK_ROOT: Path = Path(__file__).resolve().parent.parent


def _project_root() -> Path:
    named = (os.environ.get("QA_PROJECT_ROOT") or "").strip()
    return Path(named).expanduser().resolve() if named else FRAMEWORK_ROOT


PROJECT_ROOT: Path = _project_root()


def _project_path_in_repo() -> str:
    """Where the project sits in its git repository, "" at the top: a client
    repository's root, this repository, or a folder of an application's own
    repository (`qa/`, `examples/<app>/`). `QA_PROJECT_PATH` names it; else it
    is found from the nearest folder holding `.git` above PROJECT_ROOT."""
    named = (os.environ.get("QA_PROJECT_PATH") or "").strip().strip("/")
    if named or "QA_PROJECT_PATH" in os.environ:
        return named
    for top in (PROJECT_ROOT, *PROJECT_ROOT.parents):
        if (top / ".git").exists():
            rel = PROJECT_ROOT.relative_to(top).as_posix()
            return "" if rel == "." else rel
    return ""


# Repository paths (a pull request's files, a file an agent writes) are
# project-relative everywhere in the code; the repository host's adapter adds
# and strips this prefix (integrations/github_client.py).
PROJECT_PATH_IN_REPO: str = _project_path_in_repo()

# === The framework's own files ===
AGENTS_DIR: Path = FRAMEWORK_ROOT / "agents"
SCRIPTS_DIR: Path = FRAMEWORK_ROOT / "scripts"
PROMPTS_DIR: Path = FRAMEWORK_ROOT / "prompts"          # the agents' prompt templates
CONFIG_SCHEMA: Path = FRAMEWORK_ROOT / "config" / "config.schema.yaml"
ORCHESTRATOR_DIR: Path = FRAMEWORK_ROOT / "orchestrator"

# === The project's files ===
CONFIG_DIR: Path = PROJECT_ROOT / "config"
FEATURES_DIR: Path = PROJECT_ROOT / "features"
PAGES_DIR: Path = PROJECT_ROOT / "pages"
REPORTS_DIR: Path = PROJECT_ROOT / "reports"
TESTS_DIR: Path = PROJECT_ROOT / "tests"
APP_CONTEXT_DIR: Path = PROJECT_ROOT / "prompts" / "app_context"   # the app notes

# === Specific files ===
CONFIG_YAML: Path = CONFIG_DIR / "config.yaml"
ENV_FILE: Path = PROJECT_ROOT / ".env"

# === Reporting subdirectories ===
ALLURE_RESULTS_DIR: Path = REPORTS_DIR / "allure-results"
ALLURE_REPORT_DIR: Path = REPORTS_DIR / "allure-report"


def feature_path(feature_name: str) -> Path:
    """Build a path to a .feature file. Pass with or without .feature extension."""
    if not feature_name.endswith(".feature"):
        feature_name += ".feature"
    return FEATURES_DIR / feature_name


def prompt_path(prompt_name: str) -> Path:
    """Build a path to a prompt template file."""
    if not prompt_name.endswith((".txt", ".md", ".yaml")):
        prompt_name += ".md"
    return PROMPTS_DIR / prompt_name
