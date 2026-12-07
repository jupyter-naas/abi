"""The sandbox policy operations of ``AgentSessionService``, with IAM; the
writes to the sandboxes; the reconcile run.

The document of a call is the one of the **call's container** (an
organisation, a workspace or a project), named
``<container>/agent_session:sandbox_policy/-``: a ``container`` argument that
names another one is ``INVALID_REQUEST`` once IAM checks. ``GetSandboxPolicy``
reads it and its effective policy, ``UpdateSandboxPolicy`` changes it. So an
organisation's admin edits the floor, and a workspace's admin edits the
workspace's document, not the floor.

After a save, ABI writes the composed policy of each sandbox of the container
(an organisation's: of each of its workspaces), and the answer counts the
sandboxes updated and failed. A write that loses its compare-and-set reads
the sandbox again, composes again and writes again, ``max_write_attempts``
times at most. A failed write is logged, and recorded in the activity log
once for each sandbox and policy hash (``sandbox_policy.write_failed``, by
the engine). Each save is recorded as ``sandbox_policy.updated``, by the
person who saved it.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    ANONYMOUS_PRINCIPAL,
    as_service_account,
    call_subject,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    Clock,
    InvalidContentError,
    SandboxPolicyConflictError,
    StoreConflict,
)
from naas_abi_core.services.agent_session.iam_catalog import SANDBOX_POLICY, SERVICE
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyComposer import (
    compose,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    ORGANIZATION,
    AllowedHost,
    ComposedSandboxPolicy,
    EffectiveSandboxPolicy,
    HostPattern,
    LiveSandbox,
    Placement,
    PolicyWriteConflict,
    SandboxPolicyDocument,
    SandboxPolicyStore,
    SandboxPolicyUpdate,
    SandboxPolicyWriter,
    canonical_container,
    check_document,
    placement_of,
)
from naas_abi_core.services.iam.names import resource_name

if TYPE_CHECKING:
    from naas_abi_core.services.iam.guard import ServiceGuard

UPDATED_EVENT = "sandbox_policy.updated"
WRITE_FAILED_EVENT = "sandbox_policy.write_failed"
# The entries a summary names, for each list and change.
SUMMARY_LIMIT = 50

UPDATED, FAILED, GONE = "updated", "failed", "gone"

Grants = Callable[[LiveSandbox], Sequence[AllowedHost]]
Record = Callable[[str, dict[str, Any]], None]


def _labels(entries: Sequence[AllowedHost | HostPattern]) -> list[str]:
    return [e.label for e in entries]


def change_summary(
    before: SandboxPolicyDocument | None, after: SandboxPolicyDocument
) -> dict[str, Any]:
    """What a save changed: for each list, the entries added and removed (a
    changed entry is removed and added); ``access_requests`` when it changed."""
    summary: dict[str, Any] = {}
    for name in ("allowed", "blocked", "may_allow"):
        old = list(getattr(before, name)) if before is not None else []
        new = list(getattr(after, name))
        added = [e for e in new if e not in old]
        removed = [e for e in old if e not in new]
        if added or removed:
            summary[name] = {
                "added": _labels(added)[:SUMMARY_LIMIT],
                "removed": _labels(removed)[:SUMMARY_LIMIT],
            }
    was = before.access_requests if before is not None else True
    if was != after.access_requests:
        summary["access_requests"] = {"from": was, "to": after.access_requests}
    return summary


class SandboxPolicyService:
    """See the module docstring. ``grants``: the approved access requests of a
    sandbox (none until access requests exist)."""

    def __init__(
        self,
        *,
        store: SandboxPolicyStore,
        writer: SandboxPolicyWriter,
        guard: ServiceGuard,
        clock: Clock,
        record: Record,
        grants: Grants | None = None,
        max_write_attempts: int = 3,
    ) -> None:
        self.store = store
        self.writer = writer
        self._guard = guard
        self._clock = clock
        self._record = record
        self._grants: Grants = grants or (lambda sandbox: ())
        self.max_write_attempts = max(1, max_write_attempts)

    # -- where --------------------------------------------------------------------

    def _call_container(self) -> str | None:
        iam = self._guard.iam
        return iam.call_container() if iam is not None else None

    def container(self, container: str | None) -> str:
        """The container of a call: the call's own once IAM checks (a
        ``container`` that names another one is ``INVALID_REQUEST``); else
        ``container`` as given. An organisation, a workspace or a project."""
        if not self._guard.enforcing:
            return canonical_container(container or self._call_container())
        own = canonical_container(self._call_container())
        if container and canonical_container(container) != own:
            raise InvalidContentError(
                "A sandbox policy call names the container it is made in: "
                "container is not the call's container"
            )
        return own

    @staticmethod
    def name(container: str) -> str:
        """``<container>/agent_session:sandbox_policy/-``."""
        return resource_name(
            SERVICE, SANDBOX_POLICY, kind="singleton", container=container
        )

    def _require(self, action: str, container: str) -> None:
        iam = self._guard.iam
        if iam is not None:
            iam.require(self._guard.action(action), self.name(container))

    # -- documents ----------------------------------------------------------------

    def _documents(
        self,
        placement: Placement,
        cache: dict[str, SandboxPolicyDocument | None] | None = None,
    ) -> list[SandboxPolicyDocument]:
        found = []
        for container in placement.chain():
            if cache is not None and container in cache:
                document = cache[container]
            else:
                document = self.store.get(container)
                if cache is not None:
                    cache[container] = document
            if document is not None:
                found.append(document)
        return found

    def compose_for(
        self,
        placement: Placement,
        grants: Sequence[AllowedHost] = (),
        cache: dict[str, SandboxPolicyDocument | None] | None = None,
    ) -> ComposedSandboxPolicy:
        return compose(self.writer.base(), self._documents(placement, cache), grants)

    # -- operations ---------------------------------------------------------------

    def get(self, container: str | None = None) -> SandboxPolicyDocument:
        """The document of the call's container (``GetSandboxPolicy``); one at
        version 0 with the defaults when none is stored."""
        where = self.container(container)
        self._require("GetSandboxPolicy", where)
        return self.store.get(where) or SandboxPolicyDocument(container=where)

    def effective(self, container: str | None = None) -> EffectiveSandboxPolicy:
        """What the sandboxes of the call's container get before their own
        grants, with the entries left out and why (``GetSandboxPolicy``)."""
        where = self.container(container)
        self._require("GetSandboxPolicy", where)
        return EffectiveSandboxPolicy(
            container=where, policy=self.compose_for(placement_of(where))
        )

    def update(
        self,
        document: SandboxPolicyDocument,
        container: str | None = None,
        if_version: int | None = None,
    ) -> SandboxPolicyUpdate:
        """Replace the document of the call's container (``UpdateSandboxPolicy``),
        at ``if_version`` (the version read; 0: none stored yet) or at the
        current one; then write the policy of each of its sandboxes."""
        where = self.container(container or document.container or None)
        if document.container and canonical_container(document.container) != where:
            raise InvalidContentError(
                "The document's container is not the call's container"
            )
        self._require("UpdateSandboxPolicy", where)
        placement = placement_of(where)
        current = self.store.get(where)
        version = current.version if current is not None else 0
        if if_version is not None and if_version != version:
            raise SandboxPolicyConflictError(
                f"The sandbox policy is at version {version}, not {if_version}: "
                "read it again"
            )
        floor = None
        if placement.level != ORGANIZATION and placement.organization:
            floor = self.store.get(placement.organization_container() or "")
        checked = check_document(document.but(container=where), floor)
        principal = call_subject() or ANONYMOUS_PRINCIPAL.id
        try:
            stored = self.store.put(
                checked.but(
                    version=version,
                    updated_by=principal,
                    updated_at=self._clock.now(),
                )
            )
        except StoreConflict:
            raise SandboxPolicyConflictError(
                "The sandbox policy changed meanwhile: read it again"
            ) from None
        updated, failed = self.apply(where)
        self._record(
            UPDATED_EVENT,
            {
                "container": where,
                "level": placement.level,
                "version": stored.version,
                "previous_version": version,
                "summary": change_summary(current, stored),
                "sandboxes_updated": updated,
                "sandboxes_failed": failed,
            },
        )
        return SandboxPolicyUpdate(document=stored, updated=updated, failed=failed)

    # -- writes -------------------------------------------------------------------

    def apply(self, container: str | None) -> tuple[int, int]:
        """Write the composed policy of each sandbox of ``container`` (None:
        every sandbox). ``(updated, failed)``; a list that fails counts as one
        failure (the reconcile job writes them later)."""
        try:
            sandboxes = self.writer.live_sandboxes(container)
        except Exception as exc:  # noqa: BLE001 - the save stands
            logger.warning(
                f"agent_session: the sandboxes of {container} were not listed "
                f"({type(exc).__name__}): the reconcile job writes their policy"
            )
            return 0, 1
        updated = failed = 0
        cache: dict[str, SandboxPolicyDocument | None] = {}
        for sandbox in sandboxes:
            outcome = self.apply_one(sandbox, cache)
            updated += outcome == UPDATED
            failed += outcome == FAILED
        return updated, failed

    def apply_one(
        self,
        sandbox: LiveSandbox,
        cache: dict[str, SandboxPolicyDocument | None] | None = None,
    ) -> str:
        """Write the sandbox's composed policy, unless it holds it already:
        ``updated``, ``failed`` or ``gone``. A lost compare-and-set reads the
        sandbox and the documents again."""
        composed: ComposedSandboxPolicy | None = None
        try:
            for _attempt in range(self.max_write_attempts):
                composed = self.compose_for(
                    sandbox.placement, self._grants(sandbox), cache
                )
                if sandbox.policy_hash == composed.hash:
                    return UPDATED
                try:
                    self.writer.write(sandbox, composed)
                    return UPDATED
                except PolicyWriteConflict:
                    again = self.writer.sandbox(sandbox.id)
                    if again is None:
                        return GONE
                    sandbox, cache = again, None  # read the documents again too
            self._failed(sandbox, composed, "the sandbox kept changing")
        except Exception as exc:  # noqa: BLE001 - one sandbox never stops the others
            self._failed(sandbox, composed, f"{type(exc).__name__}: {exc}")
        return FAILED

    def _failed(
        self, sandbox: LiveSandbox, composed: ComposedSandboxPolicy | None, why: str
    ) -> None:
        policy_hash = composed.hash if composed is not None else ""
        logger.warning(
            f"agent_session: the sandbox policy {policy_hash[:12]} was not written "
            f"to {sandbox.id}: {why[:300]}"
        )
        try:
            first = self.store.first_failure(
                sandbox.id, policy_hash or "-", self._clock.now()
            )
        except Exception as exc:  # noqa: BLE001 - logged above already
            logger.warning(
                f"agent_session: a failed policy write was not marked ({type(exc).__name__})"
            )
            first = False
        if first:
            with as_service_account("engine"):
                self._record(
                    WRITE_FAILED_EVENT,
                    {
                        "sandbox": sandbox.id,
                        "container": sandbox.placement.container()
                        if sandbox.placement.chain()
                        else "",
                        "owner": sandbox.owner,
                        "policy_hash": policy_hash,
                        "error": why[:300],
                    },
                )

    def reconcile(self) -> dict[str, int]:
        """Write the composed policy of each sandbox whose policy hash is not
        the composed one (a write that a save missed, a sandbox that was down).
        Counts the sandboxes ``checked``, ``repaired`` and ``failed``."""
        sandboxes = self.writer.live_sandboxes(None)
        cache: dict[str, SandboxPolicyDocument | None] = {}
        checked = repaired = failed = 0
        for sandbox in sandboxes:
            checked += 1
            try:
                composed = self.compose_for(
                    sandbox.placement, self._grants(sandbox), cache
                )
            except Exception as exc:  # noqa: BLE001 - the next sandbox goes on
                self._failed(sandbox, None, f"{type(exc).__name__}: {exc}")
                failed += 1
                continue
            if sandbox.policy_hash == composed.hash:
                continue
            outcome = self.apply_one(sandbox, cache)
            repaired += outcome == UPDATED
            failed += outcome == FAILED
        return {"checked": checked, "repaired": repaired, "failed": failed}

    # -- the sandbox backend's questions (SandboxPolicySource) ---------------------

    def policy_for(self, placement: Placement) -> ComposedSandboxPolicy:
        """The policy of a new sandbox at ``placement`` (no grant yet)."""
        return self.compose_for(placement)

    def sandbox_started(self, sandbox_id: str) -> None:
        """A sandbox starts (or is taken again): write its composed policy.
        Never raises: a failure is logged and recorded, the start goes on."""
        try:
            sandbox = self.writer.sandbox(sandbox_id)
        except Exception as exc:  # noqa: BLE001 - the start goes on
            logger.warning(
                f"agent_session: the sandbox {sandbox_id} was not read for its "
                f"policy ({type(exc).__name__})"
            )
            return
        if sandbox is not None:
            self.apply_one(sandbox)
