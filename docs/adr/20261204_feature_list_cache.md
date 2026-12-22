# Nexus feature lists: one stale-while-revalidate cache, prefetched on rail hover

- **Status:** Accepted
- **Date:** 2026-12-04
- **Relates to:** `20261203_feature_return_path.md` (S1, each feature reopens where it was left).
  Epic #1756, S3 #1760.

## Context

Nexus features kept their lists in zustand singletons that read the API again on every page mount: the
Apps page and its panel each asked `GET /api/apps/` (twice per visit, no dedupe), the Office galleries and
their sidebar trees read `GET /api/{kind}/projects` on every navigation, the Code panel and five Code pages
each read the repositories, Datasets counted every namespace's rows again on each visit. Coming back to a
feature always showed a spinner. A few stores had their own short caches (search's minute-long list cache,
kept across sign-outs; the Files views kept once per session; Tasks loaded once per workspace and never
refreshed).

`lib/resource-cache.ts` already offered what a list needs, and was used only by Settings reads: memory only,
scoped to the session (API, user, provider, View as), LRU and size bounds, a TTL per resource, one request
for callers at the same time, a refusal kept 15 s at most, every answer dropped after an IAM change, and the
answers a successful change concerns dropped after any `authFetch` that is not a read
(`invalidateResourcesAfter`, each resource's `invalidatedBy`).

The rail prefetched each section's code (route and panel) at mount, including the route remembered in the
tab, which moves as the user works in a feature and was stale by the time of the click. It prefetched no data.

## Decision

**One pattern for feature lists**, `lib/feature-list-cache.ts` on top of `lib/resource-cache.ts`,
stale-while-revalidate:

1. A page or panel shows the list held for its workspace at once (`peekList`, built on the new
   `peekResource`): fresh or old, no spinner. `loading` means "nothing to show yet", never "refreshing".
2. Within the list's TTL it asks nothing. Past it, it reads again in the background (`readList`, i.e.
   `readResource`: callers at the same time share one request) and swaps the answer in. While a read
   replaces an answer, the old one stays on offer, so a page mounted meanwhile still shows it.
3. A successful change through `authFetch` drops the lists its path concerns (`invalidatedBy`). A change
   made elsewhere (Abi's tools in the chat) drops them where its event is dispatched.
4. Every key holds the workspace id: no list crosses workspaces. A store switching workspace shows the
   list held for the new one, or nothing, never the previous one's.
5. A session change (sign-out, View as, another user) drops every answer, as before, and the stores reset
   what they derived (`onResourceSessionChange`). An IAM change drops every answer; a store keeps showing
   its list and reads it again on the next visit.

The resource cache keeps up to 128 answers (was 64): Settings' answers plus a workspace's or two worth of
feature lists. The 4 MiB and 1 MiB-per-answer bounds are unchanged.

### What moved, and what stayed

| Feature | Resources | Callers |
|---|---|---|
| Apps | `apps-list` | apps store: Home, Apps page and panel (they had their own requests), quick open, search, Settings › Apps |
| Datasets | `datasets-list`, `dataset-rows` (per namespace) | datasets store: page, sidebar, table page, search |
| Vectors | `vector-collections` | vectors store: page, sidebar, search |
| Files | `file-views` | views store: Files page and sidebar |
| Slides, Documents, Sheets | `{kind}-projects`, `{kind}-templates` | gallery pages, sidebar trees, search |
| Code | `code-repos` | code store: panel and repositories page; branches page; a repository's own pages read with `force` |
| Marketplace | `marketplace-modules`, `marketplace-config` | Marketplace page |
| Tasks | `tasks-settings`, `tasks-iterations`, `tasks-members`, `tasks-all`, `tasks-feed` | tasks store: page, settings, sidebar |

Left as they are:

- **The Files listing** (`GET /api/files/?path=…`): paginated and keyed by much more than the workspace
  (view, folder, page, sort, search, hidden files), aborted when superseded, with a fallback to the
  workspace root. Its first visit is the views (All Views), which moved.
- **A Code repository's own pages** read the repositories live (`force`): a push from a sandbox changes a
  repository's `empty` and default branch without going through this tab. Callers at the same time (the
  layout and the page) still share one request, and the answer refreshes the list.
- **Chat, Maps, Ontology, Graph, Search topics, Orchestrations** are not lists of this kind (streams,
  polling, SPARQL with their own caches) and keep their caching.

### TTLs

Written once, in `FEATURE_LIST_TTL_MS` (`lib/feature-list-cache.ts`), with the reason for each:

| List | TTL | Why |
|---|---|---|
| Apps | 2 min | Changed by the Marketplace and app settings (both invalidate); a remote catalog sits behind the read |
| Datasets tables | 1 min | Orchestrations, pipelines and agents write tables outside the page |
| Dataset row counts | 1 min | Each count reads every table of a namespace, the costliest read of the page |
| Vector collections | 1 min | Agents upsert vectors outside the page |
| Files views | 5 min | They follow IAM, and an IAM change drops every answer anyway |
| Office items | 30 s | Abi creates and renames items from the chat |
| Office templates | 10 min | They ship with the deployment |
| Code repositories | 2 min | Created and deleted from Code (invalidated); a push does not change the list |
| Marketplace | 5 min | Installs go through `/api/modules` (invalidated) |
| Tasks, iterations, feed | 1 min | Other members edit them; this tab's changes apply in place |
| Tasks settings, members | 5 min | Edited rarely, from settings (invalidated) |

A refusal (401, 403, 404) is never kept longer than `RESOURCE_DENIED_TTL_MS` (15 s), whatever the TTL.

### Invalidation

| Change (successful, through `authFetch`) | Drops |
|---|---|
| Any IAM change (`changesPermissions`: offer, members, roles, IAM admin, Reload) | everything |
| Under `/api/modules` (install, configuration) | apps, Marketplace modules and configuration |
| Under `/api/apps`, except the token calls of an open app (`sso-token`, `remote-grant`, `access-token`) | apps |
| Under `/api/datasets` (create, upload, drop), not `…/query` | tables and row counts |
| Under `/api/vectors` (create, drop, delete vectors, set the model), not `…/search` | collections |
| Under `/api/files/views` | Files views |
| Under `/api/{kind}/projects` (create, rename, archive, save, apply a template, slide edits), not `…/runtime` | that kind's items |
| Abi's write from the chat (`dispatchSlidesDeckUpdated`, `dispatchDocumentUpdated`, `dispatchSheetsWorkbookUpdated`) | that kind's items |
| `POST /api/coding-environments/repos`, `PUT /api/coding-environments/default-repo` | repositories |
| Under `/api/tasks` (tasks, comments, iterations, carry-over) | tasks and feed |
| `/api/tasks/settings` | settings and iterations |
| `/api/workspaces/{id}/members` | assignable members (an IAM change too) |

The API path carries no workspace (it is in the query), so a change drops a resource's lists for every
workspace: conservative, never stale.

### Prefetch on rail hover

`lib/feature-list-prefetch.ts` names each section's reads (the ones its default page makes,
`perf/scenario.json`). The rail warms them:

- when the pointer **rests** on an item for 150 ms (`createHoverIntent`): a pointer crossing the rail reads
  nothing; entering another item or leaving disarms the timer;
- at once on keyboard **focus** and on **click** (the read then runs alongside the route's code);
- only for an item the rail shows, and only with the rail's feature flag for it: a feature the caller may
  not open is never asked for;
- never before the session is confirmed (nothing would be kept), never for a list fresh or in flight; a
  failure is left to the page.

Route prefetching changes too: at mount the rail prefetches each section's **top** route (stable) and its
panel; hover, focus and click prefetch the exact route remembered in the tab, read at that moment.

## Consequences

- A return to a feature shows its list at once; within the TTL it costs the API nothing. Going back and forth
  between features no longer repeats each page's reads, which is what the 150-user measurement (S4) weighs.
- A list can be up to its TTL old when shown, then refreshes in place. Changes made in this tab are never
  stale (invalidated); changes made by others or by agents appear within the TTL, or at once where an event
  says so (Abi's Office writes, the Tasks agent).
- Tasks now picks up other members' changes on a later visit (past the TTL), where it used to keep the first
  load of the session; only the parts that are old or were dropped are read again.
- Stores keep their public API; `fetchX` gains an optional `{ force }` (Refresh). `loading` no longer flashes
  during a background read (Datasets exposes `refreshing` for its Refresh entry).
- Search's own minute-long list cache, kept across sign-outs, no longer holds the Office, Datasets and Vectors
  lists: search reads the pages' answers.
- New feature lists follow the same steps: a policy with `defineWorkspaceList` and a TTL in
  `FEATURE_LIST_TTL_MS` with its reason, `peekList` to show at once, `readList` to refresh, an entry in
  `feature-list-prefetch.ts`, and tests for the second visit, the background refresh, each mutation, the
  session change and workspace isolation (`lib/feature-list-cache.testkit.ts`).
