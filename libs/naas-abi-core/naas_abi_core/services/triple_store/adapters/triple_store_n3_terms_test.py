"""``term_from_n3`` gives exactly what ``rdflib.util.from_n3`` gives (#1849).

The engine writes every SELECT binding with ``term.n3()``; the client reads it back.
The fast path must be indistinguishable from ``from_n3``: same class, same string,
same language, datatype, Python value and ill-typed flag, same exception when it
raises. The corpus is generated (seeded) around what makes N3 hard: quotes,
backslashes, newlines and carriage returns, ``\\x``/``\\u`` look-alikes, Latin-1,
astral and lone surrogate characters, language tags, the XSD types rdflib turns
into Python values (and ill-typed lexical forms of them), blank nodes, and the
shorthand forms ``from_n3`` reads but the engine never sends.
"""

from __future__ import annotations

import math
import random
import warnings
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

import pytest
from naas_abi_core.services.triple_store.adapters.triple_store_n3_terms import (
    term_from_n3,
)
from rdflib import RDF, XSD, BNode, Literal, URIRef
from rdflib.util import from_n3

_SEED = 1849
_BS = "\\"  # one backslash: escapes are spelled out, never left to the source
_ROUNDS = 3000

# Characters chosen for what they do to N3 and to the unicode-escape round trip.
_HARD = [
    '"',
    '""',
    '"""',
    "\\",
    "\\\\",
    '\\"',
    "\n",
    "\r",
    "\r\n",
    "\t",
    "\x00",
    "\\x41",
    "\\u00e9",
    "\\U0001F600",
    "\\n",
    "'",
    "@",
    "^^",
    "<",
    ">",
    "é",
    "ÿ",
    "\x85",
    "Ā",
    "中文",
    "😀",
    "\ud800",
    " ",
    "a",
    "Z",
    "0",
    "-",
    ".",
    "e",
]
_IRI_CHARS = [*"abcxyzABC0189-._~:/?#[]@!$&'()*+,;=%", "é", "ÿ", "中", "😀", "\x85"]
_LANGS = ["en", "fr", "EN", "en-US", "zh-Hant-TW", "x-private", "de-1996"]
_DATATYPES = [
    XSD.string,
    XSD.integer,
    XSD.int,
    XSD.long,
    XSD.nonNegativeInteger,
    XSD.decimal,
    XSD.double,
    XSD.float,
    XSD.boolean,
    XSD.dateTime,
    XSD.date,
    XSD.time,
    XSD.gYear,
    XSD.gYearMonth,
    XSD.duration,
    XSD.dayTimeDuration,
    XSD.hexBinary,
    XSD.base64Binary,
    XSD.anyURI,
    XSD.normalizedString,
    XSD.token,
    RDF.HTML,
    URIRef("http://example.org/datatype#custom"),
    URIRef("urn:x-type:é"),
]
# Lexical forms, well- and ill-typed for the datatypes above.
_LEXICAL = [
    "0",
    "-1",
    "+42",
    "007",
    "1.5",
    "-0.0",
    "1e10",
    "1E-3",
    "INF",
    "-INF",
    "NaN",
    "true",
    "false",
    "1",
    "2026-12-07T10:20:30Z",
    "2026-12-07T10:20:30.123+02:00",
    "2026-12-07",
    "10:20:30",
    "2026",
    "2026-12",
    "P1Y2M3DT4H5M6S",
    "PT0S",
    "DEADBEEF",
    "3q2+7w==",
    "http://example.org/x",
    "not a number",
    "",
    " padded ",
]


def _text(rng: random.Random, pieces: list[str], longest: int = 12) -> str:
    return "".join(rng.choice(pieces) for _ in range(rng.randint(0, longest)))


def _iri(rng: random.Random) -> URIRef:
    return URIRef(f"http://example.org/{_text(rng, _IRI_CHARS, 30)}")


def _literal(rng: random.Random) -> Literal:
    kind = rng.randrange(5)
    if kind == 0:
        return Literal(_text(rng, _HARD))
    if kind == 1:
        return Literal(_text(rng, _HARD), lang=rng.choice(_LANGS))
    if kind == 2:
        return Literal(_text(rng, _HARD), datatype=rng.choice(_DATATYPES))
    if kind == 3:
        return Literal(rng.choice(_LEXICAL), datatype=rng.choice(_DATATYPES))
    return Literal(
        rng.choice(
            [
                rng.randint(-(10**20), 10**20),
                rng.uniform(-1e6, 1e6),
                float("inf"),
                float("-inf"),
                float("nan"),
                -0.0,
                Decimal("3.14159"),
                Decimal("-0.000"),
                True,
                False,
                datetime(2026, 12, 7, 10, 20, 30),
                datetime(2026, 12, 7, 10, 20, 30, 123456, tzinfo=UTC),
                date(2026, 12, 7),
                time(10, 20, 30),
                timedelta(days=3, seconds=7),
                b"\x00\xffbytes",
            ]
        )
    )


