"""The dataset namespaces a workspace is given, and what it closes of them: the Datasets
part of its offer (ADR ``20261125_offer_gives_outside_resources``, "Datasets", amended by
#1935).

A dataset namespace is platform-wide (``abi:nexus:dataset/<namespace>``). A workspace W
uses (``datasets/access.py``):

* its own namespaces: placed in W (the kernel's placement of ``dataset:namespace/<ns>``,
  as a table created from W places a new namespace), or declared W's by the deployment
  (``dataset_namespaces``); a person's own namespaces are that person's alone;
* the namespaces the deployment shares (``shared_dataset_namespaces``);
* the namespaces (or single datasets) its offer "<W> access" **gives**;

less what "<W> access", or its organization's "<O> access", closes. Nothing else: a
namespace a module writes after the deploy is visible nowhere until it is placed or given.

| Section | Effect | Actions | Resources |
|---|---|---|---|
| ``GivenDatasets`` (parts ``GivenDatasets2``...) | Allow | ``ListDatasets``, ``GetDataset``, ``PreviewDataset``, ``QueryDataset`` | a namespace given whole: ``abi:nexus:dataset/<namespace>`` and ``abi:nexus:dataset/<namespace>/*``; one dataset: ``abi:nexus:dataset/<namespace>`` and ``abi:nexus:dataset/<namespace>/<name>`` |
| ``GivenDatasetData`` (parts) | Allow | the dataset service's reads (``dataset:List``, ``Describe``, ``History``, ``Stats``, ``NamespaceVersion``, ``Query``, ``QueryStream``) | the kernel's names of the same: ``abi:dataset:namespace/<namespace>`` and ``abi:dataset:dataset/<namespace>/*`` (or ``/<name>``) |
| ``OfferDatasetsDeny`` (parts ``OfferDatasetsDeny2``...) | Deny | the same | ``${scope}/nexus:dataset/<namespace>``: a namespace the workspace does not use (a shared one); ``${scope}/nexus:dataset/<namespace>/<name>``: one dataset of a namespace it uses |

The given section is an Allow on absolute names: IAM gives it to W's people while they
belong to W, within their level (core "Given statements"), and whoever writes it must hold
it (only the platform admin gives a platform namespace); a workspace admin removes one. IAM
decides a dataset on its platform name whatever the workspace a request names, so Nexus
keeps each workspace to its own part: ``datasets/access.py`` reads the offer of the
workspace (given) and of its organization (closed). Pure: no IAM, no database.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any
from urllib.parse import unquote

from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    SERVICE,
    nexus_resource,
    scoped_resource,
    statement_parts,
)
from naas_abi_core.services.iam.names import resource_name

GIVEN_SID = "GivenDatasets"
# The kernel half of what is given: the dataset service decides every read as the caller.
DATA_SID = "GivenDatasetData"
DENY_SID = "OfferDatasetsDeny"
SIDS = (GIVEN_SID, DATA_SID, DENY_SID)
GIVEN_SIDS = frozenset({GIVEN_SID})
DENY_SIDS = frozenset({DENY_SID})
# What a closed namespace takes away: everything Nexus does with a dataset.
ACTIONS = (
    f"{SERVICE}:ListDatasets",
    f"{SERVICE}:GetDataset",
    f"{SERVICE}:PreviewDataset",
    f"{SERVICE}:QueryDataset",
)
# The ``Offer`` fields: what is given and what is closed, each a namespace (``hr``) or one
# of its datasets (``hr/pay``), as Settings › Datasets gives a namespace whole or dataset by
# dataset.
FIELDS = ("datasets", "datasets_closed")

_PREFIX = "${scope}/" + f"{SERVICE}:dataset/"
_GIVEN_PREFIX = nexus_resource("dataset", id="-")[: -len("-")]
# As the dataset service accepts them (``DatasetsService._require_identifier``).
MAX_NAMESPACE_LENGTH = 128


def valid_namespace(namespace: str) -> bool:
    """A namespace a closure may name: no path, no wildcard, no blank."""
    return (
        bool(namespace)
        and namespace == namespace.strip()
        and len(namespace) <= MAX_NAMESPACE_LENGTH
        and not any(c in namespace for c in "/*?")
    )


def split_entry(entry: str) -> tuple[str, str | None]:
    """A closure's namespace and dataset: ``("hr", "pay")`` for ``hr/pay``, ``("hr", None)``."""
    namespace, _, name = entry.partition("/")
    return namespace, (name or None) if "/" in entry else None


def split_entries(
    entries: Iterable[str],
) -> tuple[frozenset[str], frozenset[tuple[str, str]]]:
    """``entries`` (namespaces, or ``ns/name``) in lower case: the whole namespaces, and the
    single datasets as ``(namespace, name)``."""
    namespaces: set[str] = set()
    datasets: set[tuple[str, str]] = set()
    for entry in entries:
        namespace, name = split_entry(entry)
        if name is None:
            namespaces.add(namespace.lower())
        else:
            datasets.add((namespace.lower(), name.lower()))
    return frozenset(namespaces), frozenset(datasets)


