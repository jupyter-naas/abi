# Nexus features reopen their last page in the tab: one memory per workspace and feature

- **Status:** Accepted
- **Date:** 2026-12-03

## Context

Epic #1756, sub-issue #1757. Only Settings remembered where the user was: the dock's
Settings button reopens the last Settings page (`lib/settings-scope-path.ts`,
sessionStorage). Among workspace features, two kept a memory of their own, each in its
own way:

- Ontology kept its query string under `ontology-route:<workspace>`, written by the page and
  read by the rail and by the page on a bare `/ontology`.
- Apps kept the last app opened under `nexus.apps.last_open.<workspace>`; the page rewrote a
  bare `/apps` to `?open=<app>`, with a module flag to skip that rewrite after a workspace
  switch and calls to forget it on Back and "All apps".

Every other rail item opened a fixed route (`getDefaultPath`), and Files was reset to "All
Views" on purpose (`openFilesEntry()`). Leaving a feature on a page, opening another one,
then coming back always landed on the first feature's top.

The epic settled the rules: memory per browser tab (sessionStorage), keyed by workspace and
feature, cleared at sign-out; the route is kept with its query; a route the user may no
longer open falls back to the feature's default page; Files remembers too; default pages
stay today's.

## Decision

- **One helper, `lib/feature-return-path.ts`**, shaped like the Settings one:
  - `rememberFeaturePath(workspaceId, feature, route)` keeps the route, query included, under
    `nexus-feature-return-path:<workspace>:<feature>`, only when `getFeatureForWorkspacePath`
    says the route is that feature's page in that workspace. `rememberFeatureRoute(route)`
    derives both from the route.
  - `featureReturnPath(workspaceId, feature, fallback, canOpen?)` returns the kept route,
    re-checked on read (same workspace, same feature, `canOpen`), else `fallback`.
  - `featureEntryPath(defaultPath, access?)` is what entry points call with a feature's
    default page: the feature and workspace come from that path; with `access` (role and
    workspace flags) a route `isWorkspacePathAllowed` refuses falls back to the default
    page. A path that is no feature's (Home, Settings) is returned as is.
  - `forgetFeaturePaths()` at sign-out (`stores/auth.ts`, next to `forgetSettingsPaths`)
    also clears the two keys it replaces.
- **Generic by feature key.** Every feature `getFeatureForWorkspacePath` knows is remembered,
  except Settings' (`settings`, `settings.workspace`, `settings.organization`, `agents`,
  `skills`), which keep their own memory. A new feature gets the memory once it has a key
  there and a rail entry.
- **Written by the workspace shell** (`components/shell/workspace-layout.tsx`), on every
  route change, where `rememberWorkspacePath` already runs. Pages do not write it.
- **Read by the entry points** through `useFeatureEntryPath()` (the current workspace's role
  and flags, read at call time): the rail (`getDefaultPath`, and its prefetch), quick open's
  sections, and the Home desk's Chat and Files icons.
- **The rail keeps "go to the top"** on the active feature: `getHomePath` stays the feature's
  default page, used when the feature's column is already shown (Slides, Documents and
  Sheets back to their gallery, Orchestrations back to Overview). The panel title links of
  Slides, Documents and Sheets (`SECTION_HOME_HREF`) are the same deliberate "top" and are
  left as they are, as are each section's own "All …" links.
- **Ontology** reads its last route from the helper (`lastOntologyRoute`), so a bare
  `/ontology` still reopens it; its own key and writer are gone.
- **Apps** drops its page-level rewrite, its key, and the skip-after-switch flag: the route
  `?open=<app>` is the memory. Closing an app (Back, "All apps") lands on `/apps`, which
  becomes the page to reopen, as forgetting did before. A workspace switch lands on Home
  (or the target's default page), and keys are per workspace, so nothing is carried over.
- **Files** is no longer reset to All Views by the rail or the Home desk; the URL keeps its
  state, so the kept route reopens the view and folder. "All Views" in its sidebar still
  goes to the top.
- **Mobile** (S2, #1759): the bottom nav and the More sheet read the same memory through
  `useFeatureEntryPath()` (`components/shell/mobile/mobile-nav-target.ts`); the entry of the
  feature already shown goes to its top, as the bottom nav always did. The More sheet's
  Settings opens the last Settings page (`useSettingsHref({ mobile: true })`), else the
  phone's list of Settings with its level tabs. The shell writes the memory on mobile too.

## Consequences

- One rule for every feature, and one place to clear at sign-out. Adding a feature needs no
  code here.
- A new tab, or a new user, opens the default pages; a reload keeps the memory
  (sessionStorage).
- A route whose feature was turned off since falls back to the default page instead of the
  "not available" page. A route whose resource is gone (a deleted dataset, conversation or
  collection) reopens that page, which handles the missing resource as it does for any link;
  the memory does not query the API to check it.
- Routes on a slug instead of an id are kept under the slug until the workspace guard
  rewrites the URL; the next route change keeps the id's.
