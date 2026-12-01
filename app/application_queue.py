"""Supervised preparation. No employer HTTP calls, browser automation or submissions."""
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
import hashlib
import json
import math
import re
import threading

from sqlalchemy import Column,Integer,String,Text,ForeignKey,CheckConstraint,inspect,select,text
from sqlalchemy.orm import DeclarativeBase
from app.database import engine,SessionLocal
from app.models import Job
from app.backups import backup_database
from app.application_duplicates import normalize_url,normalize_text,compare_jobs
from app.application_links import https_application_url
from app.application_eligibility import load_rules
from app.location_eligibility import evaluate_location
from app.job_classifier import classify
from app.ai_matcher import RESUME_PATH
from app.workload_lock import exclusive_lock

STATES=('queued','preparing','ready_for_review','approved','externally_submitted','skipped','failed')
ACTIVE_HISTORY=('pending','processing','submitted','uncertain')
TARGET_CATEGORIES={'IT Management','IT Service Delivery','Technology Procurement & Vendor Management','Healthcare IT',
                   'Technical Program Management','Infrastructure & Systems','Enterprise Applications',
                   'Technology Sales & Solutions','Customer Success & Technical Account Management','IT Training & Enablement','IT Support'}
ROOT=Path(__file__).resolve().parent.parent

class QueueBase(DeclarativeBase):pass

class QueueEntry(QueueBase):
    __tablename__='application_queue'
    id=Column(Integer,primary_key=True)
    job_id=Column(Integer,ForeignKey(Job.id),nullable=False,unique=True)
    application_key=Column(String,unique=True)
    role_key=Column(String,unique=True)
    state=Column(String,nullable=False,default='queued')
    source=Column(String,nullable=False,default='manual')
    created_at=Column(String,nullable=False)
    updated_at=Column(String,nullable=False)
    preparation_approved_at=Column(String)
    approved_at=Column(String)
    submitted_at=Column(String)
    lease_until=Column(String)
    resume_record_id=Column(Integer)
    application_history_id=Column(Integer,unique=True)
    packet_json=Column(Text)
    profile_sha256=Column(String)
    job_sha256=Column(String)
    markdown_sha256=Column(String)
    pdf_sha256=Column(String)
    error=Column(String)
    __table_args__=(CheckConstraint('state IN ('+','.join(repr(s) for s in STATES)+')'),)

class QueueEvent(QueueBase):
    __tablename__='application_queue_events'
    id=Column(Integer,primary_key=True)
    queue_id=Column(Integer,ForeignKey(QueueEntry.id),nullable=False)
    from_state=Column(String)
    to_state=Column(String,nullable=False)
    action=Column(String,nullable=False)
    occurred_at=Column(String,nullable=False)

class QueueMigration(QueueBase):
    __tablename__='application_queue_migrations'
    version=Column(Integer,primary_key=True)
    applied_at=Column(String,nullable=False)


def now():return datetime.now(timezone.utc).isoformat()
def digest(data):return hashlib.sha256(data).hexdigest()
def job_digest(job):
    return digest(json.dumps({k:getattr(job,k) for k in ('title','company','description','url','location','salary_min','salary_max','match_score')},sort_keys=True).encode())


def migrate(target_engine=None):
    target=target_engine or engine
    if inspect(target).has_table('application_queue_migrations'):
        with target.connect() as db:
            if db.execute(text('SELECT version FROM application_queue_migrations WHERE version=1')).scalar()==1:return False
        raise ValueError('Application queue schema requires migration review')
    backup_database()
    with target.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        QueueBase.metadata.create_all(db)
        db.execute(QueueMigration.__table__.insert().values(version=1,applied_at=now()))
    return True


def table_exists(db,name):return inspect(db.get_bind()).has_table(name)

def assessment(db,job):
    row=None
    if table_exists(db,'match_verifications'):
        row=db.execute(text('SELECT status,attempted_score FROM match_verifications WHERE job_id=:id'),{'id':job.id}).mappings().first()
    verified=bool(row and row['status']=='verified' and job.match_score is not None and row['attempted_score']==job.match_score)
    return {'verified':verified,'status':row['status'] if row else 'legacy_or_unassessed',
            'preliminary_score':row['attempted_score'] if row else None,
            'explanation':'Verified assessment record' if verified else 'Career evidence/relevance and score require human review; a saved score is not proof of verification.'}


