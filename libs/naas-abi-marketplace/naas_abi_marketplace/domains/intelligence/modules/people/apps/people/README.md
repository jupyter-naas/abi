# People Search

A people directory: Google-style search, a profile page per person. Everything
it shows comes from the people knowledge graph, and everything it looks like
comes from `config.yaml`.

```
person + experience  ->  graph (ontology-backed)  ->  datasets  ->  app
   pipelines/            graphs/demo/*.ttl           dataset        web/
                                                     service
```

## Run it

```bash
cd libs/naas-abi-marketplace/naas_abi_marketplace/domains/intelligence/modules/people
make people            # rebuild the graph and the datasets, then serve
make app-people   # serve what is already exported
PORT=4000 make app-people
```

Then open <http://localhost:3001/>. On WSL, if `localhost` does not answer from
Windows, use the IP from `hostname -I`.

Inside Nexus the same app is served from the manifest (`html:web/index.html`)
and its API is mounted by this module, so nothing needs to be rebuilt to embed
it.

## Rebuild the datasets

```bash
make people-datasets                       # demo graph -> dataset service
python -m naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.export_people_from_graph \
    --graph /path/to/your.ttl \
    --catalog sqlite:storage/datasets.sqlite --data-path storage/datasets/
```

The exporter runs the competency queries in
`ontologies/queries/PeopleSparqlQueries.ttl` and writes nine tables. It
refuses to publish an email address or a phone number anywhere in the text.

Contact details have one way through. A source states them on the person
(`person.email`, `person.phone`, `person.linkedin_url`). The pipeline writes them
as the `abi:email_address`, `abi:telephone_number` and
`abi:linkedin_url` data properties of `abi:Person`. The exporter puts them
in the `email`, `phone` and `linkedin_url` columns of `people`, checked for
shape, and only when `privacy.publish_contact_details` is true; otherwise those
columns are left empty. The profile header shows each one that a person has,
under `profile.contact`. They are never searchable, never a facet and never a
fact.

`linkedin_url` is the person's own LinkedIn page. `linkedin_profile_url` is the
page their profile was *read from*, shown under Sources, and can be any site.

| Table | One row per |
|---|---|
| `people` | person, plus the folded `search_text` the search matches on |
| `people_experience` | role, grouped by employer with `group_seq` |
| `people_education` | course of study |
| `people_skills` | person and skill |
| `people_certifications` | certification or licence |
| `people_languages` | language a person works in |
| `people_recommendations` | recommendation written about them |
| `people_interests` | interest |
| `people_sources` | source the profile was built from |

## Make it yours

Everything below is `config.yaml`. Nothing here needs a code change.

| Section | What it controls |
|---|---|
| `brand` | Name, description, the letter used when no logo is set, **and the logo and favicon files** (named relative to `web/assets/`) |
| `theme.css_variables` | Every colour, font and width, applied to `:root`; plus optional chrome — page surface, a fixed-height topbar with a logo/name divider, logo sizes, a card top edge (listed at the top of `web/css/app.css`; unset, each keeps the default look) |
| `app.pages` | Which of the three pages exist, their labels, URL segments and order |
| `search` | Which fields are searchable and how heavily they weight, the facet field and its label, snippet length, autocomplete threshold, page size, the example queries on the home page |
| `profile.facts` | The row under the name on a profile |
| `profile.contact` | Email, phone and LinkedIn links under the place line, in this order |
| `profile.sections` | Which sections appear, in what order, under what title, and what each says when it is empty |
| `data` | The dataset namespace and the table names to read; `registry_namespace` to name each graph's dataset yourself (below) |
| `privacy` | What the exporter refuses to publish, and `publish_contact_details` |

**Your own logo and favicon:** drop the files in `web/assets/`, then name them:

```yaml
brand:
  mark: "F"                          # used when no logo file is set
  logo_src: "assets/my-logo.svg"     # .svg, .png, .ico …
  favicon_src: "assets/my-icon.png"
```

