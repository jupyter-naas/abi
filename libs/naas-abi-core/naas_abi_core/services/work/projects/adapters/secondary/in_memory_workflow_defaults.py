class InMemoryWorkflowDefaults:
    def __init__(self, workflow_id: int | None = None) -> None:
        self.workflow_id = workflow_id

    async def default_workflow(self) -> int | None:
        return self.workflow_id
