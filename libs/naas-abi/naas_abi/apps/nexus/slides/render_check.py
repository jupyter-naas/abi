"""Level 3 of the deck contract: the render check, on every save (#2205).

    check = RenderCheck("default")                 # a theme; the process's Chromium pool
    report = check.check(deck)                     # every slide
    report = check.check(deck, base=saved_deck)    # only the slides that changed

The deck is rendered (``render.py``) and shown in a sealed headless Chromium
(``browser.py``, ``SealedBrowserPort``), where ``render_check.js`` measures each slide:

- every box marked ``data-fit`` (a slot's box, an agenda row, a tab, a structured
  slot's item and each of its fields): how far its text reaches past its top or bottom
  edge (``overflow``) and past its sides (``clipped``), its scroll size against its
  client size included; and the smallest font size of the text it holds;
- every slot's area (each item of a structured slot): how far it leaves the slide's
  body area (``chrome.BODY``), and where it meets another slot or the chrome (the
  footer, the tab bar, the logo, the section number);
- every picture: its pixels against the CSS px it is shown at;
- whether the footer shows, on a slide whose layout has one.

The facts become an RDF measurement graph (``pres:BoxMeasurement``…, each a
measurement of its slide), checked by the SHACL render shapes (``render_shapes``,
``generated/render_shapes.ttl``) through the same ``ShaclEnginePort`` as the structure
check, and each result becomes a violation of the one report, ``level: "render"``:

    slide s4, slot body: text overflows its box by 18 px; shorten it or pick a roomier layout

Text over capacity is refused, never shrunk: nothing here changes the deck.

**Only what changed is measured.** Each slide is keyed on a hash of its rendered
``<section>`` (its values, its layout's template, the deck context the render bakes
in: its number, the tab bar and its active tab, the agenda's entries, the pictures as
resolved) and of the document's head (the theme's custom properties and the element
stylesheets). A key already measured is read from the cache; a key of the ``base``
deck (the version the write starts from) is not measured again. A 20-slide deck is
measured in one page load.

**A base is trusted, never assumed.** Its keys are computed on this check's theme and
layouts, so they say nothing of what the base was measured on. A writer passes
``base`` only when the base was measured as this check measures: it records
``measurement_stamp`` (the deck, the theme's measurement fingerprint, the layouts and
the check itself) with each checked save, and passes the saved deck as ``base`` to
the next check only when its stamp is still the one ``measurement_stamp`` gives. Otherwise
the whole deck is measured: after a branding change of fonts or sizes, a template on
another theme, a ``deck.json`` committed outside the write path.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import threading
from collections import OrderedDict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from naas_abi.apps.nexus.slides.browser import BrowserUnavailable
from naas_abi.apps.nexus.slides.chrome import BODY, chrome_for
from naas_abi.apps.nexus.slides.graph import NODE, PRES, SHAPE, slide_node
from naas_abi.apps.nexus.slides.port import SealedBrowserPort, ShaclEnginePort
from naas_abi.apps.nexus.slides.render import (
    AssetResolver,
    RenderOptions,
    layout_catalog,
    logo_src,
    render_document,
    render_slides,
    sealed_assets,
)
from naas_abi.apps.nexus.slides.report import Report, Violation, ordered, violation
from naas_abi.apps.nexus.slides.spec import (
    LAYOUTS_DIR,
    LayoutCatalog,
    LayoutRole,
    LayoutSpec,
    SlotKind,
)
from naas_abi.apps.nexus.slides.theme import Theme, measurement_fingerprint
from naas_abi.apps.nexus.slides.themes import ThemeInput, as_theme
from rdflib import RDF, XSD, Graph, Literal, URIRef
from rdflib.term import Node

RENDER_JS = (Path(__file__).resolve().parent / "render_check.js").read_text(
    encoding="utf-8"
)
# Below this many px, a reach past an edge or a meeting is the rounding of a layout.
TOLERANCE_PX = 0.5
# A picture's pixels per CSS px it is shown at. 1280×720 CSS px is the slide's own
# size (13.333 × 7.5 in at 96 dpi, the PPTX's and the PDF's page): under 1, the
# picture is enlarged on the slide itself and blurs in every export. Above it is a
# matter of taste (a 1080p projector shows the slide at 1.5×), not a reason to refuse
# a save.
MIN_PIXEL_RATIO = 1.0
PT_PER_PX = 0.75  # 72 pt per inch, 96 CSS px per inch

# cco: "is a measurement of" (Measurement Information Content Entity).
IS_MEASUREMENT_OF = URIRef("https://www.commoncoreontologies.org/ont00001966")

RULES = {
    SHAPE["render-overflow"]: "overflow",
    SHAPE["render-clipped"]: "clipped",
    SHAPE["render-outside"]: "outside",
    SHAPE["render-overlap"]: "overlap",
    SHAPE["render-font-floor"]: "font-floor",
    SHAPE["render-image-resolution"]: "image-resolution",
    SHAPE["render-footer"]: "footer",
}
CHROME_NAMES = {
    "footer": "the footer",
    "tabs": "the tab bar",
    "logo": "the logo",
    "section-number": "the section number",
}


def render_shapes() -> str:
    """The SHACL render shapes (``generated/render_shapes.ttl``): SHACL Core on the
    measurement graph, the same for every layout and theme (the theme's floor is a
    value of the graph)."""
    tol = f'"{TOLERANCE_PX}"^^xsd:decimal'
    ratio = f'"{MIN_PIXEL_RATIO}"^^xsd:decimal'
    return f"""# SHACL render shapes of a Nexus Slides measurement graph (level 3, #2205).
