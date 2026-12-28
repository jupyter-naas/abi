"""Why a model provider refused a call, read from the exception's attributes.

A provider's exception text can hold credentials or prompt contents: nothing here
returns it or a part of it. Provider packages are not imported either; each names
the HTTP status its own way (``provider_status``).

Two identical copies, held together by ``tests/agent_parity``:
``naas_abi_core/services/model_registry/model_errors.py`` (core's agents run without
the SDK installed) and ``naas_abi_sdk/agents/_model_errors.py`` (the SDK never
imports core). Change them together.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

MODEL_ERROR = "MODEL_ERROR"
MODEL_CREDITS_EXHAUSTED = "MODEL_CREDITS_EXHAUSTED"
MODEL_ACCESS_REFUSED = "MODEL_ACCESS_REFUSED"
MODEL_RATE_LIMITED = "MODEL_RATE_LIMITED"

_CODES = {
    401: MODEL_ACCESS_REFUSED,
    402: MODEL_CREDITS_EXHAUSTED,
    403: MODEL_ACCESS_REFUSED,
    429: MODEL_RATE_LIMITED,
}

# The error's own name says more than the status: OpenAI answers 429 for an account out
# of credits, and an error inside a stream has no status of its own. Lower case.
_NAMED = {
    "insufficient_quota": MODEL_CREDITS_EXHAUSTED,  # OpenAI
    "billing_error": MODEL_CREDITS_EXHAUSTED,  # Anthropic
    "rate_limit_error": MODEL_RATE_LIMITED,  # Anthropic
    "rate_limit_exceeded": MODEL_RATE_LIMITED,  # OpenAI
    "throttlingexception": MODEL_RATE_LIMITED,  # Bedrock
}
_DOWN = {
    "server_error",  # OpenAI
    "api_error",  # Anthropic
    "overloaded_error",
    "internalserverexception",  # Bedrock
    "modelstreamerrorexception",
    "serviceunavailableexception",
}
# Anthropic answers 400 ``invalid_request_error`` without credits: only its text tells.
_NO_CREDITS_TEXT = "credit balance is too low"

# What a person reads in the chat.
MODEL_ERROR_SENTENCES = {
    MODEL_CREDITS_EXHAUSTED: (
        "The model provider's account has no credits left, or not enough for this "
        "request. An administrator must top it up."
    ),
    MODEL_ACCESS_REFUSED: (
        "The model provider refused access: its API key is missing, invalid or not "
        "allowed to use this model. An administrator must check it."
    ),
    MODEL_RATE_LIMITED: (
        "This model is rate limited. Pick another model in the agent menu and try again."
    ),
    MODEL_ERROR: "The model provider failed. Pick another model and try again.",
}


def causes(exc: BaseException) -> Iterator[BaseException]:
    """``exc`` and what it was explicitly raised from: LangChain wraps some errors."""
    current: BaseException | None = exc
    for _ in range(5):
        if current is None:
            return
        yield current
        current = current.__cause__


def _body(exc: BaseException) -> dict:
    """The error object LangChain raises as it is (``ValueError({...})``) when a
    provider answers 200 with an error in the body."""
    first = exc.args[0] if exc.args else None
    return first if isinstance(first, dict) else {}


def _names(exc: BaseException) -> set[str]:
    """What the provider calls the error (``code``, ``type``), in lower case."""
    found = [getattr(exc, "code", None), getattr(exc, "type", None)]
    answers = (getattr(exc, "body", None), _body(exc), getattr(exc, "response", None))
    for answer in answers:
        if isinstance(answer, dict):
            for error in (answer, answer.get("error"), answer.get("Error")):
                if isinstance(error, dict):
                    found += [error.get(key) for key in ("code", "type", "Code")]
    return {name.lower() for name in found if isinstance(name, str)}


def _statuses(exc: BaseException) -> Iterator[Any]:
    yield getattr(exc, "status_code", None)  # OpenAI, Anthropic
    yield getattr(exc, "code", None)  # Google; OpenAI, for an error inside a stream
    response = getattr(exc, "response", None)
    if isinstance(response, dict):  # Bedrock (botocore)
        metadata = response.get("ResponseMetadata")
        if isinstance(metadata, dict):
            yield metadata.get("HTTPStatusCode")
    else:  # httpx, requests
        yield getattr(response, "status_code", None)
    yield _body(exc).get("code")


def provider_status(exc: BaseException) -> int | None:
    """The HTTP error status the provider answered, or None."""
    for error in causes(exc):
        for status in _statuses(error):
            if isinstance(status, int) and 400 <= status <= 599:
                return int(status)
    return None


def model_error_code(exc: BaseException) -> str:
    """The code of a provider failure; ``MODEL_ERROR`` when nothing says more."""
    own = getattr(exc, "code", None)
    if (
        isinstance(own, str) and own in MODEL_ERROR_SENTENCES
    ):  # the registry's answer over NATS
        return own
    for error in causes(exc):
        for name in _names(error):
            if name in _NAMED:
                return _NAMED[name]
        if provider_status(error) == 400 and _NO_CREDITS_TEXT in str(error).lower():
            return MODEL_CREDITS_EXHAUSTED
    return _CODES.get(provider_status(exc) or 0, MODEL_ERROR)


def provider_is_down(exc: BaseException) -> bool:
    """Whether the provider names a failure of its own, whatever the status."""
    return any(_names(error) & _DOWN for error in causes(exc))


def model_error_sentence(exc: BaseException) -> str | None:
    """What the chat says of ``exc``, or None when only its text could tell."""
    code = model_error_code(exc)
    if code == MODEL_ERROR and getattr(exc, "code", None) != MODEL_ERROR:
        return None
    return MODEL_ERROR_SENTENCES[code]


def is_provider_failure(exc: BaseException) -> bool:
    """Whether ``exc`` is known to come from a provider: its text and traceback must
    not be logged."""
    return provider_status(exc) is not None or model_error_sentence(exc) is not None


def describe_model_error(exc: BaseException) -> str:
    """``exc`` for a log line: its type, code and HTTP status, never its text."""
    own = getattr(exc, "code", None)
    # An ABI wire code (DEADLINE_EXCEEDED, ...) says more than MODEL_ERROR.
    wire = isinstance(own, str) and re.fullmatch(r"[A-Z_]{1,64}", own)
    code = own if wire else model_error_code(exc)
    return f"{type(exc).__name__}, code {code}, HTTP status {provider_status(exc)}"
