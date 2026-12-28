# Analytics activity from the whole EventService log

- **Status:** Accepted
- **Date:** 2026-12-21
- **Issue:** #2136 (follows #2132 / #2133, Account Usage; builds on
  `20261119_analytics_scoped_rollups.md` and `20261209_activity_permissions_bridge.md`)

## Context

The EventService log is the platform's journal: Activity (the administrator's raw
inspector) reads every type, while Analytics consumed a single one,
`AnalyticsEventRecorded` (the frontend tracker), and grouped it by the tracker's
`event_name`. On the FRV deployment that is 4.76 % of the stored records (267 of
5,609 over four days, 40 types). Sign-ins, workspace changes, uploads, agent and
model calls, IAM decisions never reached a person's Usage or an organization's
Analytics, and #2133 started copying some of them into new tracker kinds (`login`,
`logout`, `file_uploaded`, `workspace_created`...), duplicating native records.

Analytics still needs its own read models: year-long calendars, per-user and per-scope
aggregates, IAM-scoped access and interactive latency. A raw log scan per dashboard
request (Activity's summary caps at 50,000 records over 7 days) would undo the scoped
rollups ADR.

## Decision

1. **The log is the journal; Activity and Analytics are two read models of it.** One
   contract reads a stored record for both: `event_log/normalize.py`, built on
   Activity's helpers (`summary.service_of`, `label_of`, `event_workspace`). It gives
   a record's key (its stored id), type IRI, subtype (`event_name` of the tracker's
   envelope, the action an IAM record decided), readable label, service (the native
   `nexus:` namespace as `nexus`), category, outcome, publication time, attributed
   person and scope. Unknown and module types are read like the others.

2. **Attribution is the type's, never "a field named user_id".**
   - tracker envelope: its `user_id`, stamped by the ingest from the session;
     its other properties are client data and are never read (a browser cannot name a
     workspace, an organization or an actor);
   - `identity:SignIn`, `identity:SignOut`, `nexus:OpenSession`: their `user_id`, when a
     first-party account (`api`, `engine`) or that person appended them;
   - any other type: the person the call was made for (`actor_id == actor_user_id`,
     both stamped by `EventService` from the call's user). A service account's work,
     a call with no user, and an administrator's change of another account (whose
     subject is `target_user_id`) are attributed to the actor or to no one, never to
     the subject.
   Only attributed records are projected; the rest stays in Activity.

3. **Categories, not a closed list of kinds.** `interaction` (the tracker's UI facts),
   `activity` (every domain type, a module's included), `access` (IAM's
   `ActionPerformed` / `ActionDenied`) and `system` (the kernel's technical effects:
   graphs, documents, keys, caches, discovery). Outcome: `denied`, `failure`,
   `success`. A person's views default to `interaction` + `activity`; the others are a
   filter away. Counts are **records**: an IAM decision and the domain event of the same
   request are two records, and the UI never calls the count "actions".

4. **Projection** (migration 0085): `analytics_activity_events`, one row per attributed
   record (the feeds, kept 400 days), and `analytics_activity_quarters`, counts per
   quarter hour (UTC), person, workspace, organization, type, subtype and outcome (kept).
   Every real time-zone offset is a whole quarter, so every local day, week, month and
   year boundary (fractional offsets and daylight saving included) is exact, which UTC
   hours were not. The KPI, the calendar or series and the feed's total read the same
   records under the same subject, window and filter, so they are equal by
   construction (tested across ten zones, DST changes, Monday/Sunday, month and year
   turns).

5. **Consumer** (`jobs.drain_activity`): every type in `seq` order from the position
   `nexus.analytics.activity` keeps in the analytics database (`analytics_consumers`),
   with `query_stored(since_seq=...)` as Nexus's `api` account. No per-type cursor and
   no type list: a type a module adds later is read like the others. The position
   moves only after the batch is committed and never back; replays are idempotent by
   record key (`ON CONFLICT DO NOTHING RETURNING`), so a crash between read and commit,
   concurrent processes and the heal never double count. A record the database refuses
   alone is skipped and logged (as the tracker rollups do). The heal replays the last
   six hours of every type, for records committed behind a later `seq` by concurrent
   writers. A log whose `seq` restarted below the position is read again from the
   start. A record older than the rows' retention is not applied.

6. **Producers.** Native records replace the duplicate tracker kinds: the client no
   longer sends `file_uploaded`, `workspace_created`, `workspace_updated`, `invite_sent`;
   the server no longer queues `login` / `logout`. A sign-in is two facts: the identity
   service's code exchange (`identity:SignIn`) and the session Nexus opens after it,
   which Nexus may still refuse; the latter is a new typed event, `nexus:OpenSession`
   (provider, user, method; exempt from the IAM coverage gate: signing in is no
   action). The tracker keeps the UI-only facts: page views, browser sessions,
   workspace openings, searches (no query text), exports, visible errors.
   `AnalyticsEventRecorded` stays the one envelope for them.

7. **Reads.** `GET /api/auth/usage` (the authenticated person only, refused in View as)
   and `GET .../analytics/activity` (organization and workspace, the scoped analytics'
   guards and scope) take `categories`, `types` (`IRI` or `IRI|subtype`), `outcomes`,
   `limit`, `offset`, and return the count, the series or calendar, the period's facets
   (every type present, before filters) and a feed page. A feed row is a label,
   service, category, outcome, time, workspace name and, in a scope, the member's
   email; never a payload, a trace or a credential. Page views, sessions, pages and
   chat figures keep their existing read models.

## Legacy overlap policy (v1)

Tracker records of the overlapping kinds written before this change (`login`, `logout`,
`file_uploaded`, `workspace_created`, `workspace_updated`, `invite_sent`) are kept as
`interaction` records with their own label. No reliable relationship ties them to the
native record of the same fact (a different request and clock), so they are neither
removed nor matched by time; they stop being produced with this change. On FRV that is
about one day of #2133.

## History and rollout

- The consumer starts at `seq` 0: its first run is the backfill of what the log holds.
  On SQLite (FRV) that is the whole history. On the PostgreSQL adapter, the log's hot
  window (7 days by default) only: archived history is not read (`query_stored` reads
  the hot store), and the activity before it is missing. `history_since` (the oldest
  record projected) is returned and shown ("Activity recorded since …"), so the gap is
  visible. Reading the archive is follow-up work with #1261.
- The tracker rollups are untouched and still feed page views, sessions, pages and the
  overview; the activity tables are additive, so rolling back is redeploying the
  previous release (the new tables are then ignored).

## Consequences

- Account Usage counts a person's attributed records of every type; its numbers grow
  versus #2133 (which counted tracker events only).
- Activity's service facet still names native `nexus:` types `platform`; aligning it
  with `normalize.analytics_service_of` is a follow-up.
- Performance: see the PR's benchmark (`analytics/activity_benchmark.py`).
