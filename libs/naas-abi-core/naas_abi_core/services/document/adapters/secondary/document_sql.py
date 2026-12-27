"""Shared SQL implementation; all backend details remain in secondary adapters."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any, NamedTuple, cast

from naas_abi_core.services.document.adapters.secondary.document_codec import (
    DATE_KEY,
    ValueKind,
    decode,
    dumps,
    encode,
    sqlite_json_key,
    storage_key,
    value_sort_parts,
)
from naas_abi_core.services.document.DocumentPort import (
    MAX_AGGREGATE_IN_VALUES,
    CollectionNotFound,
    CollectionSpec,
    Document,
    DocumentNotFound,
    DocumentWrite,
    FieldSpec,
    OrderBy,
    Page,
    Predicate,
    Value,
    VersionConflict,
    validate_data,
    validate_max_bytes,
    validate_name,
    validate_query,
    validate_value,
    validate_version,
    validate_writes,
)
from naas_abi_core.utils.aggregation import (
    Aggregation,
    Group,
    Grouping,
    Key,
    Path,
    Scalar,
    nearest_rank,
    paths_of,
    shared_value,
    validate_groupings,
    validate_limit,
)

# A document's estimated size is its stored JSON plus this, for its id,
# timestamps and version on the wire.
DOCUMENT_OVERHEAD = 64
# PostgreSQL field indexes hold this many characters of a string, datetime or
# bytes value: their B-tree entries stay bounded (``DocumentSQL.index_text``).
INDEX_TEXT_PREFIX = 256
# Next to a range, whose index already narrows the rows, a longer ``in`` goes
# without its GIN candidates on PostgreSQL: each row would be tested against each
# value (12 s for 500 values on 100,000 rows, 1 s without).
HINTED_VALUES = 100
# The groups SQLite joins in one row of an aggregate's answer.
JOINED_ROWS = 2_000


class SortParts(NamedTuple):
    """Portable ORDER BY expressions: type rank, numeric value, text key."""

    rank: str
    numeric: str
    text: str


class DocumentSQL(ABC):
    """Compile SQL using adapter-owned identifiers and bound document values.

    Field literals pass through literal(); operators and directions are
    allowlisted. The B608 annotations below cover that reviewed construction.
    """

    def __init__(self, *, postgres: bool, documents: str, collections: str):
        self.pg = postgres
        self.documents_table = documents
        self.collections_table = collections
        self.p = "%s" if postgres else "?"
        self._parse_spec = lru_cache(maxsize=128)(CollectionSpec.model_validate_json)

    @abstractmethod
    def transaction(self, *, write: bool = False) -> AbstractContextManager[Any]: ...

    def literal(self, value: str) -> str:
        value = value.replace("'", "''")
        if self.pg:
            value = value.replace("%", "%%")
        return "'" + value + "'"

    def field(self, name: str) -> str:
        key = storage_key(name)
        if self.pg:
            return f"(data -> {self.literal(key)})"
        return f"document_field(data, {self.literal(key)})"

    def kind(self, expression: str) -> str:
        return f"jsonb_typeof({expression})" if self.pg else f"json_type({expression})"

    def text(self, expression: str) -> str:
        if self.pg:
            return f"({expression} #>> '{{}}')"
        return f"json_extract({expression}, '$')"

    def child_text(self, expression: str, key: str) -> str:
        if self.pg:
            return f"({expression} ->> {self.literal(key)})"
        return f"json_extract({expression}, {self.literal('$.' + json.dumps(key))})"

    @property
    def id_collation(self) -> str:
        return '"C"' if self.pg else "BINARY"

    def sort_parts(self, field: str) -> SortParts:
        """Portable scalar order; containers tie by type, then document ID."""
        expression = self.field(field)
        kind = self.kind(expression)
        tag = self.child_text(expression, "$t")
        value = self.child_text(expression, "$v")
        numeric_types = "'number'" if self.pg else "'integer','real'"
        bool_types = "'boolean'" if self.pg else "'true','false'"
        string_type = "'string'" if self.pg else "'text'"
        kinds = [
            (f"{kind} IN ({bool_types})", ValueKind.BOOL),
            (f"{kind} IN ({numeric_types})", ValueKind.NUMBER),
            (f"{kind} = {string_type}", ValueKind.STRING),
            (f"{tag} = 'datetime'", ValueKind.DATETIME),
            (f"{tag} = 'bytes'", ValueKind.BYTES),
            (f"{kind} = 'array'", ValueKind.ARRAY),
            (f"{kind} = 'object'", ValueKind.OBJECT),
        ]
        rank = (
            "CASE "
            + " ".join(f"WHEN {condition} THEN {rank}" for condition, rank in kinds)
            + f" ELSE {ValueKind.NULL} END"
        )
        scalar = self.text(expression)
        number = (
            f"CAST({scalar} AS NUMERIC)"
            if self.pg
            else f"document_numeric_text({expression})"
        )
        boolean = (
            f"CASE WHEN {scalar} = 'true' THEN 1 ELSE 0 END" if self.pg else scalar
        )
        numeric = f"CASE WHEN {kind} IN ({numeric_types}) THEN {number} WHEN {kind} IN ({bool_types}) THEN {boolean} ELSE 0 END"
        if not self.pg:
            numeric = f"CAST(({numeric}) AS TEXT) COLLATE document_numeric"
        binary = (
            f"encode(decode({value}, 'base64'), 'hex')"
            if self.pg
            else f"document_bytes_key({value})"
        )
        text = f"(CASE WHEN {kind} = {string_type} THEN {scalar} WHEN {tag} = 'datetime' THEN {value} WHEN {tag} = 'bytes' THEN {binary} ELSE '' END COLLATE {self.id_collation})"
        return SortParts(f"({rank})", f"({numeric})", text)

    @staticmethod
    def index_text(text: str) -> str:
        """The text part of a PostgreSQL field index: its first
        ``INDEX_TEXT_PREFIX`` characters (``index_statements``). A query
        repeats this expression, word for word, for the planner to use the
        index on a range or an order of strings, datetimes or bytes."""
        return f"left({text}, {INDEX_TEXT_PREFIX})"

    def equal(self, expression: str, value: Value, params: list[Any]) -> str:
        # Appends to `params` in the exact left-to-right order its
        # placeholders appear in the returned fragment; callers append their
        # own params in that same relative order around it (see predicates).
        raw = dumps(encode(value))
        if self.pg:
            params.append(raw)
            return f"COALESCE({expression} = CAST({self.p} AS JSONB), FALSE)"
        key = self.equality_key(expression)
        if value is None:
            return f"({key} IS NULL AND {expression} IS NOT NULL)"
        params.append(sqlite_json_key(raw))
        return f"{key} = {self.p}"

    def among(self, expression: str, values: Sequence[Value], params: list[Any]) -> str:
        """``equal`` to one of ``values``, as one list: PostgreSQL hashes it where
        an OR tests each row against each value, and SQLite limits an OR's
        depth. Appends to `params` as ``equal`` does."""
        if self.pg:
            params.append([dumps(encode(value)) for value in values])
            return f"COALESCE({expression} = ANY(CAST({self.p} AS JSONB[])), FALSE)"
        named = [value for value in values if value is not None]
        clauses = []
        if named:
            params.extend(sqlite_json_key(dumps(encode(value))) for value in named)
            marks = ", ".join([self.p] * len(named))
            clauses.append(f"{self.equality_key(expression)} IN ({marks})")
        if len(named) < len(values):
            clauses.append(self.equal(expression, None, params))
        return " OR ".join(clauses) or "FALSE"

    def gin_hint(self, field: str, values: Sequence[Value], params: list[Any]) -> str:
        """Containment candidates for a positive equality match on `field`.

        The caller still runs the exact equality check; this only narrows
        candidates for the planner via the GIN index.
        """
        clauses = []
        for value in values:
            params.append(dumps({storage_key(field): encode(value)}))
            clauses.append(f"data @> CAST({self.p} AS JSONB)")
        return "(" + " OR ".join(clauses) + ")"

    def predicates(
        self,
        where: Sequence[Predicate],
        params: list[Any],
        resumed: OrderBy = None,
    ) -> str:
        """Compile predicates and append their bound values to `params`.

        ``resumed``: the order of a page that starts at a cursor. On SQLite,
        the range's bound on that side is still checked but kept from the
        index (unary ``+``): SQLite uses one bound per side, and it must be
        the cursor's.

        Each clause below must append to `params` in the same left-to-right
        order its own placeholders appear in the SQL it returns, since the
        clauses are later joined in this same iteration order: reordering how
        clause text is concatenated without correspondingly reordering the
        matching append/extend would silently bind values to the wrong
        placeholder.
        """
        clauses = []
        ranged = any(operator in ("lt", "lte", "gt", "gte") for _, operator, _ in where)
        for field, operator, value in where:
            expression = self.field(field)
            if operator == "exists":
                clause = f"{expression} IS {'NOT ' if value else ''}NULL"
            elif operator in ("eq", "ne"):
                clause = self.equal(expression, value, params)
                if operator == "ne":
                    clause = (
                        f"{expression} IS NOT NULL AND NOT COALESCE(({clause}), FALSE)"
                    )
                elif self.pg:
                    # GIN narrows candidates; equality still enforces exact objects/arrays.
                    clause += f" AND {self.gin_hint(field, [value], params)}"
            elif operator in ("in", "nin"):
                assert isinstance(value, list)
                clause = f"({self.among(expression, value, params)})"
                if operator == "nin":
                    clause = (
                        f"{expression} IS NOT NULL AND NOT COALESCE({clause}, FALSE)"
                    )
                elif self.pg and value and not (ranged and len(value) > HINTED_VALUES):
                    clause += f" AND {self.gin_hint(field, value, params)}"
            elif operator == "contains":
                if self.pg:
                    item = "member.value"
                    source = f"jsonb_array_elements(CASE WHEN {self.kind(expression)} = 'array' THEN {expression} ELSE '[]'::jsonb END) AS member(value)"
                else:
                    item = f"({expression} -> ('$[' || member.key || ']'))"
                    source = f"json_each(CASE WHEN {self.kind(expression)} = 'array' THEN {expression} ELSE '[]' END) AS member"
                clause = f"EXISTS (SELECT 1 FROM {source} WHERE {self.equal(item, value, params)})"
            else:
                rank, numeric, text = self.sort_parts(field)
                value_rank, value_numeric, value_text = value_sort_parts(value)
                compare = {"lt": "<", "lte": "<=", "gt": ">", "gte": ">="}[operator]
                is_numeric = value_rank in (ValueKind.BOOL, ValueKind.NUMBER)
                target = value_numeric if is_numeric else value_text
                numeric_comparison = self.pg and is_numeric
                params.extend([value_rank, str(target) if is_numeric else target])
                placeholder = (
                    f"CAST({self.p} AS NUMERIC)" if numeric_comparison else self.p
                )
                hidden = (
                    not self.pg
                    and not is_numeric
                    and resumed is not None
                    and resumed[0] == field
                    and (resumed[1] == "asc") == operator.startswith("gt")
                )
                clause = f"{rank} = {self.p} AND {'+' if hidden else ''}{numeric if is_numeric else text} {compare} {placeholder}"
                if not self.pg and not is_numeric:
                    # Every column of the index before the text is then fixed
                    # (``numeric`` is 0 for a non-numeric rank): SQLite scans
                    # the range, not the collection.
                    clause += f" AND {numeric} = '0'"
                if self.pg and not is_numeric:
                    # The index holds the text's prefix (``index_text``), not
                    # the text: bound the prefix too, so that the index scans
                    # the range instead of every entry of the field. Implied
                    # by the comparison above (a prefix is monotonic), and
                    # ``numeric`` is 0 for every non-numeric rank.
                    bound = {"lt": "<=", "lte": "<=", "gt": ">=", "gte": ">="}[operator]
                    params.append(target)
                    clause += f" AND {numeric} = 0 AND {self.index_text(text)} {bound} {self.index_text(self.p)}"
            clauses.append(f"({clause})")
        return " AND ".join(clauses) or "TRUE"

    def require_collection(
        self,
        connection: Any,
        namespace: str,
        collection: str,
        *,
        exclusive: bool = False,
    ) -> CollectionSpec:
        validate_name(namespace)
        validate_name(collection)
        lock = (" FOR UPDATE" if exclusive else " FOR SHARE") if self.pg else ""
        row = connection.execute(
            f"SELECT spec FROM {self.collections_table} WHERE namespace = {self.p} AND name = {self.p}{lock}",  # nosec B608
            (namespace, collection),
        ).fetchone()
        if row is None:
            raise CollectionNotFound(
                f"Collection {namespace}.{collection} does not exist"
            )
        return self._parse_spec(row[0])

    @staticmethod
    def merge_spec(old: CollectionSpec, new: CollectionSpec) -> CollectionSpec:
        fields = {field.name: field for field in old.fields}
        for field in new.fields:
            previous = fields.get(field.name)
            if previous is not None:
                if previous.type != field.type:
                    raise ValueError(
                        f"Cannot change declared type of {field.name!r}; migrate the data explicitly"
                    )
                field = FieldSpec(
                    name=field.name,
                    type=field.type,
                    indexed=field.indexed or previous.indexed,
                    unique=field.unique or previous.unique,
                )
            fields[field.name] = field
        groups: dict[frozenset[str], tuple[str, ...]] = {}
        for group in old.unique_together + new.unique_together:
            groups.setdefault(frozenset(group), group)
        return CollectionSpec(
            name=new.name,
            fields=tuple(fields.values()),
            unique_together=tuple(groups.values()),
        )

    def owned(self, namespace: str, collection: str) -> str:
        """The condition of a collection's partial indexes, in literals: SQLite
        only takes one by name when the statement repeats it."""
        return f"namespace = {self.literal(namespace)} AND collection = {self.literal(collection)}"

    @staticmethod
    def equality_key(expression: str) -> str:
        """SQLite's exact-equality text of a field, as its index holds it."""
        return f"document_json_key_v2({expression})"

    def equality_index(
        self, namespace: str, collection: str, fields: tuple[str, ...]
    ) -> str:
        """The SQLite index of the fields' ``equality_key``."""
        return self.index_name(namespace, collection, fields, False) + "_eq"

    def index_name(
        self, namespace: str, collection: str, fields: tuple[str, ...], unique: bool
    ) -> str:
        digest = hashlib.sha256(
            dumps([namespace, collection, fields, unique]).encode()
        ).hexdigest()[:40]
        return "abi_doc_" + digest

    def indexes(self, spec: CollectionSpec) -> list[tuple[tuple[str, ...], bool]]:
        result: list[tuple[tuple[str, ...], bool]] = [
            ((field.name,), False) for field in spec.fields if field.indexed
        ]
        result.extend(((field.name,), True) for field in spec.fields if field.unique)
        result.extend((group, True) for group in spec.unique_together)
        return list(dict.fromkeys(result))

    def index_statements(
        self, namespace: str, spec: CollectionSpec
    ) -> list[tuple[str, str]]:
        statements = []
        condition = self.owned(namespace, spec.name)
        for fields, unique in self.indexes(spec):
            name = self.index_name(namespace, spec.name, fields, unique)
            expressions = []
            for field in fields:
                raw = self.field(field)
                if unique:
                    if self.pg:
                        # A fixed-width hash keeps unique B-tree entries bounded
                        # even for arbitrarily long values; NULLIF still exempts
                        # missing/null fields from the constraint. SHA-256 (not
                        # MD5) avoids false UniqueViolations from a crafted hash
                        # collision between two distinct values.
                        sparse = f"NULLIF({raw}, 'null'::jsonb)"
                        expressions.append(
                            f"(encode(sha256(({sparse})::text::bytea), 'hex'))"
                        )
                    else:
                        expressions.append(self.equality_key(raw))
                else:
                    parts = self.sort_parts(field)
                    if self.pg:
                        # B-tree entries are bounded even for arbitrarily long
                        # strings/bytes. Queries still compare the full value.
                        parts = parts._replace(text=self.index_text(parts.text))
                    expressions.extend(parts)
            statements.append(
                (
                    name,
                    f"CREATE {'UNIQUE ' if unique else ''}INDEX IF NOT EXISTS {name} ON {self.documents_table} ({', '.join(expressions)}) WHERE {condition}",
                )
            )
            if not self.pg and not unique:
                equality = ", ".join(
                    self.equality_key(self.field(field)) for field in fields
                )
                equality_name = self.equality_index(namespace, spec.name, fields)
                statements.append(
                    (
                        equality_name,
                        f"CREATE INDEX IF NOT EXISTS {equality_name} ON {self.documents_table} ({equality}) WHERE {condition}",
                    )
                )
        return statements

    def ensure_index(self, connection: Any, name: str, statement: str) -> None:
        connection.execute(statement, ())

    def qualified_index_name(self, name: str) -> str:
        """PostgreSQL index names live in the table's schema; SQLite's do not."""
        return self.documents_table.rsplit(".", 1)[0] + "." + name if self.pg else name

    def ensure_collection(self, namespace: str, spec: CollectionSpec) -> None:
        validate_name(namespace)
        with self.transaction(write=True) as connection:
            connection.execute(
                f"INSERT INTO {self.collections_table} (namespace, name, spec) VALUES ({self.p}, {self.p}, {self.p}) ON CONFLICT (namespace, name) DO NOTHING",  # nosec B608
                (
                    namespace,
                    spec.name,
                    CollectionSpec(name=spec.name).model_dump_json(),
                ),
            )
            old = self.require_collection(
                connection, namespace, spec.name, exclusive=True
            )
            merged = self.merge_spec(old, spec)
            # Type declarations also apply to existing records. Stream validation
            # before DDL so incompatible declarations never partly take effect.
            # Only declared types constrain existing data; an indexed/unique
            # flag change never does, so compare types alone to skip the scan
            # for pure index additions.
            old_types = {field.name: field.type for field in old.fields}
            merged_types = {field.name: field.type for field in merged.fields}
            if merged_types != old_types:
                rows = connection.execute(
                    f"SELECT id, data FROM {self.documents_table} WHERE namespace = {self.p} AND collection = {self.p}",  # nosec B608
                    (namespace, spec.name),
                )
                while batch := rows.fetchmany(500):
                    for row in batch:
                        try:
                            validate_data(self.read_data(row[1]), merged)
                        except ValueError as exc:
                            raise ValueError(
                                f"Cannot declare {namespace}.{spec.name}: document {row[0]!r}: {exc}. Migrate existing data before adding this declaration."
                            ) from exc
            for name, statement in self.index_statements(namespace, merged):
                self.ensure_index(connection, name, statement)
            if merged != old:
                connection.execute(
                    f"UPDATE {self.collections_table} SET spec = {self.p} WHERE namespace = {self.p} AND name = {self.p}",  # nosec B608
                    (merged.model_dump_json(), namespace, spec.name),
                )

    def drop_collection(self, namespace: str, collection: str) -> None:
        with self.transaction(write=True) as connection:
            spec = self.require_collection(
                connection, namespace, collection, exclusive=True
            )
            connection.execute(
                f"DELETE FROM {self.documents_table} WHERE namespace = {self.p} AND collection = {self.p}",  # nosec B608
                (namespace, collection),
            )
            for name, _ in self.index_statements(namespace, spec):
                connection.execute(
                    f"DROP INDEX IF EXISTS {self.qualified_index_name(name)}", ()
                )
            connection.execute(
                f"DELETE FROM {self.collections_table} WHERE namespace = {self.p} AND name = {self.p}",  # nosec B608
                (namespace, collection),
            )

    def collections(self, namespace: str) -> list[str]:
        validate_name(namespace)
        with self.transaction() as connection:
            return sorted(
                row[0]
                for row in connection.execute(
                    f"SELECT name FROM {self.collections_table} WHERE namespace = {self.p}",  # nosec B608
                    (namespace,),
                ).fetchall()
            )

    def collection_spec(self, namespace: str, collection: str) -> CollectionSpec:
        with self.transaction() as connection:
            return self.require_collection(connection, namespace, collection)

    def namespaces(self) -> list[str]:
        with self.transaction() as connection:
            return sorted(
                row[0]
                for row in connection.execute(
                    f"SELECT DISTINCT namespace FROM {self.collections_table}",  # nosec B608
                    (),
                ).fetchall()
            )

    @staticmethod
    def read_data(raw: Any) -> dict[str, Value]:
        return cast(
            dict[str, Value], decode(json.loads(raw) if isinstance(raw, str) else raw)
        )

    @staticmethod
    def read_datetime(value: Any) -> datetime:
        return datetime.fromisoformat(value) if isinstance(value, str) else value

    def document(self, row: Any) -> Document:
        return Document(
            id=row[0],
            data=self.read_data(row[1]),
            created_at=self.read_datetime(row[2]),
            updated_at=self.read_datetime(row[3]),
            version=row[4],
        )

    def put(
        self,
        namespace: str,
        collection: str,
        id: str,
        data: dict[str, Value],
        if_version: int | None,
    ) -> Document:
        validate_name(id)
        validate_version(if_version)
        with self.transaction(write=True) as connection:
            spec = self.require_collection(connection, namespace, collection)
            # validate_data(data, spec) also performs the spec-independent
            # shape check, so a separate spec-less pass here would just
            # repeat that walk of the same document.
            validate_data(data, spec)
            query, params = self.put_statement(
                namespace, collection, id, data, if_version
            )
            row = connection.execute(
                query + " RETURNING id, data, created_at, updated_at, version", params
            ).fetchone()
            if row is None:
                raise VersionConflict(
                    f"Document {collection}/{id} does not have version {if_version}"
                )
            return self.document(row)

    def put_statement(
        self,
        namespace: str,
        collection: str,
        id: str,
        data: dict[str, Value],
        if_version: int | None,
    ) -> tuple[str, tuple[Any, ...]]:
        """The statement of one ``put``, without its RETURNING clause; it
        changes no row when ``if_version`` does not hold."""
        raw = dumps(encode(data))
        now = datetime.now(UTC).isoformat(timespec="microseconds")
        json_param = f"CAST({self.p} AS JSONB)" if self.pg else self.p
        if if_version is not None and if_version > 0:
            query = f"UPDATE {self.documents_table} SET data = {json_param}, updated_at = {self.p}, version = version + 1 WHERE namespace = {self.p} AND collection = {self.p} AND id = {self.p} AND version = {self.p}"  # nosec B608
            return query, (raw, now, namespace, collection, id, if_version)
        query = f"INSERT INTO {self.documents_table} AS current (namespace, collection, id, data, created_at, updated_at, version) VALUES ({self.p}, {self.p}, {self.p}, {json_param}, {self.p}, {self.p}, 1) ON CONFLICT (namespace, collection, id) "  # nosec B608
        query += (
            "DO NOTHING"
            if if_version == 0
            else "DO UPDATE SET data = excluded.data, updated_at = excluded.updated_at, version = current.version + 1"
        )
        return query, (namespace, collection, id, raw, now, now)

    def put_batch(self, namespace: str, writes: Sequence[DocumentWrite]) -> list[int]:
        """Every write in one write transaction, in order; the first write
        whose ``if_version`` does not hold rolls them all back."""
        validate_name(namespace)
        # Values are checked below, against each collection's declarations.
        writes = validate_writes(writes, data=False)
        if not writes:
            return []
        with self.transaction(write=True) as connection:
            specs: dict[str, CollectionSpec] = {}
            for write in writes:
                spec = specs.get(write.collection)
                if spec is None:
                    spec = specs[write.collection] = self.require_collection(
                        connection, namespace, write.collection
                    )
                validate_data(write.data, spec)
            # Consecutive create-only writes in one collection: one INSERT.
            runs: list[list[DocumentWrite]] = []
            for write in writes:
                previous = runs[-1][-1] if runs else None
                if (
                    write.if_version == 0
                    and previous is not None
                    and previous.if_version == 0
                    and previous.collection == write.collection
                ):
                    runs[-1].append(write)
                else:
                    runs.append([write])
            statements = [self.batch_statement(namespace, run) for run in runs]
            versions: list[int] = []
            for run, rows in zip(
                runs, self.execute_all(connection, statements), strict=True
            ):
                if len(rows) < len(run):
                    # The first write without its row: taken before, or
                    # earlier in the run (one id created twice).
                    created = {row[0] for row in rows}
                    write = run[-1]
                    for candidate in run:
                        if candidate.id not in created:
                            write = candidate
                            break
                        created.discard(candidate.id)
                    raise VersionConflict(
                        f"Document {write.collection}/{write.id} does not have "
                        f"version {write.if_version}"
                    )
                versions.extend(int(row[1]) for row in rows)
            return versions

    def batch_statement(
        self, namespace: str, run: list[DocumentWrite]
    ) -> tuple[str, tuple[Any, ...]]:
        """One write, or a run of create-only writes in one collection as one
        multi-row INSERT; it returns ``(id, version)`` per row written."""
        returning = " RETURNING id, version"
        first = run[0]
        if len(run) == 1:
            single, single_params = self.put_statement(
                namespace, first.collection, first.id, first.data, first.if_version
            )
            return single + returning, single_params
        now = datetime.now(UTC).isoformat(timespec="microseconds")
        json_param = f"CAST({self.p} AS JSONB)" if self.pg else self.p
        row = f"({self.p}, {self.p}, {self.p}, {json_param}, {self.p}, {self.p}, 1)"
        params: list[Any] = []
        for write in run:
            params.extend(
                (
                    namespace,
                    write.collection,
                    write.id,
                    dumps(encode(write.data)),
                    now,
                    now,
                )
            )
        query = f"INSERT INTO {self.documents_table} (namespace, collection, id, data, created_at, updated_at, version) VALUES {', '.join([row] * len(run))} ON CONFLICT (namespace, collection, id) DO NOTHING"  # nosec B608
        return query + returning, tuple(params)

    def execute_all(
        self, connection: Any, statements: list[tuple[str, tuple[Any, ...]]]
    ) -> list[list[Any]]:
        """Each statement's rows, in order, in the connection's transaction.
        PostgreSQL sends them in one pipeline."""
        return [
            connection.execute(query, params).fetchall() for query, params in statements
        ]

    def get(self, namespace: str, collection: str, id: str) -> Document:
        validate_name(id)
        with self.transaction() as connection:
            self.require_collection(connection, namespace, collection)
            row = connection.execute(
                f"SELECT id, data, created_at, updated_at, version FROM {self.documents_table} WHERE namespace = {self.p} AND collection = {self.p} AND id = {self.p}",  # nosec B608
                (namespace, collection, id),
            ).fetchone()
            if row is None:
                raise DocumentNotFound(f"Document {collection}/{id} does not exist")
            return self.document(row)

    def delete(
        self, namespace: str, collection: str, id: str, if_version: int | None
    ) -> None:
        validate_name(id)
        validate_version(if_version)
        with self.transaction(write=True) as connection:
            self.require_collection(connection, namespace, collection)
            params: list[Any] = [namespace, collection, id]
            condition = ""
            if if_version is not None:
                condition = f" AND version = {self.p}"
                params.append(if_version)
            result = connection.execute(
                f"DELETE FROM {self.documents_table} WHERE namespace = {self.p} AND collection = {self.p} AND id = {self.p}{condition}",  # nosec B608
                params,
            )
            if if_version is not None and result.rowcount == 0:
                raise VersionConflict(
                    f"Document {collection}/{id} does not have version {if_version}"
                )

    def text_range(self, where: Sequence[Predicate], order_by: OrderBy) -> bool:
        """A text range on the ordered field fixes the first two parts: only
        the text and the id order the rows. SQLite reads that order from its
        index only when the fixed parts are left out of the ORDER BY."""
        return (
            not self.pg
            and order_by is not None
            and any(
                field == order_by[0]
                and operator in ("lt", "lte", "gt", "gte")
                and not isinstance(value, (bool, int, float))
                for field, operator, value in where
            )
        )

    def order_parts(self, order_by: OrderBy) -> list[str]:
        return ([] if order_by is None else list(self.sort_parts(order_by[0]))) + [
            f"id COLLATE {self.id_collation}"
        ]

    def ordering(self, where: Sequence[Predicate], order_by: OrderBy) -> str:
        """The ORDER BY of the documents matching ``where``."""
        parts = self.order_parts(order_by)
        # PostgreSQL orders by the field index's columns first, the text's
        # prefix then the text: the same order, read from the index.
        sort_keys = (
            [parts[0], parts[1], self.index_text(parts[2]), *parts[2:]]
            if order_by is not None and self.pg
            else parts[2:]
            if self.text_range(where, order_by)
            else parts
        )
        return self.directed(sort_keys, order_by)

    @staticmethod
    def directed(parts: Sequence[str], order_by: OrderBy) -> str:
        direction = (
            " DESC" if order_by is not None and order_by[1] == "desc" else " ASC"
        )
        return ", ".join(part + direction for part in parts)

    def find(
        self,
        namespace: str,
        collection: str,
        where: Sequence[Predicate],
        order_by: OrderBy,
        limit: int,
        cursor: str | None,
        *,
        max_bytes: int | None = None,
    ) -> Page:
        where = validate_query(where, order_by, limit)
        validate_max_bytes(max_bytes)
        params: list[Any] = [namespace, collection]
        condition = self.predicates(
            where, params, resumed=order_by if cursor is not None else None
        )
        text_range = self.text_range(where, order_by)
        parts = self.order_parts(order_by)
        descending = order_by is not None and order_by[1] == "desc"

        def query_fingerprint() -> str:
            return hashlib.sha256(
                dumps(
                    encode(
                        [
                            namespace,
                            collection,
                            sorted(
                                [list(p) for p in where], key=lambda p: dumps(encode(p))
                            ),
                            list(order_by) if order_by else None,
                        ]
                    )
                ).encode()
            ).hexdigest()

        # Only computed when actually needed: validating an incoming cursor,
        # or stamping a next_cursor when there is a following page.
        fingerprint = query_fingerprint() if cursor is not None else None
        if cursor is not None:
            try:
                token = json.loads(
                    base64.b64decode(cursor, altchars=b"-_", validate=True)
                )
                if (
                    token["v"] != 1
                    or token["q"] != fingerprint
                    or len(token["key"]) != len(parts)
                ):
                    raise ValueError
                key = token["key"]
                if not isinstance(key, list) or not isinstance(key[-1], str):
                    raise TypeError
                validate_name(key[-1])
                validate_value(key)
                if order_by is not None and (
                    type(key[0]) is not int
                    or key[0] not in set(ValueKind)
                    or type(key[1]) not in (int, float)
                    or not isinstance(key[2], str)
                ):
                    raise ValueError
            except (ValueError, TypeError, KeyError, IndexError) as exc:
                raise ValueError("Invalid cursor for this query") from exc
            placeholders = [self.p] * len(parts)
            if order_by is not None:
                if self.pg:
                    placeholders[1] = f"CAST({self.p} AS NUMERIC)"
                key[1] = str(key[1])
            condition += f" AND ({', '.join(parts)}) {'<' if descending else '>'} ({', '.join(placeholders)})"
            params.extend(key)
            if order_by is not None and self.pg:
                # The same bound on the field index's own columns (implied:
                # the text's prefix is monotonic), so that a page starts its
                # index scan at the cursor instead of the first entry.
                indexed = f"{parts[0]}, {parts[1]}, {self.index_text(parts[2])}"
                bound = (
                    f"{self.p}, CAST({self.p} AS NUMERIC), {self.index_text(self.p)}"
                )
                condition += (
                    f" AND ({indexed}) {'<=' if descending else '>='} ({bound})"
                )
                params.extend(key[:3])
            elif text_range:
                # SQLite bounds no index with a row value on expressions: the
                # same bound on the text alone starts the page at its cursor.
                condition += f" AND {parts[2]} {'<=' if descending else '>='} {self.p}"
                params.append(key[2])
        params.append(limit + 1)
        ordering = self.ordering(where, order_by)
        items: list[Document] = []
        more = False
        with self.transaction() as connection:
            self.require_collection(connection, namespace, collection)
            if max_bytes is None:
                rows = connection.execute(
                    f"SELECT id, data, created_at, updated_at, version FROM {self.documents_table} WHERE namespace = {self.p} AND collection = {self.p} AND ({condition}) ORDER BY {ordering} LIMIT {self.p}",  # nosec B608
                    params,
                ).fetchall()
                items = [self.document(row) for row in rows[:limit]]
                more = len(rows) > limit
            else:
                # Sizes first, documents for the kept ids only: memory follows
                # the byte budget, not limit (a driver buffers whole results).
                # Stored JSON is ASCII (dumps escapes the rest): its length is
                # its size.
                size = "octet_length(data::text)" if self.pg else "length(data)"
                sized = connection.execute(
                    f"SELECT id, {size} FROM {self.documents_table} WHERE namespace = {self.p} AND collection = {self.p} AND ({condition}) ORDER BY {ordering} LIMIT {self.p}",  # nosec B608
                    params,
                ).fetchall()
                kept: list[str] = []
                used = 0
                for id_, length in sized:
                    weight = length + len(id_) + DOCUMENT_OVERHEAD
                    if len(kept) == limit or (kept and used + weight > max_bytes):
                        more = True
                        break
                    kept.append(id_)
                    used += weight
                if kept:
                    found = {
                        row[0]: self.document(row)
                        for row in connection.execute(
                            f"SELECT id, data, created_at, updated_at, version FROM {self.documents_table} WHERE namespace = {self.p} AND collection = {self.p} AND id IN ({', '.join([self.p] * len(kept))})",  # nosec B608
                            [namespace, collection, *kept],
                        ).fetchall()
                    }
                    # A document deleted between the two reads is left out.
                    items = [found[id_] for id_ in kept if id_ in found]
        if more and not items:
            # Every kept document was deleted between the two reads: read again
            # rather than end the iteration early (no cursor means the end).
            return self.find(
                namespace,
                collection,
                where,
                order_by,
                limit,
                cursor,
                max_bytes=max_bytes,
            )
        if not more:
            return Page(items, None)
        if fingerprint is None:
            fingerprint = query_fingerprint()
        return Page(items, self.next_cursor(fingerprint, order_by, items[-1]))

    @staticmethod
    def next_cursor(fingerprint: str, order_by: OrderBy, last: Document) -> str:
        """The opaque cursor resuming a query right after ``last``."""
        key = (
            []
            if order_by is None
            else list(value_sort_parts(last.data.get(order_by[0])))
        ) + [last.id]
        return base64.urlsafe_b64encode(
            dumps({"v": 1, "q": fingerprint, "key": key}).encode()
        ).decode()

    def count(self, namespace: str, collection: str, where: Sequence[Predicate]) -> int:
        where = validate_query(where)
        params: list[Any] = [namespace, collection]
        condition = self.predicates(where, params)
        with self.transaction() as connection:
            self.require_collection(connection, namespace, collection)
            return connection.execute(
                f"SELECT COUNT(*) FROM {self.documents_table} WHERE namespace = {self.p} AND collection = {self.p} AND ({condition})",  # nosec B608
                params,
            ).fetchone()[0]

    def aggregate(
        self,
        namespace: str,
        collection: str,
        where: Sequence[Predicate],
        groupings: Sequence[Grouping],
        order_by: OrderBy,
        limit: int | None,
    ) -> Aggregation:
        """One statement: the fields the figures need are read once, given SQL
        types (``figures``), then grouped for each grouping. Only the groups leave
        the database: those ``aggregation.fold`` answers, whatever the backend."""
        where = validate_query(where, order_by, max_in_values=MAX_AGGREGATE_IN_VALUES)
        groupings = validate_groupings(groupings)
        validate_limit(limit)
        params: list[Any] = []
        paths = {path: f"p{i}" for i, path in enumerate(paths_of(groupings))}
        keys = {key: "" for grouping in groupings for key in grouping.by}
        keys = {key: f"k{i}" for i, key in enumerate(keys)}
        with self.transaction() as connection:
            spec = self.require_collection(connection, namespace, collection)
            matched = self.matched(
                spec, namespace, where, order_by, limit, paths, params
            )
            typed = self.typed_columns(groupings, paths, keys)
            kept, parts = "figures", []
            if limit is not None:
                typed.append("place")
                kept = f"figures WHERE place <= {limit}"
                more = self.json_array(["-1", "NULL", "count(*)", "NULL", "NULL"])
                parts = [f"SELECT {more} AS fields FROM figures WHERE place > {limit}"]  # nosec B608
            parts += [
                self.grouped(i, grouping, paths, keys, kept, params)
                for i, grouping in enumerate(groupings)
            ]
            statement = f"WITH figures AS MATERIALIZED (SELECT {', '.join(typed) or '1'} FROM ({matched}) AS matched) {' UNION ALL '.join(parts)}"  # nosec B608
            rows = self.json_rows(connection, statement, params)
        groups: list[list[Group]] = [[] for _ in groupings]
        truncated = False
        for i, cells, count, latest, ranked in rows:
            if i < 0:
                truncated = count > 0
            elif count:  # SQL answers one row for no document at all
                by = zip(groupings[i].by, cells, strict=True)
                if isinstance(ranked, list):
                    numbers = cast("list[int | float]", [decode(n) for n in ranked])
                    ranked = nearest_rank(numbers, groupings[i].quantile)
                groups[i].append(
                    Group(
                        tuple(
                            cast(Scalar, shared_value(key, decode(cell)))
                            for key, cell in by
                        ),
                        count,
                        None if latest is None else datetime.fromisoformat(latest),
                        cast("int | float | None", decode(ranked)),
                    )
                )
        return Aggregation(tuple(map(tuple, groups)), truncated)

    def matched(
        self,
        spec: CollectionSpec,
        namespace: str,
        where: Sequence[Predicate],
        order_by: OrderBy,
        limit: int | None,
        paths: Mapping[Path, str],
        params: list[Any],
    ) -> str:
        """The matching documents' values at ``paths``; with ``limit``, of the
        first ones and one more, each with its ``place`` in the order."""
        table = self.documents_table
        dated = self.date_range(spec, where, order_by)
        if dated is None:
            condition = self.predicates(where, params)
            ordering = self.ordering(where, order_by)
        else:
            condition = self.native_predicates(where, dated, params)
            parts = self.order_parts(order_by)
            if order_by is not None:
                parts = [self.equality_key(self.field(dated)), parts[-1]]
            ordering = self.directed(parts, order_by)
            # SQLite would rather scan the whole collection by its key.
            table += (
                f" INDEXED BY {self.equality_index(namespace, spec.name, (dated,))}"
            )
        fields = [f"{self.value_at(path)} AS {name}" for path, name in paths.items()]
        end = ""
        if limit is not None:
            fields.append(f"row_number() OVER (ORDER BY {ordering}) AS place")
            end = f" ORDER BY {ordering} LIMIT {self.p}"
            params.append(limit + 1)
        return f"SELECT {', '.join(fields) or '1'} FROM {table} WHERE {self.owned(namespace, spec.name)} AND ({condition}){end}"  # nosec B608

    def typed_columns(
        self,
        groupings: Sequence[Grouping],
        paths: Mapping[Path, str],
        keys: Mapping[Key, str],
    ) -> list[str]:
        """What the groupings read of the values at ``paths``: the cell of each
        key (NULL when the value is not one), dates as text, numbers."""
        dates = dict.fromkeys(paths[g.latest] for g in groupings if g.latest)
        numbers = dict.fromkeys(
            paths[g.quantile_of] for g in groupings if g.quantile_of
        )
        return [
            *paths.values(),
            *(f"{self.date_text(name)} AS {name}_date" for name in dates),
            *(f"{self.ranked_number(name)} AS {name}_number" for name in numbers),
            *(
                f"{self.cell(paths[key.path]) if key.since is None else self.step(paths[key.path], key)} AS {name}"
                for key, name in keys.items()
            ),
        ]

    def grouped(
        self,
        index: int,
        grouping: Grouping,
        paths: Mapping[Path, str],
        keys: Mapping[Key, str],
        kept: str,
        params: list[Any],
    ) -> str:
        """The groups of one grouping, a JSON row each: the grouping's index,
        the keys, the count, the newest date and what gives the quantile."""
        by = [keys[key] for key in grouping.by]
        shown = [
            # A number as its document writes it, not as SQLite reads it.
            f"json(CASE WHEN {keys[key]} IS NOT NULL THEN {paths[key.path]} END)"
            if key.since is None and not self.pg
            else keys[key]
            for key in grouping.by
        ]
        latest = ranked = "NULL"
        if grouping.latest is not None:
            latest = f"max({paths[grouping.latest]}_date COLLATE {self.id_collation})"
        if grouping.quantile_of is not None:
            number = f"{paths[grouping.quantile_of]}_number"
            if self.pg:
                ranked = f"percentile_disc({self.p}) WITHIN GROUP (ORDER BY {number})"
                params.append(float(grouping.quantile))
            else:
                # SQLite has no percentile everywhere, and ranks in a window
                # slower than Python (``nearest_rank``) does the group's numbers.
                ranked = (
                    f"json('[' || coalesce(group_concat({number}, ','), '') || ']')"
                )
        fields = self.json_array(
            [str(index), self.json_array(shown), "count(*)", latest, ranked]
        )
        end = f" GROUP BY {', '.join(by)}" if by else ""
        return f"SELECT {fields} AS fields FROM {kept}{end}"  # nosec B608

    def json_array(self, values: Sequence[str]) -> str:
        name = "jsonb_build_array" if self.pg else "json_array"
        return f"{name}({', '.join(values)})"

    def date_text(self, value: str) -> str:
        """A date's stored text, which orders as the date does, or NULL."""
        if self.pg:
            return f"CASE WHEN {self.child_text(value, '$t')} = 'datetime' THEN {self.child_text(value, '$v')} END"
        # Every date starts the same way, then has one width: no JSON to parse.
        start = len(DATE_KEY) + 1
        return f"CASE WHEN substr({value}, 1, {len(DATE_KEY)}) = {self.literal(DATE_KEY)} THEN substr({value}, {start}, 32) END"

    def ranked_number(self, value: str) -> str:
        """A number for a quantile, or NULL: as its document writes it on SQLite."""
        kind = self.kind(value)
        if self.pg:
            return f"CASE WHEN {kind} = 'number' THEN CAST({value} AS NUMERIC) END"
        return f"CASE WHEN {kind} IN ('integer', 'real') THEN {value} END"

    def sqlite_number(self, value: str) -> str:
        """A number SQLite groups by, or NULL: 1 and 1.0 are the same one."""
        kind = self.kind(value)
        # A float past 2**53 stands for the integer its decimals write (``decode``),
        # not for the one SQLite reads.
        real = f"CAST({value} AS REAL)"
        exact = f"CAST({self.equality_key(value)} AS INTEGER)"
        return f"CASE {kind} WHEN 'integer' THEN CAST({value} AS INTEGER) WHEN 'real' THEN CASE WHEN abs({real}) >= {2**53} AND abs({real}) < {2**63}.0 THEN {exact} ELSE {real} END END"

    def cell(self, value: str) -> str:
        """What the documents of one group share: a scalar, or NULL. A boolean
        stays apart from the number it equals in SQLite."""
        kind, date = self.kind(value), f"{self.date_text(value)} IS NOT NULL"
        if self.pg:
            return f"CASE WHEN {kind} IN ('string', 'number', 'boolean') OR {date} THEN {value} END"
        return f"CASE WHEN {kind} IN ('text', 'true', 'false') OR {date} THEN {value} ELSE {self.sqlite_number(value)} END"

    def step(self, value: str, key: Key) -> str:
        """The number of the step a date falls in, counted from ``key.since``, or
        NULL. Integers only, in microseconds."""
        assert key.since is not None and key.step_seconds is not None
        date = self.date_text(value)
        instant = (
            f"CAST(extract(epoch FROM CAST({date} AS TIMESTAMPTZ)) * 1000000 AS BIGINT)"
            if self.pg
            else f"(unixepoch(substr({date}, 1, 19)) * 1000000 + CAST(substr({date}, 21, 6) AS INTEGER))"
        )
        # Every step past _ALL_TIME holds the same dates.
        size = min(key.step_seconds * 10**6, _ALL_TIME)
        # SQL divides towards zero: counted from a step before every date.
        before = _ALL_TIME // size + 1
        since = (key.since - _EPOCH) // timedelta(microseconds=1)
        return f"(({instant} + {before * size - since}) / {size} - {before})"

    def json_rows(
        self, connection: Any, statement: str, params: Sequence[Any]
    ) -> list[Any]:
        """The one JSON column of ``statement``. SQLite hands the interpreter
        over at each row it returns, and waits for it back (#2312): it joins
        ``JOINED_ROWS`` of them itself, and returns that many times fewer."""
        if self.pg:
            return [row for (row,) in connection.execute(statement, params)]
        joined = f"SELECT '[' || group_concat(fields, ',') || ']' FROM (SELECT fields, (row_number() OVER () - 1) / {JOINED_ROWS} AS part FROM ({statement})) GROUP BY part"  # nosec B608
        return [
            row
            for (rows,) in connection.execute(joined, params)
            for row in json.loads(rows)
        ]

    def date_range(
        self, spec: CollectionSpec, where: Sequence[Predicate], order_by: OrderBy
    ) -> str | None:
        """On SQLite, the indexed field whose range of dates leads the read,
        the ordered one when there is an order."""
        if self.pg:
            return None
        indexed = {field.name for field in spec.fields if field.indexed}
        for field, operator, value in where:
            if (
                field in indexed
                and operator in ("lt", "lte", "gt", "gte")
                and isinstance(value, datetime)
                and (order_by is None or order_by[0] == field)
            ):
                return field
        return None

    def native_predicates(
        self, where: Sequence[Predicate], dated: str, params: list[Any]
    ) -> str:
        """``predicates`` for a range of dates on ``dated``, compared by SQLite
        itself.

        ``predicates`` calls Python at each row, if only to compare the
        numbers of the field's sort index, and each call waits for the
        interpreter: next to one busy thread, a read of 1 s took over a minute
        (#2312). A date's equality key orders as the date does (one prefix,
        then UTC at a fixed width), and its index holds plain text."""
        key = self.equality_key(self.field(dated))
        clauses: list[str] = []
        others: list[Predicate] = []
        sides: set[str] = set()
        for field, operator, value in where:
            compare = {"lt": "<", "lte": "<=", "gt": ">", "gte": ">="}.get(operator)
            values = value if operator == "in" else [value]
            if field == dated and compare and isinstance(value, datetime):
                sides.add(compare[0])
                clauses.append(f"{key} {compare} {self.p}")
                params.append(sqlite_json_key(dumps(encode(value))))
            elif (
                operator in ("eq", "in")
                and isinstance(values, list)
                and values
                and all(isinstance(item, str) for item in values)
                and _PLAIN_KEY.fullmatch(field)
            ):
                name = self.json_path((field,))
                marks = ", ".join([self.p] * len(values))
                clauses.append(
                    f"json_type(data, {name}) = 'text' AND json_extract(data, {name}) IN ({marks})"
                )
                params.extend(values)
            else:
                others.append((field, operator, value))
        # An open side ends where the dates do.
        for compare, end in ((">", ""), ("<", "~")):
            if compare not in sides:
                clauses.append(f"{key} {compare} {self.p}")
                params.append(DATE_KEY + end)
        clauses.append(self.predicates(others, params))
        return " AND ".join(clauses)

    def json_path(self, path: Path) -> str:
        """SQLite's JSON path to a field whose keys are ``_PLAIN_KEY``."""
        return self.literal("$" + "".join(f'."{storage_key(key)}"' for key in path))

    def value_at(self, path: Path) -> str:
        """The JSON value at ``path``, NULL when absent."""
        if self.pg:
            return " -> ".join(["data", *(self.literal(storage_key(k)) for k in path)])
        # SQLite's own lookup is far cheaper than a Python function per field.
        if all(_PLAIN_KEY.fullmatch(key) for key in path):
            return f"data -> {self.json_path(path)}"
        value = "data"
        for key in path:
            value = f"document_field({value}, {self.literal(storage_key(key))})"
        return value


# A key SQLite's JSON path takes as it is written, between double quotes.
_PLAIN_KEY = re.compile(r"[A-Za-z0-9_ .:/$-]+")
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# In microseconds, longer than from the first date to the last.
_ALL_TIME = 4 * 10**17
