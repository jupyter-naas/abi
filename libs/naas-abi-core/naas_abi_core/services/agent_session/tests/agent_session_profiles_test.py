"""Agent profiles: the workspace offer check at start, at a prompt and at a
resume; the profile copy a session keeps; the prompt methods; the credentials
of a profile; and the workspace profiles' operations with a real IAM."""

from __future__ import annotations

import json
import shlex
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    current_call_context,
    service_account,
    use_call_context,
)
from naas_abi_core.engine.engine_configuration.EngineConfiguration_AgentSessionService import (
    CLAUDE_CODE,
)
from naas_abi_core.services.agent_session.adapters.secondary.CredentialDeliveryAdapters import (
    CredentialDeliveryInMemoryAdapter,
    CredentialDeliveryLocalAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.profile_codec import (
    launch_profile_from_data,
    launch_profile_to_data,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    OfferCheckStaticAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    FeatureNotOfferedError,
    InvalidContentError,
    InvalidProfileError,
    ModelNotOfferedError,
    OfferNotReadError,
    Profile,
    ProfileConflictError,
    ProfileExistsError,
    ProfileNotFoundError,
    ProfileReadOnlyError,
    ServiceNotRunningError,
    SessionNotFoundError,
    SessionState,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import _prompt_meta
from naas_abi_core.services.agent_session.McpKeyPorts import WORK_TOOLS
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    AgentSessionOfferRefused,
    AgentSessionProfileCreated,
    AgentSessionProfileDeleted,
    AgentSessionProfileUpdated,
)
from naas_abi_core.services.agent_session.ProfilePorts import (
    RESERVED_META_KEYS,
    ProfileSpec,
    Program,
    SecretSlot,
    check_program,
    check_spec,
    secret_key_name,
    spec_from_input,
)
from naas_abi_core.services.agent_session.ProfileService import ProfileCatalog
from naas_abi_core.services.agent_session.tests.support import (
    FAKE,
    FAKE_MODEL,
    build,
    catalog,
    of_kind,
    program_of,
    spec_of,
    wait_for,
    wait_state,
    wait_turn_end,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.roles import ADMIN, MEMBER
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam, wire
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness

OTHER_MODEL = "other-model"


def _first_turn(service: Any, session_id: str) -> str:
    return wait_for(  # type: ignore[return-value]
        lambda: (
            service.store.get_session(session_id).current_turn_id
            or next(
                (
                    e.turn_id
                    for e in of_kind(service, session_id, EventKind.TURN_START)
                    if e.turn_id
                ),
                None,
            )
        ),
        what="the first turn",
    )


def _opened(service: Any) -> list[Any]:
    """The launches of the in-memory transport."""
    return service.runner.transport.opened


def _offer_errors(service: Any, session_id: str) -> list[dict[str, Any]]:
    return [
        e.data
        for e in of_kind(service, session_id, EventKind.ERROR)
        if e.data.get("code") == "offer_refused"
    ]


@pytest.fixture
def emitted():
    """The audit events the services emit."""
    seen: list[Any] = []
    return seen


def _recording(service: Any, seen: list[Any]) -> Any:
    original = service._emit

    def emit(event: Any) -> None:
        seen.append(event)
        original(event)

    service._emit = emit
    service.runner.audit = emit
    service.profile_ops._emit = emit
    return service


# -- the offer check ---------------------------------------------------------------------


def test_a_start_with_a_model_the_workspace_does_not_offer_is_refused_at_once(
    tmp_path: Path, emitted: list[Any]
):
    offers = OfferCheckStaticAdapter(models={OTHER_MODEL})
    service = _recording(build(tmp_path, offers=offers), emitted)
    service.start_runner("engine-1")
    try:
        with pytest.raises(ModelNotOfferedError) as refused:
            service.start(workspace_id="ws-1", profile_id="fake", prompt="hello")
        assert refused.value.status == 403
        assert refused.value.code == "MODEL_NOT_OFFERED"
        assert FAKE_MODEL in str(refused.value)
        # No session, and no agent: the transport was never called.
        assert service.store.list_sessions().items == []
        assert _opened(service) == []
        audit = [e for e in emitted if isinstance(e, AgentSessionOfferRefused)]
        assert [(e.model, e.reason, e.at) for e in audit] == [
            (FAKE_MODEL, "model_not_offered", "start")
        ]
    finally:
        service.stop_runner()


def test_a_workspace_without_the_feature_refuses_a_start(tmp_path: Path):
    service = build(tmp_path, offers=OfferCheckStaticAdapter(feature=False))
    service.start_runner("engine-1")
    try:
        with pytest.raises(FeatureNotOfferedError) as refused:
            service.start(workspace_id="ws-1", profile_id="fake")
        assert refused.value.status == 403
        assert service.store.list_sessions().items == []
    finally:
        service.stop_runner()


def test_with_no_offer_check_adapter_every_start_is_refused(tmp_path: Path):
    service = build(tmp_path)
    service.offers = None  # no host registered its check: fail closed
    service.start_runner("engine-1")
    try:
        with pytest.raises(ServiceNotRunningError, match="no offer check") as refused:
            service.start(workspace_id="ws-1", profile_id="fake")
        assert refused.value.status == 503  # not ready: nobody said no
        service.register_offer_check(OfferCheckStaticAdapter())
        session = service.start(workspace_id="ws-1", profile_id="fake")
        wait_state(service, session.id, "idle")
    finally:
        service.stop_runner()


def test_an_offer_that_cannot_be_read_refuses(tmp_path: Path):
    """As not known: nobody said no."""

    class Broken(OfferCheckStaticAdapter):
        def model_offered(self, container: str | None, model: str) -> bool:
            raise RuntimeError("the offer store is away")

    service = build(tmp_path, offers=Broken())
    service.start_runner("engine-1")
    try:
        with pytest.raises(OfferNotReadError, match="could not be read"):
            service.start(workspace_id="ws-1", profile_id="fake")
        assert service.store.list_sessions().items == []
    finally:
        service.stop_runner()


class _Unread(OfferCheckStaticAdapter):
    """An offer whose next ``fails`` reads fail, after ``good`` of them."""

    good, fails = 0, 0

    def feature_offered(self, container: str | None) -> bool:
        if self.good:
            self.good -= 1
        elif self.fails:
            self.fails -= 1
            raise RuntimeError("the offer store is away")
        return super().feature_offered(container)


@pytest.mark.parametrize("known", ["not registered", "not read"])
@pytest.mark.parametrize("call", ["resume", "prompt"])
def test_a_resume_before_the_offer_is_known_is_refused_and_works_later(
    tmp_path: Path, emitted: list[Any], call: str, known: str
):
    """The call itself says so: no error event, no refusal in the audit, and the
    session is as it was."""
    offers = _Unread()
    service = _recording(build(tmp_path, offers=offers), emitted)
    service.start_runner("engine-1")
    try:
        session = service.start(workspace_id="ws-1", profile_id="fake")
        wait_state(service, session.id, "idle")
        service.stop(session.id)
        if known == "not registered":
            service.offers = None
        else:
            offers.fails = 1

        def again() -> Any:
            if call == "resume":
                return service.resume(session.id)
            return service.prompt(session.id, "text")

        with pytest.raises(ServiceNotRunningError) as refused:
            again()
        assert refused.value.status == 503
        assert isinstance(refused.value, OfferNotReadError) is (known == "not read")
        assert service.store.get_session(session.id).state == SessionState.STOPPED
        service.register_offer_check(offers)
        again()
        wait_for(
            lambda: service.store.get_session(session.id).state == SessionState.IDLE,
            what="the agent again",
        )
        assert _offer_errors(service, session.id) == []
        assert [e for e in emitted if isinstance(e, AgentSessionOfferRefused)] == []
    finally:
        service.stop_runner()


@pytest.mark.parametrize("call", ["resume", "prompt"])
def test_the_yes_of_an_accepted_call_counts_when_the_next_read_fails(
    tmp_path: Path, call: str
):
    offers = _Unread()
    service = build(tmp_path, offers=offers)
    service.start_runner("engine-1")
    try:
        session = service.start(workspace_id="ws-1", profile_id="fake")
        wait_state(service, session.id, "idle")
        service.stop(session.id)
        offers.good, offers.fails = 1, 1
        if call == "resume":
            service.resume(session.id)
        else:
            turn = service.prompt(session.id, "text")
            ended = wait_turn_end(service, session.id, turn)
            assert ended.data["stop_reason"] == "end_turn"
        wait_for(
            lambda: service.store.get_session(session.id).state == SessionState.IDLE,
            what="the agent again",
        )
        assert offers.fails == 0
        assert _offer_errors(service, session.id) == []
    finally:
        service.stop_runner()


def test_a_read_of_the_runner_alone_that_fails_is_no_refusal_in_the_audit(
    tmp_path: Path, emitted: list[Any]
):
    """A bring-up that no call asked for starts no agent, and nobody said no."""
    offers = _Unread()
    service = _recording(build(tmp_path, offers=offers), emitted)
    service.start_runner("engine-1")
    try:
        session = service.start(workspace_id="ws-1", profile_id="fake")
        wait_state(service, session.id, "idle")
        service.stop(session.id)
        offers.fails = 1
        service.runner.resume(service.store.get_session(session.id))
        error = wait_for(lambda: _offer_errors(service, session.id), what="error")[0]
        assert error["reason"] == "OFFER_NOT_READ"
        assert [e for e in emitted if isinstance(e, AgentSessionOfferRefused)] == []
    finally:
        service.stop_runner()


def test_the_development_setting_turns_the_check_off(tmp_path: Path):
    service = build(tmp_path)
    service.offers = None
    service.offer_check = False
    service.start_runner("engine-1")
    try:
        session = service.start(workspace_id="ws-1", profile_id="fake")
        wait_state(service, session.id, "idle")
    finally:
        service.stop_runner()


def test_an_offer_removed_after_the_start_refuses_the_next_prompt(
    tmp_path: Path, emitted: list[Any]
):
    offers = OfferCheckStaticAdapter()
    service = _recording(build(tmp_path, offers=offers), emitted)
    service.start_runner("engine-1")
    try:
        session = service.start(workspace_id="ws-1", profile_id="fake")
        wait_state(service, session.id, "idle")
        offers.models = frozenset({OTHER_MODEL})
        turn = service.prompt(session.id, "text")
        error = wait_for(lambda: _offer_errors(service, session.id), what="refusal")[0]
        assert error["reason"] == "MODEL_NOT_OFFERED"
        assert FAKE_MODEL in error["message"]
        assert error.get("turn_id") == turn
        # No turn ran: no turn_start, no text, and the session takes prompts.
        assert of_kind(service, session.id, EventKind.TURN_START) == []
        assert of_kind(service, session.id, EventKind.TEXT) == []
        wait_for(
            lambda: service.store.get_session(session.id).current_turn_id is None,
            what="the reserved turn cleared",
        )
        assert [e.at for e in emitted if isinstance(e, AgentSessionOfferRefused)] == [
            "prompt"
        ]
        offers.models = None
        turn = service.prompt(session.id, "text")
        assert (
            wait_turn_end(service, session.id, turn).data["stop_reason"] == "end_turn"
        )
    finally:
        service.stop_runner()


def test_an_offer_removed_refuses_a_resume_and_a_prompt_on_a_stopped_session(
    tmp_path: Path,
):
    offers = OfferCheckStaticAdapter()
    service = build(tmp_path, offers=offers)
    service.start_runner("engine-1")
    try:
        session = service.start(workspace_id="ws-1", profile_id="fake", prompt="exit")
        wait_state(service, session.id, "stopped")
        opened = len(_opened(service))
        offers.feature = False
        service.resume(session.id)
        wait_for(lambda: _offer_errors(service, session.id), what="the resume refusal")
        assert _offer_errors(service, session.id)[0]["reason"] == "FEATURE_NOT_OFFERED"
        wait_state(service, session.id, "stopped")
        service.prompt(session.id, "text")
        wait_for(
            lambda: len(_offer_errors(service, session.id)) == 2,
            what="the prompt refusal",
        )
        wait_state(service, session.id, "stopped")
        # No agent started for either.
        assert len(_opened(service)) == opened
    finally:
        service.stop_runner()


class _GatedOffers(OfferCheckStaticAdapter):
    """Its answers to the runner wait while ``gate`` is clear: a prompt comes
    meanwhile. The calls of the test, on its own thread, read it at once."""

    def __init__(self) -> None:
        super().__init__()
        self.gate = threading.Event()
        self.gate.set()
        self.waiting = threading.Event()

    def feature_offered(self, container: str | None) -> bool:
        runner = threading.current_thread() is not threading.main_thread()
        if runner and not self.gate.is_set():
            self.waiting.set()
            assert self.gate.wait(10)
        return super().feature_offered(container)


def test_a_prompt_during_a_refused_resume_gets_the_refusal(tmp_path: Path):
    offers = _GatedOffers()
    service = build(tmp_path, offers=offers)
    service.start_runner("engine-1")
    try:
        session = service.start(workspace_id="ws-1", profile_id="fake", prompt="exit")
        wait_state(service, session.id, "stopped")
        opened = len(_opened(service))
        offers.feature = False
        offers.gate.clear()
        service.resume(session.id)
        assert offers.waiting.wait(10)  # the resume reads the offer
        turn = service.prompt(session.id, "text")  # reserved meanwhile
        offers.gate.set()
        error = wait_for(lambda: _offer_errors(service, session.id), what="refusal")[0]
        # The refusal is the reserved turn's: it ends there, with no turn_start.
        assert error.get("turn_id") == turn
        assert error["reason"] == "FEATURE_NOT_OFFERED"
        assert of_kind(service, session.id, EventKind.TURN_START)[-1].turn_id != turn
        wait_state(service, session.id, "stopped")
        assert len(_opened(service)) == opened
        # The session takes a prompt again once the feature is offered.
        offers.feature = True
        again = service.prompt(session.id, "text")
        assert (
            wait_turn_end(service, session.id, again).data["stop_reason"] == "end_turn"
        )
    finally:
        service.stop_runner()


# -- the profile copy, the prompt methods, the credentials -------------------------------


def _with_prompt(prompt: str, method: str) -> Profile:
    return Profile(
        id="prompted",
        command=FAKE.command,
        mode="default",
        name="Prompted",
        prompt=prompt,
        prompt_method=method,
    )


def test_acp_meta_gives_the_prompt_as_the_system_prompt(tmp_path: Path):
    profile = _with_prompt("Answer in French.", "acp_meta")
    service = build(tmp_path, profiles=(profile,))
    service.start_runner("engine-1")
    try:
        session = service.start(
            workspace_id="ws-1", profile_id="prompted", prompt="system"
        )
        turn = _first_turn(service, session.id)
        wait_turn_end(service, session.id, turn)
        said = "".join(
            e.data["text"] for e in of_kind(service, session.id, EventKind.TEXT)
        )
        assert '"append": "Answer in French."' in said
    finally:
        service.stop_runner()


ALLOW_ABI = {"claudeCode": {"options": {"allowedTools": ["mcp__abi"]}}}


def _meta_said(service: Any, profile_id: str) -> Any:
    session = service.start(workspace_id="ws-1", profile_id=profile_id, prompt="meta")
    wait_turn_end(service, session.id, _first_turn(service, session.id))
    said = "".join(e.data["text"] for e in of_kind(service, session.id, EventKind.TEXT))
    return json.loads(said)["meta"], session


def test_a_work_agent_s_profile_gets_its_program_s_tools_meta(tmp_path: Path):
    """A profile that names a work tool group gets its program's ``tools_meta``
    in ``session/new`` (with the prompt's ``systemPrompt``), and its session's
    copy keeps it; another profile of the same program does not get it."""
    profile = _with_prompt("Coordinate.", "acp_meta")
    program = program_of(profile, tools_meta=ALLOW_ABI)
    profiles = ProfileCatalog(
        programs=[program],
        builtins=[
            ("coordinator", spec_of(profile, tools=("coordinator", "ask"))),
            ("plain", spec_of(profile, tools=("ask",))),
        ],
    )
    service = build(tmp_path, profiles=profiles)
    service.start_runner("engine-1")
    try:
        meta, session = _meta_said(service, "coordinator")
        assert meta == {**ALLOW_ABI, "systemPrompt": {"append": "Coordinate."}}
        stored = service.store.get_session(session.id)
        assert stored is not None and stored.profile is not None
        assert stored.profile.meta == ALLOW_ABI
        plain, _ = _meta_said(service, "plain")
        assert plain == {"systemPrompt": {"append": "Coordinate."}}
    finally:
        service.stop_runner()


WORKSPACE = "abi:nexus:organization/o/nexus:workspace/ws-1"
PROJECT = f"{WORKSPACE}/work:project/7"


@pytest.mark.parametrize(
    "container, tools, machine_id, given",
    [
        (PROJECT, ("ask_agent",), None, "task"),
        (PROJECT, (), None, "task"),
        (WORKSPACE, ("ask_agent",), None, None),
        (PROJECT, ("coordinator",), None, "work"),
        (PROJECT, ("ask_agent",), "m-1", None),  # a machine gets no ABI tool
    ],
)
def test_a_run_s_session_gets_the_task_tools_meta_of_its_program(
    container: str, tools: tuple[str, ...], machine_id: str | None, given: str | None
):
    """The Work tools of the session's own task are allowed one by one: a
    profile with ``ask_agent`` never gets the whole server. The stored copy of
    the profile keeps the setting."""
    program = program_of(
        FAKE, tools_meta={"of": "work"}, task_tools_meta={"of": "task"}
    )
    catalog = ProfileCatalog(
        programs=[program], builtins=[("p", spec_of(FAKE, tools=tools))]
    )
    profile = launch_profile_from_data(
        launch_profile_to_data(catalog.resolve("p", "ws-1"))
    )
    assert profile is not None
    session: Any = SimpleNamespace(container=container, machine_id=machine_id)
    assert _prompt_meta(profile, session) == ({"of": given} if given else {})


@pytest.mark.parametrize(
    "container, tools",
    [(WORKSPACE, ()), (PROJECT, ("ask_agent",)), (PROJECT, ("coordinator",))],
    ids=["a session", "a run", "a work agent"],
)
def test_every_session_of_claude_code_adds_no_co_author_line(container, tools):
    """Under the options that allow ABI's tools, which stay as they are."""
    program = program_of(
        FAKE,
        session_meta=CLAUDE_CODE["session_meta"],
        tools_meta=CLAUDE_CODE["tools_meta"],
        task_tools_meta=CLAUDE_CODE["task_tools_meta"],
    )
    check_program(program)
    catalog = ProfileCatalog(
        programs=[program], builtins=[("p", spec_of(FAKE, tools=tools))]
    )
    session: Any = SimpleNamespace(container=container, machine_id=None)
    meta = _prompt_meta(catalog.resolve("p", "ws-1"), session)

    options = meta["claudeCode"]["options"]
    assert options.pop("settings") == {"attribution": {"commit": "", "pr": ""}}
    given = {(): None, ("ask_agent",): "task_tools_meta"}.get(tools, "tools_meta")
    assert options == (CLAUDE_CODE[given]["claudeCode"]["options"] if given else {})
    # The configuration itself is never changed by a session.
    assert "settings" not in CLAUDE_CODE["tools_meta"]["claudeCode"]["options"]


def test_the_terminal_of_claude_code_adds_no_co_author_line():
    script = CLAUDE_CODE["terminal"][2]
    _, settings = shlex.split(script.split("&& exec ")[1])[-2:]
    assert json.loads(settings) == {"attribution": {"commit": "", "pr": ""}}


def test_claude_code_allows_the_task_tools_and_no_other_tool_of_abi():
    allowed = CLAUDE_CODE["task_tools_meta"]["claudeCode"]["options"]["allowedTools"]
    assert allowed == [f"mcp__abi__{tool}" for tool in WORK_TOOLS]
    assert "mcp__abi" not in allowed


@pytest.mark.parametrize(
    "meta",
    [
        {"claudeCode": {"options": {"env": {"X": "sk-ant-" + "a" * 40}}}},
        {"big": "x" * 5000},
        {"not": object()},
    ],
)
def test_a_program_s_tools_meta_holds_no_secret(meta: Any):
    with pytest.raises(ValueError, match="tools_meta"):
        check_program(program_of(FAKE, tools_meta=meta))
    with pytest.raises(ValueError, match="task_tools_meta"):
        check_program(program_of(FAKE, task_tools_meta=meta))


@pytest.mark.parametrize("key", RESERVED_META_KEYS)
def test_a_program_s_tools_meta_names_no_parameter_of_session_new(key: str):
    """A key the ACP client takes as a parameter would fail the start (``cwd``)
    or set that parameter (``system_prompt``): refused at load."""
    meta = {**ALLOW_ABI, key: "x"}
    with pytest.raises(ValueError, match=f"tools_meta cannot hold {key}"):
        check_program(program_of(FAKE, tools_meta=meta))


def test_the_reserved_keys_are_every_parameter_of_session_new_and_load():
    import inspect

    from acp import ClientSideConnection

    named = {
        name
        for method in (
            ClientSideConnection.new_session,
            ClientSideConnection.load_session,
        )
        for name, parameter in inspect.signature(method).parameters.items()
        if name != "self" and parameter.kind is not inspect.Parameter.VAR_KEYWORD
    }
    assert named <= set(RESERVED_META_KEYS)


@pytest.mark.parametrize("other", ["list_agents", "ask_agent"])
@pytest.mark.parametrize("group", ["coordinator", "master"])
def test_a_work_agent_s_profile_reaches_no_other_agent(group: str, other: str):
    """A work agent calls ABI's tools with no permission request: its profile
    never names a tool that reaches another agent."""
    profile = _with_prompt("Coordinate.", "acp_meta")
    programs = {profile.id: program_of(profile, tools_meta=ALLOW_ABI)}
    with pytest.raises(InvalidProfileError, match="calls ABI's tools unasked"):
        check_spec(spec_of(profile, tools=(group, "ask", other)), programs)
    assert check_spec(spec_of(profile, tools=(group, "ask")), programs) is not None
    assert check_spec(spec_of(profile, tools=(other, "ask")), programs) is not None


def test_first_prompt_puts_the_prompt_before_the_first_prompt_only(tmp_path: Path):
    profile = _with_prompt("Answer in French.", "first_prompt")
    service = build(tmp_path, profiles=(profile,))
    service.start_runner("engine-1")
    try:
        session = service.start(
            workspace_id="ws-1", profile_id="prompted", prompt="hello"
        )
        wait_turn_end(service, session.id, _first_turn(service, session.id))
        turn = service.prompt(session.id, "again")
        wait_turn_end(service, session.id, turn)
        said = [e.data["text"] for e in of_kind(service, session.id, EventKind.TEXT)]
        assert said[0].startswith("echo: Answer in French.") and "hello" in said[0]
        assert said[-1] == "echo: again"
    finally:
        service.stop_runner()


def test_first_prompt_stays_pending_when_the_first_prompt_fails(tmp_path: Path):
    profile = _with_prompt("Answer in French.", "first_prompt")
    service = build(tmp_path, profiles=(profile,))
    service.start_runner("engine-1")
    try:
        session = service.start(
            workspace_id="ws-1", profile_id="prompted", prompt="error"
        )
        first = _first_turn(service, session.id)
        assert wait_turn_end(service, session.id, first).data["stop_reason"] == "error"
        turn = service.prompt(session.id, "again")
        wait_turn_end(service, session.id, turn)
        said = [e.data["text"] for e in of_kind(service, session.id, EventKind.TEXT)]
        # The agent never took the first prompt: the next one has the profile's.
        assert said[-1] == "echo: Answer in French. again"
    finally:
        service.stop_runner()


def test_a_session_keeps_its_profile_copy_when_the_profile_changes(tmp_path: Path):
    service = build(tmp_path)
    spec = spec_of(FAKE, prompt="First prompt.")
    service.create_profile("mine", spec, workspace_id="ws-1")
    service.start_runner("engine-1")
    try:
        session = service.start(workspace_id="ws-1", profile_id="mine")
        wait_state(service, session.id, "idle")
        service.update_profile(
            "mine", spec_of(FAKE, prompt="Second prompt."), workspace_id="ws-1"
        )
        kept = service.store.get_session(session.id).profile
        assert kept is not None and kept.prompt == "First prompt."
        service.delete_profile("mine", workspace_id="ws-1")
        # The session still runs on its copy.
        turn = service.prompt(session.id, "text")
        assert (
            wait_turn_end(service, session.id, turn).data["stop_reason"] == "end_turn"
        )
    finally:
        service.stop_runner()


def test_a_profile_with_secrets_gets_them_from_the_delivery_and_gives_them_back(
    tmp_path: Path,
):
    keyed = Profile(
        id="keyed",
        command=FAKE.command,
        mode="default",
        secrets=(("FAKE_KEY", "fake-provider", "WORKSPACE_FAKE_KEY"),),
    )
    value = "test-value-not-real"
    delivery = CredentialDeliveryInMemoryAdapter({"WORKSPACE_FAKE_KEY": value})
    service = build(tmp_path, profiles=(keyed,), credentials=delivery)
    service.start_runner("engine-1")
    try:
        session = service.start(workspace_id="ws-1", profile_id="keyed")
        wait_state(service, session.id, "idle")
        opened = _opened(service)[-1]
        assert opened.secret_env == {"FAKE_KEY": value}
        assert value not in repr(opened)  # never in a log line
        assert [s for s, _p in delivery.launched] == [session.id]
        service.close(session.id)
        wait_for(lambda: delivery.revoked == [session.id], what="the revoke")
    finally:
        service.stop_runner()


def test_a_profile_with_secrets_and_no_delivery_fails_its_start(tmp_path: Path):
    keyed = Profile(
        id="keyed",
        command=FAKE.command,
        secrets=(("FAKE_KEY", "fake-provider", "WORKSPACE_FAKE_KEY"),),
    )
    service = build(tmp_path, profiles=(keyed,))
    service.start_runner("engine-1")
    try:
        session = service.start(workspace_id="ws-1", profile_id="keyed")
        wait_state(service, session.id, "failed")
        assert _opened(service) == []
    finally:
        service.stop_runner()


def test_on_an_enrolled_machine_the_slots_name_the_nodes_credentials():
    program = Program(
        id="coder",
        command="coder-acp",
        model_env="CODER_MODEL",
        models={FAKE_MODEL: "own"},
        secrets=(
            SecretSlot(name="model_key", env="ANTHROPIC_API_KEY", provider="anthropic"),
            SecretSlot(name="git", env="GH_TOKEN", provider="github", required=False),
        ),
        machine_credentials=("GH_HOST",),
    )
    filled = ProfileCatalog(
        programs=[program],
        builtins=[
            (
                "coder",
                ProfileSpec(
                    name="Coder",
                    program="coder",
                    model=FAKE_MODEL,
                    secrets={"model_key": "ORGANISATION_KEY"},
                ),
            )
        ],
    ).resolve("coder", None)
    # The node gives these by name; no secret name or value of the workspace.
    assert filled.placement["credentials"] == "GH_HOST,ANTHROPIC_API_KEY"
    assert "ORGANISATION_KEY" not in filled.placement["credentials"]


def test_the_local_delivery_is_for_single_user_development_only():
    with pytest.raises(ValueError):
        CredentialDeliveryLocalAdapter(single_user_development=False)
    CredentialDeliveryLocalAdapter(single_user_development=True)


# -- the operations, without IAM ---------------------------------------------------------


def test_a_profile_is_created_updated_and_deleted_at_its_version(
    tmp_path: Path, emitted: list[Any]
):
    service = _recording(build(tmp_path), emitted)
    created = service.create_profile("mine", spec_of(FAKE), workspace_id="ws-1")
    assert (created.version, created.workspace_id, created.builtin) == (
        1,
        "ws-1",
        False,
    )
    with pytest.raises(ProfileExistsError):
        service.create_profile("mine", spec_of(FAKE), workspace_id="ws-1")
    with pytest.raises(ProfileExistsError):
        service.create_profile("fake", spec_of(FAKE), workspace_id="ws-1")
    updated = service.update_profile(
        "mine", spec_of(FAKE, prompt="New."), workspace_id="ws-1", version=1
    )
    assert updated.version == 2
    with pytest.raises(ProfileConflictError):
        service.update_profile("mine", spec_of(FAKE), workspace_id="ws-1", version=1)
    with pytest.raises(ProfileReadOnlyError):
        service.update_profile("fake", spec_of(FAKE), workspace_id="ws-1")
    with pytest.raises(ProfileReadOnlyError):
        service.delete_profile("fake", workspace_id="ws-1")
    with pytest.raises(ProfileConflictError):
        service.delete_profile("mine", workspace_id="ws-1", version=1)
    service.delete_profile("mine", workspace_id="ws-1", version=2)
    with pytest.raises(ProfileNotFoundError):
        service.get_profile("mine", workspace_id="ws-1")
    # Another workspace never sees it.
    service.create_profile("mine", spec_of(FAKE), workspace_id="ws-1")
    assert [v.profile.id for v in service.list_profiles(workspace_id="ws-2")] == [
        "fake",
        "fake-auto",
    ]
    assert [type(e) for e in emitted] == [
        AgentSessionProfileCreated,
        AgentSessionProfileUpdated,
        AgentSessionProfileDeleted,
        AgentSessionProfileCreated,
    ]


def test_a_profile_with_a_model_its_program_does_not_run_is_invalid(tmp_path: Path):
    service = build(tmp_path)
    with pytest.raises(InvalidProfileError):
        service.create_profile(
            "mine", spec_of(FAKE, model=OTHER_MODEL), workspace_id="ws-1"
        )
    with pytest.raises(InvalidProfileError):
        service.create_profile(
            "mine", spec_of(FAKE, program="unknown"), workspace_id="ws-1"
        )


def _joined(*parts: str) -> str:
    return "".join(parts)


def _a_token() -> str:
    """A key-like value, built here: no key is written in the source."""
    return _joined("sk", "-", "ant", "-", "api03", "-", "Ab3" * 16)


@pytest.mark.parametrize(
    "value",
    [
        _a_token(),
        _joined("gh", "p_", "a1B2" * 9),
        "A" * 20 + "b9" * 10,  # a long run with no separator
        "a value, not a name",
    ],
)
def test_a_secret_slot_takes_a_name_never_a_value(tmp_path: Path, value: str):
    service = build(tmp_path, profiles=catalog(FAKE))
    keyed = Profile(id="keyed", command=FAKE.command, secrets=(("K", "p", "N"),))
    programs = {"keyed": program_of(keyed)}
    spec = spec_of(keyed, secrets={"slot_0": value})
    with pytest.raises(InvalidProfileError) as refused:
        check_spec(spec, programs)
    assert value not in str(refused.value)  # the message never repeats it
    assert not secret_key_name(value)
    with pytest.raises(InvalidProfileError):
        service.create_profile(
            "mine", spec_of(FAKE, secrets={"x": value}), workspace_id="ws-1"
        )


@pytest.mark.parametrize(
    "name", ["ANTHROPIC_API_KEY", "module.name/ANTHROPIC_API_KEY", "team:model-key"]
)
def test_a_secret_slot_takes_the_secret_services_names(name: str):
    keyed = Profile(id="keyed", command=FAKE.command, secrets=(("K", "p", "N"),))
    spec = spec_of(keyed, secrets={"slot_0": name})
    assert secret_key_name(name)
    assert check_spec(spec, {"keyed": program_of(keyed)}) is not None


def test_runs_local_needs_single_user_development(tmp_path: Path):
    local = spec_of(FAKE, runs="local")
    with pytest.raises(InvalidProfileError, match="single-user development"):
        build(tmp_path).create_profile("mine", local, workspace_id="ws-1")
    with pytest.raises(ValueError, match="single-user development"):  # at load
        ProfileCatalog(programs=[program_of(FAKE)], builtins=[("here", local)])
    developing = ProfileCatalog(
        programs=[program_of(FAKE)], builtins=[("here", local)], local_runs=True
    )
    assert developing.resolve("here", None).id == "here"


def test_a_builtin_added_later_hides_a_stored_profile_that_stays_reachable(
    tmp_path: Path,
):
    before = build(tmp_path, profiles=catalog(FAKE))
    before.create_profile("mine", spec_of(FAKE, prompt="Stored."), workspace_id="ws-1")
    store = before.profiles.store
    # The configuration adds a built-in "mine" later.
    mine = Profile(id="mine", command=FAKE.command, name="Built-in")
    after = build(
        tmp_path / "after",
        profiles=ProfileCatalog(
            programs=[program_of(FAKE), program_of(mine)],
            builtins=[("fake", spec_of(FAKE)), ("mine", spec_of(mine))],
            store=store,
        ),
    )
    views = after.list_profiles(workspace_id="ws-1")
    assert [(v.profile.id, v.profile.builtin) for v in views] == [
        ("fake", True),
        ("mine", True),
    ]
    # ``stored`` reads the stored copy, which an update changes.
    hidden = after.get_profile("mine", workspace_id="ws-1", stored=True).profile
    assert (hidden.builtin, hidden.version, hidden.spec.prompt) == (False, 1, "Stored.")
    with pytest.raises(ProfileReadOnlyError):
        after.get_profile("fake", workspace_id="ws-1", stored=True)
    # Its admin still changes and deletes the stored copy.
    updated = after.update_profile(
        "mine", spec_of(FAKE, prompt="Changed."), workspace_id="ws-1", version=1
    )
    assert (updated.builtin, updated.version, updated.spec.prompt) == (
        False,
        2,
        "Changed.",
    )
    after.delete_profile("mine", workspace_id="ws-1", version=2)
    with pytest.raises(ProfileReadOnlyError):
        after.delete_profile("mine", workspace_id="ws-1")
    assert after.get_profile("mine", workspace_id="ws-1").profile.builtin is True


@pytest.mark.parametrize(
    "field",
    ["command", "args", "image", "endpoint", "base_url", "model_id", "provider"],
)
def test_a_request_cannot_set_what_a_program_sets(field: str):
    with pytest.raises(InvalidProfileError) as refused:
        spec_from_input(
            {"name": "x", "program": "fake", "model": FAKE_MODEL, field: "anything"}
        )
    assert field in str(refused.value)


def test_a_list_says_which_models_the_workspace_offers(tmp_path: Path):
    service = build(tmp_path, offers=OfferCheckStaticAdapter(models={OTHER_MODEL}))
    views = service.list_profiles(workspace_id="ws-1")
    assert {(v.profile.id, v.usable, v.model_offered) for v in views} == {
        ("fake", True, False),
        ("fake-auto", True, False),
    }


# -- with IAM: the workspace's container decides -----------------------------------------


@pytest.fixture
def world(tmp_path: Path):
    iam = contract_iam()
    h = IAMHarness(iam)
    iam._register_catalog(NEXUS)
    ws_1 = h.register("ws-1")
    ws_2 = h.register("ws-2")
    service = wire(build(tmp_path, profiles=catalog(FAKE)), iam)
    service.start_runner("engine-1")
    yield service, h, ws_1, ws_2
    service.stop_runner()


def _in(h: IAMHarness, container: str | None, who: Any):
    return use_call_context(
        CallContext(
            principal=service_account("api"),
            on_behalf_of=h.context(who).principal,
            container=container,
        )
    )


def test_a_workspace_admin_manages_profiles_and_a_member_lists_and_uses_them(world):
    service, h, ws_1, _ws_2 = world
    admin, member = h.user("ada"), h.user("max")
    h.attach(ADMIN, admin.id, scope=ws_1)
    h.attach(MEMBER, member.id, scope=ws_1)
    with _in(h, ws_1, admin):
        created = service.create_profile("mine", spec_of(FAKE), workspace_id="ws-1")
        assert created.container == ws_1
        service.update_profile(
            "mine", spec_of(FAKE, prompt="New."), workspace_id="ws-1"
        )
    with _in(h, ws_1, member):
        views = service.list_profiles(workspace_id="ws-1")
        assert {(v.profile.id, v.usable, v.model_offered) for v in views} == {
            ("fake", True, True),
            ("mine", True, True),
        }
        assert service.get_profile("mine", workspace_id="ws-1").profile.version == 2
        for call in (
            lambda: service.create_profile("x", spec_of(FAKE), workspace_id="ws-1"),
            lambda: service.update_profile("mine", spec_of(FAKE), workspace_id="ws-1"),
            lambda: service.delete_profile("mine", workspace_id="ws-1"),
        ):
            with pytest.raises(PermissionDeniedError):
                call()
        session = service.start(workspace_id="ws-1", profile_id="mine")
        assert session.profile is not None and session.profile.prompt == "New."
        wait_state(service, session.id, "idle")
    with _in(h, ws_1, admin):
        service.delete_profile("mine", workspace_id="ws-1")


def test_the_workspace_is_the_containers_never_a_request_field(world):
    service, h, ws_1, ws_2 = world
    admin, outsider = h.user("ada"), h.user("eve")
    h.attach(ADMIN, admin.id, scope=ws_1)
    h.attach(ADMIN, outsider.id, scope=ws_2)
    with _in(h, ws_1, admin):
        service.create_profile("mine", spec_of(FAKE), workspace_id="ws-1")
    with _in(h, ws_2, outsider):
        # ws-2's admin names ws-1: refused, and ws-1's profile is not seen.
        with pytest.raises(InvalidContentError):
            service.list_profiles(workspace_id="ws-1")
        with pytest.raises(InvalidContentError):
            service.start(workspace_id="ws-1", profile_id="fake")
        assert [v.profile.id for v in service.list_profiles(workspace_id="ws-2")] == [
            "fake"
        ]
        with pytest.raises(ProfileNotFoundError):
            service.get_profile("mine", workspace_id="ws-2")
        with pytest.raises(ProfileNotFoundError):
            service.start(workspace_id="ws-2", profile_id="mine")
    with _in(h, None, admin), pytest.raises(InvalidContentError):
        service.list_profiles(workspace_id="ws-1")


def test_a_caller_outside_the_workspace_sees_no_profile(world):
    service, h, ws_1, _ws_2 = world
    stranger = h.user("sam")
    with _in(h, ws_1, stranger):
        assert service.list_profiles(workspace_id="ws-1") == []
        with pytest.raises(ProfileNotFoundError):
            service.get_profile("fake", workspace_id="ws-1")
        # StartSession refuses first: nothing is found.
        with pytest.raises((SessionNotFoundError, ProfileNotFoundError)):
            service.start(workspace_id="ws-1", profile_id="fake")
    assert service.store.list_sessions().items == []


def test_a_member_start_with_a_model_not_offered_is_refused(world):
    service, h, ws_1, _ws_2 = world
    member = h.user("max")
    h.attach(MEMBER, member.id, scope=ws_1)
    service.offers.models = frozenset({OTHER_MODEL})
    with _in(h, ws_1, member):
        with pytest.raises(ModelNotOfferedError):
            service.start(workspace_id="ws-1", profile_id="fake")
        view = service.list_profiles(workspace_id="ws-1")[0]
        assert (view.usable, view.model_offered) == (True, False)
    assert service.store.list_sessions().items == []
    # The check read the session's container: the call's.
    assert ("model", ws_1) in service.offers.asked
    assert service.store.list_sessions(state=SessionState.STARTING).items == []


class _PerCaller(OfferCheckStaticAdapter):
    """The workspace offers the feature; only the callers in ``users`` may use it.
    It reads the caller from the call's context, as Nexus's adapter does."""

    def __init__(self) -> None:
        super().__init__()
        self.users: set[str] = set()
        self.callers: list[tuple[str | None, str | None]] = []

    def caller_may_use(self, container: str | None) -> bool:
        from naas_abi_core.engine.call_context import current_call_context

        caller = current_call_context().on_behalf_of
        self.callers.append((caller.id if caller else None, container))
        return caller is not None and caller.id in self.users


def test_a_caller_kept_from_the_feature_starts_resumes_prompts_and_answers_nothing(
    world,
):
    """The workspace offers agent sessions, but a level or a Deny keeps the member
    from the feature: every caller of the service is refused, not only the routes'."""
    service, h, ws_1, _ws_2 = world
    member = h.user("max")
    h.attach(MEMBER, member.id, scope=ws_1)
    offers = _PerCaller()
    service.register_offer_check(offers)
    offers.users.add(member.id)
    with _in(h, ws_1, member):
        session = service.start(workspace_id="ws-1", profile_id="fake")
        wait_state(service, session.id, "idle")
    assert offers.callers[-1] == (member.id, ws_1)

    offers.users.clear()
    with _in(h, ws_1, member):
        with pytest.raises(PermissionDeniedError, match="may not use agent sessions"):
            service.start(workspace_id="ws-1", profile_id="fake")
        for call in (
            lambda: service.prompt(session.id, "text"),
            lambda: service.resume(session.id),
            lambda: service.answer(session.id, "r-1", None),  # type: ignore[arg-type]
        ):
            with pytest.raises(
                PermissionDeniedError, match="may not use agent sessions"
            ):
                call()
        # Reads stay.
        assert service.get(session.id).id == session.id
    assert len(service.store.list_sessions().items) == 1
    # The check read the session's container, the start call's.
    assert set(offers.callers[1:]) == {(member.id, ws_1)}


def test_a_use_check_that_fails_refuses(world):
    service, h, ws_1, _ws_2 = world
    member = h.user("max")
    h.attach(MEMBER, member.id, scope=ws_1)

    class Failing(OfferCheckStaticAdapter):
        def caller_may_use(self, container: str | None) -> bool:
            raise RuntimeError("IAM is away")

    service.register_offer_check(Failing())
    with _in(h, ws_1, member), pytest.raises(OfferNotReadError):
        service.start(workspace_id="ws-1", profile_id="fake")
    assert service.store.list_sessions().items == []


def test_the_engine_for_a_person_uses_the_feature_as_that_person(world):
    """It goes on for a person, a start that waited say: it holds no right on the
    feature itself, and one that the person lost is lost for it too. Alone, it
    is refused, and a scope of its call still counts."""
    service, h, ws_1, _ws_2 = world
    member = h.user("max")
    h.attach(MEMBER, member.id, scope=ws_1)
    seen: list[CallContext] = []

    class PeopleOnly(OfferCheckStaticAdapter):
        def caller_may_use(self, container: str | None) -> bool:
            seen.append(current_call_context())
            principal = current_call_context().principal
            return principal.kind == "user" and principal.id in allowed

    allowed = {member.id}
    service.register_offer_check(PeopleOnly())
    scope = ({"effect": "Allow", "actions": ["*"], "resources": ["*"]},)
    alone = CallContext(principal=service_account("engine"), container=ws_1)
    for_max = replace(alone, on_behalf_of=Principal(member.id, "user"), scope=scope)
    with use_call_context(for_max):
        session = service.start(workspace_id="ws-1", profile_id="fake")
        assert session.owner == member.id
        assert (seen[-1].principal.id, seen[-1].scope) == (member.id, scope)
        allowed.clear()
        with pytest.raises(PermissionDeniedError, match="may not use"):
            service.start(workspace_id="ws-1", profile_id="fake")
    with use_call_context(alone), pytest.raises(PermissionDeniedError):
        service.start(workspace_id="ws-1", profile_id="fake")
