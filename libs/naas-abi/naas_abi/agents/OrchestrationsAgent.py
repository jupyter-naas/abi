from naas_abi.agents.feature import (
    FEATURE_RECURSION_LIMIT,
    build_feature_agent,
    configured_feature_model,
    feature_handoff_intents,
    feature_system_prompt,
)
from naas_abi_core.services.agent.IntentAgent import (
    AgentConfiguration,
    AgentSharedState,
    Intent,
    IntentAgent,
)

_API = "naas_abi/apps/nexus/apps/api/app"
_SERVICE = f"{_API}/services/orchestrations"
_JOBS = f"{_API}/services/sysadmin"
_WEB = "naas_abi/apps/nexus/apps/web/src"
_SYSTEM_PAGE = f"{_WEB}/app/settings/system/orchestrations"

ORCHESTRATIONS_CODE_MAP = f"""API (mounted at /api/workspaces/{{workspace_id}}/orchestrations):
- {_SERVICE}/AGENTS.md: the domain in one page (routes, what a caller reads, caching).
- {_SERVICE}/access.py: scope_of (job/, workflow/, pipeline/ module scopes), Access (can_run, can_read_runs), restricted (what a run looks like to someone who may not read it whole).
- {_SERVICE}/service.py: OrchestrationsService (runs, failures, trigger recorded as the caller's run, cancel, set_paused, run origins, MAX_PAGES).
- {_SERVICE}/adapters/primary/orchestrations__primary_adapter__FastAPI.py: the routes and their access rules (overview, runs, failures, a run, trigger, cancel, pause).
- {_SERVICE}/factory.py: wiring over the jobs admin and the SQL run owners.
- {_JOBS}/jobs_service.py and {_JOBS}/jobs.py: JobsAdminService (catalogs, schedules, run records, steps, audited trigger/cancel/pause) and its dataclasses.
- {_JOBS}/adapters/primary/sysadmin__primary_adapter__jobs.py: the platform's /api/admin/system/jobs routes and the shared shapes (job_view, run_summary, run_detail).
- {_API}/services/workflows/adapters/secondary/sql.py: SqlRunOwners (who started which run from which workspace).
- naas_abi_core/services/iam/module_scopes.py: the start actions (RunJob, RunWorkflow, RunPipeline) and the every-run actions (ReadJobRuns, ReadAllWorkflowRuns, ReadAllPipelineRuns).
Web:
- {_WEB}/app/workspace/[workspaceId]/orchestrations/orchestrations.tsx: the workspace page (the platform page over the workspace's API).
- {_WEB}/components/orchestrations/workspace-orchestrations.tsx: the shared overview, failures badge and reload.
- {_SYSTEM_PAGE}/jobs.tsx, jobs-dashboard.tsx, jobs-table.tsx, job-detail.tsx, run-panel.tsx, run-dialogs.tsx: dashboard, table, a job's page, a run's panel, Run now and cancel dialogs.
- {_WEB}/components/shell/sidebar/orchestrations-section.tsx: the sidebar section.
- {_WEB}/app/workspace/[workspaceId]/settings/orchestrations/workflows-model.ts: Settings > Orchestrations.
Decision record: docs/adr/20261130_workspace_orchestrations.md.
Agent: naas_abi/agents/OrchestrationsAgent.py and naas_abi/tools/orchestrations_tools.py."""

ORCHESTRATIONS_CAPABILITIES = """- An orchestration is a module's job, workflow or pipeline (a workflow named pipeline.<slug>). Each has a key <module>/<name>, triggers (cron, every, event, or manual only), limits (attempts, timeout, concurrency) and, for a workflow, an input and output schema.
- Each user sees the orchestrations IAM grants them, one by one, by module scope. Its start action (RunJob, RunWorkflow, RunPipeline) lists it, starts it ("Run now") and shows the status, times and duration of every run of it. Its every-run action (ReadJobRuns, ReadAllWorkflowRuns, ReadAllPipelineRuns) reads every run whole: input, result, logs, error, steps. Without either, it is not there.
- A run you started from this workspace is yours to read whole. Others read it restricted (status and times only). A run another workspace started keeps what it carried there.
- Runs: newest first, filtered by orchestration, status (QUEUED, RUNNING, SUCCEEDED, FAILED, TIMED_OUT, CANCELLED, SKIPPED) or trigger (schedule, manual, event). Failures since a time feed the workspace's badge.
- Cancel a queued or running run: the start action, and the run is yours or one you read whole here.
- Pause or resume a schedule: platform admins alone, since a schedule runs for the whole platform.
- Workspace admins see every orchestration the workspace offers (Settings > Orchestrations); members see those a policy grants them.
- Feature flag `orchestrations`: workspace admins by default; a policy can open it to members."""

