"""`OwnerAccess` on IAM: a schedule's owner works on a project while they may create its tasks (`work:CreateTask`) and
use the `work` feature in its workspace (`nexus:UseFeature` on its switch), as a person who creates one by hand does. A
service account holds no feature, and is asked for the first one only.

A run makes a task that is its owner's, so it asks for the owner's right, not the caller's: it builds a `CallContext`
for the owner's principal id and asks the authorizer (`IAuthorizer.check`). The owner is a user, unless the id is a
service account's (an IAM id `sa_...`, a built-in account's name, or a module's `module/...`).

**Limit.** IAM decides with what it stores: the owner's policies, the groups IAM keeps and the workspace's roles. A
right given only through groups that a live sign-in brings (an identity provider's groups in the call's
`Principal.groups`) is not seen here: such an owner does not work on the project, and their schedules pause.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from naas_abi_core.engine.call_context import CallContext, Principal
from naas_abi_core.services.iam.IAMPorts import IAuthorizer

ACTION = "work:CreateTask"
USE_FEATURE = "nexus:UseFeature"
_SERVICE_ACCOUNT_PREFIXES = ("sa_", "module/")


def owner_principal(principal_id: str, service_accounts: frozenset[str]) -> Principal:
    """The principal a stored owner id names, as a call of theirs would carry it."""
    if principal_id.startswith("sa_"):
        return Principal(id=principal_id, kind="service_account")
    if principal_id in service_accounts or principal_id.startswith(
        _SERVICE_ACCOUNT_PREFIXES
    ):
        return Principal(id=principal_id, kind="service_account", name=principal_id)
    return Principal(id=principal_id, kind="user")


class IAMOwnerAccess:
    """`works_on(principal, project)`: the principal holds `work:CreateTask` on a new task of the project.
    `new_task(project_id, workspace)` gives that name (`.../work:project/P/work:task/-`), as the caller's own checks name
    it in the workspace (`in_workspace`), or None for a project it can't name: no one works on it.
    `feature(project_id, workspace)` gives the switch of the `work` feature there the same way; None: not asked."""

    def __init__(
        self,
        authorizer: IAuthorizer,
        new_task: Callable[[int, str | None], str | None],
        service_accounts: frozenset[str] = frozenset(),
        workspace: str | None = None,
        feature: Callable[[int, str | None], str] | None = None,
    ) -> None:
        self._feature = feature
        self._authorizer = authorizer
        self._new_task = new_task
        self._service_accounts = service_accounts
        self._workspace = workspace

    def in_workspace(self, workspace: str) -> IAMOwnerAccess:
        """The same check for the projects of `workspace`: a project IAM has no container for is named under the
        workspace, as the caller's checks name it."""
        return IAMOwnerAccess(
            self._authorizer,
            self._new_task,
            self._service_accounts,
            workspace,
            self._feature,
        )

    async def works_on(self, principal_id: str, project_id: int) -> bool:
        # IAM is sync, and may read its store.
        return await asyncio.to_thread(self.works_on_now, principal_id, project_id)

    def works_on_now(self, principal_id: str, project_id: int) -> bool:
        """`works_on`, sync: for a caller's thread (a hand over's check)."""
        name = self._new_task(project_id, self._workspace)
        if name is None:
            return False
        owner = owner_principal(principal_id, self._service_accounts)
        context = CallContext(principal=owner)
        if not self._authorizer.check(context, ACTION, name).allowed:
            return False
        if self._feature is None or owner.kind != "user":
            return True
        switch = self._feature(project_id, self._workspace)
        return self._authorizer.check(context, USE_FEATURE, switch).allowed
