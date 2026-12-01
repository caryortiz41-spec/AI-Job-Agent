"""Bounded Phase 2B local orchestration. No employer writes or submission capability."""
import argparse, hashlib, json, os, subprocess, threading, time, uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from sqlalchemy import text, inspect
from app.database import engine, SessionLocal
from app.workload_lock import exclusive_lock
from app import application_automation as a, application_compatibility as c

ROOT=a.ROOT
DEFAULTS={'compatibility_enabled':False,'preparation_enabled':False,'cover_letters_enabled':True,
          'daily_inspection_budget':10,'batch_size':5,'daily_preparation_budget':1,'daily_cover_budget':2}

def stamp():return datetime.now(timezone.utc).isoformat()
def today():return datetime.now(ZoneInfo('America/New_York')).date().isoformat()
def migrate():
    if inspect(engine).has_table('application_autonomy_settings'):
        settings_history_migrate();return False
    from app.backups import backup_database
    backup_database()
    with engine.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        db.exec_driver_sql('CREATE TABLE application_autonomy_settings(id INTEGER PRIMARY KEY CHECK(id=1),settings_json TEXT NOT NULL,revision INTEGER NOT NULL,updated_at TEXT NOT NULL)')
        db.exec_driver_sql('CREATE TABLE application_autonomy_events(id INTEGER PRIMARY KEY AUTOINCREMENT,occurred_at TEXT NOT NULL,day TEXT NOT NULL,kind TEXT NOT NULL,job_id INTEGER,source_hash TEXT,code TEXT NOT NULL)')
        db.exec_driver_sql('CREATE TABLE application_autonomy_tasks(id INTEGER PRIMARY KEY AUTOINCREMENT,day TEXT NOT NULL,kind TEXT NOT NULL,job_id INTEGER NOT NULL,source_hash TEXT NOT NULL,status TEXT NOT NULL,created_at TEXT NOT NULL,finished_at TEXT,code TEXT,UNIQUE(kind,job_id,source_hash))')
        for op in ('UPDATE','DELETE'):
            db.exec_driver_sql(f"CREATE TRIGGER immutable_autonomy_{op.lower()} BEFORE {op} ON application_autonomy_events BEGIN SELECT RAISE(ABORT,'Append-only automation audit'); END")
        db.execute(text('INSERT INTO application_autonomy_settings VALUES(1,:settings,1,:stamp)'),dict(settings=json.dumps(DEFAULTS),stamp=stamp()))
        create_settings_history(db)
    return True

def create_settings_history(db):
    db.exec_driver_sql('CREATE TABLE application_autonomy_setting_history(id INTEGER PRIMARY KEY AUTOINCREMENT,occurred_at TEXT NOT NULL,actor TEXT NOT NULL,before_json TEXT NOT NULL,after_json TEXT NOT NULL)')
    for op in ('UPDATE','DELETE'):
        db.exec_driver_sql(f"CREATE TRIGGER immutable_autonomy_settings_{op.lower()} BEFORE {op} ON application_autonomy_setting_history BEGIN SELECT RAISE(ABORT,'Append-only setting history'); END")

def settings_history_migrate():
    if inspect(engine).has_table('application_autonomy_setting_history'):return
    from app.backups import backup_database
    backup_database()
    with engine.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE');create_settings_history(db)

def record_settings(db,before,after):
    import getpass
    db.execute(text('INSERT INTO application_autonomy_setting_history(occurred_at,actor,before_json,after_json) VALUES(:stamp,:actor,:before,:after)'),dict(stamp=stamp(),actor='Local OS account: '+getpass.getuser()+' (not authenticated browser identity)',before=json.dumps(before),after=json.dumps(after)))

def settings():
    if not inspect(engine).has_table('application_autonomy_settings'):return dict(DEFAULTS)
    with engine.connect() as db:row=db.execute(text('SELECT * FROM application_autonomy_settings WHERE id=1')).mappings().one()
    return dict(DEFAULTS,**json.loads(row['settings_json']),revision=row['revision'])

def event(db,kind,code,job=None,source=None):
    db.execute(text('INSERT INTO application_autonomy_events(occurred_at,day,kind,job_id,source_hash,code) VALUES(:stamp,:day,:kind,:job,:source,:code)'),dict(stamp=stamp(),day=today(),kind=kind,job=job,source=source,code=code))

