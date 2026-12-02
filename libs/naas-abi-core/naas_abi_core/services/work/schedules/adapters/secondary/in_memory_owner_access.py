class InMemoryOwnerAccess:
    """Who works on which project, as a test sets it. With `allow_all`, everyone works on every project: what the work
    service uses until its access port is bound to IAM."""

    def __init__(self, allow_all: bool = False) -> None:
        self.allow_all = allow_all
        self.working: set[tuple[str, int]] = set()

    def allow(self, principal_id: str, project_id: int) -> None:
        self.working.add((principal_id, project_id))

    def lose(self, principal_id: str, project_id: int) -> None:
        self.working.discard((principal_id, project_id))

    async def works_on(self, principal_id: str, project_id: int) -> bool:
        return self.allow_all or (principal_id, project_id) in self.working
