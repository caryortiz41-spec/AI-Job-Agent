"""Hydrated official Greenhouse form, synthetic offline staging only.

Fetches only anonymous public GET resources. Network is then permanently frozen
before touching any input. It never clicks submit, uploads to an employer,
enters candidate values, or captures private applicant data.
"""
import hashlib,json,re
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from datetime import datetime,timezone
from app.application_browser.engine import safe_url,inspect_fields,ROOT
from app.application_browser.profile import field_key,SENSITIVE
from app.greenhouse_js_readiness import URL,HOSTS

OUTPUT=ROOT/'data/application_readiness/upstack_hydrated_offline_bridge_latest.json'
SYNTHETIC={'first_name':'Test','last_name':'Candidate','email':'test@example.invalid'}
SENSITIVE_ID=re.compile(r'gender|ethnic|veteran|race|disability|consent|signature',re.I)

def plan(fields):
    allowed={'first_name','last_name','email','resume'}
    mapped={};unmapped_required=[];sensitive=[];auxiliary=[]
    for item in fields:
        identifier=str(item.get('id',''))
        semantic,reason=field_key(dict(item,mapping=''))
        if SENSITIVE_ID.search(identifier+' '+str(item.get('label',''))) or SENSITIVE.search(identifier+' '+str(item.get('label',''))):
            sensitive.append(identifier);continue
        if identifier.startswith('iti-') and semantic is None:
            auxiliary.append(identifier);continue
        if item.get('required') and semantic not in allowed and semantic not in ('phone','country','linkedin','website'):
            unmapped_required.append(identifier)
        if semantic in allowed:
            if semantic in mapped:raise ValueError('Duplicate required synthetic field')
            mapped[semantic]=item
    missing=allowed-set(mapped)
    if missing:raise ValueError('Missing synthetic fields: '+','.join(sorted(missing)))
    if unmapped_required:raise ValueError('Unmapped required controls')
    return {'mapped':mapped,'sensitive':sorted(sensitive),'auxiliary':sorted(auxiliary)}

