# A workspace's ontologies: imported whole, maintained term by term

- **Status:** Accepted
- **Date:** 2026-12-22
- **Amends:** `20261202_ontology_created_as_named_graph.md` (its Consequences: deleting and renaming were not offered).
- **Issue:** #2199 (epic #2198)

## Context

A workspace could create an ontology and add classes and object properties to it (#1718). It could not maintain one:

- `POST /api/ontology/import` parsed a file and stored nothing; the import page kept its history in the browser.
- A term could not be changed or deleted once added.
- `DELETE /api/ontology/{item_id}` answered `{"success": true}` and recorded a "deleted" activity for any id, without changing anything.
- A created ontology could not be renamed or deleted.

A file brought in from elsewhere (BFO, CCO, a partner's model) holds restrictions, unions, lists and axiom annotations: blank nodes. The Oxigraph (HTTP) and Jena adapters of the triple store drop blank nodes on insert and on remove.

## Decision

1. **An import is saved whole, at the IRI the file declares.** The file must declare exactly one `owl:Ontology` named by an http(s) IRI, outside the graphs' namespace (`<namespace>graph/`). Its triples go to the named graph at that IRI, unchanged; its registry entry takes the title (`dcterms:title`, `dc:title`, else `rdfs:label`), the description, and the file's name (`dcterms:source`, `CreatedOntologyData.source_file`). It is given to its workspace as a created ontology is (`ontology/sharing.share_new_ontology`).
2. **Refused before anything is saved.** Formats `.ttl`, `.owl`, `.rdf`, `.nt`, `.n3`, `.jsonld` (the extension names the format; an `.owl` in Turtle is read as Turtle), at most 10 MB (`ONTOLOGY_IMPORT_MAX_BYTES`), parsed in a child process with a time limit (`rdf_upload`). A format or a declaration that does not fit: 400. A file that does not parse: 400 with what failed. Too large: 413. An IRI a registry entry, any non-empty named graph or a module ontology holds: 409, nothing overwritten. `GET /api/ontology/import/limits` says the formats and the size, shown before a file is chosen.
3. **Blank nodes are stored skolemized** (RDF 1.1, section 3.5): `https://ontology.naas.ai/.well-known/genid/nexus/<id>` in the store, a blank node again (label `<id>`) in what `OntologyGraphs.graph` returns. Every adapter keeps and removes such IRIs. An import gives each blank node a fresh label first, so two files never share one. This is the triple-store adapter's (`ontology_graphs_triple_store.py`); the service and the routes never see a skolem IRI.
4. **One write port for content: `OntologyGraphs.change(iri, removed, added)`.** The service works out each change on the ontology's graph (`ontology_edit.py`, pure) and writes it once. A change with nothing in it writes nothing, records no activity and leaves the dates alone.
5. **A change touches what it names, and nothing else.**
   - A label or a definition: the value the dictionary shows (English or untagged first) is replaced, keeping its language; other values stay. A definition is `skos:definition`, else the `rdfs:comment` shown; an empty one removes it.
   - Parents (`rdfs:subClassOf`, `rdfs:subPropertyOf`), a property's domain and range: the named values (IRIs) become those given; anonymous ones (a restriction as superclass, a union as range) stay.
   - Deleting a term removes every axiom naming it, as an ontology editor does: its own triples, the triples naming it (as object or predicate), and each anonymous structure holding it, whole, from the triple of the named term that holds the structure (a restriction, a union and its list, an `owl:Axiom` annotation). `GET /api/ontology/terms/references` lists the terms it takes something from before the person confirms.
   - The header: an ontology made in Nexus has Nexus's header, so a change updates its `dcterms:modified`; an imported one's header is its author's and stays as it was. The registry says when each changed (`touch`).
   - Renaming changes the registry entry and the header's title where it has one (`dcterms:title`, `dc:title`), else its `rdfs:label`. The name and the IRI never change.
6. **Deleting an ontology takes its access back first.** `FeatureAccessService.withdraw_ontology` takes its IRI out of every workspace's offer (`OfferOntologies`, `OfferOntologiesOrg`), as `api`, audited as the caller's; then the registry entry and the named graph go. A failure leaves a working ontology that can be deleted again.
7. **Who.** Only the workspace that made or imported an ontology changes it; a module's, or one given to read, answers 409; one the workspace does not read, 404. New IAM actions, `write` (members): `UpdateOntologyEntity` (a term changed), `UpdateOntology` (renamed), `DeleteOntology`; `DeleteOntologyEntity` now guards the term deletion. Catalog version 29. The old `DELETE /api/ontology/{item_id}` and the in-memory items behind it are removed.

8. **The registry survives the platform's rebuild.** `NexusPlatformPipeline` rebuilds the Nexus graph whenever its signature changes, and the signature names every named graph, so creating or importing an ontology changed it; the next API start removed every `nexus:Ontology` entry (the content stayed, the catalog lost it). The rebuild keeps them, as it keeps graph ownership (`_remove_generated_catalog`). Nor does it register an ontology's graph as a knowledge graph any more (its subject is the ontology's entry, and the label it gave the graph became a second label of the entry); what an earlier rebuild registered is taken back (`_untangle_workspace_ontologies`).

## Consequences

- An imported ontology reaches the catalog, the dictionary, the overview and the exports through the same loaders as a created one; its export is the same graph as its file (prefixes aside).
- Restrictions and unions of an imported file survive on every triple store, not only the embedded Oxigraph the tests use.
- A term declared in several ontologies is changed in the one of this workspace the caller may change; a value it gets from another ontology stays there.
- A term or ontology deletion is final until the version history (#2200, S2) keeps earlier states.
- Changing the IRI of an ontology or a term, and logical consistency checks before saving, are not offered.
- An ontology made in Nexus whose entry a restart removed before this fix is given back at the next start (`ontology.restore`, one API process): its content still has the header Nexus wrote (`dcterms:creator`, `dcterms:created`), and its workspace is the one whose offer gives it (`FeatureAccessService.ontology_holders`); given to several, the one its creator is a member of. No single workspace: it is left out and said in the log, never guessed. An imported ontology is never taken for a lost one (its header is its author's).
- Tests: `pipelines/NexusPlatformPipeline_test.py` (the entries kept), `services/ontology/ontology_maintain_test.py` (service and routes, denied access), `ontology_query_input_test.py` (parsing), `apps/web/src/lib/ontology-edit.test.ts`.
