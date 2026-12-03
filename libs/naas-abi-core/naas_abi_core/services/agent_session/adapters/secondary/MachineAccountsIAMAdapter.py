"""The machines' service accounts and keys, in the engine's IAM service.

Each call runs as the engine's own service account (``engine``, which holds
IAM's administration): the person who enrols a machine gets no wider grant,
and the code they made is the only thing that ties the account to them
(``owner_id``). IAM attaches ``builtin.machine`` to the account (its own keys,
for rotation) and the broker derives its node's subtree from its name.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.agent_session.MachinePorts import (
    MachineAccount,
    MachineAccounts,
    MachineKey,
)
from naas_abi_core.services.iam import machines
from naas_abi_core.services.iam.IAMPorts import (
    IAMConflictError,
    IAMNotFoundError,
    IIAMService,
)

ENGINE = "engine"
KEY_DESCRIPTION = "Enrolled machine"


class MachineAccountsIAMAdapter(MachineAccounts):
    def __init__(self, iam: IIAMService | None = None) -> None:
        self._iam = iam

    def wire_services(self, services: Any) -> None:
        if services.iam_available():
            self._iam = services.iam

    def _service(self) -> IIAMService:
        if self._iam is None:
            raise RuntimeError("Enrolled machines need the engine's IAM service")
        return self._iam

    def create_account(self, name: str, owner_id: str) -> MachineAccount:
        iam = self._service()
        account_name = machines.account_name(name)
        with as_service_account(ENGINE):
            try:
                iam.find_service_account(account_name)
            except IAMNotFoundError:
                pass
            else:
                raise ValueError(f"{account_name} exists")
            try:
                record = iam.create_service_account(account_name, owner_id=owner_id)
            except IAMConflictError as exc:
                raise ValueError(f"{account_name} exists") from exc
        return MachineAccount(id=record.id, name=record.name or account_name)

    def create_key(self, account_id: str) -> MachineKey:
        with as_service_account(ENGINE):
            created = self._service().create_key(
                account_id, description=KEY_DESCRIPTION
            )
        return MachineKey(key_id=created.record.key_id, value=created.value)

    def remove_account(self, account_id: str) -> None:
        """Suspend the account first, so that it makes no new key, then revoke
        every key it has: a key made while the keys were revoked would stay."""
        iam = self._service()
        with as_service_account(ENGINE):
            try:
                record = iam.get_principal(account_id)
            except IAMNotFoundError:
                return
            if record.status == "active":
                iam.suspend_principal(account_id)
            now = datetime.now(UTC)
            for key in iam.list_keys(account_id):
                if key.revoked_at is None and key.usable(now):
                    iam.revoke_key(account_id, key.key_id)