def valid_entry(entry: str) -> bool:
    """A closure: a namespace, or a namespace and one of its datasets (``hr/pay``)."""
    if entry.count("/") > 1:
        return False
    namespace, name = split_entry(entry)
    if "/" in entry and name is None:
        return False
    return valid_namespace(namespace) and (name is None or valid_namespace(name))


def closed_name(entry: str) -> str:
    """A namespace (or one of its datasets) the workspace closes, as its offer names it."""
    namespace, name = split_entry(entry)
    return scoped_resource("dataset", namespace if name is None else [namespace, name])


def namespace_of(name: str) -> str | None:
    """The namespace a closed name stands for; None for any other name."""
    if not name.startswith(_PREFIX):
        return None
    namespace = unquote(name[len(_PREFIX) :])
    return namespace if valid_namespace(namespace) else None


# What the kernel half gives: the dataset service's reads of a given namespace.
DATA_ACTIONS = (
    "dataset:List",
    "dataset:Describe",
    "dataset:History",
    "dataset:Stats",
    "dataset:NamespaceVersion",
    "dataset:Query",
    "dataset:QueryStream",
)


def given_names(entry: str) -> list[str]:
    """What giving ``entry`` names: the namespace, and every dataset in it (``hr``) or the
    one dataset (``hr/pay``). Nexus checks an action on a dataset and on its namespace, so
    a dataset given alone names its namespace too (which lists no other of its datasets)."""
    namespace, name = split_entry(entry)
    own = nexus_resource("dataset", id=[namespace])
    return [own, f"{own}/*" if name is None else nexus_resource("dataset", id=[namespace, name])]


def data_names(entry: str) -> list[str]:
    """The kernel's names of what giving ``entry`` names (a platform namespace): the
    namespace, and every dataset in it or the one dataset."""
    namespace, name = split_entry(entry)
    datasets = resource_name("dataset", "dataset", [namespace], kind="path")
    return [
        resource_name("dataset", "namespace", [namespace], kind="path"),
        f"{datasets}/*"
        if name is None
        else resource_name("dataset", "dataset", [namespace, name], kind="path"),
    ]


def given_of(resources: Iterable[str]) -> set[str]:
    """The entries a given section names: ``hr`` for ``.../hr/*``, ``hr/pay`` for
    ``.../hr/pay``; a namespace's own name alone gives nothing (it comes with them)."""
    found: set[str] = set()
    for resource in resources:
        if not resource.startswith(_GIVEN_PREFIX):
            continue
        parts = [unquote(part) for part in resource[len(_GIVEN_PREFIX) :].split("/")]
        if len(parts) != 2 or not valid_namespace(parts[0]):
            continue
        if parts[1] == "*":
            found.add(parts[0])
        elif valid_namespace(parts[1]):
            found.add("/".join(parts))
    return found


def statements(given: Iterable[str] = (), closed: Iterable[str] = ()) -> list[dict[str, Any]]:
    """The Datasets sections of an offer: the given Allow (Nexus's names, then the
    kernel's), then the Deny naming each closed namespace or dataset, each in parts past
    ``MAX_PATTERNS`` names."""
    names = sorted({name for entry in set(given) for name in given_names(entry)})
    data = sorted({name for entry in set(given) for name in data_names(entry)})
    resources = [closed_name(ns) for ns in sorted(set(closed))]
    return [
        *statement_parts(GIVEN_SID, "Allow", ACTIONS, names),
        *statement_parts(DATA_SID, "Allow", DATA_ACTIONS, data),
        *statement_parts(DENY_SID, "Deny", ACTIONS, resources),
    ]


def entry_of(name: str) -> str | None:
    """The closure a closed name stands for (``hr`` or ``hr/pay``); None for any other name."""
    if not name.startswith(_PREFIX):
        return None
    parts = [unquote(part) for part in name[len(_PREFIX) :].split("/")]
    if len(parts) > 2 or not all(valid_namespace(part) for part in parts):
        return None
    return "/".join(parts)


def closed_of(resources: Iterable[str]) -> set[str]:
    """The namespaces, and the single datasets, a Deny of the section names."""
    return {entry for r in resources if (entry := entry_of(r)) is not None}


__all__ = [
    "ACTIONS",
    "DATA_ACTIONS",
    "DATA_SID",
    "DENY_SID",
    "DENY_SIDS",
    "FIELDS",
    "GIVEN_SID",
    "GIVEN_SIDS",
    "MAX_NAMESPACE_LENGTH",
    "SIDS",
    "closed_name",
    "closed_of",
    "entry_of",
    "given_names",
    "given_of",
    "namespace_of",
    "split_entries",
    "split_entry",
    "statements",
    "valid_entry",
    "valid_namespace",
]
