from types import SimpleNamespace
from urllib.parse import urlparse

import pytest
from naas_abi_core.engine.nats_seal import (
    engine_seal_key,
    engine_seal_key_of,
    seal,
    unseal,
)

ENGINE = "nats://engine:s3cret@127.0.0.1:4222"


def test_the_key_is_the_logins_and_only_its_own():
    engine = engine_seal_key(ENGINE)
    again = engine_seal_key("nats://engine:s3cret@10.0.0.2:4222")
    other = engine_seal_key("nats://engine:other@127.0.0.1:4222")
    module = engine_seal_key("nats://sa:abi_sk_x_y@127.0.0.1:4222")

    assert engine == again  # every engine of the account derives it
    assert len({engine, other, module}) == 3
    assert engine != b"s3cret" and len(engine) == 32
    # Several servers: the one that carries the login.
    assert engine_seal_key(f"nats://10.0.0.9:4222,{ENGINE}") == engine
    # Percent-encoded in the URL: the key of the password itself.
    assert engine_seal_key("nats://engine:a%40b@h:1") == engine_seal_key_of(
        _connection("nats://h:1", password="a@b")
    )


def test_a_broker_without_a_login_gives_the_empty_key():
    assert engine_seal_key("nats://127.0.0.1:4222") == engine_seal_key("nats://h:1")


def test_a_url_with_a_login_never_gives_the_empty_key():
    with pytest.raises(ValueError):
        engine_seal_key("nats://@127.0.0.1:4222")
    assert engine_seal_key("nats://tok3n@127.0.0.1:4222") != engine_seal_key(
        "nats://127.0.0.1:4222"
    )


def _connection(*servers: str, connected=None, **options):
    """A nats-py client as it is between two connections: no connected URL,
    the pool holding the configured servers (and discovered ones, bare)."""
    return SimpleNamespace(
        connected_url=connected,
        servers=[urlparse(s) for s in servers],
        options={"user": None, "password": None, "token": None, **options},
    )


def test_a_connection_gives_its_configured_logins_key_even_while_reconnecting():
    reconnecting = _connection(ENGINE, "nats://10.0.0.7:4222")
    assert engine_seal_key_of(reconnecting) == engine_seal_key(ENGINE)
    # Connected to a server it learned (no credentials in that URL).
    learned = _connection(
        ENGINE, "nats://10.0.0.7:4222", connected=urlparse("nats://10.0.0.7:4222")
    )
    assert engine_seal_key_of(learned) == engine_seal_key(ENGINE)
    given_apart = _connection("nats://127.0.0.1:4222", user="engine", password="s3cret")
    assert engine_seal_key_of(given_apart) == engine_seal_key(ENGINE)
    assert engine_seal_key_of(_connection("nats://127.0.0.1:4222")) == (
        engine_seal_key("nats://127.0.0.1:4222")
    )


def test_a_sealed_value_opens_with_its_key_and_purpose_only():
    key = engine_seal_key(ENGINE)
    sealed = seal(key, "registry:ABI_DISCOVERY_default", b"state")

    assert unseal(key, "registry:ABI_DISCOVERY_default", sealed) == b"state"
    assert unseal(key, "registry:ABI_DISCOVERY_other", sealed) is None
    assert unseal(b"x" * 32, "registry:ABI_DISCOVERY_default", sealed) is None
    assert unseal(key, "registry:ABI_DISCOVERY_default", sealed[:-1] + b"!") is None
    # What a module can aim at the key: a pub ack, an empty acknowledgement.
    for foreign in (b'{"stream":"naas-abi-x","seq":7}', b"", b"state"):
        assert unseal(key, "registry:ABI_DISCOVERY_default", foreign) is None
