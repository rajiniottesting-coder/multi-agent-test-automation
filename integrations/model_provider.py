"""The model provider - the only code that knows which model API the agents call.

Every model call goes through core/llm_client.LLMClient; LLMClient asks the
configured provider for its chat model. The provider is chosen by config.yaml,
never by code:

    model_provider:
      type: "openai_compatible"         # the built-in one (default)
      default_model: "claude-opus-4-6"  # when LLM_MODEL is not set
      adapter_module: ""                # a project's own provider (below)

The built-in `openai_compatible` provider (integrations/openai_compatible.py)
speaks the OpenAI /v1/chat/completions protocol, which OpenAI, Azure OpenAI's
v1 endpoint, gateways such as LiteLLM and most self-hosted servers serve; it
reads OPENAI_API_KEY and OPENAI_API_BASE. A provider with another protocol is
an adapter of the project's own: a module named by
`model_provider.adapter_module` (a path from the project root, or a dotted
name - integrations/project_adapters.py) whose import calls
`register_provider(name, factory, required_env=..., credentials=...)`.

A provider declares the variables it reads, so nothing else names them: the
agents check them before they start (config.model_env_vars), a pipeline hands
them to a job by name (.github/actions/model-settings), the job runner gives
its secret ones only to the steps whose role is `llm`
(core/job_runner.py), and redaction removes their values
(core/redaction.py).

This module imports nothing beyond the standard library at import time: the
job runner and redaction read the declared names before the dependencies are
installed. A provider's factory imports its client library when a model is
first built.
"""
from __future__ import annotations

import os
from typing import Any, Callable, Optional, Protocol

DEFAULT_TYPE = "openai_compatible"
SECTION = "model_provider"


class ModelProvider(Protocol):
    """What LLMClient needs of a provider."""

    def chat_model(self, *, model: str, temperature: float, max_tokens: int,
                   max_retries: int, timeout: float) -> Any:
        """A LangChain chat model (invoke(messages) -> AIMessage; model_copy())."""

    def is_transient(self, exc: BaseException) -> bool:
        """A provider outage (5xx, timeout, dropped connection), not a fault
        of the request: the call may go to the fallback model."""


# name -> factory() returning a ModelProvider; and the variables each reads.
_FACTORIES: dict[str, Callable[[], ModelProvider]] = {}
_REQUIRED_ENV: dict[str, list] = {DEFAULT_TYPE: ["OPENAI_API_KEY", "OPENAI_API_BASE"]}
_OPTIONAL_ENV: dict[str, list] = {DEFAULT_TYPE: []}
# The secret ones among them: only a step whose role is `llm` gets them.
_CREDENTIALS: dict[str, tuple] = {DEFAULT_TYPE: ("OPENAI_API_KEY",)}


def _openai_compatible() -> ModelProvider:
    from integrations.openai_compatible import OpenAICompatibleProvider
    return OpenAICompatibleProvider()


_FACTORIES[DEFAULT_TYPE] = _openai_compatible
# Bumped by every registration: a reader that caches the declared names
# (core/redaction.adapter_credentials) knows they changed.
GENERATION = 0


def register_provider(name: str, factory: Callable[[], ModelProvider],
                      required_env: Optional[list] = None,
                      optional_env: Optional[list] = None,
                      credentials: Optional[tuple] = None) -> None:
    """Register a model provider - a project's own (model_provider.adapter_module).

    `required_env`: the variables it cannot work without (checked by every
    agent before it starts); `optional_env`: the ones it reads when set;
    `credentials`: the secret ones among them (handed only to `llm` steps,
    removed from every log)."""
    global GENERATION
    key = name.strip().lower()
    GENERATION += 1
    _FACTORIES[key] = factory
    _REQUIRED_ENV[key] = list(required_env or [])
    _OPTIONAL_ENV[key] = list(optional_env or [])
    _CREDENTIALS[key] = tuple(credentials or ())


