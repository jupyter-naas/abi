# Vector collections in workspaces

- **Status:** Accepted
- **Date:** 2026-12-02
- **Relates to:** `20261125_offer_gives_outside_resources.md` ("Datasets"), `20261201_workspace_dataset_writes.md`. Epic #1720, S1 #1721, S3 #1723.

## Context

The engine's vector store (`naas_abi_core/services/vector_store`) holds collections and their vectors, with
its own IAM catalog: `collection/<name>` (a placed container, `id_prefix`), `vector/<collection>/<id>`, and the
service itself. A collection nobody placed is the platform's; Nexus places a conversation's file index
(`chat_<conversation>`) in the conversation's workspace (`chat_index_placements.py`), and the kernel's create
rule places a new collection in the container of the call.

Nexus showed collections only in Platform Settings › Data › Vector store, to the platform admin. Epic #1720
makes Vectors a workspace feature like Datasets: a page per workspace, the same components in Platform Settings,
and an API over which both are built. It decided that workspace scoping follows Datasets, that writes are the
workspace's owners' and admins', that deleting a collection stays the platform admin's, and that a text search
needs the collection's embedding model.

What differs from datasets: a dataset namespace belongs to no workspace, while a collection may be placed in
one. So a workspace has collections of its own besides those it is offered.

## Decision

1. **Feature `vectors`.** A feature key (API `KNOWN_FEATURE_KEYS`, the `FeatureKey` of `naas_abi`), used by every
   level (`VIEWER_FEATURES`, `MEMBER_FEATURES`), introduced once into every offer that offers features
   (`feature_introductions`, `feature_vectors_offered_v1`). The web key comes with the page (S2).
2. **Nexus catalog (version 24).** `vector_collection/<name>` is a platform-level type, as `dataset` is:
   `ListVectorCollections`, `GetVectorCollection`, `ListCollectionVectors`, `SearchVectorCollection` (list and
   read, in `PLATFORM_ACCESS` for every role's platform companions), and `DeleteVectorCollection` (admin, no role's:
   the platform admin's). Writes from a workspace are `vector_collection_write/<name>`, placed in the workspace and
   `admin`: `CreateVectorCollection`, `DeleteCollectionVectors`. Every action needs the `vectors` feature in the
   workspace the request names.
3. **What workspace W shows** (`services/vectors/access.py`), of the collections the kernel lets the caller list:
   - a conversation's file index (`chat_<conversation>`) is its conversation's: shown only to the conversation's
     owner (`conversations.user_id`) and to the platform admin. Conversations are personal (`iam/catalog/chat.py`,
     `personal=True`), and the index holds the text of the conversation's files, as the chat's own retrieval
     keeps only the owner's chunks. An index whose conversation is gone is shown to the platform admin only. In
     `/api/vectors`, the same rule applies to every read and write of one collection (describe, vectors,
     search, model, vector deletes, drop), and to the VectorsAgent's tools, which call the routes (on the
     session of their own call, not on the API's pool). A `chat_` name is always a conversation index: neither a
     workspace nor Platform Settings creates a collection with one (400);
   - any other collection placed in W is W's: always shown, whatever W's offer says;
   - a collection placed in another workspace is that workspace's: never shown in W, even to a member of both;
   - any other (the platform's, an organization's) is shown unless W's offer, or its organization's, closes it.

   The placement is read from IAM's placements of `vector_store` (the collection's exact key).
4. **Offer section `OfferVectorsDeny`** (`iam/given_vectors.py`, `Offer.vectors_closed`): a Deny of the four read
   actions on `${scope}/nexus:vector_collection/<name>`, in parts past `MAX_PATTERNS`. As for datasets, IAM decides a
   collection on its platform name, so the Deny records the choice and Nexus applies it on every path (listing,
   describe, vectors, search). Settings writes it (`GET|PUT /api/workspaces/{id}/offer/vectors`, the
   organization's at `/api/organizations/{id}/offer/vectors`) as the caller; its rows are the collections the
   caller lists that are placed in no workspace. Reopening lifts a Deny of the bound: the platform admin's.
5. **Every call goes through `VectorStoreService` in the caller's call context**, so the kernel decides too: a
   collection the caller may not see is 404, a write it may not make 403 (a collection the deployment shares
   read-only). A collection created from W is created with W's container as the call's, so the kernel places it
   in W; a name taken anywhere, seen or not, is 409 (the kernel refuses to take over a collection placed
   elsewhere).
6. **Search** takes a vector, a stored vector's id ("more like this", itself left out), or a text. A text is
   embedded with the model the collection records: its vectors' `metadata.embedding_model` (and
   `embedding_dimension`), as a conversation's file index writes them. A collection that records none answers 400
   and the page offers vector and id search only. The embedder is a port of the service; production uses the chat
   domain's embeddings.
