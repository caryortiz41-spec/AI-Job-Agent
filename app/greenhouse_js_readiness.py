"""Anonymous, read-only Chromium inspection of Greenhouse's hydrated React form.

Never reads or fills candidate data. No employer POST or file upload is possible.
The report records field semantics and blockers, not employer tokens, API
credentials, application payloads, or any private candidate information.
"""
import json,re
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit
from app.application_browser.engine import safe_url,inspect_fields,blockers,ROOT
from app.application_browser.profile import field_key,SENSITIVE

URL='https://job-boards.greenhouse.io/upstack/jobs/5441153008'
OUTPUT=ROOT/'data/application_readiness/greenhouse_js_readiness_latest.json'
HOSTS={'job-boards.greenhouse.io','job-boards.cdn.greenhouse.io'}
SENSITIVE_ID=re.compile(r'(gender|ethnic|veteran|disability|race|consent|agree|authorization)',re.I)
REQUIRED_KEYS={'first_name','last_name','email','resume'}

def assess(fields,*,submit_count,blocked_writes):
    mapped=[];unmapped=[];sensitive=[];required=[]
    for field in fields:
        ident=str(field.get('id',''))
        key,reason=field_key(dict(field,mapping=''))
        if SENSITIVE_ID.search(ident+' '+str(field.get('label',''))) or SENSITIVE.search(str(field.get('label',''))):
            sensitive.append(ident if ident in ('gender','hispanic_ethnicity','veteran_status') else 'sensitive_control')
            continue
        if ident.startswith('iti-') and key is None:continue
        if key: mapped.append(key)
        elif field.get('visible'):unmapped.append('unmapped_control')
        if field.get('required'):required.append(key or 'unmapped_required')
    issues=[]
    if submit_count!=1:issues.append('Ambiguous or absent submit control')
    if blocked_writes:issues.append('Page attempted background writes while rendering')
    if not REQUIRED_KEYS.issubset(set(mapped)):issues.append('Not all expected contact/resume fields mapped')
    if 'unmapped_required' in required:issues.append('Unmapped required field')
    if sensitive:issues.append('Sensitive declarations require explicit review')
    issues.append('Dynamic JavaScript submission and server validation not verified')
    return {'mapped_fields':sorted(set(mapped)),
            'required_field_keys':sorted(set(required)),
            'unmapped_visible_count':len(unmapped),
            'sensitive_declaration_ids':sorted(set(sensitive)),
            'submit_control_count':submit_count,
            'background_post_blocked':blocked_writes,
            'issues':issues,'submission_supported':False}

def inspect(url=URL,output=OUTPUT):
    from playwright.sync_api import sync_playwright
    safe_url(url)
    if urlsplit(url).hostname not in {'job-boards.greenhouse.io','boards.greenhouse.io'}:
        raise ValueError('Only public official Greenhouse job posting is supported')
    counts={'get':0,'blocked':0,'writes':0}
    with sync_playwright() as playwright:
        browser=playwright.chromium.launch(headless=True,args=['--disable-background-networking','--disable-quic'])
        context=browser.new_context(service_workers='block',accept_downloads=False)
        context.set_default_navigation_timeout(20000)
        def guard(route):
            request=route.request
            parts=urlsplit(request.url)
            allowed=request.method=='GET' and parts.scheme=='https' and parts.hostname in HOSTS
            if allowed:
                counts['get']+=1
                route.continue_()
            else:
                counts['blocked']+=1
                if request.method not in ('GET','HEAD'):counts['writes']+=1
                route.abort()
        context.route('**/*',guard)
        context.route_web_socket('**/*',lambda ws:ws.close())
        page=context.new_page()
        try:
            response=page.goto(url,wait_until='domcontentloaded')
            if not response or response.status!=200:raise ValueError('Public posting unavailable')
            page.wait_for_timeout(1000)
            form=page.locator('form#application-form.application--form')
            if form.count()!=1:raise ValueError('React Greenhouse form missing or changed')
            fields=inspect_fields(form)
            result=assess(fields,submit_count=form.locator('button[type=submit]').count(),
                          blocked_writes=counts['writes'])
            status=blockers(page)
            if status:result['issues'].append('Authentication or CAPTCHA requires manual review')
            result.update({'checked_at':datetime.now(timezone.utc).isoformat(),
                           'mode':'anonymous_read_only_live_dom','posting_url':url,
                           'public_get_count':counts['get'],'blocked_network_requests':counts['blocked'],
                           'private_values_entered':False,'employer_submissions':0})
        finally:
            context.close();browser.close()
    path=Path(output);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(result,indent=2)+'\n')
    temporary.replace(path)
    print('Greenhouse React inspection:',len(result['mapped_fields']),
          'mapped field types;',result['background_post_blocked'],
          'blocked page POSTs; submission supported:',result['submission_supported'])
    return result

if __name__=='__main__':inspect()
