"""SHACL structure shapes and layout individuals, generated from the layout specs.

``structure_shapes`` writes the shapes a deck graph (``graph.py``) is checked
against, in Turtle:

- every slide uses a known layout (``sh:class pres:Layout``);
- per layout: its slides have its slots and no other (``sh:closed``), the required
  ones (``sh:minCount``), no more items than allowed (``sh:maxCount``), no more
  characters than the capacity (``sh:maxLength``, on each value through ``sh:node``);
- every image has alt text;
- deck rules, in SHACL-SPARQL: exactly one cover, first; the agenda lists the section
  dividers' titles in order; slide titles are unique.

``layout_individuals`` writes each layout as a ``pres:Layout`` and its slots as
``pres:Slot`` individuals of their kind, with boxes, capacities and PPTX placeholders.

Both read the capacities they are given: the committed files carry the specs' own,
and a theme's measured capacities give that theme's shapes.
"""

from __future__ import annotations

from naas_abi.apps.nexus.slides.capacities import Capacities
from naas_abi.apps.nexus.slides.graph import LAYOUT, PRES, SHAPE, SLOT
from naas_abi.apps.nexus.slides.spec import (
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    STRUCTURED_KINDS,
    LayoutCatalog,
    LayoutSpec,
    SlotKind,
    SlotSpec,
)

GENERATED_BY = "python -m naas_abi.apps.nexus.slides.generate"
ADR = "docs/adr/20261222_nexus_slides_deck_contract.md"

PREFIXES = f"""@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix pres: <{PRES}> .
@prefix layout: <{LAYOUT}> .
@prefix slot: <{SLOT}> .
@prefix shape: <{SHAPE}> .
"""

# What a slide carries besides its slots.
SLIDE_PROPERTIES = (
    "rdf:type",
    "pres:slideId",
    "pres:position",
    "pres:usesLayout",
    "pres:isSlideOf",
    "pres:notes",
    "pres:arrangement",
)

KIND_CLASS = {
    SlotKind.TITLE: "pres:TitleSlot",
    SlotKind.SUBTITLE: "pres:SubtitleSlot",
    SlotKind.LEAD: "pres:LeadSlot",
    SlotKind.HEADING: "pres:HeadingSlot",
    SlotKind.TEXT: "pres:TextSlot",
    SlotKind.BULLETS: "pres:BulletsSlot",
    SlotKind.IMAGE: "pres:ImageSlot",
    SlotKind.FIGURE: "pres:FigureSlot",
    SlotKind.CAPTION: "pres:CaptionSlot",
    SlotKind.TABLE: "pres:TablePlaceholderSlot",
    SlotKind.ITEMS: "pres:ItemsSlot",
    SlotKind.TREE: "pres:TreeSlot",
    SlotKind.CHOICE: "pres:ChoiceSlot",
}


def _header(what: str) -> str:
    return (
        f"# {what}\n"
        f"# Generated from layouts/*/layout.yaml by `{GENERATED_BY}`.\n"
        "# Do not edit: a test fails when this file is stale.\n"
        f"# Decision: {ADR} (#2202).\n\n"
    )


