# Documents - AGENTS.md

## Purpose

The documents of a workspace: `document.html` and `project.json` on the branch
`documents/<workspace>/<slug>` of the platform repository, their history and templates.
The verbs are in [COMMANDS.md](COMMANDS.md).

## Files

| File | Role |
|---|---|
| `adapters/primary/documents__primary_adapter__FastAPI.py` | The routes (`/api/documents/...`) and the HTML changes they make: sections (`/sections/…`), commands (`/commands`) |
| `../git_projects/adapters/secondary/content_saves.py` | Every write to git, shared with the agent's tools (`naas_abi/tools/documents_tools.py`) |

## Rules

- **A write names the revision it was read at** (`base`), through `save_content`. A document that
  changed since answers 409 `{message, base, conflict}`; nothing is written. Decision:
  [docs/adr/20261227_nexus_office_save_conflicts.md](../../../../../../../../../../docs/adr/20261227_nexus_office_save_conflicts.md).
- **Git is the only copy.** The routes and the agent's tools read and commit there. Nothing is started
  for an open document: the Coder runtime (`POST /projects/{slug}/runtime`, the sidecar's copy) is gone (#2351).
- **Settings alone** (`project.json`) go through `update_meta`, never a plain upsert.

## Tests

```bash
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/documents -q --no-cov
```

`*_conflicts_test.py`: two writers on one document, on local git and in memory.
