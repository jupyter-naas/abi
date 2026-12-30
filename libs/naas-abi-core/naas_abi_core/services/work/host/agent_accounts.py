"""The service accounts of the work agents (a coordinator, a thread's agent, a Master), each acting on behalf of its
person: their life, their person's consent, and the delegation each action runs under.

- **Life.** `switch_on` makes a coordinator's account at the first switch-on of the coordinator by its person, and
  makes it active again at a next one; `open_from` makes the account of a thread's agent or of a Master from the
  consent of the coordinator it serves; `switch_off` suspends it; `delete` deletes it with its coordinator (its project
  deleted, its person no longer in the organisation). `follow` moves a thread's account to the projects of its tasks.
  IAM does each as the work service's account (`work`), the only one that may (`agent_accounts.SEALS`). Each, and each
  consent given or revoked, goes to the work service's history (`work.agent_account_*`, `work.coordinator_consent_*`).
- **Consent.** Given at a coordinator's switch-on, by its person alone, in their own call (`in_person`: never code
  that acts for them, a work agent's account included), and stored on the coordinator's config by the domain
  (`Consent`: `by`, `at`). Revoked at a switch-off.
- **Delegation.** `acting(name, consent)` runs a block as the account on behalf of its person: for each background
  action and each tool call, the engine mints in process an `abi:delegated:agent` token (the account as the actor, the
  person as the user) from the consent, as a job run for a user does (engine `AGENTS.md`, "Who a run runs as"). It is
  never stored, and the context carries it, so a call over NATS sends it as it is (`NatsRPCClient`): IAM checks both
  the account's policy and the person's own rights. No consent, a consent of someone else, an account switched off or
  deleted, a person suspended or deleted: no delegation, and `NotActing` says why.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from typing import Any, Literal, Protocol

from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    current_call_context,
    use_call_context,
)
from naas_abi_core.engine.nats_auth import AGENT_AUDIENCE
from naas_abi_core.services.agent_session.SessionCredentials import in_person
from naas_abi_core.services.iam import agent_accounts
from naas_abi_core.services.iam.IAMPorts import (
    TOKEN_TYPE_SESSION,
    IAMError,
    PermissionDeniedError,
    PrincipalRecord,
    TokenExchange,
)
from naas_abi_core.services.iam.names import resource_name
from naas_abi_core.services.iam.roles import WORK_ACCOUNT

Reason = Literal[
    "no_consent",
    "consent_of_another",
    "no_account",
    "switched_off",
    "account_deleted",
    "person_suspended",
    "person_deleted",
    "refused",
    "iam_not_here",
]

WHY: dict[str, str] = {
    "no_consent": "its person has not switched it on: there is no consent",
    "consent_of_another": "its consent was not given by its person",
    "no_account": "it has no account: its person has not switched it on",
    "switched_off": "its person switched it off: the consent is revoked",
    "account_deleted": "its account is deleted",
    "person_suspended": "its person is suspended",
    "person_deleted": "its person is deleted",
    "refused": "IAM refused its delegation",
    "iam_not_here": "IAM is not in this engine, and its account's delegation is made only there",
}


class NotActing(PermissionDeniedError):
    """No delegation for a work agent's account: `reason` says why (`WHY`), and so does the message."""

    def __init__(self, name: str, reason: Reason) -> None:
        self.reason = reason
        self.account = name
        super().__init__(
            "work:Act",
            agent_accounts.account_resource(name)
            if agent_accounts.is_agent_account(name)
            else name,
            message=f"{name} does not act: {WHY[reason]}",
        )


class ConsentLike(Protocol):
    """A coordinator's consent as its config stores it: who gave it."""

    @property
    def by(self) -> str: ...


class HistoryLike(Protocol):
    def record(self, action: str, attributes: dict[str, Any]) -> None: ...


