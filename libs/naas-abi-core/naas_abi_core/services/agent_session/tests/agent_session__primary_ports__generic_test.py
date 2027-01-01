"""The contracts of the ports that callers use: ``AgentSessions``, its
``Machines`` and ``Logins``, and ``TerminalStream``.

Each has two adapters: the service itself, in process, and the NATS client that
an engine without the service holds. Each contract runs on both, the client over a
local ``nats-server``, and compares what a caller gets with what the service
holds: a field that the wire loses fails here. The rules of each operation are in
the tests of the service. Needs ``nats-server`` on ``PATH``."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from naas_abi_core.services.agent_session.AgentSessionPorts import (
    TERMINAL_MESSAGE_BYTES,
    AccessRequestNotFoundError,
    AccessRequestNotOpenError,
    AgentSessions,
    AgentsStop,
    AgentsStoppedError,
    Answer,
    EventKind,
    InvalidContentError,
    NotTakenOverError,
    ProfileConflictError,
    ProfileExistsError,
    ProfileNotFoundError,
    ProfileReadOnlyError,
    RequestNotOpenError,
    SandboxPolicyConflictError,
    SessionClosedError,
    SessionNotFoundError,
    SessionState,
    TakeoverUnsupportedError,
    TerminalStream,
    TurnRunningError,
)
from naas_abi_core.services.agent_session.LoginPorts import (
    CLAUDE_CODE_TOKEN,
    ORGANISATION,
    InvalidLoginError,
    LoginNameTakenError,
    LoginNotFoundError,
)
from naas_abi_core.services.agent_session.MachinePorts import (
    EnrolRefusedError,
    MachineNotFoundError,
    MachineState,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    AllowedHost,
    HostPattern,
    SandboxPolicyDocument,
)
from naas_abi_core.services.agent_session.tests.agent_session_access_requests_test import (
    World,
)
from naas_abi_core.services.agent_session.tests.agent_session_takeover_test import (
    Reader,
    with_a_turn,
)
from naas_abi_core.services.agent_session.tests.login_support import login_world
from naas_abi_core.services.agent_session.tests.machine_support import (
    FACTS,
    as_api,
    as_user,
    machine_world,
)
from naas_abi_core.services.agent_session.tests.nats_support import Served
from naas_abi_core.services.agent_session.tests.support import (
    FAKE,
    FAKE_NO_MODE,
    FAKE_TUI,
    spec_of,
    wait_request,
    wait_state,
    wait_turn_end,
)
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.roles import PLATFORM_ADMIN
from naas_abi_core.services.iam.tests.authorization_contract import nats_server

Reach = Callable[[Any], Any]


class InProcess:
    @pytest.fixture
    def reach(self) -> Reach:
        """What a caller holds of a service."""
        return lambda service: service


class OverNATS:
    @pytest.fixture(scope="class")
    def nats_url(self) -> Iterator[str]:
        with nats_server() as url:
            yield url

    @pytest.fixture
    def reach(self, nats_url: str) -> Iterator[Reach]:
        served: list[Served] = []

        def client(service: Any) -> Any:
            served.append(Served(service, nats_url))
            return served[-1].client("api")

        yield client
        for each in served:
            each.stop()


# -- AgentSessions ----------------------------------------------------------------------


class GenericAgentSessionsTest:
    @pytest.fixture
    def world(self, tmp_path: Path) -> Iterator[World]:
        world = World(tmp_path, profiles=(FAKE, FAKE_NO_MODE, FAKE_TUI))
        yield world
        world.close()

    @pytest.fixture
    def sessions(self, world: World, reach: Reach) -> AgentSessions:
        return reach(world.service)

    @staticmethod
    def begun(world: World, sessions: AgentSessions, **options: Any) -> str:
        """A session of ``owen``, idle."""
        given = {"workspace_id": "ws-1", "profile_id": "fake", **options}
        session = sessions.start(**given)
        wait_state(world.service, session.id, "idle")
        return session.id

    def test_a_session_reads_as_the_service_holds_it(self, world, sessions):
        with world.call(world.owner):
            started = sessions.start(
                workspace_id="ws-1", profile_id="fake", title="Été", prompt="text tool"
            )
            assert (started.owner, started.title) == (world.owner.id, "Été")
            assert started.container == world.ws_1
            wait_state(world.service, started.id, "idle")
            held = world.service.get(started.id)
            assert self.public(sessions.get(started.id)) == self.public(held)
            [listed] = sessions.list(workspace_id="ws-1").items
            assert self.public(listed) == self.public(held)
            events = world.service.events(started.id, limit=1000)
            assert len(events) > 5
            assert sessions.events(started.id, limit=1000) == events
            assert sessions.events(started.id, after_seq=2, limit=2) == events[2:4]

    @staticmethod
    def public(session: Any) -> Any:
        """What a caller reads: the profile that the session copied and the names
        of the keys it got stay with the engine that runs it."""
        return replace(session, profile=None, keys_given=None)

    def test_the_pages_of_a_list(self, world, sessions):
        with world.call(world.owner):
            ids = [self.begun(world, sessions, title=f"n{n}") for n in range(3)]
            first = sessions.list(limit=2)
            assert [s.id for s in first.items] == [ids[2], ids[1]] and first.cursor
            last = sessions.list(limit=2, cursor=first.cursor)
            assert [s.id for s in last.items] == [ids[0]] and last.cursor is None
            sessions.stop(ids[0])
            stopped = sessions.list(state=SessionState.STOPPED)
            assert [s.id for s in stopped.items] == [ids[0]]
            assert sessions.list(workspace_id="ws-2").items == []

    def test_a_list_of_one_repository(self, world, sessions):
        with world.call(world.owner):
            on_main, on_x, _none = (self.begun(world, sessions) for _ in range(3))
        for session_id, branch in ((on_main, "main"), (on_x, "feat/x")):
            # As a start that cloned: no sandbox in this world.
            stored = world.service.store.get_session(session_id)
            world.service.store.put_session(
                stored.but(repository="acme/web", branch=branch)
            )

        def ids(listed: Any) -> list[str]:
            return [s.id for s in listed.items]

        with world.call(world.owner):
            assert ids(sessions.list(repository="acme/web")) == [on_x, on_main]
            assert ids(sessions.list(repository="acme/web", branch="main")) == [on_main]
            assert ids(sessions.list(repository="acme/api")) == []
        # Another person's list of the same repository has none of them.
        with world.call(world.h.user("someone-else")):
            assert ids(sessions.list(repository="acme/web")) == []
        root = world.h.user("root")
        world.h.attach(PLATFORM_ADMIN, root.id)
        with world.call(root):
            assert ids(sessions.list_all(repository="acme/web", branch="feat/x")) == [
                on_x
            ]

    def test_a_list_of_everyone_s_is_for_the_platform_s_admin(self, world, sessions):
        with world.call(world.owner):
            session_id = self.begun(world, sessions)
            assert sessions.list_all().items == []
        root = world.h.user("root")
        world.h.attach(PLATFORM_ADMIN, root.id)
        with world.call(root):
            assert [s.id for s in sessions.list_all().items] == [session_id]

    def test_an_admin_lists_the_live_sessions_and_ends_one(self, world, sessions):
        with world.call(world.owner):
            session_id = self.begun(world, sessions, title="Secret plan")
            assert sessions.list_live(workspace_id="ws-1") == []  # not an admin
        root = world.h.user("root")
        world.h.attach(PLATFORM_ADMIN, root.id)
        with world.call(root):
            [live] = sessions.list_live(workspace_id="ws-1")
            assert (live.id, live.state) == (session_id, SessionState.IDLE)
            assert "Secret" not in str(live)
            assert sessions.list_live(workspace_id="ws-2") == []
            assert sessions.stop(session_id).state == SessionState.STOPPED
            assert sessions.list_live(workspace_id="ws-1") == []

    def test_all_agents_are_stopped_and_allowed_again(self, world, sessions):
        root = world.h.user("root")
        world.h.attach(PLATFORM_ADMIN, root.id)
        with world.call(world.owner):
            session_id = self.begun(world, sessions)
            for refused in (sessions.agents_stop, lambda: sessions.stop_all_agents()):
                with pytest.raises((PermissionDeniedError, ResourceNotFoundError)):
                    refused()
        with world.call(root):
            assert sessions.agents_stop() == AgentsStop()
            stop = sessions.stop_all_agents("A leaked key")
            assert (stop.stopped, stop.by, stop.reason) == (
                True,
                root.id,
                "A leaked key",
            )
            assert stop.ended == 1 and stop.at is not None
            assert stop == world.service.agents_stop() == sessions.agents_stop()
        with world.call(world.owner):
            for refused in (
                lambda: sessions.prompt(session_id, "text"),
                lambda: sessions.resume(session_id),
                lambda: sessions.start(workspace_id="ws-1", profile_id="fake"),
            ):
                with pytest.raises(AgentsStoppedError):
                    refused()
        with world.call(root):
            again = sessions.allow_agents_again("It is over")
            assert (again.stopped, again.reason) == (False, "It is over")
            assert again == sessions.agents_stop()
        with world.call(world.owner):
            assert sessions.get(session_id).state == SessionState.STOPPED
            sessions.prompt(session_id, "text")

    def test_prompts_answers_and_cancels(self, world, sessions):
        with world.call(world.owner):
            session_id = self.begun(world, sessions)
            turn = sessions.prompt(session_id, "permission")
            request = wait_request(world.service, session_id, EventKind.PERMISSION)
            with pytest.raises(TurnRunningError):
                sessions.prompt(session_id, "more")
            with pytest.raises(RequestNotOpenError):
                sessions.answer(session_id, "no-such-request", Answer(option_id="x"))
            option = request.data["options"][0]["id"]
            sessions.answer(
                session_id, request.data["request_id"], Answer(option_id=option)
            )
            wait_turn_end(world.service, session_id, turn)
            question = sessions.prompt(session_id, [{"type": "text", "text": "wait"}])
            wait_state(world.service, session_id, "running")
            assert sessions.cancel(session_id) is True
            end = wait_turn_end(world.service, session_id, question)
            assert end.data["stop_reason"] == "cancelled"
            assert sessions.cancel(session_id) is False  # no turn now

    def test_a_stop_a_resume_and_a_close(self, world, sessions):
        with world.call(world.owner):
            session_id = self.begun(world, sessions)
            assert sessions.stop(session_id).state == SessionState.STOPPED
            assert isinstance(sessions.resume(session_id), SessionState)
            wait_state(world.service, session_id, "idle")
            assert sessions.close(session_id).state == SessionState.CLOSED
            with pytest.raises(SessionClosedError):
                sessions.prompt(session_id, "text")

    def test_a_stream_gives_the_stored_events_then_the_live_ones(self, world, sessions):
        with world.call(world.owner):
            session_id = self.begun(world, sessions)
            with sessions.stream(session_id, after_seq=1) as stream:
                first = stream.read(timeout=10)
                assert first is not None and first.seq == 2
                turn = sessions.prompt(session_id, "text")
                wait_turn_end(world.service, session_id, turn)
                sessions.close(session_id)
                got = [first, *stream]
            assert stream.ended
            stored = world.service.events(session_id, after_seq=1, limit=1000)
            assert got == stored  # each once, in order, until the closed status

    @pytest.mark.parametrize("pieces", [False, True], ids=["bytes", "pieces"])
    def test_a_file_reaches_the_session(self, world, sessions, pieces):
        data = bytes(range(256)) * 1200
        with world.call(world.owner):
            session_id = self.begun(world, sessions)
            link = sessions.add_file(
                session_id,
                name="report.pdf",
                content_type="application/pdf",
                data=iter([data[:1000], data[1000:]]) if pieces else data,
                size=len(data),
            )
        assert (link["type"], link["name"], link["size"]) == (
            "resource_link",
            "report.pdf",
            len(data),
        )
        assert Path(link["uri"].removeprefix("file://")).read_bytes() == data

    def test_a_session_of_someone_else_is_not_found(self, world, sessions):
        with world.call(world.owner):
            session_id = self.begun(world, sessions)
        with world.call(world.h.user("mallory")):
            for named in (session_id, "no-such-session"):
                for call in (
                    lambda named=named: sessions.get(named),
                    lambda named=named: sessions.events(named),
                    lambda named=named: sessions.stream(named),
                    lambda named=named: sessions.prompt(named, "text"),
                    lambda named=named: sessions.cancel(named),
                    lambda named=named: sessions.stop(named),
                    lambda named=named: sessions.resume(named),
                    lambda named=named: sessions.close(named),
                    lambda named=named: sessions.take_over(named),
                    lambda named=named: sessions.give_back(named),
                    lambda named=named: sessions.attach_terminal(
                        named, cols=80, rows=24
                    ),
                    lambda named=named: sessions.add_file(
                        named, name="a", content_type=None, data=b"a"
                    ),
                ):
                    with pytest.raises(SessionNotFoundError):
                        call()

    def test_the_profiles_of_a_workspace(self, world, sessions):
        spec = spec_of(FAKE, name="Reviewer", prompt="Read the change.\nSay why.")
        with world.call(world.admin):
            made = sessions.create_profile("reviewer", spec, workspace_id="ws-1")
            assert (made.id, made.spec, made.builtin) == ("reviewer", spec, False)
            held = world.service.get_profile("reviewer", workspace_id="ws-1")
            assert sessions.get_profile("reviewer", workspace_id="ws-1") == held
            assert held.profile == made
            with pytest.raises(ProfileExistsError):
                sessions.create_profile("reviewer", spec, workspace_id="ws-1")
            changed = sessions.update_profile(
                "reviewer",
                replace(spec, name="Second"),
                workspace_id="ws-1",
                version=made.version,
            )
            assert changed.spec.name == "Second" and changed.version > made.version
            with pytest.raises(ProfileConflictError):
                sessions.update_profile(
                    "reviewer", spec, workspace_id="ws-1", version=made.version
                )
            assert sessions.list_profiles(
                workspace_id="ws-1"
            ) == world.service.list_profiles(workspace_id="ws-1")
            with pytest.raises(ProfileReadOnlyError):
                sessions.delete_profile("fake", workspace_id="ws-1")
            sessions.delete_profile("reviewer", workspace_id="ws-1")
            with pytest.raises(ProfileNotFoundError):
                sessions.get_profile("reviewer", workspace_id="ws-1")

    def test_the_sandbox_policy_of_a_container(self, world, sessions):
        document = SandboxPolicyDocument(
            container=world.ws_1,
            allowed=(AllowedHost("api.example.com", port=8443, note="Été"),),
            blocked=(HostPattern("*.bad.example", port=22),),
        )
        with world.call(world.admin):
            assert sessions.get_sandbox_policy().version == 0
            saved = sessions.update_sandbox_policy(document, if_version=0)
            assert saved.document.allowed == document.allowed
            assert sessions.get_sandbox_policy() == saved.document
            assert sessions.get_sandbox_policy() == world.service.get_sandbox_policy()
            with pytest.raises(SandboxPolicyConflictError):
                sessions.update_sandbox_policy(document, if_version=0)
            effective = sessions.effective_sandbox_policy()
            held = world.service.effective_sandbox_policy()
            assert self.shown(effective) == self.shown(held)
            assert "api.example.com" in {r.host for r in effective.policy.rules}

    @staticmethod
    def shown(effective: Any) -> Any:
        """What a caller reads: whether a rule is limited to public addresses
        is for the engine, which writes it to the sandboxes."""
        rules = tuple(replace(r, public_only=False) for r in effective.policy.rules)
        return replace(effective, policy=replace(effective.policy, rules=rules))

    def test_direct_mode_is_the_organisation_s_switch(self, world, sessions):
        with world.call(world.owner):
            assert sessions.direct_mode(workspace_id="ws-1") is False
        world.save(
            world.org, SandboxPolicyDocument(container="", direct_on_machines=True)
        )
        with world.call(world.owner):
            assert sessions.direct_mode(workspace_id="ws-1") is True

    def test_the_access_requests_of_a_container(self, world, sessions):
        session = world.session("w1.a")
        asked = [world.ask(session, f"h{n}.example.com") for n in range(3)]
        with world.call(world.admin):
            page = sessions.list_access_requests(limit=2)
            held = world.service.list_access_requests(limit=2)
            assert len(page.items) == 2 and page.cursor
            assert [self.asked(r) for r in page.items] == [
                self.asked(r) for r in held.items
            ]
            rest = sessions.list_access_requests(limit=2, cursor=page.cursor)
            assert len(rest.items) == 1 and rest.cursor is None
            approved = sessions.answer_access(session.id, asked[0].id, approve=True)
            assert approved.state == "approved"
            rejected = sessions.answer_access(session.id, asked[1].id, approve=False)
            assert rejected.state == "rejected"
            with pytest.raises(AccessRequestNotOpenError):
                sessions.answer_access(session.id, asked[1].id, approve=True)
            with pytest.raises(AccessRequestNotFoundError):
                sessions.answer_access(session.id, "ar_none", approve=True)
            pending = sessions.list_access_requests(state="pending")
            assert [r.id for r in pending.items] == [asked[2].id]

    @staticmethod
    def asked(request: Any) -> Any:
        """What an approver reads: the backend's id of the request and the
        store's own fields stay with the engine."""
        return replace(request, chunk_id="", announced=False, version=0)


