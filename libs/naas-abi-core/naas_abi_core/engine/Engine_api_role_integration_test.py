"""The HTTP API apart from the engine (#1796), on a real broker: an engine of role
``api`` next to the serving engine.

It reaches every kernel service over NATS, keeps IAM and identity in process on
the shared store, signs with the serving engine's keys, serves nothing on NATS
and hosts no jobs; without a serving engine it refuses to start after a bounded
wait. See ``docs/adr/20261204_engine_process_apart.md``.
"""

import asyncio

import nats
import pytest
from naas_abi_core.engine.nats_test_server import native_nats_server, nats_server_binary

pytestmark = pytest.mark.integration


@pytest.fixture
def broker(tmp_path):
    if nats_server_binary() is None:
        pytest.skip("nats-server is not installed")
    with native_nats_server(tmp_path, jetstream=True) as url:
        yield url


@pytest.fixture
def engine_dir(tmp_path, monkeypatch):
    """Both engines' working directory: IAM's SQLite store and the .env with its
    signing keys are the files they share, as Postgres and one .env would be."""
    from naas_abi_core.engine.Engine import Engine

    work = tmp_path / "engine"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.delenv("ABI_ENGINE_ROLE", raising=False)
    monkeypatch.setattr(Engine, "on_initialized", lambda self: None)
    for name in (".env", "other.env"):
        (work / name).write_text("")
    return work


def new_engine(url: str, secrets: str = ".env", source_control: str = "", **engine):
    from naas_abi_core.engine.Engine import Engine

    forge = (
        "  source_control:\n"
        f"    source_control_adapter: {{adapter: {source_control}, config: {{}}}}\n"
        if source_control
        else ""
    )
    settings = ", ".join(f"{key}: {value}" for key, value in engine.items())
    return Engine(
        "api: {}\n"
        "global_config: {ai_mode: cloud, skip_ontology_loading: true}\n"
        "modules: []\n"
        "services:\n"
        "  secret:\n"
        "    secret_adapters:\n"
        f"      - {{adapter: dotenv, config: {{path: '{secrets}'}}}}\n"
        "  kv: {kv_adapter: {adapter: python, config: {}}}\n"
        f"{forge}"
        f"nats: {{nats_url: '{url}', engine: {{{settings}}}}}\n"
    )


def lease_bucket_exists(url: str) -> bool:
    from nats.js.errors import BucketNotFoundError

    async def check() -> bool:
        nc = await nats.connect(url)
        try:
            await nc.jetstream().key_value("ABI_ENGINE")
            return True
        except BucketNotFoundError:
            return False
        finally:
            await nc.close()

    return asyncio.run(check())


def test_without_a_serving_engine_it_refuses_after_a_bounded_wait(broker, engine_dir):
    from naas_abi_core.engine.serving_engine import ServingEngineUnreachable

    engine = new_engine(broker, role="api", serving_wait_seconds=1)
    with pytest.raises(ServingEngineUnreachable, match="ABI_PROCESS_MODE=engine"):
        engine.load()
    assert not lease_bucket_exists(broker)


def test_it_reaches_the_serving_engine_over_nats_and_keeps_iam_in_process(
    broker, engine_dir
):
    from naas_abi_core.engine.call_context import as_service_account
    from naas_abi_core.engine.nats_rpc import NatsRPCClient
    from naas_abi_core.services.iam.IAMService import IAMService

    serving = new_engine(broker)
    serving.load()
    try:
        api = new_engine(broker, role="api", serving_wait_seconds=10)
        api.load()
        try:
            assert serving.serving
            assert not api.serving
            # No job host: its loader is made only to host or to start a run.
            assert api._Engine__job_loader is None  # type: ignore[attr-defined]

            # IAM and identity: in process, their own instances on the shared store.
            assert isinstance(api.services.iam, IAMService)
            assert api.services.iam is not serving.services.iam
            assert api.services.identity_available()
            # Every other kernel service: the serving engine's, over NATS.
            for service in (api.services.kv, api.services.object_storage):
                assert isinstance(service.adapter, NatsRPCClient)
            with as_service_account("engine"):
                api.services.kv.set("s2", b"over nats")
                assert serving.services.kv.get("s2") == b"over nats"

            # It signs `api`'s tokens with the serving engine's keys.
            token = api.service_credentials("api").token()
            claims = serving.services.iam.verifier().verify(token)
            assert claims.name == "api"

            # A group made through it is in the store the serving engine reads.
            with as_service_account("engine"):
                group = api.services.iam.create_group("made-by-the-api-process")
                assert serving.services.iam.get_group(group.id).name == group.name
        finally:
            api.shutdown()
    finally:
        serving.shutdown()


def test_the_serving_engine_signs_its_work_account_s_reads_of_the_forge(
    broker, engine_dir
):
    """The work service reads pull requests as ``work``: over NATS too, that
    account's token goes out, not the engine's."""
    from naas_abi_core.engine.call_context import as_service_account

    engine = new_engine(broker, source_control="in_memory")
    engine.load()
    try:
        wiring = engine._Engine__nats_dependencies  # type: ignore[attr-defined]
        [client] = [
            c
            for c in wiring.clients
            if type(c).__name__ == "SourceControlSecondaryAdapterNATSClient"
        ]
        verify = engine.services.iam.verifier().verify
        assert verify(client._credentials.token()).name == "engine"
        with as_service_account("work"):
            assert verify(client._credentials.token()).name == "work"
    finally:
        engine.shutdown()


def test_it_refuses_signing_keys_it_cannot_read(broker, engine_dir):
    from naas_abi_core.engine.serving_engine import SigningKeysNotShared

    serving = new_engine(broker)
    serving.load()
    try:
        api = new_engine(
            broker, secrets="other.env", role="api", serving_wait_seconds=10
        )
        with pytest.raises(SigningKeysNotShared, match="secret adapters"):
            api.load()
    finally:
        serving.shutdown()
