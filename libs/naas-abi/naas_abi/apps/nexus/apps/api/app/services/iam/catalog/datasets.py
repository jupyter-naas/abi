"""Datasets: ``dataset/<namespace>/<name>`` (the engine's dataset service holds them).

The dataset service is global: a namespace belongs to no workspace, so the type is
platform-level (``abi:nexus:dataset/...``). The workspace a request names only
carries the ``datasets`` feature and the caller's membership; the roles' platform
companions reach the namespaces (``PLATFORM_ACCESS``), and a policy that denies
``dataset/<namespace>`` hides it from every workspace.

Changing a table from a workspace (create from CSV, upload, replace, drop) is
``dataset_table/<namespace>/<name>``, placed in the workspace: ``admin``, so its
owners and admins alone. The kernel still decides the write on the dataset itself
(``dataset:Create``, ``Write``, ``Drop``): a namespace the deployment shares stays
read-only to every workspace.
"""

from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.dsl import action, rtype
from naas_abi_core.services.iam.catalog import PlatformAccess

TYPES = (
    rtype("dataset", id="path", platform=True),
    rtype(
        "dataset_table",
        id="path",
        description="A dataset table as a workspace changes it: create, upload, drop.",
    ),
)

ACTIONS = (
    action("ListDatasets", "list", "dataset", feature="datasets"),
    action("GetDataset", "read", "dataset", feature="datasets"),
    action("PreviewDataset", "read", "dataset", feature="datasets"),
    # Read-only SQL over a namespace: ``dataset/<namespace>``.
    action("QueryDataset", "read", "dataset", feature="datasets"),
    # Writes from a workspace: its owners and admins.
    action("CreateDatasetTable", "admin", "dataset_table", feature="datasets"),
    action("WriteDatasetTable", "admin", "dataset_table", feature="datasets"),
    action("DropDatasetTable", "admin", "dataset_table", feature="datasets"),
)

# Every workspace viewer and member may ask for the platform's datasets (nothing links
# a namespace to a workspace, and Nexus only reads them); the kernel answers with the
# namespaces the deployment shares (``shared_dataset_namespaces``) and no other.
PLATFORM_ACCESS = (
    PlatformAccess(
        ("dataset/*",),
        viewer=("ListDatasets", "GetDataset", "PreviewDataset", "QueryDataset"),
    ),
)
