"""Remote modules as service accounts, and their permission manifests.

* A module runs as the service account ``module/<project>/<module_id>``.
* Its manifest is a policy document. ``${module.id}`` and ``${module.project}``
  are bound when it is approved; the approved document becomes the managed
  policy ``module.<project>.<module_id>``, attached to the account.
* Until then the account holds ``builtin.module_bootstrap`` only, which it
  keeps: its own discovery record and its own manifest.
* A module id names one module of the platform: the module's own namespaces
  (document namespace, secret prefix, checkpoint scope, schema sources) are
  named by it. An id the core reserves (``RESERVED_MODULE_IDS``), the id of an
  engine module (its jobs' account ``job/<module_id>``), or one another
  project's account already holds is refused at submission and approval, and
  such an account holds nothing (``module_id_holder``).
* A module's dataset namespace is derived from its project and id
  (``dataset_namespace``): a dataset namespace is an identifier, which a
  module id need not be.
* A manifest may also carry the module's own catalog under ``catalog``
  (``module_scopes.module_catalog``): part of what the admin approves, so a
  changed catalog is a new version. Approving registers it, and the approved
  policy lets the module act on its own catalog's resources (``OWN_CATALOG``),
  the user it acts for still bounding each call.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any

import yaml

from naas_abi_core.services.iam.catalog import ActionCatalog
from naas_abi_core.services.iam.names import anywhere, encode_segment
from naas_abi_core.services.iam.policy import (
    MODULE_VARIABLES,
    PolicyDocument,
    PolicyValidationError,
    Statement,
    bind_variables,
    load_document_text,
)

# A project and a module id: one NATS subject token for the project (no dot),
# the module id as modules declare it (``acme.people``).
_PROJECT = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MODULE_ID = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
_ACCOUNT = re.compile(r"^module/([^/]+)/([^/]+)$")
_NOT_IDENTIFIER = re.compile(r"[^a-z0-9]+")
_JOB_ACCOUNT = "job/"  # roles.job_account_name


# Module ids that name the core's own namespaces (the engine's agent memory,
# the activity log) or the shared ones (``default``): no module runs as them.
RESERVED_MODULE_IDS = frozenset({"default", "naas_abi_core"})
_RESERVED_PREFIXES = ("naas_abi_core.",)


# The project the platform's own modules run in (``nats.discovery.project``):
# the built-in IdP is ``module/<it>/idp``, and only that account holds what is
# sealed to module ``idp`` (``Seal.module_id``, the secret endpoint's
# ``is_idp``). The engine sets it when it loads its configuration.
_platform_project = "default"


def platform_project() -> str:
    return _platform_project


def set_platform_project(project: str) -> None:
    global _platform_project
    if not _PROJECT.match(project or ""):
        raise ValueError(f"Invalid project {project!r}")
    _platform_project = project


def platform_module(name: str | None, module_id: str) -> bool:
    """Whether ``name`` is the account of the platform's module ``module_id``."""
    return parse_account(name) == (_platform_project, module_id)


def reserved_module_id(module_id: str) -> bool:
    """Whether ``module_id`` names one of the core's own namespaces."""
    folded = module_id.lower()
    return folded in RESERVED_MODULE_IDS or folded.startswith(_RESERVED_PREFIXES)


def check_module(project: str, module_id: str) -> None:
    if not _PROJECT.match(project or ""):
        raise ValueError(f"Invalid discovery project {project!r}")
    if not _MODULE_ID.match(module_id or ""):
        raise ValueError(f"Invalid module id {module_id!r}")


def account_name(project: str, module_id: str) -> str:
    check_module(project, module_id)
    return f"module/{project}/{module_id}"


def parse_account(name: str | None) -> tuple[str, str] | None:
    """``(project, module_id)`` of a module's service-account name, else None."""
    found = _ACCOUNT.match(name or "")
    if found is None:
        return None
    project, module_id = found.groups()
    if not _PROJECT.match(project) or not _MODULE_ID.match(module_id):
        return None
    return project, module_id


def subject_token(principal_id: str) -> str:
    """A principal as one NATS subject token, for hosting subjects:
    an ``sa_`` id's ULID part; anything else (test identities) hashed."""
    kind, _, rest = principal_id.partition("_")
    if kind == "sa" and rest.isalnum() and len(rest) == 26:
        return rest
    return hashlib.sha256(principal_id.encode()).hexdigest()[:26]


def policy_id(project: str, module_id: str) -> str:
    return f"module.{project}.{module_id}"