def preference_warnings(db,job):
    rules=load_rules();warnings=[]
    if job.dismissed_at:warnings.append("Job is Not Interested; restore it before queue preparation.")
    if not assessment(db,job)['verified']:warnings.append('Match is not verified; review requirements and source evidence yourself.')
    if (job.status or '').lower() not in ('new','interested'):warnings.append('Job is no longer marked open for consideration.')
    if job.match_score is None or not math.isfinite(job.match_score) or not 0<=job.match_score<=100 or job.match_score<rules['minimum_match_score']:warnings.append('No match score meeting the configured minimum is established.')
    if job.salary_min is None:warnings.append('Compensation floor is unknown; confirm it meets your requirements.')
    elif job.salary_min<rules['minimum_annual_salary']:warnings.append('Compensation range starts below your configured minimum.')
    if job.salary_max is not None and job.salary_max<rules['minimum_annual_salary']:warnings.append('Stated salary is below your configured minimum.')
    if job.salary_min is not None and job.salary_max is not None and job.salary_min>job.salary_max:warnings.append('Stated salary range is inconsistent.')
    if table_exists(db,'application_approvals') and db.execute(text("SELECT decision FROM application_approvals WHERE job_id=:id"),{'id':job.id}).scalar()=='rejected':warnings.append('A previous application review rejected this job.')
    if table_exists(db,'application_exception_approvals') and db.execute(text("SELECT COUNT(*) FROM application_exception_approvals WHERE job_id=:id AND decision='rejected'"),{'id':job.id}).scalar():warnings.append('A previous exception review rejected this job.')
    if evaluate_location(job.location)[0]!='eligible':warnings.append('US work location/remote eligibility requires review.')
    if classify(job.title,job.description) not in TARGET_CATEGORIES:warnings.append('Role is outside the core documented target categories.')
    if not job.description or len(job.description.strip())<150:warnings.append('Job description is insufficient for accurate preparation.')
    if not https_application_url(job.url):warnings.append('A valid HTTPS employer application link is missing.')
    return warnings


def identity_keys(job):
    url=normalize_url(https_application_url(job.url)) or None
    values=[normalize_text(getattr(job,k)) for k in ('company','title','location')]
    role=digest('|'.join(values).encode()) if all(values) else None
    return url,role


def job_info(job):return {k:getattr(job,k) for k in ('id','url','company','title','location')}

def duplicate_reason(db,job,exclude_id=None):
    url,role=identity_keys(job)
    if table_exists(db,'application_queue'):
        for entry in db.scalars(select(QueueEntry)).all():
            if entry.id==exclude_id:continue
            if entry.job_id==job.id or (url and entry.application_key==url) or (role and entry.role_key==role):
                return 'This opportunity already has a queue entry.'
    ids=set()
    if table_exists(db,'application_history'):
        columns={column['name'] for column in inspect(db.get_bind()).get_columns('application_history')}
        if url and 'application_url' in columns:
            submitted_urls=db.execute(text("SELECT application_url FROM application_history WHERE lower(status) IN ('pending','processing','submitted','uncertain')")).scalars()
            if any(normalize_url(value)==url for value in submitted_urls):return 'This application URL already exists in application history.'
        ids=set(db.execute(text("SELECT job_id FROM application_history WHERE lower(status) IN ('pending','processing','submitted','uncertain')")).scalars())
    for existing in db.scalars(select(Job)).all():
        tracked=(existing.status or '').lower() in ('applied','interviewing','offer','offer received') or existing.id in ids
        if tracked and compare_jobs(job_info(job),job_info(existing))[0] in ('same','duplicate','needs_review'):
            return 'An application for this opportunity is already submitted or in progress.'
    return None


def event(db,entry,old,action):
    entry.updated_at=now()
    db.add(QueueEvent(queue_id=entry.id,from_state=old,to_state=entry.state,action=action,occurred_at=entry.updated_at))


def enqueue(job_id,automatic=False):
    backup_database()
    with SessionLocal() as db:
        db.execute(text('BEGIN IMMEDIATE'))
        job=db.get(Job,job_id)
        if job is None:raise ValueError('Job not found')
        if job.dismissed_at:raise ValueError('Job is Not Interested; restore it before adding to the queue')
        existing=db.scalar(select(QueueEntry).where(QueueEntry.job_id==job_id))
        if existing:return existing.id
        reason=duplicate_reason(db,job)
        if reason:raise ValueError(reason)
        if automatic and preference_warnings(db,job):raise ValueError('Opportunity does not meet conservative automatic intake criteria')
        url,role=identity_keys(job);stamp=now()
        entry=QueueEntry(job_id=job_id,application_key=url,role_key=role,source='automatic' if automatic else 'manual',state='queued',created_at=stamp,updated_at=stamp)
        db.add(entry);db.flush();event(db,entry,None,'automatically_queued' if automatic else 'manually_queued');db.commit();return entry.id


