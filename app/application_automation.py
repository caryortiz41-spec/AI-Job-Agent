"""Persistent Phase 1 orchestration; existing application facts are read-only."""
from datetime import datetime,timezone
from pathlib import Path
from contextlib import contextmanager
import hashlib,json,threading,uuid
from sqlalchemy import inspect,text
from app.database import engine
from app.backups import backup_database
from app.application_duplicates import normalize_url
from app.application_browser.profile import catalog,CONTACT_KEYS,ASSERTION_KEYS
from app.workload_lock import exclusive_lock

ROOT=Path(__file__).resolve().parents[1]
PROFILE=ROOT/'data/master_career_profile.md'
ARTIFACTS=ROOT/'data/application_preparation'
STATES=('Discovered','Matched','Resume Prepared','Application Started','Form Completed','Awaiting User Information','Awaiting Authentication','Awaiting Final Approval','Failed','Manual Application Required')
SUBMISSIONS_ENABLED=False

def now():return datetime.now(timezone.utc).isoformat()
def digest(data):return hashlib.sha256(data).hexdigest()


def migrate():
    if inspect(engine).has_table('application_automation_schema'):
        with engine.connect() as db:
            if db.execute(text('SELECT version FROM application_automation_schema')).scalar()==1:return False
        raise ValueError('Automation schema requires review')
    backup_database()
    with engine.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        statements=[
            'CREATE TABLE application_automation_schema(version INTEGER PRIMARY KEY,created_at TEXT NOT NULL)',
            '''CREATE TABLE browser_applications(id INTEGER PRIMARY KEY AUTOINCREMENT,job_id INTEGER NOT NULL UNIQUE,
                application_key TEXT NOT NULL UNIQUE,company TEXT,title TEXT,posting_url TEXT NOT NULL,platform TEXT,
                state TEXT NOT NULL CHECK(state IN ('''+','.join(repr(state) for state in STATES)+''')),created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,started_at TEXT,completed_at TEXT,resume_record_id INTEGER,resume_sha256 TEXT,
                profile_sha256 TEXT,issues_json TEXT NOT NULL DEFAULT '[]',filled_json TEXT NOT NULL DEFAULT '[]',
                error_code TEXT,attempt_id TEXT,worker_token TEXT,artifact_directory TEXT,cover_letter_path TEXT,cover_letter_sha256 TEXT,cover_profile_sha256 TEXT)''',
            '''CREATE TABLE browser_application_events(id INTEGER PRIMARY KEY AUTOINCREMENT,application_id INTEGER NOT NULL,
                occurred_at TEXT NOT NULL,state TEXT NOT NULL,code TEXT NOT NULL,attempt_id TEXT)''',
            '''CREATE TABLE browser_candidate_answers(id INTEGER PRIMARY KEY AUTOINCREMENT,field_key TEXT NOT NULL,value TEXT,
                fact_key TEXT,profile_sha256 TEXT NOT NULL,authorized INTEGER NOT NULL,created_at TEXT NOT NULL)''',
        ]
        for sql in statements:db.exec_driver_sql(sql)
        for table in ('browser_application_events','browser_candidate_answers'):
            for action in ('UPDATE','DELETE'):db.exec_driver_sql(f"CREATE TRIGGER immutable_{table}_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Append-only preparation audit'); END")
        db.execute(text('INSERT INTO application_automation_schema VALUES(1,:stamp)'),{'stamp':now()})
    return True


def rows(connection=None):
    def read(db):
        if not inspect(db).has_table('browser_applications'):return []
        return [dict(row) for row in db.execute(text('SELECT * FROM browser_applications ORDER BY updated_at DESC,id DESC LIMIT 200')).mappings()]
    if connection is not None:return read(connection.connection() if hasattr(connection,'get_bind') else connection)
    with engine.connect() as db:return read(db)


def candidate_source():return catalog(PROFILE.read_text())


def answers():
    with engine.connect() as db:
        data=db.execute(text('SELECT * FROM browser_candidate_answers ORDER BY id')).mappings()
        return {row['field_key']:dict(row) for row in data}


