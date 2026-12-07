"""Today's date and the current time in the program's time zone (India by default).

Hosting servers usually run on UTC, 5.5 hours behind India. Using these helpers instead of
date.today() / datetime.now() keeps month boundaries and audit times in Indian time everywhere.
Set APP_TIMEZONE to use a different zone.
"""
import os
from datetime import date, datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo(os.environ.get("APP_TIMEZONE", "Asia/Kolkata"))


def now() -> datetime:
    """Current local time in the program's time zone (as a naive datetime, like the stored values)."""
    return datetime.now(TZ).replace(tzinfo=None)


def today() -> date:
    return now().date()