# Generated by `python -m naas_abi.apps.nexus.slides.generate` from render_check.py.
# Do not edit: a test fails when this file is stale.
# Decision: docs/adr/20261223_nexus_slides_render_check.md.

@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix pres: <{PRES}> .
@prefix shape: <{SHAPE}> .

<{SHAPE}render> a owl:Ontology ;
  rdfs:label "Nexus Slides render shapes"@en .

shape:render-box a sh:NodeShape ;
  sh:targetClass pres:BoxMeasurement ;
  sh:property shape:render-overflow , shape:render-clipped , shape:render-font-floor .

shape:render-overflow a sh:PropertyShape ;
  sh:path pres:overflowPx ;
  sh:maxInclusive {tol} ;
  sh:message "The text reaches past the top or the bottom of its box."@en .

shape:render-clipped a sh:PropertyShape ;
  sh:path pres:clippedPx ;
  sh:maxInclusive {tol} ;
  sh:message "The text reaches past a side of its box."@en .

shape:render-font-floor a sh:PropertyShape ;
  sh:path pres:floorPt ;
  sh:lessThanOrEquals pres:fontSizePt ;
  sh:message "The text is set under the theme's floor."@en .

shape:render-area a sh:NodeShape ;
  sh:targetClass pres:AreaMeasurement ;
  sh:property shape:render-outside .

shape:render-outside a sh:PropertyShape ;
  sh:path pres:outsidePx ;
  sh:maxInclusive {tol} ;
  sh:message "The slot leaves the slide's body area."@en .

shape:render-meeting a sh:NodeShape ;
  sh:targetClass pres:OverlapMeasurement ;
  sh:property shape:render-overlap .

shape:render-overlap a sh:PropertyShape ;
  sh:path pres:overlapPx ;
  sh:maxInclusive {tol} ;
  sh:message "Two slots, or a slot and the chrome, overlap."@en .

shape:render-picture a sh:NodeShape ;
  sh:targetClass pres:PictureMeasurement ;
  sh:property shape:render-image-resolution .

shape:render-image-resolution a sh:PropertyShape ;
  sh:path pres:pixelRatio ;
  sh:minInclusive {ratio} ;
  sh:message "The picture has fewer pixels than the box it fills."@en .

shape:render-footer-shown a sh:NodeShape ;
  sh:targetClass pres:FooterMeasurement ;
  sh:property shape:render-footer .

