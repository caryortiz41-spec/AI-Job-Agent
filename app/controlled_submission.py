"""Single-application pilot; exact per-package manual release, never scheduled."""
import hashlib,json,secrets
from contextlib import nullcontext
from pathlib import Path
from sqlalchemy import text,inspect
from app.database import engine
from app import application_readiness as readiness,application_automation as automation

STATES=('PREPARED','READY_FOR_REVIEW','AUTHORIZED','SUBMITTING','SUBMITTED_VERIFIED','FAILED_BEFORE_SUBMISSION','UNKNOWN_OUTCOME','MANUAL_REVIEW_REQUIRED')
# No persistent or blanket live-release setting. A one-time reviewed posting/version
# consent is supplied only by the explicitly confirmed browser POST.
LIVE_RELEASE_AUTHORIZATION=None

def encoded(value):return json.dumps(value,sort_keys=True,ensure_ascii=False,default=str)
def sha(value):return hashlib.sha256(encoded(value).encode()).hexdigest()

def migrate(target=engine):
    if inspect(target).has_table('pilot_packages'):return
    with target.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        db.exec_driver_sql('CREATE TABLE IF NOT EXISTS pilot_packages(id INTEGER PRIMARY KEY,job_id INTEGER NOT NULL,posting_key TEXT NOT NULL,version TEXT NOT NULL,package_json TEXT NOT NULL,review_token TEXT NOT NULL,created_at TEXT NOT NULL)')
        db.exec_driver_sql('CREATE TABLE IF NOT EXISTS pilot_events(id INTEGER PRIMARY KEY,package_id INTEGER NOT NULL REFERENCES pilot_packages(id),state TEXT NOT NULL CHECK(state IN ('+','.join("'"+s+"'" for s in STATES)+')),occurred_at TEXT NOT NULL,evidence_json TEXT NOT NULL)')
        for table in ('pilot_packages','pilot_events'):
            for op in ('UPDATE','DELETE'):
                db.exec_driver_sql(f"CREATE TRIGGER IF NOT EXISTS immutable_{table}_{op} BEFORE {op} ON {table} BEGIN SELECT RAISE(ABORT,'Append-only submission evidence'); END")

def event(db,id,state,evidence=None):
    db.execute(text('INSERT INTO pilot_events(package_id,state,occurred_at,evidence_json) VALUES(:id,:state,:at,:e)'),dict(id=id,state=state,at=readiness.stamp(),e=encoded(evidence or {})))

