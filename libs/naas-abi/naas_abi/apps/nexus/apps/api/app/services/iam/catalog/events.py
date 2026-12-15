"""The event types the ``nexus`` actions name in ``ActionSpec.events`` (#1863, #1868).

Each names the action back with ``abi:realizesAction`` in its ontology, and
``iam/action_types_test.py`` keeps both equal:

* Nexus's identity and access events (``identity``: ``nexus:CreateWorkspace``...),
  published from the ORM changes Nexus commits (``services/identity_events``);
  their links are in ``identity_events/ontologies/modules/IdentityEventOntology.ttl``.
* Nexus's own administration changes (``abi:AdminChange`` subclasses): the
  settings' ``ConfigurationChange``, an organization's ``DomainChange``.
* ``AppProjectSubmitted``, an app project pushed for review.
* The engine's event types a nexus action's call records (S4's rule relaxed in S6):
  object storage's ``ObjectPut`` / ``ObjectDeleted``, the vector store's
  ``CollectionEnsured`` / ``CollectionDeleted`` / ``DocumentsDeleted``, IAM's
  ``PolicyChange`` and ``GroupMembershipChange``; their links to the nexus actions
  are in ``iam/ontologies/modules/NexusActionEventOntology.ttl``.
"""

from __future__ import annotations

from naas_abi_core.services.iam.catalog import event_types

ABI = "http://ontology.naas.ai/abi/"
NEXUS = "http://ontology.naas.ai/nexus/"


def identity(*names: str) -> tuple[str, ...]:
    """Nexus's identity and access event types (``nexus:<name>``)."""
    return event_types(NEXUS, *names)


# Nexus's own records.
CONFIGURATION_CHANGE = event_types(f"{ABI}settings/", "ConfigurationChange")
DOMAIN_CHANGE = event_types(f"{ABI}organization/", "DomainChange")
APP_PROJECT_SUBMITTED = event_types(f"{ABI}apps/", "AppProjectSubmitted")

# The engine's, recorded by the call a nexus action authorizes.
OBJECT_PUT = event_types(f"{ABI}object_storage/", "ObjectPut")
OBJECT_DELETED = event_types(f"{ABI}object_storage/", "ObjectDeleted")
COLLECTION_ENSURED = event_types(f"{ABI}vector_store/", "CollectionEnsured")
COLLECTION_DELETED = event_types(f"{ABI}vector_store/", "CollectionDeleted")
DOCUMENTS_DELETED = event_types(f"{ABI}vector_store/", "DocumentsDeleted")
POLICY_CHANGE = event_types(f"{ABI}iam/", "PolicyChange")
GROUP_MEMBERSHIP_CHANGE = event_types(f"{ABI}iam/", "GroupMembershipChange")