class TestAgentSessionsService(InProcess, GenericAgentSessionsTest):
    pass


class TestAgentSessionsNATSClient(OverNATS, GenericAgentSessionsTest):
    pass


# -- TerminalStream ----------------------------------------------------------------------


class GenericTerminalStreamTest:
    @pytest.fixture
    def world(self, tmp_path: Path) -> Iterator[World]:
        world = World(tmp_path, profiles=(FAKE, FAKE_TUI))
        with world.call(world.owner):
            yield world
        world.close()

    @pytest.fixture
    def sessions(self, world: World, reach: Reach) -> AgentSessions:
        return reach(world.service)

    @pytest.fixture
    def session_id(self, world: World, sessions: AgentSessions) -> str:
        """A session that its owner holds in a terminal."""
        session = with_a_turn(world.service)
        assert sessions.take_over(session.id).state == SessionState.TAKEN_OVER
        return session.id

    def test_the_keys_go_in_and_the_screen_comes_out(self, sessions, session_id):
        with sessions.attach_terminal(session_id, cols=100, rows=30) as tab:
            assert isinstance(tab, TerminalStream) and tab.id and not tab.ended
            screen = Reader(tab)
            assert screen.until_status(writer=True).state == "taken_over"
            screen.until("> ")
            assert tab.send(b"/size\r") is True
            screen.until("30 100")
            tab.resize(120, 40)
            screen.until("[redraw 40 120]")
            with pytest.raises(InvalidContentError):
                tab.send(b"x" * (TERMINAL_MESSAGE_BYTES + 1))
        sessions.give_back(session_id)

    def test_one_tab_writes_and_each_tab_sees(self, sessions, session_id):
        with (
            sessions.attach_terminal(session_id, cols=80, rows=24) as first,
            sessions.attach_terminal(session_id, cols=90, rows=20) as second,
        ):
            one, two = Reader(first), Reader(second)
            one.until_status(writer=True)
            two.until_status(writer=False)
            assert second.send(b"/echo not the writer\r") is False
            second.take_keyboard()
            two.until_status(writer=True)
            one.until_status(writer=False)
            assert second.send(b"/size\r")
            two.until("20 90")
            one.until("20 90")
        sessions.give_back(session_id)

    def test_the_end_is_the_last_message_and_stays(self, world, sessions, session_id):
        tab = sessions.attach_terminal(session_id, cols=80, rows=24)
        screen = Reader(tab).until("> ")
        tab.give_back()
        end = screen.until_end()
        assert end.reason == "button" and tab.ended
        assert tab.receive(timeout=1) == end
        assert tab.send(b"x") is False
        tab.close()
        tab.close()  # again: no harm
        wait_state(world.service, session_id, "idle")
        with pytest.raises(NotTakenOverError):
            sessions.attach_terminal(session_id, cols=80, rows=24)

    def test_a_receive_with_nothing_to_read_gives_none(self, sessions, session_id):
        with sessions.attach_terminal(session_id, cols=80, rows=24) as tab:
            Reader(tab).until("> ")
            while tab.receive(timeout=0.5) is not None:
                pass
        sessions.give_back(session_id)

    def test_an_agent_with_no_terminal_is_refused(self, world, sessions):
        session = with_a_turn(world.service, profile="fake")
        with pytest.raises(TakeoverUnsupportedError):
            sessions.take_over(session.id)


