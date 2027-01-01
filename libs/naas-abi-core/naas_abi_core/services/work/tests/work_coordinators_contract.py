"""The contract of `WorkCoordinators`, for every binding: the service in process, and its NATS client.

A binding subclasses `WorkCoordinatorsContract` and gives two fixtures:

- `service`: the `WorkService` that serves, with its organisations' coordinators and Masters (on the document adapters
  of `work_store`, without IAM: an organisation is its workspace; no agent session service: each start is refused);
- `work`: the `WorkCoordinators` under test, which reaches `service`: the service itself, or a client.

Each test acts through `work` only, as Nexus's `api` for a person (`mia`, or `max`), and checks what comes back: the
values, and the errors (`WorkNotFound`, `WorkInvalid`, `WorkConflict`). A coordinator is the caller's own: its key
names its place alone, and another person's is not found. The IAM refusals are in `work_coordinator_operations_test.py`
(in process) and `work_nats_test.py` (over NATS).
"""

from __future__ import annotations

import dataclasses
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    use_call_context,
)
from naas_abi_core.services.work.coordinators.domain.models import project_key
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.master.domain.models import (
    ApiAction,
    MasterRequest,
    MasterSession,
    person_key,
)
from naas_abi_core.services.work.WorkPorts import (
    CoordinatorRecipe,
    NewProject,
    NewTask,
    Project,
    WorkConflict,
    WorkCoordinators,
    WorkInvalid,
    WorkNotFound,
)
from naas_abi_core.services.work.WorkService import WorkService

WS = "ws-1"
MIA = "usr_mia"
MAX = "usr_max"


def wait_for(condition, seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)


@pytest.fixture
def coordinated(work_store, object_storage) -> Iterator[WorkService]:
    """A serving `WorkService` with its organisations' coordinators and Masters, on the document adapters, without
    IAM."""
    # Long enough for a loaded test machine: a lease that runs out fences the host in the middle of a test.
    host = WorkHost(work_store, object_storage, lease_seconds=5.0)
    service = WorkService(host, InMemoryHistory())
    host.bind_organisations(service.organisation_binding())
    host.start()
    wait_for(lambda: host.serving)
    try:
        yield service
    finally:
        host.stop()


@contextmanager
def as_person(person: str) -> Iterator[None]:
    """A call Nexus's `api` makes for `person`."""
    api = CallContext(principal=Principal(id="api", kind="service_account"))
    with use_call_context(
        dataclasses.replace(api, on_behalf_of=Principal(id=person, kind="user"))
    ):
        yield


