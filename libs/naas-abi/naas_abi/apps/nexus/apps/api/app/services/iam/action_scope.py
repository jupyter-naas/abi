"""Each HTTP request is the boundary of IAM's action log (#1865).

The actions IAM allows while a request is served (Nexus's ``authz.require``,
and the kernel services' checks when they run in this process) are noted in the
request's ``action_scope``; this middleware closes it once the response has
started: they are recorded when the request succeeded (a status under 400),
dropped otherwise. Refusals are recorded where they are made, whatever the
response. Core's ``services/iam/action_log.py`` holds the rest; with no action
log configured, a request passes through untouched.
"""

from __future__ import annotations

from naas_abi_core.services.iam import action_log
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class ActionScopeMiddleware:
    """Pure ASGI: one ``action_scope`` per HTTP request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or action_log.current() is None:
            await self.app(scope, receive, send)
            return
        with action_log.action_scope() as actions:

            async def send_wrapper(message: Message) -> None:
                if (
                    message["type"] == "http.response.start"
                    and int(message.get("status", 500)) >= 400
                ):
                    actions.fail()
                await send(message)

            await self.app(scope, receive, send_wrapper)
