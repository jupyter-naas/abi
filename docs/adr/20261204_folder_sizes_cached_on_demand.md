# Folder sizes: computed on demand, cached in the key-value store

- **Status:** Accepted
- **Date:** 2026-12-04
- **Relates to:** issue #1786 (S3, step 1). S1 added the recursive listing with sizes to the object storage
  port (ADR `20261204_object_storage_listing_with_sizes`); S2 prepares large folder archives (ADR
  `20261204_prepared_folder_archives`). Step 2 (a persisted index) is left for when sizes must be instant
  everywhere or quotas need them.

## Context

Files shows no size for a folder: in object storage a folder is a prefix and a `.nexus_folder` marker, so its
size is the sum of the objects under it. Storing that sum on the marker was ruled out in the issue (object
metadata is immutable, every write would rewrite every ancestor's marker, concurrent uploads would race,
writes that bypass Nexus would drift, and the filesystem adapter has nothing like it).

Load testing (#1785) showed the API already saturates between 25 and 50 active users, and the API is expected
to run several worker processes (#1789). A size must not freeze the API, must not be listed again by every
person who opens the same folder, and must not stay wrong for long after a write.

## Decision

- **Computed on demand, bounded.** `FilesService.folder_stats(path)` is one check that the folder exists and
  one `list_objects_recursive_summaries` call. It counts what an archive of the folder would hold (folder
  markers and prepared archives under `EXPORTS_ROOT` left out, the same rule as the archive plan, now one
  helper). It stops past `files.stats.max_objects` files (10,000; the listing is capped at twice that, room for
  one marker per file): the answer is then `truncated`, "more than N files". The core port is unchanged.
- **Cached behind a Files port.** `FolderStatsCachePort` (`get`, `put` with a TTL, `invalidate`), keyed by the
  folder's **storage path** (the view's root and the path in it). The production adapter is the engine's
  key-value service (`KeyValueFolderStatsCache`: Redis in production, shared by every API process; the
  `python` adapter in memory locally), used as Nexus's `api` service account; an in-process adapter serves
  tests and an API with no key-value service. TTL `files.stats.ttl_seconds` (300).
  - The scope is not part of the key: two views of one folder (Workspace Files and System Files) hold the
    same objects, and a write through either must drop the entry both read.
  - Not the engine's `CacheService`: it is not configured in every deployment (the local configuration has
    none), its hot tier is not reachable from the API over NATS, and the key-value store has a native TTL.
- **Every write drops what it changed.** The Files service's writes (create, update, upload, new folder,
  delete, move both sides, extract) drop the entry of the path they wrote and of every ancestor up to the
  store's root (`path_and_ancestors`), once per operation. Writes through the Files agent's tools go through
  the same service. A cache that fails never fails a write.
- **A few at a time, once per folder.** `FolderStatsService`, one per API process: cache read in a worker
  thread; on a miss, single-flight per folder (a listing is its own task, so a client that leaves never
  cancels it for the others) and at most `files.stats.max_concurrent` (4) listings at once, the others waiting
  on the event loop without a thread.
- **Routes.** `GET /api/files/stats/{path}` (`refresh=true` lists again) and `POST /api/files/stats`
  (`{paths, scope, workspace_id}`, at most 20 paths, each authorized and answered on its own), both authorized
  as a read of the folder and holding no request database session.

## Consequences

- A folder's size costs one listing per TTL for the whole platform, and nothing while it is cached (measured:
  a hit is a fraction of a millisecond, no storage call).
- Entries of the **descendants** of a deleted or moved folder are not dropped (the key-value store cannot drop
  a prefix cheaply); they are no longer listed and expire with the TTL.
- A write that lands while its folder is being listed can leave the count from before the write until the TTL.
- Writes that bypass Nexus (modules writing storage directly, the MinIO console) are seen only when the TTL
  expires; step 2's reconciliation would catch them.
- Each write now makes one key-value call per ancestor (an `exists`, then a `delete` for a cached one), on the
  same path as the write's own storage I/O.
- Step 2 (a `file_folder_stats` table updated along the ancestor chain, reconciled from storage) can replace
  the adapter behind the same port and service.
