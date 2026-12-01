"""Append-only source evidence ledger and cumulative attorney workbook."""
from collections import defaultdict
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
from xml.etree.ElementTree import Element,SubElement,tostring
import hashlib,json,math,os,re,shutil,uuid,zipfile

from sqlalchemy import inspect,text

ROOT=Path(__file__).resolve().parents[1]
MASTER_DIR=ROOT/'reports'/'attorney'
REPORT_SNAPSHOT_ROOT=ROOT/'reports'/'weekly'
MASTER_NAME='MUSC_Job_Search_Master.xlsx'
LEDGER='attorney_report_evidence_ledger'
RUNS='attorney_report_master_runs'
TZ_NAME='America/New_York'
SUBMISSION_TYPES={'application_submitted','manual_application_submitted'}
PREPARED_STATES={'Form Completed','Awaiting Final Approval','ready_for_review','approved','externally_submitted'}

def _json(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),default=str)
def _sha(value):return hashlib.sha256(value.encode('utf-8')).hexdigest()
def _table(db,name):return inspect(db).has_table(name)
def _rows(db,name,columns='*'):
    if not _table(db,name):return []
    return [dict(r) for r in db.execute(text(f'SELECT {columns} FROM "{name}" ORDER BY id')).mappings()]

def migrate_v2(db_engine,backup_database):
    """Add immutable evidence/run ledgers without altering existing records."""
    names=inspect(db_engine).get_table_names()
    if LEDGER in names and RUNS in names and _table(db_engine,'job_search_report_migrations'):
        with db_engine.connect() as check:
            if check.execute(text('SELECT version FROM job_search_report_migrations WHERE version=2')).scalar()==2:return False
    if db_engine is not None:backup_database()
    with db_engine.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        db.exec_driver_sql(f'''CREATE TABLE IF NOT EXISTS {LEDGER}(
          id INTEGER PRIMARY KEY AUTOINCREMENT,event_id TEXT NOT NULL UNIQUE,event_type TEXT NOT NULL,
          source_table TEXT NOT NULL,source_record_id TEXT NOT NULL,source_event_id TEXT NOT NULL,
          evidence_key TEXT NOT NULL,job_id INTEGER,occurred_at TEXT,recorded_at TEXT NOT NULL,
          payload_json TEXT NOT NULL,payload_sha256 TEXT NOT NULL)''')
        db.exec_driver_sql(f'CREATE INDEX IF NOT EXISTS ix_{LEDGER}_occurred ON {LEDGER}(occurred_at,event_type)')
        db.exec_driver_sql(f'''CREATE TABLE IF NOT EXISTS {RUNS}(
          id INTEGER PRIMARY KEY AUTOINCREMENT,generated_at TEXT NOT NULL,ledger_max_id INTEGER NOT NULL,
          ledger_row_count INTEGER NOT NULL,workbook_path TEXT NOT NULL,workbook_sha256 TEXT NOT NULL,
          weekly_report_id INTEGER,action TEXT NOT NULL)''')
        for table in (LEDGER,RUNS):
            for action in ('UPDATE','DELETE'):
                db.exec_driver_sql(f"CREATE TRIGGER IF NOT EXISTS immutable_{table}_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Append-only attorney report evidence'); END")
        if _table(db,'job_search_report_migrations') and not db.execute(text('SELECT version FROM job_search_report_migrations WHERE version=2')).first():
            db.execute(text('INSERT INTO job_search_report_migrations(version,applied_at) VALUES(2,:stamp)'),{'stamp':datetime.now(timezone.utc).isoformat()})
    columns={table:{c['name'] for c in inspect(db_engine).get_columns(table)} for table in (LEDGER,RUNS)}
    if not {'event_id','payload_sha256','recorded_at','occurred_at'}<=columns[LEDGER] or not {'workbook_path','workbook_sha256','ledger_max_id'}<=columns[RUNS]:
        raise ValueError('Cumulative attorney report schema is incomplete; review migration backup before continuing')
    return True

def _record(event_type,table,row_id,source_event_id,occurred_at,payload,job_id=None,evidence_key=None,observation=False):
    encoded=_json(payload);fingerprint=_sha(encoded)
    event_id=f'{table}:{row_id}:{source_event_id}'
    if observation:event_id+=f':{fingerprint[:24]}'
    return dict(event_id=event_id,event_type=event_type,source_table=table,source_record_id=str(row_id),
      source_event_id=str(source_event_id),evidence_key=evidence_key or event_id,job_id=job_id,
      occurred_at=str(occurred_at) if occurred_at else None,payload_json=encoded,payload_sha256=fingerprint)

def _job_key(job_id,url='',company='',position='',location=''):
    if job_id:return 'job:'+str(job_id)
    from app.application_duplicates import normalize_url,normalize_text
    canonical=normalize_url(url or '')
    if canonical:return 'url:'+canonical
    return 'role:'+_sha('|'.join(normalize_text(x) for x in (company,position,location)))[:24]

