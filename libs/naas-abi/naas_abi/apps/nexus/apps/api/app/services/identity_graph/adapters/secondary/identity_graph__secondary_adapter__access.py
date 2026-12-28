from __future__ import annotations

from dataclasses import replace
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import _as_api
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    org_container,
    workspace_container,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.user_features import user_feature_flags
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.port import (
    IdentitySnapshot,
    PersonAccess,
    PersonAccessPort,
)
from naas_abi_core.services.iam.names import PLATFORM
from starlette.concurrency import run_in_threadpool


class PersonAccessSecondaryAdapterIam(PersonAccessPort):
    """What IAM allows each person where they hold a role: their effective actions there
    (``IIAMService.effective_actions``), asked as Nexus, and the features the pages show
    them (``user_feature_flags``), asked as them."""

    async def access(self, snapshot: IdentitySnapshot) -> list[PersonAccess]:
        organization_of = {w.id: w.organization_id for w in snapshot.workspaces}
        workspaces: dict[str, list[str]] = {}
        for m in snapshot.memberships:
            if m.workspace_id in organization_of:
                workspaces.setdefault(m.user_id, []).append(m.workspace_id)
        organizations: dict[str, list[str]] = {}
        for om in snapshot.organization_memberships:
            # With no role there, only linked to it through one of its workspaces.
            if om.role is not None:
                organizations.setdefault(om.user_id, []).append(om.organization_id)

        def ask(iam: Any) -> list[PersonAccess]:
            found = []
            for user in snapshot.users:
                record = iam.resolve_user(user.id)
                if record is None or record.kind != "user":
                    continue

                def allowed(scope: str, principal_id: str = record.id) -> tuple[str, ...]:
                    held = iam.effective_actions(scope, principal_id=principal_id)
                    return tuple(sorted(a.action for c in held for a in c.actions))

                found.append(
                    PersonAccess(
                        user_id=user.id,
                        workspaces={
                            w: allowed(workspace_container(organization_of[w], w))
                            for w in sorted(workspaces.get(user.id, ()))
                        },
                        organizations={
                            o: allowed(org_container(o))
                            for o in sorted(organizations.get(user.id, ()))
                        },
                        platform=allowed(PLATFORM) if user.is_superadmin else (),
                    )
                )
            return found

        people = await run_in_threadpool(lambda: _as_api(ask))
        enabled = snapshot.platform.enabled_features if snapshot.platform is not None else []
        found = []
        for person in people:
            asked = [(organization_of[w], w) for w in person.workspaces]
            flags = (
                (await user_feature_flags(person.user_id, asked, enabled) or {}) if asked else {}
            )
            usable = {
                w: tuple(sorted(k for k, on in flags[w].items() if on)) for w in sorted(flags)
            }
            found.append(replace(person, features=usable))
        return found
