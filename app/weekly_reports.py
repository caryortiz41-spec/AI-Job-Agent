"""Audited local activity and weekly records. No employer actions or legal conclusions."""
from collections import defaultdict
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo
import hashlib
import json
import re
import uuid

from sqlalchemy import inspect,text
from app.database import engine
from app.backups import backup_database
from app.application_automation import weekly_activity as browser_weekly_activity
from app.application_duplicates import normalize_text,normalize_url

ROOT=Path(__file__).resolve().parent.parent
REPORT_DIR=ROOT/'reports'/'weekly'
MASTER_REPORT_DIR=ROOT/'reports'/'attorney'
TZ=ZoneInfo('America/New_York')
KINDS=('application','interview','employer_response','follow_up')
NOTICE='Generated from locally recorded job-search activity, not independently verified employer records. Missing or uncertain dates are identified. No legal conclusions are made.'


def now():return datetime.now(timezone.utc)
def local_today():return now().astimezone(TZ).date()
def sha(data):return hashlib.sha256(data).hexdigest()


def date_range(start=None,end=None,current=False,today=None):
    today=today or local_today();monday=today-timedelta(days=today.weekday())
    if not start and not end:
        start=monday if current else monday-timedelta(days=7);return start,start+timedelta(days=6)
    if not start:raise ValueError('Start date is required')
    try:
        first=date.fromisoformat(str(start));last=date.fromisoformat(str(end)) if end else first+timedelta(days=6)
    except ValueError:raise ValueError('Use valid YYYY-MM-DD dates') from None
    if last<first or (last-first).days>6:raise ValueError('Choose an inclusive period of one to seven days')
    return first,last


def recorded_day(value):
    """Keep date-only fields literal; convert explicit offsets, never invent a timezone."""
    if value is None or not str(value).strip():return None,'Date not recorded'
    raw=str(value).strip()
    try:
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}',raw):return date.fromisoformat(raw).isoformat(),''
        stamp=datetime.fromisoformat(raw.replace('Z','+00:00'))
        if stamp.tzinfo:return stamp.astimezone(TZ).date().isoformat(),'Timestamp converted to Eastern calendar date; original timestamp preserved'
        return stamp.date().isoformat(),'Timezone not recorded; stored calendar date retained without conversion'
    except ValueError:return None,'Unparseable date; original value retained in source snapshot'


def migrate(target_engine=None):
    target=target_engine or engine
    changed=False
    if inspect(target).has_table('job_search_report_migrations'):
        with target.connect() as db:
            version=db.execute(text('SELECT version FROM job_search_report_migrations WHERE version=1')).scalar()
        if version!=1:raise ValueError('Report schema needs migration review')
    else:
        backup_database()
        statements=[
            'CREATE TABLE job_search_report_migrations(version INTEGER PRIMARY KEY,applied_at TEXT NOT NULL)',
            'CREATE TABLE job_search_activities(id INTEGER PRIMARY KEY AUTOINCREMENT,created_at TEXT NOT NULL)',
            '''CREATE TABLE job_search_activity_revisions(id INTEGER PRIMARY KEY AUTOINCREMENT,activity_id INTEGER NOT NULL,
              revision INTEGER NOT NULL,activity_type TEXT NOT NULL CHECK(activity_type IN ('application','interview','employer_response','follow_up')),
              event_date TEXT,entered_at TEXT NOT NULL,job_id INTEGER,company TEXT NOT NULL,position TEXT NOT NULL,
              location TEXT,posting_url TEXT,method TEXT,source TEXT NOT NULL,detail TEXT,notes TEXT,
              application_reference TEXT,is_planned INTEGER NOT NULL DEFAULT 0,voided INTEGER NOT NULL DEFAULT 0,
              correction_reason TEXT,UNIQUE(activity_id,revision),FOREIGN KEY(activity_id) REFERENCES job_search_activities(id))''',
            '''CREATE TABLE weekly_report_exports(id INTEGER PRIMARY KEY AUTOINCREMENT,start_date TEXT NOT NULL,end_date TEXT NOT NULL,
              generated_at TEXT NOT NULL,xlsx_path TEXT NOT NULL,pdf_path TEXT NOT NULL,snapshot_path TEXT NOT NULL,
              xlsx_sha256 TEXT NOT NULL,pdf_sha256 TEXT NOT NULL,snapshot_sha256 TEXT NOT NULL,summary_json TEXT NOT NULL)''',
            'CREATE INDEX activity_revision_latest ON job_search_activity_revisions(activity_id,revision)',
        ]
        for table in ('job_search_activity_revisions','job_search_activities','weekly_report_exports'):
            for action in ('UPDATE','DELETE'):
                statements.append(f"CREATE TRIGGER immutable_{table}_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Append-only audit records'); END")
        with target.begin() as db:
            db.exec_driver_sql('BEGIN IMMEDIATE')
            for statement in statements:db.exec_driver_sql(statement)
            db.execute(text('INSERT INTO job_search_report_migrations VALUES(1,:stamp)'),{'stamp':now().isoformat()})
        changed=True
    from app.cumulative_attorney_report import migrate_v2
    return migrate_v2(target,backup_database) or changed