def collect_source_evidence(db,observed_at=None):
    """Create deterministic source events; snapshot events hash only observed source fields."""
    observed_at=observed_at or datetime.now(timezone.utc).isoformat();events=[]
    jobs={r['id']:r for r in _rows(db,'jobs')}
    history=_rows(db,'application_history');history_by_job=defaultdict(list)
    for hrow in history:history_by_job[hrow.get('job_id')].append(hrow)
    def add(*args,**kwargs):events.append(_record(*args,**kwargs))

    for jid,row in jobs.items():
        key=_job_key(jid,row.get('url'))
        discovered={k:row.get(k) for k in ('id','company','title','location','url','source','created_at')}
        add('job_discovered','jobs',jid,'discovered',row.get('created_at'),discovered,jid,key)
        observed={k:row.get(k) for k in ('status','match_score','category','dismissed_at','applied_date','follow_up_date')}
        add('job_status_observed','jobs',jid,'status_observation',observed_at,dict(observation=observed,original_created_at=row.get('created_at'),company=row.get('company'),title=row.get('title'),location=row.get('location'),url=row.get('url'),source=row.get('source')),jid,key,True)
        status=(row.get('status') or '').strip().lower()
        if row.get('applied_date') and status in ('applied','interviewing','offer','offer received'):
            payload=dict(company=row.get('company'),position=row.get('title'),location=row.get('location'),url=row.get('url'),status=row.get('status'),applied_date=row.get('applied_date'),evidence='Explicit applied status and recorded Date Applied field')
            linked=history_by_job.get(jid,[]);same_date=[h for h in linked if _date(h.get('submitted_at'))==_date(row.get('applied_date'))] if len(linked)>1 else []
            if len(same_date)>1:
                payload['candidate_application_history_ids']=[h['id'] for h in same_date]
                add('application_submission_ambiguous','jobs',jid,'multiple_submission_records_same_date',row.get('applied_date'),payload,jid,'job:'+str(jid),True)
            else:
                key=f'history:{same_date[0]["id"]}' if same_date else (f'job:{jid}' if len(linked)<=1 else f'job:{jid}:submitted:{_date(row.get("applied_date")).isoformat()}')
                add('application_submitted','jobs',jid,'explicit_applied_status',row.get('applied_date'),payload,jid,key,True)

    for row in _rows(db,'match_verifications'):
        payload={k:row.get(k) for k in ('job_id','status','attempted_score','review_reason','attempts','last_checked_at','created_at')}
        job=jobs.get(row.get('job_id'),{});payload.update(company=job.get('company'),title=job.get('title'),location=job.get('location'))
        add('job_match_assessed','match_verifications',row['id'],'assessment',row.get('last_checked_at') or row.get('created_at'),payload,row.get('job_id'),_job_key(row.get('job_id')),True)
    for row in _rows(db,'compatibility_inspections'):
        payload={k:row.get(k) for k in ('job_id','company','title','posting_url','status','created_at','started_at','finished_at','compatibility_score','category','platform','confidence','error_code','policy_version')}
        add('compatibility_checked','compatibility_inspections',row['id'],'inspection',row.get('finished_at') or row.get('started_at') or row.get('created_at'),payload,row.get('job_id'),_job_key(row.get('job_id'),row.get('posting_url')),True)

    for row in _rows(db,'application_exception_audit'):
        payload={k:row.get(k) for k in ('job_id','exception_type','old_decision','old_reason','old_decided_at','old_decided_by','new_decision','new_reason','new_decided_at','new_decided_by','recorded_at','event_type','request_id')}
        job=jobs.get(row.get('job_id'),{});payload.update(company=job.get('company'),title=job.get('title'),location=job.get('location'))
        add('job_reviewed','application_exception_audit',row['id'],'decision_audit',row.get('recorded_at'),payload,row.get('job_id'),_job_key(row.get('job_id')))
    for row in _rows(db,'application_approvals'):
        payload={k:row.get(k) for k in ('job_id','decision','reason','decided_at','created_at')}
        job=jobs.get(row.get('job_id'),{});payload.update(company=job.get('company'),title=job.get('title'),location=job.get('location'))
        add('job_reviewed','application_approvals',row['id'],'decision',row.get('decided_at') or row.get('created_at'),payload,row.get('job_id'),_job_key(row.get('job_id')))

    for row in _rows(db,'resume_history'):
        job=jobs.get(row.get('job_id'),{})
        payload={k:row.get(k) for k in ('job_id','status','created_at','completed_at')};payload.update(company=job.get('company'),position=job.get('title'))
        et='resume_prepared' if row.get('status')=='completed' else 'resume_generation_status'
        add(et,'resume_history',row['id'],'resume_record',row.get('completed_at') if row.get('status')=='completed' else row.get('created_at'),payload,row.get('job_id'),f'resume:{row["id"]}',True)
    for row in _rows(db,'cover_letter_records'):
        job=jobs.get(row.get('job_id'),{})
        payload={k:row.get(k) for k in ('job_id','resume_record_id','status','created_at','parent_id','version_token','source_hash','profile_sha256','job_sha256','resume_sha256','pdf_sha256','docx_sha256')};payload.update(company=job.get('company'),position=job.get('title'))
        et='cover_letter_generated' if row.get('status')=='ready' else 'cover_letter_requires_correction'
        add(et,'cover_letter_records',row['id'],'cover_letter_record',row.get('created_at'),payload,row.get('job_id'),f'cover_letter:{row["id"]}')
    for row in _rows(db,'cover_letter_events'):
        payload={k:row.get(k) for k in ('record_id','occurred_at','code')}
        add('cover_letter_status_event','cover_letter_events',row['id'],'event',row.get('occurred_at'),payload)

    if _table(db,'application_readiness_assessments'):
        voided={int(row['assessment_id']) for row in _rows(db,'application_readiness_assessment_voids')} if _table(db,'application_readiness_assessment_voids') else set()
        for row in _rows(db,'application_readiness_assessments'):
            if int(row.get('id') or 0) in voided:continue
            try:assessment=json.loads(row.get('result_json') or '{}')
            except (TypeError,ValueError):assessment={}
            payload={'job_id':row.get('job_id'),'assessment_id':row.get('id'),'status':row.get('status'),
                     'assessed_at':row.get('assessed_at'),'assessment_day':row.get('assessment_day'),
                     'source_sha256':row.get('source_sha256'),'compatibility_score':row.get('compatibility_score'),
                     'compatibility_status':row.get('compatibility_status'),
                     'missing_information':assessment.get('missing_information',[]),
                     'missing_documents':assessment.get('missing_documents',[]),
                     'duplicate_warnings':assessment.get('duplicate_warnings',{}),
                     'blockers':assessment.get('blockers',[]),'submission_status':'Readiness assessment only; not submitted'}
            job=jobs.get(row.get('job_id'),{})
            payload.update(company=job.get('company'),title=job.get('title'),location=job.get('location'),url=job.get('url'))
            add('application_readiness_assessed','application_readiness_assessments',row['id'],'readiness_assessment',
                row.get('assessed_at'),payload,row.get('job_id'),f'readiness:{row["id"]}')
    if _table(db,'application_readiness_assessment_voids'):
        for row in _rows(db,'application_readiness_assessment_voids'):
            assessment=db.execute(text('SELECT job_id,assessed_at FROM application_readiness_assessments WHERE id=:id'),{'id':row['assessment_id']}).mappings().first()
            job=jobs.get(assessment['job_id'],{}) if assessment else {}
            payload={'assessment_id':row['assessment_id'],'voided_at':row['voided_at'],'reason':row['reason'],'actor':row['actor'],
                     'correction':'Readiness record excluded from current assessment views; original row retained'}
            payload.update(company=job.get('company'),title=job.get('title'))
            add('application_readiness_assessment_voided','application_readiness_assessment_voids',row['id'],'readiness_correction',row['voided_at'],payload,assessment['job_id'] if assessment else None,f'readiness_void:{row["assessment_id"]}')
    if _table(db,'application_readiness_manual_reviews'):
        for row in _rows(db,'application_readiness_manual_reviews'):
            job=jobs.get(row.get('job_id'),{})
            payload={'job_id':row.get('job_id'),'decision':row.get('decision'),'reviewed_at':row.get('reviewed_at'),
                     'reviewed_by':row.get('reviewed_by'),'source':row.get('source'),
                     'posting_sha256':row.get('posting_sha256'),
                     'submission_status':'Manual history confirmation only; actual submission date/evidence not established'}
            payload.update(company=job.get('company'),title=job.get('title'),location=job.get('location'),url=job.get('url'))
            add('application_readiness_manual_review','application_readiness_manual_reviews',row['id'],'external_history_review',
                row.get('reviewed_at'),payload,row.get('job_id'),f'readiness_external_review:{row["id"]}')

    prepared_browsers=set()
    for row in _rows(db,'browser_application_events'):
        app=db.execute(text('SELECT id,job_id,company,title,posting_url,state,created_at,completed_at,resume_record_id FROM browser_applications WHERE id=:id'),{'id':row.get('application_id')}).mappings().first() if _table(db,'browser_applications') else None
        payload={k:row.get(k) for k in ('application_id','occurred_at','state','code','attempt_id')}
        if app:payload.update({k:app.get(k) for k in ('job_id','company','title','posting_url')})
        key='local_application:job:'+str((app or {}).get('job_id')) if (app or {}).get('job_id') else 'browser_application:'+str(row.get('application_id'))
        add('local_application_state','browser_application_events',row['id'],'state_event',row.get('occurred_at'),payload,(app or {}).get('job_id'),key)
        if row.get('state') in PREPARED_STATES:
            add('application_locally_prepared','browser_application_events',row['id'],'local_preparation',row.get('occurred_at'),payload,(app or {}).get('job_id'),key)
            prepared_browsers.add(row.get('application_id'))
    for row in _rows(db,'browser_applications'):
        payload={k:row.get(k) for k in ('job_id','company','title','posting_url','state','created_at','started_at','completed_at','resume_record_id','error_code')}
        local_key=f'local_application:job:{row.get("job_id")}' if row.get('job_id') else f'browser_application:{row["id"]}'
        add('application_observed','browser_applications',row['id'],'snapshot',row.get('updated_at') or row.get('created_at'),dict(observation=payload),row.get('job_id'),local_key,True)
        if row.get('state') in PREPARED_STATES and row['id'] not in prepared_browsers:
            add('application_locally_prepared','browser_applications',row['id'],'local_preparation_observed',row.get('completed_at'),payload,row.get('job_id'),local_key,True)

    queue={r['id']:r for r in _rows(db,'application_queue')}
    for row in _rows(db,'application_queue_events'):
        entry=queue.get(row.get('queue_id'),{});job_id=entry.get('job_id')
        payload={k:row.get(k) for k in ('queue_id','from_state','to_state','action','occurred_at')};payload.update({k:entry.get(k) for k in ('job_id','application_key','role_key')})
        key='queue:'+str(row.get('queue_id'))
        local_key=f'local_application:job:{job_id}' if job_id else key
        add('application_queue_state','application_queue_events',row['id'],'state_event',row.get('occurred_at'),payload,job_id,key)
        if row.get('to_state') in PREPARED_STATES:
            add('application_locally_prepared','application_queue_events',row['id'],'local_preparation',row.get('occurred_at'),payload,job_id,local_key)
        if row.get('to_state')=='externally_submitted':
            linked=entry.get('application_history_id');matches=history_by_job.get(job_id,[]) if job_id else []
            submit_key=(f'job:{job_id}' if len(matches)==1 else f'history:{linked}') if linked else (f'job:{job_id}' if job_id in jobs and jobs[job_id].get('applied_date') else key)
            add('application_submitted','application_queue_events',row['id'],'external_submission_confirmation',row.get('occurred_at'),dict(payload,evidence='Queue explicitly marked externally_submitted after user confirmation'),job_id,submit_key)
    for row in queue.values():
        payload={k:row.get(k) for k in ('job_id','application_key','role_key','state','created_at','updated_at','submitted_at','resume_record_id','application_history_id')}
        local_key=f'local_application:job:{row.get("job_id")}' if row.get('job_id') else f'queue:{row["id"]}'
        add('application_queue_observed','application_queue',row['id'],'snapshot',row.get('updated_at') or row.get('created_at'),dict(observation=payload),row.get('job_id'),local_key,True)
        if row.get('state') in PREPARED_STATES and not any(e['source_table']=='application_queue_events' and e['source_record_id'] for e in events if e['event_type']=='application_locally_prepared' and e['evidence_key']==f'queue:{row["id"]}'):
            add('application_locally_prepared','application_queue',row['id'],'local_preparation_observed',row.get('updated_at'),payload,row.get('job_id'),local_key,True)
        has_submit_event=any(e['source_table']=='application_queue_events' and e['event_type']=='application_submitted' and json.loads(e['payload_json']).get('queue_id')==row['id'] for e in events)
        if row.get('state')=='externally_submitted' and not has_submit_event:
            linked=row.get('application_history_id');matches=history_by_job.get(row.get('job_id'),[])
            key=(f'job:{row.get("job_id")}' if len(matches)==1 else f'history:{linked}') if linked else (f'job:{row.get("job_id")}' if jobs.get(row.get('job_id'),{}).get('applied_date') else f'queue:{row["id"]}')
            add('application_submitted','application_queue',row['id'],'external_submission_observed',row.get('submitted_at'),dict(payload,evidence='Explicit external submission state observed; timestamp missing if not recorded'),row.get('job_id'),key,True)

    from app.application_duplicates import normalize_url
    def app_key(jid,when=None,url=''):
        matches=history_by_job.get(jid,[]) if jid else []
        if when and len(matches)>1:
            d=_date(when);same=[h for h in matches if _date(h.get('submitted_at'))==d]
            if len(same)==1:return 'history:'+str(same[0]['id'])
        if len(matches)==1:return 'job:'+str(jid)
        if len(matches)>1:return 'job:'+str(jid)+':submitted:'+(_date(when).isoformat() if _date(when) else 'undated')
        canonical=normalize_url(url or '')
        return ('url:'+canonical) if canonical else ('job:'+str(jid) if jid else None)
    for row in history:
        payload={k:row.get(k) for k in ('job_id','company','application_url','status','created_at','submitted_at')}
        job=jobs.get(row.get('job_id'),{});payload.update(position=job.get('title'),location=job.get('location'),job_url=job.get('url'))
        add('application_history_observed','application_history',row['id'],'snapshot',row.get('submitted_at') or row.get('created_at'),dict(observation=payload),row.get('job_id'),f'history:{row["id"]}',True)
        if (row.get('status') or '').lower()=='submitted':
            appkey=(f'job:{row["job_id"]}' if row.get('job_id') and len(history_by_job.get(row.get('job_id'),[]))==1 else f'history:{row["id"]}') if row.get('job_id') else (app_key(None,row.get('submitted_at'),row.get('application_url')) or f'history:{row["id"]}')
            add('application_submitted','application_history',row['id'],'explicit_submitted_status',row.get('submitted_at'),dict(payload,evidence='application_history status explicitly recorded as submitted',company=row.get('company') or job.get('company'),position=job.get('title'),location=job.get('location'),job_url=job.get('url')),(row.get('job_id')),appkey,True)
    # Explicit manual application activity is preserved and grouped with linked database evidence when available.
    revisions=_rows(db,'job_search_activity_revisions')
    for row in revisions:
        payload={k:row.get(k) for k in ('activity_id','revision','activity_type','event_date','entered_at','job_id','company','position','location','posting_url','method','source','detail','notes','application_reference','is_planned','voided','correction_reason')}
        add('manual_activity_revision','job_search_activity_revisions',row['id'],f'revision:{row["activity_id"]}:{row["revision"]}',row.get('event_date'),payload,row.get('job_id'),f'manual_activity:{row["activity_id"]}:revision:{row["revision"]}')

    latest={}
    for row in revisions:
        aid=row['activity_id']
        if aid not in latest or row['revision']>latest[aid]['revision']:latest[aid]=row
    for row in latest.values():
        if row.get('voided') or row.get('is_planned') or row.get('activity_type')!='application':continue
        ref=row.get('application_reference') or ''
        appkey=None
        if ref.startswith('history:'):
            hid=int(ref.split(':')[1]);linked=next((h for h in history if h['id']==hid),None)
            appkey=(f'job:{linked["job_id"]}' if linked and len(history_by_job.get(linked.get('job_id'),[]))==1 else ref)
        elif ref.startswith('queue:'):
            q=queue.get(int(ref.split(':')[1]),{});linked=q.get('application_history_id')
            if linked:appkey=(f'job:{q.get("job_id")}' if len(history_by_job.get(q.get('job_id'),[]))==1 else f'history:{linked}')
            else:appkey=app_key(q.get('job_id'),q.get('submitted_at')) or ref
        elif ref.startswith('job:'):
            jid=int(ref.split(':')[1]);appkey=app_key(jid,row.get('event_date')) or f'job:{jid}:submitted:{row.get("event_date") or "undated"}'
        elif row.get('job_id'):
            jid=row['job_id'];appkey=app_key(jid,row.get('event_date')) or f'job:{jid}:submitted:{row.get("event_date") or "undated"}'
        else:appkey=_job_key(None,row.get('posting_url'),row.get('company'),row.get('position'),row.get('location'))+':submitted:'+(row.get('event_date') or str(row['activity_id']))
        payload={k:row.get(k) for k in ('activity_id','revision','event_date','entered_at','job_id','company','position','location','posting_url','method','source','notes','correction_reason')}
        payload['evidence']='Explicit user-entered application activity; locally recorded, not independently verified'
        add('manual_application_submitted','job_search_activity_revisions',row['id'],f'current_application_revision:{row["activity_id"]}:{row["revision"]}',row.get('event_date'),payload,row.get('job_id'),appkey)

    # Only explicit manual interview/response/follow-up entries constitute those dated events.
    for row in latest.values():
        if row.get('voided') or row.get('is_planned') or row.get('activity_type') not in ('interview','employer_response','follow_up'):continue
        payload={k:row.get(k) for k in ('activity_id','revision','activity_type','event_date','entered_at','job_id','company','position','location','posting_url','method','source','detail','notes','correction_reason')}
        add('employer_activity','job_search_activity_revisions',row['id'],f'current_event_revision:{row["activity_id"]}:{row["revision"]}',row.get('event_date'),payload,row.get('job_id'),f'manual_activity:{row["activity_id"]}')

    # Historical report exports are evidence, not workbook inputs.
    migration_at=db.execute(text('SELECT applied_at FROM job_search_report_migrations WHERE version=2')).scalar() if _table(db,'job_search_report_migrations') else None
    for row in _rows(db,'weekly_report_exports'):
        payload={k:row.get(k) for k in ('start_date','end_date','generated_at','xlsx_sha256','pdf_sha256','snapshot_sha256','summary_json')}
        add('weekly_report_issued','weekly_report_exports',row['id'],'export',row.get('generated_at'),payload)
        snapshot_ref={k:row.get(k) for k in ('start_date','end_date','generated_at','snapshot_path','snapshot_sha256')}
        add('weekly_report_snapshot_archived','weekly_report_exports',row['id'],'snapshot_reference',row.get('generated_at'),snapshot_ref)
        if migration_at and row.get('generated_at') and str(row['generated_at'])>=str(migration_at):continue
        path=Path(row.get('snapshot_path') or '').resolve()
        allowed=Path(REPORT_SNAPSHOT_ROOT).resolve()
        if not path.is_relative_to(allowed) or not path.is_file():raise ValueError('A historical weekly report snapshot is missing or outside its reports directory')
        raw=path.read_bytes()
        if _sha(raw.decode('utf-8'))!=row.get('snapshot_sha256') and hashlib.sha256(raw).hexdigest()!=row.get('snapshot_sha256'):
            raise ValueError('A historical weekly report snapshot failed its stored checksum')
        snapshot=json.loads(raw)
        for saved in (snapshot.get('sources') or {}).get('jobs',[]):
            jid=saved.get('id')
            if jid is None:continue
            fields=('id','company','title','location','url','source','created_at','status','match_score','category','applied_date','follow_up_date','dismissed_at')
            state={key:saved.get(key) for key in fields}
            add('job_status_observed','weekly_report_snapshot_jobs',jid,'historic_snapshot_state',row.get('generated_at'),state,jid,_job_key(jid,saved.get('url')),True)
    for row in _rows(db,'pilot_events'):
        packages={p['id']:p for p in _rows(db,'pilot_packages')}
        parent=packages.get(row['package_id'],{})
        package=json.loads(parent.get('package_json') or '{}')
        payload=dict(company=package.get('company'),position=package.get('title'),url=package.get('url'),state=row['state'],version=parent.get('version'),evidence=json.loads(row['evidence_json']))
        kind='application_submitted' if row['state']=='SUBMITTED_VERIFIED' else 'controlled_application_'+row['state'].lower()
        add(kind,'pilot_events',row['id'],'submission_state',row['occurred_at'],payload,parent.get('job_id'),'pilot:'+str(row['package_id']))
    manual_attempts={row['id']:row for row in _rows(db,'manual_application_attempts')}
    for row in _rows(db,'manual_application_events'):
        evidence=json.loads(row.get('evidence_json') or '{}')
        package=evidence.get('package') or json.loads(manual_attempts.get(row.get('attempt_id'),{}).get('package_json') or '{}')
        payload=dict(company=package.get('company'),position=package.get('title'),url=package.get('url'),
                     submitted_on=row.get('submitted_on'),confirmed_at=row.get('recorded_at'),
                     verification='manually_confirmed_not_employer_verified' if row.get('event_type')=='MANUALLY_CONFIRMED_SUBMITTED' else 'started_not_submitted',evidence=evidence)
        if row.get('event_type')=='MANUALLY_CONFIRMED_SUBMITTED':
            key=next((e['evidence_key'] for e in events if e['event_type']=='application_submitted' and e['source_table']=='jobs' and e['job_id']==row.get('job_id')),None) or app_key(row.get('job_id'),row.get('submitted_on')) or 'job:'+str(row.get('job_id'))
            add('application_submitted','manual_application_events',row['id'],'user_completion_confirmation',row.get('submitted_on'),payload,row.get('job_id'),key)
        else:
            add('application_started','manual_application_events',row['id'],'user_started_navigation',row.get('recorded_at'),payload,row.get('job_id'),'local_application:job:'+str(row.get('job_id')))
    return events

