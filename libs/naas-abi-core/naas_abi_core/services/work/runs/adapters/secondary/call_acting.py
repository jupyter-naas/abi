"""`Acting` on the engine's call context: a landing acts for the user of the call that started it.

`who` is the call's user (`CallContext.user`): the person a Nexus request or an agent's delegated call acts for. An
account that acts for no one (the engine, the work service's own account) is no person: None.

`acting_for` runs a block as the engine acting for that person (`on_behalf_of`). IAM then decides with the person's
rights alone, as for the calls `api` and `engine` make for a user: a person who lost a right, or who is no longer
active, is refused. Only the work host uses it, in process, to go on with a landing that waited for checks when the
work service stopped."""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import replace

from naas_abi_core.engine.call_context import (
    current_call_context,
    service_account,
    use_call_context,
    user,
)

ENGINE = "engine"


class CallActing:
    def who(self) -> str | None:
        person = current_call_context().user
        return person.id if person is not None else None

    def acting_for(self, person: str) -> AbstractContextManager[object]:
        context = replace(
            current_call_context(),
            principal=service_account(ENGINE),
            on_behalf_of=user(person),
            audience=None,
            token_id=None,
            token_issued_at=None,
            scope=None,
            delegated_token=None,
        )
        return use_call_context(context)
