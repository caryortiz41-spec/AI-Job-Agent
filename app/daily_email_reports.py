"""Read-only daily activity snapshots; no model calls or employer actions."""
from datetime import datetime,date,time,timedelta,timezone
from pathlib import Path
import hashlib,json,math,re,subprocess,uuid,urllib.request
from sqlalchemy import inspect,text
from jinja2 import Environment,FileSystemLoader,select_autoescape
from app.database import engine
from app.backups import backup_database
from app import weekly_reports as weekly
from app import report_recipient_config
from app.application_duplicates import normalize_url,normalize_text
from app.application_links import https_application_url
from app.application_eligibility import load_rules
from app.application_queue import TARGET_CATEGORIES
from app.location_eligibility import evaluate_location
from app.profile_evidence import build_evidence_catalog

ROOT=Path(__file__).resolve().parents[1]
REPORT_DIR=ROOT/'reports/daily_email'
BASE_URL='http://127.0.0.1:8000'
RECIPIENT=report_recipient_config.recipient('daily')
TZ=weekly.TZ

def now():return datetime.now(timezone.utc)
def sha(data):return hashlib.sha256(data).hexdigest()

def migrate():
    if inspect(engine).has_table('daily_email_schema'):
        with engine.connect() as db:
            if db.execute(text('SELECT version FROM daily_email_schema')).scalar()==1:return False
        raise ValueError('Daily email schema needs review')
    backup_database()
    with engine.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        for sql in [
            'CREATE TABLE daily_email_schema(version INTEGER PRIMARY KEY,applied_at TEXT NOT NULL)',
            '''CREATE TABLE daily_email_reports(id INTEGER PRIMARY KEY AUTOINCREMENT,report_day TEXT NOT NULL,generated_at TEXT NOT NULL,
                html_path TEXT NOT NULL,text_path TEXT NOT NULL,snapshot_path TEXT NOT NULL,html_sha256 TEXT NOT NULL,text_sha256 TEXT NOT NULL,snapshot_sha256 TEXT NOT NULL)''',
            '''CREATE TABLE daily_email_deliveries(id INTEGER PRIMARY KEY AUTOINCREMENT,period_key TEXT NOT NULL UNIQUE,kind TEXT NOT NULL,
                report_id INTEGER NOT NULL,state TEXT NOT NULL,message_id TEXT NOT NULL,config_fingerprint TEXT NOT NULL,
                created_at TEXT NOT NULL,updated_at TEXT NOT NULL,sent_at TEXT,error_code TEXT)''',
            '''CREATE TABLE daily_email_attempts(id INTEGER PRIMARY KEY AUTOINCREMENT,delivery_id INTEGER NOT NULL,occurred_at TEXT NOT NULL,
                state TEXT NOT NULL,error_code TEXT)''']:
            db.exec_driver_sql(sql)
        for table in ('daily_email_reports','daily_email_attempts'):
            for action in ('UPDATE','DELETE'):
                db.exec_driver_sql(f"CREATE TRIGGER immutable_{table}_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Append-only email history'); END")
        db.execute(text('INSERT INTO daily_email_schema VALUES(1,:stamp)'),{'stamp':now().isoformat()})
    return True


def read_snapshot():
    with engine.connect() as db:
        db.exec_driver_sql('BEGIN')
        def rows(table):return weekly.table_rows(db,table)
        result={name:rows(table) for name,table in [('jobs','jobs'),('history','application_history'),('queue','application_queue'),('revisions','job_search_activity_revisions'),('resumes','resume_history'),('verifications','match_verifications')]}
        # Queue packets/errors can contain personal disclosures; not needed in an email snapshot.
        result['queue']=[{key:row.get(key) for key in ('id','job_id','state','created_at','updated_at','submitted_at','application_history_id','resume_record_id')} for row in result['queue']]
        result['history']=[{key:row.get(key) for key in ('id','job_id','company','application_url','status','submitted_at')} for row in result['history']]
        result['resumes']=[{key:row.get(key) for key in ('id','job_id','status','created_at','completed_at')} for row in result['resumes']]
        db.rollback();return result


def timestamp(value):
    if not value:return None
    try:
        value=str(value)
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):return None
        stamp=datetime.fromisoformat(value.replace('Z','+00:00'))
        # Existing jobs/SQLite defaults are UTC; resume_history explicitly uses naive local time.
        return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
    except ValueError:return None


def local_stamp(value):
    if not value:return None
    try:
        stamp=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return stamp if stamp.tzinfo else stamp.replace(tzinfo=TZ)
    except ValueError:return None


def window(day,generated_at):
    cutoff=datetime.combine(day,time(9,15),TZ)
    return cutoff-timedelta(days=1),min(cutoff,generated_at.astimezone(TZ))