def table_rows(db,name,columns='*'):
    if not inspect(db).has_table(name):return []
    return [dict(row) for row in db.execute(text(f'SELECT {columns} FROM {name} ORDER BY id')).mappings()]


def activities():
    with engine.connect() as db:
        return [dict(row) for row in db.execute(text('''SELECT r.* FROM job_search_activity_revisions r
          WHERE revision=(SELECT MAX(n.revision) FROM job_search_activity_revisions n WHERE n.activity_id=r.activity_id)
          ORDER BY entered_at DESC,id DESC''')).mappings()]


def activity_history(activity_id):
    with engine.connect() as db:
        rows=[dict(row) for row in db.execute(text('SELECT * FROM job_search_activity_revisions WHERE activity_id=:id ORDER BY revision'),{'id':activity_id}).mappings()]
    if not rows:raise ValueError('Activity not found')
    return rows


def save_activity(data,activity_id=None,expected_revision=None):
    kind=data.get('activity_type');event_date=data.get('event_date') or None
    if kind not in KINDS:raise ValueError('Invalid activity type')
    planned=bool(data.get('is_planned'));voided=bool(data.get('voided'))
    if event_date:
        try:day=date.fromisoformat(event_date)
        except ValueError:raise ValueError('Use a valid activity date') from None
        if day>local_today() and not planned:raise ValueError('Future activity must be marked planned; it cannot be counted as completed')
    elif not data.get('date_unknown'):raise ValueError('Provide an event date or explicitly mark it unknown')
    source=(data.get('source') or '').strip()
    if not source:raise ValueError('A documented source or personal recollection description is required')
    fields={key:(data.get(key) or '').strip() for key in ('company','position','location','posting_url','method','detail','notes','application_reference','correction_reason')}
    if any(len(value)>10000 for value in fields.values()) or len(source)>1000:raise ValueError('Activity text exceeds the allowed length')
    job_id=data.get('job_id') or None
    if job_id:
        try:job_id=int(job_id)
        except (ValueError,TypeError):raise ValueError('Job ID must be a positive number') from None
    backup_database()
    with engine.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        previous=None
        if activity_id:
            previous=db.execute(text('SELECT revision FROM job_search_activity_revisions WHERE activity_id=:id ORDER BY revision DESC LIMIT 1'),{'id':activity_id}).scalar()
            if previous is None:raise ValueError('Activity not found')
            if expected_revision!=previous:raise ValueError('Another correction was saved; reload the latest revision')
            if not fields['correction_reason']:raise ValueError('Corrections and voids require a reason')
        elif voided:raise ValueError('Create an activity before voiding it')
        if job_id:
            job=db.execute(text('SELECT company,title,location,url FROM jobs WHERE id=:id'),{'id':job_id}).mappings().first()
            if not job:raise ValueError('Saved job not found')
            for key,col in (('company','company'),('position','title'),('location','location'),('posting_url','url')):
                if not fields[key]:fields[key]=job[col] or ''
        if not fields['company'] or not fields['position']:raise ValueError('Company and position are required (or supply a saved job ID)')
        ref=fields['application_reference']
        if ref.startswith('separate:') and not ref[9:].strip():raise ValueError('A distinct application reference needs a descriptive suffix')
        if ref and not ref.startswith('separate:'):
            match=re.fullmatch(r'(job|history|queue):([1-9]\d*)',ref)
            if not match:raise ValueError('Reference must be job:ID, history:ID, queue:ID, or separate:your-reference')
            table={'job':'jobs','history':'application_history','queue':'application_queue'}[match[1]]
            if not db.execute(text(f'SELECT id FROM {table} WHERE id=:id'),{'id':int(match[2])}).scalar():raise ValueError('Related evidence reference does not exist')
        stamp=now().isoformat()
        if not activity_id:activity_id=db.execute(text('INSERT INTO job_search_activities(created_at) VALUES(:stamp)'),{'stamp':stamp}).lastrowid
        params=dict(fields,activity_id=activity_id,revision=(previous or 0)+1,activity_type=kind,event_date=event_date,entered_at=stamp,job_id=job_id,source=source,is_planned=int(planned),voided=int(voided))
        keys=list(params)
        db.execute(text('INSERT INTO job_search_activity_revisions('+','.join(keys)+') VALUES('+','.join(':'+key for key in keys)+')'),params)
    return activity_id


