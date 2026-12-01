"""User-triggered compatibility queue. No profile, mail or application writes."""
from datetime import datetime,timezone,timedelta
from pathlib import Path
import argparse,json,os,signal,subprocess,sys,threading,time,uuid,re,ipaddress,math
from urllib.parse import urlsplit
from sqlalchemy import text,inspect
from app.database import engine
from app.backups import backup_database
from app.application_duplicates import normalize_url
from app.workload_lock import exclusive_lock

ROOT=Path(__file__).resolve().parents[1]
COOLDOWN_SECONDS=5
WORKER_TIMEOUT_SECONDS=35
RECENT_HOURS=24
POLICY_VERSION='2B-v1'

def now():return datetime.now(timezone.utc)
def stamp():return now().isoformat()

def migrate():
    if inspect(engine).has_table('application_compatibility_schema'):
        with engine.connect() as db:
            if db.execute(text('SELECT version FROM application_compatibility_schema')).scalar()==1:return False
        raise ValueError('Compatibility schema requires review')
    backup_database()
    with engine.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        for sql in [
            'CREATE TABLE application_compatibility_schema(version INTEGER PRIMARY KEY,created_at TEXT NOT NULL)',
            '''CREATE TABLE compatibility_batches(id TEXT PRIMARY KEY,state TEXT NOT NULL,cancel_requested INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,finished_at TEXT)''',
            '''CREATE TABLE compatibility_inspections(id INTEGER PRIMARY KEY AUTOINCREMENT,batch_id TEXT NOT NULL,job_id INTEGER NOT NULL,
                application_key TEXT NOT NULL,posting_url TEXT NOT NULL,company TEXT,title TEXT,status TEXT NOT NULL CHECK(status IN ('queued','inspecting','checked','unknown','cancelled')),
                created_at TEXT NOT NULL,started_at TEXT,finished_at TEXT,compatibility_score INTEGER CHECK(compatibility_score BETWEEN 0 AND 100),
                category TEXT,platform TEXT,confidence TEXT,findings_json TEXT,error_code TEXT,policy_version TEXT NOT NULL DEFAULT '2A-v1')''',
            "CREATE UNIQUE INDEX one_active_compatibility_inspection ON compatibility_inspections(application_key) WHERE status IN ('queued','inspecting')",
            '''CREATE TABLE compatibility_events(id INTEGER PRIMARY KEY AUTOINCREMENT,inspection_id INTEGER,batch_id TEXT NOT NULL,
                occurred_at TEXT NOT NULL,event TEXT NOT NULL,error_code TEXT)''',
            'CREATE TABLE compatibility_control(id INTEGER PRIMARY KEY CHECK(id=1),next_start_at TEXT)',
            'INSERT INTO compatibility_control(id) VALUES(1)',
            'CREATE INDEX compatibility_job_history ON compatibility_inspections(job_id,id)',
        ]:db.exec_driver_sql(sql)
        for operation in ('UPDATE','DELETE'):db.exec_driver_sql(f"CREATE TRIGGER immutable_compatibility_events_{operation.lower()} BEFORE {operation} ON compatibility_events BEGIN SELECT RAISE(ABORT,'Append-only compatibility audit'); END")
        db.execute(text('INSERT INTO application_compatibility_schema VALUES(1,:stamp)'),{'stamp':stamp()})
    return True


def exists(db):return inspect(db.get_bind() if hasattr(db,'get_bind') else db).has_table('compatibility_inspections')

def event(db,batch_id,kind,inspection_id=None,error=None):
    db.execute(text('INSERT INTO compatibility_events(inspection_id,batch_id,occurred_at,event,error_code) VALUES(:id,:batch,:stamp,:event,:error)'),dict(id=inspection_id,batch=batch_id,stamp=stamp(),event=kind,error=error))


