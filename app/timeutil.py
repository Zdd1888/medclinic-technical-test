"""Time helpers. The database stores Riyadh local time without a time zone."""
from datetime import date, datetime, timedelta, timezone

RIYADH = timezone(timedelta(hours=3))  # UTC+3 all year, no daylight saving


def now_riyadh() -> datetime:
    """Current Riyadh time as a naive datetime (matches TIMESTAMP columns)."""
    return datetime.now(RIYADH).replace(tzinfo=None, microsecond=0)


def today_riyadh() -> date:
    return now_riyadh().date()


def to_riyadh_naive(value: datetime) -> datetime:
    """Convert an aware datetime to Riyadh time; naive values are kept as they are."""
    if value.tzinfo is None:
        return value
    return value.astimezone(RIYADH).replace(tzinfo=None)