def sync_ledger(db_engine,observed_at=None):
    observed_at=observed_at or datetime.now(timezone.utc).isoformat()
    with db_engine.connect() as db:
        db.exec_driver_sql('BEGIN')
        events=collect_source_evidence(db,observed_at)
        db.rollback()
    if not events:return 0
    with db_engine.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        inserted=0
        for event in events:
            event['recorded_at']=observed_at
            old=db.execute(text(f'SELECT payload_sha256 FROM {LEDGER} WHERE event_id=:id'),{'id':event['event_id']}).scalar()
            if old:
                if old!=event['payload_sha256']:raise ValueError('A stable evidence event changed after ledger insertion; preserve and review source correction')
                continue
            db.execute(text(f'''INSERT INTO {LEDGER}(event_id,event_type,source_table,source_record_id,source_event_id,evidence_key,job_id,occurred_at,recorded_at,payload_json,payload_sha256)
              VALUES(:event_id,:event_type,:source_table,:source_record_id,:source_event_id,:evidence_key,:job_id,:occurred_at,:recorded_at,:payload_json,:payload_sha256)'''),event)
            inserted+=1
    return inserted

def ledger_rows(db_engine):
    with db_engine.connect() as db:return [dict(r) for r in db.execute(text(f'SELECT * FROM {LEDGER} ORDER BY id')).mappings()]