def source_explanation(job,profile):
    terms=('infrastructure','vendor','procurement','budget','leadership','manufacturing','warehouse','healthcare','network','powershell','active directory','microsoft 365','linux','automation','customer service')
    description=(job.get('description') or '').casefold()
    candidates=[]
    for entry in build_evidence_catalog(profile).values():
        overlap=[term for term in terms if term in description and term in entry['text'].casefold()]
        if overlap and len(entry['text'])<=650:candidates.append((len(overlap),overlap,entry['text']))
    if not candidates:return 'No concise profile-backed explanation established. Review the employer requirements and career profile; the AI score alone is insufficient.'
    _,terms,excerpt=max(candidates,key=lambda item:item[0])
    # Quote the complete source span, including qualifications/negations; never reuse legacy AI prose.
    return 'Posting/profile topic overlap: '+', '.join(terms)+'. Career profile excerpt: “'+excerpt+'” Fit and transferability require review.'


def build_report(snapshot,day=None,generated_at=None,health=None,profile='',rules=None):
    generated_at=generated_at or now();day=date.fromisoformat(day) if isinstance(day,str) else day or generated_at.astimezone(TZ).date()
    rules=rules or load_rules();start,end=window(day,generated_at)
    def during(value,parser=timestamp):
        stamp=parser(value);return bool(stamp and start<=stamp.astimezone(TZ)<end)
    jobs={row['id']:row for row in snapshot.get('jobs',[])}
    verifications={row['job_id']:row for row in snapshot.get('verifications',[])}
    def job_info(job):
        ver=verifications.get(job['id'],{});score=job.get('match_score')
        verified=ver.get('status')=='verified' and score is not None and ver.get('attempted_score')==score
        score=score if verified else ver.get('attempted_score') if ver.get('attempted_score') is not None else score
        if not isinstance(score,(int,float)) or not math.isfinite(score) or not 0<=score<=100:score=None
        label='Verified recorded assessment' if verified else 'Preliminary AI score — unverified; human review required' if score is not None else 'No score recorded'
        salary_min=job.get('salary_min');salary_max=job.get('salary_max')
        salary=(f'${salary_min:,.0f}–${salary_max:,.0f}' if salary_min is not None and salary_max is not None else f'From ${salary_min:,.0f}' if salary_min is not None else f'Up to ${salary_max:,.0f}' if salary_max is not None else 'Not disclosed')
        mode=re.search(r'\b(remote|hybrid|on[- ]site)\b',job.get('location') or '',re.I)
        return dict(id=job['id'],company=job.get('company') or 'Not recorded',title=job.get('title') or 'Not recorded',location=job.get('location') or 'Not recorded',work_mode=mode[0] if mode else 'Work arrangement not recorded',salary=salary,score=score,verified=verified,verification=label,posting_url=https_application_url(job.get('url')),local_url=f'{BASE_URL}/jobs/{job["id"]}')
    def eligible(job):
        status=(job.get('status') or '').lower().strip()
        if job.get('dismissed_at') or status not in ('new','interested'):return False
        if job.get('category') not in TARGET_CATEGORIES:return False
        if job.get('salary_max') is not None and job['salary_max']<rules['minimum_annual_salary']:return False
        if evaluate_location(job.get('location'))[0]=='skip':return False
        for field in ('expires_at','expiration_date','valid_through'):
            if job.get(field):
                parsed=weekly.recorded_day(job[field])[0]
                if parsed and parsed<day.isoformat():return False
        return not re.search(r'\b(?:this (?:job|position|role) (?:has been filled|is (?:closed|no longer available))|no longer accepting applications)\b',job.get('description') or '',re.I)
    candidates=[]
    for job in jobs.values():
        if not eligible(job):continue
        info=job_info(job)
        if info['score'] is None or info['score']<max(85,rules['minimum_match_score']):continue
        info['explanation']=source_explanation(job,profile)
        info['preference_note']='Compensation eligibility requires review.' if job.get('salary_min') is None or job['salary_min']<rules['minimum_annual_salary'] else ''
        candidates.append(info)
    candidates.sort(key=lambda row:(row['verified'],row['score'],row['id']),reverse=True)
    seen=set();ranked=[]
    for row in candidates:
        key=normalize_url(row['posting_url']) or '|'.join(normalize_text(row[k]) for k in ('company','title','location'))
        if key in seen:continue
        seen.add(key);ranked.append(row)
    new_strong=[row for row in ranked if during(verifications.get(row['id'],{}).get('last_checked_at'))]
    resumes=[]
    for row in snapshot.get('resumes',[]):
        if row.get('status')!='completed' or not during(row.get('completed_at'),local_stamp):continue
        job=jobs.get(row['job_id'],{});resumes.append(dict(id=row['id'],job_id=row['job_id'],company=job.get('company') or 'Not recorded',title=job.get('title') or 'Not recorded',completed_at=row['completed_at'],url=f'{BASE_URL}/jobs/{row["job_id"]}/resume/history'))
    queue=[]
    for row in snapshot.get('queue',[]):
        job=jobs.get(row.get('job_id'))
        if not job or job.get('dismissed_at') or row.get('state') not in ('queued','preparing','ready_for_review','approved','failed'):continue
        queue.append(dict(id=row['id'],state=row['state'],company=job.get('company'),title=job.get('title'),url=BASE_URL+'/application-queue'))
    # Reuse the weekly evidence/dedup rules; calendar-only facts have no implied clock time.
    activity=weekly.build_report(snapshot,day.isoformat(),day.isoformat(),generated_at)
    due=[]
    for job in jobs.values():
        if job.get('dismissed_at'):continue
        due_day=weekly.recorded_day(job.get('follow_up_date'))[0]
        if due_day and day.isoformat()<=due_day<=(day+timedelta(days=7)).isoformat():due.append(dict(job_id=job['id'],company=job.get('company'),title=job.get('title'),date=due_day,url=f'{BASE_URL}/jobs/{job["id"]}'))
    latest={}
    for row in snapshot.get('revisions',[]):
        if row['activity_id'] not in latest or row['revision']>latest[row['activity_id']]['revision']:latest[row['activity_id']]=row
    for row in latest.values():
        if row.get('voided') or not row.get('is_planned') or row.get('activity_type')!='follow_up':continue
        linked=jobs.get(row.get('job_id'),{})
        if linked.get('dismissed_at'):continue
        due_day=weekly.recorded_day(row.get('event_date'))[0]
        if due_day and day.isoformat()<=due_day<=(day+timedelta(days=7)).isoformat():
            due.append(dict(job_id=row.get('job_id'),company=row.get('company'),title=row.get('position'),date=due_day,url=BASE_URL+'/weekly-reports/activity/'+str(row['activity_id'])))
    unique_due={}
    for row in due:
        key=(row['job_id'] or (normalize_text(row.get('company')),normalize_text(row.get('title'))),row['date'])
        unique_due.setdefault(key,row)
    due=sorted(unique_due.values(),key=lambda row:row['date'])
    events=activity['events']
    health=list(health or [])
    failed_resumes=[row for row in snapshot.get('resumes',[]) if row.get('status')=='failed' and during(row.get('completed_at'),local_stamp)]
    if failed_resumes:health.append(dict(label='Resume generation records',status=str(len(failed_resumes))+' failed generation record(s) in the timestamped period; no completion inferred. Review local resume history.',checked_at=generated_at.isoformat()))
    discovered_keys={normalize_url(job.get('url')) or '|'.join(normalize_text(job.get(k) or '') for k in ('company','title','location')) for job in jobs.values() if during(job.get('created_at'))}
    summary=dict(new_jobs=len(discovered_keys),new_strong_matches=len(new_strong),resumes_prepared=len(resumes),applications_awaiting_review=sum(row['state'] in ('queued','ready_for_review','failed') for row in queue),applications_submitted=len(activity['applications']),employer_responses=activity['summary']['employer_responses_recorded'],interviews=activity['summary']['interviews_recorded'],completed_follow_ups=activity['summary']['follow_ups_recorded'],upcoming_follow_ups=len(due))
    return dict(day=day.isoformat(),generated_at=generated_at.isoformat(),start=start.isoformat(),end=end.isoformat(),recipient=RECIPIENT,subject="AI Job Search Report — "+day.isoformat(),summary=summary,top_jobs=ranked[:5],new_strong=new_strong,resumes=resumes,queue=queue,applications=activity['applications'],events=events,uncertain=activity['uncertain'],due=due,health=health or [],notice=weekly.NOTICE,date_note='Timestamped discovery, scoring and resume records cover the displayed 09:15-to-09:15 Eastern window (cut short if previewed early). Application/event totals use their recorded calendar date '+day.isoformat()+'; exact event times are not assumed. New strong assessments are newly dated checks, not proof a score first crossed the threshold. Late manual corrections require a new preview/version for that calendar date.',timestamp_note='Naive jobs/scoring/SQLite timestamps are interpreted as UTC per their writers; naive resume completion timestamps are Eastern per resume_history. Originals remain unchanged.',local_links_note='Local dashboard links work only on the computer running the agent. Posting availability has not been independently checked.',base_url=BASE_URL)


