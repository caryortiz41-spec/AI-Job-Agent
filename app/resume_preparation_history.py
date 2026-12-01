"""Read-only, bounded local resume preparation history and current cooldown state."""
from pathlib import Path
from sqlalchemy import text
from app.database import engine
from app.resume_failure_guard import deferred_review_details
from app.auto_resume import select_resume_candidates

FILTERS = {'all', 'completed', 'failed', 'deferred'}
MAX_ROWS = 100


def history(status='all', *, connection=None, candidates=None, cooldowns=None):
    if status not in FILTERS:
        raise ValueError('Unknown resume history filter')
    if candidates is None:
        candidates = select_resume_candidates(limit=50)
    if cooldowns is None:
        cooldowns = deferred_review_details([item['job_id'] for item in candidates])

    def read(db):
        where = "WHERE h.status = :status" if status in ('completed','failed') else ''
        rows = db.execute(text(f'''SELECT h.id, h.job_id, h.status, h.created_at,
                h.completed_at, h.error_message, h.pdf_path, h.markdown_path,
                j.company, j.title
                FROM resume_history h LEFT JOIN jobs j ON j.id=h.job_id
                {where} ORDER BY h.id DESC LIMIT :limit'''),
                {'status':status,'limit':MAX_ROWS}).mappings().all() if status != 'deferred' else []
        entries=[]
        for row in rows:
            pdf=Path(row['pdf_path']) if row['pdf_path'] else None
            md=Path(row['markdown_path']) if row['markdown_path'] else None
            entries.append({'id':row['id'], 'job_id':row['job_id'], 'company':row['company'],
                'title':row['title'],'status':row['status'],
                'created_at':str(row['created_at'] or ''),
                'completed_at':str(row['completed_at'] or ''),
                'error':str(row['error_message'] or '')[:180],
                'pdf_available':bool(row['status']=='completed' and pdf and pdf.is_file()),
                'md_available':bool(row['status']=='completed' and md and md.is_file()),
                'virtual':False})
        if status in ('all','deferred'):
            by_job={r['job_id']:r for r in candidates}
            for job_id, detail in cooldowns.items():
                item=by_job.get(job_id)
                if not item:continue
                entries.append({'id':None,'job_id':job_id,'company':item.get('company'),
                    'title':item.get('title'),'status':'deferred',
                    'created_at':'','completed_at':detail['last_failure_at'],
                    'eligible_after':detail['eligible_after'], 'error':detail['reason'],
                    'pdf_available':False,'md_available':False,'virtual':True})
        return entries
    if connection is not None:
        return read(connection)
    with engine.connect() as db:
        return read(db)
