# Model Registry Service — AGENTS.md

> Scope: `libs/naas-abi-core/naas_abi_core/services/model_registry/`. Canonical reference for agents. Also see `README.md`.

## Purpose

Process-wide catalog of **chat**, **embedding**, **transcription** (speech to text) and **speech** (text to speech) models. Modules register concrete models under a **canonical ID** (e.g. `claude-sonnet-4.5`) at load time; callers ask for `get_chat_model("claude-sonnet-4.5")` without knowing the provider. Off-catalog lookups fall back to registered **provider factories**.

## Files

```
model_registry/
├── ModelRegistryPort.py      # IModelRegistry, exceptions, factory type aliases
├── ModelRegistryService.py   # in-memory implementation
├── ModelRegistryFactory.py   # InMemory(...)
├── routing.py                # ModelChoice, ModelRouting: which provider is asked, who backs up
├── fallback.py               # a model answered by its backups, set-aside of what failed
├── ModelRegistryService_test.py
├── model_errors.py           # why a provider refused a call: codes, chat sentences
├── adapters/secondary/openai_compatible_audio.py  # the audio endpoints OpenAI and OpenRouter share
└── README.md                 # architectural docs
```

## Port (`ModelRegistryPort.py`)

```python
class IModelRegistry: ...

# Exceptions
ModelNotFoundError
ProviderNotConfiguredError
DefaultModelNotResolvedError

# Type aliases
ChatProviderFactory      = Callable[[str], BaseChatModel]
EmbeddingProviderFactory = Callable[[str], Embeddings]
TranscriptionProviderFactory = Callable[[str], TranscriptionModel]  # the whole model
SpeechProviderFactory        = Callable[[str], SpeechModel]         # its voices with it
```

## Service API (`ModelRegistryService.py`)

```python
register(canonical_id, model)
register_chat_provider(provider, factory: ChatProviderFactory)
register_embedding_provider(provider, factory: EmbeddingProviderFactory)
register_transcription_provider(provider, factory: TranscriptionProviderFactory)
register_speech_provider(provider, factory: SpeechProviderFactory)

get(canonical_id, provider=None) -> Model
get_chat_model(canonical_id, provider=None) -> ChatModel              # raises if wrong type
get_embedding_model(canonical_id, provider=None) -> EmbeddingModel    # raises if wrong type
get_transcription_model(canonical_id, provider=None) -> TranscriptionModel
get_speech_model(canonical_id, provider=None) -> SpeechModel

default_chat_model_id -> str | None       # configured default canonical id (property, never raises)
default_embedding_model_id -> str | None   # configured default canonical id (property, never raises)
default_transcription_model_id, default_speech_model_id  # the same

get_default_chat_model() -> ChatModel
get_default_embedding_model() -> EmbeddingModel
get_default_transcription_model() -> TranscriptionModel
get_default_speech_model() -> SpeechModel
validate_defaults()         # called at engine startup
routing() -> ModelRouting   # the defaults with their backups, the provider order

list_models() -> list[Model]
list_canonical_ids() -> list[str]
```

## Adapters

None for chat and embeddings: the registry uses LangChain's `BaseChatModel` / `Embeddings` directly. Off-catalog providers are registered as callables. LangChain has no base class for audio, so `naas_abi_core/models/Audio.py` holds two ports, `Transcriber` and `SpeechSynthesizer`; `OpenAICompatibleTranscriber` and `OpenAICompatibleSpeech` implement them for the providers that share OpenAI's endpoints. Any failure of a provider is a `ModelProviderError` whose message is safe to show. ADR `docs/adr/20261227_voice_models_in_the_registry.md`.

## Fallback (`routing.py`, `fallback.py`)

With a default list of two or more, or a `provider_order`, every model the registry hands out is a copy whose `.model`
goes through a `Route`: the model asked, its other providers, then the list. Candidates are read at each call, since
modules register after agents are built. Do not read a provider's client class off `.model`: it may be a
`FallbackChatModel`. `another_may_answer(exc)` is the only place that says which failures move on. Embeddings only
have the same model at another provider. ADR `docs/adr/20261227_model_fallback.md`.

