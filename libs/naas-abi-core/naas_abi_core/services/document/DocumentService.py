import inspect
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

from naas_abi_core import logger
from naas_abi_core.services.document.DocumentPort import (
    MAX_AGGREGATE_IN_VALUES,
    BatchOperation,
    CollectionNotFound,
    CollectionSpec,
    Document,
    DocumentNotFound,
    DocumentWrite,
    Event,
    IDocumentAdapter,
    OrderBy,
    Page,
    Predicate,
    Put,
    UniqueViolation,
    Value,
    VersionConflict,
    validate_batch,
    validate_data,
    validate_max_bytes,
    validate_name,
    validate_query,
    validate_version,
    validate_writes,
)
from naas_abi_core.services.document.iam_catalog import (
    CATALOG,
    COLLECTION,
    CORE_NAMESPACES,
    DOCUMENT,
    NAMESPACE,
)
from naas_abi_core.services.document.ontologies.modules.DocumentEventOntology import (
    CollectionDropped,
    CollectionEnsured,
    DocumentsDeleted,
    DocumentsPut,
    DocumentStoreError,
)
from naas_abi_core.services.iam.enforcement import ResourceGuard
from naas_abi_core.services.iam.listing import ResourceLister, named_lister
from naas_abi_core.services.ServiceBase import ServiceBase
from naas_abi_core.utils.aggregation import (
    Aggregation,
    Grouping,
    validate_groupings,
    validate_limit,
)


def _max_bytes(find: Callable[..., Any], max_bytes: int | None) -> dict[str, int]:
    """A byte budget, for an adapter whose ``find`` takes one: an adapter
    written before the keyword answers unbounded pages, which the NATS primary
    still sends whole (RPC overflow)."""
    if max_bytes is None:
        return {}
    parameters = inspect.signature(find).parameters
    if "max_bytes" not in parameters and not any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values()
    ):
        return {}
    return {"max_bytes": max_bytes}


# The core's own namespaces (``naas_abi_core.*``: the activity log, the engine's
# agent memory) record no events: the activity log stores through this service,
# and recording its writes would make each logged request a second record.
_UNRECORDED_PREFIX = CORE_NAMESPACES.removesuffix("*")
# Answers to the request, not failures of the store: a missing target, a
# conditional write that does not hold, a unique constraint.
_OUTCOMES = (CollectionNotFound, DocumentNotFound, VersionConflict, UniqueViolation)


