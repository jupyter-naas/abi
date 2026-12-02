from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.schedules.domain.titles import run_title

NOW = datetime(2026, 10, 26, 8, 0, 5, tzinfo=UTC)
MONDAY_8_PARIS = datetime(2026, 10, 26, 7, 0, tzinfo=UTC)


def test_a_run_s_title_ends_with_its_due_time_s_date_in_the_schedule_s_zone():
    assert (
        run_title("Security audit", MONDAY_8_PARIS, "Europe/Paris", NOW, repeats=False)
        == "Security audit · 26 Oct"
    )


def test_the_date_is_the_one_of_the_zone_not_of_utc():
    late = datetime(2026, 10, 26, 23, 30, tzinfo=UTC)  # already the 27th in Paris

    assert (
        run_title("Audit", late, "Europe/Paris", NOW, repeats=False) == "Audit · 27 Oct"
    )
    assert (
        run_title("Audit", late, "America/New_York", NOW, repeats=False)
        == "Audit · 26 Oct"
    )


def test_the_time_comes_too_when_the_expression_can_be_due_more_than_once_a_day():
    assert (
        run_title("Check", MONDAY_8_PARIS, "Europe/Paris", NOW, repeats=True)
        == "Check · 26 Oct 08:00"
    )
    assert (
        run_title(
            "Check", datetime(2026, 10, 26, 13, 5, tzinfo=UTC), "UTC", NOW, repeats=True
        )
        == "Check · 26 Oct 13:05"
    )


def test_the_day_has_no_zero_in_front_and_the_month_is_english_whatever_the_machine_speaks():
    assert (
        run_title(
            "A",
            datetime(2026, 3, 4, tzinfo=UTC),
            "UTC",
            datetime(2026, 3, 5, tzinfo=UTC),
            repeats=False,
        )
        == "A · 4 Mar"
    )
    assert (
        run_title(
            "A",
            datetime(2026, 5, 1, tzinfo=UTC),
            "UTC",
            datetime(2026, 5, 5, tzinfo=UTC),
            repeats=False,
        )
        == "A · 1 May"
    )


def test_the_year_comes_when_it_is_not_the_current_one():
    due = datetime(2027, 1, 4, 7, 0, tzinfo=UTC)
    now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)

    assert (
        run_title("Audit", due, "Europe/Paris", now, repeats=False)
        == "Audit · 4 Jan 2027"
    )
    assert (
        run_title("Audit", due, "Europe/Paris", now, repeats=True)
        == "Audit · 4 Jan 2027 08:00"
    )
    assert (
        run_title(
            "Audit", datetime(2025, 12, 29, 7, tzinfo=UTC), "UTC", NOW, repeats=False
        )
        == "Audit · 29 Dec 2025"
    )


def test_the_current_year_is_the_one_of_the_zone_where_the_run_happens():
    due = datetime(2026, 12, 31, 23, 30, tzinfo=UTC)  # 1 January 2027 in Paris
    now = datetime(2026, 12, 31, 23, 31, tzinfo=UTC)

    assert (
        run_title("Audit", due, "Europe/Paris", now, repeats=False) == "Audit · 1 Jan"
    )
    assert run_title("Audit", due, "UTC", now, repeats=False) == "Audit · 31 Dec"


@pytest.mark.parametrize("title", ["Audit", "  Audit  "])
def test_the_template_s_title_is_kept_as_it_is_saved(title):
    assert run_title(
        title.strip(), MONDAY_8_PARIS, "UTC", NOW, repeats=False
    ).startswith("Audit · ")
