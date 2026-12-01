"""Explicit, read-only public form diagnostic. Never loads candidate data.

Does not change browser security rules, follow authentication links,
record field values, prepare applications, or initiate submission.
"""
import json
from datetime import datetime,timezone
from pathlib import Path
from sqlalchemy import select
from app.database import SessionLocal
from app.models import Job
from app.application_browser.compatibility import inspect_public
from app.controlled_submission import LIVE_RELEASE_AUTHORIZATION

OUTPUT=Path(__file__).resolve().parents[1]/'data/application_readiness/public_form_pilot_diagnostic_latest.json'
DEFAULT_IDS=(71,104,75)

def simplify(job,result):
    reasons=result.get('blocked_reasons') or []
    return {
      'job_id':job.id,'company':job.company,'title':job.title,'public_posting_url':job.url,
      'platform':result.get('platform'),'form_reliably_identified':bool(result.get('reliable_form')),
      'observed_required_semantics':result.get('required_information') or [],
      'resume_control_count':result.get('resume_controls',0),
      'submit_control_count':result.get('submission_controls',0),
      'partial_inspection':bool(result.get('partial')),
      'blocked_request_count':result.get('blocked_requests',0),
      'blocked_request_reasons':reasons,
      'inspection_error':result.get('error'),
      'manual_review_needed':not bool(result.get('reliable_form')) or bool(result.get('partial')),
      'candidate_data_loaded':False,'submission_attempted':False
    }

def build(jobs,inspector=inspect_public):
    return {
       'checked_at':datetime.now(timezone.utc).isoformat(),
       'scope':'Explicit read-only public ATS form diagnostics',
       'live_submission_locked':LIVE_RELEASE_AUTHORIZATION is None,
       'browser_policy_unchanged':True,
       'candidate_answer_values_included':False,
       'submissions_attempted':False,
       'jobs':[simplify(job,inspector(job.url)) for job in jobs]
    }

def run(ids=DEFAULT_IDS,output=OUTPUT,db_factory=SessionLocal,inspector=inspect_public):
    with db_factory() as db:
        jobs=[db.get(Job,id) for id in ids]
    if any(job is None for job in jobs):raise ValueError('Unknown pilot job ID')
    result=build(jobs,inspector)
    target=Path(output);target.parent.mkdir(parents=True,exist_ok=True)
    temp=target.with_suffix(target.suffix+'.tmp')
    temp.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
    temp.replace(target)
    print('Public form diagnostic:',len(jobs),'read-only pages; no application submissions.')
    return result

if __name__=='__main__':run()