Both are optional. With neither, the app draws `brand.mark` in `--accent`, so it
never ships someone else's logo by accident. A path that does not resolve is a
startup error, not a broken image. The catalog tile is separate: that comes from
`icon_emoji` / `avatar_url` in `manifest.json`, so change both together.

**A different population:** point `data.tables` at your own tables, keeping the
columns in `datasets.py`. `make people-datasets` is one way to fill them; any
writer that produces those columns works.

**Naming each graph's dataset:** with `backend: workspace_dataset`, a people
graph's rows live in a namespace of their own, `<data.namespace>__<graph>` by
default (`people__ws_1fe2cd925ef1_people`). To give them readable names, set
`data.registry_namespace` and pass a name to the writer:

```python
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.graph_datasets import (
    GraphNamespace,
    materialize_graph,
)

materialize_graph(service, config, iri, graph, name=GraphNamespace(
    graph=iri, namespace="people_acme", label="Acme",
    description="People of the Acme account"))
```

The name, label and description are recorded in the table `graph_namespaces`
of the registry namespace (one row per graph: `graph`, `namespace`, `label`,
`description`, `previous`, its earlier chosen names, and `pending`, the name
a writer is writing it to before the switch), and the app reads the graph's
dataset from there. A registry written before a column existed is upgraded
with its rows kept. A graph with no row keeps the default name.

A chosen name is a lower-case SQL identifier outside the default names
(`<data.namespace>` and `<data.namespace>__*`), not the registry, not another
graph's, and not a namespace already holding tables. A write whose
registry switch failed leaves the name promised (`pending`) to its graph:
running the same write or rename again finishes it, and no other graph takes
or drops that name meanwhile.

The guards check the registry, then write: not atomic across processes. They
assume one writer per graph at a time, and no two writers choosing the same
new name at once.

`rename_graph_namespace` moves an existing dataset to its chosen name from the
rows already written: copy, row counts checked, then the registry is switched.
`drop_namespace` removes a graph's previous dataset; anything else (a live
default-named dataset, `data.namespace`) needs `force=True`.

**Renames must not overlap syncs of the same graph.** A rename aborts with
`NamespaceChangedError` if the old dataset was written during the copy (run it
again), but a sync landing after the switch still writes the old name, and
dropping the old dataset under a running sync or reader loses that write or
read. Pause the graph's syncs while renaming, and drop on a later run.

The registry lists every graph's name and description: keep its namespace out
of what workspaces are given.

## A second directory, on the same app

A client does not fork this folder. They make one of their own holding a
`config.yaml`, a `web/index.html` and a `web/assets/` — nothing else — and mount
this app from their module:

```python
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.api.mount import mount_people_app

class ABIModule(BaseModule):
    dependencies = ModuleDependencies(modules=[], services=[DatasetService])

    def api(self, app):
        mount_people_app(app, prefix="/api/their-people", config_path=HERE / "config.yaml")
```

`mount_people_app` adds the routes **and** serves this package's `web/` at
`<prefix>/web`. Their `index.html` names both:

```html
<meta name="people-api-base" content="/api/their-people" />
<link rel="stylesheet" href="/api/their-people/web/css/app.css" />
<script type="module" src="/api/their-people/web/js/shell.js"></script>
```

Their own files stay relative (`assets/logo.svg`), so they resolve against
their page in both the dev server and Nexus.

Inside Nexus the page is a bundled app. Nexus opens it sandboxed on the API's
origin, at `/app-module/<grant>/<module>/<app>/web/index.html?workspace=<id>`:
the page has no session and reads nothing of the window that frames it. It
takes its workspace from `?workspace=` and sends its grant (the path segment
after `/app-module/`) as `Authorization: Bearer` to its API (`web/lib/nexus.js`).
Nexus accepts that grant, as the user, only on the `/api/` paths the app's
`manifest.json` declares in `api_paths` (`["/api/people"]` here). An instance
mounted under another prefix (`/api/their-people`) declares that prefix in its
own manifest, and its page names it in `<meta name="people-api-base">` or in
`data-people-api-base` on `<html>`; `web/lib/config.js` reads it, and `apiUrl()`
moves URLs the data states under the declared prefix (portraits) onto it.

