import sqlite3
from datetime import datetime, timezone

from app.application_eligibility import DATABASE_PATH

VALID_DECISIONS = ("pending", "approved", "rejected")


def get_approval(job_id):
    with sqlite3.connect(DATABASE_PATH) as db:
        row = db.execute("""
            SELECT decision
            FROM application_approvals
            WHERE job_id = ?
        """, (job_id,)).fetchone()

    return row[0] if row else None


def is_approved(job_id):
    return get_approval(job_id) == "approved"


def set_approval(job_id, decision, reason=None):
    if decision not in VALID_DECISIONS:
        raise ValueError("Invalid approval decision")

    if decision == "approved" and not reason:
        raise ValueError(
            "Approval requires an explicit reason"
        )

    now = datetime.now(timezone.utc).isoformat()

    with sqlite3.connect(DATABASE_PATH) as db:
        job = db.execute(
            "SELECT id FROM jobs WHERE id = ?",
            (job_id,)
        ).fetchone()

        if job is None:
            raise ValueError("Job not found")

        db.execute("""
            INSERT INTO application_approvals (
                job_id, decision, reason, decided_at
            )
            VALUES (?, ?, ?, ?)
            ON CONFLICT(job_id) DO UPDATE SET
                decision = excluded.decision,
                reason = excluded.reason,
                decided_at = excluded.decided_at
        """, (
            job_id,
            decision,
            reason,
            now if decision != "pending" else None
        ))

        db.commit()

    return decision
