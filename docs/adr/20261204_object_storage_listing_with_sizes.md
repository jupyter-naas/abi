# A recursive object listing with sizes, bounded by the caller

- **Status:** Accepted
- **Date:** 2026-12-04
- **Relates to:** issue #1786 (S1: a large folder download fails with "Failed to fetch" and blocks the API).

## Context

Nexus Files builds a folder archive from object storage. To know what to put in it, it walked the folder
one level at a time: `list_objects` on the folder, then `list_objects` on every child to learn whether it
was a folder. A folder of N entries cost N+1 listings, each a NATS round trip to the serving engine and,
behind it, a backend call. To check a size limit before answering, it would also have needed one
`get_object_metadata` per file.

The port had `list_objects_recursive` (one listing of a whole subtree), but keys only: no size. S3 returns
each object's `Size` and `LastModified` with every `list_objects_v2` page anyway, and the filesystem has them
from one `stat` as it walks, so the sizes cost nothing more to list.

A caller that checks a limit should also not pay for a huge prefix: listing a million objects to answer
"too large" is the cost the limit is there to avoid.

## Decision

- The object storage port (`IObjectStorageAdapter`, `IObjectStorageDomain`) gets
  `list_objects_recursive_summaries(prefix, max_objects=None, max_bytes=None) -> ObjectSummaries`:
  the objects of `list_objects_recursive`, each an `ObjectSummary(path, size_bytes, modified_time)`.
- It stops as soon as more than `max_objects` objects are listed or their sizes pass `max_bytes`. The object
  that crossed the limit is included and `ObjectSummaries.truncated` is set. `collect_summaries` applies the
  limits to a lazy iterable, so the filesystem walk and the S3 pages stop there.
- Every adapter implements it: filesystem (`os.walk` + `stat`, sorted at each level), S3 (and R2, its
  subclass), Naas (delegates to S3), NATS client.
- `ObjectStorageService` authorizes it as `list_objects_recursive`: the `ListObjectsRecursive` action,
  objects the caller may not list filtered out. The limits apply before that filter, so a listing past
  them stays truncated.
- On the wire it is the `list_objects_recursive` subject: `ListObjectsRecursiveRequest` gains `with_sizes`,
  `max_objects` and `max_bytes`; `ListObjectsRecursiveResponse` gains a `summaries` case
  (`ObjectSummaries`). No new subject and no new IAM action.

## Consequences

- A caller lists a subtree with sizes in one call, bounded by its own limits: Nexus Files plans a folder
  archive (count, total bytes, 413 before any byte) with one listing, and stops at the first object past
  its limits.
- A serving engine older than `with_sizes` ignores the field and answers `keys`. The NATS client then raises
  `NotImplementedError`; Nexus Files falls back to `list_objects_recursive` plus `get_object_metadata`
  for each file, still one listing.
- An adapter outside this repository must implement the method (or raise `NotImplementedError`).
- A policy that grants `ListObjectsRecursive` grants the listing with sizes: sizes were already readable
  with `GetObjectMetadata`, which every read level holds.