Everything per-instance is resolved against the folder holding the config: brand
files, `data.graph.file`, and `data.portrait_prefix`. Run one locally with

```bash
PEOPLE_APP_CONFIG=/path/to/their/config.yaml PEOPLE_API_PREFIX=/api/their-people \
  python -m naas_abi_marketplace.domains.intelligence.modules.people.apps.people.api.dev_server
```

and export into it with `--config`.

What configuration **cannot** do is invent a page or a profile section. Those are
renderers, registered in `web/lib/registry.js` and `config_loader.py`. Adding one
means adding it to both, in the same change.

## Resume and graph views

A profile opens as a resume. The switch at its top right turns it into a graph:
the person graph page in `graph_page/` (the 7-bucket canvas: occurrents and
continuants, a zone per BFO bucket), opened on that person. The personnel
cockpit embeds the same page; it lives here because nothing in it is HR.

- **Data, live.** `GET <prefix>/people/<slug>/graph` runs the people working,
  skills and studying queries (`scripts/graph_view.py`) against this instance's graph file
  (`data.graph.file`) with `?person` bound to the profile's person. The result
  is complete and takes well under a second, even on a large directory. It is
  cached until the graph file changes.
- **Scripts.** `graph_page/` is mounted under `<prefix>/graph-page/`, and the
  profile imports `GraphPage.js` from there
  with `syncUrl: false`, so the page leaves this app's address bar alone.
- **Styles.** `graph_page/graph-page.css` holds the rules the page renders with.
  `GET <prefix>/graph-view.css` serves them scoped under `.profile-graph`.
- **Settings.** Graph defaults (2D/3D, distance, parameters) come from
  `graph_page/graph.yaml`; BFO colours from this app's `theme.bfo_buckets`.

The graph shows one person. To look at someone else, open their profile.

## Search views

Results have two tabs, **People** (the ranked list, paged) and **Connections**,
and a **List / Network** toggle in the top right corner of the tabs that draws
the current tab either way. The toggle and the tabs keep the search, the facet
and the person (`#/search?q=&facet=&view=&display=&person=`, read by
`web/lib/results-state.js`). An old `view=network` link opens the People tab as
a network. The People list starts loading its network in the background (a
spinner on the toggle until it is ready).

Each result shows how many people it is connected to, below its description,
as a link to the Connections tab for that person. The Connections tab is empty
until a person is the input of the search: the `person` in the URL, or the one
result whose name is the query. It then lists their connections (name,
organization, position, connection date), or draws only that person and their
connections. Counts, list and network read the `connections` dataset table
only (`scripts/connections_payload.py`, `GET <prefix>/people/<slug>/connections`
and `/connections/network`); no request reads a graph.

The connections table holds both directions of every act of connection
(`find_connections`), and is united across datasets rather than taken from the
one that lists the person. Graphs under `data.graph.supplementary_suffixes`
(a user's LinkedIn graph) are read after the others, so a person they share
with a people graph is listed from the people graph.

An instance that mounts its own `linkedin/owners` and `linkedin/imports` routes
can switch on `imports.linkedin` for an "Import LinkedIn data" button on the
home page and the topbar (`web/components/LinkedInImport.js`).

## Search speed

A directory held in memory (`MemoryPeopleStore`, what a workspace reads) is
searched through a word index (`scripts/search_index.py`): each person's
searchable words are folded once, when the store is first searched, and a
query reads only the words its tokens start. Ranking, facets and paging run on
arrays; only the page shown becomes result rows. A query takes a few
milliseconds at 13,600 people (it took 200-320 ms scanning everyone).

Building the index takes about half a second at that size, once per store: after
a worker starts, after a sync, after a curation change. It runs in the
background, and until it is there search scans as before, so no request waits
for it. A directory read through SQL (`DatasetService`) is still scanned.
`scripts/search_index_test.py` holds the index and the scan side by side:
same results, same order, same facets, page for page.

## Names and duplicates (curation)

A LinkedIn import states the name the export gives each connection as
`linkedin:profile_name`; the person's `rdfs:label` starts as that name. In a
workspace directory (`workspace_dataset` or `workspace_graphs`), a viewer who
may write one of the workspace's people graphs (not merely their own LinkedIn
graph) sees two more actions on a profile:

