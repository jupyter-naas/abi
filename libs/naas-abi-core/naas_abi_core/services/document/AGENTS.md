# Document Service - AGENTS.md

## Purpose

Portable mutable application state in namespace-bound collections. A document is
the unit of atomicity, and so is a batch of documents inside one partition: no
joins, foreign keys, transactions across partitions, raw SQL, projection, or
analytical snapshots. `aggregate` answers counts, newest dates and quantiles per
group, not rows (ADR `docs/adr/20261226_store_aggregation.md`). Change events leave
through an outbox, written with the batch and sent on the bus by a relay.
`put_batch` is the other group write: a list of puts in one namespace applied
together or not at all, across partitions
(ADR `docs/adr/20261207_document_put_batch.md`). Dataset and key-value services retain
their existing responsibilities.

## Files

| File | Role |
|---|---|
| `DocumentPort.py` | `IDocumentAdapter`, value/spec/result types, validation, exceptions |
| `DocumentService.py` | Namespace-bound API and bulk/paging conveniences |
| `DocumentFactory.py` | SQLite and PostgreSQL composition helpers |
| `DocumentOutboxRelay.py` | Sends the outbox's change events on the bus (lease, order per partition, backoff) |
| `adapters/secondary/DocumentSecondaryAdapterSQLite.py` | SQLite connections and transactions |
| `adapters/secondary/DocumentSecondaryAdapterPostgreSQL.py` | psycopg connections, JSONB and boot provisioning |
| `adapters/secondary/document_sql.py` | Shared SQL compilation and storage operations |
| `adapters/secondary/document_codec.py` | Tagged values, shared sort kinds, and SQLite equality/accessor functions |
| `tests/document__secondary_adapter__generic_test.py` | Reusable adapter contract |
| `iam_catalog.py` | IAM action catalog and the built-in IdP namespace seal |
| `DocumentService_authorization_test.py` | Authorization contract; `api` and `engine` cannot read the IdP namespace |

## Port

`IDocumentAdapter` is a runtime-checkable protocol with `ensure_collection`,
`drop_collection`, `collections`, `namespaces`, `put`, `put_batch`, `get`, `delete`,
`find`, `count`, `aggregate`, `batch`, and `close`. Every storage operation takes an explicit namespace; `namespaces()` lists
the namespaces holding at least one collection (sorted, platform administration);
`close` releases resources. Custom adapters without `namespaces` fail the boot check.
Every adapter must implement every
method. Domain exceptions are `CollectionNotFound`, `DocumentNotFound`,
`VersionConflict`, `UniqueViolation`, and `PartitionMismatch`; all are
`DocumentError`s, whose `index` names the failed operation of a batch (None
otherwise). Driver, locking, and pool failures
surface as `DocumentStorageError`, with the original exception as its cause. A
statement PostgreSQL cancels (`statement_timeout`) is a `DocumentTimeoutError`, a
`DocumentStorageError` and a `TimeoutError`: `DEADLINE_EXCEEDED` over NATS.
A failed write may have an unknown outcome; this exception does not authorize
automatic replay. A backend rejecting adapter-generated SQL as malformed
(syntax/undefined-object errors) instead surfaces as `DocumentAdapterError`:
unlike `DocumentStorageError` this is deterministic and indicates a code
defect, so it is not meant to be retried or caught for recovery. Invalid
values/declarations raise `ValueError`.

The runtime protocol check validates method presence, not signatures or semantic
conformance. A custom adapter written before `batch` and `put_batch` existed
fails it: the boot error names the missing methods (`missing: batch, put_batch`).
Add `batch` and `put_batch` (see "Adding a new adapter") before upgrading. Custom adapters must also pass static signature checks and the full
shared adapter contract. Boot does not issue probe writes to certify an adapter.

`CollectionSpec` declares optional typed fields, `unique_together` and compound
`indexes` (see "Compound indexes"). Undeclared
fields remain storable and queryable. Declared fields can be absent/null; other
values must match their declared type (float fields also accept integers).
Adding or changing a field's declared type validates existing documents
against it; declaring only `indexed`/`unique` for an already-typed field
does not rescan, except in a collection with a partition key (rule 6 of
"Portable values"). Type changes are rejected.
Declarations merge additively: omitting an existing field, index, or uniqueness
constraint does not remove it. Adding a violated unique constraint rolls back
and raises `UniqueViolation`. Index removal requires explicit maintenance.
Compound uniqueness declarations ignore field-order permutations, retaining the
first declared order so existing index names stay stable. An incompatible type
declaration fails with the collection and document ID, preserving the old catalog
and data. Migrate/backfill incompatible values before enabling the declaration;
boot deliberately fails rather than silently accepting an unenforced constraint.

Values are strings, signed 64-bit integers, finite floats, booleans, null, aware
datetimes, bytes, lists, and string-keyed dictionaries, recursively. A collection
with a partition key, and a batch, take less: see "Portable values". Naive dates,
Decimal, non-finite floats, NUL in strings/keys, and invalid UTF-8 are rejected.
Use bytes for arbitrary binary content. Datetimes normalize to UTC with
microsecond precision. Datetimes/bytes use tagged JSON; user keys beginning with
`$` are escaped so user dictionaries cannot collide with internal tags.
Object key order is unspecified (including nested dictionaries). Encode ordered
entries as lists when order matters. Numbers compare by their JSON decimal value, not the exact binary expansion of a
Python float: `1.0000000000000001e18` equals integer `1000000000000000100`,
not `1000000000000000128`. This applies recursively to equality and uniqueness,
and to ranges and pagination. Integral floats may normalize to integers within
signed 64 bits; reads normalize values where binary-to-integer conversion would
otherwise change the decimal value. Expanded JSONB
numbers outside that range are restored to floats so reads remain valid portable
values and cursor paging can continue. Dates and bytes retain their types.

## Partitions, batches and change events

These features exist so that a domain can change several documents together
(a task and its subtasks, an event and the record it describes) and tell other
processes about it. Each one is limited to what SQL Server (or Azure SQL) and
Cosmos DB for NoSQL can also do, so a module that uses them stays portable. The
limits below are port rules: every adapter enforces them, even one that could
do more.

**Partition key.** `CollectionSpec(partition_key="project")` names a data field
that holds each document's partition: a nonempty string of at most 1,024 UTF-8
bytes. A `FieldSpec` for it is optional and must have type `string`.

- The key is set when `ensure_collection` creates the collection. A later
  declaration that omits it keeps it; one that changes it, or adds it to an
  existing collection, raises `ValueError`. (Cosmos DB sets the partition key
  when it creates a container and never changes it.)
- A put without a valid partition value raises `ValueError`. A document never
  changes partition: a move is a create in the new partition and a delete in
  the old one, in that order. (Cosmos DB cannot change a partition key value.)