def save_answer(key,value='',fact_key='',authorized=False):
    source=candidate_source()
    if not authorized:raise ValueError('Explicit saved-answer authorization is required')
    if key in CONTACT_KEYS|ASSERTION_KEYS:
        if fact_key:raise ValueError('Contact/commitment answers must be explicitly entered and reviewed')
        if not value.strip() or len(value)>1000:raise ValueError('A concise documented answer is required')
        import re
        normalized=value.strip()
        if key=='email' and not re.fullmatch(r'[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}',normalized,re.I):raise ValueError('Enter a valid email address')
        if key=='phone' and (not re.fullmatch(r'[+()0-9 .-]{7,30}',normalized) or not 10<=len(re.sub(r'\D','',normalized))<=15):raise ValueError('Enter a valid phone number')
        if key=='linkedin' and not re.fullmatch(r'https://(?:www\.)?linkedin\.com/in/[A-Za-z0-9_-]+/?',normalized,re.I):raise ValueError('Enter a LinkedIn profile URL')
    elif key in ('experience','skills','certifications','education'):
        if value or fact_key not in source['fields']:raise ValueError('Career claims must select existing master-profile evidence')
        if key=='education':raise ValueError('Education automation is not established; complete degree fields manually')
        if key=='certifications':
            fact=source['fields'][fact_key]
            import re
            if fact.get('kind')!='credential' or 'training' in fact['value'].lower() or not re.search(r'certified|certification|CompTIA A\+',fact['value'],re.I):raise ValueError('Training is not an earned certification; review this field manually')
    else:raise ValueError('Unsupported field; sensitive answers and signatures are never stored here')
    with engine.begin() as db:
        db.execute(text('INSERT INTO browser_candidate_answers(field_key,value,fact_key,profile_sha256,authorized,created_at) VALUES(:key,:value,:fact,:sha,1,:stamp)'),dict(key=key,value=value.strip() if not fact_key else '',fact=fact_key or None,sha=source['sha256'],stamp=now()))


def selected_resume(db,job_id):
    row=db.execute(text("SELECT id,pdf_path,markdown_path FROM resume_history WHERE job_id=:job AND status='completed' ORDER BY id DESC LIMIT 1"),{'job':job_id}).mappings().first()
    if not row:raise ValueError('A completed tailored resume is required; use existing resume preparation first')
    path=Path(row['pdf_path'] or '').resolve()
    if not path.is_relative_to((ROOT/'resumes').resolve()) or not path.is_file():raise ValueError('Completed resume PDF is missing or outside the approved resume directory')
    return dict(row),path


def job_ready(db,job_id,compatibility_required=True):
    job=db.execute(text('SELECT * FROM jobs WHERE id=:id'),{'id':job_id}).mappings().first()
    if not job:raise ValueError('Job not found')
    if job.get('dismissed_at'):raise ValueError('Not Interested jobs must be restored before preparation')
    if (job.get('status') or '').lower() not in ('new','interested'):raise ValueError('Job is no longer open for preparation; review its application history')
    from app.application_compatibility import preparation_advice
    advice=preparation_advice(db,job_id)
    if advice and compatibility_required:raise ValueError(advice)
    from app.application_eligibility import load_rules
    rules=load_rules()
    if job.get('salary_max') is not None and job['salary_max']<rules['minimum_annual_salary']:raise ValueError('Recorded compensation is below configured minimum')
    from app.application_queue import TARGET_CATEGORIES
    if job.get('category') not in TARGET_CATEGORIES:raise ValueError('Role requires manual relevance review')
    score=job.get('match_score')
    if score is None or score<rules['minimum_match_score']:raise ValueError('No suitable saved match score; manually review career fit first')
    from urllib.parse import urlsplit,parse_qsl
    import re
    parts=urlsplit(job.get('url') or '')
    if parts.username or parts.password or any(re.search(r'token|session|password|auth|secret',key,re.I) for key,_ in parse_qsl(parts.query)):raise ValueError('Authentication-bearing URLs cannot be stored in browser preparation records')
    key=normalize_url(job.get('url'))
    if not key or not key.startswith('https://'):raise ValueError('A saved HTTPS posting URL is required')
    if inspect(db).has_table('application_history'):
        for history in db.execute(text("SELECT job_id,application_url FROM application_history WHERE lower(status) IN ('submitted','pending','processing','uncertain')")).mappings():
            if history['job_id']==job_id or normalize_url(history['application_url'])==key:raise ValueError('Existing submitted/pending/uncertain application evidence blocks preparation')
    if inspect(db).has_table('application_queue'):
        if db.execute(text("SELECT id FROM application_queue WHERE job_id=:job AND state IN ('preparing','externally_submitted')"),{'job':job_id}).scalar():raise ValueError('Existing queue worker or confirmed submission blocks duplicate processing')
    return dict(job),key