def rows(db=None):
    def read(connection):
        if not exists(connection):return []
        result=[dict(row) for row in connection.execute(text('''SELECT i.*,j.match_score AS career_match_score,j.dismissed_at,j.status AS job_status
            FROM compatibility_inspections i LEFT JOIN jobs j ON j.id=i.job_id ORDER BY i.id DESC LIMIT 100''')).mappings()]
        for row in result:row['findings']=json.loads(row.get('findings_json') or '{}')
        return result
    if db is not None:return read(db)
    with engine.connect() as connection:return read(connection)


def batches():
    with engine.connect() as db:
        if not exists(db):return []
        return [dict(row) for row in db.execute(text('SELECT * FROM compatibility_batches ORDER BY created_at DESC LIMIT 20')).mappings()]


def details(id):
    with engine.connect() as db:
        row=db.execute(text('SELECT * FROM compatibility_inspections WHERE id=:id'),{'id':id}).mappings().first()
        if not row:raise ValueError('Compatibility inspection not found')
        events=[dict(row) for row in db.execute(text('SELECT * FROM compatibility_events WHERE inspection_id=:id ORDER BY id'),{'id':id}).mappings()]
    data=dict(row);data['findings']=json.loads(data.get('findings_json') or '{}');data['events']=events;return data


def eligible(db):
    from app.application_eligibility import load_rules
    from app.application_queue import TARGET_CATEGORIES
    rules=load_rules()
    jobs=[dict(row) for row in db.execute(text("SELECT id,company,title,url,match_score,category,salary_max FROM jobs WHERE dismissed_at IS NULL AND status IN ('New','Interested') AND match_score>=:score ORDER BY match_score DESC,id DESC LIMIT 100"),{'score':rules['minimum_match_score']}).mappings()]
    return [row for row in jobs if row['category'] in TARGET_CATEGORIES and (row['salary_max'] is None or row['salary_max']>=rules['minimum_annual_salary'])]


def saved_job(db,job_id):
    row=db.execute(text('SELECT id,url,company,title,status,dismissed_at FROM jobs WHERE id=:id'),{'id':job_id}).mappings().first()
    if not row:raise ValueError('Job not found')
    if row['dismissed_at'] or row['status'] not in ('New','Interested'):raise ValueError('Only active, not-dismissed opportunities can be inspected')
    # Structural URL validation without DNS/network; the child revalidates and pins every request.
    from app.application_browser.inspection_security import DANGEROUS
    from urllib.parse import parse_qsl,unquote
    try:
        url=normalize_url(row['url']);p=urlsplit(url or '')
        if p.scheme!='https' or not p.hostname or p.username or p.password or p.port not in (None,443) or '\\' in url or any(ord(c)<33 for c in url):raise ValueError()
        if p.hostname in ('localhost','localhost.localdomain') or p.hostname.endswith(('.localhost','.local','.internal')):raise ValueError()
        try:
            if not ipaddress.ip_address(p.hostname).is_global:raise ValueError('Non-public literal address')
        except ValueError as exc:
            if str(exc)=='Non-public literal address':raise
        if DANGEROUS.search(unquote(p.path)) or any(re.search(r'token|session|password|auth|secret|email|phone',key,re.I) for key,_ in parse_qsl(p.query)):raise ValueError()
    except (ValueError,TypeError):raise ValueError('A public HTTPS posting URL without authentication/personal parameters is required') from None
    return dict(row)


