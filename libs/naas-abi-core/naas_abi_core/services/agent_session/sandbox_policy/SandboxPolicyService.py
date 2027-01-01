"""The sandbox policy operations of ``AgentSessionService``, with IAM; the
writes to the sandboxes; the reconcile run.

The document of a call is the one of the **call's container** (an
organisation, a workspace or a project), named
``<container>/agent_session:sandbox_policy/-``: a ``container`` argument that
names another one is ``INVALID_REQUEST`` once IAM checks. ``GetSandboxPolicy``
reads it and its effective policy, ``UpdateSandboxPolicy`` changes it. So an
organisation's admin edits the floor, and a workspace's admin edits the
workspace's document, not the floor. IAM checks the call first: a caller
with no right gets a permission error, whatever the arguments.

After a save, ABI writes the composed policy of each sandbox of the container
(an organisation's: of each of its workspaces), ``write_workers`` sandboxes
at a time. The answer comes after ``apply_seconds`` at most (the NATS
deadline of the call is longer): it counts the sandboxes updated, failed and
still ``pending``. The pending writes go on after the answer, and the
reconcile job repairs a sandbox that one of them missed. A write that loses
its compare-and-set reads the sandbox again, composes again and writes
again, ``max_write_attempts`` times at most. A failed write is logged, and
recorded in the activity log once for each sandbox and policy hash (a
compose failure: once for each sandbox and error type), as
``sandbox_policy.write_failed`` by the engine. The reconcile run forgets the
failures of the sandboxes that are gone. Each save is recorded as
``sandbox_policy.updated``, by the person who saved it; a save that turns the
organisation's ``direct_on_machines`` on or off says so in its summary.

For enrolled machines (no writer reaches their sandboxes): ``direct_on_machines``
reads the organisation's switch, and ``machine_policy`` composes the policy
of a sandbox on a machine, with the blocked patterns of every level.
"""

from __future__ import annotations

import contextvars
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import replace
from typing import TYPE_CHECKING, Any, NamedTuple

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
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    SandboxPolicyUpdated,
)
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
# The failure key of a policy that was not composed: no hash names it.
COMPOSE_FAILED = "compose:"


class ApplyCounts(NamedTuple):
    """The sandboxes of one apply: written (or holding the policy already),
    failed, and still being written when the answer went."""

    updated: int = 0
    failed: int = 0
    pending: int = 0


Grants = Callable[[LiveSandbox], Sequence[AllowedHost]]
Record = Callable[[str, dict[str, Any]], None]


def _labels(entries: Sequence[AllowedHost | HostPattern]) -> list[str]:
    return [e.label for e in entries]


