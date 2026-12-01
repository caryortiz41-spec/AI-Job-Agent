"""Read-only application review checklist; never authorizes a submission.

Re-evaluates the actual controlled-pilot package in memory. Does not store
candidate answers, change application records, or contact employers.
"""
import json
from datetime import datetime,timezone
from pathlib import Path
from sqlalchemy import inspect
from app.database import engine
from app.controlled_submission import package,LIVE_RELEASE_AUTHORIZATION
from app.application_pipeline_preflight import contact_answer_health

OUTPUT=Path(__file__).resolve().parents[1]/'data/application_readiness/supervised_pilot_checklist_latest.json'

def summarize_package(job_id,p,contacts):
    field_list=p.get('fields') or []
    required=sorted(set(f.get('semantic') or 'Unmapped required field'
                        for f in field_list if f.get('required')))
    resolved=set(p.get('values') or {})
    documents=set(p.get('documents') or {})
    missing=[key for key in required
             if key not in resolved and key not in documents]
    status={x['key']:x['status'] for x in contacts}
    return {
      'job_id':job_id,'company':p.get('company'),'title':p.get('title'),
      'posting_url':p.get('url'),'platform':p.get('platform'),
      'source_readiness':p.get('readiness'),
      'required_field_names':required,
      'resolved_required_field_names':sorted(set(required)&(resolved|documents)),
      'unresolved_required_field_names':missing,
      'optional_declaration_fields_present':sum(
          not f.get('required') and (f.get('semantic') or '').lower()=='manual declaration/disclosure'
          for f in field_list),
      'document_types_available':sorted(documents),
      'contact_verification_states':status,
      'submission_history_needs_confirmation':any(
          'outside this agent' in str(b).lower() for b in p.get('blockers',[])),
      'existing_manual_preparation_needs_review':any(
          'existing local preparation record' in str(b).lower() for b in p.get('blockers',[])),
      'blocking_reasons':list(p.get('blockers',[])),
      'next_steps':(
          (['Reconfirm email, phone, and LinkedIn from the local contact-confirmation form'] if
           any(status.get(k) not in ('Current saved answer','Confirmed in profile')
               for k in ('email','phone','linkedin')) else [])+
          (['Review the existing manual application record; do not assume it was submitted']
           if any('existing local preparation record' in str(b).lower() for b in p.get('blockers',[])) else [])+
          (['Confirm whether an application was previously submitted outside the agent']
           if any('outside this agent' in str(b).lower() for b in p.get('blockers',[])) else [])+
          (['Review any remaining employer declarations and changed form fields manually'])),
      'candidate_answer_values_included':False,
      'submission_authorized':False
    }

def build(pairs,contacts):
    return {'generated_at':datetime.now(timezone.utc).isoformat(),
            'mode':'supervised_read_only',
            'live_release_locked':LIVE_RELEASE_AUTHORIZATION is None,
            'submission_attempted':False,
            'jobs':[summarize_package(i,p,contacts) for i,p in pairs]}

def run(ids=(71,), output=OUTPUT,db_engine=engine):
    # Package analysis itself is read-only and not the prepare() action.
    with db_engine.connect() as db:
        if not inspect(db).has_table('jobs'):raise ValueError('Missing jobs table')
        pairs=[(i,package(db,i)) for i in ids]
    report=build(pairs,contact_answer_health())
    target=Path(output);target.parent.mkdir(parents=True,exist_ok=True)
    temp=target.with_suffix(target.suffix+'.tmp')
    temp.write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n')
    temp.replace(target)
    print('Supervised pilot checklist:',len(pairs),'job(s), no submissions.')
    return report

if __name__=='__main__':run()
