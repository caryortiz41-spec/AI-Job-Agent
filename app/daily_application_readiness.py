"""Daily local-only application readiness triage, strictly not employer submission.

The report contains statuses and task links, never saved personal answer values.
It neither mutates application state nor bypasses approval or salary gates.
"""
import json
import re
from datetime import datetime,timezone
from pathlib import Path
from sqlalchemy import inspect,text
from app.database import engine
from app.application_pipeline_preflight import contact_answer_health
from app.application_autonomy import settings
from app.controlled_submission import LIVE_RELEASE_AUTHORIZATION

ROOT=Path(__file__).resolve().parents[1]
OUTPUT=ROOT/'data/application_readiness/daily_latest.json'


def snapshot(*,db_engine=engine,contacts=None,config=None,release=None):
    if contacts is None:contacts=contact_answer_health()
    if config is None:config=settings()
    # No caller can override the actual production lock to claim open submission.
    if release is None:release=LIVE_RELEASE_AUTHORIZATION
    out={'checked_at':datetime.now(timezone.utc).isoformat(),
         'mode':'local_preparation_only',
         'live_employer_submissions_locked':release is None,
         'compatibility_enabled':bool(config.get('compatibility_enabled')),
         'preparation_enabled':bool(config.get('preparation_enabled')),
         'cover_letters_enabled':bool(config.get('cover_letters_enabled')),
         'contacts':[{'field':x['key'],'status':x['status']} for x in contacts
                     if x.get('key') in ('email','phone','linkedin')],
         'queue':[], 'application_attention':[], 'verified_high_match_count':0,
         'preliminary_review_count':0,'preliminary_review_shortlist':[],
         'first_evaluation_count':0,'first_evaluation_shortlist':[],
         'actions':[],
         'notes':'Read-only local report; a high match score or prepared resume is not an employer submission.'}
    with db_engine.connect() as db:
        if inspect(db).has_table('application_queue'):
            out['queue']=[{'job_id':r['job_id'],'state':r['state'],'review_url':'/application-queue'}
                 for r in db.execute(text("SELECT job_id,state FROM application_queue WHERE state IN ('queued','preparing','ready_for_review','approved','failed') ORDER BY id DESC LIMIT 10")).mappings()]
        if inspect(db).has_table('browser_applications'):
            out['application_attention']=[{'application_id':r['id'],'job_id':r['job_id'],'state':r['state'],'review_url':'/automatic-applications/questions/attention'}
                 for r in db.execute(text("SELECT id,job_id,state FROM browser_applications WHERE state IN ('Awaiting User Information','Awaiting Authentication','Manual Application Required','Failed') ORDER BY updated_at DESC,id DESC LIMIT 10")).mappings()]
        if inspect(db).has_table('match_verifications') and inspect(db).has_table('jobs'):
            out['verified_high_match_count']=db.execute(text("SELECT count(*) FROM match_verifications v JOIN jobs j ON j.id=v.job_id WHERE v.status='verified' AND j.match_score>=85 AND j.dismissed_at IS NULL AND j.status IN ('New','Interested') AND v.attempted_score=j.match_score")).scalar() or 0
            # Preliminary model scores do not establish qualification or permission to apply.
            candidate_clause="FROM match_verifications v JOIN jobs j ON j.id=v.job_id WHERE v.status='needs_review' AND v.attempted_score IS NOT NULL AND j.dismissed_at IS NULL AND j.status IN ('New','Interested')"
            out['preliminary_review_count']=db.execute(text('SELECT count(*) '+candidate_clause)).scalar() or 0
            shortlist=db.execute(text('SELECT j.id AS job_id,j.title,j.company,j.location,v.attempted_score,j.salary_min '+candidate_clause+' ORDER BY v.attempted_score DESC,j.id DESC LIMIT 10')).mappings().all()
            out['preliminary_review_shortlist']=[{'job_id':r['job_id'],'title':r['title'],
                'company':r['company'],'location':r['location'],
                'preliminary_score':r['attempted_score'],'salary_min':r['salary_min'],
                'review_url':'/jobs/'+str(r['job_id'])} for r in shortlist]
        if (inspect(db).has_table('jobs') and inspect(db).has_table('match_verifications')
                and {'description','category','salary_min','dismissed_at','status'} <= {c['name'] for c in inspect(db).get_columns('jobs')}
                and {'job_id','attempts'} <= {c['name'] for c in inspect(db).get_columns('match_verifications')}):
            # Distinguish never-evaluated postings from previous failed or review-only attempts.
            selection="FROM jobs j LEFT JOIN match_verifications v ON v.job_id=j.id WHERE j.match_score IS NULL AND j.dismissed_at IS NULL AND j.status IN ('New','Interested') AND (v.job_id IS NULL OR v.attempts=0) AND length(trim(coalesce(j.description,'')))>=150"
            out['first_evaluation_count']=db.execute(text('SELECT count(*) '+selection)).scalar() or 0
            from app.job_classifier import classify
            from app.application_queue import TARGET_CATEGORIES
            listings=db.execute(text('SELECT j.id,j.title,j.company,j.location,j.category,j.description,j.salary_min '+selection+' ORDER BY j.id DESC LIMIT 250')).mappings()
            pending=[]
            for row in listings:
                category=row['category'] or classify(row['title'],row['description'])
                if category not in TARGET_CATEGORIES:continue
                location=row['location'] or ''
                local=bool(re.search(r'\b(?:Charleston|North Charleston|Mount Pleasant|South Carolina)\b',location,re.I))
                priority=0 if category in ('IT Management','Healthcare IT','Technical Program Management','IT Service Delivery') else 1
                pending.append((0 if local else 1,priority,-row['id'],{
                    'job_id':row['id'],'title':row['title'],'company':row['company'],
                    'location':location,'category':category,'salary_min':row['salary_min'],
                    'review_url':'/jobs/'+str(row['id'])}))
            pending.sort(key=lambda r:r[:3])
            out['first_evaluation_shortlist']=[item[3] for item in pending[:10]]
    for field in out['contacts']:
        if field['status'] not in ('Current saved answer','Confirmed in profile'):
            out['actions'].append({'type':'reconfirm_contact','field':field['field'],
                 'message':'Confirm this contact field using the local answer review form.',
                 'url':'/automatic-applications/contact-confirmations#confirm-'+field['field']})
    if out['application_attention']:
        out['actions'].append({'type':'review_questions','count':len(out['application_attention']),
                'message':'Review pending application questions or authentication issues.',
                'url':'/automatic-applications/questions/attention'})
    if any(r['state']=='ready_for_review' for r in out['queue']):
        out['actions'].append({'type':'review_prepared_packet','message':'Review completed local application packets; approval is separate from submission.',
                'url':'/application-queue'})
    if out['first_evaluation_count']:
        out['actions'].append({'type':'first_match_evaluation','count':out['first_evaluation_count'],
           'message':'Review new jobs awaiting their first automated career match assessment; no qualifications or salary are assumed.',
           'url':'/application-readiness-report#awaiting-first-evaluation'})
    if out['preliminary_review_count']:
        out['actions'].append({'type':'review_preliminary_matches',
            'count':out['preliminary_review_count'],
            'message':'Review preliminary AI assessments and career evidence; scores are not verified application approvals.',
            'url':'/preliminary-matches'})
    if not out['live_employer_submissions_locked']:
        out['actions'].append({'type':'release_review','message':'A specific release is configured; inspect the exact posting and package before any action.',
                'url':'/controlled-submissions'})
    return out


def run(*,output=OUTPUT,**kwargs):
    result=snapshot(**kwargs)
    path=Path(output);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(path.name+'.tmp')
    temporary.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    temporary.replace(path)
    print(f"Local application readiness: {len(result['actions'])} review actions; {len(result['queue'])} queue entries; {len(result['application_attention'])} attention entries; submission {'locked' if result['live_employer_submissions_locked'] else 'requires specific authorization'}. No applications sent.",flush=True)
    return result

if __name__=='__main__':run()
