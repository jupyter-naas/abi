"""``/api/iam/admin``: the IAM admin pages' routes.

Every route is a call to the engine's IAM made as the signed-in user, so IAM's own
``iam:*`` actions decide: a 403 is a user who sees the resource and may not do this, a
404 one who cannot see it. Each route names the action it performs with ``declares``
(the route matrix reads them); the check itself is IAM's, inside the call.

Changes are audited first (``service.py``): the audit is the System app's fail-closed
log, so a change that cannot be recorded is not made (503).

Session only (``/api/iam/`` takes no API key): a key cannot administer permissions.
Keys' values appear in the one answer that made them and never again.
"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Any, Literal, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
    require_superadmin,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__schemas import (  # noqa: E501
    User,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.iam_admin.port import IamUnavailableError
from naas_abi.apps.nexus.apps.api.app.services.iam_admin.runtime import get_iam_admin_service
from naas_abi.apps.nexus.apps.api.app.services.iam_admin.service import (
    GROUPS_PAGE_DEFAULT,
    GROUPS_PAGE_MAX,
    IamAdminService,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.resources import AuditUnavailable
from naas_abi.apps.nexus.apps.api.app.services.view_as.active import viewing
from naas_abi.apps.nexus.apps.api.app.services.view_as.confinement import outside_this_view
from naas_abi_core.services.iam.IAMPorts import (
    IAMConflictError,
    IAMNotFoundError,
    PermissionDeniedError,
    RevisionConflictError,
)
from naas_abi_core.services.iam.policy import PolicyValidationError
from pydantic import BaseModel, Field

router = APIRouter()
T = TypeVar("T")

PrincipalKindName = Literal["user", "group", "service_account"]
ManifestStatusName = Literal["pending", "approved", "rejected", "superseded"]


async def _call(call: Awaitable[T]) -> T:
    """IAM's answer, or its refusal as the HTTP response it is."""
    try:
        return await call
    except PolicyValidationError as exc:
        raise HTTPException(
            422, detail={"message": "The policy is not valid", "errors": list(exc.errors)}
        ) from exc
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    except PermissionDeniedError as exc:
        raise HTTPException(403, detail=str(exc)) from exc
    except IAMNotFoundError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except RevisionConflictError as exc:
        raise HTTPException(
            409, detail="The policy changed since you opened it: reload it and try again"
        ) from exc
    except IAMConflictError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except AuditUnavailable as exc:
        raise HTTPException(503, detail=f"No change made: {exc}") from exc
    except IamUnavailableError as exc:
        raise HTTPException(503, detail=str(exc)) from exc


Service = Depends(get_iam_admin_service)
Signed = Depends(get_current_user_required)


class PolicySourceBody(BaseModel):
    """A policy document as an object, or as YAML or JSON text."""

    document: dict[str, Any] | None = None
    text: str | None = Field(default=None, max_length=64 * 1024)

    def source(self) -> dict[str, Any]:
        return {"document": self.document, "text": self.text}


class PolicyCreateBody(PolicySourceBody):
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=1000)
    # The owner: the platform, abi: (the default), or a container's name
    # (abi:nexus:organization/<org>, …/nexus:workspace/<ws>).
    scope: str | None = None
    # The policy it is a sub-policy of: it never grants more than it.
    parent: str | None = Field(default=None, min_length=1, max_length=255)


class PolicyUpdateBody(PolicySourceBody):
    expected_revision: int
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=1000)
    # Absent keeps the parent; null or "" removes it; an id sets it.
    parent: str | None = Field(default=None, max_length=255)

    def parent_change(self) -> str | None:
        """IAM's ``parent``: None keeps it, ``""`` removes it, an id sets it."""
        if "parent" not in self.model_fields_set:
            return None
        return self.parent or ""


class AttachBody(BaseModel):
    policy_id: str = Field(min_length=1)
    principal_id: str = Field(min_length=1)
    scope: str | None = None


class GroupCreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    # The owner: the platform, abi: (the default), or a container's name
    # (abi:nexus:organization/<org>, …/nexus:workspace/<ws>).
    scope: str | None = None
    # What it is for (IAM keeps up to 1000 characters).
    description: str | None = Field(default=None, max_length=1000)


class GroupRenameBody(BaseModel):
    """Its new name, its new description (empty: none), or both."""

    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=1000)


class IdpMappingBody(BaseModel):
    provider: str = Field(min_length=1, max_length=32)
    claim_value: str = Field(min_length=1, max_length=256)


class ServiceAccountBody(BaseModel):
    name: str = Field(min_length=1, max_length=128)


class KeyBody(BaseModel):
    description: str = Field(default="", max_length=200)
    expires_in_days: int | None = None


class ApproveBody(BaseModel):
    document: dict[str, Any] | None = None


class RejectBody(BaseModel):
    reason: str = Field(default="", max_length=500)


class SimulateBody(BaseModel):
    principal_id: str = Field(min_length=1)
    action: str = Field(min_length=1)
    resource: str = Field(min_length=1)


# -- what the caller may do ---------------------------------------------------------------


@router.get("/access")
async def access(
    scope: str | None = Query(None),
    user: User = Signed,
    service: IamAdminService = Service,
) -> dict[str, Any]:
    """The caller's own permissions, decided by IAM: which pages and buttons will answer."""
    return await _call(service.access(user, scope))


# A sub-policy's parent: what is offered is within it.
Parent = Query(None, min_length=1, max_length=255)
# For a new sub-policy: the parent refused as creating it would refuse it.
Derive = Query(False)


@router.get("/grantable")
async def grantable(
    scope: str = Query(..., min_length=1),
    parent: str | None = Parent,
    derive: bool = Derive,
    user: User = Signed,
    service: IamAdminService = Service,
) -> dict[str, Any]:
    """What the caller may grant at ``scope``, within ``parent`` for a sub-policy
    of it (``derive``: a new one): the policy builder offers only this."""
    return await _call(service.grantable(user, scope, parent, derive=derive))


@router.get("/publishers")
async def publishers(
    scope: str = Query(..., min_length=1),
    parent: str | None = Parent,
    derive: bool = Derive,
    user: User = Signed,
    service: IamAdminService = Service,
) -> dict[str, Any]:
    """Each publisher, its resource types, their actions and what the caller may
    grant of each at ``scope`` (within ``parent``; ``derive``: for a new
    sub-policy, refused as creating it would be): only what they may grant."""
    return await _call(service.publishers(user, scope, parent, derive=derive))


@router.get("/resources")
async def resources(
    scope: str = Query(..., min_length=1),
    service_name: str = Query(..., alias="service", min_length=1, max_length=64),
    type_name: str = Query(..., alias="type", min_length=1, max_length=64),
    q: str = Query("", max_length=200),
    cursor: str | None = Query(None, max_length=4096),
    module: str = Query("", max_length=255),
    limit: int | None = Query(None, ge=1, le=200),
    user: User = Signed,
    service: IamAdminService = Service,
) -> dict[str, Any]:
    """The existing resources of a type at ``scope`` that the caller may list, as
    the caller (a page after ``cursor``, searched with ``q``)."""
    return await _call(
        service.resources(
            user,
            scope,
            service_name,
            type_name,
            text=q,
            cursor=cursor,
            module=module,
            limit=limit,
        )
    )


@router.get("/catalogs", dependencies=[declares("iam:ListPolicies")])
async def catalogs(
    scope: str | None = None,
    parent: str | None = Parent,
    derive: bool = Derive,
    user: User = Signed,
    service: IamAdminService = Service,
) -> dict[str, Any]:
    return await _call(service.catalogs(user, scope, parent, derive=derive))


# -- capability groups ----------------------------------------------------------------------


