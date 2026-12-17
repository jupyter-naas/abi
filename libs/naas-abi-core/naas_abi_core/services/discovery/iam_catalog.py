"""The ``discovery`` action catalog.

Every resource is platform-level. A module registers only under its own
service account. Invoking an agent, chatting with a module's model, opening an
app and triggering or cancelling a job need the caller's policy: a READY
provider is not enough. A run is personal: its owner is the call's user, or the
actor when the call is on behalf of no one.
"""

from __future__ import annotations

from naas_abi_core.services.iam.catalog import (
    ActionCatalog,
    ActionSpec,
    ResourceType,
    event_types,
)

SERVICE = "discovery"
SUBJECT_PREFIX = "abi.discovery.*.v1"

# The event types an agent's run records (``services/agent``, the Agent class),
# whoever started it: through a module scope (module:UseAgent) or discovery
# (discovery:InvokeAgent). ``ActionSpec.events`` of both; each names them
# (``abi:realizesAction``) in ``AgentEventOntology.ttl``.
AGENT_EVENTS = event_types(
    "http://ontology.naas.ai/abi/agent/",
    "AgentUserMessageReceived",
    "AgentModelCalled",
    "AgentAIMessageEmitted",
    "AgentToolCalled",
    "AgentToolResponded",
    "AgentRouted",
    "AgentInvocationCompleted",
)
# Discovery's own event types (``ontologies/modules/DiscoveryEventOntology.ttl``),
# and the agent run's cancel, an agent event type (``AgentEventOntology.ttl``).
EVENTS = "http://ontology.naas.ai/abi/discovery/"
MODULE_REGISTERED = event_types(EVENTS, "ModuleRegistered")
MODULE_UNREGISTERED = event_types(EVENTS, "ModuleUnregistered")
JOB_RUN_CHANGE = event_types(EVENTS, "JobRunChange")
AGENT_RUN_CANCELLED = event_types(
    "http://ontology.naas.ai/abi/agent/", "AgentRunCancelled"
)


def _action(
    name: str,
    level: str,
    types: tuple[str, ...],
    *subjects: str,
    creates: bool = False,
    description: str = "",
    events: tuple[str, ...] = (),
    heartbeat: bool = False,
) -> ActionSpec:
    return ActionSpec(
        name=name,
        level=level,  # type: ignore[arg-type]
        resource_types=types,
        creates=creates,
        subjects=tuple(
            s if s.startswith("abi.") else f"{SUBJECT_PREFIX}.{s}" for s in subjects
        ),
        description=description,
        events=events,
        heartbeat=heartbeat,
    )


CATALOG = ActionCatalog(
    service=SERVICE,
    version=2,
    resource_types=(
        ResourceType("module", id="path", placement="platform"),
        ResourceType("agent", id="path", placement="platform"),
        ResourceType("model", id="path", placement="platform"),
        ResourceType("app", id="path", placement="platform"),
        ResourceType("job", id="path", placement="platform"),
        ResourceType(
            "workflow",
            id="path",
            placement="platform",
            description="workflow/<project>/<module id>/<name>: a job of kind workflow, "
            "by a second name; TriggerJob on either starts it.",
        ),
        ResourceType(
            "run",
            id="path",
            placement="platform",
            personal=True,
            description="run/<owner>/<project>/<invocation id>: an agent run.",
        ),
        ResourceType(
            "job_run",
            id="path",
            placement="platform",
            description="job_run/<project>/<module id>/<job>/<run id>.",
        ),
    ),
    actions=(
        _action("ListModules", "list", ("module",), "list_modules"),
        _action("GetModule", "read", ("module",), "get_module"),
        _action(
            "GetModuleMaps",
            "read",
            ("module",),
            "abi.mod.*.*.*.maps.manifests",
            description="Read the maps manifests a module serves (Nexus registers "
            "them as Maps deployment seeds).",
        ),
        _action("Register", "write", ("module",), "register", events=MODULE_REGISTERED),
        # Every few seconds per module instance: its refusals only are recorded.
        _action("Renew", "write", ("module",), "renew", heartbeat=True),
        _action(
            "Unregister",
            "write",
            ("module",),
            "unregister",
            events=MODULE_UNREGISTERED,
        ),
        _action("Evict", "admin", ("module",), "evict", events=MODULE_UNREGISTERED),
        _action("ListAgents", "list", ("agent",)),
        _action(
            "InvokeAgent",
            "write",
            ("agent", "run"),
            "abi.agent.*.*.*.*.v1.submit",
            creates=True,
            events=AGENT_EVENTS,
        ),
        _action(
            "GetAgentRun",
            "read",
            ("run",),
            "abi.agent.*.*.*.*.v1.status",
            "abi.agent.*.*.*.*.v1.event",
        ),
        _action(
            "CancelAgentRun",
            "write",
            ("run",),
            "abi.agent.*.*.*.*.v1.cancel",
            events=AGENT_RUN_CANCELLED,
        ),
        _action("ChatModel", "read", ("model",), "abi.mod.*.*.*.model.*.chat"),
        _action("ListApps", "list", ("app",)),
        _action(
            "OpenApp",
            "read",
            ("app",),
            "abi.mod.*.*.*.app.*.http",
            "abi.mod.*.*.*.app.*.ws",
        ),
        _action("ListJobs", "list", ("job",)),
        _action(
            "TriggerJob",
            "write",
            ("job", "workflow"),
            "abi.jobs.*.trigger.>",
            events=JOB_RUN_CHANGE,
        ),
        _action(
            "ScheduleJob",
            "write",
            ("job",),
            "abi.jobs.*.schedule.>",
            events=JOB_RUN_CHANGE,
        ),
        _action("ListJobRuns", "list", ("job_run",)),
        _action("GetJobRun", "read", ("job_run",)),
        _action(
            "CancelJobRun",
            "write",
            ("job_run",),
            "abi.jobs.*.cancel.>",
            events=JOB_RUN_CHANGE,
        ),
    ),
)