def read_snapshot():
    with engine.connect() as db:
        # One SQLite read transaction gives a consistent snapshot across tracking tables.
        db.exec_driver_sql('BEGIN')
        snapshot={
            'jobs':table_rows(db,'jobs','id,company,title,location,url,source,status,created_at,applied_date,follow_up_date,application_notes'),
            'pilot_packages':table_rows(db,'pilot_packages'),
            'pilot_events':table_rows(db,'pilot_events'),
            'manual_attempts':table_rows(db,'manual_application_attempts'),
            'manual_events':table_rows(db,'manual_application_events'),
            'history':table_rows(db,'application_history'),
            'queue':table_rows(db,'application_queue','id,job_id,state,submitted_at,application_history_id,created_at'),
            'revisions':table_rows(db,'job_search_activity_revisions'),
            'preparation':browser_weekly_activity(db),
            'resumes':table_rows(db,'resume_history','id,job_id,status,completed_at'),
        }
        db.rollback()
    return snapshot


def build_report(snapshot,start,end,generated_at=None):
    first,last=date_range(start,end);generated_at=generated_at or now();asof=generated_at.astimezone(TZ).date().isoformat()
    start=first.isoformat();end=last.isoformat()
    def within(day):return bool(day and start<=day<=end and day<=asof)
    jobs={row['id']:row for row in snapshot.get('jobs',[])}
    history={row['id']:row for row in snapshot.get('history',[])}
    queues={row['id']:row for row in snapshot.get('queue',[])}
    latest={}
    for row in snapshot.get('revisions',[]):
        if row['activity_id'] not in latest or row['revision']>latest[row['activity_id']]['revision']:latest[row['activity_id']]=row
    groups=defaultdict(list);events=[];uncertain=[];plans=[];saved=[];observations=[]
    def base(job_id=None,url='',company='',position='',location=''):
        job=jobs.get(job_id,{})
        canonical=normalize_url(job.get('url') or url)
        if canonical:return 'url:'+canonical
        if job_id:return 'job:'+str(job_id)
        return 'role:'+'|'.join(normalize_text(value) for value in (company,position,location))
    def hist_key(row):return base(row.get('job_id'),row.get('application_url'),row.get('company') or '')
    refs={'job:'+str(id):base(id) for id in jobs}
    refs.update({'history:'+str(id):hist_key(row) for id,row in history.items()})
    refs.update({'queue:'+str(id):refs.get('history:'+str(row.get('application_history_id')),base(row.get('job_id'))) for id,row in queues.items()})
    def evidence(kind,id,job_id=None,raw_date=None,explicit=False,company='',position='',location='',url='',method='',notes='',source=''):
        job=jobs.get(job_id,{})
        day,date_note=recorded_day(raw_date)
        return {'source_id':kind+':'+str(id),'job_id':job_id,'date':day,'raw_date':raw_date,'date_note':date_note,'explicit_date':explicit,
                'company':company or job.get('company') or 'Not recorded','position':position or job.get('title') or 'Not recorded',
                'location':location or job.get('location') or 'Not recorded','url':url or job.get('url') or '',
                'method':method or ('Application method not recorded; listing source: '+job['source'] if job.get('source') else 'Application method/source not recorded'),
                'notes':notes or job.get('application_notes') or '', 'source':source,'current_status':job.get('status') or 'Not recorded'}
    for job in jobs.values():
        status=(job.get('status') or '').strip().lower()
        if status=='applied' or (job.get('applied_date') and status in ('interviewing','offer','offer received')):
            item=evidence('job',job['id'],job['id'],job.get('applied_date'),True,notes=job.get('application_notes'),source='Recorded application status / Date Applied field')
            groups[base(job['id'])].append(item)
        elif job.get('applied_date'):
            item=evidence('job',job['id'],job['id'],job.get('applied_date'),True,source='Date Applied exists without a supporting application status')
            uncertain.append(dict(item,issue='Unresolved Date Applied field; not counted as a submission without other evidence'))
        if status in ('interviewing','offer','offer received','rejected'):
            observations.append({'source_id':'job:'+str(job['id']),'company':job.get('company'),'position':job.get('title'),'status':job.get('status'),'issue':'Current status only; interview/response event date not recorded. Not counted as a weekly event.'})
        day,note=recorded_day(job.get('created_at'))
        if within(day):saved.append({'source_id':'job:'+str(job['id']),'date':day,'company':job.get('company'),'position':job.get('title'),'location':job.get('location'),'source':job.get('source'),'notes':note,'recorded_at':job.get('created_at')})
        planned,note=recorded_day(job.get('follow_up_date'))
        if planned and start<=planned<=end:plans.append({'date':planned,'type':'Planned follow-up due date','company':job.get('company'),'position':job.get('title'),'source_id':'job:'+str(job['id']),'notes':'Completion is not recorded; excluded from completed follow-up count.'})
    for id,row in history.items():
        if (row.get('status') or '').lower()!='submitted':continue
        groups[hist_key(row)].append(evidence('history',id,row.get('job_id'),row.get('submitted_at'),False,company=row.get('company'),url=row.get('application_url'),source='Recorded submitted status'+('; confirmation present' if row.get('confirmation') else '')))
    for id,row in queues.items():
        if row.get('state')!='externally_submitted':continue
        groups[refs['queue:'+str(id)]].append(evidence('queue',id,row.get('job_id'),row.get('submitted_at'),False,method='Manual external submission confirmation',source='Queue explicitly marked externally submitted'))
    for row in latest.values():
        if row.get('voided'):continue
        key=base(row.get('job_id'),row.get('posting_url'),row.get('company'),row.get('position'),row.get('location'))
        ref=row.get('application_reference') or ''
        if ref.startswith('separate:'):key='user-distinct:'+ref
        elif ref:key=refs.get(ref,key)
        item=evidence('manual',row['activity_id'],row.get('job_id'),row.get('event_date'),True,company=row.get('company'),position=row.get('position'),location=row.get('location'),url=row.get('posting_url'),method=row.get('method'),notes=row.get('notes'),source=row.get('source'))
        item.update(activity_type=row['activity_type'],detail=row.get('detail') or '',entry_timestamp=row['entered_at'],revision=row['revision'],key=key)
        if row.get('is_planned'):
            if item['date'] and start<=item['date']<=end:plans.append(dict(item,type='Planned '+row['activity_type']))
            elif not item['date']:uncertain.append(dict(item,issue='Planned activity date unknown; not counted as completed'))
            continue
        if row['activity_type']=='application':groups[key].append(item)
        elif within(item['date']):events.append(item)
        else:
            if not item['date'] or item['date']>asof:uncertain.append(dict(item,issue='Missing/uncertain or future date; not counted in completed weekly events'))
    for row in snapshot.get('manual_events',[]):
        if row.get('event_type')!='MANUALLY_CONFIRMED_SUBMITTED':continue
        item=evidence('manual-confirmation',row['id'],row.get('job_id'),row.get('submitted_on'),True,
                      method='Manually confirmed external submission; not employer-verified',
                      source='Explicit completion confirmation; separately recorded at '+str(row.get('recorded_at')))
        item['entry_timestamp']=row.get('recorded_at')
        groups[base(row.get('job_id'))].append(item)
    # Merge unlinked manual entries with a unique matching recorded application, not a distinct requisition.
    for key in list(groups):
        if not key.startswith('role:'):continue
        entries=groups[key];matches=[]
        signature=(normalize_text(entries[0]['company']),normalize_text(entries[0]['position']))
        for other,items in groups.items():
            if other==key or other.startswith('role:'):continue
            if (normalize_text(items[0]['company']),normalize_text(items[0]['position']))==signature:
                if not entries[0].get('location') or entries[0]['location']=='Not recorded' or normalize_text(entries[0]['location'])==normalize_text(items[0]['location']):matches.append(other)
        if len(matches)==1:groups[matches[0]].extend(groups.pop(key))
        elif len(matches)>1:
            for item in groups.pop(key):uncertain.append(dict(item,issue='Multiple possible existing applications; link a saved job/evidence ID to avoid duplicate counting'))
    applications=[]
    for key,items in groups.items():
        explicit={item['date'] for item in items if item['explicit_date'] and item['date']}
        timestamps={item['date'] for item in items if not item['explicit_date'] and item['date']}
        dates=explicit or timestamps
        if len(dates)!=1:
            for item in items:uncertain.append(dict(item,issue='Conflicting application dates; not assigned to a week' if dates else 'Submission evidence exists, but application date is missing/unparseable; not assigned to a week'))
            continue
        day=next(iter(dates))
        if day>asof:
            for item in items:uncertain.append(dict(item,issue='Future-dated submission evidence; not counted as completed'))
            continue
        if not within(day):continue
        preferred=next((item for item in items if item['explicit_date'] and item['date']==day),items[0])
        notes=list(dict.fromkeys(item['notes'] for item in items if item['notes']))
        if not explicit:notes.append('Application date is taken from a recorded submission/confirmation timestamp; actual external submission date was not separately recorded.')
        if explicit and timestamps-explicit:notes.append('Recording/confirmation timestamps differ from Date Applied; original timestamps are preserved separately.')
        notes.extend(dict.fromkeys(item['date_note'] for item in items if item['date_note']))
        statuses=list(dict.fromkeys('Current local status: '+item['current_status']+' (status event date not established)' for item in items if item['current_status']!='Not recorded'))
        statuses.extend(dict.fromkeys(item['date']+' '+item['activity_type']+': '+(item['detail'] or item['notes']) for item in events if item['key']==key))
        method=next((item['method'] for item in items if not item['method'].startswith('Application method')),preferred['method'])
        row=dict(preferred,date=day,method=method,notes=' | '.join(notes),response=' | '.join(statuses) or 'No response/interview recorded',source_ids=[item['source_id'] for item in items],evidence=items)
        applications.append(row)
    # Identical same-day event facts consolidate; IDs/revisions remain in the snapshot/audit.
    event_groups={}
    for item in events:
        key=(item['activity_type'],item['date'],item['key'],normalize_text(item['detail'] or item['notes']))
        if key not in event_groups:event_groups[key]=dict(item,source_ids=[item['source_id']])
        else:event_groups[key]['source_ids'].append(item['source_id'])
    events=list(event_groups.values());applications.sort(key=lambda item:(item['date'],item['company'],item['position']))
    preparation=[]
    for row in snapshot.get('preparation',[]):
        day,note=recorded_day(row.get('occurred_at'))
        if within(day):preparation.append(dict(row,date=day,date_note=note))
    resume_count=sum(row.get('status')=='completed' and within(recorded_day(row.get('completed_at'))[0]) for row in snapshot.get('resumes',[]))
    summary={'resumes_prepared':resume_count,'applications_started_not_submitted':len({row['application_id'] for row in preparation if row['state']=='Application Started'}),'forms_completed_not_submitted':len({row['application_id'] for row in preparation if row['state']=='Form Completed'}),'applications_submitted':len(applications),'interviews_recorded':sum(item['activity_type']=='interview' for item in events),
             'employer_responses_recorded':sum(item['activity_type']=='employer_response' for item in events),'follow_ups_recorded':sum(item['activity_type']=='follow_up' for item in events),
             'jobs_saved_or_discovered':len(saved),'planned_activity_not_completed':len(plans),'uncertain_records_excluded':len(uncertain)}
    from app.application_lifecycle import derive,settings
    current_lifecycle=derive(snapshot,settings()['threshold_days'],generated_at)
    return {'application_lifecycle':list(current_lifecycle.values()),'start_date':start,'end_date':end,'generated_at':generated_at.isoformat(),'timezone':'America/New_York','notice':NOTICE,
            'period_status':'Completed period' if last<generated_at.astimezone(TZ).date() else 'Current/future period; incomplete as of generation',
            'summary':summary,'applications':applications,'events':events,'saved_jobs':saved,'planned':plans,'uncertain':uncertain,'undated_status_observations':observations,
            'manual_audit':snapshot.get('revisions',[]),'browser_preparation':preparation,'sources':snapshot}


