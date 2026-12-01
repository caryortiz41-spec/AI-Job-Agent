import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from app.application_eligibility import DATABASE_PATH, load_rules

TIMEZONE = ZoneInfo("America/New_York")

COUNTED_STATUSES = (
    "pending",
    "processing",
    "submitted",
    "uncertain",
)


def application_slots_used(day=None):
    if day is None:
        day = datetime.now(TIMEZONE).date()

    with sqlite3.connect(DATABASE_PATH) as db:
        rows = db.execute("""
            SELECT created_at, submitted_at
            FROM application_history
            WHERE status IN (?, ?, ?, ?)
        """, COUNTED_STATUSES).fetchall()

    used = 0

    for created_at, submitted_at in rows:
        timestamp = created_at or submitted_at

        if not timestamp:
            raise ValueError(
                "Application history has missing timestamp"
            )

        try:
            value = datetime.fromisoformat(timestamp)

            if value.tzinfo is None:
                value = value.replace(tzinfo=ZoneInfo("UTC"))

            local_day = value.astimezone(TIMEZONE).date()

            if local_day == day:
                used += 1
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError(
                "Application history has invalid timestamp"
            ) from exc

    return used


def remaining_application_slots():
    rules = load_rules()
    maximum = rules["maximum_daily_applications"]

    return max(0, maximum - application_slots_used())


def daily_limit_reached():
    return remaining_application_slots() == 0
