# OpenAI gateway — AGENTS.md

> Scope: `services/openai_gateway/` of the Nexus API. An OpenAI-compatible
> surface over abi agents, for editor clients (Continue) in a coding workspace.

## Purpose

`/v1/models` and `/v1/chat/completions` (streaming or not), mounted by Nexus.
The OpenAI `model` is the abi agent's name. The turn runs in process through
`provider_runtime.stream_with_abi_inprocess`, which sends the agent only the
latest user message: the rest of the conversation comes from the engine's agent
memory (the checkpointer), keyed by the turn's thread.

## Files

| File | Role |
|---|---|
| `adapters/primary/openai_gateway__primary_adapter__FastAPI.py` | Routes, authorization (chat feature, `module:UseAgent`), OpenAI translation, conversation id and thread |
| `adapters/primary/openai_gateway__primary_adapter__FastAPI_test.py` | Route tests; `_stream_agent_text` is replaced, so no agent runs |

## Authorization

The caller is the Nexus bearer (a session, an API key, a coding workspace's
key). A caller lists and runs only the agents it may use (`module:UseAgent`) in
a workspace whose chat it holds: the one it names (`?workspace_id=`), else any
of its own. A coding workspace's key names its sidecar; no other credential does.

## Usage limits

A turn counts with the chat's against the caller's and the workspace's usage limits
(`services/usage_limits.py`, Nexus `AGENTS.md` "Usage limits"), once the agent is
authorized: past them the route answers 429 and no agent runs. Its size is the latest
user message, the only one the agent is sent. Tests:
`test_past_the_turn_rate_the_gateway_returns_429`,
`test_the_gateway_and_the_chat_share_the_workspace_rate`,
`test_past_the_daily_character_budget_the_gateway_returns_429`.

## Conversation memory

OpenAI requests carry no conversation id. The first reply ends with a hidden
marker, `<!-- abi-chat:<32 hex> -->`; the client resends the reply in its
history and the next turn reads the id back (`_resolve_chat_id`).

### Decision: the chat id selects only the caller's own thread (#909, F1)

Context: the thread was `openai-<chat id>`, and the first marker found in any
assistant message the client sent won. Anyone sending someone else's marker
read that conversation's memory, tool output included, or wrote into it; and
a reply steered into containing a chosen marker moved its user to that thread.

Decision:

- The thread is `_thread_of(user.id, chat_id)`: `openai-` and a SHA-256 of the
  caller's id and the chat id. A marker sent by anyone else names a thread of
  their own, which is empty. No signature is needed: the id grants nothing.
- Only the marker the server appends counts: last in an assistant message
  (`_SERVER_MARKER_RE`), latest message first. A marker inside a reply (a page
  the agent quoted, text a model was steered to write) or in a user message is
  ignored, and so is any id that is not 32 hex characters.
- Under that, the engine's memory binds each thread to its owner
  (`naas_abi_core/services/agent/AGENTS.md`, "Decision: agent memory bound to
  its owner"), so no thread id reaches another principal's memory.

Consequences:

- Gateway chats from before this change (`openai-<chat id>`) are not continued:
  their next turn starts a fresh thread. Their stored memory stays out of reach
  under any id: a Nexus conversation created as `openai-<chat id>` claims that
  thread fresh, since it is not older than owners.
- Tests: `test_the_owner_keeps_its_conversation_across_turns`,
  `test_another_user_sending_the_marker_gets_a_thread_of_its_own`,
  `test_a_marker_the_server_did_not_append_is_ignored`,
  `test_a_reply_ending_with_a_planted_marker_keeps_the_servers`.

## Tests

```bash
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/openai_gateway
```