def _setting(key: str, default: str) -> str:
    """`model_provider.<key>` from config.yaml, also before the dependencies
    are installed (read as text then)."""
    try:
        from config.paths import CONFIG_YAML
    except Exception:                                              # noqa: BLE001
        return default
    try:
        from core import yaml_io
        data = yaml_io.load_file(CONFIG_YAML) or {}
        value = (data.get(SECTION) or {}).get(key)
    except ImportError:
        try:
            from pathlib import Path
            from integrations.project_adapters import _child_from_text
            value = _child_from_text(Path(CONFIG_YAML).read_text(encoding="utf-8"), SECTION, key)
        except Exception:                                          # noqa: BLE001
            value = None
    except Exception:                                              # noqa: BLE001
        value = None
    value = str(value).strip() if value is not None else ""
    return value or default


def _project_adapter() -> str:
    from integrations import project_adapters
    return project_adapters.ensure(SECTION)


def configured_type() -> str:
    """`model_provider.type`, or the built-in openai_compatible."""
    return _setting("type", DEFAULT_TYPE).lower()


def default_model() -> str:
    """The model when LLM_MODEL is not set: `model_provider.default_model`."""
    from core.ops_settings import DEFAULTS
    return _setting("default_model", DEFAULTS[SECTION]["default_model"])


def get_provider(provider_type: Optional[str] = None) -> ModelProvider:
    """The configured provider. Unknown -> ValueError naming the registered
    ones and, when it did not load, the project's adapter module."""
    why = _project_adapter()
    kind = (provider_type or configured_type()).strip().lower()
    factory = _FACTORIES.get(kind)
    if factory is None:
        raise ValueError(f"Unknown model provider '{kind}' (model_provider.type). Available: "
                         f"{', '.join(sorted(_FACTORIES))}" + (f". {why}" if why else ""))
    return factory()


def required_env(provider_type: Optional[str] = None) -> list:
    _project_adapter()
    return list(_REQUIRED_ENV.get((provider_type or configured_type()).lower(), []))


def optional_env(provider_type: Optional[str] = None) -> list:
    _project_adapter()
    return list(_OPTIONAL_ENV.get((provider_type or configured_type()).lower(), []))


def credentials(provider_type: Optional[str] = None) -> tuple:
    """The provider's secret variables - the `llm` role of a pipeline job."""
    _project_adapter()
    return tuple(_CREDENTIALS.get((provider_type or configured_type()).lower(), ()))


def registered_types() -> list:
    _project_adapter()
    return sorted(_FACTORIES)


# ── helpers a provider may use ───────────────────────────────────────────────

def copy_with_model(chat: Any, model: str) -> Any:
    """`chat` for another model, every other setting kept: LangChain chat
    models name the field `model_name` or `model`."""
    fields = getattr(type(chat), "model_fields", None) or {}
    for field in ("model_name", "model"):
        if field in fields or hasattr(chat, field):
            return chat.model_copy(update={field: model})
    raise TypeError(f"{type(chat).__name__} has no model field to change")


def status_of(exc: BaseException) -> Optional[int]:
    """The HTTP status an error carries (status_code / status / response)."""
    for attr in ("status_code", "status", "http_status"):
        value = getattr(exc, attr, None)
        if isinstance(value, int):
            return value
    response = getattr(exc, "response", None)
    value = getattr(response, "status_code", None)
    return value if isinstance(value, int) else None


def error_chain(exc: Optional[BaseException]):
    """exc, then its causes: a wrapper still shows the provider's error."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__ or exc.__context__


def generic_transient(exc: BaseException) -> bool:
    """Any provider's outage by its shape: HTTP 5xx, a timeout, a dropped
    connection - for a provider without its own rule."""
    for e in error_chain(exc):
        status = status_of(e)
        if isinstance(status, int) and status >= 500:
            return True
        if isinstance(e, (TimeoutError, ConnectionError)):
            return True
        name = type(e).__name__.lower()
        if "timeout" in name or "connection" in name:
            return True
    return False


def env(name: str) -> Optional[str]:
    """A provider's variable (os.environ; .env is loaded by the agents)."""
    return os.getenv(name)
