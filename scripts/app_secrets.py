"""The application's login secrets, by their names - no role list in a workflow.

The browser tests, the inventory checks and Agent 2's exploration sign in as
the login ROLES the features name; each role's account is a secret named by
core.test_run.credential_variables: APP_USER_<ROLE>[_<SUFFIX>][_W<n>] and
APP_PASSWORD[_<ROLE>][...]. Which roles exist is the application's business,
so a framework workflow must not list them (the golden rule: no
application-specific information in framework files) - and a client
project's copy of the workflows (scripts/client_sync.py) cannot be edited to
add its own.

A CI system that hands the job its secrets as one JSON object (GitHub
Actions: `${{ toJSON(secrets) }}`, .github/actions/app-secrets) gives it to
this script in APP_SECRETS_JSON; every secret whose NAME is an application
credential is handed to the job's later steps (core.ci_env.export_env, as a
secret). Nothing else is: not the tracker's, the model's or the host's
credentials, which the browser run never needs.

    APP_SECRETS_JSON='{"APP_USER_ADMIN": "...", ...}' python3 scripts/app_secrets.py
    ... python3 scripts/app_secrets.py --names-only   # APP_SECRET_NAMES=<names>, no value

`--names-only` hands on only the names that are set (the setup check reports
them, scripts/setup.py). No value is ever printed. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import ci_env                                          # noqa: E402

# The names core.test_run.credential_variables builds - and nothing else.
APP_CREDENTIAL = re.compile(r"^APP_(USER_[A-Z0-9_]+|PASSWORD(_[A-Z0-9_]+)?)$")


def app_credentials(secrets: dict) -> dict:
    """The application's login secrets among `secrets` (set ones only)."""
    return {k: v for k, v in (secrets or {}).items()
            if isinstance(k, str) and APP_CREDENTIAL.match(k)
            and isinstance(v, str) and v != ""}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--names-only", action="store_true",
                    help="hand on APP_SECRET_NAMES (the names that are set), no value")
    args = ap.parse_args(argv)
    try:
        secrets = json.loads(os.environ.get("APP_SECRETS_JSON") or "{}")
    except ValueError:
        print("APP_SECRETS_JSON is not a JSON object - no application login handed on")
        return 1
    if not isinstance(secrets, dict):
        print("APP_SECRETS_JSON is not a JSON object - no application login handed on")
        return 1
    found = app_credentials(secrets)
    names = sorted(found)
    if args.names_only:
        ci_env.export_env({"APP_SECRET_NAMES": ",".join(names)})
        print(f"application login secrets set: {', '.join(names) or 'none'}")
        return 0
    if not found:
        print("no application login secret is set (APP_USER_<ROLE>, APP_PASSWORD) - "
              "tests that sign in will say which one they looked for")
        return 0
    if not ci_env.export_env(found, secret=True):
        return 1
    print(f"application login secrets handed on: {', '.join(names)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
