from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.services.event_log.scope import PLATFORM_SCOPE, EventScope
from naas_abi_core.services.event.EventFilter import matches

ABI = "http://ontology.naas.ai/abi/"
POLICY = f"{ABI}iam/PolicyChange"
OTHER = f"{ABI}AdminChange"
KV = f"{ABI}keyvalue/KeyValueSet"
AUDIT = EventScope("audit", (POLICY, OTHER), {OTHER: "Other change"})


def _row(uri: str, label: str) -> dict:
    return {"uri": uri, "label": label, "service": "x", "count": 0, "last_at": None}


def test_the_platform_scope_narrows_nothing() -> None:
    assert PLATFORM_SCOPE.narrow(None) is None
    assert PLATFORM_SCOPE.narrow({"actor_id": "usr_a"}) == {"actor_id": "usr_a"}
    assert PLATFORM_SCOPE.holds(KV)
    rows = [_row(KV, "KeyValueSet")]
    assert PLATFORM_SCOPE.type_rows(rows) == rows


def test_a_scope_with_types_keeps_only_them_whatever_the_filter_asks() -> None:
    alone = AUDIT.narrow(None)
    assert alone == {"$type": {"in": [POLICY, OTHER]}}
    # A filter asking for another type (or excluding nothing) still reads only the scope's.
    asked = AUDIT.narrow({"$type": {"in": [KV]}})
    assert not matches({}, asked, event_type=KV)
    assert not matches({}, asked, event_type=POLICY)
    assert matches({"actor_id": "usr_a"}, AUDIT.narrow({"actor_id": "usr_a"}), event_type=POLICY)
    assert not matches({"actor_id": "usr_a"}, AUDIT.narrow({"actor_id": "usr_a"}), event_type=KV)
    assert not matches({}, AUDIT.narrow({"$not": {"$type": {"in": [POLICY]}}}), event_type=KV)


def test_a_scope_holds_its_types_and_lists_them_by_its_labels() -> None:
    assert AUDIT.holds(POLICY) and AUDIT.holds(OTHER)
    assert not AUDIT.holds(KV)
    rows = [_row(OTHER, "AdminChange"), _row(KV, "KeyValueSet"), _row(POLICY, "PolicyChange")]
    assert [(r["uri"], r["label"]) for r in AUDIT.type_rows(rows)] == [
        (OTHER, "Other change"),
        (POLICY, "PolicyChange"),
    ]
