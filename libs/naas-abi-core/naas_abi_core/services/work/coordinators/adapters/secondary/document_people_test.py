"""Each coordinator's and Master's document names its person in a change event (`Collection.person`): a key's text in
its `key` field or its id, a `person` field. The others name no one."""

import pytest

from naas_abi_core.services.work.coordinators.adapters.secondary.document_conversation_log import (
    ENTRIES,
    READS,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_coordinator_reasons import (
    REASONS,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_coordinator_requests import (
    REQUESTS,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_coordinator_sessions import (
    SESSIONS,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_coordinator_settings import (
    CONFIGS,
    SETTINGS,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_coordinator_threads import (
    THREADS,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_proposal_store import (
    PROPOSALS,
)
from naas_abi_core.services.work.master.adapters.secondary.document_master_sessions import (
    SESSIONS as MASTER_SESSIONS,
)
from naas_abi_core.services.work.master.adapters.secondary.document_request_log import (
    OUTPUTS,
)
from naas_abi_core.services.work.master.adapters.secondary.document_request_log import (
    REQUESTS as MASTER_REQUESTS,
)
from naas_abi_core.services.work.store.documents import Collection

ANN = "usr_01ann"


@pytest.mark.parametrize(
    ("collection", "document_id", "data"),
    [
        (CONFIGS, f"project:3:{ANN}", {"key": f"project:3:{ANN}"}),
        (CONFIGS, f"workspace:w1:{ANN}", None),  # a delete: the id is the key
        (SESSIONS, f"organisation:o1:{ANN}:thread:4", None),
        (SESSIONS, f"workspace:w1:{ANN}", {"key": f"workspace:w1:{ANN}"}),
        (ENTRIES, "o1:12", {"key": f"project:3:{ANN}", "thread": None}),
        (READS, f"project:3:{ANN}:thread:7", None),
        (THREADS, "o1:2", {"key": f"organisation:o1:{ANN}"}),
        (REQUESTS, "o1:5", {"key": f"workspace:w1:{ANN}"}),
        (PROPOSALS, "o1:9", {"person": ANN}),
        (MASTER_SESSIONS, f"person:o1:{ANN}", None),
        (MASTER_SESSIONS, f"project:3:{ANN}", {"key": f"project:3:{ANN}"}),
        (MASTER_REQUESTS, "o1:6", {"person": ANN, "master": f"person:o1:{ANN}"}),
        (MASTER_REQUESTS, "o1:6", {"master": f"person:o1:{ANN}"}),  # shape 2 and older
    ],
)
def test_a_document_of_a_person_names_them(collection: Collection, document_id, data):
    assert collection.person is not None
    assert collection.person(document_id, data) == ANN


@pytest.mark.parametrize(
    ("collection", "document_id", "data"),
    [
        (ENTRIES, "o1:12", None),  # a numbered document's delete
        (THREADS, "o1:2", {"key": "no key"}),
        (PROPOSALS, "o1:9", {"person": ""}),  # stored before it named one
        (PROPOSALS, "o1:9", {"person": "a/b"}),
        (MASTER_REQUESTS, "o1:6", None),
        (CONFIGS, "project:3", None),
    ],
)
def test_a_document_of_no_known_person_names_no_one(
    collection: Collection, document_id, data
):
    assert collection.person is not None
    assert collection.person(document_id, data) is None


@pytest.mark.parametrize("collection", [SETTINGS, REASONS, OUTPUTS])
def test_the_documents_no_page_reads_name_no_one(collection: Collection):
    assert collection.person is None
