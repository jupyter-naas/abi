"""Agent profiles: the workspace offer check at start, at a prompt and at a
resume; the profile copy a session keeps; the prompt methods; the credentials
of a profile; and the workspace profiles' operations with a real IAM."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    service_account,
    use_call_context,
)
from naas_abi_core.services.agent_session.adapters.secondary.CredentialDeliveryAdapters import (
    CredentialDeliveryInMemoryAdapter,
    CredentialDeliveryLocalAdapter,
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
    Profile,
    ProfileConflictError,
    ProfileExistsError,
    ProfileNotFoundError,
    ProfileReadOnlyError,
    SessionNotFoundError,
    SessionState,
)
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    AgentSessionOfferRefused,
    AgentSessionProfileCreated,
    AgentSessionProfileDeleted,
    AgentSessionProfileUpdated,
)
from naas_abi_core.services.agent_session.ProfilePorts import spec_from_input
from naas_abi_core.services.agent_session.tests.support import (
    FAKE,
    FAKE_MODEL,
    build,
    catalog,
    of_kind,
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
        with pytest.raises(FeatureNotOfferedError):
            service.start(workspace_id="ws-1", profile_id="fake")
        service.register_offer_check(OfferCheckStaticAdapter())
        session = service.start(workspace_id="ws-1", profile_id="fake")
        wait_state(service, session.id, "idle")
    finally:
        service.stop_runner()


def test_an_offer_that_cannot_be_read_refuses(tmp_path: Path):
    class Broken(OfferCheckStaticAdapter):
        def model_offered(self, container: str | None, model: str) -> bool:
            raise RuntimeError("the offer store is away")

    service = build(tmp_path, offers=Broken())
    service.start_runner("engine-1")
    try:
        with pytest.raises((FeatureNotOfferedError, ModelNotOfferedError)):
            service.start(workspace_id="ws-1", profile_id="fake")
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
