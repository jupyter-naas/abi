"""Validated runtime configuration for the People Search app.

``config.yaml`` is the only file a client edits to retarget this app. It is
validated here, on the server, so a typo fails at startup with a named error
instead of rendering a blank section in someone's browser.

Configuration can reorder, rename, retitle and hide what is registered; it
cannot create a page or a profile section. The registered ids below are the
contract with ``web/lib/registry.js``.

A ``config.yaml`` need not be the one shipped here. Another module can pass its
own path and get a second instance of this app - its own brand, its own tables,
its own people - running on these same renderers. Everything that is per-app
(brand files, portraits) is resolved against *that* file's folder; everything
that is the app itself (pages, sections, SQL shapes) stays here.
"""

from __future__ import annotations

import re
from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

APP_ROOT = Path(__file__).resolve().parent
CONFIG_PATH = APP_ROOT / "config.yaml"
# Brand files live under web/ so one path works everywhere: the page is served
# from web/index.html by the dev server and, inside Nexus, from
# /app-html/<module>/people/web/index.html. An asset outside web/ would 404 there.
WEB_ROOT = APP_ROOT / "web"
ASSETS_ROOT = WEB_ROOT / "assets"
# The shared renderers, whichever instance is being configured. An instance
# folder holds its own index.html and assets/; the JS and CSS are served from
# here, so there is one copy of the app however many directories it serves.
SHARED_WEB_ROOT = WEB_ROOT


def app_root_for(config_path: Path | None = None) -> Path:
    """The folder an instance's own files (web/, assets/) are resolved against."""
    return (config_path or CONFIG_PATH).resolve().parent


def web_root_for(config_path: Path | None = None) -> Path:
    return app_root_for(config_path) / "web"


REGISTERED_PAGE_IDS = frozenset({"home", "results", "profile", "ontology"})
RESULTS_VIEW_LABELS = frozenset({"people", "network"})
REGISTERED_SECTION_IDS = (
    "about",
    "experience",
    "education",
    "skills",
    "certifications",
    "languages",
    "recommendations",
    "interests",
    "sources",
)
# Columns of the people table a facet or a header fact may be built from.
PERSON_FIELDS = (
    "slug",
    "full_name",
    "profile_name",
    "headline",
    "about",
    "quote",
    "photo_url",
    "organization",
    "office",
    "city",
    "country",
    "country_code",
    "years_of_experience",
    "public_profile_url",
)
# Columns of the people table the header may offer as a way to reach someone.
# Kept apart from PERSON_FIELDS so a contact detail can never become a facet,
# a search field or a plain fact.
CONTACT_FIELDS = ("email", "phone", "linkedin_url")
# Fields a search weight may be given for: people columns plus the child tables
# folded into the searchable text.
SEARCH_FIELDS = frozenset(PERSON_FIELDS) | {
    "skills",
    "experience",
    "education",
    "certifications",
    "languages",
    "interests",
}
PAGE_TOKEN = re.compile(r"^[a-z0-9][a-z0-9-]*$")
IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


class ConfigError(ValueError):
    """Raised when ``config.yaml`` cannot safely drive the application."""