def health_status():
    result=[];checked=now().isoformat()
    for unit,label in [('ai-job-agent.service','7:00 AM job search'),('ai-job-agent-resumes.service','8:30 AM resume preparation')]:
        try:
            output=subprocess.run(['systemctl','--user','show',unit,'-p','ActiveState','-p','Result','-p','ExecMainStatus','-p','ExecMainStartTimestamp','-p','ExecMainExitTimestamp','-p','ExecCondition'],capture_output=True,text=True,timeout=5,check=True).stdout
            values=dict(line.split('=',1) for line in output.splitlines() if '=' in line)
            start=values.get('ExecMainStartTimestamp','');exit=values.get('ExecMainExitTimestamp','')
            current=now().astimezone(TZ).date().isoformat() in start
            if re.search(r'status=[1-9]\d*(?:\s|;|/|$)',values.get('ExecCondition','')):status='Skipped by service condition; no completed run established'
            elif values.get('ActiveState') in ('active','activating'):status='Incomplete/running; results are not final'
            elif not current:status='No run starting today established; stale or missing run metadata'
            elif values.get('Result')!='success' or values.get('ExecMainStatus')!='0':status='Failed/incomplete; systemd result '+values.get('Result','unknown')
            elif not exit or now().astimezone(TZ).date().isoformat() not in exit:status='Completion today not established; possibly skipped'
            else:status='Systemd recorded successful completion today; individual stage coverage not independently audited'
            result.append(dict(label=label,status=status,start=start or 'Unknown',finished=exit or 'Unknown',checked_at=checked))
        except (OSError,subprocess.SubprocessError):result.append(dict(label=label,status='Status unavailable; no success inferred',checked_at=checked))
    try:
        with urllib.request.urlopen('http://127.0.0.1:11434/api/tags',timeout=2) as response:
            data=json.loads(response.read(100000));assert isinstance(data.get('models'),list)
        status='Available at check time (read-only API check; no inference run)'
    except Exception:status='Unavailable or invalid response at check time'
    result.append(dict(label='Local Ollama',status=status,checked_at=checked));return result


