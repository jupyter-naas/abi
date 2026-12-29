"""The ``nexus`` action catalog, registered with IAM at startup.

Every Nexus authorization decision is an action of this catalog on a resource
in a container (``<container>/nexus:<type>/<id>``: an organization's or a
workspace's, both containers of this catalog), on a container itself, or at the
platform (``abi:nexus:<type>/<id>``). The built-in roles are generated
from it by level (``naas_abi_core.services.iam.roles``): viewers get ``list``
and ``read``, members ``write``, admins ``admin``. What they leave out is
flagged here: no role holds a feature (``policy_only``), and only owners
delete the workspace or the organization (``owner_only``); the platform
companions of the roles reach what ``PLATFORM_ACCESS`` names.
"""

from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.services.iam.catalog import (
    agents,
    announcements,
    apps,
    branding,
    chat,
    code,
    datasets,
    drives,
    features,
    files,
    knowledge,
    languages,
    office,
    organizations,
    platform,
    realtime,
    search,
    settings,
    tasks,
    users,
    vectors,
    workflows,
    workspaces,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.dsl import NexusAction
from naas_abi_core.services.iam.catalog import (
    NAAS_ABI,
    ActionCatalog,
    PlatformAccess,
    ResourceType,
)

SERVICE = "nexus"
# Raise when the catalog changes; IAM keeps the highest version it has seen.
# 9: published by naas_abi (``publisher``).
# 10: the platform's accounts (``user``: Platform Settings > Users).
# 11: the organization drive (``ListOrgFiles``, ``GetOrgFile``, ``PutOrgFile``, ``DeleteOrgFile``).
# 12: Platform Files (``platform_file``: ``ListPlatformFiles``, ``GetPlatformFile``,
#     ``PutPlatformFile``, ``DeletePlatformFile``) and System Files (``system_file``:
#     ``ListObjectStoreFiles``, ``GetObjectStoreFile``, ``PutObjectStoreFile``,
#     ``DeleteObjectStoreFile``), platform-level, no role's; ``*SystemFile`` deprecated.
# 13: the platform's drives (``drive``: Platform Settings > Drives, ``ListDrives``).
# 14: scoped analytics (``ReadOrganizationAnalytics``, ``ReadWorkspaceAnalytics``,
#     ``ReadAnalyticsConversation`` on ``analytics_conversation``).
# 15: the platform analytics app removed: ``ReadAnalytics``, ``WriteAnalytics`` (and
#     the ``analytics`` singleton) deprecated, authorizing nothing.
# 16: ``builtin.self`` loses ``CreateOrganization`` and the personal ``CreateWorkspace``
#     (no ``self_`` platform access row any more; ``nexus_config.personal_workspaces``
#     gives the latter back as a self grant).
# 17: Owner no longer assigned (#1585): deleting a workspace of an organization is
#     ``DeleteOrganizationWorkspace`` (admin, on the organization: its admins), deleting
#     an organization ``DeletePlatformOrganization`` (on the platform-level
#     ``organization_record``: no role's, the platform admin's); ``DeleteOrganization``
#     deprecated (kept for ``delete_container``, which Nexus calls as ``api``).
# 18: search sources (``search_source``, ``UseSearchSource``): no role's, granted by the
#     level policies and bounded by each workspace's offer; ``SetSearchScope`` deprecated.
# 19: ontology files (``ontology_file``, ``UseOntology``): no role's, granted by the
#     level policies and bounded by each workspace's offer (``OfferOntologies``).
# 20: ``PutOrgFile`` and ``DeleteOrgFile`` are ``write``, not ``admin``: an organization's
#     members write Organization Files, and a workspace's offer that gives them
#     (``GivenOrgFiles``) lets its Members write them, its Viewers read them.
# 21: the organization is ``no_membership_roles``: a built-in role attached at
#     ``${my workspaces}`` gives nothing at an organization ("<O> people" holds
#     "Organization view"; its admins their roles attached at it).
# 22: chat models (``model``, ``UseModel``): no role's, granted by the level policies
#     that chat and bounded by each workspace's offer (``OfferModels``).
# 23: dataset writes from a workspace (``dataset_table``: ``CreateDatasetTable``,
#     ``WriteDatasetTable``, ``DropDatasetTable``), admin: its owners and admins.
# 24: vector collections (``vector_collection``, platform-level: ``ListVectorCollections``,
#     ``GetVectorCollection``, ``ListCollectionVectors``, ``SearchVectorCollection``,
#     ``DeleteVectorCollection``) and their writes from a workspace (``vector_collection_write``:
#     ``CreateVectorCollection``, ``DeleteCollectionVectors``, ``SetVectorCollectionModel``,
#     admin).
# 25: the platform's colors (``platform_branding``, platform-level: ``UpdatePlatformColors``,
#     Platform Settings > General), no role's.
# 26: the ABI server routes removed (#1458): ``abi_server`` and ``ListAbiServers``,
#     ``GetAbiServer``, ``CreateAbiServer``, ``UpdateAbiServer``, ``DeleteAbiServer``
#     deprecated, authorizing nothing.
# 27: no role reaches a dataset namespace or a vector collection by itself (#1935): the
#     platform companions reach ``dataset/-`` and ``vector_collection/-`` alone (a
#     workspace's own, decided in it); the others are given by its offer (``GivenDatasets``,
#     ``GivenVectors``) or shared by the deployment.
# 28: the web app's languages and texts (``platform_languages``, platform-level:
#     ``UpdatePlatformLanguages``, Platform Settings > Language), no role's.
# 29: a workspace's ontologies maintained (#2199): ``UpdateOntologyEntity``,
#     ``UpdateOntology`` and ``DeleteOntology``, ``write`` (its members).
# 30: a workspace's ontologies versioned (#2200): ``ListOntologyVersions`` and
#     ``GetOntologyVersion``, ``read``; ``RestoreOntologyVersion``, ``write``.
# 31: announcements (#2366): ``ManagePlatformAnnouncements`` (``platform_announcements``,
#     platform-level, no role's), ``ManageOrganizationAnnouncements`` and
#     ``ManageWorkspaceAnnouncements`` (admin, on the container).
VERSION = 31

_MODULES = (
    organizations,
    workspaces,
    features,
    chat,
    agents,
    files,
    datasets,
    vectors,
    search,
    office,
    knowledge,
    apps,
    workflows,
    code,
    tasks,
    settings,
    platform,
    users,
    drives,
    branding,
    languages,
    announcements,
    realtime,
)

RESOURCE_TYPES: tuple[ResourceType, ...] = tuple(t for module in _MODULES for t in module.TYPES)
NEXUS_ACTIONS: tuple[NexusAction, ...] = tuple(a for module in _MODULES for a in module.ACTIONS)
PLATFORM_ACCESS: tuple[PlatformAccess, ...] = tuple(
    row for module in _MODULES for row in getattr(module, "PLATFORM_ACCESS", ())
)

NEXUS_CATALOG = ActionCatalog(
    service=SERVICE,
    version=VERSION,
    resource_types=RESOURCE_TYPES,
    actions=tuple(a.spec for a in NEXUS_ACTIONS),
    platform_access=PLATFORM_ACCESS,
    # naas_abi publishes it (core ``services/iam/AGENTS.md``, "Publishers and listing").
    publisher=NAAS_ABI,
)

# action name -> the feature whose UseFeature it also needs.
FEATURE_OF: dict[str, str] = {
    a.spec.name: a.feature for a in NEXUS_ACTIONS if a.feature is not None
}
# action name -> its (single) resource type.
TYPE_OF: dict[str, str] = {a.spec.name: a.spec.resource_types[0] for a in NEXUS_ACTIONS}
LEVEL_OF: dict[str, str] = {a.spec.name: a.spec.level for a in NEXUS_ACTIONS}
TYPES_BY_NAME: dict[str, ResourceType] = {t.name: t for t in RESOURCE_TYPES}

__all__ = [
    "FEATURE_OF",
    "LEVEL_OF",
    "NEXUS_CATALOG",
    "SERVICE",
    "TYPES_BY_NAME",
    "TYPE_OF",
    "VERSION",
]