shape:render-footer a sh:PropertyShape ;
  sh:path pres:footerShown ;
  sh:hasValue true ;
  sh:message "The footer of the slide's layout is not shown."@en .
"""


@lru_cache(maxsize=1)
def _shapes_graph() -> Graph:
    return Graph().parse(data=render_shapes(), format="turtle")


# --- what a check was measured on ---------------------------------------------------------


@lru_cache(maxsize=16)
def _layouts_digest(layout_dirs: tuple[Path, ...]) -> str:
    """The layouts and the check: each layout's files (its spec and template; its
    capacities are level 1's), the measurement script and the render shapes."""
    digest = hashlib.sha256()
    for part in (RENDER_JS, render_shapes()):
        digest.update(part.encode("utf-8"))
        digest.update(b"\0")
    for root in layout_dirs:
        for path in sorted(p for p in Path(root).rglob("*") if p.is_file()):
            relative = path.relative_to(root)
            if relative.parts[1:2] == ("capacities",):
                continue
            digest.update(f"{root.name}/{relative.as_posix()}".encode("utf-8"))
            digest.update(b"\0")
            digest.update(path.read_bytes())
            digest.update(b"\0")
    return digest.hexdigest()[:16]


def measurement_stamp(
    deck: Mapping[str, Any],
    theme: ThemeInput,
    layout_dirs: Sequence[Path] = (LAYOUTS_DIR,),
) -> dict[str, str]:
    """What a render check of ``deck`` measures it on: the deck (its canonical JSON),
    the theme's measurement fingerprint (fonts and type scale), and the layouts and
    the check (``_layouts_digest``). Equal stamps: the same measurement."""
    canonical = json.dumps(
        deck, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return {
        "deck": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        "measurement": measurement_fingerprint(as_theme(theme)),
        "layouts": _layouts_digest(tuple(Path(d) for d in layout_dirs)),
    }


# --- the cache of measured slides ---------------------------------------------------------


class RenderCache:
    """Violations by slide key, the most recent ``size`` keys (thread-safe)."""

    def __init__(self, size: int = 4096) -> None:
        self.size = size
        self._data: OrderedDict[str, tuple[Violation, ...]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> tuple[Violation, ...] | None:
        with self._lock:
            found = self._data.get(key)
            if found is not None:
                self._data.move_to_end(key)
            return found

    def put(self, key: str, violations: tuple[Violation, ...]) -> None:
        with self._lock:
            self._data[key] = violations
            self._data.move_to_end(key)
            while len(self._data) > self.size:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


DEFAULT_CACHE = RenderCache()


# --- one check --------------------------------------------------------------------------


@dataclass(frozen=True)
class _Rendered:
    """A slide of the deck as rendered: its id, spec, section and key."""

    slide_id: str
    spec: LayoutSpec
    section: str
    key: str
    footer: bool


@dataclass(frozen=True)
class RenderStats:
    """What the last check did: slides in the deck, measured, read from the cache, and
    skipped as unchanged since the base."""

    slides: int = 0
    measured: int = 0
    cached: int = 0
    unchanged: int = 0


class RenderCheck:
    """The render check of decks on one theme, catalog and render options."""

    def __init__(
        self,
        theme: ThemeInput,
        *,
        browser: SealedBrowserPort | None = None,
        engine: ShaclEnginePort | None = None,
        layout_dirs: Sequence[Path] = (LAYOUTS_DIR,),
        assets: AssetResolver = sealed_assets,
        options: RenderOptions | None = None,
        cache: RenderCache | None = None,
    ) -> None:
        self.theme: Theme = as_theme(theme)
        if browser is None:
            from naas_abi.apps.nexus.slides.adapters.secondary.chromium_pool import (
                default_pool,
            )

            browser = default_pool()
        if engine is None:
            from naas_abi.apps.nexus.slides.adapters.secondary.pyshacl_engine import (
                PyShaclEngine,
            )

            engine = PyShaclEngine()
        self.browser = browser
        self.engine = engine
        self.layout_dirs = tuple(layout_dirs)
        self.catalog: LayoutCatalog = layout_catalog(self.layout_dirs)
        self.assets = assets
        self.options = options or RenderOptions()
        self.cache = cache if cache is not None else DEFAULT_CACHE
        self.stats = RenderStats()

    # -- the deck as rendered --------------------------------------------------------------

    def _rendered(self, deck: Mapping[str, Any]) -> list[_Rendered]:
        slides = [s for s in deck.get("slides") or [] if isinstance(s, Mapping)]
        sections = render_slides(
            deck,
            self.theme,
            catalog=self.catalog,
            layout_dirs=self.layout_dirs,
            assets=self.assets,
            options=self.options,
        )
        head = render_document([], self.theme, lang=self.options.lang)
        # Which section each tab stands for: a tab's violation is its section's.
        context = json.dumps(_section_ids(slides, self.catalog))
        out = []
        for index, (slide, section) in enumerate(zip(slides, sections), start=1):
            spec = self.catalog.get(str(slide.get("layout")))
            if spec is None:  # the schema check refuses it
                continue
            digest = hashlib.sha256()
            for part in (head, context, section):
                digest.update(part.encode("utf-8"))
                digest.update(b"\0")
            out.append(
                _Rendered(
                    slide_id=str(slide.get("id") or index),
                    spec=spec,
                    section=section,
                    key=digest.hexdigest(),
                    footer=self._expects_footer(spec),
                )
            )
        return out

    def _expects_footer(self, spec: LayoutSpec) -> bool:
        chrome = chrome_for(spec.role)
        logo = logo_src(self.theme, self.assets, on_ink=spec.backdrop) is not None
        return chrome.footer and (
            chrome.slide_number
            or bool(self.options.confidentiality)
            or (chrome.footer_logo and logo)
        )

    def keys(self, deck: Mapping[str, Any]) -> list[str]:
        """Each slide's key, in deck order."""
        return [r.key for r in self._rendered(deck)]

    # -- the check -------------------------------------------------------------------------

    def check(
        self, deck: Mapping[str, Any], *, base: Mapping[str, Any] | None = None
    ) -> Report:
        """The render violations of ``deck``; with ``base``, its slides that render as
        they did in ``base`` are not measured again. ``base`` must be a deck this check
        passed on the same ``measurement_stamp``: the caller vouches for it."""
        rendered = self._rendered(deck)
        unchanged = set(self.keys(base)) if base is not None else set()
        found: dict[str, tuple[Violation, ...]] = {}
        todo: list[_Rendered] = []
        cached = skipped = 0
        for slide in rendered:
            if slide.key in found or any(slide.key == t.key for t in todo):
                continue
            hit = self.cache.get(slide.key)
            if hit is not None:
                found[slide.key] = hit
                cached += 1
            elif slide.key in unchanged:
                found[slide.key] = ()
                skipped += 1
            else:
                todo.append(slide)
        if todo:
            found.update(self._measure(deck, todo))
        self.stats = RenderStats(len(rendered), len(todo), cached, skipped)
        order = {r.slide_id: index for index, r in enumerate(rendered)}
        return ordered(
            [v for slide in rendered for v in found.get(slide.key, ())], order
        )

    def _measure(
        self, deck: Mapping[str, Any], todo: list[_Rendered]
    ) -> dict[str, tuple[Violation, ...]]:
        html = render_document(
            [r.section for r in todo], self.theme, lang=self.options.lang
        )
        exempt = [
            [spec.id, name]
            for spec in self.catalog.values()
            if spec.backdrop
            for name, slot in spec.slots.items()
            if slot.kind is SlotKind.IMAGE
        ]
        facts = self.browser.evaluate(
            html,
            RENDER_JS,
            {
                "body": {"x": BODY.x, "y": BODY.y, "w": BODY.w, "h": BODY.h},
                "exempt": exempt,
            },
        )
        if not isinstance(facts, list) or len(facts) != len(todo):
            raise BrowserUnavailable("the render check measured another page")
        slides = [s for s in deck.get("slides") or [] if isinstance(s, Mapping)]
        graph, records = measurement_graph(
            todo, facts, floor_pt=self.theme.type_scale.floor_pt
        )
        results = self.engine.validate(graph, _shapes_graph())
        explain = _Explainer(slides, self.catalog, self.theme)
        by_key: dict[str, list[Violation]] = {r.key: [] for r in todo}
        for result in results:
            record = records.get(result.focus) if result.focus is not None else None
            rule = RULES.get(result.shape) if result.shape is not None else None
            if record is None or rule is None:
                raise TypeError(
                    f"a render shape result names nothing measured: {result}"
                )
            by_key[record.key].append(explain.violation(rule, record))
        out = {key: tuple(found) for key, found in by_key.items()}
        for key, violations in out.items():
            self.cache.put(key, violations)
        return out


def check_render(
    deck: Mapping[str, Any],
    theme: ThemeInput,
    *,
    base: Mapping[str, Any] | None = None,
    browser: SealedBrowserPort | None = None,
    layout_dirs: Sequence[Path] = (LAYOUTS_DIR,),
    assets: AssetResolver = sealed_assets,
    options: RenderOptions | None = None,
) -> Report:
    """Level 3 of ``deck`` on ``theme``: ``RenderCheck(...).check(deck, base=base)``."""
    return RenderCheck(
        theme, browser=browser, layout_dirs=layout_dirs, assets=assets, options=options
    ).check(deck, base=base)


def _section_ids(
    slides: Iterable[Mapping[str, Any]], catalog: LayoutCatalog
) -> list[tuple[str, str | None]]:
    """Each section divider's id and the slot its tab label comes from (its tab label
    slot when filled, else its title), in deck order."""
    out = []
    for slide in slides:
        spec = catalog.get(str(slide.get("layout")))
        if spec is None or spec.role is not LayoutRole.SECTION:
            continue
        values = slide.get("slots") if isinstance(slide.get("slots"), Mapping) else {}
        label = next((n for n, s in spec.slots.items() if s.shown == "tabs"), None)
        filled = label is not None and str((values or {}).get(label) or "").strip()
        out.append((str(slide.get("id")), label if filled else spec.title_slot))
    return out


# --- the measurement graph ----------------------------------------------------------------


@dataclass(frozen=True)
class Measured:
    """What one node of the measurement graph measured, for the report."""

    key: str
    slide: str
    kind: str  # box, area, overlap, picture, footer
    facts: Mapping[str, Any]


def _decimal(value: float) -> Literal:
    return Literal(f"{float(value):.2f}", datatype=XSD.decimal)


def measurement_graph(
    slides: Sequence[_Rendered], facts: Sequence[Mapping[str, Any]], *, floor_pt: float
) -> tuple[Graph, dict[Node, Measured]]:
    """The facts of each measured slide as RDF: one measurement node per box, slot
    area, meeting, picture and footer, each ``cco:is_a_measurement_of`` its slide."""
    graph = Graph()
    graph.bind("pres", PRES)
    records: dict[Node, Measured] = {}
    for rendered, fact in zip(slides, facts):
        numbers = itertools.count(1)

        def node(
            kind: str,
            values: Mapping[str, Any],
            cls: URIRef,
            rendered: _Rendered = rendered,
            numbers: Iterator[int] = numbers,
        ) -> URIRef:
            subject = URIRef(f"{NODE}render:{rendered.key[:16]}:{next(numbers)}")
            graph.add((subject, RDF.type, cls))
            graph.add((subject, IS_MEASUREMENT_OF, slide_node(rendered.slide_id)))
            records[subject] = Measured(rendered.key, rendered.slide_id, kind, values)
            return subject

        for box in fact.get("boxes") or []:
            subject = node("box", box, PRES.BoxMeasurement)
            graph.add((subject, PRES.overflowPx, _decimal(box.get("vertical") or 0)))
            graph.add((subject, PRES.clippedPx, _decimal(box.get("horizontal") or 0)))
            if box.get("font") is not None:
                points = round(float(box["font"]) * PT_PER_PX, 2)
                graph.add((subject, PRES.fontSizePt, _decimal(points)))
                graph.add((subject, PRES.floorPt, _decimal(floor_pt)))
        for area in fact.get("outside") or []:
            subject = node("area", area, PRES.AreaMeasurement)
            graph.add((subject, PRES.outsidePx, _decimal(area.get("px") or 0)))
        for meeting in fact.get("overlaps") or []:
            subject = node("overlap", meeting, PRES.OverlapMeasurement)
            graph.add((subject, PRES.overlapPx, _decimal(meeting.get("px") or 0)))
        for picture in fact.get("pictures") or []:
            ratio = pixel_ratio(picture)
            if picture.get("vector") or math.isinf(ratio):
                continue
            values = {**picture, "ratio": ratio}
            subject = node("picture", values, PRES.PictureMeasurement)
            graph.add((subject, PRES.pixelRatio, _decimal(ratio)))
        if rendered.footer:
            subject = node("footer", {}, PRES.FooterMeasurement)
            graph.add((subject, PRES.footerShown, Literal(bool(fact.get("footer")))))
    return graph, records


def measurement_graph_terms() -> set[str]:
    """The ``pres:`` terms a measurement graph uses (local names): what the ontology
    must declare (``PresentationOntology_test``)."""
    spec = layout_catalog()["one-column"]
    slide = _Rendered("s1", spec, "", "0" * 64, footer=True)
    facts = {
        "boxes": [{"slot": "body", "vertical": 0, "horizontal": 0, "font": 16}],
        "outside": [{"slot": "body", "px": 0}],
        "overlaps": [{"a": {"slot": "body"}, "b": {"chrome": "footer"}, "px": 1}],
        "pictures": [{"slot": "picture", "natural": [10, 10], "shown": [10, 10]}],
        "footer": True,
    }
    graph, _ = measurement_graph([slide], [facts], floor_pt=10)
    prefix = str(PRES)
    return {
        str(term)[len(prefix) :]
        for triple in graph
        for term in triple
        if isinstance(term, URIRef) and str(term).startswith(prefix)
    }


def pixel_ratio(picture: Mapping[str, Any]) -> float:
    """The picture's pixels per CSS px it is shown at, along its worse side: cropped to
    fill its box (``object-fit: cover``), it is scaled by the larger ratio; fitted
    inside (``contain``), by the smaller; stretched, along each side."""
    natural_w, natural_h = (float(v) for v in picture.get("natural") or (0, 0))
    shown_w, shown_h = (float(v) for v in picture.get("shown") or (0, 0))
    if natural_w <= 0 or natural_h <= 0:
        return 0.0
    if shown_w <= 0 or shown_h <= 0:
        return float("inf")
    across, down = shown_w / natural_w, shown_h / natural_h
    fit = picture.get("fit")
    if fit == "none":
        scale = 1.0
    elif fit in ("contain", "scale-down"):
        scale = min(across, down)
    else:  # cover, or stretched (fill): the more enlarged side
        scale = max(across, down)
    return 1 / scale if scale > 0 else float("inf")


# --- from results to violations -----------------------------------------------------------


def _px(value: Any) -> float:
    return round(float(value or 0), 1)


def _num(value: float) -> int | float:
    return int(value) if float(value).is_integer() else value


class _Explainer:
    def __init__(
        self, slides: Sequence[Mapping[str, Any]], catalog: LayoutCatalog, theme: Theme
    ) -> None:
        self.sections = _section_ids(slides, catalog)
        self.theme = theme

    def _where(self, record: Measured, facts: Mapping[str, Any]) -> dict[str, Any]:
        """The slide, slot and item a box stands for; a tab is its section's label."""
        tab = facts.get("tab")
        if tab is not None and 0 < int(tab) <= len(self.sections):
            slide, slot = self.sections[int(tab) - 1]
            return {"slide": slide, "slot": slot, "item": None, "tab": True}
        return {
            "slide": record.slide,
            "slot": facts.get("slot"),
            "item": facts.get("item"),
            "tab": False,
        }

    def violation(self, rule: str, record: Measured) -> Violation:
        facts = record.facts
        where = self._where(record, facts)
        field = facts.get("field")
        prefix = f"field {field}: " if field else ""
        detail: str
        limit: Any
        actual: Any
        if rule in ("overflow", "clipped"):
            px = _px(facts.get("vertical" if rule == "overflow" else "horizontal"))
            limit, actual = 0, _num(px)
            if where["tab"]:
                detail = f"its tab label is cut off by {_num(px)} px; give it a shorter tab label"
            elif rule == "overflow":
                detail = (
                    f"{prefix}text overflows its box by {_num(px)} px; shorten it or"
                    " pick a roomier layout"
                )
            else:
                detail = (
                    f"{prefix}text is cut off at the side by {_num(px)} px; shorten its"
                    " longest word or figure, or pick a roomier layout"
                )
        elif rule == "font-floor":
            size = round(float(facts.get("font") or 0) * PT_PER_PX, 2)
            floor = self.theme.type_scale.floor_pt
            limit, actual = _num(floor), _num(size)
            detail = (
                f"{prefix}text is set at {_num(size)} pt, under the theme's floor of"
                f" {_num(floor)} pt; pick another layout"
            )
        elif rule == "outside":
            px = _px(facts.get("px"))
            limit, actual = 0, _num(px)
            detail = (
                f"its box reaches {_num(px)} px outside the slide's body area; pick a"
                " layout that keeps it inside"
            )
        elif rule == "overlap":
            first, second = facts.get("a") or {}, facts.get("b") or {}
            if not first.get("slot") and second.get("slot"):
                first, second = second, first
            where = {
                "slide": record.slide,
                "slot": first.get("slot"),
                "item": first.get("item"),
                "tab": False,
            }
            px = _px(facts.get("px"))
            limit, actual = 0, _num(px)
            detail = (
                f"overlaps {_region(second)} by {_num(px)} px; pick a layout where"
                " they do not meet"
            )
        elif rule == "image-resolution":
            ratio = float(facts.get("ratio") or 0)
            natural = facts.get("natural") or (0, 0)
            shown = facts.get("shown") or (0, 0)
            limit, actual = _num(MIN_PIXEL_RATIO), round(ratio, 2)
            if ratio <= 0:
                detail = "the picture cannot be read; use another file"
            else:
                scale = MIN_PIXEL_RATIO / ratio
                need = (
                    f"{math.ceil(natural[0] * scale)} × {math.ceil(natural[1] * scale)}"
                )
                box = f"{round(float(shown[0]))} × {round(float(shown[1]))}"
                detail = (
                    f"the picture is {int(natural[0])} × {int(natural[1])} px for a box"
                    f" of {box} px; use one of at least {need} px"
                )
        else:  # footer
            where = {"slide": record.slide, "slot": None, "item": None, "tab": False}
            limit, actual = "shown", "missing"
            detail = (
                "the footer of its layout is not shown; pick a layout that leaves the"
                " footer row free"
            )
        return violation(
            "render",
            rule,
            detail,
            slide=where["slide"],
            slot=where["slot"],
            item=where["item"],
            limit=limit,
            actual=actual,
        )


def _region(region: Mapping[str, Any]) -> str:
    if region.get("chrome"):
        return CHROME_NAMES.get(str(region["chrome"]), f"the {region['chrome']}")
    name = f"slot {region.get('slot')}"
    return f"{name}, item {region['item']}" if region.get("item") else name


__all__ = [
    "DEFAULT_CACHE",
    "MIN_PIXEL_RATIO",
    "RENDER_JS",
    "RULES",
    "TOLERANCE_PX",
    "RenderCache",
    "RenderCheck",
    "RenderStats",
    "check_render",
    "measurement_graph",
    "measurement_stamp",
    "measurement_graph_terms",
    "pixel_ratio",
    "render_shapes",
]
