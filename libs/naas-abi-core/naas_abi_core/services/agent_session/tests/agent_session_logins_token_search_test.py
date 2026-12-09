"""The token search: after an add, a replace, a failed add and a removal, the
fake tokens are in no log line, audit event, document field (but ``sealed``),
activity entry, answer or error text. The documents are on SQLite: the raw
database file is searched too.

The tokens are made at run time (a token-like string in the source would be a
finding of the commit scans)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.LoginSealerAdapters import (
    LoginSealerAesGcmAdapter,
    SealingKeySecretService,
)
from naas_abi_core.services.agent_session.adapters.secondary.LoginSealerAdapters_test import (
    MemorySecrets,
)
from naas_abi_core.services.agent_session.adapters.secondary.LoginStoreDocumentAdapter import (
    LoginStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
    NAMESPACE,
)
from naas_abi_core.services.agent_session.LoginPorts import (
    ACKNOWLEDGEMENT_VERSION,
    CLAUDE_CODE_TOKEN,
    TokenRejectedError,
    UsageStatus,
)
from naas_abi_core.services.agent_session.tests.login_support import (
    captured_logs,
    fake_token,
    login_world,
)
from naas_abi_core.services.agent_session.tests.machine_support import as_user
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.secret.Secret import Secret


def _fields(value: Any, path: str = "") -> list[tuple[str, str]]:
    """Every leaf of a document as (path, text), ``sealed`` left out."""
    if isinstance(value, dict):
        return [
            leaf
            for key, child in value.items()
            if key != "sealed"
            for leaf in _fields(child, f"{path}.{key}")
        ]
    if isinstance(value, list):
        return [
            leaf
            for i, child in enumerate(value)
            for leaf in _fields(child, f"{path}[{i}]")
        ]
    return [(path, str(value))]


@pytest.fixture
def documents(tmp_path):
    adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    yield DocumentService._for_engine(adapter)
    adapter.close()


def test_the_token_is_nowhere_but_sealed(tmp_path, documents):
    world = login_world(
        tmp_path,
        services={"document": documents},
        login_store=LoginStoreDocumentAdapter(),
        login_sealer=LoginSealerAesGcmAdapter(
            SealingKeySecretService(Secret([MemorySecrets()]))
        ),
    )
    first, second, refused = fake_token("a"), fake_token("b"), fake_token("c")
    # Their tails too: a cut text could hold a part of one.
    searched = [first, second, refused, "a" * 40, "b" * 40, "c" * 40]
    answers: list[str] = []
    logins = world.service.logins
    with captured_logs() as lines, as_user(world.alice):
        added = logins.add_login(
            CLAUDE_CODE_TOKEN, "Work", first, acknowledged=ACKNOWLEDGEMENT_VERSION
        )
        answers.append(repr(added))
        answers.append(repr(logins.replace_token(added.id, second)))
        world.usage.status = UsageStatus.REJECTED
        with pytest.raises(TokenRejectedError) as failed:
            logins.add_login(
                CLAUDE_CODE_TOKEN,
                "Other",
                refused,
                acknowledged=ACKNOWLEDGEMENT_VERSION,
            )
        answers.append(str(failed.value))
        answers.append(repr(failed.value.args))
        world.usage.status = UsageStatus.OK
        answers.append(repr(logins.list_logins()))
        answers.append(repr(logins.get_login(added.id)))
        # Stored, before the removal: only the sealed field holds it.
        stored = documents.for_namespace(NAMESPACE)
        leaves = [
            leaf
            for collection in stored.collections()
            for document in stored.iterate(collection)
            for leaf in _fields(document.data)
        ]
        sealed_doc = stored.get("logins", added.id).data
        logins.remove_login(added.id)
        answers.append(repr(logins.list_logins()))
    assert set(sealed_doc["sealed"]) == {"nonce", "ciphertext"}
    assert leaves, "the documents were read"
    raw = (tmp_path / "documents.sqlite").read_bytes()
    for wal in tmp_path.glob("documents.sqlite-*"):
        raw += wal.read_bytes()
    texts = {
        "log line": lines,
        "audit event": [repr(e) for e in world.events.emitted],
        "document field": [f"{path}={text}" for path, text in leaves],
        "activity entry": [e.model_dump_json() for e in world.activity.events],
        "answer or error": answers,
    }
    assert world.activity.events, "the activity log has entries"
    for token in searched:
        for where, items in texts.items():
            found = [item for item in items if token in item]
            assert found == [], f"a token is in a {where}"
        assert token.encode() not in raw, "a token is in the database file"
    assert json.dumps(texts)  # every text is plain data
