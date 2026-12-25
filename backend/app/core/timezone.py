from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

CLINIC_TIMEZONE_NAME = "Asia/Kolkata"
CLINIC_TZ = ZoneInfo(CLINIC_TIMEZONE_NAME)


def clinic_now() -> datetime:
    return datetime.now(CLINIC_TZ)


def clinic_today() -> date:
    return clinic_now().date()


def combine_clinic(local_date: date, local_time: time) -> datetime:
    return datetime.combine(local_date, local_time, tzinfo=CLINIC_TZ)


def utc_now() -> datetime:
    return datetime.now(UTC)


def to_clinic_isoformat(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=CLINIC_TZ)
    return value.astimezone(CLINIC_TZ).isoformat()
