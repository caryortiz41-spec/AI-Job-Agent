from datetime import datetime
from pathlib import Path

from sqlalchemy import text

from app.database import engine


def latest_completed_resume(job_id):
    """Return the newest completed resume with existing files."""
    with engine.connect() as connection:
        records = connection.execute(
            text("""
                SELECT id, markdown_path, pdf_path
                FROM resume_history
                WHERE job_id = :job_id
                  AND status = 'completed'
                ORDER BY id DESC
            """),
            {"job_id": job_id},
        ).mappings().all()

    for record in records:
        markdown = Path(record["markdown_path"])
        pdf = Path(record["pdf_path"])

        if markdown.is_file() and pdf.is_file():
            return markdown, pdf

    return None


def next_version_paths(job_id, base_markdown):
    """Find unused versioned filenames for a job."""
    base_markdown = Path(base_markdown)

    with engine.connect() as connection:
        count = connection.execute(
            text("""
                SELECT COUNT(*)
                FROM resume_history
                WHERE job_id = :job_id
            """),
            {"job_id": job_id},
        ).scalar_one()

    version = max(2, count)

    while True:
        markdown = base_markdown.with_name(
            f"{base_markdown.stem}_v{version}.md"
        )
        pdf = markdown.with_suffix(".pdf")

        if not markdown.exists() and not pdf.exists():
            return markdown, pdf

        version += 1


def create_history_record(job_id):
    """Register a new generation attempt."""
    with engine.begin() as connection:
        result = connection.execute(
            text("""
                INSERT INTO resume_history (job_id, status)
                VALUES (:job_id, 'processing')
            """),
            {"job_id": job_id},
        )

        return result.lastrowid


def complete_history_record(record_id, markdown, pdf, connection=None):
    """Mark generation successful and save its file paths."""
    def save(target):
        target.execute(
            text("""
                UPDATE resume_history
                SET status = 'completed',
                    markdown_path = :markdown,
                    pdf_path = :pdf,
                    completed_at = :completed_at,
                    error_message = NULL
                WHERE id = :record_id
            """),
            {
                "record_id": record_id,
                "markdown": str(Path(markdown).resolve()),
                "pdf": str(Path(pdf).resolve()),
                "completed_at": datetime.now().isoformat(
                    timespec="seconds"
                ),
            },
        )

    if connection is not None:
        save(connection)
    else:
        with engine.begin() as target:
            save(target)


def fail_history_record(record_id, error):
    """Record a failed generation attempt."""
    with engine.begin() as connection:
        connection.execute(
            text("""
                UPDATE resume_history
                SET status = 'failed',
                    error_message = :error,
                    completed_at = :completed_at
                WHERE id = :record_id
            """),
            {
                "record_id": record_id,
                "error": str(error)[:300],
                "completed_at": datetime.now().isoformat(
                    timespec="seconds"
                ),
            },
        )
