"""No code of the repository hands the vector store a nested ``payload`` any more.

``VectorDocument(payload=...)``, ``SearchResult(payload=...)``,
``add_documents(payloads=...)`` and ``update_document``/``update_vector(payload=...)``
are deprecated (docs/adr/20261203_vector_store_metadata.md): they still work, with a
``DeprecationWarning``, for code outside the repository. Inside it, a call passing one
is found here, statically, whether a test runs it or not.
"""

import ast
from pathlib import Path

# Calls of the vector store API that took a nested payload.
_CALLS = {
    "VectorDocument": "payload",
    "SearchResult": "payload",
    "add_documents": "payloads",
    "update_document": "payload",
    "update_vector": "payload",
}

# The tests of the deprecation path itself, which pass one on purpose.
_ALLOWED = {
    "libs/naas-abi-core/naas_abi_core/services/vector_store/IVectorStorePort_test.py",
    "libs/naas-abi-core/naas_abi_core/services/vector_store/VectorStoreService_test.py",
    "libs/naas-abi-sdk/tests/test_vector_and_generated_services.py",
}

_REPO = Path(__file__).resolve().parents[5]


def _name(func: ast.expr) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        # A protobuf message (``vector_store_pb2.VectorDocument``, ``pb.…``) keeps
        # its deprecated ``payload`` field, for older peers: not a call of the API.
        owner = func.value
        if isinstance(owner, ast.Name) and (
            owner.id == "pb" or owner.id.endswith("_pb2")
        ):
            return None
        return func.attr
    return None


def _offenders(path: Path) -> list[str]:
    source = path.read_text(encoding="utf-8", errors="replace")
    if "payload" not in source:
        return []
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        keyword = _CALLS.get(_name(node.func) or "")
        if keyword and any(k.arg == keyword for k in node.keywords):
            found.append(f"{path.relative_to(_REPO)}:{node.lineno}")
    return found


def test_no_caller_passes_a_nested_payload_to_the_vector_store():
    libs = _REPO / "libs"
    assert libs.is_dir(), libs
    offenders = [
        offender
        for path in sorted(libs.rglob("*.py"))
        if "node_modules" not in path.parts
        and ".venv" not in path.parts
        and str(path.relative_to(_REPO)) not in _ALLOWED
        for offender in _offenders(path)
    ]
    assert offenders == [], (
        "Pass the keys in metadata instead of a nested payload: " + ", ".join(offenders)
    )
