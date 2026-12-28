# The models of dictation and read aloud come from the model registry

- **Status:** Accepted
- **Date:** 2026-12-27
- **Relates to:** issue #1101.

## Context

Nexus chose the models behind `/api/transcribe` and `/api/speech` in the routes: provider URLs, model ids,
voice tables, and a choice by whichever API key existed. A deployment could not say which model it wants, a third
provider meant editing the routes, and a wrong setting showed at the first recording. Chat and embedding models
already come from the registry: provider modules register them, the configuration names the defaults, and the
start fails when a default is not registered.

Two mistakes came from that code: with OpenAI's own API, French or long texts asked it for OpenRouter's
narration model; and a long text in a language that model has no voice for was sent the small model's voice.

## Decision

1. **Two more kinds of model in the registry.** `TranscriptionModel` and `SpeechModel`, with
   `services.model_registry.default_transcription_model` and `default_speech_model`, validated at start like the
   others. An unset default is not an error: the feature has no model.
2. **Our own small ports for audio.** `Transcriber` and `SpeechSynthesizer` (`naas_abi_core/models/Audio.py`):
   LangChain, which chat and embedding use, has no base class for either. A failure is a
   `ModelProviderError` that names the provider's status, never its text (which is logged).
3. **Providers own their endpoints.** `ai/openrouter/audio.py` and `ai/chatgpt/audio.py` hold the URL, the
   voices by language and the options; both use core's adapter for the endpoints the two share
   (`openai_compatible_audio.py`). An off-catalog factory returns the whole model, since its voices depend on it.
4. **Over NATS too.** Operations `transcribe` and `speak`, actions `model_registry:Transcribe` and `Speak`.
   Audio has its own transfer sessions, so that recordings do not take the places of chats; a recording is at
   most 25 MiB, the limit of the providers. Nexus is such a caller: it calls as the service account `api`, after
   its route authorized the person.
5. **Nexus keeps what is about reading aloud.** `services/voice`: the text made speakable, its language, and
   whether a narration model reads it. `default_speech_model` is the default voice. When OpenRouter serves it,
   French, Spanish, German and long texts go to OpenRouter's narration models, as before; the
   `OPENROUTER_NARRATION_MODEL`, `OPENROUTER_NARRATION_MODEL_FAST`, `OPENROUTER_TTS_AUTO_LANGUAGE`,
   `OPENROUTER_TTS_VOICE` and `OPENAI_TTS_VOICE` secrets still set this. Served by anyone else, the default reads
   everything.
6. **Without a default, the API keys still choose, deprecated.** A deployment that sets neither key keeps the
   models it had (`adapters/secondary/secret_models.py`), and a warning in the log names the setting to add.
7. **A request may name a registered speech model only.** `/api/speech` passed any model id to the provider.

## Consequences

- Another provider is a module that registers its models; Nexus does not change.
- When two enabled modules register the same canonical id, the first loaded serves it, as for chat.
- The answer to a provider's failure no longer carries the provider's own text (`detail`).
- The fallback by keys is to be removed in a next major, with `secret_models.py`.
- The live voice call (#1407) is not covered.
