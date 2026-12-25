# Nexus Slides render check: level 3 on every save, sealed headless Chromium, SHACL render shapes

- **Status:** Accepted
- **Date:** 2026-12-23 (amended the same day, #2201 follow-up: Chromium as its own user, D3;
  the capacities store in object storage, D7; #2281: the API container's seccomp profile, D9)
- **Issues:** epic #2201, #2205 (this check); #2206 calls it from the single write path
- **Builds on:** `20261222_nexus_slides_deck_contract.md` (D4: three levels, one report),
  `20261222_nexus_slides_base_layouts.md` (D3: one sealed render, D4: capacities measured in Chromium)

## Context

A deck can pass the schema (level 1) and the structure shapes (level 2) and still break once
drawn: a long word, a font fallback, a picture too small for its box, a deploy's layout that
puts a box over the footer. The epic decided that the render is measured on **every save**, that
the check is **blocking** (a failing save is rejected with the report), that text over capacity is
**refused, never shrunk**, and that slides are 16:9 at 1280×720. The content comes from people and
agents, and the server renders it, so the render must reach nothing.

## Decision

### D1: what is measured, and the rules

`render_check.js` runs once over the rendered deck (`render.py`) and returns facts, no threshold.
`render_check.py` turns them into a measurement graph and the SHACL render shapes decide.

| Rule | Measured on | Limit |
|---|---|---|
| `overflow` | every `data-fit` box (slot, agenda row, tab, structured item, field): how far its text reaches past its top or bottom, `scrollHeight - clientHeight` included | 0.5 px |
| `clipped` | the same boxes: past a side, `scrollWidth - clientWidth` included (a word, a figure or a tab label wider than its box) | 0.5 px |
| `font-floor` | the smallest computed font size of the text a box holds itself (chrome excluded: the footer may sit under the floor), in pt (px × 0.75) | the theme's `type_scale.floor_pt` |
| `outside` | each slot's area (each item of a structured slot) against the body area `chrome.BODY` (x 48–1232, y 40–664); a backdrop picture is exempt | 0.5 px |
| `overlap` | each pair of areas, slots, items and chrome pieces (footer, tab bar, logo, section number): the smaller side of their intersection | 0.5 px |
| `image-resolution` | each picture of a slot (`.el-picture img`, vector pictures and logos aside): its pixels per CSS px it is shown at, along its more enlarged side | 1.0 |
| `footer` | a slide whose layout has a footer (its role, the confidentiality mention, the logo): the footer is displayed inside the slide | shown |

An inner fit box counts in its outer box by its own box: a field that overflows is reported once,
as the field (`slide s5, slot steps, item 1: field text: …`). A tab's violation is reported once,
on its section divider and the slot its label comes from (`tab_label`, else the title). Every
violation is in the #2202 format with `level: "render"`, the measured value as `actual` and the
limit, and a message that says what to do:
`slide s4, slot body: text overflows its box by 18 px; shorten it or pick a roomier layout`.

**Picture resolution at 1.0.** 1280×720 CSS px is the slide's own size, the PPTX's and the PDF's
page (13.333 × 7.5 in at 96 dpi). Under one pixel per CSS px a picture is enlarged on the slide
itself and blurs in every export. Above it is a matter of taste (a 1080p projector shows the slide
at 1.5×), not a reason to refuse a save.

### D2: shapes on the existing SHACL port

The facts become RDF: one `pres:BoxMeasurement`, `AreaMeasurement`, `OverlapMeasurement`,
`PictureMeasurement` or `FooterMeasurement` per fact, each `cco:is_a_measurement_of` its slide
(`pres:RenderMeasurement` is a CCO measurement information content entity, in the presentation
ontology). The render shapes (`generated/render_shapes.ttl`, written by `generate`) are SHACL Core:
`sh:maxInclusive`, `sh:minInclusive`, `sh:hasValue`, and `sh:lessThanOrEquals` between the theme's
floor and the measured size, both values of the graph, so one file serves every theme. They run on
the same `ShaclEnginePort` (pyshacl) as the structure check: no second engine.

### D3: sealed rendering

- **Browser:** launched with Chromium's sandbox, none of the process's environment but what it
  needs (`browser.ENV_KEYS`), a dead proxy (`127.0.0.1:9`, loopback included) and no background
  networking.
- **Context:** fresh per check, scripts off (`java_script_enabled=False`; Playwright's evaluation
  still runs), service workers blocked, no downloads.
- **Requests:** every one is aborted but the document itself, served by the route at
  `https://slides.invalid/deck.html` (never `file://`, never the server's origin) with a
  Content-Security-Policy that allows inline styles and `data:` pictures and fonts only. A
  navigation away (a meta refresh, a frame) is answered with 204, so the page stays put.
- **Proof:** `tests/sealed_render_test.py` shows a document that tries 31 ways to reach a canary
  server (pictures, `srcset`, stylesheets, `@import`, `@font-face`, CSS `url()` and `image-set()`,
  prefetch, preload, modulepreload, frames, objects, media, SVG, a base URL, a meta refresh,
  scripts, fetch, XHR, WebSocket, beacons, a form) and a file: unsealed, the server is asked for
  all of them; sealed, for none, no script runs and no file is read. A deck whose values carry
  URLs (pictures through a careless resolver, links) reaches nothing either.

**The sandbox, and root.** Chromium cannot sandbox as root, and the repository's Docker stack
runs the Nexus API as root. The API stays root (nothing changes for volumes or deployments); its
browser does not:

- The image (`.deploy/docker/images/Dockerfile`, which the root `docker-compose.yml` builds for
  `abi stack start`) creates a system user `chromium` (no home, no login, its own group) and
  installs `slides-chromium` at `/usr/local/bin/slides-chromium`, with the headless shell linked
  as `/usr/local/bin/chrome-headless-shell` (found as `chrome-headless-shell`, or
  `headless_shell` as Playwright named it before its Chrome for Testing builds, 1.49 for one;
  the build fails, saying so, when there is not exactly one). The script has one copy, in
  the naas-abi package (`naas_abi/apps/nexus/slides/slides-chromium`, `browser.AS_USER_SOURCE`),
  so the CLI's project and deploy images install the same one (D6).
- A process running as root, where that user exists, launches `slides-chromium` as the
  browser, sandbox on (`browser.browser_user`, `launch_options`). The script gives the user the
  profile Playwright just made for the launch (`--user-data-dir`, and nothing else: a directory
  right in the temporary folder, no `.` or `..` in its path, not a symlink, its real path's
  parent exactly the temporary folder's; checked before anything else), points `HOME` and the XDG folders into it, and drops to the user and its group,
  no other group and no inheritable capability, with `setpriv`, which execs in place: Playwright's
  `--remote-debugging-pipe` (descriptors 3 and 4) keeps working across the change of uid. It runs
  `SLIDES_CHROMIUM_TARGET` (set from `SLIDES_CHROMIUM` or a Chrome on `PATH`), else the headless
  shell. It refuses to run as anyone but root, for a user that is missing or root, or a browser
  that is missing.
- When the drop fails (the script is missing, the user is missing from it, `setpriv` cannot
  change uid), the launch is refused with the reason (`AS_USER_FAILED`): a browser is never
  started as root once the image has its user.
- **User namespaces.** Chromium sandboxes a non-root browser with user namespaces, and Docker's
  default seccomp profile forbids them (`unshare(CLONE_NEWUSER)` is refused without
  `CAP_SYS_ADMIN`; measured on Docker 29 with the image's base, `python:3.11` on Debian 13).
  Chromium's setuid helper cannot replace them there either: it needs `CAP_SYS_ADMIN` for its PID
  namespace. So in a container started with the default profile, the browser starts as the user
  without its sandbox, and every launch logs it (`AS_USER_UNSANDBOXED`, with Chromium's own
  error). A container whose seccomp profile allows user namespaces gets the sandbox with no
  change to the image: each renderer runs in its own PID namespace, under seccomp-bpf. Either way
  no Chromium process runs as root. The deployments run the API's container with
  `chromium-seccomp.json`, Docker's default profile plus these user namespaces only (D9).
- **Verified** in an image built from the Dockerfile's lines (`python:3.11`, headless shell 160),
  as root: with the default profile, every Chromium process runs as `chromium` and the launch
  logs the missing sandbox; with user namespaces allowed (`--security-opt seccomp=unconfined`),
  every process runs as `chromium` and each renderer in its own PID namespace; with the script
  removed, with a browser missing, and without `CAP_SETUID` / `CAP_SETGID`, the launch is
  refused. `slides/tests/sealed_render_test.py` passes there in both profiles. The two images
  the repository builds were built and run too (#2201's second audit): in
  `.deploy/docker/images/Dockerfile`, as root, and in `docker/images/Dockerfile.linux.x86_64`,
  as `abi`, a sealed page renders with `browser.launch`, every Chromium process runs as
  `chromium` (resp. `abi`), without the sandbox under the default profile (logged) and in it
  with user namespaces allowed. On a development
  host, as root through `sudo`, the script started Google Chrome as an unprivileged user with
  Playwright's pipes, and `chrome://sandbox` reported the namespace sandbox.
- **A process that is not root** (an API image running as its own user, such as the published
  `docker/images/Dockerfile.linux.x86_64` and the CLI's, user `abi`; a developer's machine) follows the same policy. It
  launches Chromium in its sandbox first. When that fails and this process may not create user
  namespaces, it launches it without the sandbox, as its own user, sealed, and logs it at every
  launch (`AS_USER_UNSANDBOXED`): a save never fails for the missing sandbox, and the seccomp
  profile (D9) turns it on. Whether user namespaces are available is read before, never
  from a crash: `browser.user_namespaces()` is False when a kernel switch is off
  (`/proc/sys/kernel/unprivileged_userns_clone`, `/proc/sys/user/max_user_namespaces`) or when a
  probe that does what Chromium does first (a user namespace with the process's uid mapped:
  `unshare --user --map-root-user true`, else `os.unshare` in a child Python) is refused, which
  catches Docker's seccomp profile and Ubuntu 24.04's AppArmor rule; probed once per process.
  When the process may create them (or nothing can tell) and the sandbox still does not start,
  the launch is refused with an error that names the ways out (a Chrome with its setuid sandbox,
  `SLIDES_CHROMIUM`; `SLIDES_CHROMIUM_SANDBOX=0`). The sandbox is tried first, so a Chrome with
  its setuid sandbox keeps it on a host without user namespaces. A root process without the
  user `chromium` (a developer's container) runs it as root without the sandbox, logged at the
  pool's start; a root process with that user never starts it as root.
- `SLIDES_CHROMIUM_SANDBOX=0` turns the sandbox off, for development only; as root it still runs
  the browser as `chromium`.

### D4: a warm pool, and only what changed is measured

- `ChromiumPool` (`adapters/secondary/chromium_pool.py`, `SealedBrowserPort`): two worker threads
  (`SLIDES_RENDER_WORKERS`), each with its own Playwright and browser, launched once and kept warm.
  A job gets a fresh sealed context. A browser that died is launched again and the job runs again,
  once. The Nexus API starts the pool in the background at start and closes it at shutdown.
- Each slide is keyed on a hash of its rendered `<section>`, the document's head (the theme's
  custom properties, the element stylesheets) and the deck's section ids. The section holds
  everything the render bakes in: the values, the layout's template, the slide number, the tab bar
  and its active tab, the agenda's entries, the pictures as resolved. A key already measured is
  read from a process cache (`RenderCache`); with `base` (the version the write starts from) a key
  of the base is not measured again. The slides to
  measure are shown in one page, in one load.
- A base's keys are computed on today's theme and layouts, so they do not say what the base was
  measured on. A checked save records `measurement_stamp` in `project.json` (`render_check`: the
  deck's digest, the theme's `measurement_fingerprint`, a digest of the layouts' specs and
  templates, the measurement script and the render shapes). The next save passes its base only
  when that stamp is still the one the base gives now, on the head the write starts from.
  Otherwise the whole deck is measured: after a branding change of fonts or sizes, an
  `apply-template` to another theme, a `deck.json` committed outside the write path (the Code
  section, git). With `slides_render_check: optional` no stamp is recorded, since a save may be
  unmeasured.

Measured on the development host (12 vCPU AMD EPYC, Chrome 159), a 20-slide deck with every slot at
100 % of its capacity (`tests/render_support.latency_deck`), median of 15 runs:

| Case | Time |
|---|---|
| Cold: pool launch and the first check of the deck | 1.1–1.2 s |
| Warm, all 20 slides measured | 0.24–0.26 s (max 0.50 s) |
| Warm, one slide changed since the base | 0.14–0.16 s |
| Warm, every slide in the cache | 0.01 s |
| Levels 1, 2 and 3 together, all slides measured | 1.6–1.7 s |

The budget is about 3 s. Level 2 is the larger part of a full save on this deck (its structured
slots carry a shape per field and preset).

### D5: without Chromium, a save is refused

A deployment that cannot run Chromium refuses every save that needs the render check with a 503
that names the cause and the fix: a deck is never saved unchecked. For development only,
`slides_render_check: optional` (`SLIDES_RENDER_CHECK=optional`) saves after levels 1 and 2 and
logs the skip. `check_render` itself raises `BrowserUnavailable`; the agent tools of #2206 decide
the same way.

### D6: Chromium in the image, playwright at runtime

- Both images the repository builds that run the Nexus API install Playwright's headless shell
  and its system libraries into `/ms-playwright`, with the playwright version `uv.lock` pins, so
  the venv's playwright drives the browser it was built for:
  `.deploy/docker/images/Dockerfile` (`abi stack start`, the API as root), built before the
  mounted repository's venv is synced, reads the version from `uv.lock`;
  `docker/images/Dockerfile.linux.x86_64` (`make build`, the published
  `ghcr.io/jupyter-naas/abi/abi`, the API as `abi`) runs its venv's playwright. They use the
  CLI's templates' lines (`tests/unit/test_slides_chromium_image.py` keeps them equal), so the
  version has one source, the lock, and the script one copy. `docker/images/Dockerfile`, the
  first to carry the browser, was built by nothing (the compose file moved to `.deploy` in May
  2026) and is gone; its LibreOffice (the Files office previews, the PPTX parity gate) moved to
  `.deploy/docker/images/Dockerfile`.
- `playwright` moves from the workspace's dev group to the runtime dependencies of `naas-abi`, the
  package the Nexus API runs from (the API's own `pyproject.toml` lists neither `naas-abi` nor
  `pyshacl`). Its wheel is not in any published file, so `make check-package-size` is unchanged.
- This supersedes "Playwright is a dev dependency" in the base layouts ADR (D4).
- An image whose API is not root runs the browser as that user, in its sandbox when the container
  allows user namespaces, else without, logged (D3): no 503 for the missing sandbox.
- The image does not open user namespaces: the container's seccomp profile does, and the
  deployment sets it (D9). The same image runs sandboxed or not, by `security_opt` alone.
- The check is blocking everywhere, so every image that runs the Nexus API has the browser: the
  CLI's templates too (`abi new project`'s `Dockerfile`, which Dokploy builds, and `abi deploy
  local`'s), with the project's locked playwright, the user `chromium` and `slides-chromium`
  where the API runs as root; `abi dev up` installs the headless shell once on a machine with no
  Chrome or Chromium (`libs/naas-abi-cli/AGENTS.md`, "Chromium in every image that runs the
  Nexus API").
- The wheel carries the files the slides read at runtime (`render_check.js`, `theme/*.json`,
  `slides-chromium`, the layouts, elements and generated files): `scripts/check_package_data.py`,
  run by `make check-package-size` in CI, fails a pull request whose wheel lacks one.

### D7: a theme's capacities follow it

Capacities depend on the layouts, the element stylesheets, the fonts and the type scale, never on
colours or logos (`measurement_fingerprint`). `theme_capacities.capacities_for_theme`:

1. a theme with a built-in theme's fonts and sizes reads that theme's committed files, when they
   are not stale (most organizations: their colours and logos only);
2. any other is looked up by `<layouts fingerprint>-<measurement fingerprint>` in a store, so a
   branding change of fonts or sizes is a new key and a stale entry is never read;
3. a miss is measured in the pool (`measure_capacities`, about 1 s, 3 s cold) and stored.

The store is a port (`port.CapacityStorePort`: `get` and `put` by key). The Nexus API's is the
platform's object storage (`ObjectStorageCapacityStore`, `naas_abi/nexus/slides/capacities/<key>.json`),
which every deployment configures, so one replica measures and every other reads it: read-through,
a memory copy first, then the storage, then a measurement written back. It reads and writes as the
service account `api`: a measurement is the platform's, whoever's save needed it.
`DirectoryCapacityStore` (`storage/slides/capacities/` on disk) is for development and tests, and
for an API started without an engine. Not the workspace's repository, drive or a table: a
measurement is derived data, the same for every workspace with the same fonts, recomputed in a
second. In git it would be a commit per branding change in each workspace's history; in the
drive, a copy per workspace under its quotas and rules; in a table, a migration for a cache.

**No lock.** A key names everything a measurement depends on (the layouts, the element
stylesheets, the fonts, the type scale), and the image fixes the browser, so the measurement is
deterministic: two replicas that miss the same key at once both measure it (about a second
each) and write the same value, and the second write changes nothing. A lock would cost a
round trip on every miss to save a second on a race. A read that fails is a miss; a write that
fails is logged, and the process keeps its memory copy.

Without a browser, the specs' capacities apply (the smallest measured on the built-in themes) and the render check
still refuses what overflows. The Nexus API builds levels 1 to 3 on these capacities
(`services/slides/deck_check.py`).

### D8: where it runs today

- `POST /api/slides/projects/{slug}/apply-template`, which rewrites `deck.json` on a new theme,
  checks levels 1 to 3 first: 422 with `{"message", "report"}`, 503 without Chromium, nothing
  committed.
- `POST /projects` is not checked yet: its cover takes the deck's title, which the request allows
  up to 120 characters and the cover holds 41. #2206 settles it with the write path.
- `PUT /projects/{slug}/deck` saves the editor's `deck.html`, not `deck.json`: nothing to check
  until #2207 moves the editor to `deck.json`. Legacy `deck.html` decks are never checked.

### D9: the API container's seccomp profile (#2281)

Docker's default seccomp profile refuses `clone` with a namespace flag, `clone3`, `unshare` and
`setns` to a container without `CAP_SYS_ADMIN`, so Chromium cannot sandbox itself there (D3).
`seccomp=unconfined` gives the sandbox and lifts every other rule with it.

- **The profile:** `chromium-seccomp.json`, one copy, among the files `abi deploy local` ships
  (`libs/naas-abi-cli/naas_abi_cli/cli/deploy/templates/local/docker/`): it is a setting of the
  container, read by Docker, never by the API. It is Docker's default profile unchanged
  (`github.com/moby/profiles` `seccomp/v0.3.0`, the one Docker Engine 29.10.2 vendors, copied on
  2026-12-23; the file's `comment` names it), then four rules, each with its reason:
  1. `clone` whose flags hold no mount, UTS, IPC or cgroup namespace flag. Chromium clones its
     zygote into new user, PID and network namespaces, then each renderer into a new PID
     namespace from inside them, without `CLONE_NEWUSER`: a rule that required it crashed every
     renderer (measured). Outside a user namespace it made, no process of the container has
     `CAP_SYS_ADMIN`, so the kernel still refuses it a PID or network namespace.
  2. The same on s390, where the flags are `clone`'s second argument.
  3. `unshare` with the same mask, plus the time namespace: `unshare(CLONE_NEWUSER)`, which
     Chromium and `browser.user_namespaces()` call.
  4. `chroot` in a container without `CAP_SYS_CHROOT` (`cap_drop: [ALL]`), where Docker's rule
     leaves it out: the sandbox chroots into an empty directory from inside its user namespace.
     Without it the zygote dies (`Zygote process exited prematurely (namespace sandbox)`), and
     since user namespaces are allowed the launch is refused (`NO_SANDBOX`): every save would
     answer 503 (measured). Outside a user namespace the kernel still refuses it to a process
     without the capability (measured, root included).

  Nothing else: `clone3` keeps Docker's `ENOSYS` (seccomp cannot read its flags; glibc falls
  back to `clone`); `setns`, `mount` and the other namespaces stay `CAP_SYS_ADMIN`'s. Without
  the `clone` rule or the `unshare` rule, Chromium does not sandbox (measured).
- **The trade-off:** every process of the API container, not only Chromium (the agents, the
  tools it runs), may now create a user namespace and a network namespace in it, where it holds
  `CAP_NET_ADMIN`: the kernel's network configuration (nf_tables among it, a recurring source of
  privilege-escalation CVEs) becomes reachable from the container. Mount namespaces, and the
  attacks that need them, stay refused. A host kernel kept patched is the mitigation; the
  browser's sandbox is worth it for a process that renders what people and agents write.
- **Where:** the `abi` service of every compose file that runs the Nexus API sets
  `security_opt: ["seccomp=<path>"]`, read from the compose file's folder. The repository's
  `docker-compose.yml` (`abi stack start`) points at the template's copy; `abi deploy local`
  copies it with its other templates, `abi deploy dokploy` with the `.deploy/docker` files it
  writes on every run (`_LOCAL_FILES`), and their compose files point at
  `.deploy/docker/chromium-seccomp.json`. `docs/perf/compose.api-workers.yml` extends the
  stack's `abi` service and inherits it. No other service runs a browser.
- **Verified** on Docker 29.10.2 (Ubuntu 24.04 host, kernel 6.8) in the image built from
  `.deploy/docker/images/Dockerfile`, the API as root. With the profile, every Chromium process
  runs as `chromium`, the zygotes in their own user and PID namespaces, each renderer in a PID
  namespace of its own under Chromium's seccomp filter, and nothing is logged. Without it,
  nothing changes: as `chromium`, unsandboxed, `AS_USER_UNSANDBOXED` logged, the page renders.
  `slides/tests/sealed_render_test.py` and `chromium_pool_test.py` pass in both. The same image
  run as an unprivileged uid (the path of `Dockerfile.linux.x86_64`, user `abi`) behaves the
  same way, also hardened as a deployment may run it (`cap_drop: [ALL]`,
  `no-new-privileges`): sandboxed with the profile (the sealed-render and pool tests pass),
  unsandboxed and logged without.
- **Tests:** `tests/unit/test_slides_seccomp_profile.py` (the base is Docker's, by digest; the
  four rules; the root compose), the CLI's `deploy/local_test.py` and `deploy/dokploy_test.py`
  (the copy, `security_opt` on `abi` only).
- **Upgrading a deployment made before #2281** (Bob, zen, a Dokploy install, any compose that
  runs the API): put the file next to the compose file (`abi deploy local --regenerate` or `abi
  deploy dokploy` writes it, or copy it from the abi CLI's templates; a workspace with the
  repository as a submodule can point into `.abi/` instead), add to the `abi` service

  ```yaml
  security_opt:
    - seccomp=./.deploy/docker/chromium-seccomp.json
  ```

  and recreate the container (`docker compose up -d abi`); the image is unchanged. Until then,
  the browser runs unsandboxed, logged, and saves work. `docker run --security-opt
  seccomp=<file>` takes it too. It is in Docker's format, which containerd does not read
  (`includes` and `excludes` would be dropped): it is not a Kubernetes `Localhost` profile.
- **Moving to a newer Docker profile:** replace the base with the new `default.json`, keep the
  four rules at the end, update the `comment` and the digest in the test.

## Consequences

- A save can now fail on the render alone; the report says which slide, slot, item and value.
- The API process keeps two headless Chromium browsers running from its start, as the user
  `chromium` in the image; a measurement is read from object storage by every replica.
- A deploy's own layouts (`slides_template_sources`) are held to the same body area and overlap
  rules at every save.
- The images grow by Playwright's headless shell and its libraries: 428 MB (`.deploy`) and
  446 MB (`Dockerfile.linux.x86_64`), measured uncompressed on Docker 29; the `.deploy` image
  grows by 469 MB more for LibreOffice and its fonts.
- Open: the pictures are rendered as `deck_files` renders them today (`sealed_assets`: drive
  images are empty tiles), so `image-resolution` fires only once #2206 resolves drive images to
  `data:` URIs; the image runs the browser as `chromium`, in its sandbox where the container runs
  with `chromium-seccomp.json` (D9): every template the CLI renders and the repository's stack
  do; a deployment made before #2281 adds the `security_opt` line (D9, upgrading).
- Tests: `slides/render_check_test.py` (no browser), `slides/tests/render_check_test.py` (a fixture
  per rule under `tests/fixtures/render/`, the stress gallery clean on both themes, the latency
  budget), `slides/tests/sealed_render_test.py`, `slides/adapters/secondary/chromium_pool_test.py`,
  `slides/theme_capacities_test.py`, `slides/adapters/secondary/object_storage_capacity_store_test.py`,
  `slides/browser_test.py`, the API's `services/slides/deck_check_test.py`,
  `tests/unit/test_slides_chromium_image.py`, `tests/unit/test_slides_seccomp_profile.py`.
