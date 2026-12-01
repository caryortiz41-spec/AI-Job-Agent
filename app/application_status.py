"""Controlled application-status transitions.

This module records status only. It never submits applications.
"""

import sqlite3
from datetime import datetime, timezone

from app.application_eligibility import DATABASE_PATH


ALLOWED_TRANSITIONS = {
    "pending": {"processing", "failed"},
    "processing": {"submitted", "uncertain", "failed"},
    "submitted": set(),
    "uncertain": set(),
    "failed": set(),
}


def update_application_status(
    application_id,
    new_status,
    confirmation=None,
    error_message=None,
    database_path=None,
):
    """Safely update an existing application-history record."""

    if new_status not in ALLOWED_TRANSITIONS:
        return False, "Invalid application status"

    db_path = database_path or DATABASE_PATH

    with sqlite3.connect(db_path, timeout=30) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")

        record = db.execute(
            """
            SELECT id, status
            FROM application_history
            WHERE id = ?
            """,
            (application_id,),
        ).fetchone()

        if record is None:
            return False, "Application record not found"

        current_status = record["status"]

        if new_status not in ALLOWED_TRANSITIONS.get(
            current_status, set()
        ):
            return False, (
                f"Transition from {current_status} "
                f"to {new_status} not permitted"
            )

        if new_status == "submitted" and not (
            confirmation and confirmation.strip()
        ):
            return False, "Submission confirmation required"

        if new_status in ("uncertain", "failed") and not (
            error_message and error_message.strip()
        ):
            return False, "Error or verification details required"

        submitted_at = (
            datetime.now(timezone.utc).isoformat()
            if new_status == "submitted"
            else None
        )

        db.execute(
            """
            UPDATE application_history
            SET status = ?,
                confirmation = COALESCE(?, confirmation),
                error_message = COALESCE(?, error_message),
                submitted_at = COALESCE(?, submitted_at)
            WHERE id = ?
            """,
            (
                new_status,
                confirmation,
                error_message,
                submitted_at,
                application_id,
            ),
        )

        db.commit()

    return True, f"Application status updated to {new_status}"
