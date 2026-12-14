"""
Configuration package.

Provides centralized utilities for project configuration, paths,
environment-variable validation, and branch-name validation.

Usage in agents:
    from config import validate_required_env, tracker_env_vars, model_env_vars
    validate_required_env(tracker_env_vars() + model_env_vars())
    key = extract_story_key("auto/PROJ-123-feature")  # → "PROJ-123"

Every list of variables comes from the configured adapter - the tracker's,
the repository host's, the model provider's - never from a tool's name here.
"""
import os
import re


# ─────────────────────────────────────────────────────────────
# Constants
# ─────────────────────────────────────────────────────────────

# Jira issue key pattern. Matches the standard Atlassian format:
#   - One or more uppercase letters (the project prefix)
#   - A hyphen
#   - One or more digits (the issue number)
#
# This works for ANY project prefix:
#   PRJ-1, PROJ-123, MOBILE-42, BACKEND-5678, INFRA-1, EPIC-3, etc.
#
# Anchored with word boundaries so it doesn't accidentally match inside
# a larger word (e.g., would not match "MYAPP-VERSION-1" as a key).
# The issue-key shape lives with the tracker (integrations/tracker.key_regex,
# tracker.key_pattern in config.yaml); this name is kept for older imports and
# is the default shape only.
JIRA_KEY_PATTERN = re.compile(r"\b([A-Z][A-Z0-9_]*-\d+)\b")

# The variables each agent requires are the configured ADAPTERS' - the
# tracker's (integrations.tracker.required_env), the repository host's
# (integrations.repo_host.required_env) and the model provider's
# (integrations.model_provider.required_env): another tool reads other names.


def tracker_env_vars() -> list:
    """The variables the configured tracker adapter needs."""
    from integrations.tracker import required_env
    return required_env()


def host_env_vars() -> list:
    """The variables the configured repository-host adapter needs."""
    from integrations.repo_host import required_env
    return required_env()


def model_env_vars() -> list:
    """The variables the configured model provider needs."""
    from integrations.model_provider import required_env
    return required_env()


# ─────────────────────────────────────────────────────────────
# Errors
# ─────────────────────────────────────────────────────────────

class MissingEnvVarError(RuntimeError):
    """Raised when required environment variables are not set.

    We use a dedicated exception type (instead of plain RuntimeError) so
    callers and tests can catch it specifically.
    """
    pass


class InvalidBranchNameError(ValueError):
    """Raised when a branch name doesn't follow the Jira-key convention.

    The pipeline assumes branches contain an issue key like PROJ-123 so that
    Agent 5 (Reporter) can map a CI run back to the correct Jira story.
    Branches without a key are valid for ad-hoc work but are skipped by
    the AI pipeline (no comment posted).
    """
    pass


# ─────────────────────────────────────────────────────────────
# Environment validation
# ─────────────────────────────────────────────────────────────

_env_file_loaded = False


def _ensure_env_file_loaded() -> None:
    """Load `<project_root>/.env` into os.environ exactly once, if it exists.

    Why this lives here:
        Every agent calls validate_required_env() before it touches any
        integration. But `load_dotenv()` is only called inside
        integrations/jira_client.py and integrations/github_client.py, and
        those imports are DEFERRED by the adapter factories in
        integrations/tracker.py and integrations/repo_host.py (so an unused
        adapter's dependency need not be installed). Nothing had therefore
        loaded `.env` by the time validation ran, and every variable looked
        missing even when `.env` was correctly filled in.

        In CI this was invisible: the variables arrive from the workflow
        `env:` blocks, so `.env` is never needed. The bug only bit local dev.

    override=False is deliberate: a real environment variable must always
    beat `.env`, so a stray local file can never shadow a CI secret.

    A missing python-dotenv is not fatal — variables may legitimately come
    from the real environment alone, which is exactly the CI case.
    """
    global _env_file_loaded
    if _env_file_loaded:
        return
    _env_file_loaded = True
    try:
        from dotenv import load_dotenv
        from config.paths import ENV_FILE
    except ImportError:
        return
    if ENV_FILE.exists():
        load_dotenv(ENV_FILE, override=False)