def history(connection=None):
    def read(db):
        if not inspect(db).has_table('daily_email_reports'):return []
        return [dict(row) for row in db.execute(text('SELECT * FROM daily_email_reports ORDER BY id DESC LIMIT 30')).mappings()]
    if connection is not None:return read(connection.connection() if hasattr(connection,'get_bind') else connection)
    with engine.connect() as db:return read(db)


def render(report):
    env=Environment(loader=FileSystemLoader(ROOT/'app/templates'),autoescape=select_autoescape(['html','xml']))
    return env.get_template('daily_email_body.html').render(report=report),env.get_template('daily_email_body.txt').render(report=report)


def generate(day=None):
    migrate();report=build_report(read_snapshot(),day,health=health_status(),profile=(ROOT/'data/master_career_profile.md').read_text())
    html,plain=render(report);REPORT_DIR.mkdir(parents=True,exist_ok=True,mode=0o700)
    directory=REPORT_DIR/(report['day']+'_'+now().strftime('%Y%m%dT%H%M%S_%fZ')+'_'+uuid.uuid4().hex[:8]);directory.mkdir(mode=0o700)
    paths={}
    for format,content in [('html',html),('text',plain),('snapshot',json.dumps(report,ensure_ascii=False,indent=2))]:
        path=directory/('Cary_Daily_Email_'+report['day']+{'html':'.html','text':'.txt','snapshot':'.json'}[format]);path.write_text(content);path.chmod(0o600);paths[format]=path
    with engine.begin() as db:
        params=dict(day=report['day'],stamp=report['generated_at'])
        for format,path in paths.items():params[format]=str(path.resolve());params[format+'_hash']=sha(path.read_bytes())
        result=db.execute(text('''INSERT INTO daily_email_reports(report_day,generated_at,html_path,text_path,snapshot_path,html_sha256,text_sha256,snapshot_sha256)
            VALUES(:day,:stamp,:html,:text,:snapshot,:html_hash,:text_hash,:snapshot_hash)'''),params)
        return result.lastrowid


def artifact(id,format):
    if format not in ('html','text','snapshot'):raise ValueError('Unsupported report format')
    with engine.connect() as db:row=db.execute(text('SELECT * FROM daily_email_reports WHERE id=:id'),{'id':id}).mappings().first()
    if not row:raise ValueError('Report not found')
    path=Path(row[format+'_path']).resolve()
    if not path.is_relative_to(REPORT_DIR.resolve()) or not path.is_file() or sha(path.read_bytes())!=row[format+'_sha256']:raise ValueError('Stored report missing or checksum changed')
    return path
