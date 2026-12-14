"""The configured model provider's settings for a CI job - no provider named
in a workflow.

The agents reach the model through the model-provider adapter
(integrations/model_provider.py), which declares the variables it reads
(`required_env`, `optional_env`; the built-in openai_compatible provider's
are OPENAI_API_KEY and OPENAI_API_BASE). Like the tracker's
(scripts/tracker_settings.py), a CI system that hands a job its settings as
JSON objects (GitHub Actions: `${{ toJSON(secrets) }}` and `${{ toJSON(vars) }}`,
.github/actions/model-settings) gives them to this script, and every name the
configured provider declares is handed to the job's later steps - a secret's
value as a secret, from the secrets first, else the variables. Nothing else
is handed on; the job runner (core/job_runner.py) gives the provider's
credentials only to the steps of the `llm` role.

    MODEL_SECRETS_JSON='{...}' MODEL_VARS_JSON='{...}' python -m scripts.model_settings

A required name that is set nowhere is reported by name; no value is ever
printed. MODEL_ENV_NAMES lists the names handed on, for a step that passes
them on by name (a container's `-e NAME`). Standard library only.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.tracker_settings import hand_on                       # noqa: E402

# The names handed on, no value (see scripts/tracker_settings.NAMES_VAR).
NAMES_VAR = "MODEL_ENV_NAMES"


def main(argv=None) -> int:
    from integrations import model_provider
    return hand_on(model_provider, "model provider", "MODEL_SECRETS_JSON",
                   "MODEL_VARS_JSON", NAMES_VAR)


if __name__ == "__main__":
    sys.exit(main())
