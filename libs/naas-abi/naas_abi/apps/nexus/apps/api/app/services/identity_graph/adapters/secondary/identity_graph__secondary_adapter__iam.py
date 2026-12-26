from __future__ import annotations

import logging
from collections.abc import Sequence
from functools import cache
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary import graph_iam
from naas_abi.apps.nexus.apps.api.app.services.iam import given_graphs
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CONTAINER_DEFAULTS,
    _as_api,
    _pages,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    org_container,
    workspace_container,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.port import (
    PlatformGraph,
    PlatformGraphAccessPort,
)
from naas_abi_core.services.iam.names import PLATFORM
from naas_abi_core.services.iam.policy import POLICY_VERSION, Statement
from naas_abi_core.services.triple_store.iam_catalog import SERVICE
from rdflib import URIRef
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger(__name__)

# The statement that names a graph for its admins: what finds the policy again.
SID = "ReadPlatformGraph"


def _containers(graph: PlatformGraph) -> list[str]:
    """Whose admins read ``graph``: its organization's, and its workspace's."""
    organization, workspace = graph.organization_id, graph.workspace_id
    found = [org_container(organization)] if organization is not None else []
    if workspace is not None:
        found.append(workspace_container(organization, workspace))
    return found


def _resource(graph: PlatformGraph) -> str:
    return graph_iam.graph_name(str(graph.uri), container=PLATFORM)


def _document(graph: PlatformGraph) -> dict[str, Any]:
    statement = Statement(
        effect="Allow",
        actions=tuple(given_graphs.READ_ACTIONS),
        resources=(_resource(graph),),
        sid=SID,
    )
    return {"version": POLICY_VERSION, "statements": [statement.to_dict()]}


class PlatformGraphAccessSecondaryAdapterIam(PlatformGraphAccessPort):
    """The platform's graphs are placed nowhere, so they are the platform's: its
    administrators read them, no role does. The admins of an organization (the members of
    "<O> admins") read its graph and those of its workspaces, and a workspace's admins its
    own, by a policy of the platform naming that one graph, attached to each of them: IAM
    attaches nothing of the platform to a group of an organization or a workspace, whose
    own policies stop there.

    A graph is not placed in what it is about: "read all graphs" of the workspaces would
    then open it to their members."""

    async def foreign(self, graph_uris: Sequence[URIRef]) -> set[URIRef]:
        def read(iam: Any) -> set[URIRef]:
            return {
                uri
                for uri in graph_uris
                if iam.resolve_placement(SERVICE, graph_iam.graph_id(str(uri))) != PLATFORM
            }

        return await run_in_threadpool(lambda: _as_api(read))

    async def allow(self, graphs: Sequence[PlatformGraph]) -> None:
        admins: dict[str, tuple[PlatformGraph, list[str]]] = {}
        group_of: dict[str, str] = {}
        for container in dict.fromkeys(c for graph in graphs for c in _containers(graph)):
            record = await CONTAINER_DEFAULTS.record_of(container)
            if record is not None and record.admins_group_id:
                group_of[container] = record.admins_group_id
            else:
                logger.warning("No admins group for %s yet", container)
        for graph in graphs:
            groups = [group_of[c] for c in _containers(graph) if c in group_of]
            if groups:
                admins[_resource(graph)] = (graph, groups)
        await run_in_threadpool(lambda: _as_api(lambda iam: self._attach(iam, admins)))

    @staticmethod
    def _attach(iam: Any, admins: dict[str, tuple[PlatformGraph, list[str]]]) -> None:
        # An organization's admins read as many graphs as it has workspaces.
        members = cache(lambda group: frozenset(iam.list_group_members(group)))
        made: dict[str, Any] = {}
        for policy in _pages(iam.list_policies):
            statements = policy.document.statements
            if policy.managed or len(statements) != 1 or statements[0].sid != SID:
                continue
            resource = statements[0].resources[0]
            if resource in admins and resource not in made:
                made[resource] = policy
                continue
            for attachment in iam.list_attachments(policy_id=policy.id):
                iam.detach_policy(policy.id, attachment.principal_id, attachment.scope)
            iam.delete_policy(policy.id)
        for resource, (graph, groups) in admins.items():
            name = f"{graph.label} knowledge graph"
            description = f"The admins of {graph.label} read the graph about it."
            policy = made.get(resource)
            if policy is None:
                policy = iam.create_policy(name, _document(graph), description=description)
            elif policy.name != name:
                iam.update_policy(
                    policy.id,
                    expected_revision=policy.revision,
                    name=name,
                    description=description,
                )
            wanted = {principal for group in groups for principal in members(group)}
            held = {a.principal_id for a in iam.list_attachments(policy_id=policy.id)}
            for principal in sorted(held - wanted):
                iam.detach_policy(policy.id, principal)
            for principal in sorted(wanted - held):
                iam.attach_policy(policy.id, principal)
