# Announcements - AGENTS.md

## Purpose

An administrator writes a message; Nexus shows it in a banner at the top of its pages (#2366), to the people of
the place it was written at: the platform (everyone signed in), an organization, or a workspace. It has a type
(`info`, `warning`, `critical`), a title, an optional message (Markdown, of which the web shows bold, italics and
links), an optional start and a required end.

## Files

| File | Role |
|---|---|
| `port.py` | The records (`Place`, `Content`, `Announcement`), `AnnouncementsStorePort` (the rows), `AudiencePort` (who belongs to a place) |
| `service.py` | `AnnouncementsService`: the settings page (`list`, `create`, `edit`, `publish`, `withdraw`, `delete`), the banner (`current`, `close`) |
| `adapters/primary/announcements__primary_adapter__FastAPI.py` | The routes below, their guards and events |
| `adapters/secondary/sql.py` | The store on `announcements` and `announcement_closings` (migration `0093_announcements.sql`) |
| `adapters/secondary/iam_audience.py` | The audience as IAM decides it: a workspace's people may `ListWorkspaceMembers` (so not the External viewers of a portal); an organization's may `GetOrganization`, or are the people of one of its workspaces (somebody invited to a workspace alone holds nothing at the organization) |
| `adapters/secondary/memory.py` | The store of the tests |

## Routes

| Route | Who |
|---|---|
| `GET /api/announcements/current?workspace_id=&organization_id=` | Anyone signed in: what is on for that page, of the places they belong to, without those they closed. The most severe first, then the platform's, the organization's and the workspace's, then the most recent |
| `POST /api/announcements/{id}/close` (`{revision}`) | Whoever sees it, for themselves; a critical one: 422 |
| `/api/platform/announcements` | `ManagePlatformAnnouncements` (no role's: the platform admin) |
| `/api/organizations/{organization_id}/announcements` | `ManageOrganizationAnnouncements` (admin) |
| `/api/workspaces/{workspace_id}/announcements` | `ManageWorkspaceAnnouncements` (admin) |

Each of the last three: `GET`, `POST`, then on `/{id}` `PUT`, `DELETE`, `POST …/publish` and `POST …/withdraw`. An
announcement of another place answers 404.

## Rules

- **Three states are kept, five are shown.** `draft`, `published` and `withdrawn` are stored; `scheduled`, `live` and
  `ended` follow from the dates at each read (`Announcement.phase`), so nothing runs when one starts or ends.
- **A closing holds a revision.** Another type, title or message after the publication, or a new publication, raises
  the announcement's revision: it shows again to whoever closed the previous one. New dates alone do not.
- **What was published stays in the list**: withdrawn, never deleted. Only a draft is deleted.
- **In a view** (`services/view_as`) the banner is the viewed person's, of the viewed workspace; closing is a write,
  which a view refuses.
- Datetimes are naive UTC in the database and carry their zone in the API.

## The web

`apps/web/src/components/announcements/` (the banner, in the root layout; the settings page, one for the three
levels) and `lib/announcements.ts` (the API client). The banner reads `current` every 45 seconds while the tab is
visible, and on the return to it. Its height is part of `--top-banners-height` (`globals.css`, "Banners"), which
whatever is as tall as the window takes off its own.

## Tests

`service_test.py` (rules, on the memory store), `adapters/secondary/sql_test.py`,
`adapters/primary/announcements__primary_adapter__FastAPI_test.py` (who writes and who sees, on a real IAM, with an
outsider of the organization and of the workspace).

```bash
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/announcements --import-mode=importlib
```