def variables(name: str | None) -> dict[str, str | None]:
    """The module variables for the principal named ``name`` (None: unresolved).
    The account of an engine module's jobs (``job/<module_id>``) has its module's
    id, and no project."""
    parsed = parse_account(name)
    if parsed is None:
        engine_module = _engine_module(name)
        return {
            **dict.fromkeys(MODULE_VARIABLES),
            "module.id": encode_segment(engine_module) if engine_module else None,
        }
    project, module_id = parsed
    return {
        "module.project": encode_segment(project),
        "module.id": encode_segment(module_id),
        "module.dataset_namespace": dataset_namespace(project, module_id),
    }


def _engine_module(name: str | None) -> str | None:
    """The module id of an engine module's jobs account, ``job/<module_id>``."""
    if not name or not name.startswith(_JOB_ACCOUNT):
        return None
    module_id = name[len(_JOB_ACCOUNT) :]
    return module_id if _MODULE_ID.match(module_id) else None


def dataset_namespace(project: str, module_id: str) -> str:
    """The dataset namespace of the module ``module_id`` of ``project``: an
    identifier (``^[A-Za-z][A-Za-z0-9_]*$``), the id in lower case with every
    other character an underscore, then a digest of the project and the id, so
    no other module's matches (``acme.crm`` of ``p``: ``m_acme_crm_<digest>``)."""
    slug = _NOT_IDENTIFIER.sub("_", module_id.lower()).strip("_")
    digest = hashlib.sha256(f"{project}/{module_id}".encode()).hexdigest()[:12]
    return f"m_{slug}_{digest}" if slug else f"m_{digest}"


def manifest_sha256(document: Mapping[str, Any]) -> str:
    """The version of a manifest: SHA-256 of its canonical JSON."""
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


# The key of a manifest that holds the module's own catalog, and the ``sid`` of
# the statement an approval adds for it.
MANIFEST_CATALOG = "catalog"
OWN_CATALOG = "OwnCatalog"


def split_manifest(
    document: Mapping[str, Any] | str | PolicyDocument,
) -> tuple[Mapping[str, Any] | PolicyDocument, Mapping[str, Any] | None]:
    """A manifest's policy document, and its catalog when it declares one."""
    if isinstance(document, PolicyDocument):
        return document, None
    if isinstance(document, str):
        try:
            document = load_document_text(document)
        except yaml.YAMLError as exc:
            raise PolicyValidationError([f"unreadable document: {exc}"]) from exc
    if not isinstance(document, Mapping):
        raise PolicyValidationError(["a manifest is a mapping"])
    catalog = document.get(MANIFEST_CATALOG)
    if catalog is not None and not isinstance(catalog, Mapping):
        raise PolicyValidationError([f"{MANIFEST_CATALOG}: a catalog is a mapping"])
    policy = {k: v for k, v in document.items() if k != MANIFEST_CATALOG}
    return policy, catalog


def manifest_document(
    policy: PolicyDocument, catalog: ActionCatalog | None
) -> dict[str, Any]:
    """What a manifest version stores and hashes: the policy, and the catalog."""
    raw = policy.to_dict()
    if catalog is not None:
        raw[MANIFEST_CATALOG] = catalog.to_dict()
    return raw


def own_catalog_statement(catalog: ActionCatalog) -> Statement:
    """The module's side of its own declared actions, wherever placed: the user
    a call acts for decides as well."""
    return Statement(
        effect="Allow",
        actions=(f"{catalog.service}:*",),
        resources=tuple(anywhere(f"{catalog.service}:*")),
        sid=OWN_CATALOG,
    )


def bind(document: PolicyDocument, project: str, module_id: str) -> PolicyDocument:
    """``document`` with ``${module.*}`` replaced: what an approval stores."""
    values = variables(account_name(project, module_id))
    statements = []
    for statement in document.statements:
        bound = bind_variables(statement, values)
        if bound is not None:
            statements.append(bound)
    return PolicyDocument(statements=tuple(statements), version=document.version)


# Placements an approval records: the module's own namespaces, on
# the platform, so no workspace can claim a name inside them.
NAMESPACE_SERVICES = ("document", "dataset")


def namespace_placements(project: str, module_id: str) -> list[tuple[str, str]]:
    namespaces = {
        "document": encode_segment(module_id),
        "dataset": dataset_namespace(project, module_id),
    }
    return [
        (service, key)
        for service in NAMESPACE_SERVICES
        for key in (namespaces[service], f"{namespaces[service]}/*")
    ]