def enqueue(job_ids,confirmed=False):
    with exclusive_lock('application_compatibility.lock') as free:
        if not free:raise ValueError('An inspection controller is active or stopping; wait or cancel its batch first')
    if not confirmed:raise ValueError('Explicit authorization for read-only public inspection is required')
    if not job_ids or len(job_ids)>5:raise ValueError('Choose one to five jobs per batch')
    if len(set(job_ids))!=len(job_ids):job_ids=list(dict.fromkeys(job_ids))
    created=[];reused=[];batch_id=uuid.uuid4().hex
    with engine.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        if db.execute(text("SELECT count(*) FROM compatibility_batches WHERE state IN ('queued','running')")).scalar():
            raise ValueError('An inspection batch is queued/running. Review, cancel or recover it before starting another.')
        for job_id in job_ids:
            job=saved_job(db,job_id);key=normalize_url(job['url'])
            recent=db.execute(text("SELECT id,status,created_at,error_code FROM compatibility_inspections WHERE application_key=:key AND policy_version=:policy ORDER BY id DESC LIMIT 1"),{'key':key,'policy':POLICY_VERSION}).mappings().first()
            recoverable=recent and (recent['status']=='cancelled' or recent.get('error_code') in ('INTERRUPTED_INSPECTION','WORKER_TIMEOUT','WORKER_INTERRUPTED','WORKER_UNAVAILABLE','INSPECTION_WORKER_FAILED','JOB_INACTIVE_OR_CHANGED','NETWORK_TIMEOUT','NETWORK_UNAVAILABLE','DNS_LOOKUP_FAILED','BROWSER_NAVIGATION_TIMEOUT'))
            if recent and not recoverable and (recent['status'] in ('queued','inspecting') or recent['created_at']>(now()-timedelta(hours=RECENT_HOURS)).isoformat()):reused.append(recent['id']);continue
            if not created:db.execute(text("INSERT INTO compatibility_batches(id,state,created_at) VALUES(:id,'queued',:stamp)"),{'id':batch_id,'stamp':stamp()})
            id=db.execute(text("INSERT INTO compatibility_inspections(batch_id,job_id,application_key,posting_url,company,title,status,created_at,policy_version) VALUES(:batch,:job,:key,:url,:company,:title,'queued',:stamp,:policy)"),dict(batch=batch_id,job=job_id,key=key,url=key,company=job.get('company'),title=job.get('title'),stamp=stamp(),policy=POLICY_VERSION)).lastrowid
            event(db,batch_id,'COMPATIBILITY_QUEUED_NOT_APPLICATION',id);created.append(id)
    return {'batch_id':batch_id if created else None,'inspection_ids':created,'reused_ids':reused}


def request_batch(size=5,confirmed=False):
    if not 1<=size<=5:raise ValueError('Batch size must be between one and five')
    with engine.connect() as db:ids=[row['id'] for row in eligible(db)][:size]
    if not ids:raise ValueError('No eligible saved jobs for this batch')
    return enqueue(ids,confirmed)


def cancel(batch_id):
    with engine.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        state=db.execute(text('SELECT state FROM compatibility_batches WHERE id=:id'),{'id':batch_id}).scalar()
        if state is None:raise ValueError('Batch not found')
        if state not in ('queued','running'):return
        db.execute(text("UPDATE compatibility_batches SET cancel_requested=1,state='cancelled',finished_at=:stamp WHERE id=:id"),dict(id=batch_id,stamp=stamp()))
        db.execute(text("UPDATE compatibility_inspections SET status='cancelled',finished_at=:stamp,error_code='CANCELLED' WHERE batch_id=:id AND status IN ('queued','inspecting')"),dict(id=batch_id,stamp=stamp()))
        event(db,batch_id,'USER_CANCELLED_INSPECTION_BATCH')


def is_cancelled(batch_id):
    with engine.connect() as db:
        row=db.execute(text('SELECT cancel_requested,state FROM compatibility_batches WHERE id=:id'),{'id':batch_id}).first()
        return not row or bool(row[0]) or row[1] not in ('queued','running')


def claim(id):
    with engine.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE');row=db.execute(text('SELECT * FROM compatibility_inspections WHERE id=:id'),{'id':id}).mappings().first()
        if not row or row['status']!='queued':return None
        job=saved_job(db,row['job_id'])
        if normalize_url(job['url'])!=row['application_key']:raise ValueError('Posting changed; start a new reviewed inspection')
        if db.execute(text('SELECT cancel_requested FROM compatibility_batches WHERE id=:id'),{'id':row['batch_id']}).scalar():return None
        db.execute(text("UPDATE compatibility_inspections SET status='inspecting',started_at=:stamp WHERE id=:id"),dict(id=id,stamp=stamp()))
        event(db,row['batch_id'],'PUBLIC_INSPECTION_STARTED_NOT_APPLICATION',id)
        return dict(row)


