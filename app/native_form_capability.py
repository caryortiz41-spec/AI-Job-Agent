"""Read-only ATS HTML form transport audit. Never sends POST or candidate data.

A visible button does not imply our strictly-native POST executor can
submit the employer form. Redirects and JS-dependent forms require review.
"""
import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin,urlsplit
from bs4 import BeautifulSoup
from app.application_browser.inspection_security import SafeReader,URLPolicy,InspectionStopped
from app.database import SessionLocal
from app.models import Job

OUTPUT=Path(__file__).resolve().parents[1]/'data/application_readiness/native_form_capability_latest.json'

def analyze(url,status,headers,body):
    if 300<=status<400:
        return {'http_status':status,'native_post_supported':False,
                'classification':'redirect_requires_manual_review',
                'form_count':0,'reason':'Posting redirects; no target form was inspected'}
    if status!=200:
        return {'http_status':status,'native_post_supported':False,
                'classification':'unavailable','form_count':0,
                'reason':'Public posting not returned with HTTP 200'}
    soup=BeautifulSoup(body,'html.parser')
    forms=soup.find_all('form')
    applicable=[f for f in forms if f.get('id')=='application_form' or
                f.get('data-ats') in ('greenhouse','lever') or
                'application-form' in (f.get('class') or []) or
                'application--form' in (f.get('class') or []) or
                f.get('id')=='application-form']
    if len(applicable)!=1:
        return {'http_status':status,'form_count':len(forms),
                'native_post_supported':False,'classification':'ambiguous_or_missing_form',
                'reason':'Could not isolate one static application form'}
    form=applicable[0]
    method=(form.get('method') or 'get').strip().lower()
    target=urljoin(url,form.get('action') or url)
    u,p=urlsplit(url),urlsplit(target)
    same=(p.scheme,p.netloc)==(u.scheme,u.netloc)
    supported=method=='post' and same and form.get('target') in (None,'','_self')
    return {'http_status':status,'form_count':len(forms),
            'declared_method':method,'action_same_origin':same,
            'native_post_supported':supported,
            'classification':'static_native_post_candidate' if supported else 'not_a_supported_native_post',
            'reason':('Static same-origin POST candidate; dynamic controls still require review'
                      if supported else 'Native executor requires a same-origin POST form; this form is not one')}

def inspect_job(job,reader_factory=SafeReader):
    reader=reader_factory(URLPolicy(),deadline_seconds=20,min_interval=1.0)
    try:
        status,headers,body=reader.get(job.url)
        details=analyze(job.url,status,headers,body)
    except InspectionStopped as error:
        details={'native_post_supported':False,'classification':'inspection_blocked',
                 'reason':error.code}
    return {'job_id':job.id,'company':job.company,'title':job.title,
            **details,'submission_authorized':False}

def run(ids=(71,104,75),output=OUTPUT):
    with SessionLocal() as db:
        jobs=[db.get(Job,id) for id in ids]
    if any(j is None for j in jobs):raise ValueError('Unknown job ID')
    rows=[inspect_job(j) for j in jobs]
    result={'checked_at':datetime.now(timezone.utc).isoformat(),
            'mode':'read_only_transport_preflight','submissions_attempted':False,
            'jobs':rows}
    path=Path(output);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(result,indent=2)+'\n')
    tmp.replace(path)
    print('Native form transport preflight:',len(rows),'jobs inspected, no employer POSTs')
    return result

if __name__=='__main__':run()