def _mapping(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigError(f"{path} must be a mapping")
    return value


def _text(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{path} must be a non-empty string")
    return value.strip()


def _sequence(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list) or not value:
        raise ConfigError(f"{path} must be a non-empty list")
    return value


def _asset(value: Any, path: str, web_root: Path) -> str | None:
    """Resolve a brand asset against ``assets/``; empty means 'use the mark'.

    The path is relative because that is how the browser will ask for it: the
    page and its assets are served from the same folder, whether that is this
    app's web/ or another instance's.
    """
    if value in (None, ""):
        return None
    relative = _text(value, path).lstrip("/")
    if ".." in Path(relative).parts:
        raise ConfigError(f"{path} must stay inside the app folder")
    if not relative.startswith("assets/"):
        raise ConfigError(f"{path} must be a path under assets/")
    if not (web_root / relative).is_file():
        raise ConfigError(f"{path} points at a file that does not exist: {relative}")
    return relative


def _validate_brand(brand: dict[str, Any], web_root: Path) -> dict[str, Any]:
    _text(brand.get("name"), "brand.name")
    _text(brand.get("mark"), "brand.mark")
    out = deepcopy(brand)
    out["logo_src"] = _asset(brand.get("logo_src"), "brand.logo_src", web_root)
    out["favicon_src"] = _asset(brand.get("favicon_src"), "brand.favicon_src", web_root)
    return out


def _validate_pages(app: dict[str, Any]) -> list[dict[str, Any]]:
    pages = _sequence(app.get("pages"), "app.pages")
    seen_ids: set[str] = set()
    seen_urls: set[str] = set()
    seen_orders: set[int] = set()
    validated: list[dict[str, Any]] = []
    for index, value in enumerate(pages):
        page = _mapping(value, f"app.pages[{index}]")
        page_id = _text(page.get("page_id"), f"app.pages[{index}].page_id")
        if page_id not in REGISTERED_PAGE_IDS:
            raise ConfigError(
                f"app.pages[{index}].page_id is not registered: {page_id}. "
                f"Registered pages: {', '.join(sorted(REGISTERED_PAGE_IDS))}"
            )
        if page_id in seen_ids:
            raise ConfigError(f"app.pages page_id is duplicated: {page_id}")
        seen_ids.add(page_id)

        # The home page owns the root path, so its url is the empty string.
        url = str(page.get("url", "")).strip("/")
        if url and not PAGE_TOKEN.match(url):
            raise ConfigError(
                f"app.pages[{index}].url must be lowercase letters, digits or '-': {url!r}"
            )
        if url in seen_urls:
            raise ConfigError(f"app.pages url is duplicated: {url!r}")
        seen_urls.add(url)

        order = page.get("order")
        if not isinstance(order, int):
            raise ConfigError(f"app.pages[{index}].order must be an integer")
        if order in seen_orders:
            raise ConfigError(f"app.pages order is duplicated: {order}")
        seen_orders.add(order)

        permissions = page.get("permissions") or ["public"]
        if not isinstance(permissions, list) or not all(
            isinstance(p, str) for p in permissions
        ):
            raise ConfigError(
                f"app.pages[{index}].permissions must be a list of strings"
            )

        validated.append(
            {
                "page_id": page_id,
                "url": url,
                "label": _text(page.get("label"), f"app.pages[{index}].label"),
                "order": order,
                "enabled": bool(page.get("enabled", True)),
                "permissions": permissions,
            }
        )

    return sorted(validated, key=lambda page: page["order"])


def _results_view_token(value: Any, path: str) -> str:
    """Browser ``display`` value: ``people`` is the list, ``network`` the People
    tab drawn as a network (it used to be a tab of its own)."""
    label = _text(value, path)
    if label not in RESULTS_VIEW_LABELS:
        raise ConfigError(f"{path} must be 'people' or 'network'")
    return "" if label == "people" else "network"


def _validate_app_navigation(
    app: dict[str, Any], page_ids: frozenset[str]
) -> dict[str, Any]:
    default_page = _text(app.get("default_page"), "app.default_page")
    if default_page not in page_ids:
        raise ConfigError(f"app.default_page is not one of the pages: {default_page}")

    default_results_view = ""
    if app.get("default_results_view") is not None:
        default_results_view = _results_view_token(
            app.get("default_results_view"), "app.default_results_view"
        )

    workspace_defaults: dict[str, dict[str, Any]] = {}
    raw_workspace = app.get("workspace_defaults")
    if raw_workspace is not None:
        if not isinstance(raw_workspace, dict):
            raise ConfigError("app.workspace_defaults must be a mapping")
        for workspace_id, entry in raw_workspace.items():
            if not isinstance(workspace_id, str) or not workspace_id.strip():
                raise ConfigError("app.workspace_defaults keys must be workspace ids")
            ws_key = workspace_id.strip()
            ws = _mapping(entry, f"app.workspace_defaults[{ws_key}]")
            override: dict[str, Any] = {}
            if "default_page" in ws:
                page = _text(
                    ws["default_page"], f"app.workspace_defaults[{ws_key}].default_page"
                )
                if page not in page_ids:
                    raise ConfigError(
                        f"app.workspace_defaults[{ws_key}].default_page "
                        f"is not one of the pages: {page}"
                    )
                override["default_page"] = page
            if "default_results_view" in ws:
                override["default_results_view"] = _results_view_token(
                    ws["default_results_view"],
                    f"app.workspace_defaults[{ws_key}].default_results_view",
                )
            if not override:
                raise ConfigError(f"app.workspace_defaults[{ws_key}] is empty")
            workspace_defaults[ws_key] = override

    return {
        "default_page": default_page,
        "default_results_view": default_results_view,
        "workspace_defaults": workspace_defaults,
    }


def resolved_app_navigation(
    app: dict[str, Any], workspace_id: str | None = None
) -> dict[str, str]:
    """Landing page and results tab for one workspace (after overrides)."""
    navigation = {
        "default_page": app["default_page"],
        "default_results_view": app.get("default_results_view", ""),
    }
    if workspace_id:
        override = (app.get("workspace_defaults") or {}).get(workspace_id)
        if override:
            navigation.update(override)
    return navigation


def _validate_sections(profile: dict[str, Any]) -> list[dict[str, Any]]:
    sections = _sequence(profile.get("sections"), "profile.sections")
    seen: set[str] = set()
    orders: set[int] = set()
    validated: list[dict[str, Any]] = []
    for index, value in enumerate(sections):
        section = _mapping(value, f"profile.sections[{index}]")
        section_id = _text(section.get("id"), f"profile.sections[{index}].id")
        if section_id not in REGISTERED_SECTION_IDS:
            raise ConfigError(
                f"profile.sections[{index}].id is not registered: {section_id}. "
                f"Registered sections: {', '.join(REGISTERED_SECTION_IDS)}"
            )
        if section_id in seen:
            raise ConfigError(f"profile.sections id is duplicated: {section_id}")
        seen.add(section_id)

        order = section.get("order")
        if not isinstance(order, int):
            raise ConfigError(f"profile.sections[{index}].order must be an integer")
        if order in orders:
            raise ConfigError(f"profile.sections order is duplicated: {order}")
        orders.add(order)

        validated.append(
            {
                "id": section_id,
                "label": _text(
                    section.get("label"), f"profile.sections[{index}].label"
                ),
                "order": order,
                "enabled": bool(section.get("enabled", True)),
                "empty_text": _text(
                    section.get("empty_text"), f"profile.sections[{index}].empty_text"
                ),
            }
        )
    return sorted(validated, key=lambda section: section["order"])


def _validate_contact(profile: dict[str, Any]) -> list[dict[str, Any]]:
    contact = profile.get("contact") or []
    if not isinstance(contact, list):
        raise ConfigError("profile.contact must be a list")
    validated: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, value in enumerate(contact):
        item = _mapping(value, f"profile.contact[{index}]")
        field = _text(item.get("field"), f"profile.contact[{index}].field")
        if field not in CONTACT_FIELDS:
            raise ConfigError(
                f"profile.contact[{index}].field is not a contact column: {field}. "
                f"Columns: {', '.join(CONTACT_FIELDS)}"
            )
        if field in seen:
            raise ConfigError(f"profile.contact lists {field} twice")
        seen.add(field)
        validated.append(
            {
                "field": field,
                "label": _text(item.get("label"), f"profile.contact[{index}].label"),
            }
        )
    return validated


def _validate_privacy(privacy: dict[str, Any]) -> dict[str, Any]:
    for key in ("reject_emails", "reject_long_digit_runs", "publish_contact_details"):
        if key in privacy and not isinstance(privacy[key], bool):
            raise ConfigError(f"privacy.{key} must be true or false")
    return privacy


def _validate_facts(profile: dict[str, Any]) -> list[dict[str, Any]]:
    facts = profile.get("facts") or []
    if not isinstance(facts, list):
        raise ConfigError("profile.facts must be a list")
    validated: list[dict[str, Any]] = []
    for index, value in enumerate(facts):
        fact = _mapping(value, f"profile.facts[{index}]")
        field = _text(fact.get("field"), f"profile.facts[{index}].field")
        if field not in PERSON_FIELDS:
            raise ConfigError(
                f"profile.facts[{index}].field is not a people column: {field}. "
                f"Columns: {', '.join(PERSON_FIELDS)}"
            )
        validated.append(
            {
                "field": field,
                "label": _text(fact.get("label"), f"profile.facts[{index}].label"),
                "suffix": fact.get("suffix") or "",
            }
        )
    return validated


def _validate_search(search: dict[str, Any]) -> dict[str, Any]:
    fields = _sequence(search.get("fields"), "search.fields")
    weights: dict[str, float] = {}
    for index, value in enumerate(fields):
        field = _mapping(value, f"search.fields[{index}]")
        name = _text(field.get("name"), f"search.fields[{index}].name")
        if name not in SEARCH_FIELDS:
            raise ConfigError(
                f"search.fields[{index}].name is not searchable: {name}. "
                f"Searchable: {', '.join(sorted(SEARCH_FIELDS))}"
            )
        weight = field.get("weight")
        if not isinstance(weight, int | float) or weight <= 0:
            raise ConfigError(
                f"search.fields[{index}].weight must be a positive number"
            )
        weights[name] = float(weight)

    facet_field = _text(search.get("facet_field"), "search.facet_field")
    if facet_field not in PERSON_FIELDS:
        raise ConfigError(
            f"search.facet_field is not a people column: {facet_field}. "
            f"Columns: {', '.join(PERSON_FIELDS)}"
        )

    out = deepcopy(search)
    out["weights"] = weights
    out["facet_field"] = facet_field
    out["facet_label"] = _text(search.get("facet_label"), "search.facet_label")
    out["all_facet_label"] = search.get("all_facet_label") or "All"
    out["unspecified_facet_label"] = (
        search.get("unspecified_facet_label") or "Not specified"
    )
    out["and_semantics"] = bool(search.get("and_semantics", True))
    for key, default in (
        ("snippet_length", 220),
        ("min_autocomplete_chars", 2),
        ("max_suggestions", 6),
        ("page_size", 20),
    ):
        value = search.get(key, default)
        if not isinstance(value, int) or value <= 0:
            raise ConfigError(f"search.{key} must be a positive integer")
        out[key] = value
    return out


# Logical table -> default physical name, for tables an instance may leave out.
OPTIONAL_TABLES = {"connections": "people_connections"}


def _validate_data(data: dict[str, Any], app_root: Path) -> dict[str, Any]:
    namespace = _text(data.get("namespace"), "data.namespace")
    if not IDENTIFIER.match(namespace):
        raise ConfigError(
            f"data.namespace must be a SQL identifier (letter, then letters, "
            f"digits or underscore): {namespace!r}"
        )
    tables = _mapping(data.get("tables"), "data.tables")
    required = {
        "people",
        "experience",
        "education",
        "skills",
        "certifications",
        "languages",
        "recommendations",
        "interests",
        "sources",
    }
    missing = sorted(required - set(tables))
    if missing:
        raise ConfigError(f"data.tables is missing: {', '.join(missing)}")
    for key, value in tables.items():
        name = _text(value, f"data.tables.{key}")
        if not IDENTIFIER.match(name):
            raise ConfigError(f"data.tables.{key} must be a SQL identifier: {name!r}")

    backend = data.get("backend") or "dataset"
    if backend not in (
        "dataset",
        "workspace_dataset",
        "workspace_graphs",
        "file_graphs",
    ):
        raise ConfigError(
            "data.backend must be dataset, workspace_dataset, workspace_graphs, "
            "or file_graphs"
        )

    graph_out: dict[str, Any] = {
        "iri": "http://ontology.naas.ai/graph/people",
        "label": "People",
        # The TTL the profile page re-runs a competency query against. None
        # means the domain's own demo graph. ``files`` holds every TTL the
        # instance reads as one graph; ``file`` is the first of them.
        "file": None,
        "files": [],
        # When backend is workspace_graphs or workspace_dataset, only these
        # named graph IRIs are read (prefix match), plus ``iri`` itself when the
        # workspace may read it. Empty means every graph the workspace may read.
        "include_prefixes": [],
        # Also keep graphs whose IRI ends with one of these (workspace people
        # graphs are ``http://ontology.naas.ai/graph/<workspace_id>/people``).
        "include_suffixes": [],
        # Graphs that only supplement the others, kept too but read after
        # them, so a person they share is listed from the richer source.
        # ``/linkedin``: ``http://ontology.naas.ai/graph/<user_id>/linkedin``,
        # a user's LinkedIn connections.
        "supplementary_suffixes": [],
    }
    graph = data.get("graph")
    if graph not in (None, {}):
        graph_map = _mapping(graph, "data.graph")
        if graph_map.get("iri") not in (None, ""):
            graph_out["iri"] = _text(graph_map.get("iri"), "data.graph.iri")
        if graph_map.get("label") not in (None, ""):
            graph_out["label"] = _text(graph_map.get("label"), "data.graph.label")
        if graph_map.get("file") not in (None, "", []):
            # One file, or a list read together as one graph.
            configured = graph_map.get("file")
            relatives = configured if isinstance(configured, list) else [configured]
            for relative in relatives:
                relative = _text(relative, "data.graph.file")
                resolved = (app_root / relative).resolve()
                if not resolved.is_file():
                    raise ConfigError(
                        f"data.graph.file points at a file that does not exist: {relative}"
                    )
                graph_out["files"].append(str(resolved))
            graph_out["file"] = graph_out["files"][0]
        prefixes = graph_map.get("include_prefixes")
        if prefixes not in (None, []):
            if not isinstance(prefixes, list):
                raise ConfigError("data.graph.include_prefixes must be a list")
            graph_out["include_prefixes"] = [
                _text(item, f"data.graph.include_prefixes[{index}]")
                for index, item in enumerate(prefixes)
            ]
        suffixes = graph_map.get("include_suffixes")
        if suffixes not in (None, []):
            if not isinstance(suffixes, list):
                raise ConfigError("data.graph.include_suffixes must be a list")
            graph_out["include_suffixes"] = [
                _text(item, f"data.graph.include_suffixes[{index}]")
                for index, item in enumerate(suffixes)
            ]
        supplementary = graph_map.get("supplementary_suffixes")
        if supplementary not in (None, []):
            if not isinstance(supplementary, list):
                raise ConfigError("data.graph.supplementary_suffixes must be a list")
            graph_out["supplementary_suffixes"] = [
                _text(item, f"data.graph.supplementary_suffixes[{index}]")
                for index, item in enumerate(supplementary)
            ]

    # Portraits are stated in the source relative to the module that owns them.
    # This prefix is what comes off the front so the browser is left with a path
    # it can ask this app for.
    portrait_prefix = data.get("portrait_prefix")
    if portrait_prefix in (None, ""):
        portrait_prefix = "apps/people/web/"
    else:
        portrait_prefix = _text(portrait_prefix, "data.portrait_prefix")

    # A curated organization name -> logo asset path map, browser-ready (relative
    # to web/, e.g. "assets/logos/allianz.svg"). Not derived from anything: an
    # instance opts a name in by placing the file itself and adding the entry,
    # the same curated-asset pattern as portraits. Absent entirely by default,
    # same as offices.yaml starting empty; a name with no entry gets no logo.
    organization_logos_raw = data.get("organization_logos")
    organization_logos: dict[str, str] = {}
    if organization_logos_raw not in (None, {}):
        for key, value in _mapping(
            organization_logos_raw, "data.organization_logos"
        ).items():
            organization_logos[str(key)] = _text(
                value, f"data.organization_logos.{key}"
            )

    # Logos registered in the graph (abi:hasLogo, the organizations module's
    # OrganizationLogoPipeline) are served at /api/organizations/logos/...; an
    # instance that serves them under its own API mount names that prefix here.
    logo_url_prefix = data.get("organization_logo_url_prefix")
    if logo_url_prefix not in (None, ""):
        logo_url_prefix = _text(logo_url_prefix, "data.organization_logo_url_prefix")
    else:
        logo_url_prefix = None

    # Optional tables: an instance that predates them gets the default name,
    # so its exports and reads never meet a missing key.
    tables = {**OPTIONAL_TABLES, **dict(tables)}

    # Where the instance records the name it chose for each graph's dataset
    # (``scripts/graph_datasets``: graph IRI -> namespace, label, description).
    # None: every graph's dataset is ``<namespace>__<graph>``, as before.
    registry_namespace = data.get("registry_namespace")
    if registry_namespace in (None, ""):
        registry_namespace = None
    else:
        registry_namespace = _text(registry_namespace, "data.registry_namespace")
        if not IDENTIFIER.match(registry_namespace):
            raise ConfigError(
                "data.registry_namespace must be a SQL identifier (letter, then "
                f"letters, digits or underscore): {registry_namespace!r}"
            )
        # The dataset adapter folds names to lower case: an upper-case
        # registry would be compared under a name it is not stored under.
        if registry_namespace != registry_namespace.lower():
            raise ConfigError(
                "data.registry_namespace must be a lower-case SQL identifier: "
                f"{registry_namespace!r}"
            )
        if registry_namespace == namespace.lower():
            raise ConfigError(
                "data.registry_namespace must differ from data.namespace: "
                "the registry is not a people dataset"
            )
        if registry_namespace.startswith(f"{namespace.lower()}__"):
            raise ConfigError(
                f"data.registry_namespace {registry_namespace!r} is a graph's "
                f"default name ({namespace}__<graph>): choose another"
            )

    # Where each workspace's curation (edited labels, merges) is kept:
    # scripts/curation. {workspace_id} and {namespace} are filled in.
    curation_graph = data.get("curation_graph")
    if curation_graph in (None, ""):
        curation_graph = None
    else:
        curation_graph = _text(curation_graph, "data.curation_graph")
        if "{workspace_id}" not in curation_graph:
            raise ConfigError(
                "data.curation_graph must contain {workspace_id}: each workspace "
                "curates its own directory"
            )
        try:
            curation_graph.format(workspace_id="w", namespace="n")
        except (KeyError, IndexError, ValueError) as exc:
            raise ConfigError(
                "data.curation_graph may only use {workspace_id} and {namespace}"
            ) from exc

    return {
        "backend": backend,
        "namespace": namespace,
        "registry_namespace": registry_namespace,
        "curation_graph": curation_graph,
        "tables": tables,
        "graph": graph_out,
        "portrait_prefix": portrait_prefix,
        "organization_logos": organization_logos,
        "organization_logo_url_prefix": logo_url_prefix,
    }


def load_config(path: Path | None = None) -> dict[str, Any]:
    """Load and validate the complete server-side configuration."""
    config_path = path or CONFIG_PATH
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"Cannot read {config_path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"Invalid YAML in {config_path}: {exc}") from exc

    config = _mapping(raw, "config")
    _text(config.get("schema_version"), "schema_version")
    app = _mapping(config.get("app"), "app")
    profile = _mapping(config.get("profile"), "profile")
    app_root = config_path.resolve().parent
    pages = _validate_pages(app)
    page_ids = frozenset(page["page_id"] for page in pages)
    navigation = _validate_app_navigation(app, page_ids)

    return {
        "config_path": str(config_path.resolve()),
        "schema_version": config["schema_version"],
        "brand": _validate_brand(
            _mapping(config.get("brand"), "brand"), app_root / "web"
        ),
        "app": {
            **navigation,
            "pages": pages,
        },
        "theme": _mapping(config.get("theme"), "theme"),
        "search": _validate_search(_mapping(config.get("search"), "search")),
        "profile": {
            "facts": _validate_facts(profile),
            "contact": _validate_contact(profile),
            "sections": _validate_sections(profile),
        },
        "data": _validate_data(_mapping(config.get("data"), "data"), app_root),
        "privacy": _validate_privacy(_mapping(config.get("privacy") or {}, "privacy")),
        "imports": _validate_imports(_mapping(config.get("imports") or {}, "imports")),
    }


def _validate_imports(imports: dict[str, Any]) -> dict[str, Any]:
    """Imports an instance offers from its pages. Off unless switched on.

    ``linkedin``: the "Import LinkedIn data" button. The instance must mount
    the routes it posts to (``<api>/linkedin/owners``, ``<api>/linkedin/imports``);
    this app ships none, because whose export it is and where it goes are the
    instance's decisions.
    """
    unknown = sorted(set(imports) - {"linkedin"})
    if unknown:
        raise ConfigError(f"imports: unknown import(s) {', '.join(unknown)}")
    linkedin = _mapping(imports.get("linkedin") or {}, "imports.linkedin")
    return {
        "linkedin": {
            "enabled": bool(linkedin.get("enabled", False)),
            "label": _text(
                linkedin.get("label") or "Import LinkedIn data",
                "imports.linkedin.label",
            ),
        }
    }


def public_config(
    path: Path | None = None, workspace_id: str | None = None
) -> dict[str, Any]:
    """The configuration the browser may see.

    Table names, the namespace and the privacy rules stay on the server: the
    browser asks this app for people, never the dataset service directly.
    Pages without the ``public`` permission are dropped rather than hidden, so
    turning one off is not merely cosmetic.
    """
    config = load_config(path)
    navigation = resolved_app_navigation(config["app"], workspace_id=workspace_id)
    pages = [
        page
        for page in config["app"]["pages"]
        if page["enabled"] and "public" in page["permissions"]
    ]
    if navigation["default_page"] not in {page["page_id"] for page in pages}:
        navigation = dict(navigation)
        navigation["default_page"] = pages[0]["page_id"] if pages else "home"
    sections = [
        section for section in config["profile"]["sections"] if section["enabled"]
    ]
    search = deepcopy(config["search"])
    search.pop("fields", None)
    graph = config["data"]["graph"]
    return {
        "schema_version": config["schema_version"],
        "brand": config["brand"],
        "app": {**navigation, "pages": pages},
        "theme": config["theme"],
        "search": search,
        "profile": {"facts": config["profile"]["facts"], "sections": sections},
        # The IRI and label name the graph on the Sources section. Where its TTL
        # sits on disk is the server's business.
        "knowledge_graph": {"iri": graph["iri"], "label": graph["label"]},
        "imports": config["imports"],
    }


def public_page_urls(path: Path | None = None) -> set[str]:
    """URL segments the dev server should hand back to the single-page app."""
    return {page["url"] for page in public_config(path)["app"]["pages"] if page["url"]}


def section_ids(path: Path | None = None) -> list[str]:
    return [section["id"] for section in public_config(path)["profile"]["sections"]]
