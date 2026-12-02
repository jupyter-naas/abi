"""Generic tests every CronRules adapter must pass. Subclass and provide a `cron` fixture."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from naas_abi_core.services.work.schedules.domain.models import InvalidSchedule

PARIS = "Europe/Paris"


def utc(
    year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0
) -> datetime:
    return datetime(year, month, day, hour, minute, second, tzinfo=UTC)


def due(
    cron, expression: str, timezone: str, after: datetime, count: int = 3
) -> list[datetime]:
    return cron.due(expression, timezone, after, count)


class CronRulesContract:
    @pytest.mark.parametrize(
        "expression",
        [
            "0 8 * * 1",
            "*/15 9-17 * * mon-fri",
            "0 0 1 jan,JUL *",
            "5,35 */6 1-15/2 * 0",
            "  30   4  *  *  7 ",
            "0 0 29 2 *",
            "@hourly",
            "@daily",
            "@weekly",
            "@monthly",
            "@yearly",
            "@annually",
            "@WEEKLY",
        ],
    )
    def test_an_expression_the_work_service_reads_is_accepted(self, cron, expression):
        cron.check(expression, "UTC")

    @pytest.mark.parametrize(
        ("expression", "reason"),
        [
            ("", "five fields"),
            ("   ", "five fields"),
            ("0 8 * *", "has 4"),
            ("0 8 * * * *", "Seconds aren't supported"),
            ("0 0 8 * * 1 2026", "five fields"),
            ("@reboot", "@reboot"),
            ("@every 5m", "@every"),
            ("@midnight", "@midnight"),
            ("60 * * * *", "minute"),
            ("* 24 * * *", "hour"),
            ("* * 0 * *", "day of month"),
            ("* * 32 * *", "day of month"),
            ("* * * 13 *", "month"),
            ("* * * 0 *", "month"),
            ("* * * * 8", "day of week"),
            ("a * * * *", "'a'"),
            ("* * * foo *", "'foo'"),
            ("*/0 * * * *", "step"),
            ("*/-1 * * * *", "'-1'"),
            ("5-1 * * * *", "5-1"),
            ("1,,2 * * * *", "empty"),
            ("1- * * * *", "'1-'"),
            ("? * * * *", "'?'"),
            ("* * L * *", "'L'"),
            ("* * * * 1#2", "'1#2'"),
            ("0 0 30 2 *", "never due"),
            ("0 0 31 4,6,9,11 *", "never due"),
        ],
    )
    def test_a_wrong_expression_is_refused_with_what_is_wrong(
        self, cron, expression, reason
    ):
        with pytest.raises(InvalidSchedule) as refused:
            cron.check(expression, "UTC")

        assert reason in str(refused.value)

    @pytest.mark.parametrize(
        "timezone", ["", "Mars/Olympus", "paris", "/etc/localtime", "../UTC"]
    )
    def test_a_zone_that_is_not_an_iana_name_is_refused(self, cron, timezone):
        with pytest.raises(InvalidSchedule, match="time zone"):
            cron.check("@daily", timezone)
        with pytest.raises(InvalidSchedule, match="time zone"):
            cron.due("@daily", timezone, utc(2026, 10, 18))

    def test_every_monday_at_8_in_paris_follows_both_daylight_saving_changes(
        self, cron
    ):
        # Spring: Paris goes from UTC+1 to UTC+2 on Sunday 29 March 2026.
        spring = due(cron, "0 8 * * 1", PARIS, utc(2026, 3, 22), 3)
        assert spring == [utc(2026, 3, 23, 7), utc(2026, 3, 30, 6), utc(2026, 4, 6, 6)]
        # Autumn: back to UTC+1 on Sunday 25 October 2026.
        autumn = due(cron, "0 8 * * 1", PARIS, utc(2026, 10, 12), 3)
        assert autumn == [
            utc(2026, 10, 12, 6),
            utc(2026, 10, 19, 6),
            utc(2026, 10, 26, 7),
        ]

    def test_a_due_time_is_strictly_after_the_instant_asked_from(self, cron):
        first = utc(2026, 10, 19, 6)

        assert due(cron, "0 8 * * 1", PARIS, first - timedelta(seconds=1), 1) == [first]
        assert due(cron, "0 8 * * 1", PARIS, first, 1) == [
            utc(2026, 10, 26, 7)
        ]  # the clocks went back in between

    def test_due_times_come_as_utc_instants_whatever_the_zone_of_the_instant_given(
        self, cron
    ):
        after = datetime(2026, 10, 18, 20, 0, tzinfo=timezone(timedelta(hours=-5)))
        [first] = due(cron, "@daily", "America/New_York", after, 1)

        assert first == utc(
            2026, 10, 19, 4
        )  # midnight in New York, UTC-4 until 1 November
        assert first.utcoffset() == timedelta(0)

    @pytest.mark.parametrize(
        ("macro", "expected"),
        [
            (
                "@hourly",
                [utc(2026, 10, 14, 11), utc(2026, 10, 14, 12), utc(2026, 10, 14, 13)],
            ),
            ("@daily", [utc(2026, 10, 15), utc(2026, 10, 16), utc(2026, 10, 17)]),
            # Sunday 00:00. 18 October 2026 is a Sunday.
            ("@weekly", [utc(2026, 10, 18), utc(2026, 10, 25), utc(2026, 11, 1)]),
            ("@monthly", [utc(2026, 11, 1), utc(2026, 12, 1), utc(2027, 1, 1)]),
            ("@yearly", [utc(2027, 1, 1), utc(2028, 1, 1), utc(2029, 1, 1)]),
            ("@annually", [utc(2027, 1, 1), utc(2028, 1, 1), utc(2029, 1, 1)]),
        ],
    )
    def test_a_macro_means_what_it_does_everywhere(self, cron, macro, expected):
        assert due(cron, macro, "UTC", utc(2026, 10, 14, 10, 30)) == expected

    def test_a_macro_is_due_as_its_expression_is(self, cron):
        after = utc(2026, 1, 1)
        for macro, expression in [
            ("@hourly", "0 * * * *"),
            ("@daily", "0 0 * * *"),
            ("@weekly", "0 0 * * 0"),
            ("@monthly", "0 0 1 * *"),
            ("@yearly", "0 0 1 1 *"),
        ]:
            assert due(cron, macro, PARIS, after, 30) == due(
                cron, expression, PARIS, after, 30
            )

    def test_lists_ranges_and_steps(self, cron):
        assert due(cron, "5,35 9 * * *", "UTC", utc(2026, 10, 14, 9, 5), 3) == [
            utc(2026, 10, 14, 9, 35),
            utc(2026, 10, 15, 9, 5),
            utc(2026, 10, 15, 9, 35),
        ]
        assert due(cron, "*/20 * * * *", "UTC", utc(2026, 10, 14, 10, 1), 3) == [
            utc(2026, 10, 14, 10, 20),
            utc(2026, 10, 14, 10, 40),
            utc(2026, 10, 14, 11, 0),
        ]
        assert due(cron, "10-30/10 8 * * *", "UTC", utc(2026, 10, 14), 4) == [
            utc(2026, 10, 14, 8, 10),
            utc(2026, 10, 14, 8, 20),
            utc(2026, 10, 14, 8, 30),
            utc(2026, 10, 15, 8, 10),
        ]
        assert due(cron, "0 8-9/2,20 * * *", "UTC", utc(2026, 10, 14), 3) == [
            utc(2026, 10, 14, 8),
            utc(2026, 10, 14, 20),
            utc(2026, 10, 15, 8),
        ]

    def test_a_step_from_a_start_runs_to_the_end_of_the_field(self, cron):
        assert due(cron, "40/10 8 * * *", "UTC", utc(2026, 10, 14), 4) == [
            utc(2026, 10, 14, 8, 40),
            utc(2026, 10, 14, 8, 50),
            utc(2026, 10, 15, 8, 40),
            utc(2026, 10, 15, 8, 50),
        ]

    def test_month_and_day_names_and_numbers_are_the_same_whatever_their_case(
        self, cron
    ):
        after = utc(2026, 1, 1)

        assert due(cron, "0 0 1 JAN,Jul mon", "UTC", after, 10) == due(
            cron, "0 0 1 1,7 1", "UTC", after, 10
        )
        assert due(cron, "0 9 * * Mon-Fri", "UTC", after, 10) == due(
            cron, "0 9 * * 1-5", "UTC", after, 10
        )

    def test_sunday_is_0_or_7(self, cron):
        after = utc(2026, 10, 14)
        sundays = [utc(2026, 10, 18, 6), utc(2026, 10, 25, 6), utc(2026, 11, 1, 6)]

        assert due(cron, "0 6 * * 0", "UTC", after) == sundays
        assert due(cron, "0 6 * * 7", "UTC", after) == sundays
        assert due(cron, "0 6 * * sun", "UTC", after) == sundays
        assert due(cron, "0 6 * * 5-7", "UTC", after, 4) == [
            utc(2026, 10, 16, 6),
            utc(2026, 10, 17, 6),
            utc(2026, 10, 18, 6),
            utc(2026, 10, 23, 6),
        ]

    def test_a_day_of_month_and_a_day_of_week_both_given_make_either_one_due(
        self, cron
    ):
        # Friday 13th is any 13th or any Friday, as cron has always read it.
        assert due(cron, "0 0 13 * fri", "UTC", utc(2026, 10, 1), 4) == [
            utc(2026, 10, 2),
            utc(2026, 10, 9),
            utc(2026, 10, 13),
            utc(2026, 10, 16),
        ]
        # One of them a star: both must hold.
        assert due(cron, "0 0 13 * *", "UTC", utc(2026, 10, 1), 2) == [
            utc(2026, 10, 13),
            utc(2026, 11, 13),
        ]
        assert due(cron, "0 0 */10 * fri", "UTC", utc(2026, 10, 1), 2) == [
            utc(2026, 12, 11),
            utc(2027, 1, 1),
        ]

    def test_the_29th_of_february_waits_for_a_leap_year(self, cron):
        assert due(cron, "0 0 29 2 *", "UTC", utc(2026, 10, 18), 2) == [
            utc(2028, 2, 29),
            utc(2032, 2, 29),
        ]

    def test_a_due_time_a_spring_change_skips_is_due_once_just_after_the_change(
        self, cron
    ):
        # 02:30 does not exist in Paris on 29 March 2026: clocks go from 02:00 to 03:00.
        assert due(cron, "30 2 * * *", PARIS, utc(2026, 3, 27, 12), 4) == [
            utc(2026, 3, 28, 1, 30),  # 02:30 CET
            utc(2026, 3, 29, 1, 30),  # shifted: 03:30 CEST
            utc(2026, 3, 30, 0, 30),  # 02:30 CEST
            utc(2026, 3, 31, 0, 30),
        ]

    def test_two_due_times_the_spring_change_skips_do_not_run_twice_at_once(self, cron):
        got = due(cron, "30 2,3 * * *", PARIS, utc(2026, 3, 28, 12), 3)

        assert got == [
            utc(2026, 3, 29, 1, 30),
            utc(2026, 3, 30, 0, 30),
            utc(2026, 3, 30, 1, 30),
        ]

    def test_a_due_time_an_autumn_change_repeats_is_due_once(self, cron):
        # 02:30 happens twice in Paris on 25 October 2026 (CEST, then CET): one run, at the first.
        assert due(cron, "30 2 * * *", PARIS, utc(2026, 10, 23, 12), 4) == [
            utc(2026, 10, 24, 0, 30),
            utc(2026, 10, 25, 0, 30),
            utc(2026, 10, 26, 1, 30),
            utc(2026, 10, 27, 1, 30),
        ]

    def test_every_hour_is_due_once_per_wall_clock_hour_on_the_day_clocks_change(
        self, cron
    ):
        day = [
            d
            for d in due(cron, "0 * * * *", PARIS, utc(2026, 10, 24, 21, 30), 26)
            if d < utc(2026, 10, 25, 23)
        ]

        assert len(day) == 24
        assert len(set(day)) == 24

    def test_latest_is_the_last_due_time_in_the_window(self, cron):
        after, until = utc(2026, 10, 1), utc(2026, 10, 18, 12)

        assert cron.latest("0 8 * * 1", PARIS, after, until) == utc(2026, 10, 12, 6)
        assert cron.latest("@daily", "UTC", after, until) == utc(2026, 10, 18)

    def test_latest_includes_until_and_excludes_after(self, cron):
        monday = utc(2026, 10, 19, 6)

        assert cron.latest("0 8 * * 1", PARIS, utc(2026, 10, 18), monday) == monday
        assert (
            cron.latest("0 8 * * 1", PARIS, monday, monday + timedelta(days=6)) is None
        )

    def test_latest_is_none_when_nothing_was_due_in_the_window(self, cron):
        assert (
            cron.latest("0 8 * * 1", PARIS, utc(2026, 10, 19, 7), utc(2026, 10, 20))
            is None
        )
        assert (
            cron.latest("0 8 * * 1", PARIS, utc(2026, 10, 20), utc(2026, 10, 20))
            is None
        )

    def test_latest_is_the_one_run_a_long_stop_catches_up_with(self, cron):
        # A year of `* * * * *` is half a million due times: only the last is wanted.
        after, until = utc(2025, 10, 18, 9, 30, 20), utc(2026, 10, 18, 9, 30, 20)

        assert cron.latest("* * * * *", "UTC", after, until) == utc(2026, 10, 18, 9, 30)
        assert due(cron, "* * * * *", "UTC", after, 1) == [utc(2025, 10, 18, 9, 31)]

    def test_latest_follows_the_changes_too(self, cron):
        assert cron.latest(
            "30 2 * * *", PARIS, utc(2026, 3, 29, 0), utc(2026, 3, 29, 12)
        ) == utc(2026, 3, 29, 1, 30)
        assert (
            cron.latest(
                "30 2 * * *", PARIS, utc(2026, 10, 25, 0, 40), utc(2026, 10, 25, 12)
            )
            is None
        )

    @pytest.mark.parametrize(
        ("expression", "often"),
        [
            ("0 8 * * 1", False),
            ("@daily", False),
            ("@weekly", False),
            ("@monthly", False),
            ("@yearly", False),
            ("0 8 * * 1-5", False),
            ("@hourly", True),
            ("*/5 * * * *", True),
            ("0 8,20 * * *", True),
            ("0,30 8 * * *", True),
            ("* * * * *", True),
            ("0 */12 * * *", True),
        ],
    )
    def test_it_tells_whether_an_expression_can_be_due_more_than_once_a_day(
        self, cron, expression, often
    ):
        assert cron.repeats(expression) is often
