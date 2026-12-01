"""Local, append-only navigation starts and user-confirmed external submissions.
This module never fetches employer pages, uploads documents or submits applications.
"""
from datetime import datetime,timezone,date
from pathlib import Path
import hashlib,json,secrets,shutil,uuid
from sqlalchemy import inspect,text
from app.database import engine
from app.application_links import https_application_url
from app.application_duplicates import normalize_url
from app import application_lifecycle as lifecycle
from app.backups import backup_database

ROOT=Path(__file__).resolve().parents[1]
ATTEMPTS='manual_application_attempts'
EVENTS='manual_application_events'
SCHEMA='manual_application_schema'


def stamp():return datetime.now(timezone.utc).isoformat()
def encoded(value):return json.dumps(value,sort_keys=True,ensure_ascii=False)
def digest(value):return hashlib.sha256(encoded(value).encode()).hexdigest()
def posting_key(job):return 'url:'+normalize_url(job['url']) if normalize_url(job.get('url')) else 'job:'+str(job['id'])
def has(db,name):return inspect(db.get_bind() if hasattr(db,'get_bind') else db).has_table(name)


def migrate(db_engine=None):
    target=db_engine or engine
    if has(target,SCHEMA):return False
    if target is engine:backup_database()
    with target.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        if has(db,SCHEMA):return False
        db.exec_driver_sql(f'''CREATE TABLE {ATTEMPTS}(id INTEGER PRIMARY KEY,job_id INTEGER NOT NULL,
          posting_key TEXT NOT NULL,recorded_at TEXT NOT NULL,package_json TEXT NOT NULL,package_sha256 TEXT NOT NULL)''')
        db.exec_driver_sql(f'''CREATE TABLE {EVENTS}(id INTEGER PRIMARY KEY,attempt_id INTEGER NOT NULL REFERENCES {ATTEMPTS}(id),
          job_id INTEGER NOT NULL,posting_key TEXT NOT NULL,event_type TEXT NOT NULL CHECK(event_type IN ('APPLICATION_STARTED','MANUALLY_CONFIRMED_SUBMITTED')),
          submitted_on TEXT,recorded_at TEXT NOT NULL,evidence_json TEXT NOT NULL,
          CHECK(event_type!='MANUALLY_CONFIRMED_SUBMITTED' OR submitted_on IS NOT NULL))''')
        db.exec_driver_sql(f"CREATE UNIQUE INDEX unique_manual_submission_posting ON {EVENTS}(posting_key) WHERE event_type='MANUALLY_CONFIRMED_SUBMITTED'")
        for table in (ATTEMPTS,EVENTS):
            db.exec_driver_sql(f'CREATE INDEX ix_{table}_job ON {table}(job_id,id)')
            for action in ('UPDATE','DELETE'):
                db.exec_driver_sql(f"CREATE TRIGGER immutable_{table}_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Append-only manual application audit'); END")
        db.exec_driver_sql(f'CREATE TABLE {SCHEMA}(version INTEGER PRIMARY KEY,applied_at TEXT NOT NULL)')
        db.execute(text(f'INSERT INTO {SCHEMA} VALUES(1,:at)'),{'at':stamp()})
    return True


def manifest(db,job):
    documents=[]
    resume=db.execute(text("SELECT * FROM resume_history WHERE job_id=:id AND status='completed' ORDER BY id DESC LIMIT 1"),{'id':job['id']}).mappings().first() if has(db,'resume_history') else None
    cover=db.execute(text("SELECT * FROM cover_letter_records WHERE job_id=:id AND status='ready' ORDER BY id DESC LIMIT 1"),{'id':job['id']}).mappings().first() if has(db,'cover_letter_records') else None
    if cover and resume and cover.get('resume_record_id') not in (None,resume['id']):cover=None
    for kind,row in (('resume',resume),('cover_letter',cover)):
        if row is None:continue
        for field in ('pdf_path','docx_path'):
            raw=row.get(field)
            if not raw:continue
            path=Path(raw).resolve()
            allowed=[(ROOT/'resumes').resolve()]
            if kind=='cover_letter':allowed.append((ROOT/'data/cover_letters').resolve())
            if not any(path.is_relative_to(base) for base in allowed) or not path.is_file() or path.stat().st_size>30_000_000:continue
            data=path.read_bytes()
            documents.append(dict(kind=kind,record_id=row['id'],filename=path.name,path=str(path),sha256=hashlib.sha256(data).hexdigest(),size=len(data)))
            break
    return dict(job_id=job['id'],company=job.get('company'),title=job.get('title'),url=job.get('url'),documents=documents)


