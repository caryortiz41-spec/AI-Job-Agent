"""Read-only supervised application pilot selection report.

Does not perform browser navigation, mutate the job database, prepare pilot
packages, expose candidate answers, or authorize employer submissions.
"""
import json
from datetime import datetime,timezone
from pathlib import Path
from sqlalchemy import select
from app.database import engine
from app.application_readiness import assess_job
from app.controlled_submission import LIVE_RELEASE_AUTHORIZATION

ROOT=Path(__file__).resolve().parents[1]
OUTPUT=ROOT/'data/application_readiness/submission_pilot_preflight_latest.json'
DEFAULT_JOB_IDS=(71,104,75)

def diagnostic(db,job_id):
    status=assess_job(db,job_id)
    duplicated=status['duplicate_warnings']
    findings=status.get('technical_findings') or []
    return {
        'job_id':job_id,'company':status['company'],'title':status['title'],
        'posting_url':status['posting_url'],'platform':status['platform'],
        'readiness_status':status['status'],
        'resume_ready':not bool(status['missing_documents']),
        'missing_documents':status['missing_documents'],
        'blockers':status['blockers'],
        'technical_findings':findings,
        'existing_local_records':duplicated['local_records'],
        'external_application_history_confirmed':duplicated['external_history_checked'],
        'manual_next_steps':(
            ['Verify any prior submission and existing manual application records']
            if duplicated['local_records'] or not duplicated['external_history_checked'] else []
        )+(['Reinspect the public form, only by supported read-only methods']
           if status['platform'] not in ('Greenhouse','Lever') or
           any('form' in str(x).lower() or 'compatibility' in str(x).lower()
               for x in status['blockers']) else []),
        'submission_authorized':False,
    }

def run(job_ids=DEFAULT_JOB_IDS,output=OUTPUT,db_engine=engine):
    with db_engine.connect() as db:
        rows=[diagnostic(db,i) for i in job_ids]
    result={'generated_at':datetime.now(timezone.utc).isoformat(),
            'mode':'supervised_pilot_diagnostics_only',
            'live_release_locked':LIVE_RELEASE_AUTHORIZATION is None,
            'candidate_answer_values_included':False,
            'submissions_attempted':False,
            'jobs':rows}
    target=Path(output);target.parent.mkdir(parents=True,exist_ok=True)
    temporary=target.with_suffix(target.suffix+'.tmp')
    temporary.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
    temporary.replace(target)
    print('Supervised pilot preflight: '+str(len(rows))+' postings reviewed, no submissions.')
    return result

if __name__=='__main__':run()
