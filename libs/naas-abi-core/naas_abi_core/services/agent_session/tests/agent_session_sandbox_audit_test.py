"""OpenShell's OCSF records through ``AgentSessionService``'s receiver, with a
real IAM and activity log: the bearer token (401), the body (413, 415, 400),
the filter, the dedupe on ``metadata.uid``, and the actor (the sandbox's
owner, else the engine). Records are synthetic (``testing/ocsf_samples``)."""

from __future__ import annotations

import gzip
import json
import secrets
import threading
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.activity_log.ActivityLogService import ActivityLogService
from naas_abi_core.services.activity_log.adapters.secondary.ActivityLogSqliteAdapter import (
    ActivityLogSqliteAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyStoreInMemoryAdapter import (
    SandboxPolicyStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyWriterInMemoryAdapter import (
    SandboxPolicyWriterInMemoryAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionService import AgentSessionService
from naas_abi_core.services.agent_session.sandbox_audit import OcsfRecords, OtlpLogs
from naas_abi_core.services.agent_session.sandbox_audit.SandboxAuditReceiver import (
    PROTOBUF,
    Answer,
    SandboxAuditSettings,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    Placement,
)
from naas_abi_core.services.agent_session.testing import ocsf_samples as samples
from naas_abi_core.services.agent_session.tests.support import build
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam, wire
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness

SECRET_NAME = "OPENSHELL_OTLP_TOKEN"
ABI = "abi-gateway-client"
ALICE_SANDBOX = "6b1f2c3d-0000-4000-8000-00000000000a"
BOB_SANDBOX = "6b1f2c3d-0000-4000-8000-00000000000b"
UNKNOWN_SANDBOX = "6b1f2c3d-0000-4000-8000-0000000000ee"
LIMIT = 64 * 1024


class Secrets:
    """The secret service, as the receiver sees it: values by name."""

    def __init__(self, values: dict[str, str]) -> None:
        self.values = values
        self.reads: list[str] = []

    def get(self, name: str) -> str | None:
        self.reads.append(name)
        return self.values.get(name)


class World:
    def __init__(self, tmp_path: Path) -> None:
        self.iam = contract_iam()
        self.h = IAMHarness(self.iam)
        self.iam._register_catalog(NEXUS)
        self.h.register("ws-1")
        self.alice = self.h.user("alice")
        self.bob = self.h.user("bob")
        self.writer = SandboxPolicyWriterInMemoryAdapter(identities=(ABI,))
        placement = Placement(organization="org-1", workspace="ws-1")
        self.writer.add(
            "w-org-ws.agent-a", placement, owner=self.alice.id, backend_id=ALICE_SANDBOX
        )
        self.writer.add(
            "w-org-ws.agent-b", placement, owner=self.bob.id, backend_id=BOB_SANDBOX
        )
        self.store = SandboxPolicyStoreInMemoryAdapter()
        self.log = ActivityLogService(ActivityLogSqliteAdapter(str(tmp_path / "log")))
        wire(self.log, self.iam)
        # A fake token, made for this run.
        self.token = secrets.token_urlsafe(24)
        self.secrets = Secrets({SECRET_NAME: self.token})
        self.service: AgentSessionService = build(
            tmp_path,
            sandbox_policies=self.store,
            sandbox_policy_writer=self.writer,
            sandbox_audit=SandboxAuditSettings(
                path="/otlp/openshell", token_secret=SECRET_NAME, max_body_bytes=LIMIT
            ),
        )
        wire(self.service, self.iam, activity_log=self.log, secret=self.secrets)
        assert self.service.sandbox_audit is not None
        self.receiver = self.service.sandbox_audit

    def post(
        self,
        *records: dict[str, Any],
        authorization: str | None = "",
        content_type: str = PROTOBUF,
        content_encoding: str | None = None,
        body: bytes | None = None,
    ) -> Answer:
        if body is None:
            body = OtlpLogs.encode_request([(json.dumps(r), {}) for r in records])
        return self.receiver.receive(
            authorization=f"Bearer {self.token}"
            if authorization == ""
            else authorization,
            content_type=content_type,
            content_encoding=content_encoding,
            body=body,
        )

    def entries(self, actor_id: str, event_type: str | None = None) -> list[Any]:
        with as_service_account("engine"):
            return [
                e
                for e in self.log.query(actor_id)
                if event_type is None or e.event_type == event_type
            ]

    def engine_entries(self) -> list[Any]:
        """The engine's own log (a built-in account's id is its name)."""
        return self.entries("engine")


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def ok(answer: Answer) -> tuple[int, str]:
    assert answer.status == 200
    assert answer.content_type == PROTOBUF
    return OtlpLogs.decode_response(answer.body)


# -- off unless configured ------------------------------------------------------------------


def test_no_receiver_unless_configured(tmp_path: Path):
    assert build(tmp_path).sandbox_audit is None


# -- the bearer token -----------------------------------------------------------------------


def test_a_request_without_the_right_bearer_token_gets_401(world: World):
    record = samples.network(ALICE_SANDBOX)
    for authorization in (
        None,
        "",
        "Bearer",
        "Bearer " + world.token[:-1],
        "Bearer " + world.token + "x",
        "Basic " + world.token,
        world.token,
    ):
        answer = world.post(record, authorization=authorization or None)
        assert answer.status == 401
        assert world.token.encode() not in answer.body
    assert world.entries(world.alice.id) == []
    assert ok(world.post(record)) == (0, "")
    # The scheme has no case.
    assert world.post(record, authorization=f"bearer {world.token}").status == 200


def test_no_token_secret_refuses_every_request(world: World):
    world.secrets.values.clear()
    world.receiver.use_secrets(world.secrets.get)  # read again now
    assert world.post(samples.network(ALICE_SANDBOX)).status == 401
    assert (
        world.post(samples.network(ALICE_SANDBOX), authorization="Bearer ").status
        == 401
    )


def test_the_token_is_read_by_its_name_once_a_minute(world: World):
    for _ in range(3):
        world.post(samples.network(ALICE_SANDBOX))
    assert world.secrets.reads == [SECRET_NAME]


def test_no_secret_value_in_a_log_line(world: World, caplog):
    from naas_abi_core import logger

    lines: list[str] = []
    handle = logger.add(lambda message: lines.append(str(message)), level="DEBUG")
    try:
        world.post(samples.network(ALICE_SANDBOX), authorization="Bearer wrong")
        world.post(samples.network(ALICE_SANDBOX))
        world.secrets.values.clear()
        world.receiver.use_secrets(world.secrets.get)
        world.post(samples.network(ALICE_SANDBOX))
    finally:
        logger.remove(handle)
    assert lines  # the missing secret is logged, by its name
    assert any(SECRET_NAME in line for line in lines)
    assert all(world.token not in line for line in lines)


# -- the body -------------------------------------------------------------------------------


def test_a_body_over_the_limit_gets_413(world: World):
    big = samples.network(ALICE_SANDBOX) | {"padding": "x" * LIMIT}
    assert world.post(big).status == 413
    assert world.entries(world.alice.id) == []
    # The limit holds after gzip too.
    body = OtlpLogs.encode_request([(json.dumps(big), {})])
    small = gzip.compress(body)
    assert len(small) < LIMIT
    assert world.post(body=small, content_encoding="gzip").status == 413


def test_a_gzip_body_is_read(world: World):
    body = OtlpLogs.encode_request([(json.dumps(samples.network(ALICE_SANDBOX)), {})])
    assert ok(world.post(body=gzip.compress(body), content_encoding="gzip")) == (0, "")
    assert len(world.entries(world.alice.id, OcsfRecords.NETWORK_DENIED)) == 1


def test_a_bad_body_gets_400_and_json_gets_415(world: World):
    assert world.post(body=b"\xff\x00 not protobuf").status == 400
    assert world.post(body=b"{}", content_type="application/json").status == 415
    assert world.post(body=b"x", content_encoding="br").status == 415
    assert world.post(body=b"not gzip", content_encoding="gzip").status == 400


def test_refused_records_are_counted_in_a_partial_success(world: World):
    body = OtlpLogs.encode_request(
        [
            ("not json", {}),
            (json.dumps({"class_uid": 4001}), {}),  # no metadata.uid
            (json.dumps(samples.network(ALICE_SANDBOX)), {}),
        ]
    )
    rejected, message = ok(world.post(body=body))
    assert rejected == 2
    assert "2 log records refused" in message
    assert len(world.entries(world.alice.id, OcsfRecords.NETWORK_DENIED)) == 1


# -- the filter -----------------------------------------------------------------------------


def test_a_denied_connection_is_kept_for_the_owner(world: World):
    record = samples.network(ALICE_SANDBOX, host="denied.example.com", port=8443)
    ok(world.post(record))
    (event,) = world.entries(world.alice.id)
    assert event.event_type == OcsfRecords.NETWORK_DENIED
    assert event.actor_id == world.alice.id
    attributes = event.attributes
    assert attributes["organization"] == "org-1"
    assert attributes["workspace"] == "ws-1"
    assert attributes["sandbox"] == "w-org-ws.agent-a"
    assert attributes["sandbox_uid"] == ALICE_SANDBOX
    assert attributes["host"] == "denied.example.com"
    assert attributes["port"] == 8443
    assert attributes["binary"] == "/usr/bin/curl"
    assert attributes["ocsf_class"] == 4001
    assert attributes["ocsf_uid"] == record["metadata"]["uid"]
    assert attributes["owner_found"] is True
    assert world.entries(world.bob.id) == []


def test_an_allowed_connection_is_dropped(world: World):
    assert ok(world.post(samples.network(ALICE_SANDBOX, denied=False))) == (0, "")
    assert world.entries(world.alice.id) == []
    assert world.store._records == {}  # nothing marked either


def test_stale_identity_failures_of_a_deleted_sandbox_are_dropped(world: World):
    ok(world.post(samples.network(ALICE_SANDBOX)))  # ABI sees it live
    # The supervisor of a deleted sandbox retries for a short time.
    world.writer.remove("w-org-ws.agent-a")
    world.receiver.directory._listed_at = None  # the sandbox list is read again
    ok(world.post(*(samples.authentication_failure(ALICE_SANDBOX) for _ in range(5))))
    assert world.entries(world.alice.id, OcsfRecords.AUTHENTICATION_FAILED) == []
    assert world.engine_entries() == []


def test_stale_tokens_that_name_no_sandbox_after_a_delete_are_dropped(world: World):
    """OpenShell 0.1.10 names no sandbox in them (an ``Unknown`` principal):
    dropped when a sandbox that ABI saw live went a short time ago."""
    # No sandbox went: kept.
    ok(world.post(samples.stale_token_failure()))
    (kept,) = world.engine_entries()
    assert kept.event_type == OcsfRecords.AUTHENTICATION_FAILED
    ok(world.post(samples.network(ALICE_SANDBOX)))  # ABI sees it live
    world.writer.remove("w-org-ws.agent-a")
    world.receiver.directory._listed_at = None  # the sandbox list is read again
    ok(world.post(*(samples.stale_token_failure() for _ in range(5))))
    assert len(world.engine_entries()) == 1


def test_each_deleted_sandbox_accounts_for_a_limited_number_of_retries(
    world: World,
):
    """With sandboxes that come and go, each one that went accounts for at
    most ``STALE_RETRIES`` stale tokens: a token replayed after the retries
    shows as a failed authentication, also on a busy platform."""
    from naas_abi_core.services.agent_session.sandbox_audit.SandboxAuditReceiver import (
        STALE_RETRIES,
    )
    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
        Placement,
    )

    placement = Placement(organization="org-1", workspace="ws-1")
    turnover = 3
    for n in range(turnover):
        world.writer.add(
            f"w-org-ws.short-{n}",
            placement,
            owner=world.alice.id,
            backend_id=f"6b1f2c3d-0000-4000-8000-0000000001{n:02d}",
        )
    world.receiver.directory._listed_at = None
    ok(world.post(samples.network(ALICE_SANDBOX)))  # ABI sees them live
    for n in range(turnover):
        world.writer.remove(f"w-org-ws.short-{n}")
    world.receiver.directory._listed_at = None  # the sandbox list is read again
    # Their supervisors' retries: dropped.
    for _ in range(turnover):
        ok(world.post(*(samples.stale_token_failure() for _ in range(STALE_RETRIES))))
    assert world.engine_entries() == []
    # One more (a replayed token): kept, though sandboxes went a short time ago.
    ok(world.post(samples.stale_token_failure()))
    (kept,) = world.engine_entries()
    assert kept.event_type == OcsfRecords.AUTHENTICATION_FAILED
    # A failure that names a sandbox counts against that sandbox only.
    world.writer.remove("w-org-ws.agent-b")
    world.receiver.directory._listed_at = None
    failures = [
        samples.authentication_failure(BOB_SANDBOX) for _ in range(STALE_RETRIES + 1)
    ]
    ok(world.post(*failures))
    # The sandbox is gone: no owner found, the engine records it.
    (_, replayed) = world.engine_entries()
    assert replayed.event_type == OcsfRecords.AUTHENTICATION_FAILED
    assert replayed.attributes["sandbox_uid"] == BOB_SANDBOX


def test_a_stale_token_long_after_a_delete_is_kept(world: World):
    from naas_abi_core.services.agent_session.sandbox_audit.SandboxAuditReceiver import (
        STALE_RETRY_SECONDS,
    )

    now = [1000.0]
    world.receiver.directory._monotonic = lambda: now[0]
    ok(world.post(samples.network(ALICE_SANDBOX)))  # seen live at 1000
    world.writer.remove("w-org-ws.agent-a")
    now[0] += world.receiver.settings.sandbox_cache_seconds + STALE_RETRY_SECONDS + 1
    ok(world.post(samples.stale_token_failure()))
    (kept,) = world.engine_entries()
    assert kept.event_type == OcsfRecords.AUTHENTICATION_FAILED


def test_a_stale_identity_of_a_sandbox_that_abi_never_had_is_kept(world: World):
    # Not ABI's sandbox (or no OpenShell writer): not "a sandbox ABI deleted".
    ok(world.post(samples.authentication_failure(UNKNOWN_SANDBOX)))
    (event,) = world.engine_entries()
    assert event.event_type == OcsfRecords.AUTHENTICATION_FAILED
    assert event.attributes["status_detail"] == "stale_identity"


def test_a_stale_identity_of_a_live_sandbox_is_kept(world: World):
    ok(world.post(samples.authentication_failure(BOB_SANDBOX)))
    (event,) = world.entries(world.bob.id)
    assert event.event_type == OcsfRecords.AUTHENTICATION_FAILED
    assert event.attributes["status_detail"] == "stale_identity"
    assert event.attributes["auth_protocol"] == "sandbox_jwt"


def test_abi_s_own_gateway_record_is_dropped(world: World):
    ok(world.post(samples.api_call(ABI, sandbox_uid=ALICE_SANDBOX)))
    assert world.entries(world.alice.id) == []
    assert world.engine_entries() == []


def test_abi_s_identity_is_read_again_when_its_first_read_failed(world: World):
    real = world.writer.gateway_identities

    def not_yet() -> tuple[str, ...]:
        raise RuntimeError("no secret service yet")

    world.writer.gateway_identities = not_yet  # type: ignore[method-assign]
    ok(world.post(samples.api_call(ABI, sandbox_uid=ALICE_SANDBOX)))
    assert len(world.entries(world.alice.id)) == 1  # not known yet: kept
    world.writer.gateway_identities = real  # type: ignore[method-assign]
    ok(world.post(samples.api_call(ABI, sandbox_uid=ALICE_SANDBOX)))
    assert len(world.entries(world.alice.id)) == 2  # not read again before a minute
    assert world.receiver._identities_at is not None
    world.receiver._identities_at -= 61
    ok(world.post(samples.api_call(ABI, sandbox_uid=ALICE_SANDBOX)))
    assert len(world.entries(world.alice.id)) == 2  # read: ABI's own, dropped
    assert world.receiver._identities_at is None  # and kept


def test_a_change_by_another_identity_is_kept(world: World):
    record = samples.api_call(
        "operator-2", operation="ApproveDraftChunk", sandbox_uid=ALICE_SANDBOX
    )
    ok(world.post(record))
    (event,) = world.entries(world.alice.id)
    assert event.event_type == "sandbox.gateway.change_outside_abi"
    assert event.attributes["identity"] == "operator-2"
    assert event.attributes["operation"] == "ApproveDraftChunk"
    assert event.attributes["sandbox"] == "w-org-ws.agent-a"


def test_a_gateway_record_that_names_the_sandbox_finds_it(world: World):
    ok(
        world.post(
            samples.api_call("operator-2", sandbox_name="agent-b", workspace="w-org-ws")
        )
    )
    (event,) = world.entries(world.bob.id)
    assert event.attributes["sandbox"] == "w-org-ws.agent-b"


def test_policy_and_setting_changes_are_kept(world: World):
    ok(
        world.post(
            samples.config(ALICE_SANDBOX),
            samples.config(ALICE_SANDBOX, state="updated", key="ocsf_json_enabled"),
            samples.config(ALICE_SANDBOX, state="detected", policy_changed=True),
        )
    )
    kinds = sorted(e.event_type for e in world.entries(world.alice.id))
    assert kinds == [OcsfRecords.POLICY_LOADED, OcsfRecords.SETTING_CHANGED]


# -- dedupe ---------------------------------------------------------------------------------


def test_a_record_that_comes_twice_is_recorded_once(world: World):
    record = samples.network(ALICE_SANDBOX)
    ok(world.post(record, record))  # twice in one batch
    ok(world.post(record))  # and the batch again (OTLP retries)
    assert len(world.entries(world.alice.id, OcsfRecords.NETWORK_DENIED)) == 1
    ok(world.post(samples.network(ALICE_SANDBOX)))  # another uid
    assert len(world.entries(world.alice.id, OcsfRecords.NETWORK_DENIED)) == 2


def test_a_store_that_fails_answers_503_and_the_retry_records_once(world: World):
    first, second = samples.network(ALICE_SANDBOX), samples.network(ALICE_SANDBOX)
    calls = {"n": 0}
    real = world.store.first_record

    def flaky(key, at):
        calls["n"] += 1
        if calls["n"] == 2:
            raise ConnectionError("the document store is down")
        return real(key, at)

    world.store.first_record = flaky  # type: ignore[method-assign]
    assert world.post(first, second).status == 503
    assert ok(world.post(first, second)) == (0, "")
    assert len(world.entries(world.alice.id, OcsfRecords.NETWORK_DENIED)) == 2


def test_no_activity_log_answers_503_and_marks_nothing(world: World):
    world.receiver._activity_log = lambda: None
    assert world.post(samples.network(ALICE_SANDBOX)).status == 503
    assert world.store._records == {}


def test_an_event_the_log_did_not_write_is_unmarked_and_comes_again(world: World):
    first, second = samples.network(ALICE_SANDBOX), samples.network(ALICE_SANDBOX)
    real = world.log.record_checked
    calls = {"n": 0}

    def flaky(event):
        calls["n"] += 1
        return False if calls["n"] == 2 else real(event)

    world.log.record_checked = flaky  # type: ignore[method-assign]
    assert world.post(first, second).status == 503
    assert second["metadata"]["uid"] not in world.store._records
    assert ok(world.post(first, second)) == (0, "")
    assert len(world.entries(world.alice.id, OcsfRecords.NETWORK_DENIED)) == 2


def test_a_bad_number_is_refused_not_a_server_error(world: World):
    bad = samples.network(ALICE_SANDBOX) | {"class_uid": "--1"}
    port = samples.network(ALICE_SANDBOX)
    port["dst_endpoint"]["port"] = "\u00b2"
    rejected, why = ok(world.post(bad, port))
    assert rejected == 1 and "class_uid" in why
    (event,) = world.entries(world.alice.id)
    assert event.attributes["port"] is None


# -- the actor ------------------------------------------------------------------------------


def test_the_owner_is_the_actor(world: World):
    ok(world.post(samples.network(ALICE_SANDBOX), samples.http_denied(BOB_SANDBOX)))
    assert [e.event_type for e in world.entries(world.alice.id)] == [
        OcsfRecords.NETWORK_DENIED
    ]
    assert [e.event_type for e in world.entries(world.bob.id)] == [
        OcsfRecords.HTTP_DENIED
    ]
    assert world.engine_entries() == []


def test_without_an_owner_the_engine_records_it(world: World):
    ok(world.post(samples.network(UNKNOWN_SANDBOX)))
    (event,) = world.engine_entries()
    assert event.event_type == OcsfRecords.NETWORK_DENIED
    assert event.attributes["sandbox_uid"] == UNKNOWN_SANDBOX
    assert event.attributes["owner_found"] is False


def test_a_new_sandbox_is_found_after_the_list_is_read_again(world: World):
    ok(world.post(samples.network(ALICE_SANDBOX)))
    later = "6b1f2c3d-0000-4000-8000-00000000000c"
    world.writer.add(
        "w-org-ws.agent-c",
        Placement(organization="org-1", workspace="ws-1"),
        owner=world.bob.id,
        backend_id=later,
    )
    listings = world.writer.listings
    listed_at = world.receiver.directory._listed_at
    assert listed_at is not None
    world.receiver.directory._listed_at = listed_at - 11  # older than refresh_seconds
    ok(world.post(samples.network(later)))
    assert world.writer.listings == listings + 1
    assert len(world.entries(world.bob.id)) == 1
    # A miss soon after lists nothing again.
    ok(world.post(samples.network(UNKNOWN_SANDBOX)))
    assert world.writer.listings == listings + 1


def test_no_credential_or_header_value_is_recorded(world: World):
    ok(world.post(samples.network(ALICE_SANDBOX), samples.http_denied(ALICE_SANDBOX)))
    text = json.dumps([e.attributes for e in world.entries(world.alice.id)])
    assert world.token not in text
    assert "x-api-key" not in text
    assert "token=abc" not in text


def test_a_gap_record_is_recorded_once_by_the_engine(world: World):
    gap = {
        "event_name": OtlpLogs.GAP_EVENT,
        OtlpLogs.GAP_DROPPED: 12,
        OtlpLogs.GAP_SINCE: 1796000000000,
    }
    body = OtlpLogs.encode_request([("records lost", gap)])
    ok(world.post(body=body))
    ok(world.post(body=body))
    (event,) = world.engine_entries()
    assert event.event_type == OcsfRecords.AUDIT_GAP
    assert event.attributes == {"dropped": 12, "since_unix_ms": 1796000000000}


def test_gaps_without_their_attributes_are_not_one(world: World):
    def gap(at: int) -> bytes:
        attributes = {"event_name": OtlpLogs.GAP_EVENT, "time_unix_nano": at}
        return OtlpLogs.encode_request([("records lost", attributes)])

    ok(world.post(body=gap(1796000000000000000)))
    ok(world.post(body=gap(1796000000000000000)))  # the same, again
    ok(world.post(body=gap(1796000060000000000)))  # another, a minute later
    assert len(world.engine_entries()) == 2


def test_old_marks_are_forgotten(world: World):
    record = samples.network(ALICE_SANDBOX)
    ok(world.post(record))
    world.store._records[record["metadata"]["uid"]] -= timedelta(days=2)
    assert world.receiver.forget_marks() == 1


def test_the_answer_does_not_wait_for_old_marks_to_be_forgotten(world: World):
    started, release = threading.Event(), threading.Event()

    def slow() -> int:
        started.set()
        release.wait(10)
        return 0

    world.receiver.forget_marks = slow  # type: ignore[method-assign]
    ok(world.post(samples.network(ALICE_SANDBOX)))  # answered while it runs
    assert started.wait(5)
    ok(world.post(samples.network(ALICE_SANDBOX)))  # no second run meanwhile
    release.set()


def test_records_of_the_otlp_attributes(world: World):
    record = samples.network(ALICE_SANDBOX)
    uid = record["metadata"].pop("uid")
    del record["device"]
    body = OtlpLogs.encode_request(
        [(json.dumps(record), {"ocsf.metadata.uid": uid})],
        **{"openshell.sandbox.id": ALICE_SANDBOX},
    )
    ok(world.post(body=body))
    (event,) = world.entries(world.alice.id)
    assert event.attributes["ocsf_uid"] == uid