def auto_enqueue(limit=10):
    with SessionLocal() as db:
        candidates=[]
        for job in db.scalars(select(Job).where(Job.match_score.is_not(None),Job.dismissed_at.is_(None))).all():
            if (job.status or '').lower() not in ('new','interested'):continue
            if preference_warnings(db,job) or duplicate_reason(db,job):continue
            candidates.append((job.id,job.match_score,job.salary_min or 0))
    candidates.sort(key=lambda item:(-item[1],-int(item[2]>=100000),-item[2],-item[0]))
    count=0
    for job_id,_,_ in candidates[:limit]:
        try:enqueue(job_id,automatic=True);count+=1
        except ValueError:continue
    return count


def rows(db=None,limit=20):
    if db is None:
        with SessionLocal() as own:return rows(own,limit)
    if not table_exists(db,'application_queue'):return []
    result=[]
    for entry in db.scalars(select(QueueEntry).order_by(QueueEntry.id.desc()).limit(limit)).all():
        job=db.get(Job,entry.job_id)
        if job and not job.dismissed_at:result.append({'id':entry.id,'job_id':job.id,'company':job.company,'title':job.title,'location':job.location,
                              'salary_min':job.salary_min,'salary_max':job.salary_max,'score':job.match_score,
                              'state':entry.state,'assessment':assessment(db,job),
                              'authorized':bool(entry.preparation_approved_at)})
    return result


def get_resume(db,entry):
    if not entry.resume_record_id:return None
    row=db.execute(text("SELECT id,job_id,markdown_path,pdf_path,status FROM resume_history WHERE id=:id AND job_id=:job"),{'id':entry.resume_record_id,'job':entry.job_id}).mappings().first()
    return dict(row) if row else None


def material_problems(db,entry,job):
    problems=[];resume=get_resume(db,entry)
    if not resume or resume['status']!='completed':return ['A completed associated resume is missing.']
    if not entry.packet_json:problems.append('Prepared application summary is missing.')
    if not RESUME_PATH.is_file() or digest(RESUME_PATH.read_bytes())!=entry.profile_sha256:problems.append('Career profile changed; prepare and review again.')
    if job_digest(job)!=entry.job_sha256:problems.append('Opportunity details or score changed; prepare and review again.')
    for field,column in (('markdown_path','markdown_sha256'),('pdf_path','pdf_sha256')):
        path=Path(resume[field] or '')
        if not path.is_file() or digest(path.read_bytes())!=getattr(entry,column):problems.append('Associated resume changed or is missing; prepare again.')
    return problems


def details(queue_id):
    with SessionLocal() as db:
        entry=db.get(QueueEntry,queue_id)
        if not entry:raise ValueError('Queue entry not found')
        job=db.get(Job,entry.job_id)
        return {'entry':{column.name:getattr(entry,column.name) for column in QueueEntry.__table__.columns},
                'job':{column.name:getattr(job,column.name) for column in Job.__table__.columns},
                'warnings':preference_warnings(db,job),'assessment':assessment(db,job),
                'packet':json.loads(entry.packet_json) if entry.packet_json else None,
                'problems':material_problems(db,entry,job) if entry.state in ('ready_for_review','approved') else [],
                'duplicate':duplicate_reason(db,job,entry.id),'application_url':https_application_url(job.url),
                'resume':get_resume(db,entry),
                'events':[{'action':item.action,'from_state':item.from_state,'to_state':item.to_state,'occurred_at':item.occurred_at} for item in db.scalars(select(QueueEvent).where(QueueEvent.queue_id==entry.id).order_by(QueueEvent.id)).all()]}


