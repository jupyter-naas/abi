"""CronRules without a library: the five fields cron has always had, read here, in the standard library's time zones.

Due times are wall-clock times in the schedule's zone. A time the zone never has (clocks going forward) is due just after
the change, at the time it would have had the clocks not moved; a time it has twice (clocks going back) is due at its
first occurrence. Each due time is one run."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from naas_abi_core.services.work.schedules.domain.models import (
    MAX_CRON,
    MAX_ZONE,
    InvalidSchedule,
)

MACROS = {
    "@hourly": "0 * * * *",
    "@daily": "0 0 * * *",
    "@weekly": "0 0 * * 0",
    "@monthly": "0 0 1 * *",
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
}
MONTHS = dict(
    zip(
        [
            "jan",
            "feb",
            "mar",
            "apr",
            "may",
            "jun",
            "jul",
            "aug",
            "sep",
            "oct",
            "nov",
            "dec",
        ],
        range(1, 13),
        strict=True,
    )
)
DAYS = dict(
    zip(["sun", "mon", "tue", "wed", "thu", "fri", "sat"], range(7), strict=True)
)
DAYS_IN_MONTH = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
# An expression due at some time in 30 years is due; one that is not never will be.
HORIZON = timedelta(days=366 * 30)
REFERENCE = datetime(2026, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class Field:
    label: str
    low: int
    high: int
    names: dict[str, int]


MINUTE = Field("minute", 0, 59, {})
HOUR = Field("hour", 0, 23, {})
DAY = Field("day of month", 1, 31, {})
MONTH = Field("month", 1, 12, MONTHS)
WEEKDAY = Field("day of week", 0, 7, DAYS)  # 0 and 7 are both Sunday


@dataclass(frozen=True)
class Parsed:
    minutes: tuple[int, ...]
    hours: tuple[int, ...]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]  # 0 is Sunday
    any_day: bool  # the day of month field starts with a star
    any_weekday: bool

    def on(self, day: date) -> bool:
        """Whether the day is one of the expression's: with a star in either day field, both must hold; with neither,
        either one does."""
        in_month = day.month in self.months
        by_date, by_weekday = (
            day.day in self.days,
            day.isoweekday() % 7 in self.weekdays,
        )
        if self.any_day or self.any_weekday:
            return in_month and by_date and by_weekday
        return in_month and (by_date or by_weekday)

    @property
    def times(self) -> list[tuple[int, int]]:
        return [(hour, minute) for hour in self.hours for minute in self.minutes]


def _number(text: str, field: Field) -> int:
    lowered = text.lower()
    if lowered in field.names:
        return field.names[lowered]
    if not text.isascii() or not text.isdigit():
        raise InvalidSchedule(
            f"Can't read {text!r} in the {field.label} field: use a number{_names(field)}, `*`, a list, a range or a step."
        )
    value = int(text)
    if not field.low <= value <= field.high:
        raise InvalidSchedule(
            f"The {field.label} field has {value}: {field.label}s go from {field.low} to {_last(field)}."
        )
    return value


def _names(field: Field) -> str:
    return " or a name" if field.names else ""


def _last(field: Field) -> int:
    return 6 if field is WEEKDAY else field.high


def _part(part: str, field: Field) -> set[int]:
    if not part:
        raise InvalidSchedule(
            f"The {field.label} field has an empty item: remove the extra comma."
        )
    span, slash, step_text = part.partition("/")
    step = 1
    if slash:
        if not step_text.isascii() or not step_text.isdigit():
            raise InvalidSchedule(
                f"Can't read {step_text!r} as a step in the {field.label} field: a step is a whole number."
            )
        step = int(step_text)
        if step < 1:
            raise InvalidSchedule(
                f"A step must be at least 1, not {step_text} (the {field.label} field)."
            )
    if span == "*":
        start, end = field.low, field.high
    elif "-" in span:
        first, _, last = span.partition("-")
        if not first or not last:
            raise InvalidSchedule(
                f"Can't read {span!r} in the {field.label} field: a range is two values, such as 1-5."
            )
        start, end = _number(first, field), _number(last, field)
        if start > end:
            raise InvalidSchedule(
                f"{span} in the {field.label} field goes backward: a range goes from the lower to the higher."
            )
    else:
        start = _number(span, field)
        end = field.high if slash else start
    return set(range(start, end + 1, step))


def _field(text: str, field: Field) -> set[int]:
    values: set[int] = set()
    for part in text.split(","):
        values |= _part(part, field)
    return values


@lru_cache(maxsize=256)
def parse(expression: str) -> Parsed:
    """Raises InvalidSchedule."""
    text = expression.strip()
    if len(text) > MAX_CRON:
        raise InvalidSchedule(f"An expression is at most {MAX_CRON} characters.")
    if text.startswith("@"):
        if (macro := MACROS.get(text.lower())) is None:
            known = ", ".join(MACROS)
            raise InvalidSchedule(
                f"{text} isn't supported: use five fields, or one of {known}."
            )
        text = macro
    fields = text.split()
    if len(fields) == 6:
        raise InvalidSchedule(
            "Seconds aren't supported: an expression has five fields (minute hour day-of-month month day-of-week), this has 6."
        )
    if len(fields) != 5:
        raise InvalidSchedule(
            f"An expression has five fields (minute hour day-of-month month day-of-week) or is a macro such as @daily; this has {len(fields)}."
        )
    minute, hour, day, month, weekday = fields
    weekdays = {value % 7 for value in _field(weekday, WEEKDAY)}
    return Parsed(
        tuple(sorted(_field(minute, MINUTE))),
        tuple(sorted(_field(hour, HOUR))),
        frozenset(_field(day, DAY)),
        frozenset(_field(month, MONTH)),
        frozenset(weekdays),
        day.startswith("*"),
        weekday.startswith("*"),
    )


def _zone(timezone: str) -> ZoneInfo:
    if not timezone or len(timezone) > MAX_ZONE:
        raise InvalidSchedule("Choose a time zone, such as Europe/Paris.")
    try:
        return ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError, OSError) as unknown:
        raise InvalidSchedule(
            f"{timezone!r} isn't a time zone the work service knows: use an IANA name such as Europe/Paris."
        ) from unknown


def _instants(parsed: Parsed, day: date, zone: ZoneInfo) -> list[datetime]:
    """The day's due times as UTC instants, oldest first, none twice. A time the zone skips takes the offset from before
    the change (fold 0), which puts it just after the change; one it repeats takes the first occurrence."""
    local = datetime(day.year, day.month, day.day)
    found = {
        local.replace(hour=hour, minute=minute, tzinfo=zone).astimezone(UTC)
        for hour, minute in parsed.times
    }
    return sorted(found)


class NativeCron:
    def check(self, expression: str, timezone: str) -> None:
        parsed, zone = parse(expression), _zone(timezone)
        if not self.due(expression, timezone, REFERENCE, 1, parsed=parsed, zone=zone):
            raise InvalidSchedule(
                f"{expression.strip()} is never due: no month it names has a day it names."
            )

    def due(
        self,
        expression: str,
        timezone: str,
        after: datetime,
        count: int = 1,
        *,
        parsed: Parsed | None = None,
        zone: ZoneInfo | None = None,
    ) -> list[datetime]:
        parsed, zone = parsed or parse(expression), zone or _zone(timezone)
        after = after.astimezone(UTC)
        # The day before `after`'s own, in the zone: a time shifted past a change is due the day after the one it names.
        day = after.astimezone(zone).date() - timedelta(days=1)
        end = (after + HORIZON).astimezone(zone).date()
        found: list[datetime] = []
        while day <= end and len(found) < count:
            if parsed.on(day):
                found.extend(
                    instant
                    for instant in _instants(parsed, day, zone)
                    if instant > after
                )
            day += timedelta(days=1)
        return found[:count]

    def latest(
        self, expression: str, timezone: str, after: datetime, until: datetime
    ) -> datetime | None:
        parsed, zone = parse(expression), _zone(timezone)
        after, until = after.astimezone(UTC), until.astimezone(UTC)
        day = until.astimezone(zone).date()
        first = after.astimezone(zone).date() - timedelta(days=1)
        while day >= first:
            if parsed.on(day):
                for instant in reversed(_instants(parsed, day, zone)):
                    if instant <= until:
                        return instant if instant > after else None
            day -= timedelta(days=1)
        return None

    def repeats(self, expression: str) -> bool:
        return len(parse(expression).times) > 1
