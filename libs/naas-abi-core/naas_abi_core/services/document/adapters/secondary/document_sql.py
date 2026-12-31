"""Shared SQL implementation; all backend details remain in secondary adapters."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any, NamedTuple, cast

from naas_abi_core import logger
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
    MAX_IN_VALUES,
    BatchOperation,
    CollectionNotFound,
    CollectionSpec,
    Delete,
    Document,
    DocumentError,
    DocumentNotFound,
    DocumentWrite,
    Event,
    FieldSpec,
    IndexSpec,
    OrderBy,
    OutboxEvent,
    Page,
    PartitionMismatch,
    Predicate,
    Put,
    Value,
    VersionConflict,
    indexed_string_fields,
    partition_of,
    spec_json,
    validate_batch,
    validate_data,
    validate_document,
    validate_indexes,
    validate_max_bytes,
    validate_name,
    validate_portable_query,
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
# Queries still compare the full value.
INDEX_TEXT_PREFIX = 256
# In an aggregate over an indexed range, which already narrows the rows, a longer
# ``in`` goes without its GIN candidates on PostgreSQL: each row would be tested
# against each value (3 s and more for 500 values on 100,000 rows, 1 s without).
HINTED_VALUES = 100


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

    def __init__(
        self,
        *,
        postgres: bool,
        documents: str,
        collections: str,
        outbox: str = "abi_document_outbox",
        sequences: str = "abi_document_outbox_sequences",
    ):
        self.pg = postgres
        self.documents_table = documents
        self.collections_table = collections
        self.outbox_table = outbox
        self.sequences_table = sequences
        self.p = "%s" if postgres else "?"
        self._parse_spec = lru_cache(maxsize=128)(CollectionSpec.model_validate_json)
        self._outbox_listeners: list[Callable[[], None]] = []

    @abstractmethod
    def transaction(self, *, write: bool = False) -> AbstractContextManager[Any]: ...

    def literal(self, value: str) -> str:
        value = value.replace("'", "''")
        if self.pg:
            value = value.replace("%", "%%")
        return "'" + value + "'"

    def field(self, name: str, source: str = "data") -> str:
        key = storage_key(name)
        if self.pg:
            return f"({source} -> {self.literal(key)})"
        return f"document_field({source}, {self.literal(key)})"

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

    @staticmethod
    def covering_index(
        spec: CollectionSpec, where: Sequence[Predicate], order_by: OrderBy
    ) -> IndexSpec | None:
        """The compound index that covers a query, else None.

        An index covers a query that has an ``eq`` with a non-null scalar
        value on each of its equality fields (a string on the partition key)
        and, when the query is ordered, is ordered by its sort field. Other
        predicates stay filters. Of several, the one with the most equality
        fields wins, then the first declared."""
        equal = {
            field
            for field, operator, value in where
            if operator == "eq"
            and value is not None
            and not isinstance(value, (list, dict))
            and (field != spec.partition_key or isinstance(value, str))
        }
        chosen = None
        for index in spec.indexes:
            if (
                set(index.equal) <= equal
                and (order_by is None or order_by[0] == index.sort)
                and (chosen is None or len(index.equal) > len(chosen.equal))
            ):
                chosen = index
        return chosen

    def covered_equal(self, field: str, value: Value, params: list[Any]) -> str:
        """An ``eq`` with a non-null scalar value on an equality field of the
        covering index, in the form of the index keys (see equality_keys).

        On PostgreSQL it compares the equality digest of the field with that
        of the value (the trust the unique index puts in SHA-256). For scalars
        that is JSON equality, and a missing or null field has the rank of
        null. Without COALESCE and the GIN hint, the B-tree serves it."""
        expression = self.field(field)
        if not self.pg:
            return self.equal(expression, value, params)
        value_rank, value_numeric, value_text = value_sort_parts(value)
        params.extend([value_rank, str(value_numeric), value_text])
        stored = self.equality_digest(*self.sort_parts(field))
        given = self.equality_digest(
            f"CAST({self.p} AS INTEGER)",
            f"CAST({self.p} AS NUMERIC)",
            f"CAST({self.p} AS TEXT)",
        )
        return f"{stored} = {given}"

    def predicates(
        self,
        where: Sequence[Predicate],
        params: list[Any],
        spec: CollectionSpec | None = None,
        index: IndexSpec | None = None,
        resumed: OrderBy = None,
        *,
        hinted: int = MAX_IN_VALUES,
    ) -> str:
        """Compile predicates and append their bound values to `params`.

        ``index`` is the covering compound index (covering_index): an ``eq``
        on one of its equality fields takes the form of its keys. Without it,
        the SQL is the same as before compound indexes.

        ``resumed``: the order of a page that starts at a cursor. On SQLite,
        the range's bound on that side is still checked but kept from the
        index (unary ``+``): SQLite uses one bound per side, and it must be
        the cursor's.

        ``hinted``: the longest ``in`` PostgreSQL looks up in the GIN index.

        Each clause below must append to `params` in the same left-to-right
        order its own placeholders appear in the SQL it returns, since the
        clauses are later joined in this same iteration order: reordering how
        clause text is concatenated without correspondingly reordering the
        matching append/extend would silently bind values to the wrong
        placeholder.
        """
        clauses = []
        partition_key = spec.partition_key if spec is not None else None
        covered = set(index.equal) if index is not None else set()
        for field, operator, value in where:
            expression = self.field(field)
            if field == partition_key and operator == "eq" and isinstance(value, str):
                # Each document's partition column holds this field's value:
                # the column (and its index) reads only that partition.
                params.append(value)
                clause = f"partition = {self.p}"
            elif (
                field in covered
                and operator == "eq"
                and value is not None
                and not isinstance(value, (list, dict))
            ):
                clause = self.covered_equal(field, value, params)
            elif operator == "exists":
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
                elif self.pg and 0 < len(value) <= hinted:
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

    def spec_lock(self, connection: Any, exclusive: bool) -> str:
        """What locks the spec's row for the rest of a write's transaction (SQLite
        locks its whole file); nothing for a read, which sees one snapshot."""
        return ""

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
        lock = self.spec_lock(connection, exclusive)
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
        if new.partition_key is not None and new.partition_key != old.partition_key:
            raise ValueError(
                f"Cannot set or change the partition key of {new.name!r}: it is set when the collection is created and never changes"
            )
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
        merged = CollectionSpec(
            name=new.name,
            fields=tuple(fields.values()),
            unique_together=tuple(groups.values()),
            partition_key=old.partition_key,
            # Kept in declaration order; an exact repeat is dropped.
            indexes=tuple(dict.fromkeys(old.indexes + new.indexes)),
        )
        validate_indexes(merged)
        return merged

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
        self,
        namespace: str,
        collection: str,
        fields: tuple[str, ...],
        unique: bool | str,
    ) -> str:
        """``unique`` is the kind of index: True or False for a field or a
        unique group, ``"sorted"`` for a compound index, so two kinds on the
        same fields never share a name."""
        digest = hashlib.sha256(
            dumps([namespace, collection, fields, unique]).encode()
        ).hexdigest()[:40]
        return "abi_doc_" + digest

    def equality_digest(self, rank: str, numeric: str, text: str) -> str:
        """The PostgreSQL equality key of a scalar: the SHA-256 of its sort
        parts, ``<rank>:<number>:<text>``, so that equal JSON scalars have
        equal keys. The type rank keeps a boolean apart from a number and a
        string apart from a date; ``trim_scale`` writes 1 and 1.0 the same.
        One fixed-width key: bounded for a value of any length, and no other
        index has it, so only the compound index serves the query (the
        planner has no statistics on partial indexes to choose by). The text
        goes to bytea through its escape form (backslashes doubled): the
        immutable path, as ``convert_to`` is only stable."""
        canonical = f"CAST({rank} AS TEXT) || ':' || CAST(trim_scale({numeric}) AS TEXT) || ':' || {text}"
        return f"sha256(CAST(replace({canonical}, '\\', '\\\\') AS BYTEA))"

    def equality_keys(self, field: str, spec: CollectionSpec) -> list[str]:
        """The index keys of an equality field of a compound index. The query
        of a covered ``eq`` compares these same expressions."""
        if field == spec.partition_key:
            # An eq on the partition field compiles to the column.
            return ["partition"]
        if not self.pg:
            return [f"document_json_key_v2({self.field(field)})"]
        return [self.equality_digest(*self.sort_parts(field))]

    def sort_keys(self, field: str) -> list[str]:
        """The index keys of the sort field of a compound index, then the id."""
        parts = self.sort_parts(field)
        if self.pg:
            parts = parts._replace(text=self.index_text(parts.text))
        return [*parts, f"id COLLATE {self.id_collation}"]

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
            # Unique constraints apply per partition. A collection without a
            # partition key keeps its index SQL (and fingerprint) unchanged.
            expressions = (
                ["partition"] if unique and spec.partition_key is not None else []
            )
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
        # Compound indexes: the equality keys, then the sort keys and the id.
        # A collection without them gets no statement here.
        for index in spec.indexes:
            name = self.index_name(namespace, spec.name, index.fields, "sorted")
            expressions = [
                key for field in index.equal for key in self.equality_keys(field, spec)
            ]
            expressions.extend(self.sort_keys(index.sort))
            statements.append(
                (
                    name,
                    f"CREATE INDEX IF NOT EXISTS {name} ON {self.documents_table} ({', '.join(expressions)}) WHERE {condition}",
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
            # A new collection takes its partition key here, and only here.
            connection.execute(
                f"INSERT INTO {self.collections_table} (namespace, name, spec) VALUES ({self.p}, {self.p}, {self.p}) ON CONFLICT (namespace, name) DO NOTHING",  # nosec B608
                (
                    namespace,
                    spec.name,
                    spec_json(
                        CollectionSpec(name=spec.name, partition_key=spec.partition_key)
                    ),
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
            # In a collection with a partition key, a field that becomes
            # indexed or unique also constrains the length of its strings.
            portable = merged.partition_key is not None
            if merged_types != old_types or (
                portable
                and not indexed_string_fields(merged) <= indexed_string_fields(old)
            ):
                rows = connection.execute(
                    f"SELECT id, data FROM {self.documents_table} WHERE namespace = {self.p} AND collection = {self.p}",  # nosec B608
                    (namespace, spec.name),
                )
                while batch := rows.fetchmany(500):
                    for row in batch:
                        try:
                            validate_data(self.read_data(row[1], portable), merged)
                        except ValueError as exc:
                            raise ValueError(
                                f"Cannot declare {namespace}.{spec.name}: document {row[0]!r}: {exc}. Migrate existing data before adding this declaration."
                            ) from exc
            for name, statement in self.index_statements(namespace, merged):
                self.ensure_index(connection, name, statement)
            if merged != old:
                connection.execute(
                    f"UPDATE {self.collections_table} SET spec = {self.p} WHERE namespace = {self.p} AND name = {self.p}",  # nosec B608
                    (spec_json(merged), namespace, spec.name),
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
    def read_data(raw: Any, portable: bool = False) -> dict[str, Value]:
        """``portable``: the data of a collection with a partition key (see
        ``decode``)."""
        return cast(
            dict[str, Value],
            decode(json.loads(raw) if isinstance(raw, str) else raw, portable),
        )

    @staticmethod
    def read_datetime(value: Any) -> datetime:
        return datetime.fromisoformat(value) if isinstance(value, str) else value

    def document(self, row: Any, spec: CollectionSpec) -> Document:
        return Document(
            id=row[0],
            data=self.read_data(row[1], spec.partition_key is not None),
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
            # validate_document (validate_data) also performs the
            # spec-independent shape check, so a separate spec-less pass here
            # would just repeat that walk of the same document.
            validate_document(id, data, spec)
            return self.write_put(
                connection,
                namespace,
                spec,
                id,
                data,
                if_version,
                partition_of(data, spec),
            )

    def write_put(
        self,
        connection: Any,
        namespace: str,
        spec: CollectionSpec,
        id: str,
        data: dict[str, Value],
        if_version: int | None,
        partition: str,
    ) -> Document:
        """One put in the caller's transaction. A document never changes
        partition: an id held in another partition is ``PartitionMismatch``
        (``VersionConflict`` for a create-only put)."""
        collection = spec.name
        raw = dumps(encode(data))
        now = datetime.now(UTC).isoformat(timespec="microseconds")
        json_param = f"CAST({self.p} AS JSONB)" if self.pg else self.p
        returning = " RETURNING id, data, created_at, updated_at, version"
        params: tuple[Any, ...]
        if if_version is not None and if_version > 0:
            query = f"UPDATE {self.documents_table} SET data = {json_param}, updated_at = {self.p}, version = version + 1 WHERE namespace = {self.p} AND collection = {self.p} AND id = {self.p} AND version = {self.p} AND partition = {self.p}"
            params = (raw, now, namespace, collection, id, if_version, partition)
        else:
            query = f"INSERT INTO {self.documents_table} AS current (namespace, collection, id, data, created_at, updated_at, version, partition) VALUES ({self.p}, {self.p}, {self.p}, {json_param}, {self.p}, {self.p}, 1, {self.p}) ON CONFLICT (namespace, collection, id) "
            query += (
                "DO NOTHING"
                if if_version == 0
                else "DO UPDATE SET data = excluded.data, updated_at = excluded.updated_at, version = current.version + 1 WHERE current.partition = excluded.partition"
            )
            params = (namespace, collection, id, raw, now, now, partition)
        row = connection.execute(query + returning, params).fetchone()
        if row is None:
            if if_version != 0 and self.stored_partition(
                connection, namespace, collection, id
            ) not in (None, partition):
                raise PartitionMismatch(
                    f"Document {collection}/{id} is in another partition"
                )
            raise VersionConflict(
                f"Document {collection}/{id} does not have version {if_version}"
            )
        return self.document(row, spec)

    def stored_partition(
        self, connection: Any, namespace: str, collection: str, id: str
    ) -> str | None:
        row = connection.execute(
            f"SELECT partition FROM {self.documents_table} WHERE namespace = {self.p} AND collection = {self.p} AND id = {self.p}",  # nosec B608
            (namespace, collection, id),
        ).fetchone()
        return None if row is None else row[0]

    def put_statement(
        self,
        namespace: str,
        collection: str,
        id: str,
        data: dict[str, Value],
        if_version: int | None,
        partition: str,
    ) -> tuple[str, tuple[Any, ...]]:
        """The statement of one ``put_batch`` write, without its RETURNING
        clause: ``write_put``'s. It changes no row when ``if_version`` does not
        hold or when the id is held in another partition."""
        raw = dumps(encode(data))
        now = datetime.now(UTC).isoformat(timespec="microseconds")
        json_param = f"CAST({self.p} AS JSONB)" if self.pg else self.p
        if if_version is not None and if_version > 0:
            query = f"UPDATE {self.documents_table} SET data = {json_param}, updated_at = {self.p}, version = version + 1 WHERE namespace = {self.p} AND collection = {self.p} AND id = {self.p} AND version = {self.p} AND partition = {self.p}"  # nosec B608
            return query, (raw, now, namespace, collection, id, if_version, partition)
        query = f"INSERT INTO {self.documents_table} AS current (namespace, collection, id, data, created_at, updated_at, version, partition) VALUES ({self.p}, {self.p}, {self.p}, {json_param}, {self.p}, {self.p}, 1, {self.p}) ON CONFLICT (namespace, collection, id) "  # nosec B608
        query += (
            "DO NOTHING"
            if if_version == 0
            else "DO UPDATE SET data = excluded.data, updated_at = excluded.updated_at, version = current.version + 1 WHERE current.partition = excluded.partition"
        )
        return query, (namespace, collection, id, raw, now, now, partition)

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
            partitions: dict[tuple[str, str], str] = {}
            for write in writes:
                spec = specs.get(write.collection)
                if spec is None:
                    spec = specs[write.collection] = self.require_collection(
                        connection, namespace, write.collection
                    )
                # A put's checks (``write_put``), and the partition it writes.
                validate_document(write.id, write.data, spec)
                partitions[(write.collection, write.id)] = partition_of(
                    write.data, spec
                )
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
            statements = [
                self.batch_statement(namespace, run, partitions) for run in runs
            ]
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
                    partition = partitions[(write.collection, write.id)]
                    if write.if_version != 0 and self.stored_partition(
                        connection, namespace, write.collection, write.id
                    ) not in (None, partition):
                        raise PartitionMismatch(
                            f"Document {write.collection}/{write.id} is in another partition"
                        )
                    raise VersionConflict(
                        f"Document {write.collection}/{write.id} does not have "
                        f"version {write.if_version}"
                    )
                versions.extend(int(row[1]) for row in rows)
            return versions

    def batch_statement(
        self,
        namespace: str,
        run: list[DocumentWrite],
        partitions: dict[tuple[str, str], str],
    ) -> tuple[str, tuple[Any, ...]]:
        """One write, or a run of create-only writes in one collection as one
        multi-row INSERT; it returns ``(id, version)`` per row written."""
        returning = " RETURNING id, version"
        first = run[0]
        if len(run) == 1:
            single, single_params = self.put_statement(
                namespace,
                first.collection,
                first.id,
                first.data,
                first.if_version,
                partitions[(first.collection, first.id)],
            )
            return single + returning, single_params
        now = datetime.now(UTC).isoformat(timespec="microseconds")
        json_param = f"CAST({self.p} AS JSONB)" if self.pg else self.p
        row = f"({self.p}, {self.p}, {self.p}, {json_param}, {self.p}, {self.p}, 1, {self.p})"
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
                    partitions[(write.collection, write.id)],
                )
            )
        query = f"INSERT INTO {self.documents_table} (namespace, collection, id, data, created_at, updated_at, version, partition) VALUES {', '.join([row] * len(run))} ON CONFLICT (namespace, collection, id) DO NOTHING"  # nosec B608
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
            spec = self.require_collection(connection, namespace, collection)
            row = connection.execute(
                f"SELECT id, data, created_at, updated_at, version FROM {self.documents_table} WHERE namespace = {self.p} AND collection = {self.p} AND id = {self.p}",  # nosec B608
                (namespace, collection, id),
            ).fetchone()
            if row is None:
                raise DocumentNotFound(f"Document {collection}/{id} does not exist")
            return self.document(row, spec)

    def delete(
        self, namespace: str, collection: str, id: str, if_version: int | None
    ) -> None:
        validate_name(id)
        validate_version(if_version)
        with self.transaction(write=True) as connection:
            self.require_collection(connection, namespace, collection)
            self.write_delete(connection, namespace, collection, id, if_version, None)

    def write_delete(
        self,
        connection: Any,
        namespace: str,
        collection: str,
        id: str,
        if_version: int | None,
        partition: str | None,
    ) -> None:
        """One delete in the caller's transaction; with ``partition``, a
        document of another partition is ``PartitionMismatch``."""
        params: list[Any] = [namespace, collection, id]
        condition = ""
        if partition is not None:
            condition += f" AND partition = {self.p}"
            params.append(partition)
        if if_version is not None:
            condition += f" AND version = {self.p}"
            params.append(if_version)
        result = connection.execute(
            f"DELETE FROM {self.documents_table} WHERE namespace = {self.p} AND collection = {self.p} AND id = {self.p}{condition}",  # nosec B608
            params,
        )
        if result.rowcount != 0:
            return
        if partition is not None and self.stored_partition(
            connection, namespace, collection, id
        ) not in (None, partition):
            raise PartitionMismatch(
                f"Document {collection}/{id} is in another partition"
            )
        if if_version is not None:
            raise VersionConflict(
                f"Document {collection}/{id} does not have version {if_version}"
            )

    def batch(
        self,
        namespace: str,
        partition: str,
        operations: Sequence[BatchOperation],
        events: Sequence[Event],
    ) -> list[Document | None]:
        validate_name(namespace)
        operations, events = validate_batch(partition, operations, events)
        try:
            with self.transaction(write=True) as connection:
                results = self.write_batch(
                    connection, namespace, partition, operations, events
                )
        except (DocumentError, ValueError) as exc:
            # A driver error is translated when the transaction ends: the
            # index is then on its cause.
            failed = getattr(exc, "_batch_index", None)
            if failed is None:
                failed = getattr(exc.__cause__, "_batch_index", None)
            if failed is not None:
                exc.index = failed  # type: ignore[union-attr]
                exc.args = (f"Batch operation {failed}: {exc}",)
            raise
        if events:
            self.notify_outbox()
        return results

    def write_batch(
        self,
        connection: Any,
        namespace: str,
        partition: str,
        operations: Sequence[BatchOperation],
        events: Sequence[Event],
    ) -> list[Document | None]:
        specs: dict[str, CollectionSpec] = {}
        results: list[Document | None] = []
        for index, operation in enumerate(operations):
            try:
                spec = specs.get(operation.collection)
                if spec is None:
                    spec = self.require_collection(
                        connection, namespace, operation.collection
                    )
                    specs[operation.collection] = spec
                if spec.partition_key is None:
                    raise ValueError(
                        f"Collection {operation.collection!r} has no partition key: a batch writes only partitioned collections"
                    )
                if isinstance(operation, Put):
                    validate_data(operation.data, spec)
                    if operation.data.get(spec.partition_key) != partition:
                        raise PartitionMismatch(
                            f"Document {operation.collection}/{operation.id}: field {spec.partition_key!r} is not the batch's partition"
                        )
                    results.append(
                        self.write_put(
                            connection,
                            namespace,
                            spec,
                            operation.id,
                            operation.data,
                            operation.if_version,
                            partition,
                        )
                    )
                else:
                    assert isinstance(operation, Delete)
                    self.write_delete(
                        connection,
                        namespace,
                        operation.collection,
                        operation.id,
                        operation.if_version,
                        partition,
                    )
                    results.append(None)
            except Exception as exc:
                # Driver errors are translated when the transaction ends;
                # the index travels with the original exception.
                exc._batch_index = index  # type: ignore[attr-defined]
                raise
        if events:
            self.write_events(connection, namespace, partition, events)
        return results

    def write_events(
        self,
        connection: Any,
        namespace: str,
        partition: str,
        events: Sequence[Event],
    ) -> None:
        """Append events to the outbox. The counter row of the partition is
        updated in the same transaction and stays locked until it ends, so
        ``seq`` follows the commit order of the partition."""
        row = connection.execute(
            f"INSERT INTO {self.sequences_table} AS current (namespace, partition, seq) VALUES ({self.p}, {self.p}, {self.p}) ON CONFLICT (namespace, partition) DO UPDATE SET seq = current.seq + excluded.seq RETURNING seq",  # nosec B608
            (namespace, partition, len(events)),
        ).fetchone()
        first = row[0] - len(events) + 1
        now = datetime.now(UTC).isoformat(timespec="microseconds")
        for offset, event in enumerate(events):
            connection.execute(
                f"INSERT INTO {self.outbox_table} (namespace, partition, seq, type, payload, delivery, created_at) VALUES ({self.p}, {self.p}, {self.p}, {self.p}, {self.p}, {self.p}, {self.p})",  # nosec B608
                (
                    namespace,
                    partition,
                    first + offset,
                    event.type,
                    dumps(encode(event.payload)),
                    event.delivery,
                    now,
                ),
            )

    # --- Outbox (IDocumentOutbox): the relay's side, not the module port ----

    def add_outbox_listener(self, callback: Callable[[], None]) -> None:
        self._outbox_listeners.append(callback)

    def remove_outbox_listener(self, callback: Callable[[], None]) -> None:
        if callback in self._outbox_listeners:
            self._outbox_listeners.remove(callback)

    def notify_outbox(self) -> None:
        for callback in list(self._outbox_listeners):
            try:
                callback()
            except Exception as exc:  # noqa: BLE001 - a listener never fails a committed batch
                logger.warning(f"Document outbox listener failed: {exc!r}")

    def outbox_partitions(
        self, limit: int, after: tuple[str, str] | None = None
    ) -> list[tuple[str, str]]:
        condition = ""
        params: list[Any] = []
        if after is not None:
            condition = f" WHERE (namespace, partition) > ({self.p}, {self.p})"
            params.extend(after)
        params.append(limit)
        with self.transaction() as connection:
            return [
                (row[0], row[1])
                for row in connection.execute(
                    f"SELECT DISTINCT namespace, partition FROM {self.outbox_table}{condition} ORDER BY namespace, partition LIMIT {self.p}",  # nosec B608
                    params,
                ).fetchall()
            ]

    def outbox_events(
        self, namespace: str, partition: str, limit: int
    ) -> list[OutboxEvent]:
        with self.transaction() as connection:
            rows = connection.execute(
                f"SELECT seq, type, payload, delivery, created_at FROM {self.outbox_table} WHERE namespace = {self.p} AND partition = {self.p} ORDER BY seq LIMIT {self.p}",  # nosec B608
                (namespace, partition, limit),
            ).fetchall()
        return [
            OutboxEvent(
                namespace=namespace,
                partition=partition,
                seq=row[0],
                type=row[1],
                # Every outbox event comes from a batch: portable values.
                payload=self.read_data(row[2], True),
                delivery=row[3],
                created_at=self.read_datetime(row[4]),
            )
            for row in rows
        ]

    def delete_outbox_events(
        self, namespace: str, partition: str, through_seq: int
    ) -> None:
        with self.transaction(write=True) as connection:
            connection.execute(
                f"DELETE FROM {self.outbox_table} WHERE namespace = {self.p} AND partition = {self.p} AND seq <= {self.p}",  # nosec B608
                (namespace, partition, through_seq),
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

    def ordering(self, where: Sequence[Predicate], order_by: OrderBy) -> str:
        """The ORDER BY of the documents matching ``where``."""
        parts, _, _ = self.order_keys(order_by, [])
        return self.directed(
            parts[2:] if self.text_range(where, order_by) else parts, order_by
        )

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
        key: list[Any] = []
        if cursor is not None:
            # The cursor holds the sort parts of the last item, then its id:
            # one format, whether a compound index serves the query or not.
            try:
                token = json.loads(
                    base64.b64decode(cursor, altchars=b"-_", validate=True)
                )
                if (
                    token["v"] != 1
                    or token["q"] != fingerprint
                    or len(token["key"]) != (1 if order_by is None else 4)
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
        items: list[Document] = []
        more = False
        with self.transaction() as connection:
            spec = self.require_collection(connection, namespace, collection)
            validate_portable_query(where, order_by, spec)
            index = self.covering_index(spec, where, order_by)
            params: list[Any] = [namespace, collection]
            condition = self.predicates(
                where,
                params,
                spec,
                index,
                resumed=order_by if cursor is not None else None,
            )
            if cursor is not None:
                parts, placeholders, values = self.order_keys(order_by, key)
                after = "<" if descending else ">"
                condition += (
                    f" AND ({', '.join(parts)}) {after} ({', '.join(placeholders)})"
                )
                params.extend(values)
                if self.text_range(where, order_by):
                    # SQLite bounds no index with a row value on expressions: the
                    # same bound on the text alone starts the page at its cursor.
                    condition += f" AND {parts[2]} {after}= {self.p}"
                    params.append(key[2])
            ordering = self.ordering(where, order_by)
            params.append(limit + 1)
            if max_bytes is None:
                rows = connection.execute(
                    f"SELECT id, data, created_at, updated_at, version FROM {self.documents_table} WHERE namespace = {self.p} AND collection = {self.p} AND ({condition}) ORDER BY {ordering} LIMIT {self.p}",  # nosec B608
                    params,
                ).fetchall()
                items = [self.document(row, spec) for row in rows[:limit]]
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
                        row[0]: self.document(row, spec)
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

    def order_keys(
        self, order_by: OrderBy, key: list[Any]
    ) -> tuple[list[str], list[str], list[Any]]:
        """The ORDER BY expressions of a find, and the placeholders and values
        that compare them with a cursor's ``key`` (sort parts, then id).

        PostgreSQL also orders by the bounded text key that its field and
        compound indexes hold, just before the full text: the order is the
        same (a C-collated prefix orders as the full text, and the full text
        breaks its ties), the index gives it, and a page starts its index
        scan at the cursor."""
        id_part = f"id COLLATE {self.id_collation}"
        if order_by is None:
            return [id_part], [self.p], list(key)
        rank, numeric, text = self.sort_parts(order_by[0])
        values = [key[0], str(key[1]), key[2], key[3]] if key else []
        if self.pg:
            return (
                [rank, numeric, self.index_text(text), text, id_part],
                [
                    self.p,
                    f"CAST({self.p} AS NUMERIC)",
                    self.index_text(self.p),
                    self.p,
                    self.p,
                ],
                values[:3] + values[2:],
            )
        return [rank, numeric, text, id_part], [self.p] * 4, values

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
        with self.transaction() as connection:
            spec = self.require_collection(connection, namespace, collection)
            validate_portable_query(where, None, spec)
            params: list[Any] = [namespace, collection]
            condition = self.predicates(
                where, params, spec, self.covering_index(spec, where, None)
            )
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
        # What each path is read as, then each SQL value the groups are made of.
        paths = {path: f"p{i}" for i, path in enumerate(paths_of(groupings))}
        columns: dict[str, str] = {}
        kept = "" if limit is None else f" WHERE place <= {limit}"
        parts = [
            self.grouped(i, grouping, paths, columns, kept)
            for i, grouping in enumerate(groupings)
        ]
        typed = [f"{value} AS {name}" for value, name in columns.items()]
        if limit is not None:
            typed.append("place")
            more = self.json_array(["-1", "NULL", "count(*)", "NULL", "NULL"])
            parts.append(f"SELECT {more} AS fields FROM figures WHERE place > {limit}")  # nosec B608
        params: list[Any] = []
        with self.transaction() as connection:
            spec = self.require_collection(connection, namespace, collection)
            validate_portable_query(where, order_by, spec)
            portable = spec.partition_key is not None
            matched = self.matched(
                spec, namespace, where, order_by, limit, paths, params
            )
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
                    numbers = cast(
                        "list[int | float]", [decode(n, portable) for n in ranked]
                    )
                    ranked = nearest_rank(numbers, groupings[i].quantile)
                groups[i].append(
                    Group(
                        tuple(
                            cast(Scalar, shared_value(key, decode(cell, portable)))
                            for key, cell in by
                        ),
                        count,
                        None if latest is None else datetime.fromisoformat(latest),
                        cast("int | float | None", decode(ranked, portable)),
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
            indexed = {field.name for field in spec.fields if field.indexed}
            ranged = any(
                field in indexed and operator in ("lt", "lte", "gt", "gte")
                for field, operator, _ in where
            )
            hinted = HINTED_VALUES if ranged else MAX_IN_VALUES
            index = self.covering_index(spec, where, order_by)
            condition = self.predicates(where, params, spec, index, hinted=hinted)
            ordering = self.ordering(where, order_by)
        else:
            condition = self.native_predicates(where, dated, params, spec)
            parts, _, _ = self.order_keys(order_by, [])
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

    def grouped(
        self,
        index: int,
        grouping: Grouping,
        paths: Mapping[Path, str],
        columns: dict[str, str],
        kept: str,
    ) -> str:
        """The groups of one grouping, a JSON row each: the grouping's index,
        the keys, the count, the newest date and what gives the quantile. The
        SQL values it reads are added to ``columns``, each once, by name."""

        def column(value: str) -> str:
            return columns.setdefault(value, f"c{len(columns)}")

        by, shown = [], []
        for key in grouping.by:
            value = paths[key.path]
            cell = column(
                self.cell(value) if key.since is None else self.step(value, key)
            )
            by.append(cell)
            if key.since is None and not self.pg:
                # A number as its document writes it, not as SQLite reads it.
                cell = f"json(CASE WHEN {cell} IS NOT NULL THEN {column(value)} END)"
            shown.append(cell)
        latest = ranked = "NULL"
        if grouping.latest is not None:
            date = column(self.date_text(paths[grouping.latest]))
            latest = f"max({date} COLLATE {self.id_collation})"
        if grouping.quantile_of is not None:
            number = column(self.ranked_number(paths[grouping.quantile_of]))
            # SQLite has no percentile everywhere, and ranks in a window slower
            # than Python (``nearest_rank``) does the group's numbers.
            ranked = (
                f"percentile_disc({float(grouping.quantile)}) WITHIN GROUP (ORDER BY {number})"
                if self.pg
                else f"json('[' || coalesce(group_concat({number}, ','), '') || ']')"
            )
        fields = self.json_array(
            [str(index), self.json_array(shown), "count(*)", latest, ranked]
        )
        end = f" GROUP BY {', '.join(by)}" if by else ""
        return f"SELECT {fields} AS fields FROM figures{kept}{end}"  # nosec B608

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
        them itself, in one."""
        if self.pg:
            return [row for (row,) in connection.execute(statement, params)]
        joined = f"SELECT '[' || coalesce(group_concat(fields, ','), '') || ']' FROM ({statement})"  # nosec B608
        ((rows,),) = connection.execute(joined, params)
        return json.loads(rows)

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
        self,
        where: Sequence[Predicate],
        dated: str,
        params: list[Any],
        spec: CollectionSpec,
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
        clauses.append(self.predicates(others, params, spec))
        return " AND ".join(clauses)

    def json_path(self, path: Path) -> str:
        """SQLite's JSON path to a field whose keys are ``_PLAIN_KEY``."""
        return self.literal("$" + "".join(f'."{storage_key(key)}"' for key in path))

    def value_at(self, path: Path) -> str:
        """The JSON value at ``path``, NULL when absent."""
        if not self.pg and all(_PLAIN_KEY.fullmatch(key) for key in path):
            # SQLite's own lookup is far cheaper than a Python function per field.
            return f"data -> {self.json_path(path)}"
        value = "data"
        for key in path:
            value = self.field(key, value)
        return value


# A key SQLite's JSON path takes as it is written, between double quotes.
_PLAIN_KEY = re.compile(r"[A-Za-z0-9_ .:/$-]+")
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# In microseconds, longer than from the first date to the last.
_ALL_TIME = 4 * 10**17