def _payload(row):return json.loads(row['payload_json'])
def _date(value):
    if not value:return None
    raw=str(value)
    try:
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}',raw):return date.fromisoformat(raw)
        stamp=datetime.fromisoformat(raw.replace('Z','+00:00'))
        if stamp.tzinfo:
            from zoneinfo import ZoneInfo
            return stamp.astimezone(ZoneInfo(TZ_NAME)).date()
        return stamp.date()
    except (ValueError,TypeError):return None
def _week(value):
    day=_date(value)
    return (day-timedelta(days=day.weekday())) if day else None
def _s(value):return '' if value is None else str(value)

def workbook_sheets(rows,as_of=None):
    as_of=as_of or datetime.now(timezone.utc).astimezone(__import__('zoneinfo').ZoneInfo(TZ_NAME)).date()
    types=defaultdict(list)
    for row in rows:types[row['event_type']].append(row)
    latest_activity={}
    for row in rows:
        if row['event_type']!='manual_activity_revision':continue
        payload=_payload(row);aid=payload.get('activity_id')
        if aid is not None and (aid not in latest_activity or int(payload.get('revision') or 0)>int(latest_activity[aid][1].get('revision') or 0)):
            latest_activity[aid]=(row,payload)
    jobs=[]
    for row in rows:
        if row['event_type'] not in ('job_discovered','job_status_observed','job_match_assessed','compatibility_checked','job_reviewed','application_readiness_assessed','application_readiness_assessment_voided','application_readiness_manual_review'):continue
        p=_payload(row);obs=p.get('observation',p);job=p.get('job_id',row.get('job_id'))
        jobs.append([row.get('occurred_at') or 'Not recorded',row['event_type'].replace('_',' ').title(),p.get('company') or obs.get('company') or '',p.get('title') or p.get('position') or obs.get('title') or '',p.get('location') or obs.get('location') or '',obs.get('attempted_score',obs.get('match_score','')),obs.get('category',''),obs.get('status',obs.get('new_decision',obs.get('decision',''))),row['source_table']+':'+row['source_record_id'],row['event_id']])
    jobs_grid=[['Event date/time','Recorded activity','Employer','Position','Location','Match score','Category','Recorded status / decision','Source reference','Event ID'],*jobs]

    submitted=[]
    for row in rows:
        if row['event_type'] not in SUBMISSION_TYPES:continue
        p=_payload(row)
        if row['event_type']=='manual_application_submitted':
            latest=latest_activity.get(p.get('activity_id'))
            if not latest or latest[1].get('voided') or latest[1].get('is_planned') or latest[1].get('activity_type')!='application' or int(latest[1].get('revision') or 0)!=int(p.get('revision') or 0):continue
        key=row['evidence_key'];submitted.append((key,row,p))
    grouped=defaultdict(list)
    for key,row,p in submitted:grouped[key].append((row,p))
    apps=[]
    for key,items in grouped.items():
        dated=[(r,p,_date(r.get('occurred_at'))) for r,p in items if _date(r.get('occurred_at'))]
        chosen=dated[0] if dated else (items[0][0],items[0][1],None)
        r,p,day=chosen
        evidence=[]
        for row,payload in items:evidence.append(str(payload.get('evidence') or row['event_type'].replace('_',' ')))
        company=p.get('company') or p.get('employer') or '';position=p.get('position') or p.get('title') or ''
        apps.append([key,day.isoformat() if day else 'Date not recorded',company,position,p.get('location') or '',p.get('url') or p.get('job_url') or p.get('application_url') or '', ' | '.join(dict.fromkeys(evidence)), ' | '.join(x[0]['source_table']+':'+x[0]['source_record_id'] for x in items), ' | '.join(x[0]['event_id'] for x in items)])
    apps.sort(key=lambda r:(r[1]=='Date not recorded',r[1],r[2],r[3]))
    apps_grid=[['Application key','Recorded submission date','Employer','Position','Location','Posting URL','Submission evidence (local record; not independently verified)','Source record IDs','Event IDs'],*apps]

    docs=[]
    for row in rows:
        if row['event_type'] not in ('resume_prepared','resume_generation_status','cover_letter_generated','cover_letter_requires_correction'):continue
        p=_payload(row)
        kind='Resume' if row['event_type'].startswith('resume_') else 'Cover Letter'
        docs.append([kind,row.get('occurred_at') or 'Date not recorded',p.get('company') or '',p.get('position') or '',p.get('job_id') or row.get('job_id') or '',p.get('status') or row['event_type'],p.get('resume_record_id') or p.get('id') or row['source_record_id'],row['source_table']+':'+row['source_record_id'],row['event_id']])
    docs_grid=[['Document type','Recorded date/time','Employer','Position','Job ID','Generation status','Document record ID','Source reference','Event ID'],*docs]

    responses=[]
    latest_manual={}
    for row in rows:
        if row['event_type']!='manual_activity_revision':continue
        p=_payload(row);aid=p.get('activity_id')
        if aid is None:continue
        if aid not in latest_manual or int(p.get('revision') or 0)>int(latest_manual[aid][1].get('revision') or 0):latest_manual[aid]=(row,p)
    for aid,(row,p) in latest_manual.items():
        if p.get('voided') or p.get('is_planned') or p.get('activity_type') not in ('interview','employer_response','follow_up'):continue
        responses.append([p.get('event_date') or 'Date not recorded',p.get('activity_type'),p.get('company') or '',p.get('position') or '',p.get('detail') or p.get('notes') or '',p.get('source') or '',p.get('entered_at') or '',str(aid),str(p.get('revision') or ''),row['event_id']])
    responses_grid=[['Event date','Activity type','Employer','Position','Documented detail / notes','Source','Entry timestamp','Activity ID','Revision','Event ID'],*responses]

    metric_types={
      'Jobs discovered':('job_discovered','job_id'),
      'Jobs reviewed (recorded human decisions)':('job_reviewed','job_id'),
      'AI match assessments':('job_match_assessed','job_id'),
      'Resumes prepared (completed records)':('resume_prepared','source_record_id'),
      'Cover letters generated (ready records)':('cover_letter_generated','source_record_id'),
      'Applications locally prepared':('application_locally_prepared','evidence_key'),
      'Applications submitted (explicit local evidence)':('application_submitted','evidence_key'),
      'Interviews recorded':('manual_interview','evidence_key'),
      'Employer responses recorded':('manual_employer_response','evidence_key'),
      'Follow-ups recorded':('manual_follow_up','evidence_key'),
    }
    facts=[]
    for label,(event_type,_) in metric_types.items():
        if label in ('Interviews recorded','Employer responses recorded','Follow-ups recorded'):
            kind={'Interviews recorded':'interview','Employer responses recorded':'employer_response','Follow-ups recorded':'follow_up'}[label]
            selected=[(row,p) for row,p in latest_manual.values() if p.get('activity_type')==kind and not p.get('voided') and not p.get('is_planned')]
            facts.append((label,selected))
        elif label=='Applications locally prepared':
            selected=[(r,_payload(r)) for r in rows if r['event_type']==event_type]
            # Count one completed local preparation per stable application record.
            latest_by_key={}
            for r,p in selected:
                if r['evidence_key'] not in latest_by_key or r['id']<latest_by_key[r['evidence_key']][0]['id']:latest_by_key[r['evidence_key']]=(r,p)
            facts.append((label,list(latest_by_key.values())))
        elif label=='Applications submitted (explicit local evidence)':
            chosen=[]
            for items in grouped.values():chosen.append(next(((r,p) for r,p in items if _date(r.get('occurred_at'))),items[0]))
            facts.append((label,chosen))
        else:facts.append((label,[(r,_payload(r)) for r in rows if r['event_type']==event_type]))
    def distinct(items,key):
        out={}
        for row,p in items:
            value=p.get(key) or row.get(key) or row['event_id'];out[str(value)]=row
        return out
    counts={label:distinct(items,metric_types.get(label,('','evidence_key'))[1]) for label,items in facts}
    date_by_event={row['event_id']:_date(row.get('occurred_at')) for row in rows}
    all_dates=[d for d in date_by_event.values() if d]
    all_dates.extend(_date(p.get('event_date')) for _,p in latest_manual.values() if _date(p.get('event_date')))
    first_week=min((_week(d.isoformat()) for d in all_dates),default=as_of-timedelta(days=as_of.weekday()))
    last_week=as_of-timedelta(days=as_of.weekday())
    summary=[['Week (Monday–Sunday)','Jobs discovered','Jobs reviewed (recorded human decisions)','AI match assessments','Resumes prepared','Cover letters generated','Applications locally prepared','Applications submitted (explicit local evidence)','Interviews recorded','Employer responses recorded','Follow-ups recorded']]
    weeks=[];cursor=first_week
    while cursor<=last_week:
        weeks.append(cursor);cursor+=timedelta(days=7)
    for week in weeks:
        values=[]
        for label,_ in facts:
            # All selected rows are deduplicated by stable source/application ID.
            selected=[]
            for row,p in facts[[x[0] for x in facts].index(label)][1]:
                day=_date(p.get('event_date')) or _date(row.get('occurred_at'))
                if day and _week(day.isoformat())==week:selected.append((row,p))
            key=metric_types.get(label,('','evidence_key'))[1]
            values.append(len(distinct(selected,key)))
        summary.append([f'{week.isoformat()} – {(week+timedelta(days=6)).isoformat()}',*values])
    total_values=[len(counts[label]) for label,_ in facts]
    summary.append(['CUMULATIVE TOTALS',*total_values])

    audit=[['Ledger ID','Event ID','Event type','Source table','Source record ID','Source event ID','Evidence key','Job ID','Original event timestamp','Recorded/sync timestamp','Payload SHA-256','Source evidence payload (JSON)']]
    for row in rows:audit.append([row['id'],row['event_id'],row['event_type'],row['source_table'],row['source_record_id'],row['source_event_id'],row['evidence_key'],row.get('job_id'),row.get('occurred_at') or 'Date not recorded',row['recorded_at'],row['payload_sha256'],row['payload_json']])
    return [
      ('Job Search History',jobs_grid),('Applications Submitted',apps_grid),('Resumes and Cover Letters',docs_grid),
      ('Interviews and Responses',responses_grid),('Weekly Summary',summary),('Audit History',audit)]