@router.get("/capabilities", dependencies=[declares("iam:ListGroups")])
async def capabilities(
    scope: str | None = None,
    user: User = Signed,
    service: IamAdminService = Service,
) -> dict[str, Any]:
    """The capability groups of ``scope``'s level (an organization's "Workflow
    runners", the platform's "Models · all"): made or not, and whether the caller may
    make each."""
    return await _call(service.capabilities(user, scope))


class CapabilityBody(BaseModel):
    capability: str = Field(min_length=1, max_length=64)
    # An organization's container (a workspace's names its organization); the
    # platform without one.
    scope: str | None = None


@router.post("/capabilities", dependencies=[declares("iam:CreateGroup")])
async def ensure_capability(
    body: CapabilityBody,
    user: User = Signed,
    service: IamAdminService = Service,
) -> dict[str, Any]:
    """Make a capability group on demand (idempotent), for whoever may create groups
    (and the policy it holds) at its level."""
    return await _call(service.ensure_capability(user, body.capability, body.scope))


# -- policies -----------------------------------------------------------------------------


@router.post("/policies/validate", dependencies=[declares("iam:CreatePolicy")])
async def validate_policy(
    body: PolicySourceBody,
    scope: str | None = None,
    user: User = Signed,
    service: IamAdminService = Service,
) -> dict[str, Any]:
    return await _call(service.validate_policy(user, body.source(), scope))


@router.get("/policies", dependencies=[declares("iam:ListPolicies")])
async def list_policies(
    after: str | None = None,
    scope: str | None = None,
    user: User = Signed,
    service: IamAdminService = Service,
) -> dict[str, Any]:
    return await _call(service.list_policies(user, after, scope))


@router.get("/policies/{policy_id}", dependencies=[declares("iam:GetPolicy")])
async def get_policy(
    policy_id: str, user: User = Signed, service: IamAdminService = Service
) -> dict[str, Any]:
    policy = await _call(service.get_policy(user, policy_id))
    if (outside := outside_this_view(policy.get("owner_scope"), above=True)) is not None:
        # In a view the page of a workspace opens a policy by id: its own, its organization's or the
        # platform's (what the page lists), not another workspace's (``view_as/AGENTS.md``).
        raise HTTPException(status_code=403, detail=outside)
    return policy


@router.post("/policies", status_code=201, dependencies=[declares("iam:CreatePolicy")])
async def create_policy(
    body: PolicyCreateBody, user: User = Signed, service: IamAdminService = Service
) -> dict[str, Any]:
    return await _call(
        service.create_policy(
            user, body.name, body.source(), body.description, body.scope, body.parent
        )
    )


@router.put("/policies/{policy_id}", dependencies=[declares("iam:UpdatePolicy")])
async def update_policy(
    policy_id: str,
    body: PolicyUpdateBody,
    user: User = Signed,
    service: IamAdminService = Service,
) -> dict[str, Any]:
    has_source = body.document is not None or body.text is not None
    return await _call(
        service.update_policy(
            user,
            policy_id,
            expected_revision=body.expected_revision,
            source=body.source() if has_source else None,
            name=body.name,
            description=body.description,
            parent=body.parent_change(),
        )
    )


@router.delete(
    "/policies/{policy_id}", status_code=204, dependencies=[declares("iam:DeletePolicy")]
)
async def delete_policy(
    policy_id: str, user: User = Signed, service: IamAdminService = Service
) -> Response:
    await _call(service.delete_policy(user, policy_id))
    return Response(status_code=204)


# -- attachments --------------------------------------------------------------------------


@router.get("/attachments", dependencies=[declares("iam:ListAttachments")])
async def list_attachments(
    principal_id: list[str] | None = Query(default=None),  # noqa: B008 - FastAPI's form
    policy_id: str | None = None,
    scope: str | None = None,
    user: User = Signed,
    service: IamAdminService = Service,
) -> dict[str, Any]:
    """``principal_id`` may be repeated (a person and their groups, at most
    ``MAX_PRINCIPALS_PER_READ``, 422 above): each one's attachments, in the order named,
    as one request for each would answer them."""
    return await _call(
        service.list_attachments(user, principal_id=principal_id, policy_id=policy_id, scope=scope)
    )