def _string(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def _query(text: str) -> str:
    return '"""' + text.strip("\n") + '\n"""'


def layout_shape(layout_id: str) -> str:
    return f"shape:layout-{layout_id}"


def slot_shape(layout_id: str, name: str) -> str:
    return f"shape:layout-{layout_id}-{name.replace('_', '-')}"


def value_shape(layout_id: str, name: str) -> str:
    return f"{slot_shape(layout_id, name)}-value"


def structure_shapes(catalog: LayoutCatalog, capacities: Capacities) -> str:
    parts = [_header("SHACL structure shapes of a Nexus Slides deck graph."), PREFIXES]
    parts.append(
        f"""
<{SHAPE}> a owl:Ontology ;
  rdfs:label "Nexus Slides structure shapes"@en ;
  sh:declare [ sh:prefix "pres" ; sh:namespace "{PRES}"^^xsd:anyURI ] ,
    [ sh:prefix "layout" ; sh:namespace "{LAYOUT}"^^xsd:anyURI ] ,
    [ sh:prefix "slot" ; sh:namespace "{SLOT}"^^xsd:anyURI ] .

shape:slide-layout a sh:NodeShape ;
  sh:targetClass pres:Slide ;
  sh:property [
    sh:path pres:usesLayout ;
    sh:minCount 1 ;
    sh:maxCount 1 ;
    sh:class pres:Layout ;
    sh:message "The slide's layout is unknown."
  ] .

shape:image-alt a sh:NodeShape ;
  sh:targetSubjectsOf pres:src ;
  sh:property [
    sh:path pres:alt ;
    sh:minCount 1 ;
    sh:pattern "\\\\S" ;
    sh:message "The image has no alt text."
  ] .
"""
    )
    for spec in catalog.values():
        parts.append(_layout_shapes(spec, capacities))
    parts.append(_deck_rules())
    parts.append(_tab_label_rules(catalog, capacities))
    return "".join(parts)


def _layout_shapes(spec: LayoutSpec, capacities: Capacities) -> str:
    slot_shapes = [slot_shape(spec.id, name) for name in spec.slots]
    lines = [
        f"\n{layout_shape(spec.id)} a sh:NodeShape ;",
        f"  rdfs:label {_string(spec.name + ' slides')}@en ;",
        "  sh:target "
        + _sparql_target(
            f"SELECT ?this WHERE {{ ?this pres:usesLayout layout:{spec.id} . }}"
        )
        + " ;",
        "  sh:closed true ;",
        f"  sh:ignoredProperties ( {' '.join(SLIDE_PROPERTIES)} )",
    ]
    if slot_shapes:
        lines[-1] += " ;"
        lines.append(f"  sh:property {' , '.join(slot_shapes)} .")
    else:
        lines[-1] += " ."
    for name, slot in spec.slots.items():
        if slot.kind in STRUCTURED_KINDS:
            lines.extend(_structured_shapes(spec.id, name, slot, capacities))
        elif slot.kind is SlotKind.CHOICE:
            lines.extend(_choice_shapes(spec.id, name, slot))
        else:
            lines.extend(
                _slot_shapes(spec.id, name, slot, capacities.of(spec.id, name))
            )
    return "\n".join(lines) + "\n"


def _choice_shapes(layout_id: str, name: str, slot: SlotSpec) -> list[str]:
    choices = " ".join(_string(c) for c in slot.choices)
    return [
        "",
        f"{slot_shape(layout_id, name)} a sh:PropertyShape ;",
        f"  sh:path slot:{name} ;",
        "  sh:maxCount 1 ;",
        f"  sh:node {value_shape(layout_id, name)} .",
        "",
        f"{value_shape(layout_id, name)} a sh:NodeShape ;",
        f"  sh:property [ sh:path pres:text ; sh:in ( {choices} ) ] .",
    ]


def _fields_required(slot: SlotSpec) -> list[str]:
    return [
        f"  sh:property [ sh:path slot:{f} ; sh:minCount 1 ; sh:maxCount 1 ] ;"
        if field.required
        else f"  sh:property [ sh:path slot:{f} ; sh:maxCount 1 ] ;"
        for f, field in (slot.fields or {}).items()
    ]


def _structured_shapes(
    layout_id: str, name: str, slot: SlotSpec, capacities: Capacities
) -> list[str]:
    """An items slot's count, or a tree's shape, and each item's fields; then, per
    preset, each field's capacity on the slides that preset places."""
    value = value_shape(layout_id, name)
    tree = slot.kind is SlotKind.TREE
    max_count = 1 if tree else slot.max_items
    lines = [
        "",
        f"{slot_shape(layout_id, name)} a sh:PropertyShape ;",
        f"  sh:path slot:{name} ;",
    ]
    if slot.min_count:
        lines.append(f"  sh:minCount {slot.min_count} ;")
    lines.append(f"  sh:maxCount {max_count} .")

    # Each item or person is a focus of its own (a SPARQL target, not a nested
    # sh:node), so that a result names the item and its field.
    def targeted(shape: str, path: str, facts: list[str]) -> list[str]:
        select = (
            f"SELECT ?this WHERE {{ ?slide pres:usesLayout layout:{layout_id} ;"
            f" {path} ?this . }}"
        )
        body = [*_fields_required(slot), *facts]
        body[-1] = body[-1][:-2] + " ."
        return [
            "",
            f"{shape} a sh:NodeShape ;",
            f"  sh:target {_sparql_target(select)} ;",
            *body,
        ]

    if not tree:
        lines += targeted(value, f"slot:{name}", [])
    else:
        widest = max(p.children or 0 for p in slot.presets)
        narrowest = min(p.children or 0 for p in slot.presets)
        deepest = max(p.grandchildren or 0 for p in slot.presets)
        lines += targeted(
            value,
            f"slot:{name}",
            [
                (
                    f"  sh:property [ sh:path pres:child ; sh:minCount {narrowest} ;"
                    f" sh:maxCount {widest} ] ;"
                )
            ],
        )
        lines += targeted(
            f"{value}-child",
            f"slot:{name}/pres:child",
            [f"  sh:property [ sh:path pres:child ; sh:maxCount {deepest} ] ;"],
        )
        lines += targeted(
            f"{value}-leaf",
            f"slot:{name}/pres:child/pres:child",
            ["  sh:property [ sh:path pres:child ; sh:maxCount 0 ] ;"],
        )
    people = f"slot:{name}/pres:child*" if tree else f"slot:{name}"
    for preset in slot.presets:
        for field_name in slot.fields or {}:
            capacity = capacities.field(layout_id, name, preset.id, field_name)
            select = (
                f'SELECT ?this WHERE {{ ?slide pres:arrangement "{name}@{preset.id}" ;'
                f" {people} ?item . ?item slot:{field_name} ?this . }}"
            )
            lines += [
                "",
                f"{value}-{preset.id}-{field_name.replace('_', '-')} a sh:NodeShape ;",
                f"  sh:target {_sparql_target(select)} ;",
                f"  sh:property [ sh:path pres:text ; sh:maxLength {capacity} ] .",
            ]
    return lines


def _tab_label_rules(catalog: LayoutCatalog, capacities: Capacities) -> str:
    """A section without a tab label shows its title in the tab bar: the title must
    fit a tab, or the section needs a shorter tab label."""
    parts = []
    for spec in catalog.values():
        tabs = [n for n, s in spec.slots.items() if s.shown == "tabs"]
        if not tabs or spec.title_slot is None:
            continue
        label = tabs[0]
        capacity = capacities.of(spec.id, label)
        select = f"""
SELECT $this ?path ?value WHERE {{
  BIND (slot:{spec.title_slot} AS ?path)
  $this slot:{spec.title_slot} ?value .
  ?value pres:text ?text .
  FILTER NOT EXISTS {{ $this slot:{label} ?label . }}
  FILTER (STRLEN(?text) > {capacity})
}}"""
        parts.append(
            f"""
shape:rule-tab-label-{spec.id} a sh:NodeShape ;
  sh:target {_sparql_target(f"SELECT ?this WHERE {{ ?this pres:usesLayout layout:{spec.id} . }}")} ;
  sh:sparql [
    a sh:SPARQLConstraint ;
    sh:message {_string("The section's title is too long for its tab: give it a shorter tab label.")} ;
    sh:prefixes <{SHAPE}> ;
    sh:select {_query(select)}
  ] .
"""
        )
    return "".join(parts)


def _slot_shapes(
    layout_id: str, name: str, slot: SlotSpec, capacity: int | None
) -> list[str]:
    max_count = slot.max_items if slot.max_items is not None else 1
    lines = [
        "",
        f"{slot_shape(layout_id, name)} a sh:PropertyShape ;",
        f"  sh:path slot:{name} ;",
    ]
    if slot.min_count:
        lines.append(f"  sh:minCount {slot.min_count} ;")
    lines.append(
        f"  sh:maxCount {max_count}" + (" ;" if capacity is not None else " .")
    )
    if capacity is None:
        return lines
    lines.append(f"  sh:node {value_shape(layout_id, name)} .")
    text = "pres:cell" if slot.kind is SlotKind.TABLE else "pres:text"
    lines += [
        "",
        f"{value_shape(layout_id, name)} a sh:NodeShape ;",
        f"  sh:property [ sh:path {text} ; sh:maxLength {capacity} ] .",
    ]
    return lines


def _ranks(section: str) -> str:
    """A SPARQL group binding each section divider of the deck of ``$this`` to its
    rank, from 0. (A subquery returns every pre-bound variable: ``$this``.)"""
    return f"""
  {{
    SELECT $this {section} (COUNT(DISTINCT ?earlier) AS ?rank) WHERE {{
      $this pres:isSlideOf/pres:hasSlide {section} .
      {section} pres:usesLayout/pres:layoutRole "section" ; pres:position ?p .
      OPTIONAL {{
        $this pres:isSlideOf/pres:hasSlide ?earlier .
        ?earlier pres:usesLayout/pres:layoutRole "section" ; pres:position ?q .
        FILTER (?q < ?p)
      }}
    }} GROUP BY $this {section}
  }}"""


def _slot_of(slide: str, kind: str, path: str) -> str:
    """SPARQL: ``path`` is the predicate of the slot of ``kind`` in the slide's layout."""
    return f"{slide} pres:usesLayout/pres:hasSlot [ a {kind} ; pres:slotPredicate {path} ] ."


def _titles(node: str, position: str, path: str) -> str:
    """A SPARQL group of the titles of the deck ``$this``: each slide's title node,
    the slide's position and the title slot's predicate, and the title in lower case
    (``?key<node>``). Two groups: rdflib then binds the slot's predicate before it
    looks the value up, ten times faster on a 20-slide deck."""
    return f"""
  {{
    SELECT $this {node} {position} {path} (LCASE(STR(?text{node[1:]})) AS ?key{node[1:]}) WHERE {{
      {{
        $this pres:hasSlide ?slide{node[1:]} .
        ?slide{node[1:]} pres:usesLayout ?layout{node[1:]} ; pres:position {position} .
        ?layout{node[1:]} pres:hasSlot ?slot{node[1:]} .
        ?slot{node[1:]} a pres:TitleSlot ; pres:slotPredicate {path} .
      }}
      {{
        ?slide{node[1:]} {path} {node} .
        {node} pres:text ?text{node[1:]} .
      }}
    }}
  }}"""


def _sparql_target(select: str) -> str:
    return (
        "[\n    a sh:SPARQLTarget ;\n"
        f"    sh:prefixes <{SHAPE}> ;\n"
        f"    sh:select {_query(select)}\n  ]"
    )


DECK = "sh:targetClass pres:Deck"
AGENDAS = "sh:target " + _sparql_target(
    'SELECT ?this WHERE { ?this pres:usesLayout/pres:layoutRole "agenda" . }'
)

# Deck rules, in SHACL-SPARQL. Generic: they read roles and slots from the layout
# individuals mixed into the deck graph, so a new layout needs no new rule. Each runs
# on the deck, or on its agendas: pyshacl runs a SPARQL constraint once per focus node.
# A rule on the deck binds ?value to the slide, or to the slot value, at fault.
DECK_RULES = (
    (
        "rule-arrangement",
        "sh:targetClass pres:Slide",
        "No preset of the layout places this value.",
        """
SELECT DISTINCT $this ?path WHERE {
  $this pres:usesLayout/pres:hasSlot ?slot .
  { ?slot a pres:ItemsSlot . } UNION { ?slot a pres:TreeSlot . }
  ?slot pres:slotPredicate ?path ; pres:slotName ?name .
  $this ?path ?value .
  FILTER NOT EXISTS {
    $this pres:arrangement ?arrangement .
    FILTER (STRSTARTS(STR(?arrangement), CONCAT(STR(?name), "@")))
  }
}""",
    ),
    (
        "rule-cover-missing",
        DECK,
        "The deck has no cover slide.",
        """
SELECT $this WHERE {
  FILTER NOT EXISTS { $this pres:hasSlide/pres:usesLayout/pres:layoutRole "cover" . }
}""",
    ),
    (
        "rule-cover-first",
        DECK,
        "A deck has one cover, its first slide.",
        """
SELECT $this ?value WHERE {
  $this pres:hasSlide ?value .
  ?value pres:usesLayout/pres:layoutRole "cover" ; pres:position ?position .
  FILTER (?position != 0)
}""",
    ),
    (
        "rule-agenda-entry",
        AGENDAS,
        "An agenda entry differs from the title of the section divider at its rank.",
        f"""
SELECT $this ?path ?value WHERE {{
  {_slot_of("$this", "pres:BulletsSlot", "?path")}
  $this ?path ?value .
  ?value pres:position ?rank ; pres:text ?entry .
  FILTER NOT EXISTS {{{_ranks("?section")}
    {_slot_of("?section", "pres:TitleSlot", "?titlePath")}
    ?section ?titlePath ?titleNode .
    ?titleNode pres:text ?title .
    FILTER (LCASE(STR(?title)) = LCASE(STR(?entry)))
  }}
}}""",
    ),
    (
        "rule-agenda-missing",
        AGENDAS,
        "A section divider has no entry in the agenda.",
        f"""
SELECT $this ?path ?value WHERE {{
  {_slot_of("$this", "pres:BulletsSlot", "?path")}{_ranks("?value")}
  FILTER NOT EXISTS {{
    $this ?path ?entry .
    ?entry pres:position ?rank .
  }}
}}""",
    ),
    (
        "rule-unique-title",
        DECK,
        "A slide before this one has the same title.",
        f"""
SELECT $this ?path ?value WHERE {{{_titles("?value", "?position", "?path")}{_titles("?earlier", "?before", "?earlierPath")}
  FILTER (?keyearlier = ?keyvalue && ?before < ?position)
}}""",
    ),
)


def _deck_rules() -> str:
    return "".join(
        f"""
shape:{name} a sh:NodeShape ;
  {target} ;
  sh:sparql [
    a sh:SPARQLConstraint ;
    sh:message {_string(message)} ;
    sh:prefixes <{SHAPE}> ;
    sh:select {_query(select)}
  ] .
"""
        for name, target, message, select in DECK_RULES
    )


def layout_individuals(catalog: LayoutCatalog, capacities: Capacities) -> str:
    parts = [
        _header(
            "The Nexus Slides layouts, as individuals of the presentation ontology."
        ),
        PREFIXES,
    ]
    parts.append(
        f"""
<{LAYOUT}> a owl:Ontology ;
  owl:imports <http://ontology.naas.ai/abi/PresentationOntology> ;
  rdfs:label "Nexus Slides layouts"@en ;
  rdfs:comment "Canvas {CANVAS_WIDTH}x{CANVAS_HEIGHT} px. Boxes in CSS pixels."@en .
"""
    )
    for spec in catalog.values():
        slots = [f"<{LAYOUT}{spec.id}/{name}>" for name in spec.slots]
        lines = [
            "",
            f"layout:{spec.id} a owl:NamedIndividual , pres:Layout ;",
            f"  rdfs:label {_string(spec.name)}@en ;",
        ]
        if spec.description:
            lines.append(f"  skos:definition {_string(spec.description)}@en ;")
        lines += [
            f"  pres:layoutId {_string(spec.id)} ;",
            f"  pres:layoutRole {_string(spec.role.value)} ;",
            f"  pres:pptxLayoutName {_string(spec.pptx_layout)} ;",
            f"  pres:hasTabBar {'true' if spec.tabs else 'false'}"
            + (" ;" if slots else " ."),
        ]
        if slots:
            lines.append(f"  pres:hasSlot {' , '.join(slots)} .")
        for order, (name, slot) in enumerate(spec.slots.items()):
            lines += _slot_individual(
                spec.id, name, slot, order, capacities.of(spec.id, name)
            )
        parts.append("\n".join(lines) + "\n")
    names = sorted(
        {name for spec in catalog.values() for name in spec.slots}
        | {
            field
            for spec in catalog.values()
            for slot in spec.slots.values()
            for field in (slot.fields or {})
        }
    )
    parts.append(
        "\n# Each slot name is a predicate of the deck graph, from a slide to its value.\n"
    )
    for name in names:
        parts.append(
            f"\nslot:{name} a owl:ObjectProperty ;\n"
            "  rdfs:subPropertyOf pres:hasSlotContent ;\n"
            f"  rdfs:label {_string(name.replace('_', ' '))}@en .\n"
        )
    return "".join(parts)


def _slot_individual(
    layout_id: str, name: str, slot: SlotSpec, order: int, capacity: int | None
) -> list[str]:
    facts = [
        f"pres:slotName {_string(name)}",
        f"pres:slotPredicate slot:{name}",
        f"pres:readingOrder {order}",
        f"pres:required {'true' if slot.required else 'false'}",
    ]
    if slot.max_items is not None:
        facts += [f"pres:minItems {slot.min_count}", f"pres:maxItems {slot.max_items}"]
    if capacity is not None:
        facts.append(f"pres:capacity {capacity}")
    box = slot.box
    if box is not None:
        facts += [
            f"pres:boxX {box.x}",
            f"pres:boxY {box.y}",
            f"pres:boxWidth {box.w}",
            f"pres:boxHeight {box.h}",
        ]
    if slot.pptx is not None:
        facts += [
            f"pres:pptxPlaceholderType {_string(slot.pptx.type)}",
            f"pres:pptxPlaceholderIdx {slot.pptx.idx}",
        ]
    if slot.shown != "slide":
        facts.append(f"pres:shownIn {_string(slot.shown)}")
    facts += [f"pres:choiceValue {_string(c)}" for c in slot.choices]
    facts += [f"pres:arrangementId {_string(p.id)}" for p in slot.presets]
    facts += [f"pres:fieldName {_string(f)}" for f in slot.fields or {}]
    lines = [
        "",
        f"<{LAYOUT}{layout_id}/{name}> a owl:NamedIndividual , {KIND_CLASS[slot.kind]} ;",
    ]
    if slot.description:
        lines.append(f"  rdfs:comment {_string(slot.description)}@en ;")
    lines += [f"  {fact} ;" for fact in facts[:-1]] + [f"  {facts[-1]} ."]
    return lines