def save_settings(values,revision):
    clean={key:bool(values[key]) for key in ('compatibility_enabled','preparation_enabled','cover_letters_enabled')}
    limits={'daily_inspection_budget':(1,25),'batch_size':(1,5),'daily_preparation_budget':(1,3),'daily_cover_budget':(1,5)}
    for key,(lo,hi) in limits.items():
        value=int(values[key])
        if not lo<=value<=hi:raise ValueError('Automation limit is outside the permitted range')
        clean[key]=value
    with engine.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        current=db.execute(text('SELECT * FROM application_autonomy_settings WHERE id=1')).mappings().one()
        if current['revision']!=revision:raise ValueError('Settings changed in another tab; reload before saving')
        stop_compatibility=bool(json.loads(current['settings_json'])['compatibility_enabled'] and not clean['compatibility_enabled'])
        if json.loads(current['settings_json'])!=clean:
            record_settings(db,json.loads(current['settings_json']),clean)
            db.execute(text('UPDATE application_autonomy_settings SET settings_json=:value,revision=revision+1,updated_at=:stamp WHERE id=1'),dict(value=json.dumps(clean),stamp=stamp()))
            event(db,'settings','PERSISTENT_LOCAL_AUTOMATION_SETTING_CHANGED')
    if stop_compatibility:stop_batches()

def pause_checks():
    with engine.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        row=db.execute(text('SELECT settings_json FROM application_autonomy_settings WHERE id=1')).scalar_one();values=json.loads(row)
        if values['compatibility_enabled']:
            before=dict(values);values['compatibility_enabled']=False
            record_settings(db,before,values)
            db.execute(text('UPDATE application_autonomy_settings SET settings_json=:s,revision=revision+1,updated_at=:stamp WHERE id=1'),dict(s=json.dumps(values),stamp=stamp()))
        event(db,'settings','COMPATIBILITY_CHECKS_PAUSED')
    stop_batches()

def stop_batches():
    for batch in c.batches():
        if batch['state'] in ('queued','running'):c.cancel(batch['id'])

def permitted(kind):
    key={'inspection':'compatibility_enabled','preparation':'preparation_enabled','cover':'cover_letters_enabled'}[kind]
    return settings()[key]

def revision(job,kind=''):
    payload={k:job.get(k) for k in ('company','title','description','url','match_score','dismissal_revision')}
    payload['policy']='2B-v1'
    if kind=='preparation':
        payload['answers']=a.answers()
    if kind=='cover':
        with engine.connect() as db:
            row=db.execute(text("SELECT id,markdown_path,pdf_path FROM resume_history WHERE job_id=:id AND status='completed' ORDER BY id DESC LIMIT 1"),{'id':job['id']}).first()
        payload['resume_record']=row[0] if row else None
    return hashlib.sha256(json.dumps(payload,sort_keys=True).encode()+a.PROFILE.read_bytes()).hexdigest()

def eligible():
    """Respect canonical preferences/explicit rejections; never upgrade preliminary scores."""
    from app.application_queue import TARGET_CATEGORIES
    from app.application_eligibility import load_rules
    from app.location_eligibility import evaluate_location
    from app.models import Job
    rules=load_rules();out=[]
    with SessionLocal() as db:
        jobs=db.query(Job).filter(Job.dismissed_at.is_(None),Job.status.in_(['New','Interested']),Job.match_score>=rules['minimum_match_score']).order_by(Job.match_score.desc(),Job.id.desc()).limit(100).all()
        for job in jobs:
            if job.category not in TARGET_CATEGORIES or not job.description or len(job.description.strip())<150:continue
            decisions={r[0]:r[1] for r in db.execute(text('SELECT exception_type,decision FROM application_exception_approvals WHERE job_id=:id'),{'id':job.id})}
            if 'rejected' in decisions.values():continue
            if db.execute(text("SELECT count(*) FROM application_approvals WHERE job_id=:id AND decision='rejected'"),{'id':job.id}).scalar():continue
            if job.salary_max is not None and job.salary_max<rules['minimum_annual_salary']:continue
            if (job.salary_min is None or job.salary_min<rules['minimum_annual_salary']) and decisions.get('salary')!='approved':continue
            if evaluate_location(job.location)[0]!='eligible' and decisions.get('location')!='approved':continue
            # Canonical duplicate submission and pending evidence must still block all automatic preparation.
            from app.application_queue import duplicate_reason
            queue_id=None
            if inspect(db.get_bind()).has_table('application_queue'):
                own=db.execute(text('SELECT id,state FROM application_queue WHERE job_id=:id'),{'id':job.id}).mappings().first()
                if own and own['state'] in ('preparing','externally_submitted','skipped'):continue
                queue_id=own['id'] if own else None
            if duplicate_reason(db,job,exclude_id=queue_id):continue
            out.append({col.name:getattr(job,col.name) for col in Job.__table__.columns})
    return out