def create(job_id):
    with engine.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE');job,key=job_ready(db,job_id)
        existing=db.execute(text('SELECT id,job_id FROM browser_applications WHERE application_key=:key OR job_id=:job'),{'key':key,'job':job_id}).mappings().first()
        if existing:
            if existing['job_id']!=job_id:raise ValueError('The same posting already has a preparation record')
            return existing['id']
        stamp=now();result=db.execute(text('''INSERT INTO browser_applications(job_id,application_key,company,title,posting_url,state,created_at,updated_at)
            VALUES(:job,:key,:company,:title,:url,'Matched',:stamp,:stamp)'''),dict(job=job_id,key=key,company=job.get('company'),title=job.get('title'),url=job['url'],stamp=stamp))
        id=result.lastrowid;append_event(db,id,'Matched','MANUALLY_QUEUED_FOR_PREPARATION');return id


def append_event(db,id,state,code,attempt=None):
    db.execute(text('INSERT INTO browser_application_events(application_id,occurred_at,state,code,attempt_id) VALUES(:id,:stamp,:state,:code,:attempt)'),dict(id=id,stamp=now(),state=state,code=code,attempt=attempt))


def detail(id):
    with engine.connect() as db:
        row=db.execute(text('SELECT * FROM browser_applications WHERE id=:id'),{'id':id}).mappings().first()
        if not row:raise ValueError('Preparation not found')
        events=[dict(e) for e in db.execute(text('SELECT * FROM browser_application_events WHERE application_id=:id ORDER BY id'),{'id':id}).mappings()]
    review_fields=[]
    if row.get('artifact_directory'):
        packet=(Path(row['artifact_directory'])/'review_packet.json').resolve()
        if packet.is_relative_to(ARTIFACTS.resolve()) and packet.is_file():
            try:review_fields=json.loads(packet.read_text()).get('fields',[])
            except (ValueError,OSError):pass
    return {'application':dict(row),'events':events,'issues':json.loads(row['issues_json']),'filled':json.loads(row['filled_json']),'review_fields':review_fields}


def claim(id):
    with engine.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        row=db.execute(text('SELECT * FROM browser_applications WHERE id=:id'),{'id':id}).mappings().first()
        if not row:raise ValueError('Preparation not found')
        job,key=job_ready(db,row['job_id'])
        if key!=row['application_key']:raise ValueError('Posting URL changed; retain this history and use manual review')
        resume,path=selected_resume(db,row['job_id'])
        if row['state']=='Application Started':raise ValueError('Preparation already started; use explicit interrupted-session recovery')
        source=candidate_source();token=uuid.uuid4().hex;stamp=now()
        db.execute(text("UPDATE browser_applications SET state='Application Started',started_at=:stamp,updated_at=:stamp,completed_at=NULL,resume_record_id=:resume,resume_sha256=:sha,profile_sha256=:profile,attempt_id=:token,worker_token=:token,error_code=NULL WHERE id=:id"),dict(id=id,stamp=stamp,resume=resume['id'],sha=digest(path.read_bytes()),profile=source['sha256'],token=token))
        append_event(db,id,'Resume Prepared','COMPLETED_RESUME_SELECTED',token);append_event(db,id,'Application Started','MANUAL_PREPARATION_STARTED',token)
        return dict(row),source,path,token


