# services/websocket

The Socket.IO server of Nexus: presence, typing, collaborative signals, the platform admin event relay, and the events the server sends one person (their chat file ingestion status).

## Files

| File | What it holds |
|---|---|
| `runtime.py` | The `sio` server, its handlers (`connect`, `join_workspace`, `typing_*`, `message_created`, `cursor_position`, `join_admin_events`), the per-user room and the periodic check of connected sockets |
| `service.py` | `WebSocketService`: `broadcast_to_workspace` (a workspace room), `emit_to_user` (one person's sockets), presence reads |
| `admin_events.py` | The relay of the engine's events to the `admin_events` room (`platform_event`) |
| `adapters/primary/websocket__primary_adapter__FastAPI.py` | `POST /api/websocket/broadcast`, the presence routes |

## Rooms

| Room | Who is in it | What goes there |
|---|---|---|
| `user:<user_id>` | every socket of that user, entered at connect | what is theirs alone: `chat.ingestion.status` |
| `workspace:<id>` | sockets that joined it (`GetPresence`, decided by IAM at the join) | presence, typing, `new_message`, `cursor_update`, `workspace.<name>` broadcasts |
| `admin_events` | platform administrators (`ManageSystem`) who joined it | `platform_event` |

## Decision: events of one person go to their own room (#904, C8)

A chat file's ingestion status names a private conversation and job, and its error. It went to the workspace room, so every member and viewer received it, and a member could replay the job id.

Consequences:

- `chat_ingestion_worker` emits with `WebSocketService.emit_to_user(record.user_id, ...)`; nothing of one person is emitted to a workspace room.
- The web app needs no change: the server puts each socket in its user's room when it connects, and `chat-interface.tsx` keeps reading `chat.ingestion.status` on the socket.
- An unexpected failure is reported as `UNEXPECTED_INGESTION_ERROR`, stored and emitted; the exception stays in the server log. A `ChatFileIngestionError` (the file's own problem) keeps its message.

## Decision: the HTTP broadcast sends `workspace.<name>` events only (#904, C8)

`POST /api/websocket/broadcast` (members and up, `Broadcast`) sent any event name and payload into the room, so a member could forge a server event (`chat.ingestion.status` shown as a system message in someone's chat).

Consequences:

- The event must match `workspace\.[a-z0-9][a-z0-9_.-]{0,63}` (`BROADCAST_EVENT`), else 403. The server's own events (`chat.ingestion.status`, `user_joined`, `user_left`, `user_typing`, `new_message`, `cursor_update`, `platform_event`) never match.
- The payload's `sender_id` is set to the caller, whatever they sent.
- The web app listens to no `workspace.*` event. A client that does must treat the payload as a member's, not the server's.

## Decision: connected sockets are checked again every 30 seconds (#904, C8)

The user was fixed at the handshake: after a logout, a suspension, a removal from a workspace or the loss of the administrator role, an open socket kept receiving room events.

Consequences:

- `start_socket_revalidation` (started by the API at start) runs `revalidate_sockets` every `REVALIDATE_SECONDS` (30) in each process, over the sockets of that process (`_connected`).
- For each socket, it reads the credential it connected with again: the session cookie's secret (`OidcSignInService.resolve(strict=True)`, which also refuses a suspended user, and a session that views as someone) or the bearer session token (`bearer_credential(strict=True)`). A credential that is no longer a live session of the same user disconnects the socket.
- Each workspace room is checked with `GetPresence` again (left when refused, with its presence and right to send) and `Broadcast` recomputed; the `admin_events` room is left when `ManageSystem` is refused.
- "Cannot tell now" is not "ended": a lookup that fails (the database or IAM away), or a due refresh whose provider does not answer (`SessionUnverifiable`, raised only with `strict`; a request gets `None` as before), skips that socket for this pass, and the next check decides. So the bound is 30 seconds while the database and the provider answer. This matters because a disconnect is final for the page: Socket.IO never reconnects after `io server disconnect`.
- A bearer socket is checked with the token it connected with. The engine's session token expires within minutes and cannot be swapped on an open socket, so a bearer socket is disconnected once its token expires, even if the user's session is live: a bearer client reconnects with a fresh token. The web app uses the cookie, which has no such limit.
- The check reads the session as a request does: a session due for refresh is refreshed at its provider, so an open socket keeps its session as an open page does, and one the provider refuses ends.
- A socket the server disconnects does not reconnect by itself (Socket.IO's `io server disconnect`); a page reload opens a new one, checked at connect.

## Decision: Socket.IO logs no packets (#904, C9)

`logger=True, engineio_logger=True` logged every packet at INFO: presence, typing, messages, the whole admin relay, and the bearer token of a CONNECT `auth`.

Consequences: both are `False`, so their loggers stay at ERROR. To debug the protocol, raise the `socketio` and `engineio` loggers' level on a development machine only. `runtime_test.py` checks the levels, and that a CONNECT packet carrying a token leaves no trace of it in the log.

## Decision: the Origin check is never off (#904)

engineio checks a browser's `Origin` only while `cors_allowed_origins` is not `[]`: an empty list turns the check off. `trusted_cors_origins` is empty on a deployed Nexus whose `api.cors_origins` holds no https origin.

Consequences: `socket_origins` never gives `[]`. It gives the trusted origins; when none is left, the web app's own https `frontend_url`; else `_refuse_every_origin`, a callable that refuses every origin. The server starts with that callable, before `init_websocket` sets the origins. A client that sends no `Origin` (not a browser) is not concerned: it still signs in at connect. `runtime_test.py` opens a polling handshake from another origin in each case.

## Tests

`runtime_test.py` (rooms, joins, the checks of connected sockets, logging, the Origin check), `service_test.py`, `adapters/primary/websocket__primary_adapter__FastAPI_test.py` (who may broadcast), `tests/test_websocket_security.py` (the broadcast allow-list over HTTP), `services/chat/chat_ingestion_worker_test.py` (ingestion events to the uploader alone), `auth/credential_boundaries_test.py` (which credential opens a socket).
