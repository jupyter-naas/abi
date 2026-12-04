from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass

import numpy as np
import pytest
from naas_abi.apps.nexus.apps.api.app.services.chat.chat_file_ingestion import (
    ChatFileIngestionError,
    ChatFileIngestionService,
)
from naas_abi_core.services.cache.CachePort import CachedData, CacheNotFoundError
from naas_abi_core.services.cache.CacheService import TIER_COLD, CacheService
from naas_abi_core.services.vector_store.adapters.QdrantInMemoryAdapter import (
    QdrantInMemoryAdapter,
)
from naas_abi_core.services.vector_store.VectorStoreService import VectorStoreService

# ---------------------------------------------------------------------------
# In-memory test doubles
# ---------------------------------------------------------------------------


class _MemoryCacheAdapter:
    def __init__(self):
        self.data: dict[str, CachedData] = {}
        self.write_count: dict[str, int] = {}

    def get(self, key: str) -> CachedData:
        if key not in self.data:
            raise CacheNotFoundError(key)
        return self.data[key]

    def set(self, key: str, value: CachedData) -> None:
        self.data[key] = value
        self.write_count[key] = self.write_count.get(key, 0) + 1

    def set_if_absent(self, key: str, value: CachedData) -> bool:
        if key in self.data:
            return False
        self.data[key] = value
        self.write_count[key] = self.write_count.get(key, 0) + 1
        return True

    def delete(self, key: str) -> None:
        if key in self.data:
            del self.data[key]

    def exists(self, key: str) -> bool:
        return key in self.data


class _MemoryObjectStorage:
    def __init__(self):
        self._items: dict[tuple[str, str], bytes] = {}

    def put_object(self, prefix: str, key: str, content: bytes) -> None:
        self._items[(prefix, key)] = content

    def get_object(self, prefix: str, key: str) -> bytes:
        if (prefix, key) not in self._items:
            from naas_abi_core.services.object_storage.ObjectStoragePort import Exceptions

            raise Exceptions.ObjectNotFound(f"{prefix}/{key}")
        return self._items[(prefix, key)]


@dataclass
class _VectorStoreCall:
    collection_name: str
    ids_count: int


class _MemoryVectorStore(VectorStoreService):
    """The engine's vector store over Qdrant in memory, recording the writes."""

    def __init__(self):
        super().__init__(QdrantInMemoryAdapter(storage_path=":memory:"))
        self.calls: list[_VectorStoreCall] = []
        self.metadata: list[dict] = []

    def add_documents(self, collection_name, ids, vectors, metadata=None, **kwargs) -> None:
        self.calls.append(_VectorStoreCall(collection_name=collection_name, ids_count=len(ids)))
        self.metadata.extend(metadata or [])
        super().add_documents(collection_name, ids, vectors, metadata=metadata, **kwargs)


def _make_service() -> ChatFileIngestionService:
    return ChatFileIngestionService(
        object_storage=_MemoryObjectStorage(),
        vector_store=_MemoryVectorStore(),
        cache_service=CacheService(adapters=[(TIER_COLD, _MemoryCacheAdapter())]),
    )


# ---------------------------------------------------------------------------
# Minimal DOCX/PPTX builders
# ---------------------------------------------------------------------------


def _minimal_docx(text: str = "Hello from docx") -> bytes:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"
        "</w:body>"
        "</w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


def _minimal_pptx(text: str = "Hello from pptx") -> bytes:
    a_ns = "http://schemas.openxmlformats.org/drawingml/2006/main"
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
        f' xmlns:a="{a_ns}">'
        f"<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld>"
        "</p:sld>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("ppt/slides/slide1.xml", xml)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Tests: cache hit / miss
# ---------------------------------------------------------------------------


def test_upload_and_ingest_uses_cache_on_second_call() -> None:
    service = _make_service()

    first = service.upload_and_ingest(
        workspace_id="ws-1",
        user_id="user-1",
        conversation_id="conv-1",
        filename="notes.txt",
        content=b"Hello world\n" * 200,
        embedding_model="hash-v1",
        embedding_dimension=32,
    )
    second = service.ingest_from_path(
        workspace_id="ws-1",
        user_id="user-1",
        conversation_id="conv-2",
        source_path=first.source_path,
        embedding_model="hash-v1",
        embedding_dimension=32,
    )

    assert first.cache_hit is False
    assert second.cache_hit is True
    assert first.collection_name == "chat_conv-1"
    assert second.collection_name == "chat_conv-2"
    assert first.chunks_count > 0