def report_history(connection=None):
    if connection is not None:
        bind=connection.get_bind() if hasattr(connection,"get_bind") else connection
        if not inspect(bind).has_table("weekly_report_exports"):return []
        rows=[dict(row) for row in connection.execute(text("SELECT * FROM weekly_report_exports ORDER BY id DESC")).mappings()]
        return _mark_master_rows(rows)
    with engine.connect() as db:
        if not inspect(db).has_table('weekly_report_exports'):return []
        rows=[dict(row) for row in db.execute(text('SELECT * FROM weekly_report_exports ORDER BY id DESC')).mappings()]
        return _mark_master_rows(rows)


def _mark_master_rows(rows):
    master=(MASTER_REPORT_DIR/'MUSC_Job_Search_Master.xlsx').resolve()
    for row in rows:row['is_master_workbook']=Path(row['xlsx_path']).resolve()==master
    return rows


def master_history():
    from app.cumulative_attorney_report import master_history as history
    return history(engine)


def generate(start=None,end=None,current=False,scheduled=False):
    from app.report_exports import write_pdf
    from app.workload_lock import exclusive_lock
    from app.cumulative_attorney_report import sync_ledger,refresh_master,MASTER_NAME,MASTER_DIR
    first,last=date_range(start,end,current)
    with exclusive_lock('weekly_report.lock') as acquired:
        if not acquired:raise ValueError('Another report generation is running; retry later')
        migrate()
        existing=None
        if scheduled:
            for existing in report_history():
                if existing['start_date']==first.isoformat() and existing['end_date']==last.isoformat():
                    break
            else:existing=None
        sync_ledger(engine)
        if existing:
            refresh_master(engine,MASTER_REPORT_DIR,weekly_report_id=existing['id'])
            for format in ('pdf','snapshot'):download_path(existing['id'],format)
            _deliver_scheduled_attorney_report(existing['id'],scheduled)
            return existing['id']
        report=build_report(read_snapshot(),first.isoformat(),last.isoformat())
        REPORT_DIR.mkdir(parents=True,exist_ok=True,mode=0o700)
        directory=REPORT_DIR/(f'{first}_to_{last}_'+now().strftime('%Y%m%dT%H%M%S_%fZ')+'_'+uuid.uuid4().hex[:8]);directory.mkdir(mode=0o700)
        stem='Cary_Job_Search_'+str(first)+'_to_'+str(last)
        snapshot_path=directory/(stem+'_snapshot.json');pdf_path=directory/(stem+'.pdf')
        snapshot_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');snapshot_path.chmod(0o600)
        write_pdf(report,pdf_path);pdf_path.chmod(0o600)
        master_path=MASTER_REPORT_DIR/MASTER_NAME
        if not master_path.exists():refresh_master(engine,MASTER_REPORT_DIR)
        backup_database()
        with engine.begin() as db:
            result=db.execute(text('''INSERT INTO weekly_report_exports(start_date,end_date,generated_at,xlsx_path,pdf_path,snapshot_path,
              xlsx_sha256,pdf_sha256,snapshot_sha256,summary_json) VALUES(:start,:end,:stamp,:xlsx,:pdf,:snapshot,:xh,:ph,:sh,:summary)'''),
              {'start':str(first),'end':str(last),'stamp':report['generated_at'],'xlsx':str(master_path.resolve()),'pdf':str(pdf_path.resolve()),'snapshot':str(snapshot_path.resolve()),
               'xh':sha(master_path.read_bytes()),'ph':sha(pdf_path.read_bytes()),'sh':sha(snapshot_path.read_bytes()),'summary':json.dumps(report['summary'])})
            report_id=result.lastrowid
        # Capture the report issuance as ledger evidence, then rebuild the sole cumulative workbook.
        sync_ledger(engine)
        refresh_master(engine,MASTER_REPORT_DIR,weekly_report_id=report_id)
        _deliver_scheduled_attorney_report(report_id,scheduled)
        return report_id