- **Edit name**: the label the person is shown under. The LinkedIn name stays
  shown under it, and both stay searchable. `PUT <prefix>/people/<slug>/label`
  (`{"label": ""}` goes back to the source's name).
- **Merge a duplicate…**: pick the other record, compare both side by side
  (`GET <prefix>/people/<slug>/merge-preview?other=`), choose which one stays and
  the name it is shown under, then `POST <prefix>/people/<slug>/merge`
  (`{"other", "label", "profile_name"}`). Search lists one person; the other
  record's profile link opens the one kept; sections are united without
  repeats and connections re-pointed without a connection to oneself.
  Repeating a merge answers `already_merged`.

These decisions are not written into the imported graphs, which the next
import replaces. They live in the workspace's curation graph
(`http://ontology.naas.ai/graph/<workspace_id>/<namespace>/curation`, or
`data.curation_graph`) as `abi:display_label`, `abi:mergedInto` / `owl:sameAs`
and one `prov:Activity` per change (who, when), and `scripts/curation.py`
applies them over the tables when a workspace's directory is read. Another
workspace is not affected.

An import keeps a merge: pass `curation.read_import_redirects(store, config,
workspace_id)` as the pipeline's `merged_people` and the person kept is
written instead of the duplicate. Graphs imported before `linkedin:profile_name`
existed get it from `scripts/backfill_profile_names.py --graph <iri> [--apply]`
(dry run by default; labels are left alone), then a sync of their datasets.

The People network is the same graph page focused on the search instead of a
person (`ontologies/modules/SearchOntology.ttl`): the query at the centre, one
search match per place its words were found, and what matched - an act of
working by its organization, client, job title or mission, an act of studying,
a skill, the profile summary, or the person by name - leading on to the person.
`GET <prefix>/search/network?q=&facet=` (`scripts/network_payload.py`) draws the
top 30 results with the same bound queries as the profile graph, opens three
hops out (query, match, act, person), and links each person to their profile.

Each person leads on to their current organization (with its logo), and the
rings are cut into one sector per organization (`graph.ring_cluster_class`), so
who the search found at each organization is drawn together. People are ranked
by search hits, highest first, in the list and the network.

`data.graph.file` may list several TTL files; they are read as one graph.

## Files

```
people/
├── config.yaml              # the retargeting surface
├── config_loader.py         # validates it, and decides what the browser sees
├── datasets.py              # the nine table schemas and how they are read
├── text.py                  # folding, shared by the exporter and search
├── search_payload.py        # candidates from SQL, ranked and summarised
├── profile_payload.py       # one person, assembled into sections
├── scripts/                 # graph -> datasets
├── api/                     # routes, dataset service resolution, dev server
└── web/                     # the page: vanilla ES modules, no build step
    └── assets/              # logo, favicon, demo portraits
```

## Demo data

The eight people in the demo are fictional (`data/demo/person/*/index.json`).
Some of them have no recommendations, no languages or no certifications, on
purpose: the profile page has to show that a section is empty as clearly as it
shows a full one, and a demo where everyone is complete never proves it.

The portraits in `web/assets/portraits/` are abstract marks, not photographs. A
fictional person has no face, and inventing one would be inventing a person.
