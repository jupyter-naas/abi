"""The graph of one person (#2236): who they are on the platform, each organization and
workspace they belong to, their role in each, the actions it allows them there and the
features they can use. One graph for the whole platform, read by that person alone: IAM
seals it to them (core ``triple_store/iam_catalog.SEALS``).

Said with the terms of the other platform graphs (``platform_graphs``):

- the actions, from the role the person bears in a workspace, an organization or the
  platform, by ``abi:hasRealization``, as a built-in role is linked to its own. They are
  the ones IAM allows *this* person there (``PersonAccess``): their role's, less what a
  Deny or the workspace's offer takes away, plus what another policy or a group gives;
- the features, from the workspace, by ``nexus:hasPart``: the ones the person can use
  there, where a workspace's graph says all it offers.

An action allowed on some things only (one graph, one's own conversations) is allowed: the
graph says which actions, not on what. No one else is named."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from naas_abi.apps.nexus.apps.api.app.services.identity_graph import iris
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.platform_graphs import (
    PlatformGraphBuilder,
    known_owner,
    without_settings,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.platform_vocabulary import (
    access_vocabulary,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.port import (
    IdentityOffer,
    IdentitySnapshot,
    PersonAccess,
    PlatformGraph,
)
from naas_abi_core.services.iam.action_types import action_iri
from naas_abi_core.services.iam.names import split_action
from naas_abi_core.services.triple_store.iam_catalog import user_graph
from rdflib import Graph, URIRef


class PeopleSnapshots:
    """``snapshot`` as each person's graph may say it, its rows indexed once: a platform
    has as many of these graphs as people."""

    def __init__(self, snapshot: IdentitySnapshot) -> None:
        self._snapshot = without_settings(snapshot)
        self._users = {u.id: u for u in snapshot.users}
        self._organizations = {o.id: o for o in snapshot.organizations}
        self._workspaces = {w.id: w for w in snapshot.workspaces}
        self._memberships: dict[str, list] = {}
        self._organization_memberships: dict[str, list] = {}
        for m in snapshot.memberships:
            self._memberships.setdefault(m.user_id, []).append(m)
        for om in snapshot.organization_memberships:
            self._organization_memberships.setdefault(om.user_id, []).append(om)

    def of(self, person: PersonAccess) -> IdentitySnapshot:
        """What the person belongs to, their own memberships of it, and the features they
        can use there."""
        user = self._users[person.user_id]
        memberships = self._memberships.get(user.id, [])
        organization_memberships = self._organization_memberships.get(user.id, [])
        workspaces = [
            self._workspaces[m.workspace_id]
            for m in memberships
            if m.workspace_id in self._workspaces
        ]
        organizations = dict.fromkeys(
            [
                *(m.organization_id for m in organization_memberships),
                *(w.organization_id for w in workspaces if w.organization_id),
            ]
        )
        return replace(
            self._snapshot,
            users=[user],
            organizations=[
                known_owner(self._organizations[o], {user.id})
                for o in organizations
                if o in self._organizations
            ],
            workspaces=[known_owner(w, {user.id}) for w in workspaces],
            memberships=memberships,
            organization_memberships=organization_memberships,
            offers=[
                IdentityOffer(workspace_id=w.id, features=person.features.get(w.id, ()))
                for w in workspaces
            ],
        )


class PersonGraphBuilder(PlatformGraphBuilder):
    def __init__(self, snapshot: IdentitySnapshot, person: PersonAccess):
        super().__init__(snapshot)
        self.person = person

    def vocabulary(self) -> Graph:
        user = self.person.user_id
        allowed: list[tuple[URIRef, Sequence[str]]] = [
            (iris.superadmin_role_iri(user), self.person.platform),
            *(
                (iris.organization_role_iri(organization, user), actions)
                for organization, actions in self.person.organizations.items()
            ),
            *(
                (iris.workspace_role_iri(workspace, user), actions)
                for workspace, actions in self.person.workspaces.items()
            ),
        ]
        for role, actions in allowed:
            for action in actions:
                realized = URIRef(action_iri(*split_action(action)))
                self.graph.add((role, iris.ABI.hasRealization, realized))
        return access_vocabulary(
            (action for _role, actions in allowed for action in actions),
            (key for keys in self.person.features.values() for key in keys),
        )


def person_graph(person: PersonAccess) -> PlatformGraph:
    # Its label says "yours": whoever sees it is that person.
    return PlatformGraph(
        uri=URIRef(user_graph(person.user_id)),
        label="My access",
        description=(
            "Your organizations and workspaces, your role in each, what it allows you and "
            "the features you can use. Only you can read it. Read only, kept by Nexus."
        ),
        person=person,
    )
