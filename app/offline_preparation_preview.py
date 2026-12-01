"""Read-only reviewed-package preview; no candidate values or employer contact.

Checks the currently selected resume's PDF validity and exact content hash,
plus required field availability. Does not imply external-history confirmation,
application approval, or successful JavaScript submission.
"""
import hashlib
from pathlib import Path
from sqlalchemy import inspect,text
from app.database import engine
from app.controlled_submission import package
from app.supervised_pilot_checklist import summarize_package
from app.application_pipeline_preflight import contact_answer_health
from app.application_readiness import _valid_pdf,ROOT
from app.supervised_offline_prepare import blockers

def assess(job_id=71,target=engine,contact_statuses=None):
    contacts=contact_statuses if contact_statuses is not None else contact_answer_health()
    with target.connect() as db:
        if not inspect(db).has_table('jobs'):raise ValueError('Jobs table unavailable')
        record=db.execute(text('SELECT id,url,company,title FROM jobs WHERE id=:id'),{'id':job_id}).mappings().first()
        if record is None:raise ValueError('Saved job unavailable')
        pkg=package(db,job_id)
        checklist=summarize_package(job_id,pkg,contacts)
    docs=[]
    for name,item in sorted((pkg.get('documents') or {}).items()):
        name=str(name)
        file=Path(item.get('path') or '')
        expected=item.get('sha256') or ''
        verified=(len(expected)==64 and _valid_pdf(file,ROOT/'resumes') and
                  hashlib.sha256(file.read_bytes()).hexdigest()==expected)
        docs.append({'kind':name,'integrity_verified':bool(verified),
                     'filename':file.name if verified else None})
    issues=blockers(job_id,target=target,contact_statuses=contacts)
    if any(not d['integrity_verified'] for d in docs):issues.append('Selected PDF does not pass integrity validation')
    return {
      'job_id':job_id,'company':record['company'],'title':record['title'],
      'platform':checklist['platform'],
      'required_field_names':checklist['required_field_names'],
      'resolved_required_field_names':checklist['resolved_required_field_names'],
      'unresolved_required_field_names':checklist['unresolved_required_field_names'],
      'documents':docs,'local_preparation_blockers':issues,
      'can_start_supervised_offline_preparation':not issues,
      'candidate_values_included':False,'application_sent':False,
      'external_history_confirmed':not checklist['submission_history_needs_confirmation'],
      'live_javascript_submission_supported':False}
