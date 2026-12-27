# Sheets - AGENTS.md

## Purpose

The workbooks of a workspace: `workbook.html` and `project.json` on the branch
`sheets/<workspace>/<slug>` of the platform repository, their history, templates and Coder
runtime. Formulas and the XLSX export are the shared package's (`apps/nexus/sheets`).

## Files

| File | Role |
|---|---|
| `adapters/primary/sheets__primary_adapter__FastAPI.py` | The routes (`/api/sheets/...`) and the HTML changes they make: tabs (`/sheets/…`) |
| `../git_projects/adapters/secondary/content_saves.py` | Every write to git, shared with the agent's tools (`naas_abi/tools/sheets_tools.py`) |

## Rules

- **A write names the revision it was read at** (`base`), through `save_content`. A workbook that
  changed since answers 409 `{message, base, conflict}`; nothing is written. Decision:
  [docs/adr/20261227_nexus_office_save_conflicts.md](../../../../../../../../../../docs/adr/20261227_nexus_office_save_conflicts.md).
- **Git is authoritative.** The sidecar's copy is written after the commit, never read back.
- **Settings alone** (`project.json`) go through `update_meta`, never a plain upsert.

## Tests

```bash
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/sheets -q --no-cov
```

`*_conflicts_test.py`: two writers on one workbook, on local git and in memory.