def change(queue_id,action,confirmed=False):
    if not confirmed:raise ValueError('Explicit confirmation is required')
    backup_database()
    with SessionLocal() as db:
        db.execute(text('BEGIN IMMEDIATE'))
        entry=db.get(QueueEntry,queue_id)
        if not entry:raise ValueError('Queue entry not found')
        old=entry.state;job=db.get(Job,entry.job_id)
        if job.dismissed_at:raise ValueError('Job is Not Interested; restore it before queue actions')
        if action=='mark_submitted' and old=='externally_submitted':return
        if old=='externally_submitted':raise ValueError('Submission records cannot be undone through queue actions')
        if action=='skip':entry.state='skipped';entry.approved_at=None
        elif action=='requeue':
            if old not in ('skipped','failed'):raise ValueError('Only skipped or failed entries can be requeued')
            entry.state='queued';entry.preparation_approved_at=None;entry.approved_at=None;entry.error=None
        elif action=='approve_preparation':
            if old not in ('queued','failed','ready_for_review','approved'):raise ValueError('Entry cannot be prepared in its current state')
            if duplicate_reason(db,job,entry.id):raise ValueError('An application already exists or is in progress')
            if (job.status or '').lower() not in ('new','interested'):raise ValueError('Job is no longer open for consideration')
            if any('previous' in warning.lower() and 'rejected' in warning.lower() for warning in preference_warnings(db,job)):raise ValueError('Resolve the previous rejected review before preparation')
            if not job.description or len(job.description.strip())<150:raise ValueError('Sufficient job description is required')
            entry.state='queued';entry.preparation_approved_at=now();entry.approved_at=None;entry.error=None
            entry.packet_json=None;entry.resume_record_id=None
        elif action in ('approve','mark_submitted'):
            required='ready_for_review' if action=='approve' else 'approved'
            if old!=required:raise ValueError('Required review/approval state has not been reached')
            if not https_application_url(job.url):raise ValueError('A valid HTTPS employer link is required')
            problems=material_problems(db,entry,job)
            if problems:raise ValueError('Prepared materials are stale or incomplete; prepare and review again')
            if duplicate_reason(db,job,entry.id):raise ValueError('An application already exists or is in progress')
            if action=='approve':entry.state='approved';entry.approved_at=now()
            else:
                stamp=now();resume=get_resume(db,entry)
                result=db.execute(text("""INSERT INTO application_history(job_id,company,application_url,status,resume_path,confirmation,submitted_at)
                    VALUES(:job,:company,:url,'submitted',:resume,'User explicitly confirmed manual external submission',:stamp)"""),
                    {'job':job.id,'company':job.company,'url':job.url,'resume':resume['pdf_path'],'stamp':stamp})
                entry.application_history_id=result.lastrowid;entry.state='externally_submitted';entry.submitted_at=stamp
                job.status='Applied'
                if not job.applied_date:job.applied_date=date.today().isoformat()
        else:raise ValueError('Unknown queue action')
        event(db,entry,old,action);db.commit()


def build_packet(profile,markdown,description=""):
    from app.resume_source import parse_profile,clean_text,profile_review_notes
    source=parse_profile(profile);normalized=clean_text(markdown)
    selected=[{'evidence_id':key,'text':item['text'],'scope':item['scope'],'kind':item['kind']} for key,item in source['facts'].items() if item['text'] in normalized]
    roles={item['id']:item for item in source['roles']}
    def answer(items):
        return [{'evidence_id':item['evidence_id'],'source_text':item['text'],
                 'employer':roles[item['scope']]['employer'] if item['scope'] in roles else (item['scope']+' — in progress, AI-assisted' if item['kind']=='project' else 'General documented experience')} for item in items]
    keywords=set(re.findall(r'[a-z]{4,}',description.lower()))-{'with','from','have','will','your','that','this','their','team','experience'}
    def relevance(item):return -len(keywords & set(re.findall(r'[a-z]{4,}',item['text'].lower())))
    relevant=sorted((item for item in selected if item['scope'] in roles),key=relevance)[:4]
    technical=sorted((item for item in selected if item['kind'] in ('qualification','project')),key=relevance)[:4]
    return {'summary':answer(relevant),'profile_review_notes':profile_review_notes(profile,source),
            'draft_responses':[{'question':'Describe your relevant professional experience.','facts':answer(relevant)},
                               {'question':'Which additional technical qualifications are relevant?','facts':answer(technical)}],
            'manual_questions':['Which email address and telephone number should this application use?',
                                'What compensation would you accept?','Are you authorized to work here, and will you require sponsorship?',
                                'Will you relocate or commit to the stated work location and schedule?',
                                'What is your availability or start date?',
                                'Which employer-specific requirements or mandatory questions still need your confirmation?',
                                'How will you answer background, legal, disability, veteran-status and other disclosures?'],
            'notice':'Source excerpts are drafts for your review, not verified hiring fit. Personal/legal questions are intentionally unanswered; complete them yourself on the employer page.'}


