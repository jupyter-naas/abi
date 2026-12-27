"""The status each provider's client exposes, and what is said of it."""

from types import SimpleNamespace

import pytest

from naas_abi_core.services.model_registry.model_errors import (
    describe_model_error,
    model_error_code,
    model_error_message,
    model_error_sentence,
    provider_status,
)


def _error(kind=Exception, *args, **attributes):
    exc = kind(*(args or ("sk-private",)))
    for name, value in attributes.items():
        setattr(exc, name, value)
    return exc


def _wrapped(cause):
    try:
        raise RuntimeError("sk-private") from cause
    except RuntimeError as exc:
        return exc


@pytest.mark.parametrize(
    ("exc", "status"),
    [
        (_error(status_code=402), 402),  # OpenAI, Anthropic
        (_error(code=429), 429),  # Google, or an error inside an OpenAI stream
        (_error(response={"ResponseMetadata": {"HTTPStatusCode": 403}}), 403),
        (_error(response=SimpleNamespace(status_code=401)), 401),  # httpx
        (_error(ValueError, {"message": "sk-private", "code": 402}), 402),
        (_wrapped(_error(status_code=429)), 429),
        (_error(status_code=200), None),
        (_error(code="invalid_api_key"), None),
        (_error(response={}), None),
        (_error(), None),
    ],
)
def test_the_status_is_read_by_attribute(exc, status):
    assert provider_status(exc) == status


def test_an_openai_account_without_credits_is_not_rate_limited():
    exc = _error(status_code=429, code="insufficient_quota")
    assert model_error_code(exc) == "MODEL_CREDITS_EXHAUSTED"


def test_the_message_names_the_status_of_an_unknown_failure_only():
    assert model_error_message("MODEL_ERROR", 503).endswith("(HTTP 503)")
    assert "HTTP" not in model_error_message("MODEL_ERROR")
    assert "HTTP" not in model_error_message("MODEL_CREDITS_EXHAUSTED", 402)


def test_the_log_line_and_the_sentence_leave_the_text_out():
    exc = _error(status_code=402)
    assert describe_model_error(exc) == (
        "Exception, code MODEL_CREDITS_EXHAUSTED, HTTP status 402"
    )
    assert "sk-private" not in (model_error_sentence(exc) or "")


def test_the_log_line_keeps_the_code_of_another_registry_answer():
    exc = _error(code="DEADLINE_EXCEEDED")
    assert "code DEADLINE_EXCEEDED," in describe_model_error(exc)
    assert model_error_sentence(exc) is None


def test_an_unknown_failure_in_process_is_left_to_its_text():
    assert model_error_sentence(_error(status_code=400)) is None
    assert model_error_sentence(_error()) is None
