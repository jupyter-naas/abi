from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary import graph_iam
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    _as_api,
    deployment_known,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.model_sets import may_chat_with
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    org_container,
    workspace_container,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.user_features import user_feature_flags
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    EVERY_MODEL,
    WHOLE_MODULE,
    Known,
    usable_ids,
    usable_items,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.port import (
    AccessSource,
    HeldAccess,
    IdentityOffer,
    IdentitySnapshot,
    PersonAccess,
    PersonAccessPort,
)
from naas_abi_core.engine.call_context import use_call_context
from naas_abi_core.services.iam.IAMPorts import (
    ActionOrigin,
    GrantableAction,
    IAMNotFoundError,
)
from naas_abi_core.services.iam.names import PLATFORM
from starlette.concurrency import run_in_threadpool

QUERY = "triple_store:Query"


class PersonAccessSecondaryAdapterIam(PersonAccessPort):
    """What IAM allows each person where they hold a role: their effective actions there
    and where they come from (``IIAMService.effective_actions``), asked as Nexus; of what
    each workspace offers, what those let them use; and the features the pages show them
    (``user_feature_flags``), the models they may chat with and the given graphs they may
    read, asked as them."""

    async def access(self, snapshot: IdentitySnapshot) -> list[PersonAccess]:
        # To name, of what is offered whole, what someone may use in part.
        known = await deployment_known() if any(map(_offers_whole, snapshot.offers)) else Known()
        people = await run_in_threadpool(
            lambda: _as_api(lambda iam: _Reading(iam, snapshot, known).all())
        )
        organization_of = {w.id: w.organization_id for w in snapshot.workspaces}
        enabled = snapshot.platform.enabled_features if snapshot.platform is not None else []
        found = []
        for person in people:
            asked = [(organization_of[w], w) for w in person.workspaces]
            flags = (
                (await user_feature_flags(person.user_id, asked, enabled) or {}) if asked else {}
            )
            usable = tuple(
                replace(
                    offer,
                    features=tuple(
                        sorted(k for k, on in flags.get(offer.workspace_id, {}).items() if on)
                    ),
                )
                for offer in person.usable
            )
            found.append(replace(person, usable=usable))
        return found


def _offers_whole(offer: IdentityOffer) -> bool:
    return EVERY_MODEL in offer.models or any(
        name == WHOLE_MODULE for _module, name in (*offer.agents, *offer.apps)
    )