class TestTerminalStreamService(InProcess, GenericTerminalStreamTest):
    pass


class TestTerminalStreamNATSClient(OverNATS, GenericTerminalStreamTest):
    pass


# -- Machines ----------------------------------------------------------------------------


class GenericMachinesTest:
    @pytest.fixture
    def world(self, tmp_path: Path) -> Any:
        return machine_world(tmp_path)

    @pytest.fixture
    def machines(self, world: Any, reach: Reach) -> Any:
        return reach(world.service).machines

    @staticmethod
    def enrolled(world: Any, machines: Any, user: Any, **facts: str) -> Any:
        with as_user(user):
            code = machines.create_enrol_code()
        with as_api():
            return machines.enrol(code.code, **{**FACTS, **facts})

    def test_a_code_enrols_one_machine_once(self, world, machines):
        with as_user(world.alice):
            code = machines.create_enrol_code()
        assert code.code and code.expires_at.tzinfo is not None
        with as_api():
            enrolment = machines.enrol(code.code, **FACTS)
            with pytest.raises(EnrolRefusedError):
                machines.enrol(code.code, **FACTS)
        assert enrolment.key and enrolment.key_id
        assert enrolment.machine.owner == world.alice.id
        assert enrolment.machine.name == FACTS["name"]
        with as_user(world.alice):
            held = world.service.machines.get(enrolment.machine.id)
            assert self.public(machines.get(held.id)) == self.public(held)

    @staticmethod
    def public(machine: Any) -> Any:
        """What a caller reads: the store's version stays with the service."""
        return replace(machine, version=0)

    def test_the_pages_of_a_person_s_machines(self, world, machines):
        ids = [
            self.enrolled(world, machines, world.alice, name=f"Box {n}").machine.id
            for n in range(3)
        ]
        theirs = self.enrolled(world, machines, world.bob).machine.id
        with as_user(world.alice):
            first = machines.list(limit=2)
            held = world.service.machines.list(limit=2)
            assert len(first.items) == 2 and first.cursor
            assert [self.public(m) for m in first.items] == [
                self.public(m) for m in held.items
            ]
            rest = machines.list(limit=2, cursor=first.cursor)
            assert {m.id for m in [*first.items, *rest.items]} == set(ids)
            assert rest.cursor is None
            assert theirs not in {m.id for m in machines.list_all().items}
        with as_user(world.admin):
            assert {m.id for m in machines.list_all().items} == {*ids, theirs}

    def test_a_removal_can_be_done_again(self, world, machines):
        machine_id = self.enrolled(world, machines, world.alice).machine.id
        with as_user(world.alice):
            assert machines.remove(machine_id).state == MachineState.REMOVED
            assert machines.remove(machine_id).state == MachineState.REMOVED
            assert machines.list().items == []
            [kept] = machines.list(include_removed=True).items
            held = world.service.machines.get(machine_id)
            assert self.public(kept) == self.public(held)

    def test_a_machine_of_someone_else_is_not_found(self, world, machines):
        machine_id = self.enrolled(world, machines, world.alice).machine.id
        with as_user(world.bob):
            for named in (machine_id, "no-such-machine"):
                with pytest.raises(MachineNotFoundError):
                    machines.get(named)
                with pytest.raises(MachineNotFoundError):
                    machines.remove(named)