@router.get("/attachable-policies", dependencies=[declares("iam:AttachPolicy")])
async def attachable_policies(
    scope: str | None = None,
    principal_id: str | None = None,
    user: User = Signed,
    service: IamAdminService = Service,
) -> dict[str, Any]:
    return await _call(service.attachable(user, scope, principal_id))


@router.post("/attachments", status_code=201, dependencies=[declares("iam:AttachPolicy")])
async def attach(
    body: AttachBody, user: User = Signed, service: IamAdminService = Service
) -> dict[str, Any]:
    return await _call(service.attach(user, body.policy_id, body.principal_id, body.scope))


@router.delete("/attachments", status_code=204, dependencies=[declares("iam:DetachPolicy")])
async def detach(
    policy_id: str,
    principal_id: str,
    scope: str | None = None,
    user: User = Signed,
    service: IamAdminService = Service,
) -> Response:
    await _call(service.detach(user, policy_id, principal_id, scope))
    return Response(status_code=204)


# -- principals ---------------------------------------------------------------------------


@router.get("/principals", dependencies=[declares("iam:ListPrincipals")])
async def list_principals(
    kind: PrincipalKindName | None = None,
    after: str | None = None,
    q: str | None = None,
    user: User = Signed,
    service: IamAdminService = Service,
) -> dict[str, Any]:
    """``q``: a search text, IAM's (id, name, email or display name, any case)."""
    return await _call(service.list_principals(user, kind, after, q))


@router.get("/principals/{principal_id}/groups", dependencies=[declares("iam:GetGroup")])
async def principal_groups(
    principal_id: str, user: User = Signed, service: IamAdminService = Service
) -> dict[str, Any]:
    """The groups of a principal the caller may read, at every level."""
    groups = await _call(service.principal_groups(user, principal_id))
    if viewing():
        # In a view only the groups owned by the viewed workspace are shown, as a group is read by id.
        groups["items"] = [
            g for g in groups["items"] if outside_this_view(g.get("owner_scope")) is None
        ]
    return groups


@router.get("/principals/{principal_id}", dependencies=[declares("iam:GetPrincipal")])
async def get_principal(
    principal_id: str, user: User = Signed, service: IamAdminService = Service
) -> dict[str, Any]:
    return await _call(service.get_principal(user, principal_id))


@router.post("/principals/{principal_id}/suspend", dependencies=[declares("iam:SuspendPrincipal")])
async def suspend_principal(
    principal_id: str, user: User = Signed, service: IamAdminService = Service
) -> dict[str, Any]:
    return await _call(service.suspend(user, principal_id))


@router.post("/principals/{principal_id}/resume", dependencies=[declares("iam:ResumePrincipal")])
async def resume_principal(
    principal_id: str, user: User = Signed, service: IamAdminService = Service
) -> dict[str, Any]:
    return await _call(service.resume(user, principal_id))


# -- groups -------------------------------------------------------------------------------


@router.get("/groups", dependencies=[declares("iam:ListGroups")])
async def list_groups(
    scope: str | None = None,
    after: str | None = None,
    limit: int = Query(default=GROUPS_PAGE_DEFAULT, ge=1, le=GROUPS_PAGE_MAX),
    member_counts: bool = False,
    user: User = Signed,
    service: IamAdminService = Service,
) -> dict[str, Any]:
    """A page of groups (``next_after`` for the next). ``member_counts``: each group's
    ``member_count``, None where its detail would be refused (IAM's ``iam:GetGroup``, and
    in a view a group outside it), so the list needs no detail per group (#1608)."""
    groups = await _call(
        service.list_groups(user, scope, after=after, limit=limit, member_counts=member_counts)
    )
    if member_counts and viewing():
        for group in groups["items"]:
            if outside_this_view(group.get("owner_scope")) is not None:
                group["member_count"] = None
    return groups


