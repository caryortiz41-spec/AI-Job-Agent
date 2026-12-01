"""Read-only, bounded cooldown for repeated scheduled resume validation failures.

This does not change eligibility, resume validation, or manual generation.
A candidate is deferred only when two recent distinct attempts failed with the
same explicit non-retryable plan rejection. No job status is changed.
"""
from datetime import datetime, timedelta
from sqlalchemy import text
from app.database import engine

COOLDOWN_DAYS = 7
VALIDATION_PREFIX = 'Resume plan rejected: '


def repeated_validation_failures(job_ids, *, connection=None, now=None):
    """Return {job_id: reason} for recently repeated, identical plan failures."""
    ids = {item for item in job_ids if isinstance(item, int) and item > 0}
    if not ids:
        return {}
    now = now or datetime.now()
    def read(db):
        deferred = {}
        for job_id in sorted(ids):
            rows = db.execute(text('''SELECT status,error_message,completed_at
                 FROM resume_history WHERE job_id=:job_id
                 ORDER BY id DESC LIMIT 2'''), {'job_id': job_id}).mappings().all()
            if len(rows) != 2 or any(row['status'] != 'failed' for row in rows):
                continue
            reasons = [row['error_message'] for row in rows]
            if not all(isinstance(reason,str) and reason.startswith(VALIDATION_PREFIX) for reason in reasons):
                continue
            if reasons[0] != reasons[1]:
                continue
            try:
                dates = [datetime.fromisoformat(row['completed_at']) for row in rows]
                if any(date.tzinfo is not None for date in dates):
                    continue  # Do not compare incompatible or ambiguous timestamps.
            except (TypeError, ValueError):
                continue
            if dates[0].date() == dates[1].date():
                continue
            if not (now - timedelta(days=COOLDOWN_DAYS) <= dates[0] <= now):
                continue
            deferred[job_id] = reasons[0]
        return deferred
    if connection is not None:
        return read(connection)
    with engine.connect() as db:
        return read(db)


def deferred_review_details(job_ids, *, connection=None, now=None):
    """Describe currently held candidates using the same read-only guard."""
    now = now or datetime.now()
    def read(db):
        reasons = repeated_validation_failures(job_ids, connection=db, now=now)
        details = {}
        for job_id in sorted(reasons):
            row = db.execute(text('SELECT completed_at FROM resume_history WHERE job_id=:job_id ORDER BY id DESC LIMIT 1'),
                             {'job_id': job_id}).mappings().first()
            if not row:
                continue
            try:
                last = datetime.fromisoformat(row['completed_at'])
                if last.tzinfo is not None:
                    continue
            except (TypeError, ValueError):
                continue
            details[job_id] = {
                'reason':'Repeated resume-plan validation rejection',
                'last_failure_at':last.isoformat(timespec='seconds'),
                'eligible_after':(last + timedelta(days=COOLDOWN_DAYS)).isoformat(timespec='seconds'),
            }
        return details
    if connection is not None:
        return read(connection)
    with engine.connect() as db:
        return read(db)