def finish(id,result):
    with engine.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE');row=db.execute(text('SELECT * FROM compatibility_inspections WHERE id=:id'),{'id':id}).mappings().first()
        if not row or row['status']!='inspecting':return False
        try:
            job=saved_job(db,row['job_id'])
            if normalize_url(job['url'])!=row['application_key']:raise ValueError()
        except ValueError:result={'score':None,'category':'Unknown','confidence':'Low','error':'JOB_CHANGED_DURING_INSPECTION','next_action':'Review current job information before rechecking.'}
        db.execute(text('''UPDATE compatibility_inspections SET status=:status,finished_at=:stamp,compatibility_score=:score,
            category=:category,platform=:platform,confidence=:confidence,findings_json=:findings,error_code=:error WHERE id=:id'''),
            dict(id=id,status='checked' if result.get('score') is not None else 'unknown',stamp=stamp(),score=result.get('score'),category=result.get('category','Unknown'),platform=result.get('platform','Unknown'),confidence=result.get('confidence','Low'),findings=json.dumps(result),error=result.get('error')))
        event(db,row['batch_id'],'COMPATIBILITY_CHECKED_NOT_APPLICATION' if result.get('score') is not None else 'COMPATIBILITY_UNKNOWN_NOT_APPLICATION',id,result.get('error'))
        return True


def worker(id):
    try:row=claim(id)
    except ValueError:
        mark_unknown(id,'JOB_INACTIVE_OR_CHANGED');return
    if not row:return
    from app.application_browser.compatibility import inspect_public
    result=inspect_public(row['posting_url'],cancelled=lambda:is_cancelled(row['batch_id']))
    finish(id,result)