def worker(id):
    from app.application_browser.engine import prepare,PreparationStopped
    from app import cover_letters
    # Reuse only current, integrity-checked, source-grounded letters. No generation or model overlap here.
    try:cover_letters.attach(id)
    except ValueError:pass
    with exclusive_lock('application_browser.lock') as acquired:
        if not acquired:raise ValueError('Another browser preparation is active; retry later')
        row,source,resume,token=claim(id)
        directory=ARTIFACTS/(str(id)+'_'+token);directory.mkdir(parents=True,mode=0o700)
        def checkpoint(state,code):
            with engine.begin() as db:
                if db.execute(text('SELECT worker_token FROM browser_applications WHERE id=:id'),{'id':id}).scalar()!=token:raise PreparationStopped('Workflow changed; stop this browser')
                job_ready(db,row['job_id'])
                db.execute(text('UPDATE browser_applications SET state=:state,updated_at=:stamp WHERE id=:id'),dict(id=id,state=state,stamp=now()))
                append_event(db,id,state,code,token)
        try:
            cover=None
            if row.get('cover_letter_path'):
                candidate=Path(row['cover_letter_path']).resolve()
                if candidate.is_relative_to(ARTIFACTS.resolve()) and candidate.is_file() and digest(candidate.read_bytes())==row.get('cover_letter_sha256') and row.get('cover_profile_sha256')==source['sha256']:cover=candidate
            result=prepare(row['posting_url'],source,answers(),resume,cover_letter=cover,checkpoint=checkpoint,diagnostic_dir=directory)
            if candidate_source()['sha256']!=source['sha256'] or digest(resume.read_bytes())!=detail(id)['application']['resume_sha256']:
                result={'state':'Awaiting User Information','issues':[{'field':'source','reason':'Career profile or resume changed; review and restart'}],'filled':[]}
            error='PREPARATION_REVIEW_REQUIRED' if result['state'] in ('Failed','Manual Application Required') else None
        except PreparationStopped:
            result={'state':'Manual Application Required','issues':[{'field':'navigation','reason':'URL/source/job state changed or is not safe for browser preparation'}],'filled':[]};error='PREPARATION_SAFETY_STOP'
        except Exception:
            # Never store exception text: Playwright errors can embed field values/DOM/URLs.
            result={'state':'Failed','issues':[{'field':'browser','reason':'Browser unavailable or interrupted; review installation and retry locally'}],'filled':[]};error='BROWSER_WORKER_FAILED'
        # Store a private review artifact, never candidate values in audit/error rows or screenshots.
        packet=directory/'review_packet.json'
        packet.write_text(json.dumps({'phase':1,'submitted':False,'profile_sha256':source['sha256'],'fields':result.get('review_fields',[])},indent=2));packet.chmod(0o600)
        with engine.begin() as db:
            current=db.execute(text('SELECT worker_token FROM browser_applications WHERE id=:id'),{'id':id}).scalar()
            if current!=token:return
            # Dismissal can race the browser; prevent a completion from becoming usable.
            try:job_ready(db,row['job_id'])
            except ValueError:result['state']='Manual Application Required';error='JOB_CHANGED_DURING_PREPARATION'
            db.execute(text('''UPDATE browser_applications SET state=:state,platform=:platform,updated_at=:stamp,completed_at=:stamp,
                issues_json=:issues,filled_json=:filled,error_code=:error,artifact_directory=:directory,worker_token=NULL WHERE id=:id'''),dict(id=id,state=result['state'],platform=result.get('platform','Unknown'),stamp=now(),issues=json.dumps(result.get('issues',[])),filled=json.dumps(result.get('filled',[])),error=error,directory=str(directory)))
            append_event(db,id,result['state'],error or 'PREPARATION_FINISHED_NOT_SUBMITTED',token)


