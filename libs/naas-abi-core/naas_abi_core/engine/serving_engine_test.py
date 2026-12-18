from datetime import UTC, datetime, timedelta

import pytest
from naas_abi_core.engine.serving_engine import (
    ServingEngineUnreachable,
    SigningKeysNotShared,
    require_shared_signing_keys,
    wait_for_serving_engine,
)
from naas_abi_core.services.iam.adapters.secondary.IAMSecretsMemory import (
    IAMSecretsMemory,
)
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import (
    IAMStoreMemory,
)
from naas_abi_core.services.iam.IAMService import IAMService


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def test_it_returns_once_the_serving_engine_answers():
    clock = Clock()
    answers = iter([TimeoutError("no responders"), TimeoutError("no responders"), {}])

    def probe() -> object:
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    wait_for_serving_engine(
        probe, timeout=30, interval=1, clock=clock, sleep=clock.sleep
    )
    assert clock.slept == [1, 1]


def test_it_refuses_after_a_bounded_wait_and_says_what_to_do():
    clock = Clock()

    def probe() -> object:
        raise TimeoutError("no responders")

    with pytest.raises(ServingEngineUnreachable) as raised:
        wait_for_serving_engine(
            probe, timeout=3, interval=1, clock=clock, sleep=clock.sleep
        )
    message = str(raised.value)
    assert "3s" in message
    assert "no responders" in message
    assert "ABI_PROCESS_MODE=engine" in message
    assert clock.now == 3


def _iam(secrets: IAMSecretsMemory, store: IAMStoreMemory) -> IAMService:
    iam = IAMService(store, secrets=secrets)
    iam.bootstrap()
    return iam


def test_shared_signing_keys_pass():
    store, secrets = IAMStoreMemory(), IAMSecretsMemory()
    serving = _iam(secrets, store)
    serving.jwks()  # the serving engine publishes its first key
    require_shared_signing_keys(_iam(secrets, store))


def test_no_published_key_is_refused():
    with pytest.raises(SigningKeysNotShared, match="no signing key"):
        require_shared_signing_keys(_iam(IAMSecretsMemory(), IAMStoreMemory()))


def test_keys_this_process_cannot_read_are_refused():
    store = IAMStoreMemory()
    _iam(IAMSecretsMemory(), store).jwks()
    with pytest.raises(SigningKeysNotShared, match="secret adapters"):
        require_shared_signing_keys(_iam(IAMSecretsMemory(), store))


def test_a_retired_key_does_not_count():
    store, secrets = IAMStoreMemory(), IAMSecretsMemory()
    serving = _iam(secrets, store)
    serving.jwks()
    later = datetime.now(UTC) + timedelta(days=400)
    with pytest.raises(SigningKeysNotShared):
        for record in store.list_signing_keys():
            store.retire_signing_key(record.kid, datetime.now(UTC) - timedelta(days=1))
        require_shared_signing_keys(_iam(secrets, store), now=later)