def test_same_file_different_model_is_cache_miss() -> None:
    """Changing the embedding model must bypass the existing cache entry."""
    service = _make_service()

    first = service.upload_and_ingest(
        workspace_id="ws-1",
        user_id="user-1",
        conversation_id="conv-1",
        filename="notes.txt",
        content=b"Hello world\n" * 200,
        embedding_model="hash-v1",
        embedding_dimension=32,
    )
    second = service.ingest_from_path(
        workspace_id="ws-1",
        user_id="user-1",
        conversation_id="conv-2",
        source_path=first.source_path,
        embedding_model="hash-v1",
        embedding_dimension=64,  # different dimension → different cache key
    )

    assert first.cache_hit is False
    assert second.cache_hit is False


def test_the_cache_is_per_workspace() -> None:
    """A cache entry holds a file's text and is placed in its workspace: another
    workspace ingesting the same file neither reads nor reuses it."""
    service = _make_service()
    first = service.upload_and_ingest(
        workspace_id="ws-1",
        user_id="user-1",
        conversation_id="conv-1",
        filename="notes.txt",
        content=b"Hello world\n" * 200,
        embedding_model="hash-v1",
        embedding_dimension=32,
    )
    other_workspace = service.ingest_from_path(
        workspace_id="ws-2",
        user_id="user-1",
        conversation_id="conv-2",
        source_path=first.source_path,
        embedding_model="hash-v1",
        embedding_dimension=32,
    )
    same_workspace = service.ingest_from_path(
        workspace_id="ws-1",
        user_id="user-1",
        conversation_id="conv-3",
        source_path=first.source_path,
        embedding_model="hash-v1",
        embedding_dimension=32,
    )

    assert other_workspace.cache_hit is False
    assert same_workspace.cache_hit is True


def test_multiple_files_share_same_collection() -> None:
    vs = _MemoryVectorStore()
    os_ = _MemoryObjectStorage()
    cache = CacheService(adapters=[(TIER_COLD, _MemoryCacheAdapter())])
    service = ChatFileIngestionService(object_storage=os_, vector_store=vs, cache_service=cache)

    for i, name in enumerate(["a.txt", "b.txt"]):
        service.upload_and_ingest(
            workspace_id="ws-1",
            user_id="u",
            conversation_id="conv-shared",
            filename=name,
            content=f"Content {i}\n".encode() * 200,
            embedding_model="hash-v1",
            embedding_dimension=32,
        )

    collection_names = {c.collection_name for c in vs.calls}
    assert collection_names == {"chat_conv-shared"}


def test_each_chunk_keeps_its_text_in_its_metadata() -> None:
    vs = _MemoryVectorStore()
    service = ChatFileIngestionService(
        object_storage=_MemoryObjectStorage(),
        vector_store=vs,
        cache_service=CacheService(adapters=[(TIER_COLD, _MemoryCacheAdapter())]),
    )

    service.upload_and_ingest(
        workspace_id="ws-1",
        user_id="u",
        conversation_id="conv-text",
        filename="notes.txt",
        content=b"A line about the demo project.\n" * 50,
        embedding_model="hash-v1",
        embedding_dimension=32,
    )

    assert vs.metadata
    for metadata in vs.metadata:
        assert "demo project" in metadata["text"]
        assert metadata["filename"] == "notes.txt"
        assert "payload" not in metadata


def test_idempotent_ingest_same_file_twice() -> None:
    """Ingesting the same file twice with the same model writes to cache only once."""
    adapter = _MemoryCacheAdapter()
    service = ChatFileIngestionService(
        object_storage=_MemoryObjectStorage(),
        vector_store=_MemoryVectorStore(),
        cache_service=CacheService(adapters=[(TIER_COLD, adapter)]),
    )

    content = b"Stable content\n" * 300
    service.upload_and_ingest(
        workspace_id="ws-1",
        user_id="u",
        conversation_id="c1",
        filename="f.txt",
        content=content,
        embedding_model="hash-v1",
        embedding_dimension=32,
    )
    service.upload_and_ingest(
        workspace_id="ws-1",
        user_id="u",
        conversation_id="c2",
        filename="f.txt",
        content=content,
        embedding_model="hash-v1",
        embedding_dimension=32,
    )

    # The embedding cache entry should have been written exactly once
    written_keys = [k for k, cnt in adapter.write_count.items() if k.startswith("embeddings:")]
    assert len(written_keys) == 1
    assert adapter.write_count[written_keys[0]] == 1


