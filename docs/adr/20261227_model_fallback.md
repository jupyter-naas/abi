# A model answers through other providers, then other models

- **Status:** Accepted
- **Date:** 2026-12-27
- **Relates to:** issues #1101 and #1185; ADR `20261227_voice_models_in_the_registry.md`.

## Context

The configuration named one default model per kind and no provider. When two modules register the same model
(`gpt-6.2-sol` at OpenRouter and at OpenAI), the first one loaded served it, and nothing showed which. When that
provider had no credits left, refused the key or was down, the chat answered with an error although another enabled
provider could have answered.

## Decision

1. **A default is a list of (model, provider).** `services.model_registry.default_<kind>_model` takes one id, as
   before, or an ordered list of `{model, provider}`: the default, then its backups. `provider_order` says who is
   asked first for any other model that several providers serve. Both are checked at start: a couple nobody
   registered, or an unknown provider, stops the engine.
2. **The registry hands out a model that falls back** (`fallback.py`), so every caller has it: agents, a model picked
   in the chat, remote modules. For the model asked: its other providers in `provider_order`, then the couples of the
   list. Without a list of two or a `provider_order`, the provider's own object is returned, as before.
3. **A backup is called after a failure only.** Nothing is probed: a call that succeeds costs what it did. What failed
   is set aside for 60 seconds (the whole provider when it has no credits or refuses the key), then asked again. It is
   put last, not removed: it is still tried when nothing else answers.
4. **The provider's trouble moves on, the request's does not.** Credits, key, rate limit, 404, 408, 5xx, timeout and
   connection errors move on. A 400, 413 or 422 is raised at once. A stream may switch until its first words. When
   nothing answers, the asked model's error is the one shown.
5. **Rights are those of the model asked.** Who may use it may get a backup's answer. A model the container excludes
   (`substitute_chat_model`: a workspace's offer) is never a backup there, nor when the host cannot say. The host
   registers its rule on its NATS client, which hands it to the registry that serves; every Nexus turn (chat, complete,
   OpenAI gateway) names its workspace's container.
6. **Embeddings fall back to the same model only.** Vectors of two models cannot be compared: a list with two embedding
   models is refused at start.
7. **Another model says so.** The message's `response_metadata["abi_answered_by"]` names the model asked, the one that
   answered and its provider. Agents emit `model_fallback` when the model changed, and the chat shows it under the
   answer. Another provider for the same model is only logged.

## Consequences

- With a list configured, a turn may be answered by a model the person did not pick. This replaces, for those
  deployments, the rule that a turn never uses another model.
- The switch waits for the provider's client to give up: OpenRouter's have a 120 s timeout and 3 retries, so a provider
  that accepts calls and never answers is left after minutes. Refusals are immediate.
- A Slides, Sheets or Documents turn has 90 s for the whole call: a provider that hangs uses them up before a backup.
- An HTTP API run apart from the serving engine (`role: api`) cannot hand it the offers: there, a backup is not kept to
  the workspace's offer. List only models every workspace may use.
- A tool that only one provider runs (its native web search) may be refused by a backup, which is then skipped.
- The set-aside state is per process and in memory.
- A model that runs in ABI's own stack can be the last entry of a list: studied in #2355.