def _col(n):
    out=''
    while n:n,rem=divmod(n-1,26);out=chr(65+rem)+out
    return out

def write_workbook(sheets,path):
    """Write a safe OOXML workbook; preserve historical sheets and derived-view separation."""
    ns='http://schemas.openxmlformats.org/spreadsheetml/2006/main';rel='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    def tag(name):return '{'+ns+'}'+name
    workbook=Element(tag('workbook'));sheetnodes=SubElement(workbook,tag('sheets'))
    types=Element('Types',xmlns='http://schemas.openxmlformats.org/package/2006/content-types')
    SubElement(types,'Default',Extension='rels',ContentType='application/vnd.openxmlformats-package.relationships+xml');SubElement(types,'Default',Extension='xml',ContentType='application/xml')
    SubElement(types,'Override',PartName='/xl/workbook.xml',ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml');SubElement(types,'Override',PartName='/xl/styles.xml',ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml')
    relationships=Element('Relationships',xmlns='http://schemas.openxmlformats.org/package/2006/relationships')
    styles='''<?xml version="1.0" encoding="UTF-8"?><styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><fonts count="2"><font><sz val="10"/><name val="Calibri"/></font><font><b/><sz val="10"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF17365D"/><bgColor indexed="64"/></patternFill></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'''
    with zipfile.ZipFile(path,'w',zipfile.ZIP_DEFLATED) as z:
        for idx,(name,grid) in enumerate(sheets,1):
            SubElement(types,'Override',PartName=f'/xl/worksheets/sheet{idx}.xml',ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml')
            SubElement(sheetnodes,tag('sheet'),name=name,sheetId=str(idx),attrib={'{'+rel+'}id':f'rId{idx}'})
            SubElement(relationships,'Relationship',Id=f'rId{idx}',Type=rel+'/worksheet',Target=f'worksheets/sheet{idx}.xml')
            root=Element(tag('worksheet'));views=SubElement(root,tag('sheetViews'));view=SubElement(views,tag('sheetView'),workbookViewId='0');SubElement(view,tag('pane'),ySplit='1',topLeftCell='A2',activePane='bottomLeft',state='frozen')
            data=SubElement(root,tag('sheetData'))
            for ri,row in enumerate(grid,1):
                rn=SubElement(data,tag('row'),r=str(ri))
                for ci,value in enumerate(row,1):
                    cell=SubElement(rn,tag('c'),r=f'{_col(ci)}{ri}',s='1' if ri==1 else '0')
                    if isinstance(value,(int,float)) and not isinstance(value,bool):SubElement(cell,tag('v')).text=str(value)
                    else:
                        cell.set('t','inlineStr');inline=SubElement(cell,tag('is'));text=SubElement(inline,tag('t'),attrib={'{http://www.w3.org/XML/1998/namespace}space':'preserve'})
                        content=''.join(c for c in str(value if value is not None else '') if c in '\t\n\r' or ord(c)>=32);text.text=content
            if grid and len(grid[0])>0:SubElement(root,tag('autoFilter'),ref=f'A1:{_col(len(grid[0]))}{max(1,len(grid))}')
            z.writestr(f'xl/worksheets/sheet{idx}.xml',tostring(root,encoding='utf-8',xml_declaration=True))
        z.writestr('[Content_Types].xml',tostring(types,encoding='utf-8',xml_declaration=True));z.writestr('xl/workbook.xml',tostring(workbook,encoding='utf-8',xml_declaration=True));z.writestr('xl/styles.xml',styles)
        z.writestr('xl/_rels/workbook.xml.rels',tostring(relationships,encoding='utf-8',xml_declaration=True))
        z.writestr('_rels/.rels','''<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rBook" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>''')

def refresh_master(db_engine,directory=MASTER_DIR,generated_at=None,weekly_report_id=None):
    generated_at=generated_at or datetime.now(timezone.utc).isoformat();directory=Path(directory);directory.mkdir(parents=True,exist_ok=True,mode=0o700);directory.chmod(0o700)
    rows=ledger_rows(db_engine);sheets=workbook_sheets(rows)
    # Current derived information is separate from immutable historical evidence.
    from app.application_lifecycle import for_jobs,grid
    with db_engine.connect() as db:
        db.exec_driver_sql('BEGIN')
        lifecycle=for_jobs(db,as_of=generated_at)
        db.rollback()
    sheets.append(('Application Lifecycle',grid(lifecycle)))
    target=directory/MASTER_NAME
    tmp=directory/('.'+MASTER_NAME+'.'+uuid.uuid4().hex+'.tmp')
    write_workbook(sheets,tmp);tmp.chmod(0o600)
    # Validate the complete package and exact required worksheet names before publishing.
    with zipfile.ZipFile(tmp) as z:
        for info in z.infolist():
            if info.filename.endswith('.xml'):__import__('xml.etree.ElementTree',fromlist=['fromstring']).fromstring(z.read(info.filename))
        xml=z.read('xl/workbook.xml').decode('utf-8')
        required=('Job Search History','Applications Submitted','Resumes and Cover Letters','Interviews and Responses','Weekly Summary','Audit History')
        if any(f'name="{name}"' not in xml for name in required):raise ValueError('Cumulative workbook worksheet validation failed')
    digest=hashlib.sha256(tmp.read_bytes()).hexdigest()
    if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest()==digest:
        tmp.unlink()
    else:
        if target.exists():
            backups=directory/'backups';backups.mkdir(mode=0o700,exist_ok=True)
            prior=backups/(f'MUSC_Job_Search_Master_{datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")}_{uuid.uuid4().hex[:8]}.xlsx')
            with target.open('rb') as src,prior.open('xb') as dst:shutil.copyfileobj(src,dst)
            prior.chmod(0o600)
            if hashlib.sha256(prior.read_bytes()).hexdigest()!=hashlib.sha256(target.read_bytes()).hexdigest():raise ValueError('Master workbook backup verification failed')
        with tmp.open('rb') as f:os.fsync(f.fileno())
        os.replace(tmp,target);target.chmod(0o600)
        fd=os.open(directory,os.O_RDONLY);os.fsync(fd);os.close(fd)
    with db_engine.begin() as db:
        maximum=db.execute(text(f'SELECT COALESCE(MAX(id),0) FROM {LEDGER}')).scalar() or 0
        count=db.execute(text(f'SELECT count(*) FROM {LEDGER}')).scalar() or 0
        db.execute(text(f'INSERT INTO {RUNS}(generated_at,ledger_max_id,ledger_row_count,workbook_path,workbook_sha256,weekly_report_id,action) VALUES(:g,:m,:c,:p,:s,:w,:a)'),dict(g=generated_at,m=maximum,c=count,p=str(target.resolve()),s=hashlib.sha256(target.read_bytes()).hexdigest(),w=weekly_report_id,a='refreshed_from_append_only_ledger'))
    return target

def master_history(db_engine):
    if not _table(db_engine,'attorney_report_master_runs'):return []
    with db_engine.connect() as db:return [dict(r) for r in db.execute(text(f'SELECT * FROM {RUNS} ORDER BY id DESC LIMIT 25')).mappings()]
