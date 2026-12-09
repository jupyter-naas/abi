"""Agent profiles: the catalog that resolves them, and their operations.

``ProfileCatalog`` reads the programs and the built-in profiles of the engine
configuration, and the workspace profiles of the store: it is the
``ProfileResolver`` of the runner and of ``start``.

``ProfileService`` lists, reads, creates, updates and deletes profiles for
``AgentSessionService``, with IAM. Every profile, built-in or of the
workspace, is named in the container of the call:
``<container>/agent_session:profile/<id>``. The workspace whose profiles a
call reads is the workspace of that container, never a request field: a
``workspace_id`` that names another one is refused.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import TYPE_CHECKING, Any

from naas_abi_core.engine.call_context import ANONYMOUS_PRINCIPAL, call_subject
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    Clock,
    InvalidContentError,
    InvalidProfileError,
    Profile,
    ProfileConflictError,
    ProfileExistsError,
    ProfileNotFoundError,
    ProfileReadOnlyError,
    ProfileResolver,
    StoreConflict,
)
from naas_abi_core.services.agent_session.iam_catalog import PROFILE, SERVICE
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    AgentSessionProfileCreated,
    AgentSessionProfileDeleted,
    AgentSessionProfileUpdated,
)
from naas_abi_core.services.agent_session.ProfilePorts import (
    MAX_PROFILES,
    AgentProfile,
    ProfileSpec,
    ProfileStore,
    ProfileView,
    Program,
    StoredProfileNotFound,
    builtin_profiles,
    check_profile_id,
    check_program,
    check_spec,
    resolve,
)
from naas_abi_core.services.iam.names import (
    PLATFORM,
    UNRESOLVED,
    parse_container,
    resource_name,
)

if TYPE_CHECKING:
    from naas_abi_core.services.iam.guard import ServiceGuard


def workspace_of(container: str | None) -> str | None:
    """The workspace of an IAM container: its deepest ``nexus:workspace``
    step (a project sits inside one), else None."""
    if not container or container == UNRESOLVED:
        return None
    try:
        steps = parse_container(container)
    except ValueError:
        return None
    for step in reversed(steps):
        if (step.service, step.type) == ("nexus", "workspace"):
            return step.value
    return None


class ProfileCatalog(ProfileResolver):
    """The programs and built-in profiles of the configuration, and the
    workspace profiles of ``store``. A workspace profile id is never a
    built-in id."""

    def __init__(
        self,
        *,
        programs: Iterable[Program] = (),
        builtins: Sequence[tuple[str, ProfileSpec]] = (),
        store: ProfileStore | None = None,
        local_runs: bool = False,
    ) -> None:
        # ``runs: local`` is allowed only in single-user development.
        self.local_runs = local_runs
        self.programs: dict[str, Program] = {}
        for program in programs:
            check_program(program)
            if program.id in self.programs:
                raise ValueError(f"program {program.id!r}: each id once")
            self.programs[program.id] = program
        self.builtins: dict[str, AgentProfile] = builtin_profiles(
            builtins, self.programs, local_runs=local_runs
        )
        if store is None:
            from naas_abi_core.services.agent_session.adapters.secondary.ProfileStoreInMemoryAdapter import (
                ProfileStoreInMemoryAdapter,
            )

            store = ProfileStoreInMemoryAdapter()
        self.store: ProfileStore = store

    def profile(self, profile_id: str, workspace_id: str | None) -> AgentProfile:
        """A built-in profile, else the workspace's; ``ProfileNotFoundError``."""
        builtin = self.builtins.get(profile_id)
        if builtin is not None:
            return builtin
        if workspace_id:
            try:
                return self.store.get(workspace_id, profile_id)
            except StoredProfileNotFound:
                pass
        raise ProfileNotFoundError(f"Profile {profile_id!r} not found")

    def profiles(self, workspace_id: str | None) -> list[AgentProfile]:
        """The built-in profiles, then the workspace's, each by id. A workspace
        profile whose id a built-in profile took later is hidden (the built-in
        one is used): its admins can still update or delete it."""
        found = [self.builtins[k] for k in sorted(self.builtins)]
        if workspace_id:
            found.extend(
                p for p in self.store.list(workspace_id) if p.id not in self.builtins
            )
        return found

    def check(self, spec: ProfileSpec) -> Program:
        return check_spec(spec, self.programs, local_runs=self.local_runs)

    def resolved(self, profile: AgentProfile) -> Profile:
        """The profile with its program, as the runner starts it. A workspace
        profile that the configuration no longer allows (a program or a model
        removed) is ``INVALID_PROFILE``."""
        program = self.programs.get(profile.spec.program)
        if program is None:
            raise InvalidProfileError(
                f"Profile {profile.id!r}: the program {profile.spec.program!r} "
                "is no longer configured"
            )
        self.check(profile.spec)
        return resolve(profile, program)

    def resolve(self, profile_id: str, workspace_id: str | None) -> Profile:
        return self.resolved(self.profile(profile_id, workspace_id))


