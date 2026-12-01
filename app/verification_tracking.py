"""Track AI match verification independently of saved job scores."""

from datetime import datetime, timezone
from sqlalchemy import text
from app.database import SessionLocal

VALID_STATUSES = {"pending", "verified", "needs_review"}


def get_verification(job_id):
    """Read a job's existing verification record."""
    with SessionLocal() as db:
        row = db.execute(
            text("""
                SELECT job_id, status, attempted_score,
                       review_reason, attempts, last_checked_at
                FROM match_verifications
                WHERE job_id = :job_id
            """),
            {"job_id": job_id}
        ).mappings().first()

        return dict(row) if row else None


def record_verification(job_id, status, attempted_score=None,
                        review_reason=None, expected_dismissal_revision=None):
    """Record verification without modifying the jobs table."""
    if status == "verified":
        raise ValueError(
            "Verified status is disabled until full score "
            "and gap validation is implemented."
        )

    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid verification status: {status}")

    timestamp = datetime.now(timezone.utc).isoformat()

    with SessionLocal() as db:
        from app.job_dismissal import begin_write
        begin_write(db)
        row=db.execute(text('SELECT dismissed_at,dismissal_revision FROM jobs WHERE id=:id'),{'id':job_id}).first()
        if row and (row[0] is not None or (expected_dismissal_revision is not None and row[1]!=expected_dismissal_revision)):
            return False
        db.execute(
            text("""
                INSERT INTO match_verifications (
                    job_id, status, attempted_score,
                    review_reason, attempts, last_checked_at
                )
                VALUES (
                    :job_id, :status, :attempted_score,
                    :review_reason, 1, :timestamp
                )
                ON CONFLICT(job_id) DO UPDATE SET
                    status = excluded.status,
                    attempted_score = excluded.attempted_score,
                    review_reason = excluded.review_reason,
                    attempts = match_verifications.attempts + 1,
                    last_checked_at = excluded.last_checked_at
                WHERE match_verifications.status != 'verified'
            """),
            {
                "job_id": job_id,
                "status": status,
                "attempted_score": attempted_score,
                "review_reason": review_reason,
                "timestamp": timestamp,
            }
        )
        db.commit()
        return True
