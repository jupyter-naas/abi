"""Datasets: ``dataset/<namespace>/<name>`` (the engine's dataset service holds them).

The dataset service is global, so the type is platform-level (``abi:nexus:dataset/...``).
The workspace a request names carries the ``datasets`` feature and the caller's
membership. No role reaches a namespace by itself (#1935): a workspace's people read the
namespaces its offer gives (``GivenDatasets``, ``iam/given_datasets.py``) and those the
deployment shares (``shared_dataset_namespaces``, a platform grant), and Nexus decides its
own namespaces (placed in it, or declared its) on ``dataset/-``, "the workspace's own",
which every role's platform companions reach (``PLATFORM_ACCESS``). A policy that denies
``dataset/<namespace>`` hides a given or shared namespace from every workspace.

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

# ``dataset/-``: no namespace (a namespace is an identifier) but "the workspace's own":
# what a listing and a workspace's own namespaces are decided on, in the workspace the
# request names (its feature and the caller's membership). Every other namespace is
# given by an offer or shared by the deployment, never reached by a role (#1935).
OWN = "-"
PLATFORM_ACCESS = (
    PlatformAccess(
        (f"dataset/{OWN}",),
        viewer=("ListDatasets", "GetDataset", "PreviewDataset", "QueryDataset"),
    ),
)
