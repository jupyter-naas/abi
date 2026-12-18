"""What a workspace user may do with an orchestration, and what they read of a run.

An orchestration is a module's job, workflow or pipeline (core ``module_scopes``:
``job/<module>/<name>``, ``workflow/...``, ``pipeline/...``, a pipeline being a
workflow named ``pipeline.<slug>``). In a workspace (ADR
``20261130_workspace_orchestrations``):

- its **start** action (``RunJob``, ``RunWorkflow``, ``RunPipeline``) lists it, starts
  it and shows the status, times and duration of every run of it there;
- its **every run** action (``ReadJobRuns``, ``ReadAllWorkflowRuns``,
  ``ReadAllPipelineRuns``) lists it and reads every run of it whole: input, result,
  logs, error, steps, trace;
- holding neither, it is not there.

A run the caller started from the workspace is theirs to read whole (``RunOwner``).
Anyone else reads it ``restricted``: what it is, not what it carried.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam.authz import ModuleScope
from naas_abi_core.services.iam import module_scopes

PIPELINE_PREFIX = "pipeline."


def scope_of(module_id: str, name: str, kind: str) -> ModuleScope:
    """The module scope of a job (``kind`` ``job``) or a workflow (``workflow``)."""
    if kind != "workflow":
        return ModuleScope(module_scopes.JOB, module_id, name)
    type_name = (
        module_scopes.PIPELINE if name.startswith(PIPELINE_PREFIX) else module_scopes.WORKFLOW
    )
    return ModuleScope(type_name, module_id, name)


def all_runs_action(scope: ModuleScope) -> str:
    return module_scopes.ALL_RUNS_ACTION[scope.type]


@dataclass(frozen=True)
class Access:
    """What the caller holds on one orchestration in the workspace."""

    can_run: bool
    can_read_runs: bool

    @property
    def visible(self) -> bool:
        return self.can_run or self.can_read_runs


NO_ACCESS = Access(False, False)

# What a restricted reader keeps of a run (the run summary's fields): what it is, when,
# how it went. Not its error (it can quote the input), nor its trace.
RESTRICTED_FIELDS = (
    "key",
    "module_id",
    "job",
    "run_id",
    "status",
    "attempt",
    "max_attempts",
    "trigger",
    "fired_at",
    "started_at",
    "finished_at",
    "duration_ms",
    "instance",
)


def restricted(detail: dict[str, Any]) -> dict[str, Any]:
    """A run's detail (``run_detail``'s shape) as someone who may not read it whole
    sees it: its summary fields, its steps' names and statuses, and ``restricted``."""
    kept = {k: detail.get(k) for k in RESTRICTED_FIELDS}
    workflow = detail.get("workflow")
    steps = None
    if isinstance(workflow, dict):
        steps = {
            "steps": [
                {**step, "error": "", "child": None, "result_bytes": None}
                for step in workflow.get("steps") or ()
            ],
            "truncated": bool(workflow.get("truncated")),
        }
    return {
        **kept,
        "error": "",
        "trace_id": "",
        "skip_reason": "",
        "payload": None,
        "result": None,
        "logs": [],
        "trace_url": None,
        "workflow": steps,
        "restricted": True,
    }
