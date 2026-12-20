# chat_interface_api.py

## What it is
- A Streamlit chat UI that talks to ABI agents through the Nexus OpenAI-compatible gateway (`POST /api/v1/chat/completions`; the agent is the model).
- Calls as the owner of a personal API key (`NEXUS_ACCESS_TOKEN`, `abi_pk_...`, made in Nexus under Account, API keys). Nexus decides which agents the key's owner may use (`module:UseAgent` in a workspace).
- Supports switching the active agent via `@mentions` (e.g., `@claude`) or simple “switch/talk to …” phrases (including a few French variants).
- Conversations live in the Streamlit session only. The gateway keeps the agent's memory in a thread of its own, named by a hidden marker in each reply.

## Public API
This file is primarily a Streamlit app script; the following module-level functions are the callable surface:

- `shown(content: str) -> str`
  - A reply as the page shows it: without the gateway's thread marker.

- `create_new_conversation() -> None`
  - Clears the messages, so the next prompt starts a new gateway thread.

- `check_api_status() -> bool`
  - Checks Nexus availability by requesting `GET {ABI_API_BASE}/health` with a short timeout.

- `call_abi_api(agent_name: str, prompt: str, history: list[dict] | None = None) -> dict`
  - Calls `POST {ABI_API_BASE}/api/v1/chat/completions` with `Authorization: Bearer <NEXUS_ACCESS_TOKEN>`, the mapped agent as `model`, and the earlier messages (with their markers) as `history`.
  - Returns `{"success": True, "content": ...}` on HTTP 200; otherwise `{"success": False, "error": ...}` (401: the key; 403/404: an agent the owner may not use).

- `process_user_input(user_input: str) -> tuple[str, str]`
  - Detects agent switching:
    - `@agent` mentions (`AGENT_MAPPING` keys)
    - phrases like `talk to grok`, `switch to claude`, `use gemini`, plus some French variants
  - Updates `st.session_state.active_agent` and returns `(agent_name, processed_input)`.

- `send_message(user_input: str) -> None`
  - Appends the user message, calls the gateway, appends the assistant response (or error), and triggers `st.rerun()` if an agent switch occurred.

## Configuration/Dependencies

### Environment variables
- `NEXUS_ACCESS_TOKEN` (**required**)
  - A personal API key (`abi_pk_...`). If missing, the app displays an error and stops.
- `NEXUS_WORKSPACE_ID` (optional)
  - The workspace whose agents the key's owner uses.
- `ABI_API_BASE` (optional; default: `http://localhost:9879`)
  - Base URL of Nexus.

### Python dependencies
- `streamlit`
- `requests`
- `python-dotenv` (`load_dotenv()` is called at import time)

### External services / endpoints
- Nexus must expose:
  - `GET /health`
  - `POST /api/v1/chat/completions`

### Agent mapping
- Mentions/phrases map via `AGENT_MAPPING`, e.g.:
  - `claude -> Claude`, `chatgpt -> ChatGPT`, `deepseek -> DeepSeek`, etc.

## Usage

Run as a Streamlit app:

```bash
export NEXUS_ACCESS_TOKEN="abi_pk_..."
export ABI_API_BASE="http://localhost:9879"  # optional
# export NEXUS_WORKSPACE_ID="..."  # optional

streamlit run libs/naas-abi-marketplace/naas_abi_marketplace/__demo__/apps/chat-mode/chat_interface_api.py
```

In the UI:
- Send a normal message to use the current active agent.
- Switch agents by:
  - `@claude Explain ...`
  - `switch to grok`
  - `talk to gemini`

## Caveats
- The script executes Streamlit UI code at import time; it is not structured as an importable library module.
- Send the replies back unchanged: without the hidden marker, each prompt starts a new thread and the agent forgets the conversation, with no error.
- Assistant responses strip `<think>...</think>` blocks via regex before display.
