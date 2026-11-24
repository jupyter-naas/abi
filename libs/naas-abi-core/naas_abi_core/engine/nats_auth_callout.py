"""The broker's auth callout, answered by the serving engine.

``nats.conf`` declares two static users, ``engine`` and ``auth``, exempt from
the callout, and ``auth_callout { issuer: <account public key> }``. Every other
connection logs in as user ``sa`` with a service key as its password; the
broker asks ``$SYS.REQ.USER.AUTH`` and this responder, logged in as ``auth``:

1. checks the key and its principal (``IAMService.authenticate_key``: revoked,
   expired or suspended is refused at once);
2. derives the subjects the account's policy allows (``broker_permissions``);
3. answers with a user JWT signed by the account seed, valid until the key
   expires, without response permissions (a module answers on ``_INBOX.>``);
4. records the admission (``Admissions``): the engine's connection warden ends
   the connections a revoked key, a suspended account or a changed policy
   affects, and they log in again here (``nats_connection_warden.py``, ADR
   20261119_kick_connections_on_iam_change).

The streams and consumers a module uses are created by the engine on demand
(``nats_broker_control.py``). Each request is answered on its own task: one
slow login holds up no other. At most ``max_concurrent`` are decided at once
and ``max_pending`` wait; a request beyond is dropped (the server refuses the
login at its own timeout, and the client retries).

Only the server's own requests are answered: on ``$SYS.REQ.USER.AUTH``, with
the server's reply inbox (``$SYS._INBOX.``), signed by the server this
responder is connected to. A module can make JetStream deliver a message of
its choosing to any subject (a fetch with that reply subject): it arrives
under its own subject, with a ``$JS.ACK.`` reply, and is dropped, as is a
request any other nkey signed. This assumes one nats-server, as every
template runs: in a cluster, the other servers' requests would be dropped,
so a cluster needs an allowlist of its servers' public keys first.

A pass carries finite limits (``SUBSCRIPTIONS`` by kind, the broker's own
``max_payload``). nats-server enforces no ``data`` limit on a user, so none
is claimed.

Resource-level decisions stay in the domain services.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from typing import Any

import nats
from naas_abi_core import logger
from naas_abi_core.engine.nats_connection_warden import (
    Admissions,
    Admitted,
    Connection,
)
from naas_abi_core.engine.nats_naming import connection_name
from naas_abi_core.engine.nats_nkeys import (
    PREFIX_SERVER,
    KeyPair,
    NKeyError,
    decode_jwt,
    encode_jwt,
)
from naas_abi_core.services.iam.broker import BrokerPermissions
from naas_abi_core.services.iam.IAMPorts import IAMError, KeyRefusedError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.modules import parse_account
from naas_abi_sdk.messages import secure_inboxes

AUTH_SUBJECT = "$SYS.REQ.USER.AUTH"
# Where nats-server asks for its answer: its own inbox in the system account.
SERVER_REPLY_PREFIX = "$SYS._INBOX."
# Subscriptions a connection may hold: a module hosts agents, apps, models and
# jobs, each on a few subscriptions; another service account calls only.
SUBSCRIPTIONS = {"module": 1024, "service_account": 256}
# The broker's max_payload when the responder has not read it yet.
DEFAULT_MAX_PAYLOAD = 8 * 1024 * 1024
MAX_CONCURRENT = 16
MAX_PENDING = 256
# The user name a service key logs in with; the key is the password.
KEY_USER = "sa"
# NATS's global account: the one a broker without accounts puts every user in.
ACCOUNT = "$G"


class AuthCallout:
    def __init__(
        self,
        iam: IAMService,
        issuer_seed: str,
        nats_url: str,
        *,
        admissions: Admissions | None = None,
        max_concurrent: int = MAX_CONCURRENT,
        max_pending: int = MAX_PENDING,
    ) -> None:
        self.iam = iam
        self.issuer = KeyPair.from_seed(issuer_seed)
        self.nats_url = nats_url
        self.admissions = admissions
        self.max_pending = max_pending
        self._nc: Any = None
        self._tasks: set[asyncio.Task] = set()
        self._deciding = asyncio.Semaphore(max_concurrent)
        self._dropped = 0
        self._refused_at, self._refusals = float("-inf"), 0

    @property
    def issuer_public_key(self) -> str:
        return self.issuer.public_key

    async def start(self) -> None:
        self._nc = secure_inboxes(
            await nats.connect(
                self.nats_url, name=connection_name("abi-engine:auth-callout")
            )
        )
        await self._nc.subscribe(AUTH_SUBJECT, cb=self._handle)
        await self._nc.flush()
        logger.info(
            f"NATS auth callout answered by this engine ({self.issuer_public_key})"
        )

    async def stop(self) -> None:
        nc, self._nc = self._nc, None
        if nc is not None:
            await nc.drain()
        for task in list(self._tasks):
            task.cancel()

    async def _handle(self, msg: Any) -> None:
        if msg.subject != AUTH_SUBJECT or not str(msg.reply or "").startswith(
            SERVER_REPLY_PREFIX
        ):
            # Not the server asking: a JetStream delivery a module aimed here
            # (its own subject, a ``$JS.ACK.`` reply), or a pub ack (no reply).
            self._refused(
                "a message the server did not send "
                f"(subject {msg.subject[:64]!r}, reply {str(msg.reply or '')[:24]!r})"
            )
            return
        if len(self._tasks) >= self.max_pending:
            self._dropped += 1
            if self._dropped == 1 or self._dropped % 100 == 0:
                logger.warning(
                    f"Auth callout: {self._dropped} login(s) dropped, "
                    f"{self.max_pending} already waiting"
                )
            return
        task = asyncio.create_task(self._serve(msg))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _refused(self, what: str) -> None:
        """Log a dropped message, at most once a minute: a module can send many."""
        now = time.monotonic()
        self._refusals += 1
        if now - self._refused_at >= 60:
            logger.warning(
                f"Auth callout: dropped {what} ({self._refusals} since the last notice)"
            )
            self._refused_at, self._refusals = now, 0

    def _server_id(self) -> str | None:
        """The id of the server this responder is connected to (its INFO)."""
        info = getattr(self._nc, "_server_info", None) or {}
        found = info.get("server_id")
        return found if isinstance(found, str) and found else None

    async def _serve(self, msg: Any) -> None:
        try:
            request = decode_jwt(msg.data.decode(), issuer_prefix=PREFIX_SERVER)
        except (NKeyError, UnicodeDecodeError) as exc:
            logger.warning(f"Auth callout: unreadable request refused ({exc})")
            return
        server = str(((request.get("nats") or {}).get("server_id") or {}).get("id", ""))
        # Signed by the server it names, and that is the server we are connected
        # to: any nkey can sign a request naming itself.
        if request.get("iss") != server or server != self._server_id():
            self._refused("a request another key than the server's signed")
            return
        async with self._deciding:
            answer, _ = await asyncio.to_thread(self._answer, request)
        # Bounded by construction: one signed JWT naming the subjects of one policy.
        await msg.respond(answer.encode())

    def answer(self, request: dict[str, Any]) -> str:
        """The signed authorization response to a server's request."""
        return self._answer(request)[0]

    def _answer(self, request: dict[str, Any]) -> tuple[str, BrokerPermissions | None]:
        claims = request.get("nats", {})
        user_nkey = str(claims.get("user_nkey", ""))
        server = str((claims.get("server_id") or {}).get("id", ""))
        options = claims.get("connect_opts") or {}
        client = claims.get("client_info") or {}
        permissions: BrokerPermissions | None = None
        try:
            user_jwt, permissions, admitted = self._admit(user_nkey, options)
            body: dict[str, Any] = {"jwt": user_jwt}
            if self.admissions is not None and client.get("id") is not None:
                self.admissions.admit(Connection(server, int(client["id"])), admitted)
        except KeyRefusedError:
            logger.info(
                f"Auth callout: refused a connection as {options.get('user')!r} "
                f"from {client.get('host', '?')}"
            )
            body = {"error": "invalid service key"}
        except IAMError as exc:
            logger.warning(f"Auth callout: refused a connection: {exc}")
            body = {"error": "not authorized"}
        except Exception as exc:  # noqa: BLE001 - a store error must still be answered
            # Unanswered, the server holds the connection until its own timeout.
            # The type only, never the traceback or the message: the frames
            # hold the service key the connection logged in with.
            logger.error(
                "Auth callout: could not decide a connection; refused "
                f"({type(exc).__name__})"
            )
            body = {"error": "not authorized"}
        response = encode_jwt(
            {
                "sub": user_nkey,
                "aud": server,
                "nats": {**body, "type": "authorization_response", "version": 2},
            },
            self.issuer,
        )
        return response, permissions

    def _admit(
        self, user_nkey: str, options: dict[str, Any]
    ) -> tuple[str, BrokerPermissions, Admitted]:
        if options.get("user") != KEY_USER or not options.get("pass"):
            raise KeyRefusedError()
        principal, key = self.iam.authenticate_key(str(options["pass"]))
        permissions = self.iam.broker_permissions(principal, key)
        # Until the key expires: the warden ends the connection on a change.
        expires = key.expires_at.timestamp() if key.expires_at is not None else None
        if expires is not None and expires <= time.time():
            raise KeyRefusedError()
        until = (
            f"until {datetime.fromtimestamp(expires, UTC):%Y-%m-%d %H:%M:%S}"
            if expires is not None
            else "until a change ends it"
        )
        logger.debug(
            f"Auth callout: {principal.name} ({principal.id}) connected with key "
            f"{key.key_id} {until}"
        )
        claims: dict[str, Any] = {
            "sub": user_nkey,
            "aud": ACCOUNT,
            "name": principal.name or principal.id,
        }
        kind = "module" if parse_account(principal.name or "") else "service_account"
        max_payload = getattr(self._nc, "max_payload", None) or DEFAULT_MAX_PAYLOAD
        if expires is not None:
            claims["exp"] = int(expires)
        user = encode_jwt(
            {
                **claims,
                "nats": {
                    "pub": {"allow": list(permissions.publish)},
                    "sub": {"allow": list(permissions.subscribe)},
                    # No "resp": response permissions would let a module answer
                    # any reply subject of a message it receives, and it picks
                    # the reply subject of what it sends itself.
                    "subs": SUBSCRIPTIONS[kind],
                    # Not enforced on a user by nats-server: claimed as none.
                    "data": -1,
                    "payload": int(max_payload),
                    "type": "user",
                    "version": 2,
                },
            },
            self.issuer,
        )
        return user, permissions, Admitted(principal.id, key.key_id, permissions)
