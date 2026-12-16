# `workflows/` — AGENTS.md

> Scope: workflows for the `{{module_name_snake}}` module. See the module's [AGENTS.md](../AGENTS.md) for module-wide context.

## What goes here

Multi-step automations that combine one or more **integrations** to produce a typed result. Workflows are the **agent-callable** unit of work — they expose `as_tools()` so an agent can pick one up via tool calling.

Workflows differ from **pipelines** in intent:
- **Workflow** — orchestrates *integrations and agents*; returns dicts/objects callers consume directly.
- **Pipeline** — produces an *RDF Graph*; downstream agents/services reason over the triples.

If you're not generating RDF, you almost certainly want a workflow.

## File shape

Files are `PascalCase`, one workflow per file: `<Name>Workflow.py`.

```python
from dataclasses import dataclass
from typing import Annotated
from langchain_core.tools import BaseTool, StructuredTool
from naas_abi_core.workflow import Workflow, WorkflowConfiguration
from naas_abi_core.workflow.workflow import WorkflowParameters
from pydantic import Field

@dataclass
class <Name>WorkflowConfiguration(WorkflowConfiguration):
    """Configuration for <Name>Workflow."""
    # injected at module load — e.g. integrations, services
    pass

class <Name>WorkflowParameters(WorkflowParameters):
    """Run-time inputs for <Name>Workflow."""
    target: Annotated[str, Field(..., description="What to act on")]

class <Name>Workflow(Workflow[<Name>WorkflowParameters]):
    """One-line description (becomes the tool docstring)."""

    __configuration: <Name>WorkflowConfiguration

    def __init__(self, configuration: <Name>WorkflowConfiguration):
        super().__init__(configuration)
        self.__configuration = configuration

    def run(self, parameters: <Name>WorkflowParameters) -> dict | list[dict]:
        ...  # call integrations, return typed result

    def as_tools(self) -> list[BaseTool]:
        return [
            StructuredTool.from_function(
                func=self.run,
                name="<Name>",
                description="...",
                args_schema=<Name>WorkflowParameters,
            )
        ]
```

## Conventions

- **Three classes per file**: `<Name>WorkflowConfiguration`, `<Name>WorkflowParameters`, `<Name>Workflow`.
- **`run(parameters)`** is the single entry point. Return JSON-serialisable values.
- **`as_tools()`** is what agents consume — keep the tool `name` short and the `description` action-oriented (the LLM picks tools by these).
- **`WorkflowParameters` uses Pydantic `Field`** with `description=` and `example=` — these surface to the LLM during tool selection.
- **Inject dependencies via Configuration**, not via module-level singletons.

## Scaffold a new workflow

```bash
abi new workflow <name> .
```

This drops `<Name>Workflow.py` with the canonical 3-class skeleton.

## Tests

Colocated as `<Name>Workflow_test.py`. Drive `.run(...)` with a parameter instance:

```python
def test_run():
    wf = <Name>Workflow(<Name>WorkflowConfiguration(...))
    result = wf.run(<Name>WorkflowParameters(target="foo"))
    assert result == {...}
```

Run:

```bash
uv run pytest {{module_name_snake}}/workflows
uv run pytest {{module_name_snake}}/workflows/<Name>Workflow_test.py -v
```

## Wiring into the module

- **Expose to an agent**: in `../agents/<Name>Agent.py`, instantiate the workflow and add `workflow.as_tools()` to the agent's `tools=[]`.
- **Call it over HTTP**: the engine has no `/workflows` routes and does not call `as_api`. In NATS mode, start the durable workflow below through Nexus: `POST /api/workflows/{module_id}/workflow.<slug>/runs` with the personal API key (`abi_pk_`) of a platform admin, or `POST /api/workspaces/{workspace_id}/workflows/...` with the module scope `RunWorkflow`.
- **Run it durably (NATS mode)**: a workflow with a live typed `run(parameters)` is published automatically as a one-step durable workflow named `workflow.<slug>` (its class name in snake_case), unless `nats.workflows.bridge: false`. Launch it, await it and watch its run with `self.get_workflow("workflow.<slug>")` (from another module: `self.engine.get_workflow(module_id, ...)`, for a declared dependency), or from Nexus. The class does not change: agent tools still call `run()` in-process. `max_attempts` is 1, because a retry would repeat what `run()` already did.
- **Several steps, retries, fan-out**: write a durable `@workflow` method on the module instead (`from naas_abi_core.module.workflows import workflow`): each `ctx.step` is checkpointed, so a retry after a crash skips the finished steps. See the module's [AGENTS.md](../AGENTS.md).
- **Schedule a recurring run**: a `@workflow` or `@job` with a `Cron`/`Every` trigger on the module (NATS mode), or, in the legacy engine without NATS, an `../orchestrations/<Name>Orchestration.py` Dagster job.

## See also

- Reference scaffold: [`.abi/libs/naas-abi-marketplace/.../__demo__/workflows/ExecutePythonCodeWorkflow.py`](../../../.abi/libs/naas-abi-marketplace/naas_abi_marketplace/__demo__/workflows/ExecutePythonCodeWorkflow.py)
- Per-domain workflow examples: [`.abi/libs/naas-abi-marketplace/.../domains/operations/modules/support/workflows/`](../../../.abi/libs/naas-abi-marketplace/naas_abi_marketplace/domains/operations/modules/support/workflows)
