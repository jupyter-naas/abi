import pytest

from naas_abi_core.services.work.runs.adapters.secondary.in_memory_task_issues import (
    InMemoryTaskIssues,
)

pytestmark = pytest.mark.anyio


async def test_a_task_closes_the_issue_it_was_made_from_on_its_own_repository_only():
    issues = InMemoryTaskIssues({12: ("github.com", "acme", "web", 41)})

    assert await issues.closes(12, "github.com", "acme", "web") == 41
    assert await issues.closes(12, "github.com", "acme", "other") is None
    assert await issues.closes(13, "github.com", "acme", "web") is None