def reserve(kind,job):
    s=settings();limit=s[{'inspection':'daily_inspection_budget','preparation':'daily_preparation_budget','cover':'daily_cover_budget'}[kind]]
    source=revision(job,kind)
    with engine.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        if not permitted(kind):return None
        count=db.execute(text('SELECT count(*) FROM application_autonomy_tasks WHERE day=:day AND kind=:kind'),dict(day=today(),kind=kind)).scalar()
        if count>=limit:return None
        old=db.execute(text('SELECT id FROM application_autonomy_tasks WHERE kind=:kind AND job_id=:job AND source_hash=:source'),dict(kind=kind,job=job['id'],source=source)).scalar()
        if old:return None
        id=db.execute(text("INSERT INTO application_autonomy_tasks(day,kind,job_id,source_hash,status,created_at) VALUES(:day,:kind,:job,:source,'running',:stamp)"),dict(day=today(),kind=kind,job=job['id'],source=source,stamp=stamp())).lastrowid
        event(db,kind,'AUTOMATIC_LOCAL_TASK_STARTED_NOT_SUBMITTED',job['id'],source)
        return id

def finish(id,code,status='completed'):
    with engine.begin() as db:
        task=db.execute(text('SELECT * FROM application_autonomy_tasks WHERE id=:id'),{'id':id}).mappings().one()
        if task['status']!='running':return
        db.execute(text('UPDATE application_autonomy_tasks SET status=:status,finished_at=:stamp,code=:code WHERE id=:id'),dict(id=id,status=status,stamp=stamp(),code=code))
        event(db,task['kind'],code,task['job_id'],task['source_hash'])

def run():
    """One bounded serial worker. Search only spawns it; model lock remains authoritative."""
    with exclusive_lock('application_autonomy.lock') as free:
        if not free:return
        migrate()
        with engine.begin() as db:
            interrupted=list(db.execute(text("SELECT id FROM application_autonomy_tasks WHERE status='running'")).scalars())
        for id in interrupted:finish(id,'INTERRUPTED_NO_AUTOMATIC_RETRY','failed')
        started=time.monotonic();s=settings();inspected=0;readiness_count=0
        for job in eligible():
            if time.monotonic()-started>900:break
            if permitted('inspection') and inspected<s['batch_size']:
                # Restrictions/gates are terminal for unattended checks, regardless of age or job edits.
                with engine.connect() as db:
                    prior=db.execute(text('SELECT status,error_code,created_at,findings_json FROM compatibility_inspections WHERE application_key=:key ORDER BY id DESC LIMIT 1'),{'key':c.normalize_url(job['url'])}).mappings().first()
                restricted=prior and (prior['error_code'] or json.loads(prior['findings_json'] or '{}').get('authentication') or json.loads(prior['findings_json'] or '{}').get('captcha'))
                recent=prior and prior['created_at']>(c.now()-c.timedelta(hours=c.RECENT_HOURS)).isoformat()
                if not restricted and not recent:
                    task=reserve('inspection',job)
                    if task:
                        try:
                            result=c.enqueue([job['id']],True)
                            if not permitted('inspection'):
                                if result['batch_id']:c.cancel(result['batch_id'])
                                finish(task,'PAUSED_BEFORE_INSPECTION','skipped');continue
                            c.run_batch(result['batch_id']) if result['batch_id'] else None
                            finish(task,'COMPATIBILITY_RECORDED_NOT_APPLICATION');inspected+=1
                        except Exception:finish(task,'INSPECTION_DEFERRED_OR_BLOCKED','failed')
            # Every step rechecks dismissal, preferences, source and current enablement.
            if job['id'] not in {j['id'] for j in eligible()}:continue
            # Local-only, bounded readiness evidence piggybacks on this worker; it makes
            # no browser request, model call, upload or employer-side change.
            if readiness_count<min(5,s['batch_size']):
                try:
                    from app.application_readiness import assess_and_store
                    from app.database import engine as canonical_engine
                    if engine is canonical_engine:
                        assess_and_store(job['id'],db_engine=engine)
                    else:
                        # A fixture/alternate store must never read or write production data.
                        assess_and_store(job['id'],db_engine=engine,backup=lambda:None)
                    readiness_count+=1
                except Exception:
                    # A malformed/missing source is captured by the next explicit review;
                    # readiness cannot interrupt the established local preparation flow.
                    pass
            for kind in ('cover','preparation','cover'):
                if not permitted(kind):continue
                if kind=='cover':
                    from app.resume_history import latest_completed_resume
                    if not latest_completed_resume(job['id']):continue
                if time.monotonic()-started>900:break
                task=reserve(kind,job)
                if task:run_task(task,timeout=min(540,max(1,900-(time.monotonic()-started))))

