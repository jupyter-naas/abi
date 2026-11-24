from types import SimpleNamespace
from urllib.parse import urlparse

from naas_abi_core.engine.nats_seal import engine_seal_key, seal, unseal


def _connection(url: str, **options):
    return SimpleNamespace(
        connected_url=urlparse(url),
        options={"password": None, "token": None, **options},
    )


def test_the_key_is_the_logins_and_only_its_own():
    engine = engine_seal_key(_connection("nats://engine:s3cret@127.0.0.1:4222"))
    again = engine_seal_key(_connection("nats://engine:s3cret@10.0.0.2:4222"))
    other = engine_seal_key(_connection("nats://engine:other@127.0.0.1:4222"))
    module = engine_seal_key(_connection("nats://sa:abi_sk_x_y@127.0.0.1:4222"))

    assert engine == again  # every engine of the account derives it
    assert len({engine, other, module}) == 3
    assert engine != b"s3cret" and len(engine) == 32


def test_a_password_given_apart_from_the_url_counts():
    assert engine_seal_key(
        _connection("nats://127.0.0.1:4222", password="s3cret")
    ) == engine_seal_key(_connection("nats://engine:s3cret@127.0.0.1:4222"))


def test_a_sealed_value_opens_with_its_key_and_purpose_only():
    key = engine_seal_key(_connection("nats://engine:s3cret@h:1"))
    sealed = seal(key, "registry:ABI_DISCOVERY_default", b"state")

    assert unseal(key, "registry:ABI_DISCOVERY_default", sealed) == b"state"
    assert unseal(key, "registry:ABI_DISCOVERY_other", sealed) is None
    assert unseal(b"x" * 32, "registry:ABI_DISCOVERY_default", sealed) is None
    assert unseal(key, "registry:ABI_DISCOVERY_default", sealed[:-1] + b"!") is None
    # What a module can aim at the key: a pub ack, an empty acknowledgement.
    for foreign in (b'{"stream":"naas-abi-x","seq":7}', b"", b"state"):
        assert unseal(key, "registry:ABI_DISCOVERY_default", foreign) is None
