"""
Smoke test: verifies Jira, LLM, and Playwright all work end-to-end.

Run from the project root, either way:
    python -m scripts.smoke_test      (preferred - matches the other scripts)
    python scripts/smoke_test.py      (also works, see sys.path note below)

PreReq:pip install -r requirements.txt
playwright install chromium

"""
import os
import sys
from pathlib import Path

# Make the project root importable regardless of how this script is invoked.
#
# `python -m scripts.smoke_test` puts the CURRENT DIRECTORY on sys.path, so
# `from integrations...` resolves. `python scripts/smoke_test.py` instead puts
# scripts/ on sys.path[0], and the framework imports below fail with
# ModuleNotFoundError: No module named 'integrations'.
#
# Inserting the root explicitly makes both invocations work. Guarded against
# duplicates so re-running in the same interpreter is a no-op.
_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from dotenv import load_dotenv  # noqa: E402  (after the sys.path fix above)
from config.paths import CONFIG_YAML, ENV_FILE  # noqa: E402

load_dotenv(ENV_FILE)


def test_env_vars():
    """Make sure required env vars are present."""
    from config import model_env_vars, tracker_env_vars
    required = tracker_env_vars() + model_env_vars()
    missing = [v for v in required if not os.getenv(v)]
    if missing:
        print(f"❌ Missing env vars: {missing}")
        print("   Check your .env file.")
        sys.exit(1)
    print("✅ Env vars OK")


def test_tracker():
    """Verify the CONFIGURED tracker is reachable and usable.

    Goes through get_tracker() rather than importing a Jira client directly, so
    a client running on Xray / Azure DevOps / TestRail gets their own adapter
    smoke-tested instead of a hardcoded Jira check that could never pass.

    Probes only Protocol operations, so it works against any adapter.
    """
    from integrations.tracker import get_tracker

    tracker = get_tracker()
    name = type(tracker).__name__
    print(f"✅ Tracker adapter loaded: {name} (project: {tracker.project_key})")

    # A read that every tracker must support. An empty result is fine - it
    # proves auth and the query path work; it does not require open work.
    try:
        selection = {"issue_type": "Story", "required_labels": [], "excluded_labels": []}
        stories = tracker.find_stories_to_process(selection)
        print(f"   ✅ Read access OK — selection query returned {len(stories)} story(ies)")
    except Exception as e:
        print(f"   ❌ Read FAILED: {type(e).__name__}: {e}")
        print("      Check credentials and that the project/board exists.")
        raise

    # The issue types the project offers - the adapter's optional setup_facts
    # (integrations/tracker.py); a tracker with no such concept skips this.
    from core.ops_settings import section
    from integrations.tracker import capability
    facts = capability(tracker, "setup_facts")
    if facts is not None:
        try:
            issue_types = facts().get("issue_types") or []
            wanted = section("watch").get("test_case_type") or "Test Case"
            print(f"   Issue types available: {issue_types}")
            if wanted in issue_types:
                print(f"   ✅ '{wanted}' issue type is configured")
            else:
                print(f"   ⚠️  '{wanted}' issue type NOT found — needs to be added")
        except Exception:                                          # noqa: BLE001
            pass          # the check is informative only


def test_llm():
    """Verify the model provider's key and endpoint work (model_provider.type)."""
    from integrations.model_provider import default_model, get_provider
    model_name = (os.getenv("LLM_MODEL") or "").strip() or default_model()
    llm = get_provider().chat_model(model=model_name, temperature=0, max_tokens=64,
                                    max_retries=1, timeout=60)
    response = llm.invoke("Reply with exactly: PONG")
    print(f"✅ LLM OK — model: {model_name}, response: {response.content.strip()}")


def _app_base_url() -> str:
    """Resolve the app under test's URL. Priority: BASE_URL env >
    config.yaml app_under_test.base_url. App-agnostic by design —
    no application URL is hardcoded in the framework."""
    if os.getenv("BASE_URL"):
        return os.getenv("BASE_URL")
    from core import yaml_io
    cfg_path = CONFIG_YAML
    cfg = yaml_io.load_file(cfg_path)
    url = (cfg.get("app_under_test") or {}).get("base_url")
    if not url:
        print("\u274c No BASE_URL env var and no app_under_test.base_url in config.yaml")
        sys.exit(1)
    return url


def test_playwright():
    """Verify Playwright can launch a browser and reach the app under test."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(_app_base_url())
        title = page.title()
        browser.close()
    print(f"✅ Playwright OK — site title: {title!r}")


if __name__ == "__main__":
    print("=" * 50)
    print("Running smoke tests...")
    print("=" * 50 + "\n")
    try:
        test_env_vars()
        test_tracker()
        test_llm()
        test_playwright()
        print("\n" + "=" * 50)
        print("🎉 ALL SYSTEMS GO — setup complete!")
        print("=" * 50)
    except Exception as e:
        print(f"\n❌ FAILED: {type(e).__name__}: {e}")
        sys.exit(1)