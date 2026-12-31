"""A task lands from end to end in an engine wired as the NATS mode wires it: the scenarios of `landing_world.py`, where
the work host reads the forge, opens the pull request, scans and merges over a real broker. Each call carries a token
that IAM signs, and the owner's IAM check decides. In memory: the documents and the two forges. Needs ``nats-server``.

The scenarios on the services themselves, on each document database, are in `host/landing_end_to_end_test.py`.
"""

from __future__ import annotations

from collections.abc import Iterator
from functools import partial

import pytest

from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.iam.tests.authorization_contract import nats_server
from naas_abi_core.services.iam.tests.iam_harness import statement
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.tests.landing_world import (
    InMemoryForge,
    World,
    a_push_after_the_read_merges_nothing,
    a_refused_read_decides_nothing,
    a_split_task_lands_through_its_family_branch,
    builds,
    landing_world,
    lands_after_a_merge_by_hand,
    lands_after_a_review_round,
    lands_where_it_was_built_after_the_default_changes,
    project_on,
    the_forge_shows_who_opened_and_who_merged_it,
)
from naas_abi_core.services.work.tests.nats_engine import nats_engine
from naas_abi_core.services.work.WorkPorts import NewTask

KEY = "BUILD_KEY"
# Built at run time: a value shaped like a key, never one in the source.
VALUE = "-".join(("sk", "test", "7b1e5d90c3f2a846", "09f8e7d6c5b4a392"))  # noqa: FLY002


@pytest.fixture(scope="module")
def nats_url() -> Iterator[str]:
    with nats_server() as url:
        yield url


@pytest.fixture
def document_root(tmp_path) -> Iterator[DocumentService]:
    """One database: `work_store_nats_test.py` has the store's own calls over the broker."""
    adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    try:
        yield DocumentService._for_engine(adapter)
    finally:
        adapter.close()


@pytest.fixture
def world(work_store, object_storage, tmp_path, nats_url: str) -> Iterator[World]:
    forges = SourceControlWorld()
    with landing_world(
        work_store,
        object_storage,
        tmp_path,
        forges.source_control,
        InMemoryForge(forges),
        given={KEY: VALUE},
        over=partial(nats_engine, nats_url=nats_url),
    ) as world:
        world.h.grant(
            world.people["ada"].id,
            statement("Allow", ["secret:Use"], [f"abi:secret:secret/{KEY}"]),
        )
        yield world


def test_a_task_lands_over_nats_after_a_review_round(world: World):
    """The merge reaches the owner of the forge as the person who moved the task to Done, pinned to the reviewed head."""
    lands_after_a_review_round(world, "acme/web")


def test_a_branch_that_holds_a_given_secret_opens_no_pull_request_over_nats(
    world: World,
):
    """The scan reads the branch over the broker, and `secret:Scan` finds the key that the agent was given."""
    project_id = project_on(world, "acme/web")
    with world.as_ada():
        task_id = world.work.create_task(
            project_id, NewTask(world.title, stage="ready")
        ).id
    world.move(task_id, "in_progress")
    builds(world, task_id, "acme/web", f"KEY = '{VALUE}'\n")
    world.move(task_id, "security", "qa")

    def said() -> str | None:
        record = world.landing(task_id).pull_request
        return record.reason if record is not None else None

    reason = world.wait(said, "the pull request refused")
    assert KEY in reason and VALUE not in reason
    assert world.landing(task_id).pull_request.number is None


def test_the_forge_shows_over_nats_who_opened_and_who_merged_a_task(world: World):
    the_forge_shows_who_opened_and_who_merged_it(world, "github:acme/web", True)


def test_a_merge_refused_for_a_moved_head_comes_back_over_nats(world: World):
    a_push_after_the_read_merges_nothing(world, "acme/web")


def test_a_task_lands_over_nats_after_a_merge_by_hand(world: World):
    """The refresh lands it on the `work` account's own token: with the engine's, the branch would go."""
    lands_after_a_merge_by_hand(world, "acme/web")


def test_a_refused_read_decides_nothing_over_nats(world: World):
    a_refused_read_decides_nothing(world, "acme/web")


def test_a_split_task_lands_over_nats_through_its_family_branch(world: World):
    a_split_task_lands_through_its_family_branch(world, "acme/web", False)


def test_a_build_reads_the_default_branch_of_the_repository_over_nats(world: World):
    """On a named forge, for a project that names no branch."""
    lands_where_it_was_built_after_the_default_changes(world, "github:acme/web")
