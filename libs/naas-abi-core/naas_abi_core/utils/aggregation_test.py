from datetime import UTC, datetime, timedelta, timezone

import pytest

from naas_abi_core.engine.nats_aggregation import (
    decode_aggregation,
    decode_groupings,
    encode_aggregation,
    encode_groupings,
)
from naas_abi_core.utils.aggregation import (
    Aggregation,
    Group,
    Grouping,
    Key,
    fold,
    paths_of,
    validate_groupings,
    validate_limit,
)

T0 = datetime(2026, 12, 26, 10, tzinfo=UTC)
AT, KIND, N = ("at",), ("kind",), ("data", "n")


def groups(aggregation: Aggregation, i: int = 0) -> dict:
    return {group.keys: group for group in aggregation.groupings[i]}


def test_each_grouping_counts_dates_and_ranks_its_own_groups_in_one_pass():
    groupings = (
        Grouping(quantile_of=N, quantile=0.5),
        Grouping(by=(Key(KIND),), latest=AT, quantile_of=N, quantile=0.95),
    )
    assert paths_of(groupings) == (N, KIND, AT)
    rows = [(n, "a" if n < 4 else "b", T0 + timedelta(minutes=n)) for n in range(1, 6)]
    figures = fold(rows, groupings, None)
    assert figures.groupings[0] == (Group((), 5, None, 3),)
    assert groups(figures, 1) == {
        ("a",): Group(("a",), 3, T0 + timedelta(minutes=3), 3),
        ("b",): Group(("b",), 2, T0 + timedelta(minutes=5), 5),
    }
    assert figures.truncated is False


def test_a_date_groups_by_the_start_of_its_step_whatever_its_offset():
    key = Key(AT, since=T0, step_seconds=60)
    paris = timezone(timedelta(hours=1))
    dates = [T0, T0 + timedelta(seconds=59.999999), T0 + timedelta(seconds=60)]
    rows = [(date.astimezone(paris),) for date in dates] + [("not a date",), (None,)]
    found = groups(fold(rows, (Grouping(by=(key,)),), None))
    assert {keys[0]: group.count for keys, group in found.items()} == {
        T0: 2,
        T0 + timedelta(seconds=60): 1,
        None: 2,
    }


def test_a_boolean_is_not_the_number_it_equals_and_containers_group_as_none():
    rows = [(True,), (1,), (1.0,), ([1],), ({"a": 1},), (b"x",), (None,)]
    found = fold(rows, (Grouping(by=(Key(N),), quantile_of=N),), None).groupings[0]
    assert [(g.keys, type(g.keys[0]), g.count, g.quantile) for g in found] == [
        ((True,), bool, 1, None),
        ((1,), int, 2, 1),
        ((None,), type(None), 4, None),
    ]


def test_past_the_limit_the_figures_are_of_the_first_rows_and_say_so():
    grouping = (Grouping(quantile_of=N, quantile=1),)
    assert fold([(1,), (2,)], grouping, 2) == Aggregation(((Group((), 2, None, 2),),))
    assert fold([(1,), (2,), (3,)], grouping, 2) == Aggregation(
        ((Group((), 2, None, 2),),), truncated=True
    )
    assert fold([], grouping, 2) == Aggregation(((),))


@pytest.mark.parametrize(
    "groupings",
    [
        (),
        (Grouping(),) * 17,
        (Grouping(quantile=0),),
        (Grouping(quantile=1.5),),
        (Grouping(by=(Key(()),)),),
        (Grouping(latest=("",)),),
        (Grouping(latest=("a\x00",)),),
        (Grouping(by=(Key(AT, since=T0),)),),
        (Grouping(by=(Key(AT, since=T0.replace(tzinfo=None), step_seconds=1),)),),
        (Grouping(by=(Key(AT, since=T0, step_seconds=0),)),),
        (Grouping(by=tuple(Key((str(i),)) for i in range(33))),),
    ],
)
def test_groupings_that_mean_nothing_are_refused(groupings):
    with pytest.raises(ValueError):
        validate_groupings(groupings)


def test_a_limit_is_a_positive_integer_or_none():
    validate_limit(None)
    validate_limit(1)
    for limit in (0, -1, True, 1.5):
        with pytest.raises(ValueError):
            validate_limit(limit)


def test_groupings_and_figures_cross_the_wire_unchanged():
    groupings = (
        Grouping(),
        Grouping(
            by=(Key(AT, since=T0, step_seconds=60), Key(N)),
            latest=AT,
            quantile_of=N,
            quantile=0.5,
        ),
    )
    assert decode_groupings(encode_groupings(groupings)) == groupings
    keys = ("text", 2, 2.5, True, T0, None)
    figures = Aggregation(((), (Group(keys, 3, T0, 1.5), Group((), 1))), truncated=True)
    decoded = decode_aggregation(encode_aggregation(figures))
    assert decoded == figures
    assert [type(key) for key in decoded.groupings[1][0].keys] == [
        type(key) for key in keys
    ]