def stop_process(process):
    if process.poll() is not None:return
    try:os.killpg(process.pid,signal.SIGTERM)
    except ProcessLookupError:return
    try:process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        try:os.killpg(process.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        process.wait(timeout=2)


def mark_unknown(id,code):
    with engine.begin() as db:
        row=db.execute(text("SELECT batch_id FROM compatibility_inspections WHERE id=:id AND status IN ('queued','inspecting')"),{'id':id}).first()
        if row:
            result={'score':None,'category':'Unknown','confidence':'Low','error':code,'next_action':'Review the error; no technical compatibility score was established.'}
            db.execute(text("UPDATE compatibility_inspections SET status='unknown',finished_at=:stamp,category='Unknown',confidence='Low',error_code=:code,findings_json=:result WHERE id=:id"),dict(id=id,stamp=stamp(),code=code,result=json.dumps(result)))
            event(db,row[0],'COMPATIBILITY_UNKNOWN_NOT_APPLICATION',id,code)


def run_batch(batch_id):
    with exclusive_lock('application_compatibility.lock') as acquired:
        if not acquired:return
        with engine.begin() as db:
            if is_cancelled(batch_id):return
            db.execute(text("UPDATE compatibility_batches SET state='running' WHERE id=:id AND state='queued'"),{'id':batch_id})
        while not is_cancelled(batch_id):
            with engine.connect() as db:
                id=db.execute(text("SELECT id FROM compatibility_inspections WHERE batch_id=:batch AND status='queued' ORDER BY id LIMIT 1"),{'batch':batch_id}).scalar()
                due=db.execute(text('SELECT next_start_at FROM compatibility_control WHERE id=1')).scalar()
            if id is None:break
            while due and now()<datetime.fromisoformat(due):
                if is_cancelled(batch_id):return
                time.sleep(.1)
            process=None
            try:
                env={key:os.environ[key] for key in ('HOME','PATH','LANG','LC_ALL','TZ','XDG_RUNTIME_DIR','SSL_CERT_FILE','SSL_CERT_DIR') if key in os.environ}
                env.update(PYTHONDONTWRITEBYTECODE='1',PYTHONNOUSERSITE='1',PLAYWRIGHT_BROWSERS_PATH=str(ROOT/'data/browser_runtime'))
                process=subprocess.Popen([str(ROOT/'.venv/bin/python'),'-B','-m','app.application_compatibility','--worker',str(id)],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
                deadline=time.monotonic()+WORKER_TIMEOUT_SECONDS
                while process.poll() is None:
                    if is_cancelled(batch_id):return
                    if time.monotonic()>deadline:stop_process(process);mark_unknown(id,'WORKER_TIMEOUT');break
                    time.sleep(.1)
                with engine.connect() as db:state=db.execute(text('SELECT status FROM compatibility_inspections WHERE id=:id'),{'id':id}).scalar()
                if state in ('queued','inspecting'):mark_unknown(id,'WORKER_INTERRUPTED')
            except (OSError,subprocess.SubprocessError):
                if process:stop_process(process)
                mark_unknown(id,'WORKER_UNAVAILABLE')
            finally:
                if process and process.poll() is None:stop_process(process)
            with engine.begin() as db:
                payload=db.execute(text('SELECT findings_json FROM compatibility_inspections WHERE id=:id'),{'id':id}).scalar()
                observed=float(json.loads(payload or '{}').get('crawl_delay_seconds',0))
                delay=max(COOLDOWN_SECONDS,min(30,observed)) if math.isfinite(observed) else COOLDOWN_SECONDS
                db.execute(text('UPDATE compatibility_control SET next_start_at=:due WHERE id=1'),{'due':(now()+timedelta(seconds=delay)).isoformat()})
        with engine.begin() as db:
            db.execute(text("UPDATE compatibility_batches SET state='completed',finished_at=:stamp WHERE id=:id AND state='running'"),dict(id=batch_id,stamp=stamp()))


def launch(batch_id):
    if batch_id:threading.Thread(target=run_batch,args=(batch_id,),daemon=True,name='read-only-compatibility-batch').start()


def recover(batch_id):
    with exclusive_lock('application_compatibility.lock') as acquired:
        if not acquired:raise ValueError('An inspection worker is still active; cancel it rather than recovering it')
        with engine.begin() as db:
            state=db.execute(text('SELECT state FROM compatibility_batches WHERE id=:id'),{'id':batch_id}).scalar()
            if state not in ('queued','running'):raise ValueError('No interrupted batch to recover')
            db.execute(text("UPDATE compatibility_batches SET state='interrupted',cancel_requested=1,finished_at=:stamp WHERE id=:id"),dict(id=batch_id,stamp=stamp()))
            db.execute(text("UPDATE compatibility_inspections SET status='unknown',finished_at=:stamp,error_code='INTERRUPTED_INSPECTION',category='Unknown',confidence='Low' WHERE batch_id=:id AND status IN ('queued','inspecting')"),dict(id=batch_id,stamp=stamp()))
            event(db,batch_id,'INTERRUPTED_BATCH_RECOVERED_NO_APPLICATION')


def preparation_advice(db,job_id):
    if not exists(db):return None
    job=db.execute(text('SELECT url FROM jobs WHERE id=:id'),{'id':job_id}).scalar()
    row=db.execute(text("SELECT * FROM compatibility_inspections WHERE application_key=:key ORDER BY id DESC LIMIT 1"),{'key':normalize_url(job)}).mappings().first()
    if not row:return None
    if row['status'] in ('queued','inspecting'):return 'Compatibility inspection is pending; review its result before starting local preparation.'
    if row['status'] in ('unknown','cancelled'):return 'Compatibility was not established. Review inspection findings and use manual handling before retrying preparation.'
    findings=json.loads(row.get('findings_json') or '{}')
    if row['compatibility_score'] is not None and row['compatibility_score']<40 or findings.get('authentication') or findings.get('captcha') or findings.get('access_restriction'):
        return 'Latest compatibility findings require manual/authentication handling. Phase 1 preparation has not been authorized by this inspection.'
    return None


def main():
    parser=argparse.ArgumentParser(description='Private read-only inspection subprocess; no submissions');parser.add_argument('--worker',type=int,required=True);args=parser.parse_args()
    try:worker(args.worker)
    except Exception:
        mark_unknown(args.worker,'INSPECTION_WORKER_FAILED');raise SystemExit(1)

if __name__=='__main__':main()