class WorkCoordinatorsContract:
    @pytest.fixture
    def service(self, coordinated: WorkService) -> WorkService:
        return coordinated

    @pytest.fixture
    def work(self, service: WorkService) -> WorkCoordinators:
        raise NotImplementedError

    @pytest.fixture
    def project(self, service: WorkService) -> Project:
        with as_service_account("engine"):
            return service.create_project(WS, NewProject("web"))

    def _task(self, service: WorkService, project: Project, person: str) -> int:
        with as_person(person):
            return service.create_task(
                project.id, NewTask("Write docs", stage="ready")
            ).id

    def _ask(
        self, service: WorkService, person: str, project: Project, task_id: int
    ) -> int:
        """`person`'s coordinator of the project asks them to move the task to Done."""

        async def ask() -> int:
            organisation = await service.host.organisation(WS)
            key = project_key(project.id, person)
            place = await organisation.coordinators._places.place(key)
            request, _ = await organisation.requests.ask(
                place, task_id, ["move:done"], "It is done."
            )
            return request.id

        with as_service_account("engine"):
            return service.host.run(ask)

    def _master_request(self, service: WorkService, person: str, path: str) -> int:
        async def add() -> int:
            organisation = await service.host.organisation(WS)
            draft = MasterRequest(
                0,
                ApiAction("POST", path, {"body": "Seen."}),
                "It is time.",
                organisation.master._clock(),
                master=person_key(WS, person),
            )
            return (await organisation.master._requests.add(draft)).id

        with as_service_account("engine"):
            return service.host.run(add)

    # Coordinators

    def test_a_person_lists_and_switches_their_own_coordinators(
        self, work: WorkCoordinators, project: Project
    ):
        key = f"project:{project.id}"
        with as_person(MIA):
            listed = work.list_coordinators(WS)
            assert [(c.key, c.kind, c.enabled) for c in listed] == [
                (f"organisation:{WS}", "organisation", False),
                (f"workspace:{WS}", "workspace", False),
                (key, "project", False),
            ]
            on = work.configure_coordinator(key, True)
            assert (
                on.key,
                on.enabled,
                on.inherits,
                on.project_id,
                on.workspace_id,
            ) == (
                key,
                True,
                True,
                project.id,
                WS,
            )
            chosen = work.configure_coordinator(key, True, on.recipe)
            assert (chosen.recipe, chosen.inherits) == (on.recipe, False)
            assert work.get_coordinator(key) == chosen
            assert work.get_coordinator(f"{key}:{MIA}") == chosen
        with as_person(MAX):
            assert work.get_coordinator(key).enabled is False
            with pytest.raises(WorkNotFound):
                work.get_coordinator(f"{key}:{MIA}")
        with as_person(MIA):
            assert work.configure_coordinator(key, False).enabled is False

    def test_a_coordinator_named_wrong_is_invalid_and_one_of_nothing_is_not_found(
        self, work: WorkCoordinators, project: Project
    ):
        with as_person(MIA):
            for wrong in ("project", "task:1", "project:web", "project:1:a:b"):
                with pytest.raises(WorkInvalid):
                    work.get_coordinator(wrong)
            with pytest.raises(WorkNotFound):
                work.get_coordinator("project:999")
            with pytest.raises(WorkInvalid):
                work.configure_coordinator(
                    f"project:{project.id}", True, CoordinatorRecipe("")
                )

    def test_a_person_talks_to_their_coordinator_and_reads_its_log(
        self, work: WorkCoordinators, project: Project
    ):
        key = f"project:{project.id}"
        with as_person(MIA):
            with pytest.raises(WorkInvalid):
                work.talk_to_coordinator(key, "Are you on?")
            work.configure_coordinator(key, True)
            said = work.talk_to_coordinator(key, "What is left?")
            assert (said.kind, said.text, said.thread_id) == (
                "you",
                "What is left?",
                None,
            )
            log = work.read_coordinator_log(key)
            assert said.id in [e.id for e in log.entries]
            assert all(isinstance(e.details, dict) for e in log.entries)
            assert work.mark_coordinator_read(key, said.id).read_up_to == said.id
            assert work.read_coordinator_log(key, limit=1).read_up_to == said.id
            assert work.wake_coordinator(key).key == key
            with pytest.raises(WorkInvalid):
                work.talk_to_coordinator(key, "")
        with as_person(MAX):
            assert work.read_coordinator_log(key).entries == ()

    def test_a_person_opens_talks_in_and_closes_a_thread(
        self, work: WorkCoordinators, project: Project
    ):
        key = f"project:{project.id}"
        with as_person(MIA):
            work.configure_coordinator(key, True)
            thread = work.open_coordinator_thread(
                key, "Release", "Plan the release.", project_ids=(project.id,)
            )
            assert (thread.coordinator, thread.title, thread.status) == (
                key,
                "Release",
                "open",
            )
            assert thread.project_ids == (project.id,)
            assert [t.id for t in work.list_coordinator_threads(key)] == [thread.id]
            said = work.talk_to_coordinator(key, "And the docs?", thread.id)
            assert said.thread_id == thread.id
            log = work.read_coordinator_log(key, thread_id=thread.id)
            assert said.id in [e.id for e in log.entries]
            closed = work.close_coordinator_thread(key, thread.id)
            assert (closed.id, closed.status == "open") == (thread.id, False)
            with pytest.raises(WorkNotFound):
                work.read_coordinator_log(key, thread_id=999)
        with as_person(MAX), pytest.raises(WorkNotFound):
            work.close_coordinator_thread(key, thread.id)

    def test_a_coordinator_s_proposals_are_listed(
        self, work: WorkCoordinators, project: Project
    ):
        with as_person(MIA):
            assert work.list_coordinator_proposals(f"project:{project.id}") == []
            assert work.list_coordinator_proposals(f"workspace:{WS}") == []

    # Requests

    def test_a_person_settles_their_own_coordinator_s_requests(
        self, work: WorkCoordinators, service: WorkService, project: Project
    ):
        with as_person(MIA):
            work.configure_coordinator(f"project:{project.id}", True)
        approved = self._ask(service, MIA, project, self._task(service, project, MIA))
        declined = self._ask(service, MIA, project, self._task(service, project, MIA))
        with as_person(MAX):
            assert work.list_coordinator_requests(WS) == []
            with pytest.raises(WorkNotFound):
                work.approve_coordinator_request(WS, approved)
        with as_person(MIA):
            listed = {r.id: r for r in work.list_coordinator_requests(WS)}
            assert set(listed) == {approved, declined}
            mine = listed[approved]
            assert (mine.kind, mine.steps, mine.says, mine.yours, mine.may_approve) == (
                "steps",
                ("move:done",),
                "move it to Done",
                True,
                True,
            )
            assert (mine.coordinator, mine.workspace_id) == (
                f"project:{project.id}",
                WS,
            )
            done = work.approve_coordinator_request(WS, approved)
            assert (done.state, done.settled_by, done.workspace_id) == (
                "approved",
                MIA,
                WS,
            )
            no = work.decline_coordinator_request(WS, declined, "Not yet.")
            assert no.state == "declined"
            assert work.list_coordinator_requests(WS) == []
            answered = work.list_coordinator_requests(WS, 20)
            assert [(r.id, r.state) for r in answered] == [
                (declined, "declined"),
                (approved, "approved"),
            ]
            assert answered == service.list_coordinator_requests(WS, 20)
            assert [r.id for r in work.list_coordinator_requests(WS, 1)] == [declined]
            with pytest.raises(WorkInvalid):
                work.list_coordinator_requests(WS, 51)
            with pytest.raises(WorkInvalid):
                work.approve_coordinator_request(WS, approved)
            with pytest.raises(WorkNotFound):
                work.approve_coordinator_request(WS, 999)
        with as_person(MAX):
            assert work.list_coordinator_requests(WS, 20) == []

    # Masters

    def test_a_person_reads_starts_and_stops_their_own_master(
        self, work: WorkCoordinators
    ):
        with as_person(MIA):
            state = work.get_master(WS)
            assert (state.live, state.starting) == (False, False)
            # No agent session service here: the start is refused, saying why.
            with pytest.raises(WorkInvalid):
                work.start_master(WS)
            with pytest.raises(WorkInvalid):
                work.new_master(WS)
            assert work.stop_master(WS).live is False

    def test_a_person_reads_what_their_master_lost(
        self, work: WorkCoordinators, service: WorkService
    ):
        async def lost() -> None:
            organisation = await service.host.organisation(WS)
            await organisation.master_agent._sessions.save(
                MasterSession(
                    person_key(WS, MIA),
                    1,
                    "claude",
                    notice="Your Master lost its conversation.",
                    kept_sessions=("session-9", "session-8"),
                )
            )

        with as_service_account("engine"):
            service.host.run(lost)
        with as_person(MIA):
            state = work.get_master(WS)
        assert (state.notice, state.kept_session_ids) == (
            "Your Master lost its conversation.",
            ("session-9", "session-8"),
        )
        with as_person(MAX):
            state = work.get_master(WS)
        assert (state.notice, state.kept_session_ids) == (None, ())

    def test_a_person_answers_their_own_master_s_requests(
        self, work: WorkCoordinators, service: WorkService, project: Project
    ):
        task = self._task(service, project, MIA)
        denied = self._master_request(service, MIA, f"/api/work/tasks/{task}/notes")
        with as_person(MAX):
            assert work.list_master_requests(WS) == []
            for call in (
                lambda: work.deny_master_request(WS, denied),
                lambda: work.read_master_output(WS, denied),
            ):
                with pytest.raises(WorkNotFound):
                    call()
        with as_person(MIA):
            (listed,) = work.list_master_requests(WS)
            assert (listed.id, listed.state, listed.yours, listed.may_approve) == (
                denied,
                "pending",
                True,
                True,
            )
            assert listed.action == {
                "kind": "api",
                "method": "POST",
                "path": f"/api/work/tasks/{task}/notes",
                "body": {"body": "Seen."},
            }
            assert work.read_master_output(WS, denied) == ""
            answered = work.deny_master_request(WS, denied, "Not now.")
            assert (answered.state, answered.comment, answered.decided_by) == (
                "denied",
                "Not now.",
                MIA,
            )
            assert [r.state for r in work.list_master_requests(WS)] == ["denied"]
            with pytest.raises(WorkInvalid):
                work.approve_master_request(WS, denied)

    # Settings › Coordinators

    def test_the_settings_are_read_and_updated_once_per_version(
        self, work: WorkCoordinators, project: Project
    ):
        with as_person(MIA):
            settings = work.get_coordinator_settings(WS)
            assert settings.version == 0
            changed = work.update_coordinator_settings(
                WS,
                dataclasses.replace(
                    settings,
                    home_project=project.id,
                    quiet_minutes=settings.quiet_minutes + 5,
                ),
            )
            assert (changed.home_project, changed.quiet_minutes) == (
                project.id,
                settings.quiet_minutes + 5,
            )
            assert changed.version > settings.version
            assert work.get_coordinator_settings(WS) == changed
            with pytest.raises(WorkConflict):
                work.update_coordinator_settings(WS, settings)
            for wrong in (
                dataclasses.replace(changed, max_open_threads=0),
                dataclasses.replace(changed, home_project=999),
                dataclasses.replace(
                    changed, master_recipe=CoordinatorRecipe("claude", "no-such")
                ),
            ):
                with pytest.raises(WorkInvalid):
                    work.update_coordinator_settings(WS, wrong)
            assert work.get_coordinator_settings(WS) == changed

    # What the binding gives is what the service gives

    def test_each_read_gives_what_the_service_reads(
        self, work: WorkCoordinators, service: WorkService, project: Project
    ):
        key = f"project:{project.id}"
        self._ask(service, MIA, project, self._task(service, project, MIA))
        with as_person(MIA):
            work.configure_coordinator(key, True)
            thread = work.open_coordinator_thread(key, "Release", "Plan it.")
            work.talk_to_coordinator(key, "Hello")
            # Off, and settled, before the reads: a coordinator that runs changes its state between two reads.
            work.configure_coordinator(key, False)

            def settled() -> bool:
                first = service.get_coordinator(key)
                return not (first.live or first.starting) and (
                    service.get_coordinator(key) == first
                )

            wait_for(settled)
            reads: list[tuple[Any, Any]] = [
                (work.list_coordinators(WS), service.list_coordinators(WS)),
                (work.get_coordinator(key), service.get_coordinator(key)),
                (work.read_coordinator_log(key), service.read_coordinator_log(key)),
                (
                    work.read_coordinator_log(key, thread.id),
                    service.read_coordinator_log(key, thread.id),
                ),
                (
                    work.list_coordinator_threads(key),
                    service.list_coordinator_threads(key),
                ),
                (
                    work.list_coordinator_requests(WS),
                    service.list_coordinator_requests(WS),
                ),
                (work.get_master(WS), service.get_master(WS)),
                (work.list_master_requests(WS), service.list_master_requests(WS)),
                (
                    work.get_coordinator_settings(WS),
                    service.get_coordinator_settings(WS),
                ),
            ]
        for through, local in reads:
            assert through == local
