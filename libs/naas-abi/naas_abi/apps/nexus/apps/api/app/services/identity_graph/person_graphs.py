"""The graph of one person (#2236): who they are on the platform, each organization and
workspace they belong to, their role in each, the actions it allows them there and the
features they can use. One graph for the whole platform, read by that person alone: IAM
seals it to them (core ``triple_store/iam_catalog.SEALS``).

Said with the terms of the other platform graphs (``platform_graphs``):

- the permissions, from the role the person bears in a workspace, an organization or the
  platform, by ``abi:grantsPermission``, as a built-in policy is linked to its own, and to
  their services by ``abi:opensService``. They are the ones IAM allows *this* person there
  (``PersonAccess``): their role's, less what a Deny or the workspace's offer takes away,
  plus what another policy or a group gives. One allowed on some things only (one graph,
  one's own conversations) is said by ``abi:grantsPermissionOnSome`` instead: which ones is
  not said, but for what a workspace offers;
- where they come from (#2347): the role ``abi:isGrantedBy`` each policy that gives it
  something there, which ``abi:grantsPermission`` what it gives, and ``abi:isGrantedThrough``
  each group that brings one, which ``abi:holdsPolicy`` it;
- the features, agents, apps, ontologies, models and graphs, from the workspace, as its own
  graph says them: the ones the person can use there, where that graph says all it offers.
  The workspace's own graphs are one individual, for whoever reads them all: naming each
  would write the graph of every member again when one is made.

No one else is named."""

from __future__ import annotations

from dataclasses import replace

from naas_abi.apps.nexus.apps.api.app.services.identity_graph import iris
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.platform_graphs import (
    PlatformGraphBuilder,
    known_owner,
    without_settings,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.platform_vocabulary import (
    describe_access,
    describe_group,
    describe_policy,
    grant,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.port import (
    HeldAccess,
    IdentitySnapshot,
    PersonAccess,
    PlatformGraph,
)
from naas_abi_core.services.triple_store.iam_catalog import user_graph
from rdflib import URIRef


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
        """What the person belongs to, their own memberships of it, and what they can use
        there."""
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
            offers=list(person.usable),
        )


class PersonGraphBuilder(PlatformGraphBuilder):
    def __init__(self, snapshot: IdentitySnapshot, person: PersonAccess):
        super().__init__(snapshot)
        self.person = person

    def vocabulary(self) -> None:
        user = self.person.user_id
        allowed: list[tuple[URIRef, HeldAccess]] = [
            (iris.superadmin_role_iri(user), self.person.platform),
            *(
                (iris.organization_role_iri(organization, user), held)
                for organization, held in self.person.organizations.items()
            ),
            *(
                (iris.workspace_role_iri(workspace, user), held)
                for workspace, held in self.person.workspaces.items()
            ),
        ]
        for role, held in allowed:
            grant(self.graph, role, held.actions)
            grant(self.graph, role, held.on_some, iris.ABI.grantsPermissionOnSome)
            self.sources(role, held)
        describe_access(
            self.graph,
            (action for _role, held in allowed for action in held.every_action),
            (key for offer in self.person.usable for key in offer.features),
        )

    def sources(self, role: URIRef, held: HeldAccess) -> None:
        """The policies ``held`` comes from, and the groups that bring them."""
        for source in held.sources:
            policy = describe_policy(self.graph, source.policy_id, source.policy)
            self.graph.add((role, iris.ABI.isGrantedBy, policy))
            grant(self.graph, policy, source.actions)
            if source.group_id is not None:
                group = describe_group(self.graph, source.group_id, source.group or "")
                self.graph.add((role, iris.ABI.isGrantedThrough, group))
                self.graph.add((group, iris.ABI.holdsPolicy, policy))


def person_graph(person: PersonAccess) -> PlatformGraph:
    # Its label says "yours": whoever sees it is that person.
    return PlatformGraph(
        uri=URIRef(user_graph(person.user_id)),
        label="My access",
        description=(
            "Your organizations and workspaces, your role in each, what it allows you, where "
            "that comes from and what you can use. Only you can read it. Read only, kept by "
            "Nexus."
        ),
        person=person,
    )
