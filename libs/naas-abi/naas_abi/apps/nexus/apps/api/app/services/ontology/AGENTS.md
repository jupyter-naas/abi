# Ontology domain - AGENTS.md

## Purpose

`/api/ontology`: the ontologies a workspace reads (in-engine and remote, `service.py`, `ontology_source.py`), their
dictionary and files, imports, exports, and the icons a workspace shows for its classes, properties, individuals
and files (`ontology_icons.py`), which never change an OWL declaration. The catalog side is in the Nexus
`AGENTS.md` ("Ontology catalog: in-engine and remote ontologies").

## Files

| File | Role |
|---|---|
| `service.py` | `OntologyService`: catalog, dictionary, files, imports, exports |
| `ontology_icons.py` | `OntologyIconsService`: the icon of each target, per workspace; which values an icon may be |
| `object_images.py` | Images uploaded for icons, in the workspace's drive (recognised by their bytes, a quota) |
| `adapters/primary/ontology__primary_adapter__FastAPI.py` | Routes; the icon routes are at the end (`/icons`, `/icons/upload`, `/icons/images/{name}`) |
| `adapters/secondary/ontology_icons_postgres.py` | The icons table |

## Decision: icon images live in the workspace's drive, served to the workspace (#904, B5)

An uploaded icon image was written to the API's local disk (`uploads/object-images/`) and served by the public
`/uploads` mount: any member could fill the disk (the whole body was read before the 5 MB check, and nothing
bounded how many) and host any file publicly under a `.png` name.

Decision:

- `POST /icons/upload` (`UpdateIcons`) reads the file in chunks and stops past 5 MB (413), keeps it only when its
  bytes are a PNG, JPEG, GIF, WEBP, AVIF or SVG (`sniff_image`; the file name decides nothing), and stores it at
  `naas_abi/workspace-drive/<workspace>/.settings/icons/<sha-256 prefix>.<ext>`: the same image again takes no
  more room. A workspace keeps at most `usage_limits.icon_images_per_workspace` images (429 past it).
- `GET /icons/images/{name}?workspace_id=` (`ListIcons`) serves them to the workspace's people only, with
  `nosniff` and a sandboxing CSP (an SVG runs no script).
- The store is the server's own system files (`.settings/`): the route authorizes the caller on the icon
  action, then reads and writes it as the API (`as_service_account("api")`).
- An icon value may be that URL (`ICON_IMAGE_URL`), as it may be a `/uploads/...` path saved before.

Consequences:

- Images uploaded before stay on the API's disk and keep their `/uploads/object-images/...` URL; nothing is
  written there any more.
- An image no icon names any more is not deleted: the quota bounds what is kept.
- Tests: `object_images_test.py`, `adapters/primary/ontology__icon_images_test.py`,
  `ontology_icons_test.py::test_an_uploaded_icon_image_url_is_a_valid_icon`.

## Tests

```bash
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/ontology
```