class _Reading:
    """One reading of everyone's access, as Nexus: what many share is asked once."""

    def __init__(self, iam: Any, snapshot: IdentitySnapshot, known: Known) -> None:
        self.iam = iam
        self.snapshot = snapshot
        self.organization_of = {w.id: w.organization_id for w in snapshot.workspaces}
        self.offers = {o.workspace_id: o for o in snapshot.offers}
        self.models = known.models or frozenset()
        self.items = known.items or {}
        self.names: dict[str, str] = {}

    def all(self) -> list[PersonAccess]:
        workspaces: dict[str, set[str]] = {}
        for m in self.snapshot.memberships:
            if m.workspace_id in self.organization_of:
                workspaces.setdefault(m.user_id, set()).add(m.workspace_id)
        organizations: dict[str, set[str]] = {}
        for om in self.snapshot.organization_memberships:
            # With no role there, only linked to it through one of its workspaces.
            if om.role is not None:
                organizations.setdefault(om.user_id, set()).add(om.organization_id)
        found = []
        for user in self.snapshot.users:
            record = self.iam.resolve_user(user.id)
            if record is None or record.kind != "user":
                continue
            held = {
                w: self.held(workspace_container(self.organization_of[w], w), record.id)
                for w in sorted(workspaces.get(user.id, ()))
            }
            found.append(
                PersonAccess(
                    user_id=user.id,
                    workspaces={w: self.said(actions) for w, actions in held.items()},
                    organizations={
                        o: self.said(self.held(org_container(o), record.id))
                        for o in sorted(organizations.get(user.id, ()))
                    },
                    platform=(
                        self.said(self.held(PLATFORM, record.id))
                        if user.is_superadmin
                        else HeldAccess()
                    ),
                    usable=self.usable(user.id, record.id, held),
                )
            )
        return found

    def held(self, scope: str, principal_id: str) -> dict[str, GrantableAction]:
        catalogs = self.iam.effective_actions(scope, principal_id=principal_id, origins=True)
        return {a.action: a for c in catalogs for a in c.actions}

    def said(self, held: Mapping[str, GrantableAction]) -> HeldAccess:
        by: dict[ActionOrigin, list[str]] = {}
        for name in sorted(held):
            for origin in held[name].origins:
                by.setdefault(origin, []).append(name)
        return HeldAccess(
            # An engine that does not say (None) says no less than the action is allowed.
            everywhere=tuple(sorted(a for a, h in held.items() if h.everywhere is not False)),
            on_some=tuple(sorted(a for a, h in held.items() if h.everywhere is False)),
            sources=tuple(
                AccessSource(
                    policy_id=origin.policy_id,
                    policy=self.name(origin.policy_id, self.iam.get_policy),
                    group_id=origin.group_id,
                    group=(
                        self.name(origin.group_id, self.iam.get_group)
                        if origin.group_id is not None
                        else ""
                    ),
                    actions=tuple(actions),
                )
                for origin, actions in sorted(
                    by.items(), key=lambda o: (o[0].policy_id, o[0].group_id or "")
                )
            ),
        )

    def name(self, id: str, read: Any) -> str:
        """A policy's or a group's; a built-in policy goes by its id, as in the other
        graphs."""
        if id.startswith("builtin."):
            return id
        if id not in self.names:
            try:
                self.names[id] = read(id).name or id
            except IAMNotFoundError:  # deleted since it was read
                return id
        return self.names[id]

    def usable(
        self,
        user_id: str,
        principal_id: str,
        held: Mapping[str, Mapping[str, GrantableAction]],
    ) -> tuple[IdentityOffer, ...]:
        """Of what each workspace offers, what the person may use there; its features are
        ``access``'s to say."""
        offers = {w: self.offers.get(w) or IdentityOffer(workspace_id=w) for w in held}
        models = {
            w: usable_ids("models", o.models, held[w], self.models) for w, o in offers.items()
        }
        with use_call_context(AUTHZ.context(user_id)):
            chat, others = (
                may_chat_with(self.iam, self.models.union(*models.values()))
                if any(models.values())
                else (frozenset(), False)
            )
            graphs = graph_iam.allowed(
                "Query", {g for o in offers.values() for g in o.graphs}, user=user_id
            )
        every_graph = {
            organization
            for organization in {
                self.organization_of[w] for w, o in offers.items() if o.every_graph
            }
            if _on_everything(self.held(org_container(organization), principal_id).get(QUERY))
        }

        def chattable(offered: frozenset[str]) -> frozenset[str]:
            # "Every model" for who may chat with each, those to come included.
            if EVERY_MODEL not in offered:
                return offered & chat
            return offered if others and self.models <= chat else self.models & chat

        def items(kind: str, w: str, offered: Iterable[tuple[str, str]]) -> tuple:
            known = self.items.get(kind, frozenset())
            return tuple(sorted(usable_items(kind, offered, held[w], known)))

        return tuple(
            replace(
                o,
                agents=items("agents", w, o.agents),
                apps=items("apps", w, o.apps),
                ontologies=tuple(sorted(usable_ids("ontologies", o.ontologies, held[w]))),
                models=tuple(sorted(chattable(models[w]))),
                graphs=tuple(g for g in o.graphs if g in graphs),
                every_graph=o.every_graph and self.organization_of[w] in every_graph,
                own_graphs=_on_everything(held[w].get(QUERY)),
            )
            for w, o in offers.items()
        )


def _on_everything(held: GrantableAction | None) -> bool:
    return held is not None and held.everywhere is True
