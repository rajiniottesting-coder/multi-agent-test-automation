"""The built-in model provider: any endpoint speaking the OpenAI protocol.

OpenAI, Azure OpenAI's v1 endpoint, gateways such as LiteLLM and most
self-hosted model servers serve /v1/chat/completions. Reads OPENAI_API_KEY
(a secret) and OPENAI_API_BASE (the base URL, version path included, e.g.
https://gateway.example/v1). Everything that knows this protocol - the client
library, its error classes, its model listing - is here; the rest of the
framework asks integrations.model_provider.
"""
from __future__ import annotations

import os
from typing import Any

from integrations.model_provider import error_chain

KEY, BASE = "OPENAI_API_KEY", "OPENAI_API_BASE"


class OpenAICompatibleProvider:
    name = "openai_compatible"

    def chat_model(self, *, model: str, temperature: float, max_tokens: int,
                   max_retries: int, timeout: float) -> Any:
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(model=model, temperature=temperature, max_tokens=max_tokens,
                          api_key=os.getenv(KEY), base_url=os.getenv(BASE),
                          max_retries=max_retries, timeout=timeout)

    def is_transient(self, exc: BaseException) -> bool:
        """HTTP 5xx (529 overloaded included), a timeout or a dropped
        connection, as the client library raises them; 4xx never."""
        try:
            import openai
        except ImportError:                                        # pragma: no cover
            return False
        for e in error_chain(exc):
            if isinstance(e, openai.APIConnectionError):            # timeouts included
                return True
            status = getattr(e, "status_code", None)
            if isinstance(e, openai.APIStatusError) and isinstance(status, int) and status >= 500:
                return True
        return False

    def check_endpoint(self) -> None:
        """Raise when the endpoint refuses the key (its model listing) - the
        health check's `models` mode, which costs no model call."""
        import requests
        base = (os.getenv(BASE) or self.default_base()).rstrip("/")
        resp = requests.get(f"{base}/models", timeout=30,
                            headers={"Authorization": f"Bearer {os.getenv(KEY, '')}"})
        if resp.status_code >= 400:
            raise RuntimeError(f"HTTP {resp.status_code}")

    @staticmethod
    def default_base() -> str:
        """The endpoint the client library uses when OPENAI_API_BASE is unset."""
        from openai import OpenAI
        return str(OpenAI(api_key="unused").base_url)
