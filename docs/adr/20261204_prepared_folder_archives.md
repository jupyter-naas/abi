# Folder archives prepared in the background: jobs in Nexus, zips in object storage

- **Status:** Accepted
- **Date:** 2026-12-04
- **Relates to:** issue #1786 (S2). S1 (a folder zipped while it streams, ADR
  `20261204_object_storage_listing_with_sizes`) caps that download at 2,000 files or 500 MB; S3 (folder sizes)
  follows.

## Context

S1 answers a folder past its limits with a 413 before any byte: a zip built while the client waits holds a
request, a worker thread and a connection for as long as it takes, and a proxy cuts it past a minute or two.
Larger folders (tens of thousands of files, gigabytes) still need a way out, without making the API process
hold anything for the length of the build and without the person waiting on the page.

What Nexus has to run work later: the chat ingestion consumer (one blocking thread on the engine bus, per
file, with a job row), and the analytics jobs (an asyncio task per API process, coordinating through rows it
claims in the database). Neither builds files into storage, and the bus would carry nothing but a job id.

## Decision

- **A job per archive, in Nexus's database.** `file_archive_jobs` (migration 0080): owner, workspace, scope,
  the folder's storage path as authorized, status (`pending`, `running`, `ready`, `failed`, `cancelled`,
  `expired`), progress (`done_files`, `done_bytes` of `file_count`, `total_bytes`), `error_code`, the zip's
  key and size, and `created_at`, `started_at`, `finished_at`, `expires_at`. Behind `ArchiveJobStorePort`
  (SQL, memory). The row is the queue: no broker.
- **The zips in object storage**, under `naas_abi/.exports/<user_id>/<job_id>.zip`: a system path (in no view
  but System Files, read-only over HTTP), written and removed as Nexus's `api` service account, never part of
  another folder's archive. Behind `ArchiveExportsPort`. The owner reaches a zip only through
  `GET /api/files/archives/{id}/download`, which authorizes the folder again (rights change in 24 hours).
- **A worker in each API process**, behind `ArchiveRunnerPort` (`InProcessArchiveRunner`): an asyncio
  dispatcher claims the oldest `pending` job with a conditional update (so two processes never build one) while
  fewer than `max_concurrent` build, and runs each build in a thread pool of its own (`max_concurrent`
  threads): never on the event loop, never in the threads serving requests. The build reads the folder as `api`
  on behalf of the owner (`iter_folder_archive`, the S1 generator) and streams it into `put_object_stream`, so
  neither an object nor the zip is held whole. Progress goes to the store at most once a second, on the event
  loop, in a short transaction: no connection is held across storage I/O. Each report says whether the job
  still runs, so a cancel made in any process stops the build at its next entry. Any end but `ready` removes
  the partial zip.
- **Expiry.** `retention_hours` (24) from the end of a job. A purge at start and every hour removes the zips of
  expired jobs and marks them `expired`; a `running` job its worker stopped reporting for 15 minutes (a restart,
  a crash) ends `failed` (`interrupted`); expired rows are forgotten a week later.
- **Limits** in `files.archive.background`: `max_files` 50,000, `max_bytes` 20 GiB (planned before the job is
  queued, 413 with `prepared: true`), `max_per_user` 2 jobs in flight (429 `archive_busy`), `max_concurrent` 2
  builds per process, `retention_hours` 24.
- **Web.** A dialog follows one job (every 2 s); the workspace shell watches the jobs this browser asked for,
  only while one is in flight, and says when each is ready (a toast with Download and the hour it goes) or
  failed; File › My downloads lists them all.
- The filesystem adapter of the object storage writes a stream outside its lock and moves it into place under
  it, removing its temporary file when the stream fails: a build reading the same storage no longer blocks
  every other call for its length.

## Consequences

- The work is bounded per process (`max_concurrent` builds, `max_per_user` jobs in flight each); with N API
  processes up to N × `max_concurrent` builds run at once. Each build holds one thread and a few chunks of
  memory.
- A restart interrupts the builds in progress: their jobs end `interrupted` (the person prepares them again),
  the waiting ones are claimed by the next process to start.
- An engine-side worker (#1789) can take the builds out of the API processes: it implements the runner and
  claims from the same table; nothing else changes.
- Storage holds up to `max_per_user` × 20 GiB per person for a day; the purge is what frees it. A deployment
  that sizes storage tightly lowers `max_bytes` or `retention_hours`.
- The browser reads a ready zip whole (`authFetch` and a blob: the session is a header, not a cookie a link
  would carry). Very large zips would rather be downloaded through a short-lived signed link: a follow-up.
- No Range support on the download: the existing helpers have none.
