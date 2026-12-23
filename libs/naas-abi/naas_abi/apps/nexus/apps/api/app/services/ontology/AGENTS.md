# Ontology service (Nexus) - AGENTS.md

## Purpose

The Ontology pages of a workspace: the ontologies it reads (modules' files, remote modules' texts, and the ones
made or imported in a workspace), their dictionary, overview and exports, and the maintenance of a workspace's own:
create (#1718), import, change and delete terms, rename and delete (#2199). Who reads an ontology is the workspace's
offer (`OfferOntologies`, `OfferOntologiesOrg`) and IAM (`UseOntology`, `GetOntology`); who changes one is a member
of the workspace that made or imported it.

Decisions: `docs/adr/20261202_ontology_created_as_named_graph.md` (created ontologies, a named graph each, given at
creation) and `docs/adr/20261222_ontology_import_and_maintenance.md` (import saved whole, blank nodes skolemized,
term changes and deletions, deleting an ontology). The catalog of in-engine and remote files is described in the
Nexus `AGENTS.md`, "Ontology catalog".

## Files

| File | Role |
|---|---|
| `port.py` | `OntologyRegistry` (one entry per ontology of a workspace: `list`, `get`, `get_by_name`, `exists`, `add`, `touch`, `update`, `remove`) and `OntologyGraphs` (its content: `has_content`, `graph`, `write_header`, `change`, `drop`) |
| `factory.py` | The triple-store ports; the read model's projecting registry |
| `service.py` | `OntologyService`: the catalog, dictionary and overview reads; `create_ontology`, `import_ontology`, `add_class`, `add_object_property`, `update_term`, `term_references`, `delete_term`, `update_ontology`, `delete_ontology`, `export_ontology` |
| `ontology_edit.py` | Pure: the triples a change removes and adds (`set_text`, `set_links`, `axioms_of`), a term's kind and label |
| `ontology__schema.py` | Domain data (`CreatedOntologyData`, `ImportedOntologyData`, `TermReferenceData`) and errors, each with its HTTP status |
| `sharing.py` | `share_new_ontology` (a new or imported ontology given to its workspace and the form's targets), `withdraw_ontology` (taken from every workspace before a deletion) |
| `ontology_access.py`, `ontology_source.py`, `ontology_imports.py`, `ontology_dictionary.py`, `dictionary_cache.py` | Access, remote ids, imports resolution, the dictionary and its cache |
| `adapters/primary/ontology__primary_adapter__FastAPI.py` | The `/api/ontology` routes |
| `adapters/secondary/ontology_graphs_triple_store.py` | Content in the engine's triple store, blank nodes skolemized |
| `adapters/secondary/ontology_registry_triple_store.py` | The registry as `nexus:Ontology` entries of the Nexus graph |
| `adapters/secondary/ontology_registry_memory.py`, `ontology_registry_projecting.py` | In memory (tests); the read model told after each write (#1737) |

## Maintaining a workspace's ontology (#2199)

| Route | IAM | What |
|---|---|---|
| `GET /import/limits` | `ListOntologies` | The formats and the size an import accepts |
| `POST /import` (multipart `file`) | `ImportOntology` | Saved at the IRI of its one `owl:Ontology`, given to the workspace; 400, 409, 413 save nothing |
| `PATCH /terms` | `UpdateOntologyEntity` | A term's label, definition, parents, a property's domain and range (`changed` says whether anything did) |
| `GET /terms/references` | `GetOntology` | The terms a deletion takes something from |
| `DELETE /terms` | `DeleteOntologyEntity` | The term and every axiom naming it; 404 for one the ontology does not declare |
| `PATCH /ontologies?ontology=` | `UpdateOntology` | Label and description (entry and header) |
| `DELETE /ontologies?ontology=` | `DeleteOntology` | Access taken back from every workspace, then entry and content |

Every change goes through `OntologyService._change`: nothing to write is no write, no activity, no new date. A
module's ontology, or one given to the workspace to read, answers 409 (`_editable`); one it does not read, 404.

- **Blank nodes**: stored as `SKOLEM_BASE` IRIs, blank nodes again when read (`graph`), so a blank node read can be
  removed. Never compare a stored IRI with `SKOLEM_BASE` outside the triple-store adapter.
- **Lost entries** (#2199): before #2199 a platform rebuild removed the registry entries. At start, one API
  process (`main._restore_lost_ontologies`, claimed as `ontology.restore`) gives them back
  (`sharing.restore_lost_ontologies`): the headers Nexus wrote (`OntologyGraphs.nexus_headers`) with no entry,
  each to the one workspace whose offer gives it (its creator's, when given to several); else left out and logged.
- **Headers**: an ontology made in Nexus (`source_file` None) has its `dcterms:modified` updated by each change; an
  imported one's header is never touched but by a rename.

## The platform ontology (#2234)

Every workspace reads `abi:PlatformOntology`, read only, whatever its offer. `list_ontology_files` adds it to every scope (`with_platform_ontology`), `_load_ontology_graph` reads it as the whole platform (its import closure, `_platform_imports`), and `load_catalog_import_graph(extra=...)` resolves its imports outside the catalog as one shared graph. Details: [Nexus AGENTS.md](../../../../../AGENTS.md), "The platform ontology"; decision: [20261223_platform_ontology.md](../../../../../../../../../../docs/adr/20261223_platform_ontology.md).

## Tests

```bash
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/ontology -q
```

`ontology_create_test.py` holds the world (a real IAM, the embedded Oxigraph, the real offers) that
`ontology_maintain_test.py` reuses: import, term changes and deletions, renames, deletions with the access given,
and a denied-access test for each route.