def change_summary(
    before: SandboxPolicyDocument | None, after: SandboxPolicyDocument
) -> dict[str, Any]:
    """What a save changed: for each list, the entries added and removed (a
    changed entry is removed and added); ``access_requests`` and
    ``direct_on_machines`` when they changed."""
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
    direct = before.direct_on_machines if before is not None else False
    if direct != after.direct_on_machines:
        summary["direct_on_machines"] = {"from": direct, "to": after.direct_on_machines}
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
        write_workers: int = 8,
        apply_seconds: float = 5.0,
        emit: Callable[[object], None] = lambda event: None,
    ) -> None:
        self.store = store
        self._emit = emit
        self.writer = writer
        self._guard = guard
        self._clock = clock
        self._record = record
        self._grants: Grants = grants or (lambda sandbox: ())
        self.max_write_attempts = max(1, max_write_attempts)
        self.write_workers = max(1, write_workers)
        self.apply_seconds = max(0.0, apply_seconds)

    # -- where --------------------------------------------------------------------

    def _call_container(self) -> str | None:
        iam = self._guard.iam
        return iam.call_container() if iam is not None else None

    def container(self, container: str | None) -> str:
        """The container of a call: the call's own once IAM checks; else
        ``container`` as given. An organisation, a workspace or a project."""
        if not self._guard.enforcing:
            return canonical_container(container or self._call_container())
        return canonical_container(self._call_container())

    def _authorized(self, action: str, *named: str | None) -> str:
        """The call's container, once IAM gives ``action`` on its document;
        then each container the call names must be it (else
        ``INVALID_REQUEST``). IAM checks first: a caller with no right learns
        nothing of the arguments."""
        where = self.container(next((n for n in named if n), None))
        self._require(action, where)
        if self._guard.enforcing:
            for name in named:
                if name and canonical_container(name) != where:
                    raise InvalidContentError(
                        "A sandbox policy call names the container it is made "
                        "in: container is not the call's container"
                    )
        return where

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
        repositories: Sequence[str] = (),
    ) -> ComposedSandboxPolicy:
        """``repositories``: what the sandbox's git opens."""
        return compose(
            self.writer.base(repositories), self._documents(placement, cache), grants
        )

    def _composed(
        self,
        sandbox: LiveSandbox,
        cache: dict[str, SandboxPolicyDocument | None] | None,
    ) -> ComposedSandboxPolicy:
        return self.compose_for(
            sandbox.placement, self._grants(sandbox), cache, sandbox.repositories
        )

    # -- operations ---------------------------------------------------------------

    def get(self, container: str | None = None) -> SandboxPolicyDocument:
        """The document of the call's container (``GetSandboxPolicy``); one at
        version 0 with the defaults when none is stored."""
        where = self._authorized("GetSandboxPolicy", container)
        return self.store.get(where) or SandboxPolicyDocument(container=where)

    def effective(self, container: str | None = None) -> EffectiveSandboxPolicy:
        """What the sandboxes of the call's container get before their own
        grants, with the entries left out and why (``GetSandboxPolicy``)."""
        where = self._authorized("GetSandboxPolicy", container)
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
        current one; then write the policy of each of its sandboxes, for
        ``apply_seconds`` at most."""
        where = self._authorized("UpdateSandboxPolicy", container, document.container)
        if document.container and canonical_container(document.container) != where:
            raise InvalidContentError(
                "The document's container is not the call's container"
            )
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
        checked = check_document(
            document.but(container=where),
            floor,
            kept=current.allowed if current is not None else (),
            platform_blocked=self.writer.base().blocked,
        )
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
        return self._saved(where, current, stored)

    def _saved(
        self,
        where: str,
        before: SandboxPolicyDocument | None,
        stored: SandboxPolicyDocument,
        **extra: Any,
    ) -> SandboxPolicyUpdate:
        """After a save: write the policy of the container's sandboxes, and
        record the change (``extra``: more attributes)."""
        counts = self.apply(where)
        self._record(
            UPDATED_EVENT,
            {
                "container": where,
                "level": placement_of(where).level,
                "version": stored.version,
                "previous_version": before.version if before is not None else 0,
                "summary": change_summary(before, stored),
                "sandboxes_updated": counts.updated,
                "sandboxes_failed": counts.failed,
                "sandboxes_pending": counts.pending,
                **extra,
            },
        )
        self._emit(
            SandboxPolicyUpdated(
                user=call_subject(),
                container=where,
                version=stored.version,
                previous_version=before.version if before is not None else 0,
                sandboxes_updated=counts.updated,
                sandboxes_failed=counts.failed,
                sandboxes_pending=counts.pending,
            )
        )
        return SandboxPolicyUpdate(
            document=stored,
            updated=counts.updated,
            failed=counts.failed,
            pending=counts.pending,
        )

    def require_update(self, container: str) -> str:
        """``UpdateSandboxPolicy`` on the document of ``container`` (named,
        not the call's: an approval's scope); its canonical name."""
        where = canonical_container(container)
        self._require("UpdateSandboxPolicy", where)
        return where

    def allow(
        self, container: str, entry: AllowedHost, **extra: Any
    ) -> SandboxPolicyUpdate | None:
        """Add ``entry`` to the ``allowed`` list of ``container`` (an approval
        with the scope of a workspace or a project), checked against the floor
        as a save is (``InvalidContentError``), then write the policy of its
        sandboxes. The caller holds ``UpdateSandboxPolicy`` there (checked
        here). A list that holds the entry already is not saved again (None).
        A save that meets another one reads the document again, up to
        ``max_write_attempts`` times. Recorded as ``sandbox_policy.updated``,
        by the caller, with ``extra``."""
        where = self.require_update(container)
        placement = placement_of(where)
        floor = None
        for _attempt in range(self.max_write_attempts):
            current = self.store.get(where)
            held = current or SandboxPolicyDocument(container=where)
            if placement.level != ORGANIZATION and placement.organization:
                floor = self.store.get(placement.organization_container() or "")
            checked = check_document(
                held.but(allowed=(*held.allowed, entry)),
                floor,
                kept=held.allowed,
                platform_blocked=self.writer.base().blocked,
            )
            if current is not None and checked.allowed == current.allowed:
                return None
            try:
                stored = self.store.put(
                    checked.but(
                        version=held.version,
                        updated_by=call_subject() or ANONYMOUS_PRINCIPAL.id,
                        updated_at=self._clock.now(),
                    )
                )
            except StoreConflict:
                continue
            return self._saved(where, current, stored, **extra)
        raise SandboxPolicyConflictError(
            "The sandbox policy kept changing meanwhile: try again"
        )

    # -- writes -------------------------------------------------------------------

    def apply(self, container: str | None) -> ApplyCounts:
        """Write the composed policy of each sandbox of ``container`` (None:
        every sandbox), ``write_workers`` at a time, and answer after
        ``apply_seconds`` at most. A list that fails counts as one failure
        (the reconcile job writes them later). The writes not done by then
        are ``pending``: they go on after the answer."""
        deadline = time.monotonic() + self.apply_seconds
        try:
            sandboxes = self.writer.live_sandboxes(container)
        except Exception as exc:  # noqa: BLE001 - the save stands
            logger.warning(
                f"agent_session: the sandboxes of {container} were not listed "
                f"({type(exc).__name__}): the reconcile job writes their policy"
            )
            return ApplyCounts(failed=1)
        if not sandboxes:
            return ApplyCounts()
        cache: dict[str, SandboxPolicyDocument | None] = {}
        pool = ThreadPoolExecutor(
            max_workers=min(self.write_workers, len(sandboxes)),
            thread_name_prefix="abi-sandbox-policy",
        )
        try:
            # Each write runs in a copy of the call's context (its user, for
            # the logs; the engine records a failure).
            futures = [
                pool.submit(contextvars.copy_context().run, self.apply_one, s, cache)
                for s in sandboxes
            ]
        finally:
            pool.shutdown(wait=False)
        done, not_done = wait(futures, timeout=max(0.0, deadline - time.monotonic()))
        outcomes = [f.result() for f in done]
        if not_done:
            logger.info(
                f"agent_session: {len(not_done)} sandbox policy writes of "
                f"{container} go on after the answer"
            )
        return ApplyCounts(
            updated=outcomes.count(UPDATED),
            failed=outcomes.count(FAILED),
            pending=len(not_done),
        )

    def apply_one(
        self,
        sandbox: LiveSandbox,
        cache: dict[str, SandboxPolicyDocument | None] | None = None,
        repositories: Sequence[str] | None = None,
    ) -> str:
        """Write the sandbox's composed policy, unless it holds it already:
        ``updated``, ``failed`` or ``gone``. A lost compare-and-set reads the
        sandbox and the documents again. ``repositories``: what its git opens from
        now on; None: as the sandbox says."""
        composed: ComposedSandboxPolicy | None = None
        try:
            for _attempt in range(self.max_write_attempts):
                if repositories is not None:
                    sandbox = replace(sandbox, repositories=tuple(repositories))
                composed = self._composed(sandbox, cache)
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
            self._failed(sandbox, composed, f"{type(exc).__name__}: {exc}", exc)
        return FAILED

    def _failed(
        self,
        sandbox: LiveSandbox,
        composed: ComposedSandboxPolicy | None,
        why: str,
        error: BaseException | None = None,
    ) -> None:
        """Log a failed write; record it once for each sandbox and policy
        hash. A policy that was not composed has no hash: its key is the
        error's type (``compose:<type>``)."""
        policy_hash = composed.hash if composed is not None else ""
        key = policy_hash or COMPOSE_FAILED + (
            type(error).__name__ if error is not None else "-"
        )
        logger.warning(
            f"agent_session: the sandbox policy {policy_hash[:12] or '(not composed)'} "
            f"was not written to {sandbox.id}: {why[:300]}"
        )
        try:
            first = self.store.first_failure(sandbox.id, key, self._clock.now())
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
        Counts the sandboxes ``checked``, ``repaired`` and ``failed``, and in
        ``backend_failed`` the parts of the backend that were not put right
        (with OpenShell: the workspaces that keep old provider profiles); then
        forgets the recorded failures of the sandboxes that are gone. First
        it puts right what the backend keeps besides the policies
        (``SandboxPolicyWriter.refresh_backend``): a failure there stops no
        policy write."""
        try:
            backend_failed = self.writer.refresh_backend()
        except Exception as exc:  # noqa: BLE001 - the next run tries again
            backend_failed = 1  # how many is not known: the backend itself
            logger.warning(
                f"agent_session: the sandbox backend was not put right "
                f"({type(exc).__name__}: {exc})"
            )
        sandboxes = self.writer.live_sandboxes(None)
        self._forget_failures({s.id for s in sandboxes})
        cache: dict[str, SandboxPolicyDocument | None] = {}
        checked = repaired = failed = 0
        for sandbox in sandboxes:
            checked += 1
            try:
                composed = self._composed(sandbox, cache)
            except Exception as exc:  # noqa: BLE001 - the next sandbox goes on
                self._failed(sandbox, None, f"{type(exc).__name__}: {exc}", exc)
                failed += 1
                continue
            if sandbox.policy_hash == composed.hash:
                continue
            outcome = self.apply_one(sandbox, cache)
            repaired += outcome == UPDATED
            failed += outcome == FAILED
        return {
            "checked": checked,
            "repaired": repaired,
            "failed": failed,
            "backend_failed": backend_failed,
        }

    def _forget_failures(self, live: set[str]) -> None:
        try:
            forgotten = self.store.forget_failures(live)
        except Exception as exc:  # noqa: BLE001 - the next run tries again
            logger.warning(
                f"agent_session: the failures of gone sandboxes were not "
                f"forgotten ({type(exc).__name__})"
            )
            return
        if forgotten:
            logger.debug(
                f"agent_session: {forgotten} policy write failures of gone "
                "sandboxes forgotten"
            )

    # -- enrolled machines ----------------------------------------------------------

    def direct_on_machines(self, placement: Placement) -> bool:
        """Whether the organisation of ``placement`` allows direct mode on its
        people's enrolled machines: its stored document's switch. No
        organisation, or no document: off."""
        container = placement.organization_container()
        if container is None:
            return False
        document = self.store.get(container)
        return document is not None and document.direct_on_machines

    def machine_policy(
        self, placement: Placement
    ) -> tuple[ComposedSandboxPolicy, tuple[HostPattern, ...]]:
        """The composed policy of a sandbox at ``placement`` on an enrolled
        machine (no grant: access requests do not reach a machine), and the
        blocked patterns of the platform and of every level."""
        documents = self._documents(placement)
        blocked = [*self.writer.base().blocked]
        for document in documents:
            blocked.extend(document.blocked)
        return (
            compose(self.writer.base(), documents),
            tuple(dict.fromkeys(blocked)),
        )

    # -- the sandbox backend's questions (SandboxPolicySource) ---------------------

    def policy_for(
        self, placement: Placement, repositories: Sequence[str] = ()
    ) -> ComposedSandboxPolicy:
        """The policy of a new sandbox at ``placement`` (no grant yet), whose git
        opens ``repositories``."""
        return self.compose_for(placement, repositories=repositories)

    def sandbox_started(
        self, sandbox_id: str, repositories: Sequence[str] | None = None
    ) -> bool:
        """A sandbox starts (or is taken again, or is lent a git credential): write
        its composed policy, in which its git opens ``repositories`` (None: what it
        opened before). Never raises: a failure is logged and recorded, and the
        start goes on. Whether the sandbox holds the policy."""
        try:
            sandbox = self.writer.sandbox(sandbox_id)
        except Exception as exc:  # noqa: BLE001 - the start goes on
            logger.warning(
                f"agent_session: the sandbox {sandbox_id} was not read for its "
                f"policy ({type(exc).__name__})"
            )
            return False
        if sandbox is None:
            return False
        return self.apply_one(sandbox, repositories=repositories) == UPDATED
