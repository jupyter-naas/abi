"""Module scopes: what modules expose, grantable per container one item at a time.

Two kinds, both marked ``module_scope`` in their catalog so the built-in
viewer and member roles never reach them (``roles.py``) and the UI finds them:

* **Automatic.** Every agent, app, job, workflow and pipeline of every module,
  engine or remote, is a resource of the ``module`` catalog below:
  ``<container>/module:<type>/<module>/<name>``. ``<module>`` is the
  module's stable identifier (``module_key``): an engine module's configured
  path (``naas_abi``, ``naas_abi_marketplace.applications.github``), the same in every
  install; a remote module's id (``acme.people``), the same across restarts.
* **Declared.** A module may ship a catalog of its own (``iam_catalog.yaml``
  beside its module class): resource types and actions under the module's own
  service name (``module_service``). The engine registers an engine module's
  at load; a remote module's travels with its manifest and is registered when
  the manifest is approved. ``module_catalog`` checks one.

The name is placed in the container of the call (a workspace, a module's
project), never looked up: a module scope is a permission to use something in
a container, not data a container owns. A user claiming another container gets
what they hold there, which is what using it there needs (``AGENTS.md``,
"Module scopes"). A declared container type is the exception: its resource is
the container itself, registered with IAM ("Containers").
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from naas_abi_core.services.discovery.iam_catalog import AGENT_EVENTS
from naas_abi_core.services.iam.catalog import (
    ActionCatalog,
    ActionSpec,
    CatalogError,
    ResourceType,
    event_types,
)
from naas_abi_core.services.iam.names import PLATFORM, resource_name

SERVICE = "module"
VERSION = 1

AGENT = "agent"
APP = "app"
WORKFLOW = "workflow"
PIPELINE = "pipeline"
# A plain job of a module (not a workflow): scheduled, on events, or started by hand.
JOB = "job"
TYPES = (AGENT, APP, WORKFLOW, PIPELINE, JOB)
# The types that run: their runs are recorded (the jobs runtime).
RUNNABLE = (WORKFLOW, PIPELINE, JOB)

# The action that uses each type, and the one that reads the caller's own runs.
USE_ACTION: dict[str, str] = {
    AGENT: "UseAgent",
    APP: "OpenApp",
    WORKFLOW: "RunWorkflow",
    PIPELINE: "RunPipeline",
    JOB: "RunJob",
}
RUNS_ACTION: dict[str, str] = {
    WORKFLOW: "ReadWorkflowRuns",
    PIPELINE: "ReadPipelineRuns",
}
# The action that reads every run of a runnable type in a container, whoever or
# whatever started it (a schedule's run is nobody's): its payload, result and logs.
# A job's runs have no owner to read them by, so a job has this one alone.
ALL_RUNS_ACTION: dict[str, str] = {
    WORKFLOW: "ReadAllWorkflowRuns",
    PIPELINE: "ReadAllPipelineRuns",
    JOB: "ReadJobRuns",
}

# A module's own catalog, beside its module class.
CATALOG_FILE = "iam_catalog.yaml"

# A pipeline is a job of kind workflow named ``pipeline.<slug>``
# (``EngineProcessBridge``); any other job of that kind is a workflow.
PIPELINE_PREFIX = "pipeline."

# The event type a started run records (``ModuleRunEventOntology.ttl``, beside
# discovery, which hosts the jobs): one for the three run actions, its kind as data.
RUN_EVENTS = event_types("http://ontology.naas.ai/abi/module/", "RunStarted")


def run_kind(name: str, *, workflow: bool) -> str:
    """The module scope type of a module's job ``name``: ``pipeline`` or
    ``workflow`` for a job of kind workflow, else ``job``."""
    if not workflow:
        return JOB
    return PIPELINE if name.startswith(PIPELINE_PREFIX) else WORKFLOW


def _type(name: str, description: str) -> ResourceType:
    return ResourceType(name, id="path", module_scope=True, description=description)


def _action(
    name: str,
    level: str,
    type_name: str,
    description: str,
    events: tuple[str, ...] = (),
) -> ActionSpec:
    return ActionSpec(
        name=name,
        level=level,  # type: ignore[arg-type]
        resource_types=(type_name,),
        description=description,
        events=events,
    )


CATALOG = ActionCatalog(
    service=SERVICE,
    version=VERSION,
    resource_types=(
        _type(
            AGENT, "agent/<module>/<name>: an agent of a module, used in a container."
        ),
        _type(APP, "app/<module>/<name>: an app of a module, opened in a container."),
        _type(
            WORKFLOW,
            "workflow/<module>/<name>: a workflow of a module, run in a container.",
        ),
        _type(
            PIPELINE,
            "pipeline/<module>/<name>: a pipeline of a module, run in a container.",
        ),
        _type(
            JOB,
            "job/<module>/<name>: a plain job of a module (scheduled, on events or by "
            "hand), run in a container.",
        ),
    ),
    actions=(
        _action(
            "UseAgent",
            "write",
            AGENT,
            "Chat with the agent, call it through /v1.",
            events=AGENT_EVENTS,
        ),
        _action("OpenApp", "read", APP, "Open the app, its links and grants."),
        _action(
            "RunWorkflow", "write", WORKFLOW, "Start the workflow.", events=RUN_EVENTS
        ),
        _action(
            "ReadWorkflowRuns", "read", WORKFLOW, "Read one's own runs of the workflow."
        ),
        _action(
            "RunPipeline", "write", PIPELINE, "Start the pipeline.", events=RUN_EVENTS
        ),
        _action(
            "ReadPipelineRuns", "read", PIPELINE, "Read one's own runs of the pipeline."
        ),
        _action(
            "ReadAllWorkflowRuns",
            "read",
            WORKFLOW,
            "Read every run of the workflow (its input, result and logs), whoever started it.",
        ),
        _action(
            "ReadAllPipelineRuns",
            "read",
            PIPELINE,
            "Read every run of the pipeline (its input, result and logs), whoever started it.",
        ),
        _action("RunJob", "write", JOB, "Start the job.", events=RUN_EVENTS),
        _action(
            "ReadJobRuns",
            "read",
            JOB,
            "Read every run of the job (its input, result and logs), scheduled or started.",
        ),
    ),
)


def scope_resource(
    type_name: str,
    module: str,
    name: str,
    *,
    container: str = PLATFORM,
) -> str:
    """``<container>/module:<type>/<module>/<name>``."""
    if type_name not in TYPES:
        raise ValueError(f"Unknown module scope type {type_name!r}")
    return resource_name(
        SERVICE, type_name, [module, name], kind="path", container=container
    )


# -- declared catalogs ------------------------------------------------------------

_NOT_SERVICE = re.compile(r"[^a-z0-9_]+")


def module_service(module: str) -> str:
    """The service name of ``module``'s own catalog: its identifier in lower case,
    every other character an underscore (``acme.people`` is ``acme_people``)."""
    service = _NOT_SERVICE.sub("_", module.lower()).strip("_")
    if not service:
        raise CatalogError(f"Module {module!r} has no usable catalog name")
    return service if service[0].isalpha() else f"m_{service}"


def reserved_services() -> frozenset[str]:
    """Catalog names no module may take: the kernel services', IAM's, Nexus's and
    the module scopes'."""
    from naas_abi_core.services.iam.kernel_catalogs import kernel_catalogs

    return frozenset({"iam", "nexus", SERVICE, *(c.service for c in kernel_catalogs())})


