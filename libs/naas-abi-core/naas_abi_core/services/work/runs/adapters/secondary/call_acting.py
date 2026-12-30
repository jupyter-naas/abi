"""`Acting` on the engine's call context: a landing acts for the user of the call that started it.

`who` is the call's user (`CallContext.user`): the person a Nexus request or an agent's delegated call acts for. An
account that acts for no one (the engine, the work service's own account) is no person: None.

`acting_for` runs a block as the engine acting for that person (`on_behalf_of`). IAM then decides with the person's
rights alone, as for the calls `api` and `engine` make for a user: a person who lost a right, or who is no longer
active, is refused. Only the work host uses it, in process: to go on with a landing that waited for checks when the
work service stopped, and to start an agent that waited for a free place.

`caller` says what else limits a call, so that such a start has the same limits: a service account that acts for the
person (a coordinator's) is not the engine, so the start is made as that account for them, and IAM decides with the
rights of both, as in the call itself. An account switched off since, as when its person withdrew their consent, may
do nothing. A call with a scope (a personal key that allows some actions only) has no
`caller`: its start is made in the call, or not at all."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import replace

from naas_abi_core.engine.call_context import (
    Principal,
    current_call_context,
    service_account,
    use_call_context,
    user,
    vouched_by_first_party,
)
from naas_abi_core.engine.nats_auth import AGENT_AUDIENCE
from naas_abi_core.services.work.runs.domain.models import Caller

ENGINE = "engine"


# A new delegation of a person (the second id) to a service account (the first), or None when IAM refuses it.
Delegation = Callable[[str, str], str | None]


class CallActing:
    def __init__(self, delegation: Delegation | None = None) -> None:
        """`delegation`: what a call as a service account carries to a service in another process, made for each block.
        None: such a call stays in this process."""
        self._delegation = delegation

    def who(self) -> str | None:
        person = current_call_context().user
        return person.id if person is not None else None

    def caller(self) -> Caller | None:
        """None for a call with a scope (a personal key that allows some actions only, a session key): the scope is the
        key's, which may end or change, so it is not kept for later. None too for a user who acts for another one."""
        context = current_call_context()
        principal = context.principal
        if context.scope is not None:
            return None
        if principal.kind == "user":
            person = context.on_behalf_of
            return Caller() if person is None or person.id == principal.id else None
        if principal.kind != "service_account":
            return None
        if vouched_by_first_party(context):
            return Caller()
        return Caller(principal.id, principal.name)

    def acting_for(
        self, person: str, caller: Caller | None = None
    ) -> AbstractContextManager[object]:
        account = caller.account if caller is not None else None
        token = (
            self._delegation(account, person)
            if account is not None and self._delegation is not None
            else None
        )
        context = replace(
            current_call_context(),
            principal=service_account(ENGINE)
            if caller is None or account is None
            else Principal(id=account, kind="service_account", name=caller.name),
            on_behalf_of=user(person),
            audience=AGENT_AUDIENCE if token is not None else None,
            token_id=None,
            token_issued_at=None,
            scope=None,
            delegated_token=token,
        )
        return use_call_context(context)
