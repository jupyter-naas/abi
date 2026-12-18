# IAM batch reads for who holds what

- **Status:** Accepted
- **Date:** 2026-12-04
- **Relates to:** issue #1789 (steps 1–2: the Nexus API capped at about 10–15 requests per second).

## Context

A py-spy profile of the API under a 150-user load put 33–43 % of all thread samples in one chain:
`Memberships.members_by_scope` → `_Reading.reached_at` → `_Reading.group` → `IAMService.get_group` →
`_find_group` → `IAMStoreSQL.get_principal`, and 45 % in `psycopg Connection.wait`.

Listing a workspace's people read, one at a time:

- each group holding a role at `${my workspaces}` (one "<W> admins" per grouped workspace: 125 on the
  measured stack), to learn whether it reaches the workspace;
- each person, to name them (`_user_id`);
- for the Role column (`roles_at`), each person's groups and attachments.

Each of those reads is a pool checkout with a pre-ping, the query, and a rollback on release: three round
trips. The engine's pool is a real `QueuePool` (5 + 10 overflow; new connections were 0.1 % of samples):
the cost was the number of reads, not connecting.

## Decision

- The `IAMStore` port gets three batch reads, implemented by every adapter (memory, and SQL for SQLite and
  PostgreSQL, in chunks of 500 ids): `get_principals(ids)`, `group_member_dates_of(group_ids)` and
  `groups_of_members(member_ids)`. Each answers, by id, what the singular read answers.
- `IIAMService` gets four batch reads: `get_groups`, `get_principals`, `list_groups_member_dates` and
  `list_memberships_of`. They answer what `get_group`, `get_principal`, `list_group_member_dates` and
  `list_memberships` answer for each id, with the same authorization: ids not found (unknown, or hidden from
  the caller) are left out, and `PermissionDeniedError` is raised for one the caller sees but may not read.
  `IAMService` makes one store read and one `filter` per batch. The port's defaults call the singular reads
  one at a time, so the NATS client stays correct without a new RPC.
- Nexus's `_Reading` prefetches what `members_by_scope` then reads: the groups attached where they can land,
  the members and joining dates of those that reach the scope, of the grouped containers' groups and of the
  level groups, the membership containers of the members of groups at `${my workspaces}`, and the people to
  name. The pass that decides who holds what is unchanged: it reads from the prefetched cache and falls back to
  the singular reads for anything not prefetched (an IAM without batch reads).
- `roles_at` reads each person's groups and attachments, and their groups' records, in three store reads.
- No per-scope cache: after batching, a list costs a fixed number of reads (13 for a workspace's members), so
  a cache and its invalidation on every IAM write are not needed yet.

## Consequences

- A workspace's member list, an org directory and the Role column cost a fixed number of store reads, whatever
  the number of people and groups. Tests count the SQL statements (`memberships_batch_test.py`) and check that
  the batched reads answer what the one-at-a-time reads answered on a non-trivial world.
- A new IAM store adapter must implement the three batch reads (the generic store contract tests them).
- The NATS IAM client answers batch reads one at a time. A batch RPC can be added if a remote caller needs it.
- The engine's IAM pool settings are unchanged (`pool_size` 5, 10 overflow, pre-ping). With fewer reads per
  request they no longer queue; running API workers out of process (step 3 of #1789) will need them sized per
  process.