def probe(url=URL,output=OUTPUT,*,test_client_validation=False):
    from playwright.sync_api import sync_playwright
    safe_url(url)
    parsed=urlsplit(url)
    if parsed.hostname!='job-boards.greenhouse.io' or parsed.scheme!='https':
        raise ValueError('Only the explicitly reviewed Greenhouse host is allowed')
    state={'phase':'get','get':0,'blocked':0,'blocked_writes':0,'blocked_paths':[]}
    with TemporaryDirectory(prefix='genesis-synthetic-react-') as folder:
        synthetic=Path(folder)/'synthetic-resume.pdf'
        synthetic.write_bytes(b'%PDF-1.4\n% synthetic offline test only\n%%EOF\n')
        expected_hash=hashlib.sha256(synthetic.read_bytes()).hexdigest()
        with sync_playwright() as playwright:
            browser=playwright.chromium.launch(headless=True,args=['--disable-background-networking','--disable-quic'])
            context=browser.new_context(service_workers='block',accept_downloads=False)
            context.set_default_navigation_timeout(20000);context.set_default_timeout(5000)
            def guard(route):
                req=route.request;target=urlsplit(req.url)
                approved=(state['phase']=='get' and req.method=='GET' and
                          target.scheme=='https' and target.hostname in HOSTS)
                if approved:
                    state['get']+=1;route.continue_()
                else:
                    state['blocked']+=1
                    if req.method!='GET':
                        state['blocked_writes']+=1
                        if state['phase']=='frozen':
                            # Only retain destination path, never application body or tokens.
                            state['blocked_paths'].append({'method':req.method,'path':target.path[:250]})
                    route.abort()
            context.route('**/*',guard)
            context.route_web_socket('**/*',lambda websocket:websocket.close())
            page=context.new_page()
            try:
                response=page.goto(url,wait_until='domcontentloaded')
                if not response or response.status!=200:raise ValueError('Greenhouse posting not available')
                page.wait_for_timeout(850)
                form=page.locator('form#application-form.application--form')
                if form.count()!=1:raise ValueError('Greenhouse dynamic form layout changed')
                fields=inspect_fields(form)
                plan_data=plan(fields)
                # Absolute network cut, prior to inserting even synthetic data.
                state['phase']='frozen'
                context.set_offline(True)
                for key in ('first_name','last_name','email'):
                    item=plan_data['mapped'][key]
                    control=form.locator('[data-phase1-field="'+str(item['index'])+'"]')
                    if item.get('type') not in ('text','email'):raise ValueError('Unexpected input type')
                    control.fill(SYNTHETIC[key])
                resume=plan_data['mapped']['resume']
                if resume.get('type')!='file':raise ValueError('Unexpected resume control')
                if hashlib.sha256(synthetic.read_bytes()).hexdigest()!=expected_hash:
                    raise ValueError('Synthetic PDF changed')
                file_control=form.locator('[data-phase1-field="'+str(resume['index'])+'"]')
                file_control.set_input_files(str(synthetic))
                snapshot=form.evaluate('''f=>({
                  first_name:f.querySelector('#first_name')?.value,
                  last_name:f.querySelector('#last_name')?.value,
                  email:f.querySelector('#email')?.value,
                  attached_name:f.querySelector('#resume')?.files?.[0]?.name,
                  native_validity:f.checkValidity(),
                  aria_required:Array.from(f.querySelectorAll('[aria-required="true"]')).map(e=>e.id)
                })''')
                if (snapshot['first_name'],snapshot['last_name'],snapshot['email'])!=(
                    SYNTHETIC['first_name'],SYNTHETIC['last_name'],SYNTHETIC['email']):
                    raise ValueError('Hydrated form did not retain synthetic values')
                if snapshot['attached_name']!='synthetic-resume.pdf':
                    raise ValueError('Synthetic PDF did not bind')
                client_validation={'exercised':False,'new_blocked_writes':0,
                    'request_paths':[],'visible_error_count':None,'interpretation':'Not exercised'}
                if test_client_validation:
                    before=state['blocked_writes']
                    button=form.locator('button[type=submit]')
                    if button.count()!=1:raise ValueError('Ambiguous submit button')
                    # All requests have been blocked since before synthetic
                    # values entered the DOM. Trigger client logic only.
                    button.click(timeout=4000)
                    page.wait_for_timeout(850)
                    client_validation={
                        'exercised':True,
                        'new_blocked_writes':state['blocked_writes']-before,
                        'request_paths':state['blocked_paths'][:8],
                        'visible_error_count':form.locator('[role="alert"],.error,.field-error,[aria-invalid="true"]').count(),
                        'interpretation':'No employer request observed; dynamic client validation or network prerequisites remain unresolved' if state['blocked_writes']==before else 'All post-click writes were blocked; no employer submission occurred'}
                result={'checked_at':datetime.now(timezone.utc).isoformat(),
                    'mode':'hydrated_live_form_offline_synthetic',
                    'posting_url':url,'synthetic_staging_successful':True,
                    'field_names_staged':sorted((*SYNTHETIC,'resume')),
                    'sensitive_declarations_seen':plan_data['sensitive'],
                    'native_validity_only':snapshot['native_validity'],
                    'aria_required_controls':snapshot['aria_required'],
                    'client_validation':client_validation,
                    'page_get_requests':state['get'],
                    'requests_blocked':state['blocked'],
                    'write_requests_blocked':state['blocked_writes'],
                    'candidate_values_entered':False,'submitted':False,
                    'submission_supported':False,
                    'limitations':['No employer POST was permitted',
                        'Browser native checkValidity does not prove Greenhouse React validation',
                        'Real resume upload and employer confirmation are not verified',
                        'Sensitive disclosures need manual review']}
            finally:context.close();browser.close()
    target=Path(output);target.parent.mkdir(parents=True,exist_ok=True)
    temp=target.with_suffix('.json.tmp')
    temp.write_text(json.dumps(result,indent=2)+'\n')
    temp.replace(target)
    print('React real-page synthetic offline staging:',result['synthetic_staging_successful'],
          'write attempts blocked:',result['write_requests_blocked'],'submitted:',result['submitted'])
    return result

if __name__=='__main__':probe(test_client_validation=True)
