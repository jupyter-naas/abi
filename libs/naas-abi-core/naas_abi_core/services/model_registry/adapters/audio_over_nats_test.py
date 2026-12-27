"""Audio models used from another process: the registry's host and its client on a
real broker, recordings and readings above a broker's payload included."""

from __future__ import annotations

import asyncio

import nats
import pytest
from naas_abi_core.engine.nats_test_server import native_nats_server
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.models.Audio import (
    MAX_AUDIO_BYTES,
    ModelBusyError,
    ModelProviderError,
    ModelProviderTimeoutError,
    SpeechSynthesizer,
    SpokenAudio,
    Transcriber,
)
from naas_abi_core.models.Model import SpeechModel, TranscriptionModel
from naas_abi_core.services.model_registry.adapters.primary.model_registry_nats import (
    ModelRegistryNATS,
)
from naas_abi_core.services.model_registry.adapters.secondary.model_registry_client import (
    ModelRegistryNATSClient,
    _audio,
)
from naas_abi_core.services.model_registry.ModelRegistryPort import ModelNotFoundError
from naas_abi_core.services.model_registry.ModelRegistryService import (
    ModelRegistryService,
)
from naas_abi_proto.model_registry.v1 import model_registry_pb2 as pb
from naas_abi_sdk.transport import RPCError

SECRET = TEST_TOKENS.verifier


class _Ear(Transcriber):
    async def atranscribe(self, audio, *, filename="", media_type=""):
        if audio == b"refused":
            raise ModelProviderError("the provider answered 401")
        if audio == b"slow":
            raise ModelProviderTimeoutError("the provider did not answer")
        if audio == b"bug":
            raise RuntimeError("the key is sk-secret")
        return f"{len(audio)} {filename} {media_type}"


class _Mouth(SpeechSynthesizer):
    async def aspeak(self, text, *, voice=None, narration=False):
        head = f"{text}|{voice}|{narration}|".encode()
        return SpokenAudio(head + b"\x00" * 3_000_000, "audio/mpeg")


def _registry() -> ModelRegistryService:
    registry = ModelRegistryService(
        default_transcription_model="ear", default_speech_model="mouth"
    )
    registry.register("ear", TranscriptionModel("org/ear", "openrouter", _Ear()))
    registry.register(
        "mouth",
        SpeechModel(
            "org/mouth",
            "openrouter",
            _Mouth(),
            voices={"fr": "siwis"},
            default_voice="heart",
        ),
    )
    return registry


@pytest.fixture(scope="module")
def broker(tmp_path_factory):
    with native_nats_server(tmp_path_factory.mktemp("nats")) as url:
        yield url


def _with_client(broker, use, registry=None):
    """Run ``use(client)`` in a plain thread, as Nexus does, beside a serving host."""

    async def scenario():
        nc = await nats.connect(broker)
        primary = ModelRegistryNATS(registry or _registry(), SECRET)
        client = ModelRegistryNATSClient(
            registry or ModelRegistryService(),
            broker,
            TEST_TOKENS.source("api"),
            identity="api",
        )
        try:
            await primary.start(nc)
            return await asyncio.to_thread(use, client)
        finally:
            await asyncio.to_thread(client.close)
            await primary.stop()
            await nc.close()

    return asyncio.run(scenario())


def test_the_catalog_carries_the_kinds_the_defaults_and_the_voices(broker):
    def use(client):
        kinds = {cid: type(model) for cid, model in client.list_registered_models()}
        assert kinds == {"ear": TranscriptionModel, "mouth": SpeechModel}
        assert client.default_transcription_model_id == "ear"
        assert client.default_speech_model_id == "mouth"
        assert client.default_chat_model_id is None
        mouth = client.get_default_speech_model()
        assert (mouth.model_id, mouth.provider) == ("org/mouth", "openrouter")
        assert (mouth.voices, mouth.default_voice) == ({"fr": "siwis"}, "heart")
        with pytest.raises(ModelNotFoundError):
            client.get_speech_model("ear")

    _with_client(broker, use)


def test_a_long_recording_and_a_long_reading_cross_the_broker(broker):
    def use(client):
        ear = client.get_default_transcription_model().model
        said = asyncio.run(
            ear.atranscribe(
                b"\x01" * 5_000_000, filename="a.webm", media_type="audio/webm"
            )
        )
        assert said == "5000000 a.webm audio/webm"

        mouth = client.get_speech_model("mouth").model
        spoken = asyncio.run(mouth.aspeak("Bonjour", voice="siwis", narration=True))
        assert spoken.media_type == "audio/mpeg"
        assert spoken.content.startswith(b"Bonjour|siwis|True|")
        assert len(spoken.content) > 3_000_000

    _with_client(broker, use)


def test_the_largest_recording_is_taken_and_no_larger(broker):
    def use(client):
        ear = client.get_default_transcription_model().model
        said = asyncio.run(ear.atranscribe(b"\x01" * MAX_AUDIO_BYTES))
        assert said.startswith(str(MAX_AUDIO_BYTES))
        with pytest.raises(ModelProviderError):
            asyncio.run(ear.atranscribe(b"\x01" * (MAX_AUDIO_BYTES + 1)))

    _with_client(broker, use)


def test_a_providers_failure_keeps_its_name_and_any_other_is_hidden(broker):
    def use(client):
        ear = client.get_default_transcription_model().model
        with pytest.raises(ModelProviderError, match="^the provider answered 401$"):
            asyncio.run(ear.atranscribe(b"refused"))
        with pytest.raises(ModelProviderTimeoutError):
            asyncio.run(ear.atranscribe(b"slow"))
        with pytest.raises(ModelProviderError) as exc_info:
            asyncio.run(ear.atranscribe(b"bug"))
        assert "sk-secret" not in str(exc_info.value)

    _with_client(broker, use)