- Ids must be unique across the partitions of a collection **by construction**:
  random ids, or ids that start with the partition. (Cosmos DB ids are unique per
  partition only.) The SQL adapters keep `(namespace, collection, id)` as the
  identity, so `get` and `delete` by id do not name the partition, and a write of
  an id held by another partition is refused: `PartitionMismatch` for an upsert
  or an update, `VersionConflict` for a create-only put.
- An `eq` find or count on the partition field with a string reads only that
  partition, through the `partition` column and its index.
- `unique` and `unique_together` of a partitioned collection apply per partition.
  (Cosmos DB has no unique constraint across partitions; a reservation document
  in the same batch gives one per partition.) Collections without a partition
  key keep their constraints per collection and their index SQL unchanged.
- Keep a partition below 20 GB (the size of a Cosmos DB logical partition).

**Atomic batch.** `DocumentService.batch(partition, operations, *, events=())`
applies `Put(collection, id, data, if_version=None)` and
`Delete(collection, id, if_version=None)` all or none, with the meaning of the
single calls (`if_version` None, 0 or a version; a delete without a version of a
missing document does nothing).

- One namespace (the view's), one partition, and only collections that declare a
  partition key. Each put's partition field must equal `partition`, else
  `PartitionMismatch`; a delete of a document of another partition is
  `PartitionMismatch` too. (A transaction of SQL Server can span any rows, but a
  Cosmos DB transactional batch takes one partition key.)
- At most 100 entries (operations and events together) and 2 MB of UTF-8 JSON
  (ids, documents, event types and payloads); each document at most once; at
  least one document operation. These are refused with `ValueError` before any
  I/O, and so are the ids, integers and sizes that "Portable values" refuses. (A Cosmos DB transactional batch takes at most 100 operations and 2 MB,
  and must finish in 5 seconds: keep batches small.)
- A failed operation rolls back the whole batch. The exception has the single
  call's type (`VersionConflict`, `UniqueViolation`, `PartitionMismatch`,
  `CollectionNotFound`), its `index` names the operation, and its message starts
  with "Batch operation <index>"; over NATS too.
- The result is in the order of the operations: a `Document` for a put, None for
  a delete.
- A counter (a task number per project) is a document of the partition changed
  by CAS in the batch: no counter primitive.
- `put_many` and `delete_many` are still one document at a time.

**Change events (outbox).** `Event(type, payload, delivery="publish")` entries in
a batch are written to an adapter-owned outbox table in the batch's transaction:
a rolled-back batch writes no event. The adapter writes no automatic change
record; the events are the caller's.

- `type`: 1 to 200 characters. `payload`: a document value (a dict) of at most
  64 KB of JSON. `delivery`: `publish` (fan-out to live subscribers) or
  `enqueue` (durable, one consumer).
- `seq` starts at 1 and increases strictly, in commit order, per
  (namespace, partition), also with concurrent batches in several threads or
  processes: a counter row per partition is updated in the same transaction.
  Order is promised per partition only, not across partitions, and without a
  promise of no gaps. (The Cosmos DB change feed and an outbox in SQL Server
  give order per partition key only.)
- The bus has no IAM: every subscriber of a namespace's topic sees every payload.
  A payload holds only ids, versions and small facts that each of them may see,
  never document content or secret values. A consumer reads the documents again
  through the document service, which checks it.
- The outbox is not a collection: `find`, `collections` and `drop_collection`
  do not see it. There is no native change feed in the port.

**Relay.** `DocumentOutboxRelay` reads the outbox through `IDocumentOutbox`
(`outbox_partitions`, `outbox_events`, `delete_outbox_events`,
`add_outbox_listener`, `remove_outbox_listener`), a storage-side protocol
separate from `IDocumentAdapter`:
the SQLite and PostgreSQL adapters implement it, the NATS client does not.

- The engine that owns the storage adapter starts it, as the engine, when it has
  a bus service (`Engine.__start_outbox_relay`, with the module jobs; a client
  engine does not). It stops at engine shutdown.
