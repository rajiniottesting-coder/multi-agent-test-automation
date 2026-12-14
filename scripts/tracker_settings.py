"""The configured tracker's settings for a CI job - no tracker named in a workflow.

Every agent talks to the tracker through its adapter, and the adapter declares
the variables it reads (integrations.tracker: `required_env`, `optional_env`;
Jira's are JIRA_URL, JIRA_EMAIL, JIRA_API_TOKEN, JIRA_PROJECT_KEY and
JIRA_BOARD_ID). A workflow that listed them would name one tracker - and a
client project's synced copy of the workflows (scripts/client_sync.py) could
not be edited for another. So a CI system that hands a job its settings as
JSON objects (GitHub Actions: `${{ toJSON(secrets) }}` and `${{ toJSON(vars) }}`,
.github/actions/tracker-settings) gives them to this script, and every name the
configured adapter declares is handed to the job's later steps
(core.ci_env.export_env) - a secret's value as a secret, from the secrets
first, else the variables. Nothing else is handed on.

    TRACKER_SECRETS_JSON='{...}' TRACKER_VARS_JSON='{...}' python -m scripts.tracker_settings

A required name that is set nowhere is reported by name (the agents stop on
it with the same message); no value is ever printed. TRACKER_ENV_NAMES lists
the names handed on, for a step that passes them on by name (a container's
`-e NAME`). Standard library only: it runs before the dependencies are
installed too (the tracker's type is then read from config.yaml as text).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import ci_env                                          # noqa: E402


def _object(name: str) -> dict:
    try:
        data = json.loads(os.environ.get(name) or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


# The variable the names handed on are listed in (no value): a step that passes
# them on by name, and the Setup check, which must not hold a credential to
# see that it is set (core/job_runner.py gives it to its own role's steps only).
NAMES_VAR = "TRACKER_ENV_NAMES"


def settings(names: list, secrets: dict, variables: dict) -> tuple[dict, dict]:
    """(secret values, plain values) for `names`, set ones only - a name
    that is both a secret and a variable is taken from the secrets."""
    secret, plain = {}, {}
    for name in names:
        if isinstance(secrets.get(name), str) and secrets[name] != "":
            secret[name] = secrets[name]
        elif isinstance(variables.get(name), str) and variables[name] != "":
            plain[name] = variables[name]
    return secret, plain


def hand_on(adapter, label: str, secrets_var: str, vars_var: str, names_var: str) -> int:
    """Hand the variables `adapter` (a module with configured_type,
    required_env, optional_env) declares to the job's later steps - from the
    JSON objects in `secrets_var` / `vars_var` - and their names in
    `names_var`. Also the model provider's (scripts/model_settings.py)."""
    required, optional = adapter.required_env(), adapter.optional_env()
    secret, plain = settings(required + [n for n in optional if n not in required],
                             _object(secrets_var), _object(vars_var))
    handed = sorted([*secret, *plain])
    # <names_var>: the names handed on, no value - for a step that passes
    # them on by name (a container's `-e NAME`).
    ok = (ci_env.export_env({**plain, names_var: ",".join(handed)})
          and ci_env.export_env(secret, secret=True))
    kind = adapter.configured_type()
    print(f"{label} {kind}: handed on {', '.join(handed) or 'nothing'}")
    missing = [n for n in required if n not in secret and n not in plain]
    if missing:
        print(f"{label} {kind}: not set - {', '.join(missing)} (the agents stop on these)")
    return 0 if ok else 1


def main(argv=None) -> int:
    from integrations import tracker
    return hand_on(tracker, "tracker", "TRACKER_SECRETS_JSON", "TRACKER_VARS_JSON",
                   NAMES_VAR)


if __name__ == "__main__":
    sys.exit(main())
