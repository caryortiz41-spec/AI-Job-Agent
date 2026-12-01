import sqlite3
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.application_eligibility import DATABASE_PATH, load_rules, evaluate_job
from app.application_duplicates import compare_jobs
from app.application_exception_approvals import get_exception_approvals

LOCAL_TIMEZONE = ZoneInfo("America/New_York")
BLOCKING_STATUSES = (
    "pending", "processing", "submitted", "uncertain"
)


def reserve_application(job_id):
    rules = load_rules()

    if not rules.get("automatic_submission_enabled", False):
        return False, "Automatic submissions are disabled"

    now = datetime.now(timezone.utc)
    today = now.astimezone(LOCAL_TIMEZONE).date()

    with sqlite3.connect(DATABASE_PATH, timeout=30) as db:
        db.execute("BEGIN IMMEDIATE")

        db.row_factory = sqlite3.Row

        job = db.execute(
            "SELECT * FROM jobs WHERE id = ?",
            (job_id,)
        ).fetchone()

        if job is None:
            return False, "Job not found"

        approval_row = db.execute("""
            SELECT decision
            FROM application_approvals
            WHERE job_id = ?
        """, (job_id,)).fetchone()

        approval = (
            approval_row["decision"]
            if approval_row is not None
            else None
        )

        if approval != "approved":
            return False, "Explicit application approval required"

        exception_approvals = get_exception_approvals(
            job_id, db=db
        )

        outcome, reason = evaluate_job(
            job,
            rules,
            approval=approval,
            exception_approvals=exception_approvals
        )

        if outcome != "auto_apply":
            return False, f"Job not eligible: {reason}"

        failed_attempt = db.execute("""
            SELECT id FROM application_history
            WHERE job_id = ?
              AND status = 'failed'
            LIMIT 1
        """, (job_id,)).fetchone()

        if failed_attempt:
            return False, (
                "Previous failed application requires manual review"
            )

        existing = db.execute("""
            SELECT id FROM application_history
            WHERE job_id = ?
              AND status IN ('pending', 'processing', 'submitted', 'uncertain')
            LIMIT 1
        """, (job_id,)).fetchone()

        if existing:
            return False, "Application already reserved or submitted"

        existing_jobs = db.execute("""
            SELECT DISTINCT
                j.id, j.company, j.title, j.location, j.url
            FROM application_history AS h
            JOIN jobs AS j ON j.id = h.job_id
            WHERE h.status IN (
                'pending', 'processing', 'submitted', 'uncertain'
            )
              AND j.id != ?
        """, (job_id,)).fetchall()

        for previous_job in existing_jobs:
            duplicate_status, duplicate_reason = compare_jobs(
                job, previous_job
            )

            if duplicate_status in ("duplicate", "needs_review"):
                return False, (
                    "Potential duplicate of job "
                    f"#{previous_job['id']}: {duplicate_reason}"
                )

        rows = db.execute("""
            SELECT created_at, submitted_at
            FROM application_history
            WHERE status IN ('pending', 'processing', 'submitted', 'uncertain')
        """).fetchall()

        used = 0

        for created_at, submitted_at in rows:
            timestamp = created_at or submitted_at

            if not timestamp:
                return False, "Application history has missing timestamp"

            try:
                value = datetime.fromisoformat(timestamp)

                if value.tzinfo is None:
                    value = value.replace(tzinfo=timezone.utc)

                if value.astimezone(LOCAL_TIMEZONE).date() == today:
                    used += 1
            except (ValueError, TypeError, OverflowError):
                return False, "Application history has invalid timestamp"

        if used >= rules["maximum_daily_applications"]:
            return False, "Daily application limit reached"

        db.execute("""
            INSERT INTO application_history (
                job_id, company, status, created_at
            )
            VALUES (?, ?, 'pending', ?)
        """, (job_id, job[1], now.isoformat()))

        db.commit()

    return True, "Application slot reserved"