- One relay per database is active: it holds a lease document
  (`naas_abi_core.services.document` / `outbox_relay` / `lease`, sealed to the
  engine with the core's namespaces), taken and renewed by CAS. The lease lasts
  10 seconds, or three poll intervals when they are longer
  (`lease_seconds_for`), so every poll interval the configuration accepts works.
  It takes the lease only while the outbox holds events. Another relay waits for
  the lease to expire.
- `stop()` ends the relay's thread; the thread gives the lease up on its way
  out, once no send of it can still happen. When a send is still blocked after
  the stop timeout, the lease is kept and expires: two relays never send at the
  same time. `stop()` also removes the relay's outbox listener.
- For each partition it sends the events in `seq` order: `publish` on
  `outbox_route(namespace, partition)` (topic `abi.document.outbox.<namespace>`)
  and `enqueue` on `outbox_route(namespace, partition, "enqueue")` (topic
  `abi.document.outbox_queue.<namespace>`), routing key `<partition>`. Each name
  is one segment that every bus adapter accepts: other characters become `~XX`,
  a segment longer than 100 characters becomes `~~` and its SHA-256. Subscribers
  call `outbox_topic(namespace)` (routing key `#`, or one partition's key)
  instead of repeating the rule. Each delivery has its own topic because, on
  NATS, a work queue and fan-out on the same subjects would each receive the
  other's messages.
- The envelope is the document codec's tagged JSON of namespace, partition, seq,
  type, payload, delivery and created_at (`OutboxEvent.envelope()`, read with
  `OutboxEvent.from_envelope`).
- Sent events are deleted. A failed read, send or delete stops its partition,
  which is tried again after a backoff (doubling from the poll interval, at most
  30 s) while the other partitions go on. A pass reads the partitions holding
  events page by page (by key, 1,000 at a time), so partitions in backoff never
  hide the others. A crash between a send and its delete sends the event
  again: delivery is **at least once**, and a consumer must accept a repeat
  (`seq` tells it which events it has seen).
- A local batch with events wakes the relay at once; it polls for other
  processes' batches every `outbox_poll_interval` seconds (default 1).
- A relay that pauses longer than its lease (GC, a stopped VM) can overlap with
  its successor for one send; order and at-least-once still hold per relay.

## Compound indexes

`CollectionSpec(indexes=(IndexSpec(equal=("project", "stage"), sort="rank"),))`
declares a compound index: one or more equality fields, then one sort field. It
serves one board column: `find(project = P AND stage = S, order_by rank)`, and
the `count` of the column. The index is not unique (`unique_together` is), and
the order of its fields is part of it.

**Port rule.** A module that filters with `eq` and sorts by another field
declares a compound index for that query. A Cosmos DB adapter needs it (an
`ORDER BY` with filters needs a composite index there). The SQL adapters only
run faster with it. Each limit below is a port rule, so a declaration that one
backend refuses fails on every adapter with `ValueError`:

- `equal` holds 1 to 6 distinct field names, and `sort` is one other field. So
  an index has at most 7 fields: with the id as the last key, the 8 paths of a
  Cosmos DB composite index (a sort with the id as tie-breaker needs the id in
  the index too).
- At `ensure_collection`, on the merged declarations and before any DDL, each
  field of an index has a `FieldSpec` of type `string`, `int`, `float`, `bool`
  or `datetime` (the partition key counts as a declared string). A sorted key
  has one type on SQL Server (an index on computed columns) and on Cosmos DB,
  and bytes in base64 do not sort by byte value.
- The partition key can be an equality field (its key is then the `partition`
  column). It cannot be the sort field.
- A failed declaration changes nothing: the catalog, the data and the indexes
  stay as they were.

Declarations merge additively: a declaration that omits an index keeps it, the
same index declared again does nothing, and there is no removal. The catalog
JSON names `indexes` only when there are some, so the catalog of a collection
without them does not change and an older ABI can still read it.

**Covered queries.** An index covers a `find` or `count` that has an `eq` with a
non-null scalar value on each of its equality fields (a string on the partition
key) and, when the query is ordered, is ordered by its sort field (`asc` or
`desc`). Other predicates stay filters. Of several indexes that cover a query,
the one with the most equality fields is used, then the first declared. `find`
takes no index hint. Only a covered query gets the SQL form below; every other
query keeps its SQL. Results, order and pages are the same with and without the
index: `eq` keeps its meaning (`1` equals `1.0`, a boolean differs from a
number, a value of another type matches nothing), missing and null values sort
first, and the cursor keeps its format and its query fingerprint, so a cursor
made before the index existed continues after it.

**In the SQL adapters.** Each index is one partial B-tree index
(`WHERE namespace = ... AND collection = ...`), named from the namespace, the
collection, its fields and a kind that no field or unique index has. Its keys
are each equality key, then the sort field's sort parts (type rank, number,
text), then `id` with the id collation. The existing indexes keep their SQL, so
no index is rebuilt; `drop_collection` drops the new ones too.

- SQLite: the equality key is `document_json_key_v2(<field>)`, the form that
  `eq` already compiles to, and the sort parts are those of `find`'s
  `ORDER BY`: a covered query keeps its SQL, and the planner takes the compound
  index with its statistics (the `ANALYZE` queue takes new indexes as any
  other). SQLite uses a row-value range of an index only on plain columns, so a
  cursor page reads the column through the index from its start and filters
  the cursor condition; it still has no sort.
- PostgreSQL: the planner ignores the statistics of partial indexes, so every
  JSON-expression clause gets a default estimate, and a choice among indexes
  that each match a clause is a near tie. The equality key of a field is
  therefore one expression that no other index has: the SHA-256 of
  `<type rank>:<number>:<text>`, with `trim_scale` so that 1 and 1.0 have the
  same key. A covered `eq` compares that digest with the value's digest:
  without `COALESCE` and without the GIN hint, so only the B-tree serves it,
  and the key stays 32 bytes for a value of any length. For scalars, equal
  digests are JSON equality (the trust the unique index puts in SHA-256). The
  sort text key is its first 256 characters, as for `indexed=True`: a covered
  `ORDER BY` puts that bounded text before the full text, which gives the same
  order (a C-collated prefix orders as the full text, and the full text breaks
  its ties), and the planner adds an Incremental Sort on ties only. The cursor
  condition uses the same keys, and the planner makes an index condition of it.
  Keys stay bounded (SQL Server allows at most 1,700 bytes for an index key):
  6 digests, a sort text of at most 256 characters and the id. Keep ids short.
  `trim_scale` needs PostgreSQL 13 or later.

**Measured** (the column read of a board: 20,000 documents, one project of
1,000, a column of 500, `find(project = P AND stage = S, order_by rank asc,
limit 100)`, 30 rounds after 3 warm-up rounds; single-field indexes on
`project`, `stage` and `rank` before, the same plus the compound index after;
SQLite after `ANALYZE`, PostgreSQL 17 `postgres:17-alpine` with server
defaults in a local container; one shared 8-vCPU development VM, Intel Xeon
Platinum 8259CL, so the numbers vary with its load):

| Store | Document | Before p50 / p95 | After p50 / p95 | Server time (`EXPLAIN ANALYZE`), before / after |
| --- | --- | --- | --- | --- |
| SQLite | 1 KB | 42.9 / 49.6 ms | 2.1 / 2.4 ms | |
| SQLite | 5 KB | 84.0 / 98.3 ms | 3.8 / 5.1 ms | |
| PostgreSQL 17 | 1 KB | 13.9 / 14.8 ms | 9.6 / 11.5 ms | 7.7 / 1.0 ms |
| PostgreSQL 17 | 5 KB | 554.2 / 602.9 ms | 42.9 / 50.9 ms | 535.6 / 26.4 ms |

Before, SQLite reads the column through the `project` equality index and sorts
it in a temporary B-tree. PostgreSQL scans the GIN index (1 KB) or the table
(5 KB, its estimate for the two containment clauses), then sorts the column.
After, both read the first 100 entries of the compound index in order;
PostgreSQL adds an Incremental Sort on ties of the bounded text. On
PostgreSQL most of the time that is left is outside the index: the client
decodes 100 documents, and the server time grows with the document size. So
keep the documents of a hot list small (a card, not the whole record). An
earlier run of the same script, at a higher load of the machine, gave the same
plans and up to about 3 times the p95.

## Portable values

A collection with a partition key, and every batch, takes only values that
SQL Server (or Azure SQL) and Cosmos DB for NoSQL can also store and sort in
the same way. So SQLite and PostgreSQL do not accept data that a later adapter
cannot read. A collection gets its partition key only when `ensure_collection`
creates it, so no data written before these rules is in such a collection.

Collections without a partition key do not change: none of the checks below,
the same results, the same index SQL and the same catalog JSON.

Each rule fails with `ValueError` before any write, also over NATS. The message
names the field, the id or the value, and the rule. The checks are port
functions in `DocumentPort.py`, which an adapter calls after it reads the
collection's spec: `validate_data(data, spec)`, `validate_document(id, data,
spec)` (put), `validate_portable_query(where, order_by, spec)` (find, count)
and `validate_batch` (the checks that need no spec, before any I/O).

1. **Integers** are within ±(2^53 − 1) (`MAX_SAFE_INTEGER`): in the data at
   every depth, in predicate values (`eq`, `ne`, `in`, `nin`, `contains` and the
   ranges) and in the payloads of batch events. `bool` is not an integer here.
   Keep a larger number as a string. (Cosmos DB numbers are IEEE 754 doubles.)
   On a read (`get`, `find`, `batch`, over NATS too, and outbox events), a JSON
   integer outside that range comes back as a float, because only a float can
   put it there: PostgreSQL JSONB writes the float `1e18` as
   `1000000000000000000`. So `put(get(...))` works.
2. **Sort and range** (`order_by`, `lt`, `lte`, `gt`, `gte`) need a field
   declared `string`, `int`, `float`, `bool` or `datetime`; `indexed=True` is
   not necessary. The partition field counts as a declared string. A range value
   has the declared kind: `int` and `float` mix, a `bool` field takes only a
   `bool`, a `datetime` field only a `datetime`. An undeclared field, a `json`
   field and a `bytes` field are refused. The default order (by id) does not
   change. (Cosmos DB gives `undefined` when it compares two types, so a range
   or a sort over mixed types drops documents.)
3. **Bytes** have no sort and no range: rule 2 refuses a `bytes` field, and a
   range value of bytes is refused too. (The stored base64 does not sort by byte
   value.)
4. **Document size:** the id plus the data is at most 2,000,000 bytes
   (`MAX_DOCUMENT_BYTES`) of UTF-8 JSON, tagged values included
   (`document_size`), for `put` and each put of a batch. (A Cosmos DB item is at
   most 2 MiB; the margin of about 97 KB is for the adapter's own fields:
   version, dates, partition and system properties.)
5. **Ids** are 1 to 255 characters of printable ASCII (U+0021 to U+007E: no
   space), without `/`, `\`, `?`, `#` or `%` (`validate_portable_id`), for `put`
   and each put of a batch. A `get` or a `delete` of another id finds no
   document. Use `:` or `.` to join parts of an id. (Cosmos DB refuses `/`, `\`,
   `?` and `#`, and cannot read some ids back by id: see below. ASCII ids sort
   the same on every vendor.)
