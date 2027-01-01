# Sheets and Documents: a save lands on the revision it was made from

- **Status:** Accepted
- **Date:** 2026-12-27
- **Issues:** #1301
- **Builds on:** `20261223_nexus_slides_write_path.md` (D2, the conditional commit of source
  control and the 409 this follows), `20261222_workspace_code_repo_projects.md`

## Context

A workbook and a document are one HTML file on a git branch, mirrored to the Coder sidecar
when one runs. Saves were unconditional: two people, or a person and the agent, who opened the
same version both saved, and the second erased the first without a word. A rename wrote
`project.json` in the same way. Slides already refuses this since #2206.

## Decision

- **D1: reads give a revision, saves name it.** `commit_sha` of the read (the branch's commit)
  comes back as `base`. A save whose content changed since answers 409
  `{message, base, conflict: true}`, the shape Slides uses; `base` is the revision saved now.
  `base` is required on `PUT …/workbook` and `PUT …/document`, optional on the changes the
  server makes itself (tabs, sections, commands, template), which else start from the version
  they read.
- **D2: the conflict is on the content.** When the branch moved but the content is what it was
  at `base` (a rename, an archive), the save lands on the new head and keeps those settings.
- **D3: one commit, then the mirror.** The content and `project.json` go in one conditional
  commit (`expected_head`); the sidecar's copy is written only after it. A refused save changes
  neither. A write of settings alone is made on the head it read, and tried again if it lost a
  race, so it cannot restore older content. *Amended (#2351):* there is no mirror any more:
  Documents and Sheets have no Coder runtime, and git is the only copy.
- **D4: git is what is read.** Documents read the sidecar's copy first, which has no revision.
  They now read git, as Sheets did. A save that git refuses is an error, no longer a success
  written to the sidecar alone.
- **D5: agents carry the revision.** `read_sheets_workbook` and `read_document` return
  `revision`, required by `write_sheets_workbook` and `write_document`. A section write
  requires it too, and checks the sections it replaces only. Bounded edits (cells,
  commands, a replaced passage) read and save inside one call. A refusal says to read again.
- **D6: the editor keeps the draft.** Slides reloads the deck on a conflict. Here the draft
  stays on screen, saving stops, and a notice offers the two versions: load the latest, or save
  mine over it (the replaced one stays in the history). When nothing is unsaved, the editor
  reloads and says so, as Slides does.

The code is `git_projects/adapters/secondary/content_saves.py`, shared by the routes and the
tools, and `lib/office-revision.ts` in the web app.

## Rejected

- **Merging the two versions**: out of scope; two edited HTML files have no safe automatic merge.
- **Moving Sheets and Documents onto `ProjectRepositoryPort` now**: a larger change (repository,
  legacy paths, sidecar) that the fix does not need.
- **A lock in Nexus**: it does not hold across API replicas, and the agents write from elsewhere.

## Consequences

- An API client that saves without `base` gets 422.
- A page open during the deployment has no revision: its save is refused (422) until reloaded.
- Editing the sidecar's file by hand no longer shows in Documents; the next save replaces it
  (until #2351, which removed the sidecar's copy).
- A save reads one more file when the branch moved since `base`.
