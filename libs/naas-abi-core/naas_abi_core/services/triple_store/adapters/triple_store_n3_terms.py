"""SELECT bindings read back from rdflib's N3 term syntax, cheaply (#1849).

The NATS primary writes every bound value with ``term.n3()`` (no namespace
manager): ``<iri>``, ``"lexical"``, ``"lexical"@lang``, ``"lexical"^^<datatype>``
(``\"\"\"…\"\"\"`` when the lexical form holds a newline) or ``_:label``. The client
read each one back with ``rdflib.util.from_n3``, which a profile of the API put at
about 10 % of a worker's time.

``term_from_n3`` returns exactly what ``from_n3`` returns. For those forms it
runs the same steps as ``from_n3`` and builds the term with the same constructor
call (``URIRef(iri)``, ``Literal(lexical, lang, datatype)``, ``BNode(label)``), and
it skips only the steps that are the identity on its input: the
``raw-unicode-escape`` / ``unicode-escape`` round trip, which changes a string
only through a backslash. So a backslash sends a term to ``from_n3``, with one
exception: a lexical form whose only backslashes are those of ``\\"`` (the escaped
quote), since ``from_n3`` replaces those first and the rest is then the identity.
Anything else (a prefixed datatype, the shorthand ``42`` / ``true`` forms, an
empty string) goes to ``from_n3`` too. ``triple_store_n3_terms_test`` proves the
equality over a generated corpus.
"""

from __future__ import annotations

from rdflib import BNode, Literal, URIRef
from rdflib.term import Node
from rdflib.util import from_n3

_BACKSLASH = "\\"
_ESCAPED_QUOTE = '\\"'


def term_from_n3(value: str) -> Node | str | None:
    """``rdflib.util.from_n3(value)``, without its decoding for the common forms."""
    first = value[:1]
    if first == "<":
        if _BACKSLASH not in value:
            return URIRef(value[1:-1])
    elif first == '"':
        literal = _literal(value)
        if literal is not None:
            return literal
    elif first == "_" and value.startswith("_:"):
        return BNode(value[2:])
    return from_n3(value)


def _literal(value: str) -> Literal | None:
    """The literal ``from_n3`` reads from ``value``, or None to let it read it."""
    quotes = '"""' if value.startswith('"""') else '"'
    parts = value.rsplit(quotes, 1)
    if len(parts) != 2:
        return None
    lexical, rest = parts
    if _BACKSLASH in rest:
        return None
    lexical = lexical[len(quotes) :]
    if _BACKSLASH in lexical:
        lexical = lexical.replace(_ESCAPED_QUOTE, '"')
        if _BACKSLASH in lexical:
            return None
    datatype_at = rest.rfind("^^")
    if datatype_at >= 0:
        datatype = rest[datatype_at + 2 :]
        if datatype[:1] != "<":
            return None
        return Literal(lexical, None, URIRef(datatype[1:-1]))
    language = rest[1:] if rest.startswith("@") else None
    return Literal(lexical, language, None)


__all__ = ["term_from_n3"]