# ---------------------------------------------------------------------------
# Tests: the index's embedding model (docs/adr/20261203_vector_collection_model_in_core.md)
# ---------------------------------------------------------------------------


def _ingest(service: ChatFileIngestionService, name: str, model: str, dimension: int = 32):
    return service.upload_and_ingest(
        workspace_id="ws-1",
        user_id="u",
        conversation_id="conv-model",
        filename=name,
        content=f"Notes of {name}\n".encode() * 100,
        embedding_model=model,
        embedding_dimension=dimension,
    )


@pytest.fixture
def offline_models(monkeypatch):
    """Any model name embeds offline (hash-based), so two models can be told apart."""
    from naas_abi.apps.nexus.apps.api.app.services.chat import chat_file_ingestion
    from naas_abi.apps.nexus.apps.api.app.services.chat.chat_file_embeddings import (
        embed_many_hash,
    )

    embedded: list[str] = []

    def embed_texts(texts, model, dimension, on_progress=None):
        embedded.append(model)
        return embed_many_hash(texts, model, dimension)

    monkeypatch.setattr(chat_file_ingestion, "embed_texts", embed_texts)
    return embedded


def _service_on(vs: _MemoryVectorStore) -> ChatFileIngestionService:
    return ChatFileIngestionService(
        object_storage=_MemoryObjectStorage(),
        vector_store=vs,
        cache_service=CacheService(adapters=[(TIER_COLD, _MemoryCacheAdapter())]),
    )


def test_a_new_conversation_index_records_its_embedding_model() -> None:
    vs = _MemoryVectorStore()

    result = _ingest(_service_on(vs), "a.txt", "hash-v1")

    info = vs.get_collection_info(result.collection_name)
    assert info.embedding_model == "hash-v1"
    assert info.dimension == 32


def test_files_of_the_same_model_share_the_index() -> None:
    vs = _MemoryVectorStore()
    service = _service_on(vs)

    first = _ingest(service, "a.txt", "hash-v1")
    second = _ingest(service, "b.txt", "hash-v1")

    info = vs.get_collection_info(first.collection_name)
    assert info.embedding_model == "hash-v1"
    assert info.size == first.chunks_count + second.chunks_count


def test_another_model_is_refused_on_a_filled_index(offline_models) -> None:
    """Vectors of two models are not comparable, even at the same dimension: the
    index keeps the model it holds and the file is refused before it is embedded,
    nothing written."""
    vs = _MemoryVectorStore()
    service = _service_on(vs)
    first = _ingest(service, "a.txt", "hash-v1")

    with pytest.raises(ChatFileIngestionError, match="hash-v1") as refused:
        _ingest(service, "b.txt", "hash-v2")

    assert "hash-v2" in str(refused.value)
    assert offline_models == ["hash-v1"]
    info = vs.get_collection_info(first.collection_name)
    assert info.embedding_model == "hash-v1"
    assert info.size == first.chunks_count


@pytest.mark.usefixtures("offline_models")
def test_an_empty_index_takes_the_model_of_its_next_file() -> None:
    """An index emptied of its vectors (or created with no model) holds nothing to
    mix with: it records the model of the file now written."""
    vs = _MemoryVectorStore()
    vs.ensure_collection("chat_conv-model", dimension=32, embedding_model="hash-v1")

    _ingest(_service_on(vs), "a.txt", "hash-v2")

    assert vs.get_collection_info("chat_conv-model").embedding_model == "hash-v2"


@pytest.mark.usefixtures("offline_models")
def test_an_unrecorded_index_whose_vectors_name_another_model_is_refused() -> None:
    """An index older than the recorded model: its vectors' own
    ``embedding_model`` tells what it holds."""
    vs = _MemoryVectorStore()
    vs.ensure_collection("chat_conv-model", dimension=32)
    vs.add_documents(
        "chat_conv-model",
        ["00000000-0000-0000-0000-000000000001"],
        [np.ones(32)],
        metadata=[{"embedding_model": "hash-v1", "text": "older"}],
    )

    with pytest.raises(ChatFileIngestionError, match="hash-v1"):
        _ingest(_service_on(vs), "a.txt", "hash-v2")
    same = _ingest(_service_on(vs), "b.txt", "hash-v1")

    assert vs.get_collection_info("chat_conv-model").size == 1 + same.chunks_count


# ---------------------------------------------------------------------------
# Tests: authorization / path validation
# ---------------------------------------------------------------------------


