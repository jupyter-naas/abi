"""Authorization inside a kernel domain service.

A domain service builds one ``ServiceGuard`` from its catalog and checks every
operation through it, before the backend is touched:

* ``require(action, type, parts)``: the caller may perform ``action`` on the
  resource, else ``PermissionDeniedError`` (it can see the resource) or the
  service's own not-found error (it cannot);
* ``filter(action, type, items, parts)``: the items of a list the caller may
  see, in order;
* ``create(action, type, parts)``: the create rule of §4.4, which places a new
  resource and records its placement once the create succeeded;
* ``forget(type, parts)``: drop the placements a create recorded.

The guard reads IAM from the engine services its domain service is wired with.
An owner is always wired with IAM. A facade calling the owner over NATS (the
dependency container, a client engine) is not, and checks nothing itself: the
owner it calls checks, once, with the caller the request's credentials name.

Names are canonical (``names.resource_name``); the container comes from IAM's
placements, never from the request.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypeVar

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam import action_log
from naas_abi_core.services.iam.catalog import ActionCatalog, ResourceType
from naas_abi_core.services.iam.IAMPorts import (
    IIAMService,
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.names import (
    PLATFORM,
    UNRESOLVED,
    encode_id,
    resource_name,
)

if TYPE_CHECKING:
    from naas_abi_core.services.ServiceBase import ServiceBase

Item = TypeVar("Item")
Parts = str | Sequence[str]
NotFound = Callable[[], BaseException]

# Who writes the placements a create records: the engine, for the caller whose
# create it authorized. The caller needs the create action, never iam:PutPlacement.
PLACEMENT_WRITER = "engine"

# The id a check stands on for a resource whose id the backend has yet to choose.
NEW_ID = "-"

# Wire codes shared by every kernel service.
PERMISSION_DENIED = "PERMISSION_DENIED"
NOT_FOUND = "NOT_FOUND"


def wired_iam(service: ServiceBase) -> IIAMService | None:
    """The IAM a domain service checks with: the one it is wired with, if any."""
    if not service.services_wired:
        return None
    services = service.services
    return services.iam if services.iam_available() else None


@dataclass(frozen=True)
class Creation:
    """A create the guard allowed: the name as placed, and what to record."""

    name: str
    service: str
    canonical_id: str
    container: str
    record_exact: bool
    record_prefix: bool
    iam: IIAMService | None
    # The create action allowed (``<service>:<Action>``): a lost race refuses it.
    action: str = ""

    def record(self) -> None:
        """Record the placement, once the create succeeded, as a compare-and-set:
        when another create placed the name in another container first, nothing
        is recorded and ``PermissionDeniedError`` is raised."""
        if self.iam is None or not (self.record_exact or self.record_prefix):
            return
        keys = ([self.canonical_id] if self.record_exact else []) + (
            [f"{self.canonical_id}/*"] if self.record_prefix else []
        )
        with as_service_account(PLACEMENT_WRITER):
            for key in keys:
                held = self.iam.claim_placement(self.service, key, self.container)
                if held.container != self.container:
                    action_log.denied(
                        self.action,
                        self.name,
                        visible=True,
                        reason="container_mismatch",
                    )
                    raise PermissionDeniedError(
                        resource=self.name,
                        message=f"{self.name} was placed in another container first",
                    )


class ServiceGuard:
    """One service's checks, against its catalog."""

    def __init__(
        self,
        catalog: ActionCatalog,
        iam: Callable[[], IIAMService | None],
    ) -> None:
        self.catalog = catalog
        self._iam = iam

    @classmethod
    def of(cls, catalog: ActionCatalog, service: ServiceBase) -> ServiceGuard:
        """The guard of a ``ServiceBase``: it checks once the service is wired with IAM."""
        return cls(catalog, lambda: wired_iam(service))

    @property
    def service(self) -> str:
        return self.catalog.service

    @property
    def iam(self) -> IIAMService | None:
        return self._iam()

    @property
    def enforcing(self) -> bool:
        return self.iam is not None

    def action(self, name: str) -> str:
        if self.catalog.action(name) is None:
            raise ValueError(f"{self.service} has no action {name!r}")
        return self.catalog.qualified(name)

    def _type(self, type: str) -> ResourceType:
        resource_type = self.catalog.resource_type(type)
        if resource_type is None:
            raise ValueError(f"{self.service} has no resource type {type!r}")
        return resource_type

    def canonical_id(self, type: str, parts: Parts) -> str:
        return encode_id(parts, self._type(type).id)

    # -- naming -----------------------------------------------------------------

    def name(self, type: str, parts: Parts = ()) -> str:
        """The resource's canonical name, in the container it sits in (a
        container's own from IAM's registry)."""
        resource_type = self._type(type)
        container = PLATFORM
        iam = self.iam
        if iam is not None and resource_type.container:
            values = [parts] if isinstance(parts, str) else list(parts)
            found = iam.container(self.service, type, values[0]) if values else None
            if found is not None:
                return found
        elif iam is not None and resource_type.placement == "placed":
            container = iam.resolve_placement(
                self.service, encode_id(parts, resource_type.id)
            )
        return resource_name(
            self.service, type, parts, kind=resource_type.id, container=container
        )

    # -- checks -----------------------------------------------------------------

    def require(
        self,
        action: str,
        type: str,
        parts: Parts = (),
        *,
        not_found: NotFound | None = None,
    ) -> str | None:
        """Raise unless the caller may perform ``action``; the name checked, or
        None when this service is not wired with IAM."""
        iam = self.iam
        if iam is None:
            return None
        name = self.name(type, parts)
        iam.require(self.action(action), name, not_found=not_found)
        return name

    def allowed(self, action: str, type: str, parts: Parts = ()) -> bool:
        """Whether the caller may perform ``action``, without raising."""
        iam = self.iam
        if iam is None:
            return True
        return iam.authorize(self.action(action), self.name(type, parts)).allowed

    def filter(
        self,
        action: str,
        type: str,
        items: Iterable[Item],
        parts: Callable[[Item], Parts],
    ) -> list[Item]:
        """The items the caller may perform the list ``action`` on, in order (§5.5)."""
        items = list(items)
        iam = self.iam
        if iam is None or not items:
            return items
        names = [self.name(type, parts(item)) for item in items]
        allowed = set(iam.filter(self.action(action), names).allowed)
        return [item for item, name in zip(items, names) if name in allowed]

    def create(
        self,
        action: str,
        type: str,
        parts: Parts,
        *,
        not_found: NotFound | None = None,
    ) -> Creation:
        """The create rule (``AGENTS.md``, "Placements") for a resource that may not exist yet.

        A name an existing placement covers takes that placement, and the
        container of the call must be empty or match it. Otherwise the container
        of the call places the new resource (the platform when empty); one IAM
        does not know makes the create not found, whoever asks. The create action
        must be allowed on the name as placed. Call ``record()`` on the result
        once the create succeeded.
        """
        resource_type = self._type(type)
        canonical = encode_id(parts, resource_type.id)
        iam = self.iam
        if iam is None:
            return Creation(
                resource_name(self.service, type, parts, kind=resource_type.id),
                self.service,
                canonical,
                PLATFORM,
                False,
                False,
                None,
            )
        qualified = self.action(action)
        target = iam.call_container()
        if resource_type.placement == "platform":
            name = resource_name(self.service, type, parts, kind=resource_type.id)
            iam.require(qualified, name, not_found=not_found)
            return Creation(name, self.service, canonical, PLATFORM, False, False, iam)
        covering = iam.placement_of(self.service, canonical)
        if covering is not None:
            # A child of an existing id prefix, or a placed name: as placed.
            name = resource_name(
                self.service,
                type,
                parts,
                kind=resource_type.id,
                container=covering.container,
            )
            if target is not None and target != covering.container:
                self._deny(iam, qualified, name, not_found)
            iam.require(qualified, name, not_found=not_found)
            return Creation(name, self.service, canonical, PLATFORM, False, False, iam)
        if target == UNRESOLVED:
            # A container IAM does not know (or named under another path): the
            # create is not found, whoever asks.
            action_log.denied(
                qualified,
                resource_name(self.service, type, parts, kind=resource_type.id),
                visible=False,
                reason="unknown_container",
            )
            raise _not_found(not_found, None)
        container = PLATFORM if target is None else target
        name = resource_name(
            self.service, type, parts, kind=resource_type.id, container=container
        )
        iam.require(qualified, name, not_found=not_found)
        prefix = resource_type.id_prefix
        return Creation(
            name,
            self.service,
            canonical,
            container,
            # Nothing can be created inside a platform-level top-level resource.
            record_exact=prefix or container != PLATFORM,
            record_prefix=prefix,
            iam=iam,
            action=qualified,
        )

    def require_new(self, action: str, type: str) -> None:
        """Before a backend creates a resource under an id it chooses (a sent
        message): the caller may perform ``action`` on such a resource placed in
        the container of the call. Nothing is checked, and ``place_new`` places
        nothing, for the platform or for a container IAM does not know."""
        iam = self.iam
        if iam is None:
            return
        target = iam.call_container()
        if target is None or target == UNRESOLVED:
            return
        resource_type = self._type(type)
        iam.require(
            self.action(action),
            resource_name(
                self.service, type, NEW_ID, kind=resource_type.id, container=target
            ),
        )

    def place_new(self, type: str, parts: Parts, *, action: str) -> None:
        """Place a resource the backend just created under an id it chose (a sent
        message), in the container of the call, once the caller may perform the
        create ``action`` on it as placed there (``require_new`` checks the same
        before the backend acts). Nothing is recorded for the platform or for a
        container IAM does not know."""
        iam = self.iam
        if iam is None:
            return
        target = iam.call_container()
        if target is None or target == UNRESOLVED:
            return
        resource_type = self._type(type)
        name = resource_name(
            self.service, type, parts, kind=resource_type.id, container=target
        )
        iam.require(self.action(action), name)
        Creation(
            name,
            self.service,
            encode_id(parts, resource_type.id),
            target,
            record_exact=True,
            record_prefix=resource_type.id_prefix,
            iam=iam,
            action=self.action(action),
        ).record()

    def forget(self, type: str, parts: Parts) -> None:
        """Drop the placements a create recorded for this resource."""
        iam = self.iam
        if iam is None:
            return
        resource_type = self._type(type)
        canonical = encode_id(parts, resource_type.id)
        with as_service_account(PLACEMENT_WRITER):
            iam.delete_placement(self.service, canonical)
            if resource_type.id_prefix:
                iam.delete_placement(self.service, f"{canonical}/*")

    @staticmethod
    def _deny(
        iam: IIAMService, action: str, name: str, not_found: NotFound | None
    ) -> None:
        """Refuse with the §5.4 outcome computed on ``name``."""
        visible = iam.authorize(action, name).visible
        action_log.denied(action, name, visible=visible, reason="container_mismatch")
        if visible:
            raise PermissionDeniedError(action, name)
        raise _not_found(not_found, name)


def _not_found(not_found: NotFound | None, name: str | None) -> BaseException:
    if not_found is not None:
        return not_found()
    return ResourceNotFoundError(name or "", message="Resource not found")


# -- the wire (every kernel NATS adapter) ---------------------------------------------


def authorization_error_code(exc: BaseException) -> str | None:
    """The wire code of an authorization outcome, or None for any other error.

    A service's own not-found error keeps its own code: the service maps it.
    """
    if isinstance(exc, PermissionDeniedError):
        return PERMISSION_DENIED
    if isinstance(exc, ResourceNotFoundError):
        return NOT_FOUND
    return None


def raise_authorization_error(code: str, message: str) -> None:
    """Raise what the server raised, for ``PERMISSION_DENIED`` and ``NOT_FOUND``;
    return for any other code."""
    if code == PERMISSION_DENIED:
        raise PermissionDeniedError(message=message)
    if code == NOT_FOUND:
        raise ResourceNotFoundError(message=message)
