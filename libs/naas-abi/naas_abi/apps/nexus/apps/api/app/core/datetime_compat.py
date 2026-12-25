from datetime import datetime, timedelta, timezone
from typing import Any

UTC = getattr(datetime, "UTC", timezone(timedelta(0)))


def utc_now() -> datetime:
    """Now, as Nexus's database keeps dates: naive UTC."""
    return datetime.now(UTC).replace(tzinfo=None)


def naive_utc(value: Any) -> datetime:
    """A date read back from Nexus's database as naive UTC: rows are written naive UTC,
    SQLite may hand them back as ISO strings, PostgreSQL as aware datetimes."""
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.replace(tzinfo=None) if value.tzinfo else value