def prepare_authorized(limit=1):
    """Called by the existing 8:30 runner or an explicitly authorized UI action."""
    from app import resume_tasks
    if not 1<=limit<=10:raise ValueError('Preparation limit must be between 1 and 10')
    result={'processed':0,'failed':0,'skipped':False}
    with exclusive_lock('application_queue_worker.lock') as acquired:
        if not acquired:return dict(result,skipped=True)
        with exclusive_lock('ollama_workload.lock') as available:
            if not available:return dict(result,skipped=True)
        # Recover interrupted preparations without authorizing retries automatically.
        backup_database()
        with SessionLocal() as db:
            for entry in db.scalars(select(QueueEntry).where(QueueEntry.state=='preparing',QueueEntry.lease_until<now())).all():
                old=entry.state;entry.state='failed';entry.error='Preparation was interrupted; review and approve a retry.';event(db,entry,old,'interrupted')
            db.commit()
        for _ in range(limit):
            with SessionLocal() as db:
                db.execute(text('BEGIN IMMEDIATE'))
                choices=db.scalars(select(QueueEntry).join(Job,Job.id==QueueEntry.job_id).where(QueueEntry.state=='queued',QueueEntry.preparation_approved_at.is_not(None),Job.dismissed_at.is_(None))).all()
                def priority(item):
                    candidate=db.get(Job,item.job_id);score=candidate.match_score or 0
                    return (not assessment(db,candidate)['verified'],-score if math.isfinite(score) else 0,item.id)
                choices.sort(key=priority)
                entry=choices[0] if choices else None
                if not entry:break
                job=db.get(Job,entry.job_id)
                if duplicate_reason(db,job,entry.id):
                    entry.state='failed';entry.error='Application already tracked; review duplicate.';event(db,entry,'queued','duplicate_blocked');db.commit();result['failed']+=1;continue
                entry.state='preparing';entry.lease_until=(datetime.now(timezone.utc)+timedelta(minutes=30)).isoformat();event(db,entry,'queued','preparation_started')
                queue_id=entry.id;job_id=entry.job_id;fingerprint=job_digest(job);description=job.description;revision=job.dismissal_revision
                profile=RESUME_PATH.read_text(encoding='utf-8');profile_hash=digest(profile.encode())
                before=db.execute(text('SELECT COALESCE(MAX(id),0) FROM resume_history WHERE job_id=:id'),{'id':job_id}).scalar()
                db.commit()
            result['processed']+=1
            try:
                resume_tasks._generate(job_id)
                with SessionLocal() as db:
                    from app.job_dismissal import begin_write
                    begin_write(db)
                    entry=db.get(QueueEntry,queue_id);job=db.get(Job,job_id)
                    if entry.state!='preparing':continue
                    if job.dismissed_at or job.dismissal_revision!=revision:
                        entry.state='skipped';entry.preparation_approved_at=None;entry.approved_at=None;entry.lease_until=None
                        entry.error='Dismissal state changed; restore and approve fresh preparation.'
                        event(db,entry,'preparing','job_dismissed');db.commit();continue
                    row=db.execute(text("SELECT id,markdown_path,pdf_path FROM resume_history WHERE job_id=:id AND id>:before AND status='completed' ORDER BY id DESC LIMIT 1"),{'id':job_id,'before':before}).mappings().first()
                    if not row:raise ValueError('New source-grounded resume was not completed')
                    markdown=Path(row['markdown_path']);pdf=Path(row['pdf_path']);packet=build_packet(profile,markdown.read_text(),description)
                    entry=db.get(QueueEntry,queue_id);job=db.get(Job,job_id)
                    if entry.state!='preparing':continue  # Skip/cancel wins over a finishing worker.
                    if job.dismissed_at or job.dismissal_revision!=revision or fingerprint!=job_digest(job) or profile_hash!=digest(RESUME_PATH.read_bytes()):raise ValueError('Source changed during preparation')
                    entry.resume_record_id=row['id'];entry.profile_sha256=profile_hash;entry.job_sha256=fingerprint
                    entry.markdown_sha256=digest(markdown.read_bytes());entry.pdf_sha256=digest(pdf.read_bytes());entry.packet_json=json.dumps(packet,ensure_ascii=False)
                    entry.state='ready_for_review';entry.lease_until=None;entry.error=None;event(db,entry,'preparing','preparation_completed');db.commit()
            except Exception:
                result['failed']+=1
                with SessionLocal() as db:
                    entry=db.get(QueueEntry,queue_id)
                    if entry.state=='preparing':
                        entry.state='failed';entry.lease_until=None;entry.error='Preparation failed. Review resume history, then approve a retry.';event(db,entry,'preparing','preparation_failed');db.commit()
                print(f'Application queue #{queue_id}: preparation failed (no employer contact).',flush=True)
    return result


def kick_preparation():
    def worker():
        try:prepare_authorized(1)
        except Exception:print('Application queue worker could not run; retry later.',flush=True)
    threading.Thread(target=worker,daemon=True).start()
