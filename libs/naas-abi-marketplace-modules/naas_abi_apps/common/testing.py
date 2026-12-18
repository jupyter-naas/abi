"""Fakes of the engine services for the modules' offline tests (no broker)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult


class EchoModel(BaseChatModel):
    """Answers ``reply`` and records the tools bound to it."""

    reply: str = "ok"
    tools: list = []

    @property
    def _llm_type(self) -> str:
        return "echo"

    def bind_tools(self, tools, **kwargs):
        self.tools = list(tools)
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        return ChatResult(generations=[ChatGeneration(message=AIMessage(self.reply))])


class FakeEmbeddings:
    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0] for _ in texts]

    async def aembed_query(self, text: str) -> list[float]:
        return [1.0, 0.0]


class FakeRegistry:
    def __init__(self, reply: str = "ok") -> None:
        self.model = EchoModel(reply=reply)
        self.asked: list[str] = []

    async def get_default_chat_model(self):
        self.asked.append("")
        return SimpleNamespace(model=self.model)

    async def get_chat_model(self, name: str):
        self.asked.append(name)
        return SimpleNamespace(model=self.model)

    async def get_default_embedding_model(self):
        return SimpleNamespace(canonical_id="fake-embeddings", model=FakeEmbeddings())

    async def get_embedding_model(self, name: str):
        return SimpleNamespace(canonical_id=name, model=FakeEmbeddings())


class FakeDocuments:
    async def ensure_collection(self, request) -> None:
        return None


class FakeSecrets:
    """As the engine for a module account: a name outside a module prefix
    (``<module id>/NAME``) is refused, so a module reading a bare name fails
    here as it would against the engine."""

    def __init__(self, values: dict[str, str]) -> None:
        self.values = dict(values)

    async def get(self, key: str, default: Any = None) -> Any:
        from naas_abi_sdk.services.errors import PermissionDenied

        if "/" not in key:
            raise PermissionDenied(
                "PERMISSION_DENIED", "this secret is not the caller's"
            )
        return self.values.get(key, default)


class MemoryStorage:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    async def put_object(self, prefix: str, key: str, content: bytes) -> None:
        self.objects[(prefix, key)] = content

    async def get_object(self, prefix: str, key: str) -> bytes:
        return self.objects[(prefix, key)]


def module_secrets(module_id: str, values: dict[str, str]) -> dict[str, str]:
    """``values`` as the engine stores a module's secrets: ``<module id>/NAME``."""
    return {f"{module_id}/{name}": value for name, value in values.items()}


def fake_engine(secrets: dict[str, str] | None = None, reply: str = "ok") -> Any:
    return SimpleNamespace(
        services=SimpleNamespace(
            model_registry=FakeRegistry(reply),
            document=FakeDocuments(),
            secret=FakeSecrets(secrets or {}),
            object_storage=MemoryStorage(),
        )
    )


def bound_tool_names(engine: Any) -> set[str]:
    """Names of the tools the agent bound to the engine's (fake) chat model."""
    return {tool.name for tool in engine.services.model_registry.model.tools}


def no_core_import(*modules: str) -> str | None:
    """Import ``modules`` in a fresh interpreter; the first core/marketplace
    module imported, or None. A remote module reaches the engine over NATS."""
    import os
    import subprocess
    import sys

    code = (
        f"import importlib, sys; [importlib.import_module(m) for m in {list(modules)!r}]; "
        "bad = [m for m in sys.modules if m.split('.')[0] in "
        "('naas_abi_core', 'naas_abi', 'naas_abi_marketplace')]; "
        "print(bad[0] if bad else '')"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    result = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip() or None


class FakeTripleStore:
    """In-memory named graphs (rdflib Dataset) behind the SDK facade's
    ``insert`` / ``query``: SPARQL runs for real, ``FROM <graph>`` included."""

    def __init__(self) -> None:
        from rdflib import Dataset

        # As the deployed Fuseki (tdb:unionDefaultGraph): a query without
        # FROM/GRAPH sees every named graph. The embedded Oxigraph of local dev
        # does not, so such templates find nothing there.
        self.dataset = Dataset(default_union=True)
        self.inserts: list[tuple[str, int]] = []

    async def insert(self, triples: Any, graph_name: Any) -> None:
        from rdflib import URIRef

        graph = self.dataset.graph(URIRef(str(graph_name)))
        for triple in triples:
            graph.add(triple)
        self.inserts.append((str(graph_name), len(triples)))

    async def query(self, query: str) -> Any:
        return self.dataset.query(query)

    async def get_subject_graph(self, subject: str, graph_name: str = "*") -> Any:
        from rdflib import Graph, URIRef

        graph = Graph()
        for triple in self.dataset.triples((URIRef(subject), None, None)):
            graph.add(triple)
        return graph


class FakeVectorStore:
    """In-memory collections behind the SDK facade's calls; ``search_similar``
    ranks by cosine similarity."""

    def __init__(self) -> None:
        self.collections: dict[str, dict[str, tuple[list[float], dict]]] = {}
        self.models: dict[str, str | None] = {}
        self.added: list[tuple[str, int]] = []

    async def list_collections(self) -> list[str]:
        return list(self.collections)

    async def ensure_collection(
        self,
        collection_name: str,
        dimension: int,
        distance_metric: str = "cosine",
        recreate: bool = False,
        embedding_model: str | None = None,
    ) -> None:
        """As the engine's: the model is recorded when the collection is created."""
        if recreate:
            self.collections.pop(collection_name, None)
        if collection_name not in self.collections:
            self.collections[collection_name] = {}
            self.models[collection_name] = embedding_model

    async def get_collection_info(self, collection_name: str):
        return SimpleNamespace(
            name=collection_name,
            size=len(self.collections[collection_name]),
            embedding_model=self.models.get(collection_name),
        )

    async def add_documents(self, collection_name, ids, vectors, metadata=None):
        collection = self.collections[collection_name]
        for i, (id_, vector) in enumerate(zip(ids, vectors)):
            collection[id_] = (list(vector), (metadata or [{}] * len(ids))[i])
        self.added.append((collection_name, len(ids)))

    async def list_documents(self, collection_name, *, limit=100, cursor=None):
        ids = sorted(self.collections[collection_name])
        start = int(cursor or 0)
        page = ids[start : start + limit]
        return SimpleNamespace(
            documents=[SimpleNamespace(id=i) for i in page],
            next_cursor=str(start + limit) if start + limit < len(ids) else None,
        )

    async def search_similar(
        self, collection_name, query_vector, k=10, include_metadata=True
    ):
        import math

        def cosine(a: list[float], b: list[float]) -> float:
            norm = math.hypot(*a) * math.hypot(*b)
            return sum(x * y for x, y in zip(a, b)) / norm if norm else 0.0

        scored = sorted(
            (
                SimpleNamespace(id=i, score=cosine(list(query_vector), v), metadata=m)
                for i, (v, m) in self.collections[collection_name].items()
            ),
            key=lambda r: -r.score,
        )
        return scored[:k]


class FakeCache:
    """The cache service's ``get`` / ``set_json``: a miss raises, as the SDK's
    ``CacheNotFoundError`` does."""

    def __init__(self) -> None:
        self.values: dict[str, Any] = {}

    async def get(self, key: str, ttl: Any = None) -> Any:
        if key not in self.values:
            raise KeyError(key)
        return self.values[key]

    async def set_json(self, key: str, value: Any) -> None:
        self.values[key] = value
