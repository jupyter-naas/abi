import hashlib
import json
from contextlib import contextmanager
from datetime import UTC, datetime

import pytest
from naas_abi_core.services.document.adapters.secondary.document_sql import DocumentSQL
from naas_abi_core.services.document.DocumentPort import (
    CollectionSpec,
    FieldSpec,
    IndexSpec,
)


class Compiler(DocumentSQL):
    @contextmanager
    def transaction(self, *, write=False):
        raise AssertionError("Compiler unit tests must not access a database")
        yield  # pragma: no cover


@pytest.fixture(params=[False, True], ids=["sqlite", "postgresql"])
def compiler(request):
    return Compiler(
        postgres=request.param, documents="documents", collections="collections"
    )


def test_predicate_values_are_bound_and_literal_names_are_escaped(compiler):
    params = []
    value = "'; DROP TABLE documents; --"
    predicate = compiler.predicates([("a'quote%", "eq", value)], params)
    assert value not in predicate
    assert "a''quote" in predicate
    assert any(value in parameter for parameter in params)
    if compiler.pg:
        assert "quote%%" in predicate


def test_declarations_merge_additively_and_reject_type_changes(compiler):
    old = CollectionSpec(
        name="records",
        fields=(FieldSpec(name="x", type="int", unique=True),),
        unique_together=(("x", "y"),),
    )
    new = CollectionSpec(
        name="records", fields=(FieldSpec(name="x", type="int", indexed=True),)
    )
    merged = compiler.merge_spec(old, new)
    assert merged.fields[0].indexed and merged.fields[0].unique
    assert merged.unique_together == old.unique_together
    assert compiler.merge_spec(merged, CollectionSpec(name="records")) == merged
    with pytest.raises(ValueError, match="Cannot change declared type"):
        compiler.merge_spec(
            old,
            CollectionSpec(
                name="records", fields=(FieldSpec(name="x", type="string"),)
            ),
        )


def test_index_identifiers_are_bounded_and_namespace_specific(compiler):
    names = {
        compiler.index_name(namespace, "records", ("quoted'field",), unique)
        for namespace in ("one", "two")
        for unique in (False, True)
    }
    assert len(names) == 4
    assert all(len(name) < 63 and name.replace("_", "").isalnum() for name in names)


def test_compound_uniqueness_redeclaration_ignores_field_order(compiler):
    old = CollectionSpec(name="records", unique_together=(("team", "slug"),))
    new = CollectionSpec(name="records", unique_together=(("slug", "team"),))
    assert compiler.merge_spec(old, new) == old


def test_unique_field_index_is_bounded_and_sparse_on_postgresql(compiler):
    spec = CollectionSpec(
        name="records", fields=(FieldSpec(name="x", type="string", unique=True),)
    )
    _, statement = compiler.index_statements("namespace", spec)[0]
    if compiler.pg:
        # A fixed-width hash keeps the B-tree entry bounded for arbitrarily
        # long values; NULLIF still exempts missing/null fields (sparse).
        assert "sha256(" in statement
        assert "NULLIF" in statement
    else:
        assert "document_json_key_v2" in statement


def test_sort_parts_is_a_named_tuple(compiler):
    parts = compiler.sort_parts("x")
    assert (parts.rank, parts.numeric, parts.text) == tuple(parts)
    bounded = parts._replace(text=f"left({parts.text}, 256)")
    assert bounded.rank == parts.rank and bounded.text != parts.text


def test_in_predicate_narrows_with_gin_hint_only_on_postgresql(compiler):
    params: list = []
    predicate = compiler.predicates([("x", "in", ["a", "b"])], params)
    if compiler.pg:
        assert predicate.count("data @> CAST(") == 2
    else:
        assert "data @>" not in predicate


def test_nin_and_empty_in_predicates_never_add_a_gin_hint(compiler):
    for where in ([("x", "nin", ["a", "b"])], [("x", "in", [])]):
        params: list = []
        predicate = compiler.predicates(where, params)
        assert "data @>" not in predicate


# The specs of the stores made before compound indexes, and the SHA-256 of
# their index statements as that code wrote them: an existing index keeps its
# SQL (and fingerprint), so no store rebuilds one.
LEGACY_SPECS = [
    CollectionSpec(
        name="people",
        fields=(
            FieldSpec(name="email", type="string", unique=True),
            FieldSpec(name="age", type="int", indexed=True),
        ),
        unique_together=(("first", "last"),),
    ),
    CollectionSpec(
        name="tasks",
        partition_key="project",
        fields=(
            FieldSpec(name="project", type="string"),
            FieldSpec(name="slug", type="string", unique=True),
            FieldSpec(name="stage", type="string", indexed=True),
        ),
        unique_together=(("stage", "rank"),),
    ),
]
LEGACY_INDEX_SQL = {
    False: "c815f5b1557e6c86c17d38d4b1f68027248bae30404d31c0b5ae67604333c6ea",
    True: "baffbf467be2f1b585cbdeab9665f484f541067cc47dc132406dff9c53f072a1",
}

