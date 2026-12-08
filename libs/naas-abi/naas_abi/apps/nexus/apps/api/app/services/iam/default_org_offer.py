"""The offer a new organization starts with: "Default organization access" (ADR
``20261208_default_organization_offer``).

A new organization's "<O> access" used to offer nothing until a platform admin widened it,
organization by organization. The platform now keeps a template: "Default organization
access", a policy the platform owns, attached to nobody and the parent of nothing, in the
offer's form (``workspace_offer``): features, modules, and the dataset namespaces and vector
collections it closes (written within ``${scope}``, so they close the new organization's). It is made once, at the first start that finds none,
offering nothing: nothing changes on deploy. The platform admin edits it in Platform
settings › Access (Features, Modules, Datasets, Vectors: New organizations), with the pages
that edit an organization's offer.

A new organization's "<O> access" is a **copy** of it, made once (``document_for``): never
its child, so a later change of the template changes no organization made before, and an
organization's admins keep editing their own offer alone. One created from another
organization (``offer_from``) copies that organization's "<O> access" instead, re-scoped:
what named the source organization names the new one.
"""

from __future__ import annotations

from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import nothing_document
from naas_abi.apps.nexus.apps.api.app.services.iam.names import PLATFORM
from naas_abi.apps.nexus.apps.api.app.services.iam.platform_offer import platform_policies
from naas_abi_core import logger
from naas_abi_core.services.iam.names import rebased_json

NAME = "Default organization access"
DESCRIPTION = (
    "What a new organization offers when it is made: copied into its own access policy, "
    "once, never linked to it. Changed in Platform settings › Access › New organizations."
)


def find(iam: Any) -> Any | None:
    """ "Default organization access": the platform's own policy of that name and
    description (an organization named "Default organization" has an access policy of
    the same name, but not this description), not managed by IAM."""
    for policy in platform_policies(iam):
        if (
            policy.name == NAME
            and policy.description == DESCRIPTION
            and not policy.managed
            and policy.owner_scope == PLATFORM
        ):
            return policy
    return None


def ensure(iam: Any) -> str:
    """ "Default organization access", offering nothing, when there is none yet; what it
    offers is kept otherwise. Its id. As ``api``."""
    policy = find(iam)
    if policy is not None:
        return str(policy.id)
    made = iam.create_policy(NAME, nothing_document(), description=DESCRIPTION)
    logger.info("Default organization access made, offering nothing")
    return str(made.id)


def policy_id(iam: Any) -> str | None:
    """Its id; None while there is none. As ``api``."""
    policy = find(iam)
    return str(policy.id) if policy is not None else None


def document_for(
    iam: Any, container: str, *, source: tuple[str, str] | None = None
) -> dict[str, Any]:
    """The document of a new organization's "<O> access" (``container``, the new
    organization's): a copy of ``source`` (``(its container, its access policy's id)``:
    another organization's offer), re-scoped to ``container``; else a copy of "Default
    organization access"; else nothing. As ``api``."""
    if source is not None:
        source_container, source_id = source
        document = iam.get_policy(source_id).document.to_dict()
        return rebased_json(document, source_container, container)
    template = find(iam)
    if template is None:
        return nothing_document()
    return template.document.to_dict()


__all__ = ["DESCRIPTION", "NAME", "document_for", "ensure", "find", "policy_id"]