@router.get("/groups/{group_id}", dependencies=[declares("iam:GetGroup")])
async def get_group(
    group_id: str, user: User = Signed, service: IamAdminService = Service
) -> dict[str, Any]:
    group = await _call(service.get_group(user, group_id))
    if (outside := outside_this_view(group.get("owner_scope"))) is not None:
        # In a view the page of a workspace reads its groups by id: not the platform's nor another
        # workspace's (``view_as/AGENTS.md``, "Confined to the workspace").
        raise HTTPException(status_code=403, detail=outside)
    return group


@router.post("/groups", status_code=201, dependencies=[declares("iam:CreateGroup")])
async def create_group(
    body: GroupCreateBody, user: User = Signed, service: IamAdminService = Service
) -> dict[str, Any]:
    return await _call(service.create_group(user, body.name, body.scope, body.description))


@router.patch("/groups/{group_id}", dependencies=[declares("iam:UpdateGroup")])
async def rename_group(
    group_id: str, body: GroupRenameBody, user: User = Signed, service: IamAdminService = Service
) -> dict[str, Any]:
    if body.name is None and body.description is None:
        raise HTTPException(422, detail="Give a name or a description")
    name = body.name.strip() if body.name is not None else None
    return await _call(service.rename_group(user, group_id, name, body.description))


@router.delete("/groups/{group_id}", status_code=204, dependencies=[declares("iam:DeleteGroup")])
async def delete_group(
    group_id: str, user: User = Signed, service: IamAdminService = Service
) -> Response:
    await _call(service.delete_group(user, group_id))
    return Response(status_code=204)


@router.put("/groups/{group_id}/members/{member_id}", dependencies=[declares("iam:AddGroupMember")])
async def add_member(
    group_id: str, member_id: str, user: User = Signed, service: IamAdminService = Service
) -> dict[str, Any]:
    return await _call(service.add_member(user, group_id, member_id))


@router.delete(
    "/groups/{group_id}/members/{member_id}", dependencies=[declares("iam:RemoveGroupMember")]
)
async def remove_member(
    group_id: str, member_id: str, user: User = Signed, service: IamAdminService = Service
) -> dict[str, Any]:
    return await _call(service.remove_member(user, group_id, member_id))


@router.put("/groups/{group_id}/idp-mappings", dependencies=[declares("iam:MapIdpGroup")])
async def map_idp_group(
    group_id: str, body: IdpMappingBody, user: User = Signed, service: IamAdminService = Service
) -> dict[str, Any]:
    return await _call(service.map_idp_group(user, group_id, body.provider, body.claim_value))


@router.delete("/groups/{group_id}/idp-mappings", dependencies=[declares("iam:UnmapIdpGroup")])
async def unmap_idp_group(
    group_id: str,
    provider: str,
    claim_value: str,
    user: User = Signed,
    service: IamAdminService = Service,
) -> dict[str, Any]:
    return await _call(service.unmap_idp_group(user, group_id, provider, claim_value))


# -- service accounts and keys -------------------------------------------------------------


@router.get("/service-accounts", dependencies=[declares("iam:ListPrincipals")])
async def list_service_accounts(
    user: User = Signed, service: IamAdminService = Service
) -> dict[str, Any]:
    return await _call(service.list_service_accounts(user))


@router.post(
    "/service-accounts", status_code=201, dependencies=[declares("iam:CreateServiceAccount")]
)
async def create_service_account(
    body: ServiceAccountBody, user: User = Signed, service: IamAdminService = Service
) -> dict[str, Any]:
    return await _call(service.create_service_account(user, body.name))