class AgentAccounts:
    """The accounts of the work agents, on IAM, in process. `history` records each change (None: nothing kept)."""

    def __init__(self, iam: Any, history: HistoryLike | None = None) -> None:
        self._iam = iam
        self._history = history

    # -- life -----------------------------------------------------------------------------------------------------

    def switch_on(self, name: str, reach: Sequence[str]) -> PrincipalRecord:
        """Its person switches their coordinator on, and so consents that its account acts for them in `reach` (the
        containers it acts in): the account is made, or made active again. A coordinator's account only (a thread's
        or a Master's: `open_from`). Only the account's person, in their own call (`in_person`: their own session,
        or Nexus for them as they are signed in), switches it on: anyone else, and any code that acts for them (a
        work agent's account, a module, the work service, the engine), gets `PermissionDeniedError`."""
        account = _parsed(name)
        if account.form != "coordinator":
            raise ValueError(
                f"{name!r} is not a coordinator's account: a thread's or a Master's opens from a consent (open_from)"
            )
        if not in_person(current_call_context(), account.person):
            raise PermissionDeniedError(
                "work:ConfigureCoordinator",
                account.resource,
                message="Only its person switches a coordinator on, in their own call: the consent is theirs",
            )
        record = self._open(account, reach)
        self._record("coordinator_consent_given", _attributes(account, record, reach))
        return record

    def open_from(
        self, name: str, reach: Sequence[str], consent: ConsentLike | None
    ) -> PrincipalRecord:
        """The account of a thread's agent or of a Master is made (or made active again) from the consent of the
        coordinator it serves (`consent`, as stored): no consent of its own is given or recorded here, and the person
        is not asked again. The caller is the work service, for that coordinator (its host, or the coordinator's own
        delegation). `NotActing` when that consent is missing or not its person's."""
        account = _parsed(name)
        if account.form == "coordinator":
            raise ValueError(
                f"{name!r} is a coordinator's account: only its person switches it on (switch_on)"
            )
        if consent is None:
            raise NotActing(name, "no_consent")
        if consent.by != account.person:
            raise NotActing(name, "consent_of_another")
        return self._open(account, reach)

    def _open(
        self, account: agent_accounts.AgentAccount, reach: Sequence[str]
    ) -> PrincipalRecord:
        before = self._find(account.name)
        with as_service_account(WORK_ACCOUNT):
            record = self._iam.create_agent_account(account.name, reach=list(reach))
        attributes = _attributes(account, record, reach)
        if before is None:
            self._record("agent_account_created", attributes)
        elif before.status != "active":
            self._record("agent_account_resumed", attributes)
        return record

    def switch_off(self, name: str) -> PrincipalRecord | None:
        """The consent is revoked: the account is suspended, at once (a delegation already made is denied at its next
        check). None when there is no account. Done again, nothing more.

        No check here: the caller already checked `work:ConfigureCoordinator` on that coordinator as its person (a
        switch-off), or the cause is the system's (a person who left, a scope removed). The history records the
        caller as who revoked it."""
        account = _parsed(name)
        record = self._find(name)
        if record is None or record.status != "active":
            return record
        with as_service_account(WORK_ACCOUNT):
            record = self._iam.suspend_agent_account(record.id)
        attributes = _attributes(account, record)
        self._record("coordinator_consent_revoked", attributes)
        self._record("agent_account_suspended", attributes)
        return record

    def follow(self, name: str, reach: Sequence[str]) -> PrincipalRecord:
        """The account now acts in `reach` (a thread that follows a task of another project). No check here: the
        caller is the work service, which moved the thread's task."""
        account = _parsed(name)
        record = self._find(name)
        if record is None:
            raise NotActing(name, "no_account")
        with as_service_account(WORK_ACCOUNT):
            record = self._iam.set_agent_account_reach(record.id, list(reach))
        self._record("agent_account_reach", _attributes(account, record, reach))
        return record

    def delete(self, name: str, why: str) -> PrincipalRecord | None:
        """Delete the account with its coordinator, its thread or its Master (`why`: `deleted`, `project_deleted`,
        `left_organisation`...). None when there is none; done again, nothing more. No check here, as for
        `switch_off`: the caller checked the person's right, or the cause is the system's. A coordinator's consent is
        recorded as revoked only if it was still given (an active account): a switch-off revoked it already."""
        account = _parsed(name)
        record = self._find(name)
        if record is None or record.status == "deleted":
            return record
        was_active = record.status == "active"
        with as_service_account(WORK_ACCOUNT):
            record = self._iam.delete_agent_account(record.id)
        if account.form == "coordinator" and was_active:
            self._record("coordinator_consent_revoked", _attributes(account, record))
        self._record(
            "agent_account_deleted", {**_attributes(account, record), "why": why}
        )
        return record

    # -- the delegation -------------------------------------------------------------------------------------------

    @contextmanager
    def acting(self, name: str, consent: ConsentLike | None) -> Iterator[CallContext]:
        """Run the block as the account `name` on behalf of its person, from `consent` (the coordinator's stored
        consent; for a thread or a Master, the consent of the coordinator it serves). The delegation is minted here
        and lives in the context alone. `NotActing`, with why, when there is none to make."""
        account = _parsed(name)
        if consent is None:
            raise NotActing(name, "no_consent")
        if consent.by != account.person:
            raise NotActing(name, "consent_of_another")
        record = self._find(name)
        if record is None:
            raise NotActing(name, "no_account")
        if record.status == "suspended":
            raise NotActing(name, "switched_off")
        if record.status != "active":
            raise NotActing(name, "account_deleted")
        person = self._iam.resolve_user(account.person)
        if person is not None and person.status != "active":
            raise NotActing(
                name,
                "person_suspended"
                if person.status == "suspended"
                else "person_deleted",
            )
        token = self.delegation(record.id, account.person)
        if token is None:
            raise NotActing(name, "refused")
        context = replace(
            current_call_context(),
            principal=Principal(id=record.id, kind="service_account", name=name),
            on_behalf_of=Principal(id=account.person, kind="user"),
            audience=AGENT_AUDIENCE,
            token_id=None,
            token_issued_at=None,
            scope=None,
            delegated_token=token,
        )
        with use_call_context(context):
            yield context

    def delegation(self, account_id: str, person: str) -> str | None:
        """A new delegation of `person` to the account, as the engine: what its calls to a service in another process
        carry. None when IAM refuses it: the account or the person is not active, or it is not that person's."""
        try:
            with as_service_account("engine"):
                issued = self._iam.exchange_token(
                    TokenExchange(
                        subject_token=person,
                        subject_token_type=TOKEN_TYPE_SESSION,
                        audience=AGENT_AUDIENCE,
                        resource=resource_name("iam", "principal", account_id),
                    )
                )
        except (IAMError, ValueError):
            return None
        return str(issued.token)

    # -- helpers ----------------------------------------------------------------------------------------------------

    def _find(self, name: str) -> PrincipalRecord | None:
        """The account's record, read in process from the store (as the engine reads an account it delegates to)."""
        found: PrincipalRecord | None = self._iam.store.find_service_account(name)
        return found

    def _record(self, action: str, attributes: dict[str, Any]) -> None:
        if self._history is not None:
            self._history.record(action, attributes)


def _parsed(name: str) -> agent_accounts.AgentAccount:
    account = agent_accounts.parse_account(name)
    if account is None:
        raise ValueError(f"{name!r} is not the name of a work agent's account")
    return account


def _attributes(
    account: agent_accounts.AgentAccount,
    record: PrincipalRecord,
    reach: Sequence[str] | None = None,
) -> dict[str, Any]:
    attributes: dict[str, Any] = {
        "account_id": record.id,
        "account": account.name,
        "form": account.form,
        "person": account.person,
        "organisation": account.organisation,
    }
    if account.key is not None:
        attributes["key"] = account.key
    if reach is not None:
        attributes["reach"] = list(dict.fromkeys(reach))
    return attributes


__all__ = ["WHY", "AgentAccounts", "ConsentLike", "NotActing"]
