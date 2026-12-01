"""Two-source Greenhouse stale requisition verification and reversible archival.

Only marks active scored Greenhouse jobs Expired when BOTH the current official
Greenhouse board API omits their exact requisition ID AND an anonymous GET of
their exact job URL redirects to that same company board with error=true.
Never deletes, dismisses, overwrites scores, or creates an application.
"""
import argparse,json,re
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
from sqlalchemy import text,inspect
from app.database import engine
from app.backups import backup_database
from app.automation_reliability import retry_get

ROOT=Path(__file__).resolve().parents[1]
OUTPUT=ROOT/'data/application_readiness/greenhouse_stale_check_latest.json'
HOSTS={'job-boards.greenhouse.io','boards.greenhouse.io'}
PATH=re.compile(r'^/([A-Za-z0-9_-]+)/jobs/(\d+)/?$')

def posting_identity(url):
    try:
        p=urlsplit(url)
        m=PATH.fullmatch(p.path)
        if not m or p.scheme!='https' or p.hostname not in HOSTS or p.username or p.password or p.port:
            return None
        return m.group(1),m.group(2)
    except ValueError:return None

def official_roster(board,api_get=retry_get):
    url='https://boards-api.greenhouse.io/v1/boards/'+board+'/jobs'
    response=api_get(url,timeout=20)
    response.raise_for_status()
    data=response.json()
    if not isinstance(data,dict) or not isinstance(data.get('jobs'),list):
        raise ValueError('Invalid official Greenhouse job board response')
    ids=set()
    for item in data['jobs']:
        if not isinstance(item,dict) or not isinstance(item.get('id'),int):
            raise ValueError('Incomplete official Greenhouse job board data')
        ids.add(str(item['id']))
    return ids

def official_removed_url(url,board,posting_get=retry_get):
    response=posting_get(url,timeout=20)
    response.raise_for_status()
    target=urlsplit(response.url)
    q=parse_qs(target.query)
    return (target.scheme=='https' and target.hostname in HOSTS and
            target.path.rstrip('/')=='/'+board and q.get('error')==['true'])

def scan(*,target=engine,api_get=retry_get,posting_get=retry_get):
    with target.connect() as db:
        jobs=[dict(row) for row in db.execute(text("""SELECT id,company,title,url,status,match_score
            FROM jobs WHERE source='Greenhouse' AND dismissed_at IS NULL
            AND status IN ('New','Interested') AND match_score>=75
            ORDER BY id""")).mappings()]
    checks=[]
    cache={}
    for job in jobs:
        ident=posting_identity(job.get('url') or '')
        if not ident:continue
        board,remote_id=ident
        if board not in cache:
            try:cache[board]=official_roster(board,api_get)
            except Exception:cache[board]=None
        roster=cache[board]
        if roster is None:
            checks.append({'job_id':job['id'],'board':board,'status':'BOARD_UNAVAILABLE'})
            continue
        try:
            if remote_id in roster:
                checks.append({'job_id':job['id'],'board':board,'status':'CURRENT_ON_OFFICIAL_BOARD'})
                continue
            removed=official_removed_url(job['url'],board,posting_get)
            checks.append({'job_id':job['id'],'board':board,
                           'status':'CONFIRMED_REMOVED' if removed else 'UNCONFIRMED_MISSING',
                           'official_board_job_count':len(roster),'original_status':job['status'],
                           'posting_url':job['url']})
        except Exception:
            checks.append({'job_id':job['id'],'board':board,'status':'VERIFICATION_ERROR'})
    return {'generated_at':datetime.now(timezone.utc).isoformat(),
            'mode':'two_official_sources_read_only',
            'checked':len(checks),
            'confirmed_removed':sum(x['status']=='CONFIRMED_REMOVED' for x in checks),
            'checks':checks}

def archive_confirmed(report,*,target=engine,backup=backup_database):
    confirmed=[x for x in report['checks'] if x['status']=='CONFIRMED_REMOVED']
    if not confirmed:return 0
    if target is engine:backup()
    updated=0
    with target.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        db.exec_driver_sql('''CREATE TABLE IF NOT EXISTS greenhouse_stale_events(
            id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL, posting_url TEXT NOT NULL,
            previous_status TEXT NOT NULL, recorded_at TEXT NOT NULL,
            reason TEXT NOT NULL, board TEXT NOT NULL)''')
        for op in ('UPDATE','DELETE'):
            db.exec_driver_sql(f"CREATE TRIGGER IF NOT EXISTS immutable_greenhouse_stale_events_{op.lower()} BEFORE {op} ON greenhouse_stale_events BEGIN SELECT RAISE(ABORT,'Append-only stale posting audit'); END")
        tables=set(inspect(db).get_table_names())
        for item in confirmed:
            # Never interrupt an application currently being worked on.
            if 'application_queue' in tables and db.execute(text(
                "SELECT 1 FROM application_queue WHERE job_id=:id AND state IN ('queued','preparing','ready_for_review','approved') LIMIT 1"),
                {'id':item['job_id']}).scalar():
                continue
            if 'manual_application_events' in tables and db.execute(text(
                "SELECT 1 FROM manual_application_events WHERE job_id=:id AND event_type='APPLICATION_STARTED' LIMIT 1"),
                {'id':item['job_id']}).scalar():
                continue
            if {'pilot_packages','pilot_events'}<=tables and db.execute(text(
                "SELECT 1 FROM pilot_events e JOIN pilot_packages p ON e.package_id=p.id WHERE p.job_id=:id AND e.state IN ('AUTHORIZED','SUBMITTING','UNKNOWN_OUTCOME','SUBMITTED_VERIFIED') LIMIT 1"),
                {'id':item['job_id']}).scalar():
                continue
            row=db.execute(text('''SELECT id,source,category,description,url,status,dismissed_at,match_score
                FROM jobs WHERE id=:id'''),{'id':item['job_id']}).mappings().first()
            if not row or row['source']!='Greenhouse' or row['status'] not in ('New','Interested') or row['dismissed_at']:
                continue
            if row['url']!=item['posting_url'] or posting_identity(row['url']) is None:
                continue
            if posting_identity(row['url'])[0]!=item['board']:
                continue
            db.execute(text("UPDATE jobs SET status='Expired' WHERE id=:id AND status=:status AND url=:url"),{'id':item['job_id'],'status':row['status'],'url':row['url']})
            db.execute(text('''INSERT INTO greenhouse_stale_events(job_id,posting_url,previous_status,recorded_at,reason,board)
                VALUES(:id,:url,:old,:at,'Official Greenhouse board absence plus exact posting redirect error',:board)'''),
                {'id':item['job_id'],'url':row['url'],'old':row['status'],
                 'at':datetime.now(timezone.utc).isoformat(),'board':item['board']})
            updated+=1
    return updated

def run(*,archive=False,target=engine,api_get=retry_get,posting_get=retry_get,backup=backup_database,output=OUTPUT):
    result=scan(target=target,api_get=api_get,posting_get=posting_get)
    result['archived']=archive_confirmed(result,target=target,backup=backup) if archive else 0
    if output is not None:
        path=Path(output);path.parent.mkdir(parents=True,exist_ok=True)
        temp=path.with_suffix('.json.tmp')
        temp.write_text(json.dumps(result,indent=2)+'\n')
        temp.replace(path)
    return result

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--archive-confirmed',action='store_true')
    options=parser.parse_args()
    result=run(archive=options.archive_confirmed)
    print('GREENHOUSE_STALE_CHECK',result['checked'],'CONFIRMED',result['confirmed_removed'],
          'ARCHIVED',result['archived'])