def archive(package):
    package=json.loads(encoded(package));directory=None
    if package['documents']:
        directory=ROOT/'data/manual_application_artifacts'/uuid.uuid4().hex;directory.mkdir(parents=True,mode=0o700)
        try:
            for doc in package['documents']:
                target=directory/(doc['kind']+Path(doc['filename']).suffix)
                shutil.copyfile(doc['path'],target);target.chmod(0o600)
                if hashlib.sha256(target.read_bytes()).hexdigest()!=doc['sha256']:raise ValueError('Document changed; reload before recording confirmation')
                doc['archive_path']=str(target)
        except Exception:
            shutil.rmtree(directory);raise
    return package,directory


def job_row(db,job_id):
    row=db.execute(text('SELECT * FROM jobs WHERE id=:id'),{'id':job_id}).mappings().first()
    if row is None:raise ValueError('Job not found')
    return dict(row)


def already_recorded(db,job):
    if job['id'] in lifecycle.for_jobs(db):return True
    # Pending/uncertain pilot attempts keep their independent reconciliation gate.
    snapshot=lifecycle.read_snapshot(db)
    for row in snapshot.get('history',[]):
        if (row.get('status') or '').casefold() in ('pending','processing','uncertain') and (row.get('job_id')==job['id'] or (normalize_url(job.get('url')) and normalize_url(row.get('application_url'))==normalize_url(job.get('url')))):
            raise ValueError('An existing submission attempt requires manual reconciliation before recording another submission')
    if has(db,'browser_applications'):
        for row in db.execute(text('SELECT * FROM browser_applications')).mappings():
            matches=row.get('job_id')==job['id'] or (normalize_url(job.get('url')) and normalize_url(row.get('posting_url'))==normalize_url(job.get('url')))
            if matches and row.get('state') in ('Submission Uncertain','Submission Uncertain — not confirmed'):
                raise ValueError('An uncertain browser submission requires manual reconciliation')
            if matches and row.get('state') in ('Submitted','externally_submitted'):return True
    packages={r['id']:r for r in snapshot.get('pilot_packages',[])}
    for event in snapshot.get('pilot_events',[]):
        p=packages.get(event.get('package_id'),{})
        if event.get('state') in ('AUTHORIZED','SUBMITTING','UNKNOWN_OUTCOME') and (p.get('job_id')==job['id'] or p.get('posting_key')==normalize_url(job.get('url'))):
            raise ValueError('An existing pilot attempt requires manual reconciliation before recording a separate submission')
    return False


def detail(db,job_id):
    job=job_row(db,job_id);attempt=None;confirmation=None
    if has(db,ATTEMPTS):attempt=db.execute(text(f'SELECT * FROM {ATTEMPTS} WHERE job_id=:id ORDER BY id DESC LIMIT 1'),{'id':job_id}).mappings().first()
    if has(db,EVENTS):confirmation=db.execute(text(f"SELECT * FROM {EVENTS} WHERE posting_key=:key AND event_type='MANUALLY_CONFIRMED_SUBMITTED' ORDER BY id LIMIT 1"),{'key':posting_key(job)}).mappings().first()
    if confirmation:
        attempt=db.execute(text(f'SELECT * FROM {ATTEMPTS} WHERE id=:id'),{'id':confirmation['attempt_id']}).mappings().first()
    package=json.loads(attempt['package_json']) if attempt else manifest(db,job)
    try:recorded=already_recorded(db,job);blocked=None
    except ValueError as e:recorded=False;blocked=str(e)
    return dict(attempt_id=attempt['id'] if attempt else 0,package=package,review_digest=attempt['package_sha256'] if attempt else digest(package),
                confirmation=dict(confirmation) if confirmation else None,already_recorded=recorded,blocker=blocked,
                today=datetime.now(lifecycle.EASTERN).date().isoformat(),started=bool(attempt))


def insert_attempt(db,job,package):
    db.execute(text(f'INSERT INTO {ATTEMPTS}(job_id,posting_key,recorded_at,package_json,package_sha256) VALUES(:job,:key,:at,:package,:sha)'),
               dict(job=job['id'],key=posting_key(job),at=stamp(),package=encoded(package),sha=digest(package)))
    return db.execute(text('SELECT last_insert_rowid()')).scalar()


