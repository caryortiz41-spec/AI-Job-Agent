"""Append-only human verification bound to the exact current job source.

This does not override verification_tracking's AI-score safety lock.
Only an explicit local review of the exact posting can authorize its
qualification match and application for standing-policy consideration.
"""
import hashlib,json,math
from sqlalchemy import text,inspect
from app.database import engine
from app.application_eligibility import load_rules
from app.application_readiness import stamp
from app.backups import backup_database

FIELDS=('id','company','title','description','url','location','category',
        'salary_min','salary_max','match_score')
PHRASE='I REVIEWED THIS JOB'
TABLE='auto_apply_match_reviews'

def source_digest(job):
    data={key:job.get(key) for key in FIELDS}
    return hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()

def migrate(target=engine):
    if inspect(target).has_table(TABLE):return False
    if target is engine:backup_database()
    with target.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        db.exec_driver_sql(f'''CREATE TABLE IF NOT EXISTS {TABLE}(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id INTEGER NOT NULL,source_sha256 TEXT NOT NULL,
            decision TEXT NOT NULL CHECK(decision IN ('approved','rejected')),
            reviewed_at TEXT NOT NULL,review_type TEXT NOT NULL)''')
        db.exec_driver_sql(f'CREATE INDEX IF NOT EXISTS ix_{TABLE}_job ON {TABLE}(job_id,id)')
        for operation in ('UPDATE','DELETE'):
            db.exec_driver_sql(f"CREATE TRIGGER IF NOT EXISTS immutable_{TABLE}_{operation} BEFORE {operation} ON {TABLE} BEGIN SELECT RAISE(ABORT,'Append-only auto-apply review audit'); END")
    return True

def reviewed(job,latest):
    return bool(latest and latest.get('decision')=='approved'
                and latest.get('source_sha256')==source_digest(job))

def latest(db,job_id):
    if not inspect(db).has_table(TABLE):return None
    row=db.execute(text(f'SELECT * FROM {TABLE} WHERE job_id=:id ORDER BY id DESC LIMIT 1'),
                   {'id':job_id}).mappings().first()
    return dict(row) if row else None

def record(job_id,decision,expected_source,confirmed=False,phrase='',target=engine):
    if decision not in ('approved','rejected') or not confirmed or phrase!=PHRASE:
        raise ValueError('Explicit job-source review confirmation is required')
    migrate(target)
    with target.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        job=db.execute(text('SELECT * FROM jobs WHERE id=:id'),{'id':job_id}).mappings().first()
        if not job:raise ValueError('Job not found')
        item=dict(job);score=item.get('match_score')
        if (item.get('dismissed_at') or item.get('status') not in ('New','Interested')
            or not isinstance(score,(int,float)) or not math.isfinite(score)
            or score<load_rules()['minimum_match_score']
            or len((item.get('description') or '').strip())<150):
            raise ValueError('Job is not eligible for a reviewed qualification decision')
        current=source_digest(item)
        if expected_source!=current:raise ValueError('Job details changed; reload before review')
        db.execute(text(f'''INSERT INTO {TABLE}
           (job_id,source_sha256,decision,reviewed_at,review_type)
           VALUES(:job,:sha,:decision,:at,'Explicit candidate verification of posting, score and qualifications')'''),
           {'job':job_id,'sha':current,'decision':decision,'at':stamp()})
    return current