def launch(id,confirmed=False):
    if not confirmed:raise ValueError('Explicit preparation authorization is required; submission remains disabled')
    # Give routine readiness failures to the user before starting a background worker.
    with engine.connect() as db:
        row=db.execute(text('SELECT job_id,state,application_key,updated_at FROM browser_applications WHERE id=:id'),{'id':id}).mappings().first()
        if not row:raise ValueError('Preparation not found')
        if row['state']=='Application Started':raise ValueError('A browser workflow is active or interrupted; review/recover it first')
        job_ready(db,row['job_id']);selected_resume(db,row['job_id'])
    # Worker owns the cross-process lock and rechecks job/resume state before browser use.
    def run():
        try:worker(id)
        except ValueError:
            with engine.begin() as db:
                db.exec_driver_sql('BEGIN IMMEDIATE')
                current=db.execute(text('SELECT state,updated_at FROM browser_applications WHERE id=:id AND job_id=:job AND application_key=:key'),{'id':id,'job':row['job_id'],'key':row['application_key']}).mappings().first()
                if current and current['state']!='Application Started' and current['updated_at']==row['updated_at']:
                    db.execute(text("UPDATE browser_applications SET state='Failed',error_code='BROWSER_BUSY_OR_READINESS_CHANGED',updated_at=:stamp WHERE id=:id"),dict(id=id,stamp=now()))
                    append_event(db,id,'Failed','BROWSER_BUSY_OR_READINESS_CHANGED')
    thread=threading.Thread(target=run,daemon=True,name='application-browser-preparation');thread.start()


def save_cover_letter(id,data,confirmed=False):
    if not confirmed:raise ValueError('Confirm that this cover letter uses only documented career facts')
    if not data.startswith(b'%PDF-') or len(data)>5*1024*1024:raise ValueError('Use a reviewed PDF no larger than 5 MB')
    row=detail(id)['application']
    if row['state']=='Application Started':raise ValueError('Wait for the active browser preparation to finish')
    source=candidate_source();directory=ARTIFACTS/('cover_'+uuid.uuid4().hex);directory.mkdir(mode=0o700,parents=True)
    path=directory/'cover_letter.pdf';path.write_bytes(data);path.chmod(0o600)
    with engine.begin() as db:
        db.execute(text('UPDATE browser_applications SET cover_letter_path=:path,cover_letter_sha256=:sha,cover_profile_sha256=:profile,updated_at=:stamp WHERE id=:id'),dict(id=id,path=str(path.resolve()),sha=digest(data),profile=source['sha256'],stamp=now()))
        append_event(db,id,row['state'],'USER_REVIEWED_COVER_LETTER_ATTACHED')


def manual(id):
    with engine.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        if not db.execute(text('SELECT id FROM browser_applications WHERE id=:id'),{'id':id}).scalar():raise ValueError('Preparation not found')
        db.execute(text("UPDATE browser_applications SET state='Manual Application Required',worker_token=NULL,updated_at=:stamp WHERE id=:id"),dict(id=id,stamp=now()))
        append_event(db,id,'Manual Application Required','USER_SELECTED_MANUAL_APPLICATION')


def recover(id):
    with exclusive_lock('application_browser.lock') as acquired:
        if not acquired:raise ValueError('Browser worker is still active; do not interrupt its audit')
        with engine.begin() as db:
            row=db.execute(text('SELECT state FROM browser_applications WHERE id=:id'),{'id':id}).scalar()
            if row not in ('Application Started','Form Completed'):raise ValueError('Only an interrupted started workflow can be recovered')
            db.execute(text("UPDATE browser_applications SET state='Failed',worker_token=NULL,error_code='INTERRUPTED_WORKFLOW',updated_at=:stamp WHERE id=:id"),dict(id=id,stamp=now()))
            append_event(db,id,'Failed','INTERRUPTED_WORKFLOW_RECOVERED')


def candidates():
    from app.application_eligibility import load_rules
    with engine.connect() as db:
        return [dict(row) for row in db.execute(text("SELECT id,company,title,url,match_score FROM jobs WHERE dismissed_at IS NULL AND status IN ('New','Interested') AND match_score>=:score ORDER BY match_score DESC,id DESC LIMIT 50"),{'score':load_rules()['minimum_match_score']}).mappings()]


def weekly_activity(db):
    if not inspect(db).has_table('browser_application_events'):return []
    return [dict(row) for row in db.execute(text('''SELECT e.id,e.application_id,e.occurred_at,e.state,e.code,b.company,b.title,b.posting_url
        FROM browser_application_events e JOIN browser_applications b ON b.id=e.application_id ORDER BY e.id''')).mappings()]
