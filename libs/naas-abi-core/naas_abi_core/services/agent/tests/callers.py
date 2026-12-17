"""Call contexts for tests of the engine's agent memory, which binds each thread
to the principal that writes it first."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from naas_abi_core.engine.call_context import (
    CallContext,
    service_account,
    use_call_context,
    user,
)


@contextmanager
def acting_for(user_id: str) -> Iterator[None]:
    """As Nexus calls the engine: ``api`` on behalf of the signed-in user."""
    with use_call_context(
        CallContext(principal=service_account("api"), on_behalf_of=user(user_id))
    ):
        yield