CARD_FIELDS = (
    FieldSpec(name="project", type="string"),
    FieldSpec(name="stage", type="string", indexed=True),
    FieldSpec(name="lane", type="int"),
    FieldSpec(name="rank", type="float"),
)
COLUMN = IndexSpec(equal=("project", "stage"), sort="rank")
CARDS = CollectionSpec(name="cards", fields=CARD_FIELDS, indexes=(COLUMN,))
PARTITIONED = CARDS.model_copy(update={"partition_key": "project"})


def test_existing_index_kinds_keep_their_sql(compiler):
    statements = [compiler.index_statements("module", spec) for spec in LEGACY_SPECS]
    assert (
        hashlib.sha256(json.dumps(statements).encode()).hexdigest()
        == LEGACY_INDEX_SQL[compiler.pg]
    )


def test_a_compound_index_adds_one_statement_and_never_takes_another_name(compiler):
    spec = CollectionSpec(
        name="cards",
        fields=CARD_FIELDS,
        unique_together=(("project", "stage", "rank"),),
    )
    before = compiler.index_statements("module", spec)
    after = compiler.index_statements(
        "module", spec.model_copy(update={"indexes": (COLUMN,)})
    )
    assert after[: len(before)] == before
    [(name, statement)] = after[len(before) :]
    assert name not in {other for other, _ in before}
    assert name == compiler.index_name(
        "module", "cards", ("project", "stage", "rank"), "sorted"
    )
    assert statement.startswith(f"CREATE INDEX IF NOT EXISTS {name} ON documents (")
    assert statement.endswith("WHERE namespace = 'module' AND collection = 'cards'")
    collation = '"C"' if compiler.pg else "BINARY"
    assert f"id COLLATE {collation}) WHERE" in statement
    if compiler.pg:
        # One bounded key per equality field, the bounded sort text.
        assert statement.count("sha256(") == 2
        assert "trim_scale(" in statement
        assert "left(" in statement
    else:
        assert statement.count("document_json_key_v2(") == 2


def test_the_partition_key_of_an_index_is_the_partition_column(compiler):
    [(_, statement)] = [
        item
        for item in compiler.index_statements("module", PARTITIONED)
        if "_eq" not in item[0]
    ][-1:]
    assert statement.split("(", 1)[1].startswith("partition, ")


def test_index_declarations_merge_additively_in_declaration_order(compiler):
    other = IndexSpec(equal=("lane",), sort="rank")
    old = CARDS
    merged = compiler.merge_spec(
        old, CollectionSpec(name="cards", indexes=(other, COLUMN, other))
    )
    assert merged.indexes == (COLUMN, other)
    assert compiler.merge_spec(merged, CollectionSpec(name="cards")) == merged
    assert compiler.merge_spec(merged, merged) == merged
    with pytest.raises(ValueError, match="declared type"):
        compiler.merge_spec(
            old,
            CollectionSpec(
                name="cards", indexes=(IndexSpec(equal=("lane",), sort="title"),)
            ),
        )


@pytest.mark.parametrize(
    "where, order_by, chosen",
    [
        ([("project", "eq", "p"), ("stage", "eq", "s")], ("rank", "asc"), 0),
        ([("stage", "eq", "s"), ("project", "eq", "p")], ("rank", "desc"), 0),
        ([("project", "eq", "p"), ("stage", "eq", "s")], None, 0),
        (
            [("project", "eq", "p"), ("stage", "eq", 3), ("lane", "gt", 1)],
            ("rank", "asc"),
            0,
        ),
        ([("project", "eq", "p")], ("rank", "asc"), None),
        ([("project", "eq", "p"), ("stage", "eq", None)], ("rank", "asc"), None),
        ([("project", "eq", "p"), ("stage", "eq", ["s"])], ("rank", "asc"), None),
        ([("project", "eq", "p"), ("stage", "in", ["s"])], ("rank", "asc"), None),
        ([("project", "eq", "p"), ("stage", "eq", "s")], ("lane", "asc"), None),
        # The most equality fields win, then the first declared.
        (
            [("project", "eq", "p"), ("stage", "eq", "s"), ("lane", "eq", 1)],
            ("rank", "asc"),
            2,
        ),
        ([("lane", "eq", 1), ("stage", "eq", "s")], ("rank", "asc"), 1),
    ],
)
def test_the_covering_index_of_a_query(compiler, where, order_by, chosen):
    indexes = (
        COLUMN,
        IndexSpec(equal=("lane",), sort="rank"),
        IndexSpec(equal=("project", "stage", "lane"), sort="rank"),
        IndexSpec(equal=("stage",), sort="rank"),
    )
    spec = CARDS.model_copy(update={"indexes": indexes})
    index = compiler.covering_index(spec, where, order_by)
    assert index == (None if chosen is None else indexes[chosen])


