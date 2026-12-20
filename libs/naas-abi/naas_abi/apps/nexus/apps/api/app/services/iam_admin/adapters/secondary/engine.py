"""The engine's IAM, as the signed-in user.

Nexus runs inside the engine and calls its IAM service in process. A call made for
the admin pages carries the user as its actor, from the verified session the
request middleware recorded (their groups from the IdP included): IAM then
decides by that user's own policies, which is the point of the pages. Nothing in
the request names who the caller is.

The profile of a principal and the name of a policy are read as ``api``, for ids
the caller already holds (the ones in a list they may read).
"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
from typing import Any, cast

from naas_abi.apps.nexus.apps.api.app.services.iam import runtime
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.capabilities import (
    CapabilityGroup,
    ensure_capability,
    find_capability,
)
from naas_abi.apps.nexus.apps.api.app.services.iam_admin.port import (
    IamGateway,
    IamUnavailableError,
)
from naas_abi_core.engine.call_context import CallContext, as_service_account, use_call_context
from naas_abi_core.services.iam.catalog import CatalogRegistry
from naas_abi_core.services.iam.IAMPorts import (
    IAMNotFoundError,
    IIAMService,
    PermissionDeniedError,
    Policy,
    PrincipalRecord,
)
from naas_abi_core.services.iam.names import (
    PLATFORM,
    as_container,
    container_of_scope,
    top_container,
    within,
)
from naas_abi_sdk.telemetry import internal_span


class _BoundIam:
    """Trace each IAM call, using the bound context or the ambient caller."""

    def __init__(self, iam: Any, context: CallContext | None) -> None:
        self._iam = iam
        self._context = context

    def __getattr__(self, name: str) -> Any:
        target = getattr(self._iam, name)
        if not callable(target):
            return target

        def call(*args: Any, **kwargs: Any) -> Any:
            with (
                use_call_context(self._context) if self._context is not None else nullcontext(),
                internal_span(f"iam/{name}"),
            ):
                return target(*args, **kwargs)

        return call


class EngineIamGateway(IamGateway):
    def _iam(self, context: CallContext | None = None) -> _BoundIam:
        try:
            return _BoundIam(runtime.iam(), context)
        except runtime.IAMUnavailableError as exc:
            raise IamUnavailableError(str(exc)) from exc

    def bind(self, user: Any) -> IIAMService:
        context = AUTHZ.context(user)
        caller = context.on_behalf_of
        if caller is None:
            # Nobody is signed in: IAM decides for an anonymous caller, who holds nothing.
            raise PermissionDeniedError(message="Sign in to manage permissions")
        acting = replace(context, principal=caller, on_behalf_of=None)
        return cast(IIAMService, self._iam(acting))

    def catalogs(self) -> CatalogRegistry:
        registry = getattr(self._iam(), "catalogs", None)
        if not isinstance(registry, CatalogRegistry):
            raise IamUnavailableError("IAM does not publish its action catalogs here")
        return registry

    def listable(self, service: str, type: str) -> bool:
        has_lister = getattr(self._iam(), "has_lister", None)
        return bool(has_lister(service, type)) if callable(has_lister) else False

    def principal(self, principal_id: str) -> PrincipalRecord | None:
        iam = self._iam()
        with as_service_account("api"):
            try:
                return iam.get_principal(principal_id)
            except (IAMNotFoundError, PermissionDeniedError):
                return None

    def policy(self, policy_id: str) -> Policy | None:
        iam = self._iam()
        with as_service_account("api"):
            try:
                return iam.get_policy(policy_id)
            except (IAMNotFoundError, PermissionDeniedError):
                return None

    def belongs(self, principal_id: str, scope: str) -> bool:
        record = self.principal(principal_id)
        if record is None or record.kind != "user":
            return True
        top = top_container(as_container(container_of_scope(scope)))
        if top == PLATFORM:
            return True
        iam = self._iam()
        with as_service_account("api"):
            # Since the access model (#1583) a membership is a membership group's,
            # and the person holds no attachment of their own there.
            if any(
                within(as_container(m.container), top) for m in iam.list_memberships(principal_id)
            ):
                return True
            attachments = iam.list_attachments(principal_id=principal_id)
        return any(
            a.scope is not None and within(as_container(container_of_scope(a.scope)), top)
            for a in attachments
        )

    def capability(
        self,
        org_id: str | None,
        capability: str,
        *,
        org_access: str | None = None,
        create: bool = False,
    ) -> CapabilityGroup | None:
        iam = self._iam()
        kind = cast(Any, capability)
        with as_service_account("api"):
            if create:
                return ensure_capability(iam, org_id or "", kind, org_access=org_access)
            group_id = find_capability(iam, org_id or "", kind)
            if group_id is None:
                return None
            held = list(iam.list_attachments(principal_id=group_id))
        first = held[0] if held else None
        return CapabilityGroup(
            capability,
            group_id,
            str(first.policy_id) if first is not None else "",
            first.scope if first is not None else None,
        )