_HANDOFF_PHRASES = (
    "which jobs failed",
    "list the orchestrations",
    "run the workflow now",
    "show the last runs of the job",
    "why did the job fail",
    "cancel the run",
    "pause the schedule",
    "quels jobs ont échoué",
    "lance le workflow maintenant",
    "montre les derniers runs",
    "annule l'exécution",
)


class OrchestrationsAgent(IntentAgent):
    """Office agent for Nexus Orchestrations (modules' jobs, workflows, pipelines).

    Run: LOG_LEVEL=DEBUG uv run abi chat naas_abi OrchestrationsAgent
    """

    name: str = "Orchestrations"
    description: str = (
        "Office agent for Nexus Orchestrations. Lists the modules' jobs, workflows "
        "and pipelines the user may see, their schedules, runs and failures, reads "
        "a run, starts one now, cancels a run, pauses a schedule where the user "
        "may, and explains how Orchestrations is built, from the code."
    )
    logo_url: str = (
        "https://naasai-public.s3.eu-west-3.amazonaws.com/abi-demo/ontology_ABI.png"
    )
    recursion_limit: int = FEATURE_RECURSION_LIMIT
    system_prompt: str = feature_system_prompt(
        name="Orchestrations",
        class_name="OrchestrationsAgent",
        feature="Orchestrations",
        role="You run the workspace's orchestrations for the user: every action of the Orchestrations page, done with your tools.",
        context=(
            "On the Orchestrations page you receive an open-feature block (feature: "
            "orchestrations). Your tools act as the signed-in user with the same "
            "rules as the page: an orchestration they hold no action on is not "
            "there, a run they may not read whole comes back restricted, and a "
            "start, cancel or pause they may not make is refused."
        ),
        tasks="""1. "What can I do here?": answer from <capabilities>, with real numbers from list_orchestrations when it helps.
2. Status: list_orchestrations, get_orchestration (schedules, input schema, recent runs), list_orchestration_runs, list_orchestration_failures. Name orchestrations by key (<module>/<name>).
3. "Why did it fail?": get_orchestration_run on the run's key. When it comes back restricted, say so: the user may not read that run's error, input or logs here, and who could (whoever holds the every-run action).
4. Run now: run_orchestration, only when the user asks for a run. For a workflow, read its input schema with get_orchestration first and send a payload that fits; report the run key it returns.
5. Cancel: cancel_orchestration_run on the run key. Pause or resume: pause_orchestration (platform admins).
6. A refusal is the access rule speaking: report it and the action that would allow it; never retry another way.
7. "How is it built?": read the files in <code_map> first, then explain with paths.""",
        capabilities=ORCHESTRATIONS_CAPABILITIES,
        code_map=ORCHESTRATIONS_CODE_MAP,
        constraints=(
            "- Never start, cancel or pause anything the user did not ask for in this conversation.\n"
            "- Never present a restricted run's missing error, input or logs as empty: they are hidden from this user."
        ),
    )
    suggestions: list[dict] = [
        {
            "label": "What can you do?",
            "value": "What can I do with Orchestrations in this workspace?",
        },
        {
            "label": "Recent failures",
            "value": "Which orchestrations failed recently, and why?",
        },
        {
            "label": "My orchestrations",
            "value": "List the orchestrations I can see here with their schedules and last run.",
        },
        {"label": "Run now", "value": "Run this orchestration now: "},
    ]

    @staticmethod
    def handoff_intents() -> list[Intent]:
        return feature_handoff_intents("Orchestrations", _HANDOFF_PHRASES)

    @staticmethod
    def get_tools() -> list:
        from naas_abi.tools.nexus_source_tools import nexus_source_tools
        from naas_abi.tools.orchestrations_tools import orchestrations_tools

        return orchestrations_tools() + nexus_source_tools()

    @classmethod
    def get_chat_model_id(cls) -> str:
        return configured_feature_model()

    @classmethod
    def get_chat_model_ids(cls) -> list[str]:
        return [configured_feature_model()]

    @classmethod
    def New(
        cls,
        agent_shared_state: AgentSharedState | None = None,
        agent_configuration: AgentConfiguration | None = None,
        model_id: str | None = None,
    ) -> "OrchestrationsAgent":
        return build_feature_agent(
            cls,
            tools=cls.get_tools(),
            intents=cls.handoff_intents(),
            agent_shared_state=agent_shared_state,
            agent_configuration=agent_configuration,
            model_id=model_id,
        )