def package(db,job_id):
    assessment=readiness.assess_job(db,job_id)
    job=dict(db.execute(text('SELECT * FROM jobs WHERE id=:id'),{'id':job_id}).mappings().one())
    blocks=list(assessment['blockers'])
    if assessment['platform'] not in ('Greenhouse','Lever'):blocks.append('Only recognized Greenhouse and Lever native forms are supported')
    inspection=db.execute(text('SELECT findings_json FROM compatibility_inspections WHERE job_id=:id ORDER BY id DESC LIMIT 1'),{'id':job_id}).scalar()
    fields=json.loads(inspection or '{}').get('fields',[])
    values={};source=automation.candidate_source();answers=automation.answers()
    from app.application_browser.profile import resolve,SENSITIVE,ASSERTION_KEYS
    for f in fields:
        key=f.get('semantic')
        if key in ('resume','cover_letter'):continue
        if not key or key in ASSERTION_KEYS or SENSITIVE.search(key):
            if f.get('required'):blocks.append('Unresolved declaration or field: '+str(key))
            continue
        record,reason=resolve(key,source,answers)
        if record:values[key]=record['value']
        elif f.get('required'):blocks.append('Missing verified answer: '+str(key))
    documents={}
    try:
        resume,path=automation.selected_resume(db,job_id)
        documents['resume']={'path':str(path),'filename':path.name,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
    except ValueError as exc:blocks.append(str(exc))
    if any(f.get('semantic')=='cover_letter' and f.get('required') for f in fields):
        cover=db.execute(text("SELECT pdf_path FROM cover_letter_records WHERE job_id=:id AND status='ready' ORDER BY id DESC LIMIT 1"),{'id':job_id}).scalar() if inspect(db).has_table('cover_letter_records') else None
        if cover and readiness._valid_pdf(cover,readiness.ROOT/'resumes'):
            p=Path(cover);documents['cover_letter']={'path':str(p),'filename':p.name,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
        else:blocks.append('Required current cover letter missing')
    return dict(job_id=job_id,company=job['company'],title=job['title'],url=job['url'],platform=assessment['platform'],values=values,documents=documents,fields=fields,duplicate=assessment['duplicate_warnings'],blockers=sorted(set(blocks)),readiness=assessment['status'],source=assessment['source_sha256'])

def prepare(job_id,target=engine):
    migrate(target)
    with target.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE');p=package(db,job_id)
        from app.application_duplicates import normalize_url
        db.execute(text('INSERT INTO pilot_packages(job_id,posting_key,version,package_json,review_token,created_at) VALUES(:job,:key,:v,:p,:t,:at)'),dict(job=job_id,key=normalize_url(p['url']),v=sha(p),p=encoded(p),t=secrets.token_urlsafe(32),at=readiness.stamp()))
        id=db.execute(text('SELECT last_insert_rowid()')).scalar()
        event(db,id,'PREPARED');event(db,id,'MANUAL_REVIEW_REQUIRED' if p['blockers'] else 'READY_FOR_REVIEW')
    return id

def rows(target=engine):
    if not inspect(target).has_table('pilot_packages'):return []
    with target.connect() as db:
        return [dict(r,package=json.loads(r['package_json']),events=[dict(e) for e in db.execute(text('SELECT * FROM pilot_events WHERE package_id=:id ORDER BY id'),{'id':r['id']}).mappings()]) for r in db.execute(text('SELECT p.*,(SELECT state FROM pilot_events e WHERE e.package_id=p.id ORDER BY e.id DESC LIMIT 1) state FROM pilot_packages p ORDER BY p.id DESC')).mappings()]

def documents_intact(package):
    """Reject missing/modified reviewed files *before* recording authorization.

    A second browser-side checksum check remains in place for changes that
    happen after this preflight but before any actual form upload.
    """
    files=package.get('documents',{})
    if not isinstance(files,dict):return False
    for document in files.values():
        if not isinstance(document,dict):return False
        path=document.get('path');expected=document.get('sha256')
        if not isinstance(path,str) or not isinstance(expected,str) or len(expected)!=64:
            return False
        try:
            file=Path(path)
            if not file.is_file() or not 0<file.stat().st_size<=30_000_000:return False
            if hashlib.sha256(file.read_bytes()).hexdigest()!=expected:return False
        except (OSError,ValueError):return False
    return True


def execute(id,version,token,target=engine,*,fixture_url=None,fixture_mode="native",live_authorization=None,standing_auto_apply=False):
    # Fixture mode is restricted to isolated databases and loopback by browser executor.
    if fixture_mode not in ('native','javascript','react_mock','greenhouse_js_live'):
        raise ValueError('Unsupported pilot execution mode')
    if not fixture_url and live_authorization is None and LIVE_RELEASE_AUTHORIZATION is None:
        raise ValueError('Live pilot is locked pending explicit authorization of a specific posting and reviewed package')
    if fixture_url and live_authorization is not None:
        raise ValueError('Fixture execution cannot carry live release authorization')
    if fixture_url and fixture_mode=='greenhouse_js_live':
        raise ValueError('Production Greenhouse JS execution is not a fixture mode')
    if fixture_mode in ('javascript','react_mock') and not fixture_url:
        raise ValueError('JavaScript pilot requires an explicit localhost fixture')
    if fixture_url and (target is engine or str(target.url)==str(engine.url)):raise ValueError('Fixtures require an isolated database')
    # Serialize standing authorizations with explicit policy changes; release
    # before any browser transport so a network stall cannot hold the policy lock.
    from app.workload_lock import exclusive_lock
    guard = exclusive_lock('verified_auto_apply_policy.lock') if standing_auto_apply else nullcontext(True)
    with guard as acquired:
        if not acquired:raise ValueError('Standing authorization policy is being updated')
        with target.begin() as db:
            db.exec_driver_sql('BEGIN IMMEDIATE')
            row=db.execute(text('SELECT * FROM pilot_packages WHERE id=:id'),{'id':id}).mappings().one()
            state=db.execute(text('SELECT state FROM pilot_events WHERE package_id=:id ORDER BY id DESC LIMIT 1'),{'id':id}).scalar()
            if state!='READY_FOR_REVIEW':raise ValueError('This package cannot be submitted or retried')
            p=package(db,row['job_id'])
            if not fixture_url:
                expected_release={'posting_key':row['posting_key'],'version':row['version']}
                if (live_authorization if live_authorization is not None else LIVE_RELEASE_AUTHORIZATION)!=expected_release:
                    raise ValueError('Release authorization must name this exact posting and reviewed version')
                if fixture_mode=='greenhouse_js_live':
                    from urllib.parse import urlsplit
                    if p.get('platform')!='Greenhouse' or urlsplit(p['url']).hostname not in ('job-boards.greenhouse.io','boards.greenhouse.io'):
                        raise ValueError('Greenhouse JS live submission requires a supported official posting')
                elif fixture_mode!='native':
                    raise ValueError('Unsupported live application execution mode')
            if version!=row['version'] or not secrets.compare_digest(token,row['review_token']):raise ValueError('Review version/token mismatch')
            if fixture_mode in ('javascript','react_mock'):
                # A deliberately synthetic, isolated test envelope only. Never
                # load real candidate data into the JavaScript fixture executor.
                from urllib.parse import urlsplit
                target_url=urlsplit(fixture_url)
                if target_url.scheme!='http' or target_url.hostname!='127.0.0.1' or not target_url.port:
                    raise ValueError('JavaScript fixture requires a loopback URL')
                docs=p.get('documents') or {}
                if p.get('platform')!='Greenhouse' or p.get('job_id')!=999 or set(docs)-{'resume'}:
                    raise ValueError('JavaScript fixture requires a synthetic Greenhouse package')
                if docs:
                    doc=docs['resume']
                    if Path(doc.get('path','')).name!='synthetic-resume.pdf':
                        raise ValueError('JavaScript fixture accepts synthetic resume files only')
                values=p.get('values') or {}
                if fixture_mode=='javascript' and (set(values)!={'full_name','email'} or not str(values['full_name']).startswith('Local Test') or not str(values['email']).endswith('@example.invalid')):
                    raise ValueError('JavaScript fixture requires synthetic candidate values')
                expected=({'first_name','last_name','email','resume'} if fixture_mode=='react_mock'
                          else ({'full_name','email','resume'} if docs else {'full_name','email'}))
                if fixture_mode=='react_mock':
                    if (set(values)!={'first_name','last_name','email'} or
                        values!={'first_name':'Test','last_name':'Candidate','email':'test@example.invalid'} or
                        set(docs)!={'resume'}):
                        raise ValueError('React mock requires exact synthetic contact values and PDF')
                if {f.get('semantic') for f in p.get('fields',[]) if f.get('required')}!=expected:
                    raise ValueError('JavaScript fixture fields changed; manual review required')
            if sha(p)!=version or p['blockers'] or not documents_intact(p):
                event(db,id,'MANUAL_REVIEW_REQUIRED',{'code':'PACKAGE_CHANGED_OR_DOCUMENT_INVALID'});changed=True
            else:
                changed=False
                duplicate=db.execute(text("SELECT e.id FROM pilot_events e JOIN pilot_packages p ON p.id=e.package_id WHERE p.posting_key=:key AND e.state IN ('AUTHORIZED','SUBMITTING','SUBMITTED_VERIFIED','UNKNOWN_OUTCOME') LIMIT 1"),{'key':row['posting_key']}).first()
                if duplicate:raise ValueError('Prior authorization/submission requires manual reconciliation')
                if standing_auto_apply:
                    if fixture_url:
                        raise ValueError('Standing authorization cannot use a fixture')
                    from app.application_eligibility import load_rules
                    from app.verified_auto_apply import attempted_today, MAX_HARD_CAP
                    rules=load_rules()
                    if not rules.get('automatic_submission_enabled',False):
                        raise ValueError('Standing authorization was revoked')
                    cap=min(MAX_HARD_CAP,max(0,int(rules.get('maximum_daily_applications',0))))
                    if cap==0 or attempted_today(db)>=cap:
                        raise ValueError('Standing daily authorization limit reached')
                event(db,id,'AUTHORIZED',{'version':version});event(db,id,'SUBMITTING',{'version':version})
    if changed:raise ValueError('Application changed; prepare a new review')
    from app.application_browser.submission import submit
    try:
        if fixture_mode=='greenhouse_js_live':
            from app.application_browser.greenhouse_js_submission import execute as javascript_submit
            result=javascript_submit(p,live_release=True)
        elif fixture_mode=='react_mock':
            from app.application_browser.react_local_executor import simulate as react_simulate
            result=react_simulate(fixture_url,p['documents']['resume']['path'])
        elif fixture_mode=='javascript':
            from app.application_browser.js_fixture_pilot import simulate
            result=simulate(fixture_url,{'name':p['values']['full_name'],'email':p['values']['email']},resume=p['documents'].get('resume'))
        else:
            result=submit(p,fixture_url=fixture_url)
    except Exception:result={'state':'UNKNOWN_OUTCOME','code':'EXECUTOR_INTERRUPTED'}
    with target.begin() as db:event(db,id,result['state'],dict(result,version=version))
    return result