7. **Platform Settings › Data › Vector store** (S3) renders the workspace's pages with `scope="platform"` over the
   platform admin's routes `/api/vectors/admin/collections[/{name}[/vectors|/search]]` (`require_superadmin`),
   not over the generic `/api/admin/system/resources`: those routes call the same `VectorsService` as the
   workspace routes, so describe, paging, the three searches, create, vector deletes and drops have one code
   path, while the resources API has no search, no embedding model and no empty create. No workspace's offer is
   in between: every collection the kernel lets the platform admin list, with the workspace it is placed in and
   that workspace's name. A collection created there runs with no container in the call, so the kernel places it
   in none (the platform's). The generic browser stays reachable (`?browse=1`, `?in=`, `?item=`) for raw writes.

## Consequences

- A workspace's people see the collections created there, and nothing of another workspace's, without any
  setting. Each person sees only the file indexes of their own conversations; workspace owners and admins do not
  see, search or change the indexes of other people's conversations.
- The rule is Nexus's (`/api/vectors` and the VectorsAgent), not the kernel's: `VectorStoreService` still gives
  workspace roles list and read on a conversation index placed in their workspace. The PlatformServicesAgent's
  `vector_list_collections` and `vector_collection_size` show its name and size, and a direct call to the vector
  store (SDK, NATS) can read its vectors. Closing that path is the kernel's work.
- A collection with a `chat_` name that is not a conversation index (made before this rule) is shown to the
  platform admin only, as an index whose conversation is gone.
- A call that names conversation indexes does one IAM check (is the caller the platform admin?) and, when not,
  one database read for the owners of their conversations. A call that names none does neither.
- A collection of the platform reaches workspace roles only where the kernel lets it: today the platform admin,
  or a deployment grant or policy on `vector_store:collection/<name>`. There is no `shared_vector_collections`
  setting yet (datasets have `shared_dataset_namespaces`); the offer's closures matter once one exists.
- A workspace admin may delete vectors in W's own collections, never drop a collection: deleting a collection stays
  the platform admin's, in Nexus as in the engine's catalog.
- A collection created empty records no embedding model until vectors that carry `metadata.embedding_model` are
  stored in it; until then it is searched by vector or id only.
- Listing reads each shown collection's info (dimension, distance, size): one kernel call per collection.
- Platform Settings reads each collection's placement once per call (one IAM read) and the workspaces' names once
  per listing (one database read); without the database the Placement falls back to the workspace's id.

## Amendment (2026-12-09, #1926)

`vectors` is no longer a Viewer's by default: the Member level uses it, the Viewer level does not
(`levels.VIEWER_FEATURES` is apps only). Decision 1 reads "used by the Member level".

## Amendment (2026-12-09, #1935): given, not open by default

Decision 3 showed every collection placed in no workspace unless an offer closed it (a viewer grant on
`vector_collection/*` at Nexus's level), and decision 4 let an offer only close. Now:

- **What workspace W shows**: a collection placed in W, always (decided in W on `vector_collection/-`: the
  workspace's own, its feature, the caller's membership and level); one placed in another workspace, never; any
  other (the platform's, an organization's) **where W's offer gives it** and neither W nor its organization closes
  it. A collection made after the deploy is shown nowhere until it is given or created in a workspace.
- **Catalog version 27.** The default `vector_collection/*` viewer grant goes; `PLATFORM_ACCESS` keeps
  `vector_collection/-`. The routes' guards of describe, vectors and search decide the workspace on `-`; the route
  then decides the collection (`access.require_shown`).
- **Section `GivenVectors`** (`iam/given_vectors.py`, `Offer.vectors`): an Allow of the four read actions on
  `abi:nexus:vector_collection/<name>`, and its kernel half `GivenVectorData`, the vector store's reads on
  `abi:vector_store:collection/<name>` and `abi:vector_store:vector/<name>/*`: given to W's people while they belong
  to W, within their level. Only who holds a collection gives it (the platform admin); a workspace admin takes it
  back. Settings › Vectors on a workspace's own page gives and takes back (`"gives": true`); an organization's page
  still closes only.
- **Migration** (`given_data_v1`, with the datasets'): each workspace is given the collections placed in no
  workspace that every member listed at the kernel, less those closed in W or above; then W's closures that say
  nothing (of a collection not given) go. As the Consequences above say, a platform collection reached workspace
  roles only where the kernel let it, so for most deployments nothing is given and nothing changes.