## Factory (`ModelRegistryFactory.py`)

```python
ModelRegistryFactory.InMemory(
    default_chat_model: DefaultLike = None,   # an id, a ModelChoice, or a list of them
    default_embedding_model: DefaultLike = None,
    default_transcription_model: DefaultLike = None,
    default_speech_model: DefaultLike = None,
    provider_order: Iterable[str] = (),
) -> ModelRegistryService
```

## Tests

```bash
uv run pytest libs/naas-abi-core/naas_abi_core/services/model_registry/ModelRegistryService_test.py
```

Covers registration, provider pinning, fallback, off-catalog routing, defaults, introspection.

## Adding a new model / provider

- **Catalog** model (preferred for stable IDs): call `register(canonical_id, model)` at module load.
- **Off-catalog** model (provider knows how to build it on demand): call `register_chat_provider(provider, factory)` (or `register_embedding_provider`, `register_transcription_provider`, `register_speech_provider`). The factory receives the canonical/model ID string and returns the live instance (for audio, the whole model).
- Always call `validate_defaults()` at startup if you set defaults via `InMemory(default_chat_model=..., ...)`.
- **An embedding model's query instruction.** A model that expects an instruction before each search query declares it on its `EmbeddingModel`: `query_template` (names `{text}`, may name `{task}`; anything else raises `ValueError`) and `query_task` (None: `DEFAULT_QUERY_TASK`). A caller that embeds a query formats it with `model.query_text(text)`; documents are embedded as they are. Both fields cross NATS in the descriptor's metadata (`query_template`, `query_task`). ADR `docs/adr/20261202_vector_collection_embedding_model.md`, decision 6.

## Authorization (`iam_catalog.py`)