class TestMachinesService(InProcess, GenericMachinesTest):
    pass


class TestMachinesNATSClient(OverNATS, GenericMachinesTest):
    pass


# -- Logins ------------------------------------------------------------------------------


class GenericLoginsTest:
    @pytest.fixture
    def world(self, tmp_path: Path) -> Any:
        return login_world(tmp_path)

    @pytest.fixture
    def logins(self, world: Any, reach: Reach) -> Any:
        return reach(world.service).logins

    def test_the_logins_read_as_the_service_holds_them(self, world, logins):
        work = world.add(world.alice, "Work")
        world.clock.advance(1)
        world.add(world.alice, "Été")
        with as_user(world.alice):
            listed = logins.list_logins()
            assert [login.name for login in listed.logins] == ["Work", "Été"]
            held = world.service.logins.list_logins()
            assert listed.orders == held.orders
            assert [self.public(x) for x in listed.logins] == [
                self.public(x) for x in held.logins
            ]
            assert self.public(logins.get_login(work.id)) == self.public(held.logins[0])
            assert logins.list_logins(kind=CLAUDE_CODE_TOKEN).logins == listed.logins

    @staticmethod
    def public(login: Any) -> Any:
        """What a caller reads: the store's version stays with the service."""
        return replace(login, version=0)

    def test_a_rename_an_order_and_a_removal(self, world, logins):
        one, two = world.add(world.alice, "One"), world.add(world.alice, "Two")
        with as_user(world.alice):
            assert logins.rename_login(one.id, "First").name == "First"
            with pytest.raises(LoginNameTakenError):
                logins.rename_login(two.id, "First")
            wanted = [two.id, ORGANISATION, one.id]
            order = logins.set_order(CLAUDE_CODE_TOKEN, wanted)
            assert order.kind == CLAUDE_CODE_TOKEN  # the caller's own: not named
            assert order.entries == tuple(wanted)
            assert logins.list_logins().orders[CLAUDE_CODE_TOKEN] == tuple(wanted)
            with pytest.raises(InvalidLoginError):
                logins.set_order(CLAUDE_CODE_TOKEN, [one.id, one.id])
            logins.remove_login(one.id)
            assert [login.id for login in logins.list_logins().logins] == [two.id]
            with pytest.raises(LoginNotFoundError):
                logins.get_login(one.id)

    def test_the_usage_is_read_again(self, world, logins):
        login = world.add(world.alice)
        with as_user(world.alice):
            read = logins.refresh_usage(login.id)
            held = world.service.logins.get_login(login.id)
            assert self.public(read) == self.public(held)
            assert read.reading is not None

    def test_no_answer_has_a_token(self, world, logins):
        login = world.add(world.alice)
        token = world.token_of(world.alice, login.id).reveal()
        with as_user(world.alice):
            answers = [
                logins.list_logins(),
                logins.get_login(login.id),
                logins.rename_login(login.id, "Other"),
                logins.refresh_usage(login.id),
            ]
        assert token not in repr(answers)

    def test_a_login_of_someone_else_is_not_found(self, world, logins):
        login = world.add(world.alice)
        with as_user(world.bob):
            for call in (
                lambda: logins.get_login(login.id),
                lambda: logins.rename_login(login.id, "Mine"),
                lambda: logins.refresh_usage(login.id),
                lambda: logins.remove_login(login.id),
            ):
                with pytest.raises(LoginNotFoundError):
                    call()


class TestLoginsService(InProcess, GenericLoginsTest):
    pass


class TestLoginsNATSClient(OverNATS, GenericLoginsTest):
    pass