@router.delete(
    "/service-accounts/{account_id}",
    status_code=204,
    dependencies=[declares("iam:DeletePrincipal")],
)
async def delete_service_account(
    account_id: str, user: User = Signed, service: IamAdminService = Service
) -> Response:
    await _call(service.delete_service_account(user, account_id))
    return Response(status_code=204)


@router.get("/service-accounts/{account_id}/keys", dependencies=[declares("iam:ListKeys")])
async def list_keys(
    account_id: str, user: User = Signed, service: IamAdminService = Service
) -> dict[str, Any]:
    return await _call(service.list_keys(user, account_id))


@router.post(
    "/service-accounts/{account_id}/keys",
    status_code=201,
    dependencies=[declares("iam:CreateKey")],
)
async def create_key(
    account_id: str, body: KeyBody, user: User = Signed, service: IamAdminService = Service
) -> Response:
    created = await _call(
        service.create_key(user, account_id, body.description, body.expires_in_days)
    )
    return _no_store(created, 201)


@router.delete(
    "/service-accounts/{account_id}/keys/{key_id}", dependencies=[declares("iam:RevokeKey")]
)
async def revoke_key(
    account_id: str, key_id: str, user: User = Signed, service: IamAdminService = Service
) -> dict[str, Any]:
    return await _call(service.revoke_key(user, account_id, key_id))


@router.post(
    "/service-accounts/{account_id}/keys/{key_id}/rotate", dependencies=[declares("iam:CreateKey")]
)
async def rotate_key(
    account_id: str, key_id: str, user: User = Signed, service: IamAdminService = Service
) -> Response:
    return _no_store(await _call(service.rotate_key(user, account_id, key_id)), 200)


def _no_store(body: dict[str, Any], status: int) -> Response:
    """The answer that carries a key's value: shown once, never cached."""
    import json

    return Response(
        content=json.dumps(body),
        status_code=status,
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


# -- module permission approvals ------------------------------------------------------------


@router.get("/manifests", dependencies=[declares("iam:ListManifests")])
async def list_manifests(
    status: ManifestStatusName | None = None,
    user: User = Signed,
    service: IamAdminService = Service,
) -> dict[str, Any]:
    return await _call(service.list_manifests(user, status))


@router.post(
    "/manifests/{principal_id}/{sha256}/approve", dependencies=[declares("iam:ApproveManifest")]
)
async def approve_manifest(
    principal_id: str,
    sha256: str,
    body: ApproveBody | None = None,
    user: User = Signed,
    service: IamAdminService = Service,
) -> dict[str, Any]:
    document = body.document if body is not None else None
    return await _call(service.approve_manifest(user, principal_id, sha256, document))


@router.post(
    "/manifests/{principal_id}/{sha256}/reject", dependencies=[declares("iam:RejectManifest")]
)
async def reject_manifest(
    principal_id: str,
    sha256: str,
    body: RejectBody | None = None,
    user: User = Signed,
    service: IamAdminService = Service,
) -> dict[str, Any]:
    reason = body.reason if body is not None else ""
    return await _call(service.reject_manifest(user, principal_id, sha256, reason))


# -- the simulator and the audit --------------------------------------------------------------


@router.post("/simulate", dependencies=[declares("iam:Explain")])
async def simulate(
    body: SimulateBody, user: User = Signed, service: IamAdminService = Service
) -> dict[str, Any]:
    return await _call(service.simulate(user, body.principal_id, body.action, body.resource))


@router.get("/audit", dependencies=[Depends(require_superadmin)])
async def audit(
    operation: str | None = None,
    resource_id: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    type: str | None = Query(None, description="Only the changes of this event type IRI."),
    service: IamAdminService = Service,
) -> dict[str, Any]:
    """The administration changes (IAM's, the System app's, the other changes), read
    from the event log as their ``abi:AdminChange`` types (#1866)."""
    return await _call(
        service.history(operation=operation, resource_id=resource_id, limit=limit, event_type=type)
    )
