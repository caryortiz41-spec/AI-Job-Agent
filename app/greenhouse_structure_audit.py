"""Conservative anonymous GET-only comparison of public Greenhouse static HTML.

No browser actions, no candidate records, no field values, no upload, and
no assumption that HTML attributes represent the hydrated application state.
"""
import json
from datetime import datetime,timezone
from pathlib import Path
from bs4 import BeautifulSoup
from app.application_browser.inspection_security import SafeReader,URLPolicy,InspectionStopped
from app.database import SessionLocal
from app.models import Job
from app.controlled_submission import LIVE_RELEASE_AUTHORIZATION

OUTPUT=Path(__file__).resolve().parents[1]/'data/application_readiness/greenhouse_structure_audit_latest.json'
KNOWN={'first_name','last_name','email','phone','resume','cover_letter','preferred_name','country'}
SENSITIVE={'gender','hispanic_ethnicity','veteran_status','disability_status'}
TARGET={'first_name','last_name','email','resume'}
QUESTION_LABELS={'linkedin profile':'linkedin','website':'website'}

def mapped_question_label(field,form):
    """Map only exact, non-sensitive visible labels attached to this control."""
    ident=field.get('id')
    if not ident:return None
    labels=[label.get_text(' ',strip=True).casefold().strip(' *:')
            for label in form.find_all('label') if label.get('for')==ident]
    if len(labels)!=1:return None
    return QUESTION_LABELS.get(labels[0])

def analyze(body):
    soup=BeautifulSoup(body,'html.parser')
    forms=[f for f in soup.select('form') if f.get('id') in ('application-form','application_form')
           or 'application--form' in (f.get('class') or [])]
    if len(forms)!=1:
        return {'form_identified':False,'blocking_reasons':['Expected exactly one recognizable application form'],
                'ready_for_unattended_submission':False}
    form=forms[0]
    fields=form.select('input:not([type=hidden]),select,textarea')
    names=[];known=[];question_count=0;mapped_questions=[];sensitive=[];nameless=[];static_required=[];aria_required=[];label_starred=[]
    for e in fields:
        key=(e.get('name') or e.get('id') or '').strip()
        # Report only recognized semantics, not arbitrary employer questions or personal values.
        if not e.get('name'):nameless.append(key if key in KNOWN or key in SENSITIVE else 'unmapped')
        if 'required' in e.attrs:static_required.append(key if key in KNOWN else 'unmapped')
        if e.get('aria-required')=='true':aria_required.append(key if key in KNOWN else 'unmapped')
        associated=[l.get_text(' ',strip=True) for l in form.find_all('label') if e.get('id') and l.get('for')==e.get('id')]
        if len(associated)==1 and associated[0].rstrip().endswith('*'):
            label_starred.append(key if key in KNOWN else 'unmapped')
        if key in KNOWN:known.append(key)
        elif key in SENSITIVE:sensitive.append(key)
        elif key.startswith('question_'):
            semantic=mapped_question_label(e,form)
            if semantic: mapped_questions.append(semantic)
            else: question_count+=1
        else:names.append('unmapped')
    present=set(known)
    button_count=len(form.select('button[type=submit],input[type=submit]'))
    reasons=[]
    if (form.get('method') or 'get').lower()!='post':
        reasons.append('No supported native POST form action declared')
    if nameless:reasons.append('Controls lack form name attributes; synthetic name-based mapping is not transferable')
    if set(TARGET)-present:reasons.append('Pilot contact/resume controls not all identified')
    if question_count or names:reasons.append('Unmapped employer-specific fields require manual semantic review')
    if sensitive:reasons.append('Demographic/declaration fields require manual review; never infer answers')
    if button_count!=1:reasons.append('Exactly one static submit control not identifiable')
    reasons.append('Static HTML alone cannot establish hydrated validation rules, file-upload behavior or final request destination')
    return {
      'form_identified':True,'declared_method':(form.get('method') or 'get').lower(),
      'visible_input_count':len(fields),'known_semantic_fields':sorted(present),
      'missing_pilot_fields':sorted(TARGET-present),'name_missing_count':len(nameless),
      'static_required_fields':sorted(set(static_required)),
      'aria_required_hints':sorted(set(aria_required)),
      'label_starred_hints':sorted(set(label_starred)),
      'employer_question_count':question_count,'mapped_question_semantics':sorted(set(mapped_questions)),
      'other_unmapped_count':len(names),
      'sensitive_declaration_fields':sorted(set(sensitive)),
      'submit_control_count':button_count,'blocking_reasons':reasons,
      'ready_for_unattended_submission':False,
      'js_fixture_compatible':False,
    }

def run(job_id=71,output=OUTPUT):
    with SessionLocal() as db:job=db.get(Job,job_id)
    if job is None:raise ValueError('Job missing')
    reader=SafeReader(URLPolicy(),deadline_seconds=20,min_interval=1)
    try:
        http,headers,body=reader.get(job.url)
        result=analyze(body) if http==200 else {
           'form_identified':False,'blocking_reasons':['Public HTTP response is not a complete form'],
           'ready_for_unattended_submission':False,'http_status':http}
    except InspectionStopped as e:
        result={'form_identified':False,'blocking_reasons':[e.code],
                'ready_for_unattended_submission':False}
    payload={'checked_at':datetime.now(timezone.utc).isoformat(),
             'mode':'anonymous_static_get_only','job_id':job_id,'company':job.company,
             'submission_locked':LIVE_RELEASE_AUTHORIZATION is None,
             'employer_writes':0,'candidate_values_included':False,'audit':result}
    target=Path(output);target.parent.mkdir(parents=True,exist_ok=True)
    temp=target.with_suffix(target.suffix+'.tmp')
    temp.write_text(json.dumps(payload,indent=2)+'\n')
    temp.replace(target)
    print('Public Greenhouse static audit:',job_id,'form:',result.get('form_identified'),
          'unattended ready:',result.get('ready_for_unattended_submission'),'writes: 0')
    return payload

if __name__=='__main__':run()