6. **Indexed and unique strings** hold at most 800 UTF-16 code units
   (`MAX_INDEXED_STRING_UNITS`; a character above U+FFFF counts 2): a string
   value of a field declared `indexed=True` or `unique=True`, or named in
   `unique_together`. (Then it fits in 1,600 bytes of `nvarchar`, below SQL
   Server's limit of 1,700 bytes for a nonclustered index key.) When
   `ensure_collection` makes a field of an existing collection indexed or
   unique, it reads the collection's documents first, as a type change does,
   and refuses with the id of a document that breaks the rule.

**What the vendors give.** Tests of 2026-12-02 on the Cosmos DB Linux emulator
(the classic emulator, image version 2.14.28, and the vNext preview, build
20261123.2) and on SQL Server 2022 (16.0.4325.4, CU28) and 2025 (17.0.5065.9,
CU11) in Docker. The two SQL Server versions gave the same results, and so did
the two emulators where a line does not say otherwise. An emulator is not the
service: an adapter runs the shared contract against its real backend.

- **String order.** Cosmos DB sorts and compares strings by code point
  (`ORDER BY`, `<` and `>`). SQL Server gives code point order only with
  `varchar` and a `_BIN2_UTF8` collation. `nvarchar`, with
  `Latin1_General_100_BIN2` or `Latin1_General_100_BIN2_UTF8`, compares UTF-16
  code units, so it puts the characters above U+FFFF before those of U+E000 to
  U+FFFF. The SQL adapters keep code point order (PostgreSQL `"C"`, SQLite
  `BINARY`). The port promises the same string order on every adapter only for
  strings that do not mix characters of U+E000 to U+FFFF with characters above
  U+FFFF: a SQL Server adapter keeps indexed strings in `nvarchar` (rule 6).
- **Missing and null.** In an `ORDER BY` on a field, Cosmos DB includes the
  documents where the field is missing or null, with the default index policy
  and with a policy that indexes only that path. Ascending: missing, then null,
  then the values; descending: the reverse. The port promises that missing and
  null sort before every value in ascending order and after every value in
  descending order. It does not promise an order between a missing field and
  null (the SQL adapters give them one rank, in id order).
- **`ne` and `nin`.** `c.f != @v`, `NOT (c.f = @v)` and
  `IS_DEFINED(c.f) AND NOT ((c.f = @v) ?? false)` give the port's result:
  missing excluded; null, other types, arrays and objects included. For `nin`,
  `NOT (c.f IN (...))`, `c.f NOT IN (...)` and
  `IS_DEFINED(c.f) AND NOT ((c.f IN (...)) ?? false)` do too. A Cosmos DB
  adapter uses the `IS_DEFINED(...) AND NOT ((...) ?? false)` forms, which do
  not depend on how a comparison of two types evaluates. `NOT IS_DEFINED(c.f)
  OR ...` is wrong: it includes missing fields.
- **Item size.** The vNext preview accepts an item of 2,097,152 bytes and
  refuses one more byte (HTTP 413). The classic emulator accepts a request body
  of 2,097,052 bytes and refuses 2,097,053; it also drops connections at random
  on large requests. Both count the bytes sent, and the Python SDK sends a
  character outside ASCII as a `\uXXXX` escape (6 bytes). A Cosmos DB adapter
  sends UTF-8 JSON without escapes, or rule 4 does not hold for such text.
- **Ids.** The Python SDK refuses ids with `/`, `\`, `?`, `#`, a tab, or a
  space or new line at the end. The classic emulator accepts ids with U+0001 or
  U+007F, with `%` and two hex digits (`%2F`, `%20`, `%41`), and of 1,023 bytes,
  but cannot read, replace or delete them by id (a query finds them); it
  refuses 1,024 bytes. The vNext preview reads them all. Ids of 255 characters,
  and every other printable ASCII character, work on both.
- **SQL Server columns.** Ids: `varchar(255)` with
  `Latin1_General_100_BIN2_UTF8` (ASCII: one byte a character, and the same
  order in every binary collation). Partitions: `varchar(1024)` with
  `Latin1_General_100_BIN2_UTF8` (at most 1,024 UTF-8 bytes, code point order).
  Indexed and unique strings: `nvarchar(800)` with `Latin1_General_100_BIN2`,
  which fits an index key (850 characters fit, 851 are refused), but sorts in
  UTF-16 order. In `varchar` UTF-8, 800 code units can take 2,400 bytes.
- **Key budget.** SQL Server refuses an index entry above 900 bytes in a
  clustered index and above 1,700 bytes in a nonclustered one. Partition (at
  most 1,024 bytes) and id (at most 255) take 1,279 bytes, refused in a
  clustered key. With namespace and collection, one nonclustered key holds them
  when the two names take at most 421 bytes together. So a SQL Server adapter
  clusters on a shorter key, for example `(namespace, collection, id)` with
  names of at most 645 bytes, and keeps `(namespace, collection, partition, id)`
  nonclustered.
- **TTL.** SQL Server 2022 and 2025 have no native expiry for the rows of an
  ordinary table: `DATA_DELETION`, `DATA_RETENTION` and `TTL` are syntax errors
  (`sys.tables` has `data_retention_period` columns, for Azure SQL Edge).
  `HISTORY_RETENTION_PERIOD` of a temporal table works, but removes only history
  rows. So the port has no TTL. An expiry design declares an `expires_at`
  datetime field, and a job finds the expired documents and deletes them with
  `if_version`.
- **Datetimes.** A datetime is stored as
  `{"$t": "datetime", "$v": "<UTC ISO 8601 with microseconds>"}`. `$v` has a
  fixed width, so it sorts in time order: a Cosmos DB adapter sorts and ranges a
  declared `datetime` field on its `$v` string.

## Service API

Modules declare `DocumentService` in `ModuleDependencies.services`. The engine
loads its configured adapter before module initialization, so connection and
provisioning failures stop loading. `self._engine.services.document` binds the
module's complete dotted name as its namespace. Callers never pass a namespace
on CRUD/query operations. This is module isolation by API convention, not a
security sandbox against hostile Python code with process access. Only the
engine root created through `_for_engine` may bind namespaces; returned handles
reject `_for_namespace` rebinding and retain the root's service wiring.
The engine root only binds namespaces and cannot perform storage operations.

Platform administration (the Nexus System app) uses the engine root directly:
`services.document_admin` on the unlocked engine proxy (the platform module only;
in process a module has no identity of its own, so any other proxy raises
`PermissionError`) returns it, with `namespaces()` and the public
`for_namespace(ns)`. IAM still authorizes every call for its caller (see
Authorization). `_for_namespace` remains as an alias. Bound
views raise `PermissionError` for both.
Each module proxy retains its scoped handle, checking access on every retrieval
and replacing the handle if the engine installs a different root service.

```python
from naas_abi_core.module.Module import ModuleDependencies
from naas_abi_core.services.document.DocumentPort import CollectionSpec, FieldSpec
from naas_abi_core.services.document.DocumentService import DocumentService

# On the module class:
dependencies = ModuleDependencies(modules=[], services=[DocumentService])

# During on_initialized(), at the module's composition root:
documents = self._engine.services.document
documents.ensure_collection(
    CollectionSpec(
        name="run_requests",
        fields=(FieldSpec(name="requested_at", type="datetime", indexed=True),),
    )
)
# Inject documents into a secondary adapter implementing the module's own port.
# Module domain code must not import DocumentService.
```

- `put(collection, id, data, if_version=None)` replaces the complete document.
  None is unconditional upsert; 0 is create-only; positive values require the
  current version. New documents start at version 1. Updates increment it and
  preserve `created_at`. Versions reset after deleting and recreating an ID;
  avoid reusing IDs when stale references may still exist.
- `put_batch(writes)` applies a list of `DocumentWrite(collection, id, data,
  if_version=None)` in one transaction, in order: each write is a `put` with the
  same `if_version` rules, a later write sees the earlier ones, and the first
  that fails (`VersionConflict`, `UniqueViolation`, a value or declaration
  refused, a missing collection) rolls them all back and is raised. It returns
  each write's new version, in order. At most `MAX_BATCH_WRITES` (1,000) writes,
  across the namespace's collections; an empty batch writes nothing. SQL
  adapters write a run of create-only writes to one collection as one
  multi-row `INSERT`, and PostgreSQL pipelines the batch's statements: one
  round trip, not one per write. It is not a general transaction: nothing is
  read inside it, so a caller that needs the current state reads it first and
  guards the writes with `if_version`.
- `get` raises `DocumentNotFound`. `exists` catches only that exception.
- `delete` is idempotent without a version. With a version, absence or a mismatch
  raises `VersionConflict`, including `if_version=0`. Zero's create-only meaning
  applies to `put`; `delete` requires an actual matching document version.
- `find`, `find_one`, `count`, and `iterate` support AND-combined top-level
  predicates. Field names are literal keys; dots do not select nested paths.
  Filter iterables are materialized before validation or I/O and retained across
  iteration pages, so generators cannot become empty filters after validation.
- `eq` is exact structural equality, including array order and all object keys;
  booleans differ from numbers, while numeric 1 equals 1.0. `eq None` matches
  explicit null only. `exists` distinguishes missing from present (including
  null). `ne` and `nin` exclude missing fields. `in`/`nin` take lists.
- `contains` is exact array-element membership, including objects/arrays as
  elements. It does not do string substring or partial-object matching.
- Ranges compare non-null scalars of the same kind. Sorting is ascending by
  default ID, or by `(field, asc|desc)` with ID as a tie-breaker in the same
  direction. Scalar ordering is null/missing, boolean, number, string, datetime,
  bytes. Numbers sort numerically, dates by UTC instant, and bytes by byte value.
  The SQL adapters sort strings and IDs by code point (binary collation:
  PostgreSQL `"C"`, SQLite `BINARY`); every adapter gives that order only for
  strings that do not mix characters of U+E000 to U+FFFF with characters above
  U+FFFF, and does not promise an order between missing and null (see
  "Portable values"). Arrays then objects follow scalars; containers
  of the same kind tie by ID. No recursive container ordering is promised.
  In a collection with a partition key, a sort or a range needs a declared
  scalar field ("Portable values", rule 2).
- Cursors include the last sort values and ID, survive deletion of the anchor,
  and are bound to the namespace, collection, filter, and ordering. Reordering
  AND predicates does not invalidate a cursor. Cursors are
  opaque continuation tokens, not encrypted credentials. An inserted document
  before the cursor does not shift the next page. Paging is not a snapshot;
  changing sort values during iteration can repeat or omit documents.
- `batch(partition, operations, *, events=())`: all or none inside one
  partition (see "Partitions, batches and change events").
- `aggregate(collection, groupings, where=(), order_by=None, limit=None)` answers
  figures computed in the store (`naas_abi_core/utils/aggregation.py`): each
  `Grouping` counts the matching documents that share its `by` keys (a field, a
  path inside objects, or a date's step), with the newest date and the
  nearest-rank quantile of a field when asked. A list, an object, bytes and an
  absent field group as None; booleans are not numbers. With `limit`, the first
  documents in `order_by` are summed and `truncated` says there were more. An `in`
  or `nin` names up to 10,000 values here (`MAX_AGGREGATE_IN_VALUES`), 500 elsewhere; SQLite
  binds 32,766 values in one query, all its filters together.
  Both SQL backends group the rows in one statement (`DocumentSQL.aggregate`); the
  contract tests hold their figures to those of the Python `fold`.
- `put_many` and `delete_many` commit per document and stop on an error, leaving
  an already committed prefix (`put_batch` is the atomic one). `delete_many` checks each observed version so it
  cannot silently delete a concurrently changed document. `iterate(batch=500)`
  pages internally; `find(limit=100)` returns `Page(items, cursor)`.
  `limit` and `batch` must be between 1 and 1,000. Use `iterate` for larger result
  sets. The database fetches at most one extra row to detect a continuation.

Unique constraints are sparse: missing or null fields do not conflict. For a
compound constraint, any missing/null component exempts that document. Constraints
are scoped to a collection and namespace (and to a partition, in a partitioned
collection) and enforced by database indexes.

## Adapters

SQLite requires >= 3.38 with JSON functions. A file uses WAL, a 5-second busy
timeout, and an independent connection per transaction, so readers do not block
each other or writers; writes use `BEGIN IMMEDIATE`. Independent adapters/processes
can share the file. `:memory:` retains one serialized connection for tests.
Literal field lookup uses a deterministic function, avoiding version-dependent
JSON-path escaping. `indexed=True` creates typed range/sort and exact equality
expression indexes. Equality and `in` can use the equality index; SQLite chooses
plans using its statistics. A range of strings, datetimes or bytes on the ordered
field reads its index in order, each page from its cursor (#2312): the range fixes
the rank and the numeric part, which the `ORDER BY` then leaves out (SQLite would
sort the whole range otherwise), and the cursor's bound on the text replaces the
range's own on that side (`resumed` in `DocumentSQL.predicates`). `aggregate` reads a
range of dates from the field's equality index instead (`native_predicates`): it
holds plain text in the dates' order, where the sort index calls a Python
collation at each row, which waits for the interpreter whenever another thread
runs. Numeric range/sort keys retain JSON decimal text and
use a Decimal-based SQLite collation, avoiding lossy REAL conversion near large
integers. Versioned equality functions force existing indexes to rebuild on
`ensure_collection`; the legacy function remains available until that migration
succeeds. Exclusions and array `contains` can still scan.
`ensure_collection` transactionally repairs outdated expression indexes even if
the declaration is unchanged; conflicting data raises `UniqueViolation` and
rolls back the repair. Both adapters expose `close()` and reject subsequent use.
An in-flight SQLite file transaction releases its own connection when it ends.
Use the service adapter when
writing the file because expression indexes use its registered SQLite functions.

SQLite chooses among indexes with the statistics that only `ANALYZE` writes;
without them, an `eq` find on an indexed field can read every document of the
collection through the primary key. `ensure_collection` and writes only queue
the work: a background thread runs one `ANALYZE <index>` per statement, with a
50 ms pause between two, so boot never waits and a writer waits at most for one
index. The first `ensure_collection` of an adapter (a process boot) refreshes
every index of the documents table; a later one analyzes the collection's
indexes that have no statistics and refreshes the primary key and partition
indexes; after 1,000 committed writes, at most once every 10 minutes, every index
is refreshed again. A store that grows fast is refreshed sooner, after 1,000
changed rows and then each time their number is four times larger: with the
statistics of a near-empty table, the planner reads the whole collection through
the primary key. The statistics are exact: sampled ones (`analysis_limit`)
underestimate the rows of one collection and make the planner prefer the
primary key again. `ANALYZE` changes the schema cookie, so the other connections
read the new statistics at their next statement.

Cost, measured on one development machine with a warm page cache: a store of
40,000 documents (20,000 in one indexed collection) takes 0.06 s for every
index, and its largest index 0.03 s; a store of 1,000,000 documents takes 0.9 s
for every index, and its largest index (a typed sort index over 500,000
documents) 0.53 s. A writer of another connection can wait that long for one
step, well below the 5-second busy timeout; a cold cache or a slow disk makes
each step longer. `wait_for_analyze()` waits for the queued work (tests, tools). The SQLite adapter is for one writer process (local use, tests):
with several writer processes, writes wait on the 5-second busy timeout and can
fail with `DocumentStorageError`.

Both SQL adapters store each document's partition in a `partition` column
(`''` in a collection without a partition key), indexed as
`(namespace, collection, partition, id)`. The primary key stays
`(namespace, collection, id)`, so `get` and `delete` by id do not change. At boot
an older store gets the column with `ALTER TABLE ... ADD COLUMN ... NOT NULL
DEFAULT ''` (no data is rewritten; on PostgreSQL under the boot DDL lock, after
a catalog check so a boot never waits for `ALTER TABLE`'s lock), its index, and
the outbox tables `abi_document_outbox` (namespace, partition, seq, type,
payload, delivery, created_at) and `abi_document_outbox_sequences` (namespace,
partition, seq). Building the partition index reads the documents table once.

PostgreSQL uses the existing psycopg pool dependency, leasing a connection and
transaction per operation, and one documents table plus a collection catalog in the configured
schema. A namespace column scopes all statements and partial indexes. A GIN index
accelerates containment candidates; exact equality still checks full values.
`indexed=True` indexes type rank, numeric value, and a bounded 256-character
prefix of the text/bytes sort key. `unique=True` instead indexes a fixed-width
hash of the value, sparse via the same NULLIF exemption. Both keep optional
and unique B-tree entries below PostgreSQL's size limit even for long
incompressible values. Queries and cursors compare full values, and repeat
the prefix (`DocumentSQL.index_text`) so the index serves strings, datetimes
and bytes too (#1916): a range adds its bound on the prefix (implied, since a
prefix is monotonic), a sort orders by the prefix then the full text (the same
order, read from the index), and a page's cursor bounds the index columns, so
each page starts its index scan where the last one stopped. Equality candidates, including `in`,
continue to use the GIN index; `ne`/`nin` cannot, since containment only
narrows a positive match. An `in` is one array, which PostgreSQL hashes. `aggregate`
leaves the GIN candidates out of an `in` of more than 500 values, or 100 next to an
indexed range (`HINTED_VALUES`): they would test each row against each value (#2326).
Collection locks (`FOR SHARE` on the spec's row) coordinate writes with declaration
changes and teardown; a read takes none, it sees one snapshot (below); CAS
updates/deletes check the version in the modifying statement. Boot DDL is
serialized across processes and runs on every adapter initialization.
PostgreSQL expression indexes carry an adapter-owned comment containing the
defining SQL's fingerprint. `ensure_collection` replaces an index transactionally
when that fingerprint changes or is absent, so compiler upgrades cannot silently
retain old expressions. Uniqueness failures roll back the replacement.

Catalog existence checks, and the row locks of PostgreSQL writes, remain per operation to
coordinate with other processes changing declarations or dropping collections.
Parsed immutable specs are cached per adapter in a bounded 128-entry cache keyed
by the exact catalog JSON; a changed declaration selects a new cache entry.

The PostgreSQL database must already exist; reuse the deployment database.
Credentials need permission to create/use the configured schema, tables, and
indexes. No new database, ORM, authentication scheme, or additional dependency
is introduced. The pool starts with one connection and grows to at most ten;
startup and acquisition time out after 5 seconds. Defaults: 5-second connection
timeout and 30-second statement timeout (milliseconds in config). A PostgreSQL
read is a read-only transaction in `REPEATABLE READ`: the collection's spec and its
documents are of one moment, with no lock on the spec's row. A row lock is a write for
PostgreSQL: the read would take a transaction id, and its commit would flush the log to
disk. The settings of a transaction are one statement: each one is a round trip, and most
calls are one small read. Failures are surfaced without automatic
replay, including ambiguous commit failures. No retry/circuit-breaker policy or
additional telemetry is introduced.
The statement timeout also bounds waiting for the boot DDL advisory lock. A
timeout fails initialization as `DocumentStorageError`; deployment orchestration
can retry boot after the other initializer finishes. No unbounded lock wait is used.

## Factory and configuration

`DocumentFactory.DocumentServiceSQLite(path, namespace)` and
`DocumentFactory.DocumentServicePostgreSQL(dsn, namespace)` construct standalone
services and require an explicit namespace. Engine configuration defaults to SQLite:

```yaml
services:
  document:
    document_adapter:
      adapter: sqlite
      config:
        path: storage/documents.sqlite
        timeout: 5.0
    outbox_poll_interval: 1.0  # seconds, at most 60 (the relay's poll)
```

```yaml
services:
  document:
    document_adapter:
      adapter: postgresql
      config:
        dsn: "postgresql://user:password@postgres:5432/abi"
        schema: abi_document
        connect_timeout: 5
        statement_timeout: 30000
        pool_max_size: 10
        pool_timeout: 5.0
```

Render credentials through the deployment's secret service; do not log DSNs.
The standard `custom` adapter loader is also supported.
Root and scaffold `config.remote.yaml` select PostgreSQL through the deployment's
existing `POSTGRES_*` secrets, as does the Docker configuration. They reuse the
configured database; it must exist before boot.

## Migrations and operations

Adding document data fields requires no table migration. Renames and semantic
changes still need data migrations. Keep an application `_schema: int` in the
document, distinct from `Document.version` (the CAS counter), and centralize
upcasting at the module's secondary adapter boundary. Use idempotent resumable
backfills with version checks when retiring old shapes. Index changes remain
migrations; adding uniqueness scans/validates existing state and can lock writers.

Back up the documents table, the collection catalog and the outbox tables
together. For SQLite, use a
SQLite-aware backup or stop writers and capture the file with its WAL; copying
only an active main file can lose committed writes. PostgreSQL uses ordinary
database backup/restore. Switching adapter configuration does not migrate data.

## Authorization

Every operation is checked in the domain service against IAM
(`ResourceGuard`, see "Enforcing in a data service" in
[`../iam/AGENTS.md`](../iam/AGENTS.md)),
for the caller of the current `CallContext`, so in process and over NATS answer
the same. The catalog is `iam_catalog.py`, registered by the serving engine at
boot. A caller who cannot see a resource gets `CollectionNotFound` / `DocumentNotFound`; one who can see it but not
act gets `PermissionDeniedError` (`PERMISSION_DENIED`). A service not wired into
an engine with IAM (a library use, a NATS facade whose server checks) does not
check. The contract test is `DocumentService_authorization_test.py`: no policy, granted and denied
principals, in process and over NATS.

Resource types (`path`): `namespace/<ns>` and `collection/<ns>/<c>` (placed
containers) and `document/<ns>/<c>/<id>`.

| Action | Level | Resource | Subject (`abi.svc.document.v1.`) |
|---|---|---|---|
| `Namespaces` | list | each `namespace/<ns>` | `namespaces` |
| `Collections` | list | each `collection/<ns>/<c>` | `collections` |
| `CollectionSpec` | read | `collection/<ns>/<c>` | `collection_spec` |
| `EnsureCollection` | admin | `collection/<ns>/<c>` (creates) | `ensure_collection` |
| `DropCollection` | admin | `collection/<ns>/<c>` | `drop_collection` |
| `Get` | read | `document/<ns>/<c>/<id>` | `get` |
| `Find` | read | `collection/<ns>/<c>`, checked once | `find`, `aggregate` |
| `Count` | read | `collection/<ns>/<c>` | `count` |
| `Put` | write | `document/<ns>/<c>/<id>`; for a batch, each write's | `put`, `batch`, `put_batch` |
| `Delete` | write | `document/<ns>/<c>/<id>` | `delete`, `batch` |

A batch has no action of its own: each operation is checked as its `Put` or
`Delete` on its document, before any write, so a batch never allows what the
same single calls do not. Either action reaches the `batch` subject; `put_batch`
holds only puts.

* The namespace a view is bound to (`for_namespace`, the SDK's module binding)
  or a NATS request names is authorized like any other name; the request's
  namespace is never trusted. A remote module reaches its own namespace, its
  `module_id`, and no other module's, through its approved manifest, which
  names each type so a policy on `collection/<module_id>/*` cannot match
  another namespace's collection of the same name:

  ```yaml
  resources:
    - "abi:document:namespace/<module_id>"
    - "abi:document:collection/<module_id>/*"
    - "abi:document:document/<module_id>/*"
  ```
* Namespace administration is `Namespaces`, `EnsureCollection` and
  `DropCollection`, granted by policy. No identity holds it by name (there is no
  `api`/`engine` admin identity, and the unlocked proxy's `document_admin`
  only hands out the root: IAM authorizes each call for its caller).
* `ensure_collection` is a create (the create rule of "Enforcing in a data
  service" in [`../iam/AGENTS.md`](../iam/AGENTS.md)): the first collection of a new
  namespace places the namespace (exact and `<ns>/*`) in the call's target
  workspace, or on the platform; an existing namespace nothing placed is the
  platform's.
* `namespaces()` and `collections()` list only what the caller may list;
  `collections()` of a namespace it cannot see is empty. `find`, `iterate`,
  `aggregate` and `count` are checked once, on the collection (`Find`, `Count`); results
  are not filtered per item. A Deny on `document/ns/c/secret-*` still
  lets a query return those documents while `get` refuses them: Deny the
  collection to hide it from queries.
* `put_batch` is authorized as that many `put`: `Put` on each document, in
  one IAM filter (`require_all`); the first document refused fails the batch
  with its outcome before anything is written.
* Seals (`SEALS`): the built-in IdP's namespace `idp` is its own, wherever a
  placement puts it; `api` and `engine` cannot read it either.
* The activity log and the engine's agent memory use their own namespaces as
  the engine (`own_storage`).

## Tests

From the repository root:

```bash
make test-document-core
uv run pytest libs/naas-abi-core/naas_abi_core/services/document libs/naas-abi-core/naas_abi_core/engine/engine_configuration/EngineConfiguration_DocumentService_test.py -q
DOCUMENT_TEST_POSTGRES_DSN='postgresql://localhost/test' uv run pytest libs/naas-abi-core/naas_abi_core/services/document -q
```

The generic contract covers partitions, unique per partition, the batch (all or
none, limits, order of results) and the events (in the outbox after a commit,
none after a failure, `seq` in commit order with concurrent writers); its
`outbox` fixture reads the storage adapter's outbox (the one behind the NATS
primary for the client). `SQLPartitionIdentity` (SQLite, PostgreSQL) covers ids
held by another partition, which a portable adapter need not see.
`PortableValueContract` covers "Portable values": each rule refuses its value in
a collection with a partition key, by `put` and by `batch`, and nothing is
written; a collection without a partition key takes the same value and the same
query; values at the limits pass; a sort and a range on declared fields still
work; a batch event with a large integer is refused; `ensure_collection` that
indexes strings above 800 code units is refused; and a float `1e18` survives
`put(get(...))` (PostgreSQL). `DocumentPort_test.py` checks each limit and the
value above it.
`DocumentOutboxRelay_test.py` runs the relay on SQLite and PostgreSQL storage
over the PythonQueue bus and, with `nats-server` on PATH, the NATS bus:
publish and enqueue, order per partition, delivery within 2 seconds of the
commit, a send repeated after a crash, one active relay, and a failed send
retried in order. The adapter tests also boot a store made before partitions
and check that no index is rebuilt, and that SQLite uses a field's equality
index after `ensure_collection`.

`CompoundIndexContract` (SQLite, PostgreSQL and the NATS client) covers
compound indexes: the declared indexes read back, each rule raises `ValueError`
and changes nothing, the merge is additive, and two collections with the same
data, one with the index and one without, give the same results, order and
pages (`asc`, `desc` and unordered; every sort type; ties, missing and null
values; documents without an equality field; an `eq` of another type; `1` and
`1.0`; a range on the sort field; an extra predicate; `max_bytes` pages; a
partitioned collection), and a cursor made before the index continues after
it. `document_sql_test.py` pins the SHA-256 of the existing index SQL and
checks that a query no index covers keeps its SQL. The adapter tests check the
plans of a covered column read, `desc`, its next page and its count (20,000
documents on SQLite after `ANALYZE`, 4,000 on PostgreSQL after `ANALYZE`): the
compound index, no temporary B-tree on SQLite, no Sort node over the column on
PostgreSQL, and the `partition` column as the first key in a partitioned
collection. Each adapter also boots a store made before compound indexes: same
catalog, documents and indexes (same SQL; same `rootpage` or `oid`), and a new
declaration adds its own index only.

The PostgreSQL fixture creates a random test schema and removes it afterward. It
requires an existing test database and schema-creation permission; without the
environment variable its integration tests explicitly skip. A configured but
unreachable database fails tests rather than skipping. Standard `make deps`,
`make check-core`, and `make test` remain the development entry points.
PR CI runs `make test-document-core` on Python 3.11/3.12 with a PostgreSQL 17 service,
covering both backends, direct port/codec/compiler tests, and engine configuration.

## Adding a new adapter

Implement every protocol method, including transactional CAS, sparse
uniqueness, partition keys with unique per partition, and the atomic batch with
its events. A storage adapter also implements `IDocumentOutbox` for the relay. Subclass `DocumentSecondaryAdapterContract` and provide its `adapter`
fixture. Run the full contract against a real backend. Add factory/configuration
wiring, adapter-specific lifecycle tests, and update this guide. Do not introduce
backend-specific methods into the module-facing port.

## NATS transport

`adapters/primary/document__primary_adapter__NATS.py` wraps the owning service;
`adapters/secondary/DocumentSecondaryAdapterNATSClient.py` implements the complete
storage port, with close disposing only its own transport. Top-level NATS wiring
injects a remote root into engine module proxies. `adapter: nats_rpc` also accepts
nats_url, service_key (a key of the owning engine's IAM) and timeout_seconds (default 10), preserving
an explicit upstream route without re-exposing it.

The canonical contract is `naas-abi-proto/naas_abi_proto/document/v1/document.proto`.
The primary builds each call's `CallContext` with `engine/nats_identity.py` and
runs the domain call under it (`engine/call_context.py`).
Namespaces are explicit on the wire and convention-bound in module proxies; the
domain service authorizes the caller on the namespace a request names, like any
other name (see Authorization). `namespaces` lists what the caller's policies
cover; no identity is an administrator by name. Outcomes travel as
`PERMISSION_DENIED` (`PermissionDeniedError` on the client) or the service's own
`COLLECTION_NOT_FOUND`/`DOCUMENT_NOT_FOUND`/`VERSION_CONFLICT`/`UNIQUE_VIOLATION`/
`PARTITION_MISMATCH`. A failed `batch` also sets `failed_index`, which the client
puts on the exception's `index`. The client checks the batch limits before it
sends. Server domain validation is
authoritative. Never silently replay storage failures. Engine-owned backend
resources must not be closed by a remote client. A `put_batch` is one request
(`PutBatchRequest`, writes as `BatchWrite`, replies the versions only); past the
broker limit it overflows like any RPC, so a caller writing large batches cuts
them to fit (the activity log keeps each under about 1 MiB of JSON).

The adapter's tests reuse the full portable contract through a native nats-server.
`examples/standalone_module/checkpoint_integration_test.py` verifies the optional
SDK LangGraph saver can resume in another interpreter through these endpoints.

Engine agent memory also lives here: `Engine.load()` binds the agent service's
`DocumentCheckpointSaver` to namespace `naas_abi_core.services.agent` on the
engine's own root (see `services/agent/AGENTS.md`). Its documents are identical
to the SDK saver's: `langgraph_checkpoints_v2`, `langgraph_writes_v2` and the
values in `langgraph_blobs_v2` / `langgraph_items_v2` / `langgraph_parts_v2`
(schema 2, increments, no value above 256 KiB per document). Schema 1
collections (`*_v1`) are still read. LangGraph's PostgreSQL tables are only
read, by `abi agent migrate-memory`.
