# The policy a workspace's Features and Access pages set is picked atop each page

- **Status:** Accepted
- **Date:** 2026-12-11
- **Supersedes:** decision 1 of `20261127_policy_picked_in_settings_column.md` (the picker in the Settings column). Its decisions 2 to 4 stand.

## Context

Since `20261127_policy_picked_in_settings_column`, a workspace's Settings column held one Policy picker (a search dropdown under Access › Features and inside its folded Features sub-group), while the organization's and the platform's pages show a "Policy" dropdown atop the page, under its header. The same choice looked and sat differently from one level to the next, and the column's picker was hidden whenever the Features sub-group was folded (#1910).

## Decision

1. **The Policy dropdown sits atop each page that sets the policy**, under the page's header and before its notices and search, as on the organization's and the platform's pages (`PolicyPicker`, the design kit's select): Access › Features, Core Services and Modules draw their own (`onPolicyChange`); the pages under Features that read the policy (Agents, Apps, Datasets, Files, Models, Orchestrations, Search, Vectors; Graphs and Ontologies, which say they are the workspace's own under another policy) draw `WorkspacePolicyPicker` (`components/settings/settings-policy-picker.tsx`), which lists the workspace's policies as `/feature-access` answers them. "<W> access" is first and picked by default. Skills and Maps, which read no policy (their links only carry it), have none. The Settings column has no picker any more.
2. **The URL stays the choice** (`?policy=`; none: "<W> access"). Picking another policy opens the same page on it, its other parameters kept (`withPolicySearch`). Deep links and a page's own links (`usePolicyHref`) are unchanged.
3. **One choice for every one of those pages.** The column's links to them carry the policy of the page open, and the column remembers the policy last picked in each workspace (`usePolicyChoiceStore`, in memory) while another page is open (Users, General), so the next of those pages opens on it. A page that sets the policy, opened without `?policy=`, is on "<W> access", and so is the column after it: the URL wins wherever it says one.

## Consequences

- Every level shows the policy edited in the same place and with the same control.
- A page's unsaved drafts are dropped when another policy is picked (it opens afresh on it), as with the column's picker; Access › Features still refuses the switch while it has unsaved changes.
- The remembered choice lives in memory only: a reload starts on the URL's policy, or on "<W> access".