Wired with IAM (the engine's owner always is; the NATS client never is), every
operation is checked in the domain service, on `model/<canonical id>`
(opaque id, platform-level). An invisible model is `ModelNotFoundError`
(`MODEL_NOT_FOUND`). The guard is described in
[`services/iam/AGENTS.md`](../iam/AGENTS.md) ("Enforcing in a domain service").
Levels: `ListModels` list; `Resolve`, `Chat`, `ChatStream`, `Embed`, `Transcribe`,
`Speak` read. Subjects are the operations under `abi.svc.model_registry.v1.`
(`list_models`, `resolve`, `chat`, `embed`, `transcribe`, `speak`; `ChatStream` is one action for `stream_open`, `<owner>.stream_next`
and `<owner>.stream_close`; a large call also uses the `transfer.*` subjects,
audio the `audio.*` ones).

- `get`, `get_chat_model`, `get_embedding_model` (and the defaults): `Resolve`.
- `list_models`, `list_canonical_ids`, `list_registered_models`: filtered by
  `ListModels`.
- Every invocation of a chat model the registry hands out needs `Chat`, in the
  context of the call that invokes it: a LangChain callback attached once per
  model (`_ChatGate`). Agents built once, at boot, as the engine are still
  checked for each user that chats.
- The NATS endpoint resolves a reference with `resolve_ref(..., action=)`, which
  checks only that operation's action (`Resolve` or a `UseAction`) and returns the run configuration marking the invocation as authorized, so
  the callback does not ask for `Chat` again. Remote callers never pass run
  configuration, so they cannot set that mark.
- In process, an embedding or audio model is used directly once resolved: its use
  is checked as `Resolve`; `Embed`, `Transcribe` and `Speak` are checked over NATS.
- Registering models is boot work and is not checked.
- **An agent's own model** (`agent_models.py`). No role reaches a model (core
  `roles.py`: no `model_registry` row in the platform policies); a person's
  models are a model set's. The in-process caller that runs a module agent's turn
  (Nexus's `provider_runtime.agents_own_models`) wraps it in
  `agent_models(action, {canonical id: [agent scope names]})`: inside it,
  `Resolve`, `Chat` and `ChatStream` on a model the agent owns are authorized as
  `action` (`module:UseAgent`) on one of its scopes for the caller, instead of
  the model's own action. Any other model, and `Embed`, stay the caller's. A
  context variable, set in process only; `gated_model_ids(model)` reads which
  models an agent was built with from the registry's gates.
- **A host's substitute** (`register_model_substitute`, `substitute_chat_model`).
  The host (Nexus) may say which chat model a container uses instead of the one
  asked: `(container, canonical id) -> canonical id`, or `PermissionDeniedError`
  to refuse it there. The NATS primary asks it with the request's container
  before it resolves a chat model (`resolve`, `chat`, `chat_stream`) and drops the
  pinned provider and variant when it switches; never for an embedding. In-process
  turns are the host's to retarget (it holds their models). Core does not know why
  (Nexus: a workspace's offer, ADR `20261126_models_in_the_offer`).

## Remote registry and inference

`adapters/primary/model_registry_nats.py` wraps the owning IModelRegistry and
executes LangChain inference. `adapters/secondary/model_registry_client.py`
implements registry lookup over NATS, restores core model wrappers, and forwards
only bootstrap registration/validation to its local owner. `list_registered_models`
returns `(canonical_id, model)` entries for complete catalog publication.
EngineNATSLoader exposes the primary; EngineNATSDependencies injects the client.
The primary runs each call, and each stream, under the caller's `CallContext`
(`engine/nats_identity.py`, `engine/call_context.py`).
Never expose that client as a primary or route registration through inference RPCs.
Each provider call runs in a `model <operation> <canonical id>` span (identity,
input counts and reported token usage only: never messages, texts or options).

**Provider failures.** An exception of a provider can hold credentials or prompt
contents, so its text is never in the response, the logs or the spans.
`_provider_call` wraps every provider call (one-shot, stream, transfer): it logs
one line (error type, HTTP status, canonical id, provider), puts the type and the
status on the model span when the call has one (`abi.model.error_type`,
`http.response.status_code`; `stream_open` has none) and raises `ModelCallError`. A
call cancelled while the provider answers, by a deadline or by its caller, leaves a
warning with the same identity. `model_errors.py` reads the status by attribute, without
importing provider packages:

- `MODEL_CREDITS_EXHAUSTED`: 402, or OpenAI's `insufficient_quota`.
- `MODEL_ACCESS_REFUSED`: 401 or 403, the key is missing, refused or not allowed.
- `MODEL_RATE_LIMITED`: 429.
- `MODEL_ERROR`: anything else, with the HTTP status in the message when known.

`_error_of` is the one mapping of exceptions to codes; the agents turn a code, or
the status of an in-process failure, into the chat's sentence
(`model_error_sentence`). The SDK's agents hold an identical copy of
`model_errors.py` (`naas_abi_sdk/agents/_model_errors.py`).

A chat's options reach the provider only when listed (`GENERATION_OPTIONS`:
`temperature`, `top_p`, `max_tokens` up to `MAX_TOKENS_LIMIT`, `seed`,
`response_format`; `TOOL_OPTIONS` for `bind_tools`: `tool_choice`,
`parallel_tool_calls`, `strict`), each value checked. Anything else (the
provider's model, endpoint, headers, extra bodies, `n`, `stop` outside the
request's own field) is refused with `INVALID_ARGUMENT`: IAM authorizes the
registered model, and the call goes to that model only.

Audio (`transcribe`, `speak`) crosses in its own `TransferHost` (`audio.*`, 32
sessions, a recording up to `MAX_AUDIO_BYTES`): recordings never take a chat's
session. A provider's failure crosses as `PROVIDER_ERROR` or `PROVIDER_TIMEOUT`
with its safe message, too many calls at once as `RESOURCE_EXHAUSTED`; the client
raises the port's exceptions (`ModelProviderError` and its subclasses) only. A speech model's
`voices` and `default_voice` are in the descriptor's metadata.

Contracts: `naas-abi-proto/naas_abi_proto/model_registry/v1/model_registry.proto`.
SDK optional model codec/proxies stay core-free; core's NATS extra installs them.
Tests: `uv run pytest examples/standalone_module/model_integration_test.py -q`
from repository root, with native `nats-server`. Run `make demo-sdk` for the
separate-process, wheel-installed model example.

Independent requests use a queue group; stream/transfer IDs encode an owner.
Never randomly distribute reads of an existing stream across replicas.
