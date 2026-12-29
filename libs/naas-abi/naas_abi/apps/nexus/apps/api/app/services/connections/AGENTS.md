# Connections: a person's tables in Excel and Power BI

## Purpose

A dataset's Export menu gives an address, a user name and a password; Excel and Power BI read the table there and
are current at each refresh (#2371). Decision: [docs/adr/20261229_nexus_connections.md](/docs/adr/20261229_nexus_connections.md).

## Files

| File | What it holds |
|---|---|
| `service.py` | `ConnectionService`: list, connect, new password, delete. A connection is an IAM personal key; nothing is stored here |
| `port.py` | `TableSource` and what it takes and gives: columns, a page of rows, a filter tree, the errors |
| `odata/` | `options.py` (query options, the page token), `filter.py` (`$filter`), `documents.py` (service document, `$metadata`, rows as a stream). Knows no dataset |
| `adapters/secondary/datasets.py` | `DatasetSource`: a dataset as a `TableSource`, one snapshot, pages by row id |
| `adapters/primary/connections__primary_adapter__FastAPI.py` | `GET|POST /api/iam/connections`, `POST .../{id}/password`, `DELETE .../{id}`: session only |
| `adapters/primary/odata__primary_adapter__FastAPI.py` | The feed: `GET /api/odata/datasets/{workspace}/{namespace}/{table}`, `/$metadata`, `/{table}`, `/{table}/$count` |

## Rules

- The password opens its table's feed and nothing else (`auth/credentials.py`, kind `connection`). HTTP Basic is read
  under `/api/odata/` only. It is shown once and never logged or put in a URL.
- IAM decides at every read; no role check in the routes. Every refusal is the same 401, and refused passwords are
  counted per address and connection.
- A dataset key's limit is written beside the checks it answers (`datasets/access.py`, `read_scope`): change both together.
- A next page of a table made again with other columns, or of a version no longer kept, is a 410.
- An option the feed does not support is an error (400, 501), never ignored.
- Every column type has its line in `odata/documents.py`; a new dataset type needs one, and a test.
- Links use the public address (`public_api_host`), never the request's host.

## Tests

```bash
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/connections --import-mode=importlib --no-cov -q
```

## Adding a source (graph views, sheets)

Implement `TableSource`, give it its own path under `/api/odata/`, a `resource` and a `scope` that read that one thing,
and reuse `odata/` as it is. `service.py` and the two routers know datasets only (`DatasetTable`): the second source is
where that name becomes one kind among others.