def _deliver_scheduled_attorney_report(report_id,scheduled):
    """Only the canonical scheduled workflow can trigger automatic attorney email."""
    if not scheduled:return
    from app import daily_email_reports
    # Isolated unit tests use a separate SQLite engine and must never reach real SMTP.
    if engine is not daily_email_reports.engine:return
    try:
        from app import attorney_report_delivery
        delivery_id,state=attorney_report_delivery.deliver_report(report_id,db_engine=engine,automatic=True)
        print(f'Weekly attorney email delivery #{delivery_id}: {state}; no application submitted.',flush=True)
    except Exception:
        # Report/PDF/workbook success is retained even if optional email setup or delivery fails.
        print('Weekly attorney email delivery could not be recorded; review the Reports delivery history.',flush=True)


def download_path(report_id,format):
    if format not in ('xlsx','pdf','snapshot'):raise ValueError('Unsupported report format')
    with engine.connect() as db:row=db.execute(text('SELECT * FROM weekly_report_exports WHERE id=:id'),{'id':report_id}).mappings().first()
    if not row:raise ValueError('Report not found')
    path=Path(row[format+'_path']).resolve()
    from app.cumulative_attorney_report import MASTER_NAME
    master_path=(MASTER_REPORT_DIR/MASTER_NAME).resolve()
    if format=='xlsx' and path==master_path:
        if not path.is_file():raise ValueError('Cumulative master workbook has not been generated')
        return path
    if not path.is_relative_to(REPORT_DIR.resolve()) or not path.is_file():raise ValueError('Stored report file missing or outside report directory')
    if sha(path.read_bytes())!=row[format+'_sha256']:raise ValueError('Report file changed since generation; original checksum does not match')
    return path


def master_workbook_path():
    from app.cumulative_attorney_report import MASTER_NAME
    path=(MASTER_REPORT_DIR/MASTER_NAME).resolve()
    if not path.is_relative_to(MASTER_REPORT_DIR.resolve()) or not path.is_file():raise ValueError('Cumulative master workbook is not available yet')
    runs=master_history()
    if not runs or runs[0]['workbook_sha256']!=sha(path.read_bytes()):raise ValueError('Cumulative master workbook integrity check failed; refresh from the evidence ledger')
    return path


def main():
    import argparse
    parser=argparse.ArgumentParser(description='Generate local weekly records; never contact employers')
    parser.add_argument('--start');parser.add_argument('--end');parser.add_argument('--current',action='store_true');parser.add_argument('--scheduled',action='store_true');args=parser.parse_args()
    report_id=generate(args.start,args.end,args.current,args.scheduled)
    print(f'Weekly report #{report_id} available locally. No employers contacted.')

if __name__=='__main__':main()