def worker_env():
    env={k:os.environ[k] for k in ('HOME','PATH','LANG','LC_ALL','TZ','XDG_RUNTIME_DIR','SSL_CERT_FILE','SSL_CERT_DIR') if k in os.environ}
    env.update(PYTHONDONTWRITEBYTECODE='1',PYTHONNOUSERSITE='1')
    return env

def run_task(task,timeout=540):
    process=None
    try:
        process=subprocess.Popen([str(ROOT/'.venv/bin/python'),'-B','-m','app.application_autonomy','--task',str(task)],cwd=ROOT,env=worker_env(),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
        deadline=time.monotonic()+timeout
        with engine.connect() as db:kind=db.execute(text('SELECT kind FROM application_autonomy_tasks WHERE id=:id'),{'id':task}).scalar_one()
        while process.poll() is None:
            if not permitted(kind):
                c.stop_process(process);finish(task,'AUTOMATION_PAUSED','skipped');return
            if time.monotonic()>deadline:
                c.stop_process(process);finish(task,'LOCAL_TASK_TIMEOUT_NO_AUTOMATIC_RETRY','failed');return
            time.sleep(.2)
        with engine.connect() as db:state=db.execute(text('SELECT status FROM application_autonomy_tasks WHERE id=:id'),{'id':task}).scalar_one()
        if state=='running':finish(task,'LOCAL_WORKER_INTERRUPTED_NO_AUTOMATIC_RETRY','failed')
    except Exception:finish(task,'LOCAL_WORKER_UNAVAILABLE','failed')
    finally:
        if process and process.poll() is None:c.stop_process(process)

def perform(task):
    with engine.connect() as db:row=db.execute(text('SELECT * FROM application_autonomy_tasks WHERE id=:id'),{'id':task}).mappings().one()
    if row['status']!='running':return
    try:
        job=next((j for j in eligible() if j['id']==row['job_id']),None)
        if not job or revision(job,row['kind'])!=row['source_hash'] or not permitted(row['kind']):
            finish(task,'SOURCE_OR_SETTING_CHANGED','skipped');return
        if row['kind']=='preparation':
            with a.engine.connect() as db:a.job_ready(db,job['id'])
            from app.resume_history import latest_completed_resume
            if not latest_completed_resume(job['id']):
                from app.resume_tasks import _generate
                _generate(job['id'])
            if not permitted('preparation'):
                finish(task,'PAUSED_BEFORE_LOCAL_PREPARATION','skipped');return
            appid=a.create(job['id']);a.worker(appid)
            result=a.detail(appid)['application']
            finish(task,'LOCAL_PREPARATION_RECORDED_NOT_SUBMITTED' if result['state']=='Awaiting Final Approval' else 'LOCAL_PREPARATION_REQUIRES_ATTENTION','completed' if result['state']=='Awaiting Final Approval' else 'attention')
        elif row['kind']=='cover':
            from app import cover_letters
            cover_letters.generate(job['id'])
            finish(task,'COVER_LETTER_SAVED_LOCALLY_NOT_SENT')
    except Exception:finish(task,'LOCAL_PREPARATION_OR_DOCUMENT_REQUIRES_ATTENTION','failed')

def launch():
    """Transient bounded local-work service survives completion of the search oneshot.

    No timer/unit file is installed or changed. A stable unit name and worker lock
    coalesce simultaneous requests from search, resume preparation and dashboard.
    """
    env=worker_env()
    command=['/usr/bin/systemd-run','--user','--no-block','--collect',
             '--unit=ai-job-agent-local-automation',
             '--description=AI Job Agent bounded local application preparation (no submissions)',
             '--property=WorkingDirectory='+str(ROOT),'--property=RuntimeMaxSec=960',
             '--property=UMask=0077','--property=KillMode=control-group',
             '--property=NoNewPrivileges=true','--property=StandardOutput=journal','--property=StandardError=journal',
             '/usr/bin/env','-i',*[k+'='+v for k,v in env.items()],
             str(ROOT/'.venv/bin/python'),'-B','-m','app.application_autonomy','--run']
    result=subprocess.run(command,cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=3,check=False)
    if result.returncode:
        active=subprocess.run(['/usr/bin/systemctl','--user','is-active','--quiet','ai-job-agent-local-automation.service'],env=env,capture_output=True,timeout=3,check=False)
        if active.returncode==0:return True  # Existing worker owns the same bounded task.
        with engine.begin() as db:event(db,'worker','WORKER_ALREADY_ACTIVE_OR_SERVICE_UNAVAILABLE')
    return result.returncode==0

def snapshot():
    s=settings()
    if not inspect(engine).has_table('application_autonomy_tasks'):return dict(settings=s,tasks=[],events=[],counts={})
    with engine.connect() as db:
        tasks=[dict(r) for r in db.execute(text('SELECT t.*,j.company,j.title FROM application_autonomy_tasks t LEFT JOIN jobs j ON j.id=t.job_id ORDER BY t.id DESC LIMIT 50')).mappings()]
        events=[dict(r) for r in db.execute(text('SELECT * FROM application_autonomy_events ORDER BY id DESC LIMIT 30')).mappings()]
        counts={}
        def on_day(value):
            if not value:return False
            try:
                dt=datetime.fromisoformat(value.replace('Z','+00:00'))
                if dt.tzinfo is None:dt=dt.replace(tzinfo=timezone.utc)
                return dt.astimezone(ZoneInfo('America/New_York')).date().isoformat()==today()
            except (ValueError,TypeError):return False
        for kind,table,query in [
            ('inspection','compatibility_inspections',"SELECT job_id,finished_at FROM compatibility_inspections WHERE status IN ('checked','unknown')"),
            ('preparation','browser_application_events',"SELECT application_id,occurred_at FROM browser_application_events WHERE state='Awaiting Final Approval'"),
            ('cover','cover_letter_records',"SELECT id,created_at FROM cover_letter_records WHERE status='ready'")]:
            counts[kind]=len({r[0] for r in db.execute(text(query)) if on_day(r[1])}) if inspect(db).has_table(table) else 0
        latest_covers={}
        if inspect(db).has_table('cover_letter_records'):
            for row in db.execute(text('SELECT job_id,status,created_at FROM cover_letter_records ORDER BY id')).mappings():latest_covers[row['job_id']]=row
        attention=set()
        for row in tasks:
            if row['status'] not in ('failed','attention'):continue
            cover=latest_covers.get(row['job_id'])
            if row['kind']=='cover' and cover and cover['status']=='ready' and cover['created_at']>(row['finished_at'] or row['created_at']):continue
            attention.add(row['job_id'])
        attention.update(job for job,row in latest_covers.items() if row['status']=='requires_correction')
        if inspect(db).has_table('browser_applications'):
            attention.update(db.execute(text("SELECT job_id FROM browser_applications WHERE state IN ('Awaiting User Information','Awaiting Authentication','Failed','Manual Application Required')")).scalars())
        counts['attention']=len(attention)

    return dict(settings=s,tasks=tasks,events=events,counts=counts)

if __name__=='__main__':
    parser=argparse.ArgumentParser();group=parser.add_mutually_exclusive_group(required=True);group.add_argument('--run',action='store_true');group.add_argument('--task',type=int);args=parser.parse_args();run() if args.run else perform(args.task)