class ProfileService:
    """The profile operations of ``AgentSessionService``."""

    def __init__(
        self,
        *,
        catalog: ProfileCatalog,
        guard: ServiceGuard,
        emit: Callable[[object], None],
        clock: Clock,
        model_offered: Callable[[str | None, str], bool],
    ) -> None:
        self.catalog = catalog
        self._guard = guard
        self._emit = emit
        self._clock = clock
        self._model_offered = model_offered

    # -- where --------------------------------------------------------------------

    def call_container(self) -> str | None:
        iam = self._guard.iam
        return iam.call_container() if iam is not None else None

    def scope(self, workspace_id: str | None) -> tuple[str | None, str | None]:
        """``(workspace, container)`` of a profile call: the workspace of the
        call's container. With IAM, a call outside a workspace, or a
        ``workspace_id`` that names another one, is ``INVALID_REQUEST``.
        Without IAM (tests, a single user), ``workspace_id`` as given."""
        container = self.call_container()
        if not self._guard.enforcing:
            return workspace_id or None, container
        workspace = workspace_of(container)
        if workspace is None:
            raise InvalidContentError(
                "Profiles belong to a workspace: make the call in that workspace's container"
            )
        if workspace_id and workspace_id != workspace:
            raise InvalidContentError(
                "workspace_id is not the workspace of the call's container"
            )
        return workspace, container

    @staticmethod
    def name(container: str | None, profile_id: str) -> str:
        """``<container>/agent_session:profile/<id>``: a profile is named in the
        container of the call, built-in or not."""
        return resource_name(
            SERVICE, PROFILE, profile_id, kind="opaque", container=container or PLATFORM
        )

    # -- checks -------------------------------------------------------------------

    def require(self, action: str, container: str | None, profile_id: str) -> None:
        iam = self._guard.iam
        if iam is None:
            return
        iam.require(
            self._guard.action(action),
            self.name(container, profile_id),
            not_found=lambda: ProfileNotFoundError(f"Profile {profile_id!r} not found"),
        )

    def allowed(self, action: str, container: str | None, profile_id: str) -> bool:
        iam = self._guard.iam
        if iam is None:
            return True
        return iam.authorize(
            self._guard.action(action), self.name(container, profile_id)
        ).allowed

    def _view(self, profile: AgentProfile, container: str | None) -> ProfileView:
        return ProfileView(
            profile=profile,
            usable=self.allowed("UseProfile", container, profile.id),
            model_offered=self._model_offered(container, profile.spec.model),
            terminal=self._has_terminal(profile),
            **self._credential_sources(profile),
        )

    def _credential_sources(self, profile: AgentProfile) -> dict[str, Any]:
        """The kinds of login its program takes, and whether a slot that a
        login fills has no key in the profile (it runs on a login only)."""
        program = self.catalog.programs.get(profile.spec.program)
        if program is None:
            return {}
        slots = [slot for slot in program.secrets if slot.logins]
        kinds = tuple(
            dict.fromkeys(source.kind for slot in slots for source in slot.logins)
        )
        login_only = any(slot.name not in profile.spec.secrets for slot in slots)
        return {"logins": kinds, "login_only": login_only}

    def _has_terminal(self, profile: AgentProfile) -> bool:
        program = self.catalog.programs.get(profile.spec.program)
        return program is not None and bool(program.terminal)

    # -- operations ---------------------------------------------------------------

    def list(self, workspace_id: str) -> list[ProfileView]:
        workspace, container = self.scope(workspace_id)
        profiles = self.catalog.profiles(workspace)
        iam = self._guard.iam
        if iam is not None and profiles:
            names = [self.name(container, p.id) for p in profiles]
            allowed = set(iam.filter(self._guard.action("ListProfiles"), names).allowed)
            profiles = [p for p, n in zip(profiles, names) if n in allowed]
        return [self._view(p, container) for p in profiles]

    def get(
        self, profile_id: str, workspace_id: str, *, stored: bool = False
    ) -> ProfileView:
        """The profile a start uses; ``stored``: the workspace's stored one,
        which ``update`` and ``delete`` change (also one a built-in hides)."""
        workspace, container = self.scope(workspace_id)
        self.require("GetProfile", container, profile_id)
        if stored:
            return self._view(self._stored(profile_id, workspace), container)
        return self._view(self.catalog.profile(profile_id, workspace), container)

    def _stored(self, profile_id: str, workspace: str | None) -> AgentProfile:
        """The workspace's stored profile, also one that a built-in profile
        added later hides; a built-in profile alone is read-only."""
        if workspace is not None:
            try:
                return self.catalog.store.get(workspace, profile_id)
            except StoredProfileNotFound:
                pass
        if profile_id in self.catalog.builtins:
            raise ProfileReadOnlyError(
                f"Profile {profile_id!r} is built in: the engine configuration holds it"
            )
        raise ProfileNotFoundError(f"Profile {profile_id!r} not found")

    def create(
        self, profile_id: str, spec: ProfileSpec, workspace_id: str
    ) -> AgentProfile:
        workspace, container = self.scope(workspace_id)
        check_profile_id(profile_id)
        self.require("CreateProfile", container, profile_id)
        if workspace is None:
            raise InvalidContentError("A workspace profile needs a workspace")
        if profile_id in self.catalog.builtins:
            raise ProfileExistsError(f"Profile {profile_id!r} is a built-in profile")
        self.catalog.check(spec)
        if len(self.catalog.store.list(workspace)) >= MAX_PROFILES:
            raise InvalidProfileError(
                f"A workspace holds at most {MAX_PROFILES} profiles"
            )
        now = self._clock.now()
        principal = call_subject() or ANONYMOUS_PRINCIPAL.id
        try:
            created = self.catalog.store.create(
                AgentProfile(
                    id=profile_id,
                    spec=spec,
                    workspace_id=workspace,
                    container=container,
                    created_by=principal,
                    created_at=now,
                    updated_at=now,
                )
            )
        except StoreConflict:
            raise ProfileExistsError(f"Profile {profile_id!r} exists") from None
        self._audit(AgentSessionProfileCreated, principal, workspace, created)
        return created

    def update(
        self,
        profile_id: str,
        spec: ProfileSpec,
        workspace_id: str,
        version: int | None,
    ) -> AgentProfile:
        workspace, container = self.scope(workspace_id)
        self.require("UpdateProfile", container, profile_id)
        current = self._stored(profile_id, workspace)
        if version is not None and version != current.version:
            raise ProfileConflictError(
                f"Profile {profile_id!r} is at version {current.version}, not {version}"
            )
        self.catalog.check(spec)
        try:
            updated = self.catalog.store.put(
                current.but(spec=spec, updated_at=self._clock.now())
            )
        except StoreConflict:
            raise ProfileConflictError(
                f"Profile {profile_id!r} changed meanwhile: read it again"
            ) from None
        principal = call_subject() or ANONYMOUS_PRINCIPAL.id
        self._audit(AgentSessionProfileUpdated, principal, workspace, updated)
        return updated

    def delete(self, profile_id: str, workspace_id: str, version: int | None) -> None:
        workspace, container = self.scope(workspace_id)
        self.require("DeleteProfile", container, profile_id)
        current = self._stored(profile_id, workspace)
        if version is not None and version != current.version:
            raise ProfileConflictError(
                f"Profile {profile_id!r} is at version {current.version}, not {version}"
            )
        try:
            self.catalog.store.delete(
                current.workspace_id or "", profile_id, current.version
            )
        except StoreConflict:
            raise ProfileConflictError(
                f"Profile {profile_id!r} changed meanwhile: read it again"
            ) from None
        principal = call_subject() or ANONYMOUS_PRINCIPAL.id
        self._audit(AgentSessionProfileDeleted, principal, workspace, current)

    def _audit(
        self,
        event: type,
        principal: str,
        workspace: str | None,
        profile: AgentProfile,
    ) -> None:
        """Names only: the program, the model, the slots' secret key names are
        not values, and no value is in a profile."""
        self._emit(
            event(
                user=principal,
                workspace_id=workspace,
                profile_id=profile.id,
                program=profile.spec.program,
                model=profile.spec.model,
                version=profile.version,
            )
        )