def start(job_id,db_engine=None):
    target=db_engine or engine;migrate(target);directory=None
    try:
        with target.begin() as db:
            db.exec_driver_sql('BEGIN IMMEDIATE');job=job_row(db,job_id);url=https_application_url(job.get('url'))
            if not url:raise ValueError('No valid HTTPS employer application URL is recorded')
            if already_recorded(db,job):return dict(url=url,already_recorded=True)
            package,directory=archive(manifest(db,job));id=insert_attempt(db,job,package)
            db.execute(text(f"INSERT INTO {EVENTS}(attempt_id,job_id,posting_key,event_type,recorded_at,evidence_json) VALUES(:attempt,:job,:key,'APPLICATION_STARTED',:at,:e)"),
                       dict(attempt=id,job=job_id,key=posting_key(job),at=stamp(),e=encoded({'description':'User initiated external application navigation; employer completion is unknown','submission_verified':False})))
        return dict(url=url,attempt_id=id,already_recorded=False)
    except Exception:
        if directory:shutil.rmtree(directory)
        raise


def confirm(job_id,submitted_on,confirmation,review_digest,attempt_id=0,db_engine=None):
    if confirmation!='completed':raise ValueError('Confirm that you actually completed the employer application')
    try:
        actual=date.fromisoformat(submitted_on)
        if len(submitted_on)!=10 or actual>datetime.now(lifecycle.EASTERN).date():raise ValueError()
    except (ValueError,TypeError):raise ValueError('Provide the actual submission date, no later than today') from None
    target=db_engine or engine;migrate(target);directory=None
    try:
        with target.begin() as db:
            db.exec_driver_sql('BEGIN IMMEDIATE');job=job_row(db,job_id);key=posting_key(job)
            previous=db.execute(text(f"SELECT * FROM {EVENTS} WHERE posting_key=:key AND event_type='MANUALLY_CONFIRMED_SUBMITTED'"),{'key':key}).mappings().first()
            if previous:
                if previous['submitted_on']!=submitted_on:raise ValueError('Submission already recorded with another date; use the existing correction workflow')
                return dict(previous,duplicate=True)
            if already_recorded(db,job):raise ValueError('An application is already recorded for this posting; review existing dates/history instead of creating a duplicate')
            if job.get('applied_date') and job['applied_date']!=submitted_on:raise ValueError('A different application date already exists; review it before confirming')
            if attempt_id:
                attempt=db.execute(text(f'SELECT * FROM {ATTEMPTS} WHERE id=:id AND job_id=:job'),{'id':attempt_id,'job':job_id}).mappings().first()
                if not attempt or attempt['posting_key']!=key or not secrets.compare_digest(attempt['package_sha256'],review_digest):raise ValueError('Reviewed posting or document package changed; reload the job')
                package=json.loads(attempt['package_json'])
                for doc in package['documents']:
                    archived=Path(doc['archive_path']).resolve()
                    if not archived.is_relative_to((ROOT/'data/manual_application_artifacts').resolve()) or not archived.is_file() or hashlib.sha256(archived.read_bytes()).hexdigest()!=doc['sha256']:raise ValueError('Archived document requires review')
                id=attempt['id']
            else:
                package=manifest(db,job)
                if not review_digest or not secrets.compare_digest(digest(package),review_digest):raise ValueError('Documents changed; reload and review before confirming')
                package,directory=archive(package);id=insert_attempt(db,job,package)
            at=stamp();evidence=dict(verification='manually_confirmed_not_employer_verified',actual_submission_date=submitted_on,confirmed_at=at,package=package,package_sha256=digest(package),declaration='User explicitly confirmed completion and the listed local document versions')
            db.execute(text(f"INSERT INTO {EVENTS}(attempt_id,job_id,posting_key,event_type,submitted_on,recorded_at,evidence_json) VALUES(:attempt,:job,:key,'MANUALLY_CONFIRMED_SUBMITTED',:date,:at,:e)"),dict(attempt=id,job=job_id,key=key,date=submitted_on,at=at,e=encoded(evidence)))
            event_id=db.execute(text('SELECT last_insert_rowid()')).scalar()
            db.execute(text("UPDATE jobs SET status='Applied',applied_date=COALESCE(NULLIF(applied_date,''),:date) WHERE id=:id"),{'date':submitted_on,'id':job_id})
        return dict(id=event_id,submitted_on=submitted_on,recorded_at=at,duplicate=False)
    except Exception:
        if directory:shutil.rmtree(directory)
        raise
