from __future__ import annotations

from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from naas_abi_proto.document.v1 import document_pb2 as pb
from naas_abi_proto.document.values import decode_data, encode_data, encode_value

from naas_abi_sdk.services._codec import ServiceProxy, message
from naas_abi_sdk.services.errors import DocumentNotFound, domain_error
from naas_abi_sdk.services.models import (
    CollectionSpec,
    Delete,
    Document,
    Event,
    Page,
    Put,
)
from naas_abi_sdk.transport import RPCError

Predicate = tuple[str, str, Any]
OrderBy = tuple[str, str] | None


def _document(doc) -> Document:
    return Document(
        doc.id,
        decode_data(doc.data),
        datetime.fromisoformat(doc.created_at),
        datetime.fromisoformat(doc.updated_at),
        doc.version,
    )


def _where(where):
    return [
        pb.Predicate(field=f, operator=o, value=encode_value(v)) for f, o, v in where
    ]


class DocumentService(ServiceProxy):
    domain = "document"

    @property
    def namespace(self) -> str:
        return self._client.namespace

    @property
    def rpc(self):
        """Explicit low-level escape hatch, retaining this module's namespace."""
        return self._client

    async def _call(self, operation, request):
        try:
            return await getattr(self._client, operation)(request)
        except RPCError as exc:
            raise domain_error(exc) from exc

    async def ensure_collection(self, spec: CollectionSpec) -> None:
        await self._call(
            "ensure_collection",
            pb.EnsureCollectionRequest(
                spec=pb.CollectionSpec(
                    name=spec.name,
                    fields=[message(pb.FieldSpec, f) for f in spec.fields],
                    unique_together=[
                        pb.UniqueGroup(fields=g) for g in spec.unique_together
                    ],
                    partition_key=spec.partition_key,
                    indexes=[
                        pb.IndexSpec(equal=i.equal, sort=i.sort) for i in spec.indexes
                    ],
                )
            ),
        )

    async def drop_collection(self, collection: str) -> None:
        await self._call(
            "drop_collection", pb.DropCollectionRequest(collection=collection)
        )

    async def collections(self) -> list[str]:
        return list(
            (await self._call("collections", pb.CollectionsRequest())).collections
        )

    async def put(
        self,
        collection: str,
        id: str,
        data: dict[str, Any],
        *,
        if_version: int | None = None,
    ) -> Document:
        result = await self._call(
            "put",
            pb.PutRequest(
                collection=collection,
                id=id,
                data=encode_data(data),
                if_version=if_version,
            ),
        )
        return _document(result.document)

    async def get(self, collection: str, id: str) -> Document:
        return _document(
            (
                await self._call("get", pb.GetRequest(collection=collection, id=id))
            ).document
        )

    async def exists(self, collection: str, id: str) -> bool:
        try:
            await self.get(collection, id)
        except DocumentNotFound:
            return False
        return True

    async def delete(
        self, collection: str, id: str, *, if_version: int | None = None
    ) -> None:
        await self._call(
            "delete",
            pb.DeleteRequest(collection=collection, id=id, if_version=if_version),
        )

    async def find(
        self,
        collection: str,
        *,
        where: Iterable[Predicate] = (),
        order_by: OrderBy = None,
        limit: int = 100,
        cursor: str | None = None,
        max_bytes: int | None = None,
    ) -> Page:
        """At most ``limit`` items; with ``max_bytes`` the engine stops the page
        before the item that would take it past that size (always at least one
        item), and it caps every page to fit the broker. Follow ``cursor``
        until it is None: a short page is not the end."""
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("Page size must be between 1 and 1000")
        if max_bytes is not None and (type(max_bytes) is not int or max_bytes < 1):
            raise ValueError("max_bytes must be a positive integer or None")
        result = await self._call(
            "find",
            pb.FindRequest(
                collection=collection,
                where=_where(where),
                order_by=pb.OrderBy(field=order_by[0], direction=order_by[1])
                if order_by
                else None,
                limit=limit,
                cursor=cursor,
                max_bytes=max_bytes,
            ),
        )
        return Page(
            [_document(d) for d in result.items],
            result.cursor if result.HasField("cursor") else None,
        )

    async def iterate(
        self,
        collection: str,
        *,
        where: Iterable[Predicate] = (),
        order_by: OrderBy = None,
        batch: int = 500,
        max_bytes: int | None = None,
    ) -> AsyncIterator[Document]:
        predicates = tuple(where)
        cursor = None
        while True:
            page = await self.find(
                collection,
                where=predicates,
                order_by=order_by,
                limit=batch,
                cursor=cursor,
                max_bytes=max_bytes,
            )
            for doc in page.items:
                yield doc
            if page.cursor is None:
                break
            cursor = page.cursor

    async def find_one(
        self, collection: str, where: Iterable[Predicate]
    ) -> Document | None:
        page = await self.find(collection, where=where, limit=1)
        return page.items[0] if page.items else None

    async def count(self, collection: str, where: Iterable[Predicate] = ()) -> int:
        return (
            await self._call(
                "count", pb.CountRequest(collection=collection, where=_where(where))
            )
        ).count

    async def batch(
        self,
        partition: str,
        operations: Sequence[Put | Delete],
        *,
        events: Sequence[Event] = (),
    ) -> list[Document | None]:
        """``Put`` and ``Delete`` operations and outbox ``events``, all or none,
        in one partition of the module's namespace (collections that declare a
        partition key). At most 100 entries and 2 MB of JSON. A failure raises
        the single call's error with ``index``, the failed operation. The
        result is in the order of the operations: a ``Document`` for a put,
        None for a delete."""
        request = pb.BatchRequest(
            partition=partition,
            operations=[
                pb.BatchOperation(
                    put=pb.BatchPut(
                        collection=o.collection,
                        id=o.id,
                        data=encode_data(o.data),
                        if_version=o.if_version,
                    )
                )
                if isinstance(o, Put)
                else pb.BatchOperation(
                    delete=pb.BatchDelete(
                        collection=o.collection, id=o.id, if_version=o.if_version
                    )
                )
                for o in operations
            ],
            events=[
                pb.BatchEvent(
                    type=e.type, payload=encode_data(e.payload), delivery=e.delivery
                )
                for e in events
            ],
        )
        try:
            result = await self._client.batch(request)
        except RPCError as exc:
            error = domain_error(exc)
            response = exc.response
            index = (
                response.failed_index
                if response is not None and response.HasField("failed_index")
                else None
            )
            error.index = index  # type: ignore[attr-defined]
            raise error from exc
        return [
            _document(r.document) if r.HasField("document") else None
            for r in result.results
        ]

    async def put_many(
        self, collection: str, items: Mapping[str, dict[str, Any]]
    ) -> list[Document]:
        return [await self.put(collection, id, data) for id, data in items.items()]

    async def delete_many(self, collection: str, where: Iterable[Predicate]) -> int:
        count = 0
        async for doc in self.iterate(collection, where=where):
            await self.delete(collection, doc.id, if_version=doc.version)
            count += 1
        return count
