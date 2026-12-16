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
    assert (stored.data["open"], stored.data["_schema"]) == (True, 4)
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
        review_entered=False,
        reviewed=None,
        reviewed_from=None,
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


@pytest.mark.parametrize(
    ("number", "pushed", "entered"),
    [
        (41, "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d", True),
        (
            None,
            "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d",
            True,
        ),  # a failed open kept the head it read
        (None, None, False),  # no pull request, and no head: no review
    ],
)
async def test_a_record_stored_before_reviews_reads_its_pushed_head_as_the_one_reviewed(
    work_store, number, pushed, entered
):
    repository = DocumentPullRequestRepository(work_store)
    await repository.save(dataclasses.replace(OPEN, number=number, pushed=pushed))
    stored = dict(work_store.documents.get(PULL_REQUESTS.name, "233").data)
    for field in ("review_entered", "reviewed", "reviewed_from"):
        stored.pop(field)
    stored["_schema"] = 2
    work_store.documents.put(PULL_REQUESTS.name, "233", stored)

    read = await repository.get(OPEN.task_id)

    assert (read.review_entered, read.reviewed, read.reviewed_from) == (
        entered,
        pushed,
        pushed,
    )


@pytest.mark.parametrize("reviewed", ["1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d", None])
async def test_a_record_stored_before_new_branch_reviews_reads_its_reviewed_head_as_the_branch_s(
    work_store, reviewed
):
    """A shape 3 record: the head reviewed is the head of the task's own branch too. For a new-branch task whose new
    branch took the work as a merge commit, the branch is not at it: Done lands nothing until the task goes through QA
    again, never the branch at a head nobody saw."""
    repository = DocumentPullRequestRepository(work_store)
    await repository.save(dataclasses.replace(OPEN, reviewed=reviewed))
    stored = dict(work_store.documents.get(PULL_REQUESTS.name, "233").data)
    stored.pop("reviewed_from")
    stored["_schema"] = 3
    work_store.documents.put(PULL_REQUESTS.name, "233", stored)

    read = await repository.get(OPEN.task_id)

    assert (read.reviewed, read.reviewed_from) == (reviewed, reviewed)