def _bnode(rng: random.Random) -> BNode:
    return (
        BNode()
        if rng.random() < 0.5
        else BNode(_text(rng, [*"abcXYZ019_-"], 10) or "b")
    )


def _value(term: Any) -> Any:
    if isinstance(term, float) and math.isnan(term):
        return "nan"
    if isinstance(term, Decimal) and term.is_nan():
        return repr(term)
    if hasattr(term, "toxml"):
        return term.toxml()
    if hasattr(term, "toString"):
        return term.toString()
    return term


def _decode(decoder: Any, wire: str) -> tuple[str, Any]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            return "ok", decoder(wire)
        except Exception as exc:  # noqa: BLE001 - the same failure is part of "the same"
            return "raised", type(exc)


def assert_same(fast: Any, slow: Any, wire: str) -> None:
    assert type(fast) is type(slow), wire
    assert str(fast) == str(slow), wire
    assert hash(fast) == hash(slow), wire
    if isinstance(slow, Literal):
        assert fast.language == slow.language, wire
        assert fast.datatype == slow.datatype, wire
        assert type(fast.datatype) is type(slow.datatype), wire
        assert fast.ill_typed == slow.ill_typed, wire
        assert type(fast.value) is type(slow.value), wire
        assert _value(fast.value) == _value(slow.value), wire
        assert fast.n3() == slow.n3(), wire


def _check(wire: str) -> None:
    fast, slow = _decode(term_from_n3, wire), _decode(from_n3, wire)
    assert fast[0] == slow[0], wire
    if slow[0] == "raised":
        assert fast[1] is slow[1], wire
    else:
        assert_same(fast[1], slow[1], wire)


def _wire(term: Any) -> str:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return term.n3()


def test_iris_the_engine_sends_decode_as_from_n3_does() -> None:
    rng = random.Random(_SEED)
    for _ in range(_ROUNDS):
        _check(_wire(_iri(rng)))


def test_literals_the_engine_sends_decode_as_from_n3_does() -> None:
    rng = random.Random(_SEED + 1)
    for _ in range(_ROUNDS * 3):
        _check(_wire(_literal(rng)))


def test_blank_nodes_the_engine_sends_decode_as_from_n3_does() -> None:
    rng = random.Random(_SEED + 2)
    for _ in range(_ROUNDS):
        _check(_wire(_bnode(rng)))


@pytest.mark.parametrize(
    "wire",
    [
        # Escapes in IRIs and datatypes: unicode-escape decoding, the fallback's.
        f"<http://example.org/{_BS}u00e9>",
        f"<http://example.org/a{_BS}{_BS}b>",
        f'"x"^^<http://example.org/{_BS}u00e9>',
        # Literals whose escapes are only quotes, and those with more.
        f'"say {_BS}"hi{_BS}""',
        f'"say {_BS}"hi{_BS}""@en',
        f'"ends with {_BS}{_BS}"',
        f'"{_BS}{_BS}{_BS}""',
        f'"tab{_BS}there"',
        f'"{_BS}x41"',
        f'"caf{_BS}u00e9"',
        f'"emoji {_BS}U0001F600"',
        '"""multi\nline"""',
        '"""multi\nline"""@fr',
        '"""multi\nline \\"""',
        '"""a""\nb"""',
        '""""x\ny"""',
        '""',
        '""@en',
        '"x"@',
        '"x"^^',
        '"x"^^xsd:integer',
        '"x" ^^<http://example.org/t>',
        '"x"@en^^<http://example.org/t>',
        '"x"@123',
        '"unterminated',
        '"',
        # Forms the engine never sends, read by from_n3's other branches.
        "42",
        "-1.5",
        "1e3",
        "true",
        "false",
        "rdfs:label",
        "_:",
        "_:b0",
        "b0",
        "<>",
        "<",
        "",
    ],
)
def test_edge_forms_decode_as_from_n3_does(wire: str) -> None:
    _check(wire)


def test_a_literal_of_every_datatype_and_lexical_form_decodes_as_from_n3_does() -> None:
    for datatype in _DATATYPES:
        for lexical in _LEXICAL:
            _check(_wire(Literal(lexical, datatype=datatype)))


@pytest.mark.parametrize(
    "term",
    [
        URIRef("http://ontology.naas.ai/graph/sales-é"),
        Literal("Sales graph"),
        Literal("bonjour", lang="fr"),
        Literal('a "quoted" label'),
        Literal("multi\nline description"),
        Literal(42),
        Literal(datetime(2026, 12, 7, 10, 20, 30)),
        Literal("x", datatype=URIRef("http://example.org/t")),
        BNode("b0"),
    ],
)
def test_the_common_forms_never_reach_from_n3(term: Any, monkeypatch) -> None:
    from naas_abi_core.services.triple_store.adapters import triple_store_n3_terms

    def refuse(_value: str) -> None:
        raise AssertionError("from_n3 called")

    monkeypatch.setattr(triple_store_n3_terms, "from_n3", refuse)
    wire = term.n3()
    assert_same(term_from_n3(wire), from_n3(wire), wire)