class DocumentService(ServiceBase):
    """Namespace-bound collections. One document is the unit of atomicity.

    put replaces the complete document. if_version=None is unconditional,
    zero is create-only, and a positive version is compare-and-swap. Bulk
    helpers can commit a prefix before an error; they are not transactions.
    ``batch`` is: all or none, inside one partition. ``put_batch`` is: its
    writes are applied together, or none is.

    Two adapter-specific caveats do not change results but can change timing
    or query plans across backends: the PostgreSQL adapter takes a catalog
    row lock on every operation (reads included) to coordinate with
    concurrent declaration/drop changes, while the SQLite adapter does not;
    and an `indexed=True` string/bytes field is fully index-backed for
    ORDER BY on PostgreSQL only up to a 256-character prefix (SQLite indexes
    the full value), so PostgreSQL can fall back to an in-memory sort for
    fields that commonly share a long prefix.

    Wired into an engine, every operation is authorized on
    ``namespace/<ns>``, ``collection/<ns>/<c>`` or ``document/<ns>/<c>/<id>``
    for whoever calls, in process or over NATS: the namespace a
    view is bound to is a name like any other, which the caller's policies
    must cover. A collection the caller may not see is ``CollectionNotFound``,
    a document ``DocumentNotFound``. Namespace administration (``Namespaces``,
    ``EnsureCollection``, ``DropCollection``) is granted by policy, to no
    identity implicitly; the built-in IdP's namespace is sealed to it.
    """

    def __init__(self, adapter: IDocumentAdapter, namespace: str):
        super().__init__()
        self.__adapter = adapter
        self.__namespace = validate_name(namespace)
        self.__can_bind_namespaces = False
        self._guard = ResourceGuard.of(CATALOG, self)

    def __collection(self, action: str, collection: str) -> None:
        self._guard.require(
            action,
            COLLECTION,
            [self.namespace, collection],
            not_found=lambda: CollectionNotFound(
                f"Collection {self.namespace}/{collection} not found"
            ),
        )

    def __document(self, action: str, collection: str, id: str) -> None:
        self._guard.require(
            action,
            DOCUMENT,
            [self.namespace, collection, id],
            not_found=lambda: DocumentNotFound(
                f"Document {self.namespace}/{collection}/{id} not found"
            ),
        )

    def __publish(self, event: Any) -> None:
        """Record a change in the event log: best effort, never failing it."""
        if self.__namespace.startswith(_UNRECORDED_PREFIX):
            return
        if not self.services_wired or not self.services.events_available():
            return
        try:
            self.services.events.emit(event)
        except Exception as exc:  # noqa: BLE001
            # The document store is the source of truth; its events never break it.
            logger.warning(f"DocumentService: failed to publish event: {exc}")

    @contextmanager
    def __recorded_failure(self, operation: str, collection: str) -> Iterator[None]:
        """A store failure of ``operation`` as a ``DocumentStoreError``, then
        raised. The exception's class only: its message may quote document data."""
        try:
            yield
        except _OUTCOMES:
            raise
        except Exception as exc:
            self.__publish(
                DocumentStoreError(
                    namespace=self.__namespace,
                    collection_name=collection,
                    operation=operation,
                    error_type=type(exc).__name__,
                )
            )
            raise

    @classmethod
    def _for_engine(cls, adapter: IDocumentAdapter) -> "DocumentService":
        root = cls(adapter, namespace="__engine__")
        root.__can_bind_namespaces = True
        return root

    @property
    def adapter(self) -> IDocumentAdapter:
        return self.__adapter

    @property
    def namespace(self) -> str:
        if self.__can_bind_namespaces:
            raise PermissionError("The engine document root only binds namespaces")
        return self.__namespace

    def for_namespace(self, namespace: str) -> "DocumentService":
        """A view bound to ``namespace``; only the engine root can create one.

        Module proxies bind their own module's namespace; ``document_admin``
        binds any. Binding grants nothing: every call on the view is
        authorized for its caller.
        """
        if not self.__can_bind_namespaces:
            raise PermissionError("A bound document service cannot change namespace")
        scoped = DocumentService(self.__adapter, namespace)
        if self.services_wired:
            scoped.set_services(self.services)
        return scoped

    def _for_namespace(self, namespace: str) -> "DocumentService":
        """Composition-root hook kept for existing callers; see ``for_namespace``."""
        return self.for_namespace(namespace)

    def iam_listers(self) -> dict[tuple[str, str], ResourceLister]:
        """What IAM lists of this service for the policy builder (read unchecked:
        IAM filters it as the caller): its namespaces
        (the engine's root service only)."""
        return {
            (CATALOG.service, "namespace"): named_lister(
                lambda query: self.__adapter.namespaces(),
                lambda namespace: self._guard.name("namespace", [namespace]),
                str,
            )
        }

    def namespaces(self) -> list[str]:
        """Namespaces holding at least one collection that the caller may list;
        engine root only."""
        if not self.__can_bind_namespaces:
            raise PermissionError("A bound document service cannot list namespaces")
        return self._guard.filter(
            "Namespaces", NAMESPACE, self.__adapter.namespaces(), lambda ns: [ns]
        )

    def ensure_collection(self, spec: CollectionSpec) -> None:
        """Declare a collection; a create: a new namespace is
        placed in the container of the call, or on the platform."""
        namespace = self.namespace
        name = validate_name(spec.name)
        commit = self._guard.create(
            "EnsureCollection",
            COLLECTION,
            [namespace, name],
            prefix=(NAMESPACE, [namespace]),
            exists=lambda: name in self.__adapter.collections(namespace),
            prefix_exists=lambda: namespace in self.__adapter.namespaces(),
            not_found=lambda: CollectionNotFound(
                f"Collection {namespace}/{name} not found"
            ),
        )
        with self.__recorded_failure("ensure_collection", name):
            self.__adapter.ensure_collection(namespace, spec)
        commit()
        self.__publish(CollectionEnsured(namespace=namespace, collection_name=name))

    def drop_collection(self, collection: str) -> None:
        collection = validate_name(collection)
        self.__collection("DropCollection", collection)
        with self.__recorded_failure("drop_collection", collection):
            self.__adapter.drop_collection(self.namespace, collection)
        self.__publish(
            CollectionDropped(namespace=self.namespace, collection_name=collection)
        )

    def collections(self) -> list[str]:
        """The namespace's collections the caller may list; none when it may
        not see the namespace."""
        namespace = self.namespace
        try:
            self._guard.require_visible(
                NAMESPACE, [namespace], not_found=lambda: CollectionNotFound(namespace)
            )
        except CollectionNotFound:
            return []
        return self._guard.filter(
            "Collections",
            COLLECTION,
            self.__adapter.collections(namespace),
            lambda name: [namespace, name],
        )

    def collection_spec(self, collection: str) -> CollectionSpec:
        """Declared fields and unique groups. Raises ``CollectionNotFound``."""
        self.__collection("CollectionSpec", validate_name(collection))
        return self.__adapter.collection_spec(self.namespace, validate_name(collection))

    def put(
        self,
        collection: str,
        id: str,
        data: dict[str, Value],
        *,
        if_version: int | None = None,
    ) -> Document:
        validate_data(data)
        validate_version(if_version)
        self.__document("Put", validate_name(collection), validate_name(id))
        with self.__recorded_failure("put", collection):
            document = self.__adapter.put(
                self.namespace,
                validate_name(collection),
                validate_name(id),
                data,
                if_version,
            )
        self.__publish(
            DocumentsPut(
                namespace=self.namespace,
                collection_name=collection,
                document_count=1,
                document_id=id,
            )
        )
        return document

    def put_batch(self, writes: Sequence[DocumentWrite]) -> list[int]:
        """Every write in one transaction, in order: all are applied, or none
        (``VersionConflict`` when a write's ``if_version`` does not hold).
        Returns each write's new version. At most ``MAX_BATCH_WRITES``.

        Authorized as that many ``put``: ``Put`` on each document, the first
        refused failing the batch with its outcome, before anything is written.
        """
        writes = validate_writes(writes)
        if not writes:
            return []
        self._guard.require_all(
            "Put",
            DOCUMENT,
            [[self.namespace, write.collection, write.id] for write in writes],
            not_found=lambda: DocumentNotFound(
                f"A document of the batch in {self.namespace} not found"
            ),
        )
        with self.__recorded_failure("put_batch", writes[0].collection):
            versions = self.__adapter.put_batch(self.namespace, writes)
        # One event per collection, in the order the batch first names it.
        counts = Counter(write.collection for write in writes)
        for collection, count in counts.items():
            ids = [write.id for write in writes if write.collection == collection]
            self.__publish(
                DocumentsPut(
                    namespace=self.namespace,
                    collection_name=collection,
                    document_count=count,
                    document_id=ids[0] if count == 1 else None,
                )
            )
        return versions

    def get(self, collection: str, id: str) -> Document:
        self.__document("Get", validate_name(collection), validate_name(id))
        return self.__adapter.get(
            self.namespace, validate_name(collection), validate_name(id)
        )

    def find_one(self, collection: str, where: Iterable[Predicate]) -> Document | None:
        page = self.find(collection, where=where, limit=1)
        return page.items[0] if page.items else None

    def exists(self, collection: str, id: str) -> bool:
        try:
            self.get(collection, id)
            return True
        except DocumentNotFound:
            return False

    def delete(
        self, collection: str, id: str, *, if_version: int | None = None
    ) -> None:
        validate_version(if_version)
        self.__document("Delete", validate_name(collection), validate_name(id))
        with self.__recorded_failure("delete", collection):
            self.__adapter.delete(
                self.namespace, validate_name(collection), validate_name(id), if_version
            )
        self.__publish(
            DocumentsDeleted(
                namespace=self.namespace,
                collection_name=collection,
                document_count=1,
                document_id=id,
            )
        )

    def find(
        self,
        collection: str,
        *,
        where: Iterable[Predicate] = (),
        order_by: OrderBy = None,
        limit: int = 100,
        cursor: str | None = None,
        max_bytes: int | None = None,
    ) -> Page:
        """A page of at most ``limit`` items, cut earlier by ``max_bytes``
        (see ``IDocumentAdapter.find``); follow ``cursor`` until it is None."""
        where = validate_query(where, order_by, limit)
        validate_max_bytes(max_bytes)
        # Checked once, on the collection: results are not filtered.
        self.__collection("Find", validate_name(collection))
        return self.__adapter.find(
            self.namespace,
            validate_name(collection),
            where,
            order_by,
            limit,
            cursor,
            **_max_bytes(self.__adapter.find, max_bytes),
        )

    def iterate(
        self,
        collection: str,
        *,
        where: Iterable[Predicate] = (),
        order_by: OrderBy = None,
        batch: int = 500,
        max_bytes: int | None = None,
    ) -> Iterator[Document]:
        # where/collection are validated once here rather than by find() on
        # every page, since neither changes across pages of the same query.
        where = validate_query(where, order_by, batch)
        validate_max_bytes(max_bytes)
        collection = validate_name(collection)
        self.__collection("Find", collection)
        cursor = None
        while True:
            page = self.__adapter.find(
                self.namespace,
                collection,
                where,
                order_by,
                batch,
                cursor,
                **_max_bytes(self.__adapter.find, max_bytes),
            )
            yield from page.items
            cursor = page.cursor
            if cursor is None:
                break

    def count(self, collection: str, where: Iterable[Predicate] = ()) -> int:
        where = validate_query(where)
        self.__collection("Count", validate_name(collection))
        return self.__adapter.count(self.namespace, validate_name(collection), where)

    def aggregate(
        self,
        collection: str,
        groupings: Iterable[Grouping],
        *,
        where: Iterable[Predicate] = (),
        order_by: OrderBy = None,
        limit: int | None = None,
    ) -> Aggregation:
        """Counts, newest dates and quantiles of the matching documents, per
        group, computed in the store (``IDocumentAdapter.aggregate``): only the
        figures are returned. It reads values, so it is authorized as ``Find``."""
        where = validate_query(where, order_by, max_in_values=MAX_AGGREGATE_IN_VALUES)
        groupings = validate_groupings(groupings)
        validate_limit(limit)
        self.__collection("Find", validate_name(collection))
        return self.__adapter.aggregate(
            self.namespace, collection, where, groupings, order_by, limit
        )

    def batch(
        self,
        partition: str,
        operations: Iterable[BatchOperation],
        *,
        events: Iterable[Event] = (),
    ) -> list[Document | None]:
        """Apply ``Put`` and ``Delete`` operations and append ``events`` to
        the outbox, all or none, in one partition of this namespace.

        Every collection must declare a partition key, and every put's
        partition field must equal ``partition`` (else ``PartitionMismatch``).
        At most 100 entries (operations and events) and 2 MB of JSON; each
        document at most once. A failure raises the single call's exception
        (``VersionConflict``, ``UniqueViolation``, ``PartitionMismatch``,
        ``CollectionNotFound``) with ``index``, the failed operation. Each
        operation is authorized as its ``Put`` or ``Delete``. The result is
        in the order of the operations: a ``Document`` for a put, None for a
        delete.
        """
        checked, checked_events = validate_batch(partition, operations, events)
        for operation in checked:
            self.__document(
                "Put" if isinstance(operation, Put) else "Delete",
                operation.collection,
                operation.id,
            )
        return self.__adapter.batch(self.namespace, partition, checked, checked_events)

    def put_many(
        self, collection: str, items: Mapping[str, dict[str, Value]]
    ) -> list[Document]:
        return [self.put(collection, id, data) for id, data in items.items()]

    def delete_many(self, collection: str, where: Iterable[Predicate]) -> int:
        deleted = 0
        for document in self.iterate(collection, where=where):
            self.delete(collection, document.id, if_version=document.version)
            deleted += 1
        return deleted
