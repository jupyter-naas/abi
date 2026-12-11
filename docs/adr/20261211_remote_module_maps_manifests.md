# Maps manifests of remote modules, through discovery

- **Status:** Accepted
- **Date:** 2026-12-11
- **Relates to:** #1979 (a remote module's `artifacts/maps` manifests never reach Nexus).

## Context

A module ships its Maps feeds and basemaps as files: `artifacts/maps/layers/**/manifest.json`
and `artifacts/maps/basemaps/<slug>/manifest.json`. At start, Nexus reads them from every
module the engine loaded (`module_root_path`) and registers them as deployment seeds
(`services/maps/manifests.py`, `MapsSeedRegistry`). A workspace's `maps` block in the
configuration, and Maps → Access, then decide which workspace sees which feed.

A module that runs apart from the engine (an SDK worker in its own container, registered in
NATS discovery) is not among the engine's modules. Nexus never reads its folder, its feeds are
never seeds, and the start logs `config: workspace … lists Maps ids no module provides`. The
workspace's Maps shows no layer.

The first idea was to carry the manifests in the module's discovery descriptor, as its apps
are. The registry rules that out: every live registration sits in one registry snapshot,
bounded at 512 KiB (`REGISTRY_FULL`), and the NATS discovery adapter caps a payload at 512 KiB
too. A module's feeds are many (one per client, about 1 KB each) and grow. Putting them in the
descriptor would let one module's maps fail every module's registration.

## Decision

1. **The descriptor names a digest, not the manifests.** `ModuleDescriptor.maps_digest`
   (field 10) is the sha256 (hex) of the module's manifests, or empty. Discovery checks its
   form and requires replicas of one rollout to declare the same, as for apps and jobs.
2. **The instance serves its manifests.** The SDK reads `artifacts/maps` with the rules Nexus
   applies to an in-engine module (`naas_abi_sdk.maps`: feeds under `layers/**`, basemaps
   under `basemaps/*`, `_` and `.` folders skipped, a file that is not a JSON object left out
   and logged). `BaseModule.maps` may declare them instead. A module that has any answers
   `MapsManifestsRequest` on `abi.mod.<project>.<sa>.<instance>.maps.manifests`, which it
   hosts. The answer is bounded at 512 KiB of manifests, enforced when the module starts.
3. **A new discovery action opens that subject.** `discovery:GetModuleMaps` (read, on
   `module`) gives the broker reach `abi.mod.<project>.*.*.maps.manifests`. No role holds it.
   Only the first-party accounts do (the API asks), so no user or module reads another
   module's manifests.
4. **Nexus reads discovery through a port.** `services/maps/remote/` adds
   `RemoteMapsSource`, a discovery adapter, an in-memory adapter for tests and deployments
   without NATS, and a factory. The adapter lists READY instances whose descriptor names a
   digest, asks one instance (then a replica) only for a module whose digest Nexus does not
   hold, and leaves a module that does not answer for the next read.
5. **Each API process keeps its registry in step.** After the in-engine manifests,
   `_after_boot` waits at most 5 s for a first read, then reports unknown workspace Maps ids,
   then refreshes every 30 s. The registry lives in each process (`app.state`), so each
   process runs its own refresh. `register_remote_manifests` applies the in-engine rules: a
   broken manifest or a slug another module declared is reported and skipped, never fatal. A
   new digest replaces what the module registered before. A remote basemap carries no preview,
   since a preview is a file and Nexus reads no module's files over the bus.

## Consequences

- A remote module's feeds become seeds without a change to the configuration or an engine
  restart. A module started after Nexus appears within one refresh.
- Discovery's snapshot grows by 64 bytes per module, whatever the module ships.
- Nexus asks a module again only when its digest changes. A quiet platform costs one discovery
  listing per process every 30 s.
- The unknown-ids report at start reflects the first read only. A feed of a remote module that
  starts after Nexus is logged as unknown at Nexus's start, then registered at a later refresh.
- A feed slug stays one module's: an in-engine module's wins over a remote module's that came
  later, and the remote one is logged.
- Out of scope: a manifest's `storage_path` still names an object in the platform's storage.
  The module must put its GeoJSON there, as an in-engine module does.
