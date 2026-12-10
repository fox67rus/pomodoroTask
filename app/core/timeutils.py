from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.core.config import settings


def app_timezone() -> ZoneInfo:
    return ZoneInfo(settings.app_timezone)


def to_utc(value: datetime) -> datetime:
    """Naive input is wall time in APP_TIMEZONE. Aware input keeps its instant."""
    if value.tzinfo is None or value.utcoffset() is None:
        value = value.replace(tzinfo=app_timezone())
    return value.astimezone(timezone.utc)


def assume_utc(value: datetime) -> datetime:
    """Naive values read from the database are UTC."""
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def to_local(value: datetime) -> datetime:
    return assume_utc(value).astimezone(app_timezone())
