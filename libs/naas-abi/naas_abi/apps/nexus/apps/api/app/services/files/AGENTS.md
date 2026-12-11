# Files domain - AGENTS.md

## Purpose

The file system Nexus shows, over the engine's object storage, through views: Workspace Files, My Files,
Organization Files (decided at the organization), Platform Files and System Files (decided at the platform).
`/api/files` lists, reads, writes, renames, deletes, uploads, archives (zip), extracts archives and previews
office documents as PDF. Who may do what is IAM's (`../iam/AGENTS.md`, the `file`, `my_file`, `platform_file` and
`system_file` types of `catalog/files.py`).

## Files

| File | Role |
|---|---|
| `service.py` | `FilesService`: paths, listing, read and write, `tree` (a folder and everything below it), rename, delete, archive, extraction, previews |
| `office_conversion.py` | The LibreOffice child process of a preview: its own environment, profile, session, limits and no network |
| `placement.py` | The IAM placement of each drive (`ensure_workspace_drive_placed`, `ensure_organization_drive_placed`) |
| `drives/` | Each drive's root and set-up (`utils/drive_roots.py`, the manifests, the legacy layout move) |
| `adapters/primary/files__primary_adapter__FastAPI.py` | `/api/files`: every route resolves its view and path to a `_Target` (`_authorize_target`), then acts |
| `adapters/primary/files__primary_adapter__iam_test.py` | The router over a real IAM: who reaches which view, folder and file |

## Rules

- **A path is decided where it lands.** A route resolves the view (`scope`) and the path to a storage key under
  the view's root, then asks IAM `_ACTIONS[op][scope]` on `(head, *segments below the root)` in the view's
  container. A storage path of another workspace, organization or person never lands in theirs.
- **System files are read-only over HTTP**: any segment starting with `.` (`_reject_system_path`). Server code
  that owns them (folder markers, manifests, logos, the home wallpaper) goes through `FilesService` directly.
- **Work as `api` for no user** only to move a legacy layout once the caller was authorized.

## Decision: an operation on a folder authorizes everything it reaches (#904, B2, B4)

A Deny on a folder (`finance`, `finance/*`) was enforced only on requests naming a path in it: the archive of its
parent zipped it, renaming the parent moved it out of the Deny's reach, deleting the parent removed it, and an
upload was decided on the folder (`finance`), not on the file it writes (`finance/up.txt`). Deleting the empty
path deleted a whole drive, its system files (`.settings`, `.home`, `.manifest.json`) included.

Decision:

- **Archive**: the zip holds what browsing the folder shows: each file (`FilesService.tree`) the caller may
  `read`, in folders they may all `list` (IAM's `filter`, as a request naming each would be decided).
  The streamed archive keeps this: the readable files go to `FilesService.plan_folder_archive(files=...)`,
  with `usage_limits.archive_max_bytes` as a lower byte limit.
- **Prepared archive** (`POST /archives`, built later in the background): it holds every file below the
  folder, so the caller must be able to read all of them (`_authorize_whole_folder`), asked again at the
  download; else 403, and the direct download (which leaves the hidden files out) is the way.
- **Rename**: the caller must see everything moved (`list` on each folder, `read` on each file, **the target
  included**: renaming a file you may not read would move it where you can), may delete each entry where it is,
  and may write each where it lands (`FileTree.moved_to`); else 403 and nothing moves.
- **Delete**: `delete` on the target, as before, and for everything below it `list`/`read` and `delete`: what a
  policy hides below a folder is not deleted through it. A single file stays decided by `delete` alone.
- **Upload**: decided on `path/filename`, the file it writes. The folder is resolved first (in Workspace
  Files, as before: no workspace and no folder is a 400), then the file name added, so a name is never read
  as a path's `<workspace>/` segment.
- **A drive's root** (the empty path, or the view's root as a storage path) is never deleted or renamed: 400, for
  everyone, the platform admin included. The system files all live at a drive's root, so this keeps them; a
  dot-entry below a folder (an extracted archive's `.git`) is the user's and moves or goes with its folder.

Consequences:

- One IAM `filter` call per action over the listed entries (the archive's file cap bounds it); folders are
  listed once per operation.
- A policy that grants `Put`/`Delete` on a folder without `Get` no longer lets its holder rename a file there
  (they cannot read what they would move); deleting a single file still works.

## Decision: the office converter has no network (#904, Bn8)

LibreOffice parses user bytes with every import filter: a document can name remote images, templates or WebDAV
locations. The converter runs in a network namespace of its own (`unshare -rn`, only a loopback) where the host
lets an unprivileged process make one; everywhere, its profile sets a manual proxy and its environment every
`*_proxy` variable to `127.0.0.1:9`, where nothing listens, and link updates stay off. `NEXUS_OFFICE_CONVERTER_WRAPPER`
replaces the namespace with the deployment's own isolation (another container, a sandbox).

Consequences:

- Docker's default seccomp profile refuses user namespaces: in the shipped image the proxy settings are what
  holds, and the API logs a warning once. A deployment that needs more sets the wrapper.
- A document's remote content is never rendered in a preview.

## Decision: archives and Workspace Files are bounded in bytes (#904, Bn12)

A folder archive was bounded in files only (`max_archive_files`), and nothing bounded what a workspace's files
held: a member could fill the disk, or have the API zip gigabytes into a temporary file.

Decision:

- **Archive**: the sizes of the files it would hold are added up before anything is read; past
  `usage_limits.archive_max_bytes` the route answers 413. The zip is built whole (in an anonymous temporary
  file, off the event loop) before the response starts, so a file that grew meanwhile is a 413 too, never a
  200 that breaks off.
- **Quota**: a write to Workspace Files (create, upload, update, extract) that would take the drive past
  `usage_limits.workspace_storage_bytes` is refused (`StorageQuotaExceededError`, 413). What the drive holds is
  walked (`FilesService.total_bytes`) at most once a minute per drive and process (`storage_quota.py`), and what
  the process writes meanwhile is added. The walk runs off the event loop. Writing over a file is charged only
  what it adds (`max(0, new - old)`). An extraction is charged its members' declared sizes once it is planned
  and before anything is written (`extract_archive(before_write=...)`): a zip member is never read past its
  declared size and a tar member's is exact, so that is what it writes.
- My Files, Organization Files and Platform Files have no quota here: their writers are the person (bounded by
  the upload cap) or the organization's and platform's admins.

Consequences:

- The quota can be passed by what several processes write within one window: it bounds disk filling, it does
  not account storage. A drive past its quota still reads, renames and deletes.
- Walking a large drive costs one listing and one stat a file, once a minute at most and only on writes.
- Tests: `adapters/primary/files__primary_adapter__quota_test.py`.

## Tests

```bash
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/files
```
