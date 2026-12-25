# An ontology created in a workspace: a named graph, given at creation

- **Status:** Accepted
- **Date:** 2026-12-02
- **Amends:** `20261202_graph_shared_with_organization.md` (the same Access section, for ontologies).
- **Issue:** #1718 (epic #1714)
- **Amended by:** `20261222_ontology_import_and_maintenance.md` (import, term changes, renaming and deleting, #2199).

## Context

Until now every ontology was a module's file: on disk or, for a remote module, in the schema graph. Nexus lists them, reads them and downloads them, and never changes them. A workspace's offer names the ones it reads (`OfferOntologies`, by ref), and IAM decides `UseOntology` / `GetOntology` on each.

Epic #1714 asks that a workspace create its own ontology:

- an IRI `<namespace><Name>`, with `Graph` reserved;
- a duplicate refused;
- given at creation like a graph;
- classes and properties added to it;
- saved into the workspace drive as `<Name>.ttl`.

## Decision

1. **The triple store is the only source of truth.** A created ontology is a named graph at its IRI, headed by an `owl:Ontology` (`rdfs:label`, `dcterms:description`, `dcterms:creator`, `dcterms:created`, then `dcterms:modified`). Its classes (`<iri>/<PascalName>`) and object properties (`<iri>/<camelName>`) are added to the same graph.
2. **Two ports, two triple-store adapters** (`ontology/port.py`, wired by `ontology/factory.py`):
   - `OntologyRegistry`: one entry per created ontology (name, IRI, label, description, owner workspace, creator, created, updated). Today it is a `nexus:Ontology` record in the Nexus graph. It lists them, looks one up by IRI or name, and refuses a duplicate.
   - `OntologyGraphs`: the content, one named graph each.

   The service and the routes know only the ports. A derived read model (#1737) wraps the registry in the factory and projects each write after it succeeds. An in-memory registry serves tests and local runs.
3. **Read and written by Nexus (`api`).** The kernel never places these graphs in a workspace, so the Knowledge graph pages do not list them as graphs. Who reads one is Nexus's ontology IAM: the workspace's offer names its IRI as a ref (`OfferOntologies`), and `UseOntology` / `GetOntology` decide within each level. Who changes one: a member of the creating workspace with `CreateOntologyEntity`.
4. **Names.** The name is PascalCase (`ontology_iri.ontology_name`). `Graph` and a name with no letter first are refused with 400. An IRI already held by a registry entry, by any non-empty named graph, or by a module ontology's `owl:Ontology` is refused with 409.
5. **Given at creation, to read.** `POST /api/ontology/ontologies` takes `access` (the graph form's targets, decided by `workspaces/access_targets.authorize_targets` for the `ontologies` kind).
   - The creating workspace always gets the IRI in `OfferOntologies`.
   - Another workspace the caller administers gets it there too.
   - The organization (for its admins) gets it through a new offer section, `OfferOntologiesOrg`, written into every workspace of the organization. A workspace made later inherits it (`container_defaults.organization_ontologies`).
   - A target asking for `write` answers 422: only the creating workspace edits it.
6. **Grants are written as `api`, after Nexus decided them.** Nobody holds a new ontology's ref yet, so IAM's "grant only what you hold" would refuse even the creating workspace's admin. Nexus decides first (`CreateOntologyEntity` in the workspace, `UpdateResourceAccess` / `UpdateOrganization` per target), then `FeatureAccessService.give_ontology` / `share_ontology_with_organization` write the offers, audited. If one fails, the grants already written are taken back, and the registry entry and the graph are discarded.
   - **Opened in the organization first (#2295).** An organization's "<O> access" bounds what its workspaces offer, and one made since `ontologies_offer` (a copy of "Default organization access") allows no ontology file. An IRI written only in a workspace's offer was therefore closed to everyone but the platform administrators. Giving a created ontology to a workspace, or sharing it with an organization, now adds that IRI, and only that IRI, to the organization's access (`container_defaults.open_ontologies`, through `widen_offer`), as a configured seed widens its organization (`widen_configured_orgs`). Module files stay as each organization chose. The start move `created_ontologies_bound` (`created_ontologies_bound_v1`, once) does the same for the ontologies given before.
   - **A moved workspace keeps them (#2295).** When a workspace moves to another organization, the created ontologies it reads (`OfferOntologies`) are opened in the new organization's access instead of being trimmed (`workspace_move.offer_cut.created_ontologies`). A failed move closes them again there. The ontologies shared with the old organization (`OfferOntologiesOrg`) stay bounded as before.
7. **Module ontologies stay read-only.** `/entity` and `/relationship` take the target ontology's IRI. A module's ontology, or one given here to read, answers 409. One the workspace cannot read answers 404. A missing ontology is refused.
8. **Turtle.** Download (`/export`) serializes the named graph as `<Name>.ttl`. "Save to drive" (`POST /api/ontology/ontologies/drive`) writes the same bytes at the root of the workspace drive through the Files service, under Files' rule (`PutFile` on `workspace/<Name>.ttl`), replacing a file of that name.

## Consequences

- Created ontologies reach the dictionary, imports resolution and the overview through the same loaders as files. An IRI path (`://`, not a remote id) is read from the store, never fetched from the web nor resolved as a disk path.
- A workspace whose access policy is not yet an allow-list (legacy) has no offer to name the ontology. Creating one there fails with an IAM "not found" error until its policy is migrated.
- An organization's access lists the created ontologies given in its workspaces by IRI. Taking a grant back or deleting the ontology leaves the IRI there: it opens nothing that its workspaces do not also offer.
- Deleting or renaming a created ontology is offered since #2199 (`20261222_ontology_import_and_maintenance.md`). Taking a share back from a page is not offered yet. The service can take a grant back (`take_ontology`, `shared=False`).
- The registry reads the Nexus graph on each listing. #1737 moves lists and KPIs to a read model behind its own port.