@pytest.mark.parametrize(
    ("operation", "request_"),
    [
        ("transcribe", pb.TranscribeRequest(ref=pb.ModelRef(kind="transcription"))),
        ("transcribe", pb.TranscribeRequest(ref=pb.ModelRef(kind="chat"), audio=b"a")),
        ("speak", pb.SpeakRequest(ref=pb.ModelRef(kind="speech"))),
        ("speak", pb.SpeakRequest(ref=pb.ModelRef(kind="speech"), text="a" * 8193)),
        ("speak", pb.SpeakRequest(ref=pb.ModelRef(kind="embedding"), text="a")),
    ],
)
def test_a_malformed_audio_request_is_refused(operation, request_):
    primary = ModelRegistryNATS(_registry(), SECRET)
    with pytest.raises(ValueError):
        asyncio.run(primary._execute(operation, request_, "caller"))


def test_recordings_and_chats_do_not_take_each_others_places():
    primary = ModelRegistryNATS(_registry(), SECRET)
    ref = pb.ModelRef(canonical_id="ear", kind="transcription")
    heard = pb.TranscribeRequest(ref=ref, audio=b"a")

    primary._active = 32
    assert asyncio.run(primary._execute("transcribe", heard, "caller")).text
    primary._active, primary._audio_active = 0, 32
    with pytest.raises(ModelBusyError):
        asyncio.run(
            primary._execute(
                "transcribe", pb.TranscribeRequest(ref=ref, audio=b"a"), "caller"
            )
        )
    # Past the capacity check: what is refused is the request itself.
    with pytest.raises(ValueError, match="Embedding requires"):
        asyncio.run(primary._execute("embed", pb.EmbedRequest(), "caller"))


@pytest.mark.parametrize(
    ("raised", "expected"),
    [
        (RPCError("RESOURCE_EXHAUSTED", "full"), ModelBusyError),
        (RPCError("DEADLINE_EXCEEDED", "late"), ModelProviderTimeoutError),
        (TimeoutError(), ModelProviderTimeoutError),
        (RPCError("INTERNAL", "sk-secret"), ModelProviderError),
    ],
)
def test_what_fails_on_the_way_is_the_models_failure(raised, expected):
    async def fail():
        raise raised

    with pytest.raises(ModelProviderError) as exc_info:
        asyncio.run(_audio(fail()))
    assert type(exc_info.value) is expected
    assert "sk-secret" not in str(exc_info.value)


def test_an_audio_model_is_never_substituted():
    registry = _registry()
    registry.register_model_substitute(lambda container, cid: "other")
    primary = ModelRegistryNATS(registry, SECRET)
    ref = pb.ModelRef(canonical_id="mouth", kind="speech")
    assert asyncio.run(primary._substituted(ref)).canonical_id == "mouth"


def test_the_order_of_the_providers_and_who_answered_cross_the_broker(broker):
    from langchain_core.language_models.fake_chat_models import FakeListChatModel
    from naas_abi_core.models.Model import ChatModel, ModelType
    from naas_abi_core.services.model_registry.fallback import ANSWERED_BY
    from naas_abi_core.services.model_registry.routing import ModelChoice

    class Down(FakeListChatModel):
        def _call(self, *args, **kwargs):
            raise ConnectionError("down")

        def _stream(self, *args, **kwargs):
            raise ConnectionError("down")

    chain = [ModelChoice("a", "openrouter"), ModelChoice("b")]
    registry = ModelRegistryService(
        default_chat_model=chain, provider_order=["openrouter"]
    )
    registry.register("a", ChatModel("a", "openrouter", Down(responses=["a"])))
    registry.register(
        "b", ChatModel("b", "openai", FakeListChatModel(responses=["hello"]))
    )

    def use(client):
        assert client.routing().choices(ModelType.CHAT) == tuple(chain)
        assert client.routing().provider_order == ("openrouter",)
        model = client.get_default_chat_model().model
        expected = {"asked": "a", "model": "b", "provider": "openai"}
        answer = model.invoke("hi")
        assert (answer.content, answer.response_metadata[ANSWERED_BY]) == (
            "hello",
            expected,
        )
        chunks = list(model.stream("hi"))
        whole = sum(chunks[1:], chunks[0])
        assert whole.content == "hello"
        assert whole.response_metadata[ANSWERED_BY] == expected

    _with_client(broker, use, registry)


def test_a_backup_the_container_excludes_is_refused_where_models_are_served(broker):
    from langchain_core.language_models.fake_chat_models import FakeListChatModel
    from naas_abi_core.engine.call_context import inside
    from naas_abi_core.models.Model import ChatModel

    class Down(FakeListChatModel):
        def _call(self, *args, **kwargs):
            raise ConnectionError("down")

    registry = ModelRegistryService(default_chat_model=["a", "b"])
    registry.register("a", ChatModel("a", "openrouter", Down(responses=["a"])))
    registry.register("b", ChatModel("b", "openai", FakeListChatModel(responses=["b"])))

    def use(client):
        # The host registers it on its client, as Nexus does.
        client.register_model_substitute(
            lambda container, cid: "a" if container else cid
        )
        model = client.get_chat_model("a").model
        assert model.invoke("hi").content == "b"
        with inside("ws-a"), pytest.raises(RPCError):
            model.invoke("hi")

    _with_client(broker, use, registry)
