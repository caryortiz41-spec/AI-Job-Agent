from app.job_dismissal import JobDismissed, begin_write
from app.resume_lock import resume_generation_lock
import threading
from app.automation_reliability import transient
from pathlib import Path

from app.ai_matcher import RESUME_PATH
from app.database import SessionLocal
from app.models import Job
from app.pdf_generator import convert_markdown_to_pdf
from app.resume_tailor import generate_resume, safe_filename
from app.resume_history import (
    latest_completed_resume,
    next_version_paths,
    create_history_record,
    complete_history_record,
    fail_history_record,
)

BASE_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = BASE_DIR / "resumes" / "tailored"

_tasks = {}
_lock = threading.Lock()


def resume_paths(job):
    filename = (
        f"Cary_Ortiz_"
        f"{safe_filename(job.company or 'Company')}_"
        f"{safe_filename(job.title)}_"
        f"Job_{job.id}.md"
    )
    markdown = OUTPUT_DIR / filename
    return markdown, markdown.with_suffix(".pdf")


def get_resume_status(job_id):
    with _lock:
        task = dict(_tasks.get(job_id, {}))

    with SessionLocal() as db:
        job = db.get(Job, job_id)
        if job is None:
            return {"status": "not_found"}
        if job.dismissed_at:
            return {"status": "dismissed"}
    if task.get("status") == "processing":
        return task

    latest = latest_completed_resume(job_id)

    if task.get("status") == "failed":
        return task

    if latest:
        return {"status": "completed"}

    return {"status": "not_generated"}


def _generate(job_id, *, reuse_existing=False):
    with resume_generation_lock(job_id) as acquired:
        if not acquired:
            with _lock:
                _tasks[job_id] = {
                    'status': 'failed',
                    'error': 'Resume generation already running in another process',
                    'retryable': True,
                }
            return

        if reuse_existing and latest_completed_resume(job_id):
            with _lock:
                _tasks[job_id] = {'status': 'completed', 'reused': True}
            return
        if reuse_existing:
            from sqlalchemy import text
            with SessionLocal() as db:
                interrupted = db.execute(text("SELECT 1 FROM resume_history WHERE job_id=:id AND status='processing' LIMIT 1"), {'id': job_id}).first()
            if interrupted:
                with _lock:
                    _tasks[job_id] = {'status': 'failed', 'retryable': False,
                                      'error': 'Previous preparation was interrupted; review its files before creating another version.'}
                return
        record_id = None
    
        try:
            with SessionLocal() as db:
                job = db.get(Job, job_id)
                if job is None:
                    raise ValueError("Job not found")
    
                if getattr(job,"dismissed_at",None):
                    raise JobDismissed("Job is Not Interested; restore it first")
                expected_revision = getattr(job,"dismissal_revision",0)
                base_markdown, _ = resume_paths(job)
    
                job_data = {
                    "title": job.title,
                    "company": job.company,
                    "description": job.description,
                }
    
            record_id = create_history_record(job_id)
    
            profile = RESUME_PATH.read_text(encoding="utf-8")
    
            class ResumeJob:
                pass
    
            target = ResumeJob()
            for key, value in job_data.items():
                setattr(target, key, value)
    
            with SessionLocal() as db:
                current=db.get(Job,job_id)
                if current is None or getattr(current,'dismissed_at',None) or getattr(current,'dismissal_revision',0)!=expected_revision:
                    raise JobDismissed('Job changed before resume generation; restore and retry')
            content = generate_resume(profile, target)
    
            OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    
            markdown, pdf = next_version_paths(
                job_id, base_markdown
            )
    
            temporary = markdown.with_name(
                markdown.stem + ".generating.md"
            )
            temporary_pdf = temporary.with_suffix(".pdf")
    
            try:
                temporary.write_text(content + "\n", encoding="utf-8")
                convert_markdown_to_pdf(temporary)
    
                if not temporary_pdf.is_file():
                    raise RuntimeError("PDF generation did not create a file")
    
                with SessionLocal() as db:
                    begin_write(db)
                    current = db.get(Job,job_id)
                    if current is None or getattr(current,'dismissed_at',None) or getattr(current,'dismissal_revision',0)!=expected_revision:
                        raise JobDismissed('Job was dismissed or restored during preparation; old result was not published')
                    temporary.replace(markdown)
                    temporary_pdf.replace(pdf)
                    complete_history_record(record_id, markdown, pdf, connection=db)
                    db.commit()
    
            finally:
                temporary.unlink(missing_ok=True)
                temporary_pdf.unlink(missing_ok=True)
    
    
            with _lock:
                _tasks[job_id] = {"status": "completed"}
    
        except JobDismissed as exc:
            if record_id is not None:
                fail_history_record(record_id,exc)
            with _lock:
                _tasks[job_id]={'status':'skipped','error':str(exc)}
            print(f"Resume preparation skipped for job #{job_id}: dismissed or changed.",flush=True)
        except Exception as exc:
            print(f"Resume generation failed for job {job_id}: {exc}")
    
            if record_id is not None:
                try:
                    fail_history_record(record_id, exc)
                except Exception as history_error:
                    print(f"Could not record failure: {history_error}")
    
            with _lock:
                _tasks[job_id] = {
                    "status": "failed",
                    "error": str(exc)[:300],
                    "retryable": transient(exc),
                }
    

def start_resume_generation(job_id):
    with _lock:
        if _tasks.get(job_id, {}).get("status") == "processing":
            return False

        _tasks[job_id] = {"status": "processing"}

    thread = threading.Thread(
        target=_generate,
        args=(job_id,),
        daemon=True,
    )
    thread.start()
    return True