def validate_required_env(required_vars: list[str]) -> None:
    """Verify that all listed environment variables are set and non-empty.

    Why this exists:
        Without it, missing config produces cryptic downstream errors
        (e.g., a 401 from Jira because JIRA_API_TOKEN is empty, or a
        confusing AttributeError because some os.getenv() returned None).
        Validating up-front means agents fail FAST with a clear, actionable
        message instead of failing LATE somewhere deep in a tool call.

    Args:
        required_vars: Names of env vars that MUST be set.

    Raises:
        MissingEnvVarError: if any listed variable is missing or empty.
                            The message lists ALL missing vars at once
                            (not just the first), so the user can fix
                            everything in one go.
    """
    _ensure_env_file_loaded()
    missing = [name for name in required_vars if not os.getenv(name)]
    if missing:
        raise MissingEnvVarError(
            f"Missing required environment variable(s): {', '.join(missing)}. "
            f"For local dev, set them in .env (see .env.example for the format). "
            f"For CI, add them as the pipeline's secrets (GitHub: Settings → "
            f"Secrets and variables → Actions). "
            f"For a full reference, see docs/GUIDE.md (§ Configuration)."
        )


# ─────────────────────────────────────────────────────────────
# Branch-name validation
# ─────────────────────────────────────────────────────────────

def extract_story_key(branch_name: str | None) -> str | None:
    """Find a tracker issue key (tracker.key_pattern) in a branch name.
    Returns the key or None.

    Examples:
        extract_story_key("auto/PRJ-5-login")          → "PRJ-5"
        extract_story_key("feature/PROD-1234-foo")     → "PROD-1234"
        extract_story_key("PROJ-99-bare-key")          → "PROJ-99"
        extract_story_key("hotfix/MOBILE-42-urgent")   → "MOBILE-42"
        extract_story_key("feature/no-key-here")       → None
        extract_story_key("main")                      → None
        extract_story_key("")                          → None
        extract_story_key(None)                        → None

    The key can appear anywhere in the branch name; the regex finds
    the FIRST match. This is permissive by design — teams have different
    branch-naming conventions (`auto/`, `feature/`, `bugfix/`, etc.) and
    we don't want to lock anyone in.
    """
    if not branch_name:
        return None
    from integrations.tracker import key_regex
    match = key_regex().search(branch_name)
    return match.group(1) if match else None


# Its former name, kept so existing callers and client code still work.
extract_jira_key = extract_story_key


def is_valid_branch_for_pipeline(branch_name: str | None) -> bool:
    """Check whether a branch name has an issue key embedded.

    Used by Agent 5 (Reporter) to decide whether to post results to the tracker.
    Branches without a key are treated as ad-hoc / non-pipeline work and
    are skipped (gracefully, with a log message — not as an error).

    See docs/GUIDE.md (§ Branch naming) for the recommended convention.
    """
    return extract_story_key(branch_name) is not None


def assert_valid_branch_for_pipeline(branch_name: str | None) -> str:
    """Strict version: extract the issue key from branch or raise InvalidBranchNameError.

    Used by Agent 2 (Coder) when CREATING branches — it must produce a name
    that matches the convention so downstream agents can work with it. If
    Agent 2 ever generated a branch like 'auto/feature-with-no-key', this
    would catch it before the branch is pushed to GitHub.

    Returns:
        The extracted issue key.

    Raises:
        InvalidBranchNameError: if no key is found.
    """
    key = extract_story_key(branch_name)
    if not key:
        raise InvalidBranchNameError(
            f"Branch name {branch_name!r} does not contain a story key. "
            f"Branches must include a key in the format PREFIX-NUMBER "
            f"(e.g., 'auto/PROJ-123-feature'). "
            f"See docs/GUIDE.md (§ Branch naming) for the full convention."
        )
    return key