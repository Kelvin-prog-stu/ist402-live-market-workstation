"""Model providers for the Decision API.

``OpenAIDecisions`` calls POST /v1/decisions through the official SDK. Tests pass a test double
with the same ``create`` method. Every provider failure becomes a ``ProviderFailure`` with a status
and a short reason that never contains the API key.
"""

from __future__ import annotations

import os
import re
from typing import Protocol

KEY_ENV = "OPENAI_API_KEY"
_KEY_LIKE = re.compile(r"sk-[A-Za-z0-9_\-*.]{4,}")


def redact(text: str) -> str:
    """Remove anything shaped like an OpenAI key (even masked) from an error message."""
    return _KEY_LIKE.sub("sk-[redacted]", text)


class ProviderFailure(Exception):
    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status = status  # timeout | provider_error | not_configured
        self.reason = redact(reason)


class DecisionProvider(Protocol):
    name: str

    def configured(self) -> bool: ...

    def create(self, body: dict, timeout_s: float) -> dict: ...


class OpenAIDecisions:
    name = "openai"

    def configured(self) -> bool:
        return bool(os.environ.get(KEY_ENV, "").strip())

    def create(self, body: dict, timeout_s: float) -> dict:
        if not self.configured():
            raise ProviderFailure("not_configured", f"{KEY_ENV} is not set in the project .env file")
        import openai  # imported lazily so the rest of the app runs without the package

        # max_retries=0: one button press is one request; a retry would hide a timeout from the student.
        client = openai.OpenAI(max_retries=0)
        try:
            decision = client.decisions.create(**body, timeout=timeout_s)
        except openai.APITimeoutError:
            raise ProviderFailure("timeout", f"no response within {timeout_s:g} s")
        except openai.AuthenticationError:
            raise ProviderFailure("provider_error", f"authentication failed (401): check {KEY_ENV} in .env")
        except openai.APIStatusError as exc:
            raise ProviderFailure("provider_error", f"HTTP {exc.status_code}: {_message(exc)}")
        except openai.APIConnectionError as exc:
            raise ProviderFailure("provider_error", f"connection failed: {type(exc).__name__}")
        except openai.OpenAIError as exc:
            raise ProviderFailure("provider_error", f"{type(exc).__name__}: {exc}")
        finally:
            client.close()
        return decision.model_dump(mode="json")


def _message(exc) -> str:
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        err = body.get("error", body)
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])[:300]
    return str(exc)[:300]
