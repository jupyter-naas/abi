"""The title of a run's task: the template's, then the date of the due time it is made for."""

from datetime import datetime
from zoneinfo import ZoneInfo

# Not `%b`: the machine's language would change the month.
MONTHS = [
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
]


def run_title(
    title: str, due: datetime, timezone: str, now: datetime, repeats: bool
) -> str:
    """`Audit · 26 Oct`: the due time's date in the schedule's zone. With its time (`· 26 Oct 08:00`) when the expression
    can be due more than once a day, and with the year (`· 26 Oct 2027`) when it is not the current one in that zone."""
    zone = ZoneInfo(timezone)
    local = due.astimezone(zone)
    date = f"{local.day} {MONTHS[local.month - 1]}"
    if local.year != now.astimezone(zone).year:
        date += f" {local.year}"
    if repeats:
        date += f" {local:%H:%M}"
    return f"{title} · {date}"
