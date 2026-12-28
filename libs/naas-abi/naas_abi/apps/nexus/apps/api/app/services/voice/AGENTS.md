# Voice service (dictation and read aloud)

Behind `/api/transcribe` and `/api/speech` (`api/endpoints/transcribe.py`, `speech.py`), which only
authorize, validate and translate errors. ADR: `docs/adr/20261227_voice_models_in_the_registry.md`.

- `service.py`: `VoiceService.transcribe`, `speak`; `reading` decides the model and the voice of a text.
  Everything runs as the service account `api`: no person's role reaches a model, the route's guard
  (`Transcribe`, `Speak`) is what authorizes them.
- `text.py`: the text made speakable, its language.
- `port.py`: `VoiceModels`, a source of models. The first source that has a model wins:
  1. `registry_models.py`: `services.model_registry.default_transcription_model` / `default_speech_model`.
  2. `secret_models.py` (deprecated): chosen from the API keys, as before those settings, with a warning.
- `voice_secrets.py`: the `OPENROUTER_NARRATION_*`, `OPENROUTER_TTS_*` and `OPENAI_TTS_VOICE` secrets.
- No provider URL, voice table or model table here: they are the provider modules'
  (`naas_abi_marketplace/ai/openrouter/audio.py`, `ai/chatgpt/audio.py`). A new provider registers its models
  there and nothing changes here.
- The registry client blocks: look a model up in a worker thread (`asyncio.to_thread`).
- Tests: `service_test.py`, `text_test.py`, the routes' tests; `testing.py` has models that call no provider.