def test_a_partition_key_covers_only_with_a_string(compiler):
    where = [("project", "eq", 5), ("stage", "eq", "s")]
    assert compiler.covering_index(PARTITIONED, where, None) is None
    assert compiler.covering_index(CARDS, where, None) == COLUMN


@pytest.mark.parametrize(
    "where",
    [
        [("project", "eq", "p")],
        [("project", "eq", "p"), ("stage", "ne", "s")],
        [("project", "eq", "p"), ("stage", "eq", None), ("rank", "gt", 2)],
        [("stage", "eq", "s"), ("lane", "in", [1, 2])],
    ],
)
def test_a_query_no_index_covers_keeps_its_sql(compiler, where):
    for spec in (CARDS, PARTITIONED):
        plain = spec.model_copy(update={"indexes": ()})
        assert compiler.covering_index(spec, where, ("rank", "asc")) is None
        compiled, params = [], []
        for each in (plain, spec):
            bound: list = []
            compiled.append(
                compiler.predicates(
                    where, bound, each, compiler.covering_index(each, where, None)
                )
            )
            params.append(bound)
        assert compiled[0] == compiled[1] and params[0] == params[1]


def test_a_covered_eq_takes_the_form_of_the_index_keys(compiler):
    where = [
        ("project", "eq", "p"),
        ("stage", "eq", datetime(2026, 1, 1, tzinfo=UTC)),
        ("lane", "eq", 1),
    ]
    params: list = []
    clause = compiler.predicates(where, params, CARDS, COLUMN)
    plain: list = []
    before = compiler.predicates(where, plain, CARDS)
    if compiler.pg:
        assert "data @>" not in clause.split("(data -> 'lane')")[0]
        assert clause.count("data @>") == 1  # lane keeps its form
        assert clause.count("sha256(") == 4  # project and stage, both sides
        assert "COALESCE" in before and "COALESCE" in clause  # lane
    else:
        # SQLite's eq already has the form of the index keys.
        assert (clause, params) == (before, plain)


def test_a_covered_order_puts_the_bounded_text_before_the_full_text(compiler):
    parts, placeholders, values = compiler.order_keys(
        ("rank", "asc"), COLUMN, [3, 0, "r1", "t1"]
    )
    plain = compiler.order_keys(("rank", "asc"), None, [3, 0, "r1", "t1"])
    if compiler.pg:
        rank, numeric, text = compiler.sort_parts("rank")
        assert parts == [rank, numeric, f"left({text}, 256)", text, 'id COLLATE "C"']
        assert values == [3, "0", "r1", "r1", "t1"]
        assert placeholders[2] == "left(%s, 256)"
    else:
        assert (parts, placeholders, values) == plain
    assert compiler.order_keys(None, COLUMN, ["t1"]) == compiler.order_keys(
        None, None, ["t1"]
    )


def test_a_range_on_text_bounds_the_index_prefix_on_postgresql_only(compiler):
    """A PostgreSQL field index holds the text's first characters, not the text: a range
    bounds them too, so the index scans the range, not every entry (#1916). Numbers compare
    on the numeric part, which the index holds whole."""
    from datetime import UTC, datetime

    at = datetime(2026, 12, 8, tzinfo=UTC)
    params = []
    clause = compiler.predicates(
        [("timestamp", "gte", at), ("timestamp", "lt", at), ("seq", "gt", 3)], params
    )
    prefix = compiler.index_text(compiler.sort_parts("timestamp").text)
    numeric = compiler.sort_parts("timestamp").numeric
    if compiler.pg:
        assert f"{prefix} >= left(%s, 256)" in clause
        assert f"{prefix} <= left(%s, 256)" in clause
        assert f"{numeric} = 0" in clause
        assert compiler.index_text(compiler.sort_parts("seq").text) not in clause
        # Each placeholder's value, in order: rank, the time, the time again (its prefix).
        stamp = "2026-12-08T00:00:00.000000+00:00"
        assert params[:3] == [4, stamp, stamp]
        assert params[3:6] == [4, stamp, stamp]
        assert clause.count("%s") == len(params)
    else:
        assert "left(" not in clause
        assert clause.count("?") == len(params)


def test_the_index_holds_the_prefix_queries_repeat(compiler):
    spec = CollectionSpec(
        name="records", fields=(FieldSpec(name="at", type="datetime", indexed=True),)
    )
    statement = compiler.index_statements("module", spec)[0][1]
    prefix = compiler.index_text(compiler.sort_parts("at").text)
    assert (prefix in statement) is compiler.pg
