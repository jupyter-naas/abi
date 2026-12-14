import dataclasses

import pytest

from naas_abi_core.services.work.runs.adapters.contracts.pull_request_repository_contract import (
    OPEN,
    PullRequestRepositoryContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.document_pull_request_repository import (
    PULL_REQUESTS,
    DocumentPullRequestRepository,
)

pytestmark = pytest.mark.anyio


class TestDocumentPullRequestRepository(PullRequestRepositoryContract):
    @pytest.fixture
    def repository(self, work_store):
        return DocumentPullRequestRepository(work_store)


async def test_a_record_lives_in_its_task_s_project_and_says_whether_it_is_open(
    work_store,
):
    await DocumentPullRequestRepository(work_store).save(OPEN)

    stored = work_store.documents.get(PULL_REQUESTS.name, "233")
    assert (stored.data["_partition"], stored.data["project"]) == ("project:1", 1)
    assert (stored.data["open"], stored.data["_schema"]) == (True, 2)
    assert stored.data["repository"] == OPEN.forge.repository


async def test_a_record_stored_with_a_host_based_forge_reads_as_one_with_no_repository(
    work_store,
):
    repository = DocumentPullRequestRepository(work_store)
    await repository.save(OPEN)
    stored = dict(work_store.documents.get(PULL_REQUESTS.name, "233").data)
    stored.pop("repository")
    stored.update(
        {
            "_schema": 1,
            "forge": {
                "kind": "github",
                "host": "github.com",
                "owner": "acme",
                "repo": "web",
                "scheme": "https",
            },
        }
    )
    work_store.documents.put(PULL_REQUESTS.name, "233", stored)

    read = await repository.get(OPEN.task_id)

    # Its pull request is none the work service follows: no number, so nothing reads, merges or closes it.
    assert read == dataclasses.replace(
        OPEN,
        forge=None,
        number=None,
        url=None,
        state=None,
        head_commit=None,
        mergeable=None,
        checks=(),
        pushed=None,
        pushed_head=None,
        failed=False,
        reason=f"PR #41 ({OPEN.url}) was opened before the project named its repository in source control: the "
        "work service doesn't follow it. The next push opens one in the project's repository.",
        version=read.version,
    )
    # Its stored `open` index may still say open: what the refresh reads of it has no number to read on a forge.
    assert all(
        record.number is None and record.forge is None
        for record in await repository.open_of_project(1)
    )