def test_ingest_from_path_rejects_cross_user_path() -> None:
    service = _make_service()
    with pytest.raises(ChatFileIngestionError, match="belong to user"):
        service.ingest_from_path(
            workspace_id="ws-1",
            user_id="user-1",
            conversation_id="c",
            source_path="naas_abi/my-drive/user-2/uploads/evil.txt",
            embedding_model="hash-v1",
            embedding_dimension=32,
        )


def test_ingest_from_path_rejects_path_traversal() -> None:
    service = _make_service()
    with pytest.raises(ChatFileIngestionError, match="belong to user"):
        service.ingest_from_path(
            workspace_id="ws-1",
            user_id="user-1",
            conversation_id="c",
            source_path="naas_abi/my-drive/user-1/../../etc/passwd",
            embedding_model="hash-v1",
            embedding_dimension=32,
        )


def test_upload_empty_filename_falls_back_to_untitled() -> None:
    """An empty filename is stored as 'untitled' (no extension → unsupported type error)."""
    service = _make_service()
    with pytest.raises(ChatFileIngestionError, match="Unsupported file type"):
        service.upload_and_ingest(
            workspace_id="ws-1",
            user_id="u",
            conversation_id="c",
            filename="",
            content=b"Hello world\n" * 200,
            embedding_model="hash-v1",
            embedding_dimension=32,
        )


def test_upload_filename_with_path_separator_keeps_last_segment() -> None:
    """Filenames with path separators are reduced to their last component."""
    service = _make_service()
    result = service.upload_and_ingest(
        workspace_id="ws-1",
        user_id="u",
        conversation_id="c",
        filename="../../notes.txt",
        content=b"Hello world\n" * 200,
        embedding_model="hash-v1",
        embedding_dimension=32,
    )
    # Only the final component must appear in the stored path
    assert "etc" not in result.source_path
    assert result.source_path.endswith("notes.txt")


# ---------------------------------------------------------------------------
# Tests: file conversion
# ---------------------------------------------------------------------------


def test_ingest_docx_content() -> None:
    service = _make_service()
    result = service.upload_and_ingest(
        workspace_id="ws-1",
        user_id="u",
        conversation_id="c",
        filename="doc.docx",
        content=_minimal_docx("Hello DOCX world"),
        embedding_model="hash-v1",
        embedding_dimension=32,
    )
    assert result.chunks_count > 0
    assert result.cache_hit is False


def test_ingest_pptx_content() -> None:
    service = _make_service()
    result = service.upload_and_ingest(
        workspace_id="ws-1",
        user_id="u",
        conversation_id="c",
        filename="slides.pptx",
        content=_minimal_pptx("Hello PPTX world"),
        embedding_model="hash-v1",
        embedding_dimension=32,
    )
    assert result.chunks_count > 0


def test_ingest_unsupported_extension_raises() -> None:
    service = _make_service()
    with pytest.raises(ChatFileIngestionError, match="Unsupported file type"):
        service.upload_and_ingest(
            workspace_id="ws-1",
            user_id="u",
            conversation_id="c",
            filename="archive.zip",
            content=b"PK\x03\x04",
            embedding_model="hash-v1",
            embedding_dimension=32,
        )


def test_ingest_bad_docx_raises() -> None:
    service = _make_service()
    with pytest.raises(ChatFileIngestionError, match="Invalid DOCX"):
        service.upload_and_ingest(
            workspace_id="ws-1",
            user_id="u",
            conversation_id="c",
            filename="bad.docx",
            content=b"not a zip",
            embedding_model="hash-v1",
            embedding_dimension=32,
        )


def _minimal_xlsx(sheets: dict[str, list[list[object]]]) -> bytes:
    """Build an in-memory .xlsx with the given {sheet_name: [[row]]} data."""
    import openpyxl

    wb = openpyxl.Workbook()
    wb.remove(wb.active)  # remove default empty sheet
    for sheet_name, rows in sheets.items():
        ws = wb.create_sheet(title=sheet_name)
        for row in rows:
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_ingest_xlsx_single_sheet() -> None:
    """A single-sheet workbook produces a Markdown table with the sheet as heading."""
    service = _make_service()
    content = _minimal_xlsx(
        {
            "Sales": [
                ["Name", "Q1", "Q2"],
                ["Alice", 100, 200],
                ["Bob", 150, 250],
            ]
        }
    )
    result = service.upload_and_ingest(
        workspace_id="ws-1",
        user_id="u",
        conversation_id="c",
        filename="report.xlsx",
        content=content,
        embedding_model="hash-v1",
        embedding_dimension=32,
    )
    assert result.chunks_count > 0
    assert result.cache_hit is False


