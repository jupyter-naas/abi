# A dataset read from Excel and Power BI: an OData feed, one password per table

- **Status:** Accepted
- **Date:** 2026-12-29
- **Relates to:** issue #2371.

## Context

The Export menu of a dataset gives a file, which is old the next day. People who work in Excel or Power BI want
the table itself, current at each refresh, without a script or an add-in. Both tools read a web address through
Power Query, with a user name and a password. That password ends up in workbooks and in the credential store of
each computer, so it must open very little.

## Decision

1. **OData v4, read-only.** Excel and Power BI both read it natively, with column types, paging and filters.
   A CSV address has no types and no pages; the database's own protocol would open a port and every table.
2. **One password per person and table, and it is an IAM key.** A connection is a personal key of the audience
   `abi:delegated:connection`, bound to the feed's address (`resource`) and narrowed to reading that table
   (`scope`). IAM already keeps such keys hashed, a year at most, revocable, with their last use: Nexus stores
   nothing, and there is no migration. The audience is not one a kernel service accepts from outside.
3. **It opens the feed only.** `/api/odata/` takes this kind of credential and no other, and no other route takes
   it. The middleware reads HTTP Basic there and nowhere else. Every read asks IAM again, so losing access,
   deleting, regenerating and expiry apply at the next read. Every refusal is the same 401.
4. **A refresh reads one version.** The first page fixes the table's snapshot, and `@odata.nextLink` carries it with
   the last row read. Pages of 20,000 rows go by row id, not by offset, so a table that changes during a refresh
   arrives whole. The link also carries the shape of the columns: a table made again with others
   answers 410, as does a snapshot that maintenance removed. Refresh again.
5. **A row needs a key.** OData wants one and a dataset may have none, so the feed adds `_row`, the row's own number.
6. **What Power Query pushes down is answered or refused.** `$select`, `$filter`, `$orderby`, `$top`, `$skip` and
   `$count` work; Power Query sends filters and sorts even when a feed says it has none. Anything else is an
   error with its name, never an option ignored.
7. **The feed does not know datasets.** `connections/port.py` and `odata/` take columns and rows
   (`TableSource`), for graph views and sheets later.

No dependency was added: the Python OData server libraries are unmaintained or tied to an ORM, and the part
used here is small.

## Consequences

- The address must be the API's public one: set `public_api_host` (`NEXUS_API_URL`).
- Power Query keeps a password per address level, the site by default. Two connected tables need the longest
  address chosen in the sign-in window; the dialog says so.
- Signing out everywhere leaves connections working, as it does API keys: delete them in My account › Connections.
- Sorting in the feed (`$orderby`) sorts the table again at each page: slow on a large one.
- Excel shows 15 significant digits: longer integers and decimals lose the rest in a cell.
- The scheduled refresh of the Power BI service needs the API reachable from the internet, with a certificate it
  trusts; otherwise it needs a gateway. Not checked yet.
- A column named `rowid` hides the row's number: that table cannot be connected.
- Lists and JSON arrive as text, and cannot be filtered or sorted in the feed.
