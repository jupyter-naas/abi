import re
from collections.abc import Callable
from typing import Any

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.master.domain.models import ApiReply

# A handler gets the body and the path's `{name}` parts, and gives back (status, body).
Handler = Callable[..., tuple[int, Any]]


class InMemoryApiDispatcher:
    """Routes like `GET /api/work/tasks/{id}`, each answered by a handler; any other path is a 404. Records each call,
    and who it acted as: a handler may read `acting`. The work API's own dispatcher is bound where its routes are."""

    def __init__(self, routes: dict[str, Handler] | None = None) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.acting_as: list[Actor | None] = []
        self.acting: Actor | None = None
        self._routes: list[tuple[str, re.Pattern[str], Handler]] = []
        for route, handler in (routes or {}).items():
            self.route(route, handler)

    def route(self, route: str, handler: Handler) -> None:
        method, path = route.split(" ", 1)
        pattern = re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", path) + "$")
        self._routes.append((method, pattern, handler))

    async def call(
        self, method: str, path: str, body: Any = None, as_actor: Actor | None = None
    ) -> ApiReply:
        self.calls.append((method, path, body))
        self.acting_as.append(as_actor)
        self.acting = as_actor
        route = path.partition("?")[0]
        for verb, pattern, handler in self._routes:
            if verb == method and (match := pattern.match(route)):
                status, reply = handler(body, **match.groupdict())
                return ApiReply(status, reply)
        return ApiReply(404, {"detail": "Not Found"})