def test_ingest_xlsx_multiple_sheets() -> None:
    """Multi-sheet workbooks include a heading per sheet."""
    service = _make_service()
    content = _minimal_xlsx(
        {
            "Sheet1": [["A", "B"], [1, 2]],
            "Sheet2": [["X", "Y"], [3, 4]],
        }
    )
    result = service.upload_and_ingest(
        workspace_id="ws-1",
        user_id="u",
        conversation_id="c",
        filename="multi.xlsx",
        content=content,
        embedding_model="hash-v1",
        embedding_dimension=32,
    )
    assert result.chunks_count > 0


def test_ingest_xlsx_bad_content_raises() -> None:
    service = _make_service()
    with pytest.raises(ChatFileIngestionError, match="Invalid XLSX"):
        service.upload_and_ingest(
            workspace_id="ws-1",
            user_id="u",
            conversation_id="c",
            filename="bad.xlsx",
            content=b"not an xlsx",
            embedding_model="hash-v1",
            embedding_dimension=32,
        )


# ---------------------------------------------------------------------------
# Tests: what one file may cost the converter
# ---------------------------------------------------------------------------


def _docx_with_document(xml: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


def test_chat_ingestion_keeps_archive_members_bounded(monkeypatch) -> None:
    monkeypatch.setattr(ChatFileIngestionService, "max_member_bytes", 64 * 1024)
    body = b"<w:p><w:r><w:t>" + b"a" * (256 * 1024) + b"</w:t></w:r></w:p>"
    xml = (
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b"<w:body>" + body + b"</w:body></w:document>"
    )
    content = _docx_with_document(xml)
    assert len(content) < 16 * 1024  # small upload, large member
    with pytest.raises(ChatFileIngestionError, match="too large"):
        ChatFileIngestionService._docx_to_markdown(content)


def test_chat_ingestion_keeps_the_archive_total_bounded(monkeypatch) -> None:
    monkeypatch.setattr(ChatFileIngestionService, "max_archive_bytes", 64 * 1024)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for i in range(1, 10):
            zf.writestr(f"ppt/slides/slide{i}.xml", b" " * (16 * 1024))
    with pytest.raises(ChatFileIngestionError, match="expands past"):
        ChatFileIngestionService._pptx_to_markdown(buf.getvalue())


def test_chat_ingestion_keeps_extracted_text_bounded(monkeypatch) -> None:
    monkeypatch.setattr(ChatFileIngestionService, "max_text_chars", 1000)
    paragraphs = "".join(f"<w:p><w:r><w:t>{'b' * 100}</w:t></w:r></w:p>" for _ in range(20))
    xml = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{paragraphs}</w:body></w:document>"
    ).encode()
    with pytest.raises(ChatFileIngestionError, match="too much text"):
        ChatFileIngestionService._docx_to_markdown(_docx_with_document(xml))
    service = _make_service()
    with pytest.raises(ChatFileIngestionError, match="too much text"):
        service._to_markdown("notes.txt", b"c" * 2000)
    assert service._to_markdown("notes.txt", b"c" * 10) == "c" * 10


def test_chat_ingestion_keeps_the_source_size_bounded(monkeypatch) -> None:
    monkeypatch.setattr(ChatFileIngestionService, "max_source_bytes", 1024)
    service = _make_service()
    with pytest.raises(ChatFileIngestionError, match="too large"):
        service.upload_and_ingest(
            workspace_id="ws",
            user_id="u1",
            conversation_id="c1",
            filename="big.txt",
            content=b"x" * 2048,
        )


def test_chat_ingestion_keeps_a_workbook_within_its_text_limit(monkeypatch) -> None:
    """Cells count once, as text: a workbook whose text fits is ingested."""
    openpyxl = pytest.importorskip("openpyxl")
    monkeypatch.setattr(ChatFileIngestionService, "max_text_chars", 2000)

    def workbook(rows: int) -> bytes:
        wb = openpyxl.Workbook()
        ws = wb.active
        for _ in range(rows):
            ws.append(["x" * 10, "y" * 10])
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    text = ChatFileIngestionService._xlsx_to_markdown(workbook(60))  # 1,200 characters of cells
    assert text.count("x" * 10) == 60
    with pytest.raises(ChatFileIngestionError, match="too much text"):
        ChatFileIngestionService._xlsx_to_markdown(workbook(120))  # 2,400
