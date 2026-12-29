"""The Masters of one organisation, in the work service's documents: `master_sessions/<key>` (`owner:o1`, `project:3`,
`workspace:w1`, `organisation:o1`), one per key, in the key's partition (the owner's Master: its organisation's). Each
holds an indexed copy of its `organisation`, and the admin it runs for (`by`, from shape 2): a read finds only the Masters of the adapter's organisation. Only the
organisation's `MasterAgent` writes them, under each Master's lock, so a save replaces the document as it is."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from naas_abi_core.services.document.DocumentPort import FieldSpec, Value
from naas_abi_core.services.work.actor import Actor, actor_json
from naas_abi_core.services.work.master.domain.models import (
    AfterLoss,
    MasterEnd,
    MasterKey,
    MasterKind,
    MasterSession,
    key_of,
    key_text,
    valid_person,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Partition,
    Stored,
    WorkStore,
)

SESSIONS = Collection(
    "master_sessions",
    None,
    (
        FieldSpec(name="organisation", type="string", indexed=True),
        FieldSpec(name="started_at", type="datetime"),
    ),
    schema=2,
    upcasts={1: lambda data: {**data, "by": None}},  # shape 2: the admin it runs for
    person=lambda document_id, data: person_of(document_id, data),
)


def person_of(document_id: str, data: Mapping[str, Any] | None) -> str | None:
    """The person a Master's document is of (`Collection.person`): its key's (its id, `key_text`)."""
    text = data.get("key") if data is not None else None
    try:
        person = key_of(text if isinstance(text, str) else document_id).person
    except ValueError:
        return None
    return person if valid_person(person) else None


def partition_of(key: MasterKey) -> Partition:
    """Where a Master's documents live: its coordinator's scope, a person's own in its organisation."""
    if key.kind is MasterKind.PROJECT:
        assert isinstance(key.id, int)
        return Partition.project(key.id)
    assert isinstance(key.id, str)
    if key.kind is MasterKind.WORKSPACE:
        return Partition.workspace(key.id)
    return Partition.organisation(key.id)


def _data(organisation_id: str, session: MasterSession) -> dict[str, Value]:
    return {
        "organisation": organisation_id,
        "key": key_text(session.key),
        "project_id": session.project_id,
        "provider": session.provider,
        "model": session.model,
        "effort": session.effort,
        "session_id": session.session_id,
        "live": session.live,
        "run_id": session.run_id,
        "launching": session.launching,
        "label": session.label,
        "sender": session.sender,
        "request_id": session.request_id,
        "reason": session.reason,
        "started_at": session.started_at,
        "ended": session.ended.value if session.ended is not None else None,
        "outcome": session.outcome,
        "resume": session.resume,
        "by": actor_json(session.by),
        "notice": session.notice,
        "kept_sessions": list(session.kept_sessions),
        "after_loss": session.after_loss.value if session.after_loss else None,
    }


def _session(stored: Stored) -> MasterSession:
    data: dict[str, Any] = stored.data
    return MasterSession(
        key_of(data["key"]),
        data["project_id"],
        data["provider"],
        data.get("model"),
        data.get("effort"),
        session_id=data.get("session_id"),
        live=bool(data.get("live")),
        run_id=data.get("run_id"),
        launching=bool(data.get("launching")),
        label=data.get("label"),
        sender=data.get("sender"),
        request_id=data.get("request_id"),
        reason=data.get("reason"),
        started_at=data.get("started_at"),
        ended=MasterEnd(data["ended"]) if data.get("ended") else None,
        outcome=data.get("outcome"),
        resume=bool(data.get("resume")),
        by=Actor(data["by"]["id"], data["by"]["name"]) if data.get("by") else None,
        notice=data.get("notice"),
        kept_sessions=tuple(data.get("kept_sessions") or ()),
        after_loss=AfterLoss(data["after_loss"]) if data.get("after_loss") else None,
    )


class DocumentMasterSessions:
    def __init__(self, store: WorkStore, organisation_id: str) -> None:
        self._store = store
        self._organisation = organisation_id

    async def get(self, key: MasterKey) -> MasterSession | None:
        stored = await self._store.get(SESSIONS, key_text(key))
        if stored is None or stored.data.get("organisation") != self._organisation:
            return None
        return _session(stored)

    async def all(self) -> list[MasterSession]:
        found = await self._store.all(
            SESSIONS, [("organisation", "eq", self._organisation)]
        )
        return sorted(
            (_session(s) for s in found), key=lambda s: (not s.key.personal, s.key)
        )

    async def save(self, session: MasterSession) -> None:
        key = session.key
        if (
            key.kind in (MasterKind.PERSON, MasterKind.ORGANISATION)
            and key.id != self._organisation
        ):
            raise ValueError(
                f"{key} is another organisation's Master, not {self._organisation}'s."
            )
        stored = await self._store.get(SESSIONS, key_text(key))
        if stored is not None and stored.data.get("organisation") != self._organisation:
            raise ValueError(
                f"{key} is another organisation's Master, not {self._organisation}'s."
            )
        await self._store.put(
            SESSIONS,
            key_text(key),
            partition_of(key),
            _data(self._organisation, session),
        )
