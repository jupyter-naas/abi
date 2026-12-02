class InMemoryLandingWait:
    """A landing's wait for checks, for tests: what it said, and whether the landing ended meanwhile (`ended`)."""

    def __init__(self, ended: bool = False) -> None:
        self.ended = ended
        self.said: list[tuple[int, str | None, str]] = []
        self.resumed = 0

    async def waiting(self, number: int, url: str | None, text: str) -> bool:
        self.said.append((number, url, text))
        return not self.ended

    async def resume(self) -> bool:
        self.resumed += 1
        return not self.ended