class ModuleCatalogError(CatalogError):
    """A module's catalog that cannot be registered."""


def module_catalog(
    data: ActionCatalog | Mapping[str, Any], module: str
) -> ActionCatalog:
    """``module``'s declared catalog, checked and owned by it.

    Its ``service`` is ``module_service(module)`` (filled in when absent, refused
    when it names anything else: a kernel service, ``nexus``, ``module`` or
    another module); every resource type is a module scope placed in a
    workspace (``module_scope`` is set for it).
    """
    raw: dict[str, Any] = (
        data.to_dict() if isinstance(data, ActionCatalog) else dict(data)
    )
    own = module_service(module)
    service = str(raw.get("service") or own)
    if service in reserved_services():
        raise ModuleCatalogError(
            f"Module {module!r} may not declare catalog {service!r}: it is reserved"
        )
    if service != own:
        raise ModuleCatalogError(
            f"Module {module!r} declares catalog {service!r}: its own is {own!r}"
        )
    owner = str(raw.get("module") or module)
    if owner != module:
        raise ModuleCatalogError(
            f"Module {module!r} declares a catalog of module {owner!r}"
        )
    types: list[dict[str, Any]] = []
    for item in raw.get("resource_types") or ():
        if not isinstance(item, Mapping):
            raise ModuleCatalogError(f"Malformed resource type {item!r}")
        if item.get("placement", "placed") != "placed":
            raise ModuleCatalogError(
                f"Resource type {item.get('name')!r}: a module's resources are "
                "placed in the workspace of the call"
            )
        types.append({**item, "module_scope": True})
    return ActionCatalog.from_dict(
        {
            **raw,
            "service": service,
            "version": raw.get("version", 1),
            "resource_types": types,
            "module": module,
        }
    )


def load_module_catalog(directory: str | Path, module: str) -> ActionCatalog | None:
    """The catalog in ``directory/iam_catalog.yaml``, checked; None without one."""
    path = Path(directory) / CATALOG_FILE
    if not path.is_file():
        return None
    import yaml

    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, Mapping):
        raise ModuleCatalogError(f"{path}: a catalog is a mapping")
    return module_catalog(data, module)


def declared_catalog(directory: str | Path, module: str) -> ActionCatalog | None:
    """``load_module_catalog``, for an engine module's load: a catalog that cannot
    be used (unreadable, refused) is logged and left out, never stopping the
    engine; the module's own checks of its actions are then refused (fail
    closed)."""
    from naas_abi_core import logger

    try:
        return load_module_catalog(directory, module)
    except Exception as exc:  # noqa: BLE001 - one module's catalog never stops the engine
        logger.error(f"{module}: its {CATALOG_FILE} is not used: {exc}")
        return None


def declared_resource(
    catalog: ActionCatalog,
    type_name: str,
    parts: str | Sequence[str],
    *,
    container: str = PLATFORM,
) -> str:
    """A resource of a module's own catalog, in the container of the call."""
    declared = catalog.resource_type(type_name)
    if declared is None:
        raise ValueError(f"{catalog.service} declares no resource type {type_name!r}")
    return resource_name(
        catalog.service,
        type_name,
        parts,
        kind=declared.id,
        container=container,
    )


def register_module_catalogs(iam: Any, modules: Iterable[Any]) -> list[str]:
    """Register the catalog each engine module declares (``BaseModule.iam_catalog``),
    as the caller (the engine, while it loads); the services registered.

    A catalog IAM refuses (another module owns its service, a version dropping an
    action a policy names) is logged and skipped: it never stops the engine, and
    the module's own checks of it are refused (fail closed)."""
    from naas_abi_core import logger

    registered: list[str] = []
    for module in modules:
        catalog = getattr(module, "iam_catalog", None)
        if catalog is None:
            continue
        try:
            iam.register_catalog(catalog)
        except Exception as exc:  # noqa: BLE001 - one module's catalog never stops the engine
            logger.error(
                f"Catalog {catalog.service} of {catalog.module} not registered: {exc}"
            )
            continue
        registered.append(catalog.service)
    return registered
