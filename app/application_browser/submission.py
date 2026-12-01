"""Conservative native-form executor; one same-origin POST, no API automation."""
import hashlib,re
from urllib.parse import urlsplit,urljoin
from pathlib import Path
from app.application_browser.engine import safe_url,inspect_fields,blockers,PreparationStopped
from app.application_browser.adapters import identify
from app.application_browser.profile import field_key,SENSITIVE,ASSERTION_KEYS


def submit(package,*,fixture_url=None):
    from playwright.sync_api import sync_playwright
    url=fixture_url or package['url'];sent=False
    if fixture_url and (urlsplit(url).hostname!='127.0.0.1' or urlsplit(url).scheme!='http'):raise ValueError('Loopback fixtures only')
    safe_url(url,bool(fixture_url))
    try:
        if not fixture_url:
            if urlsplit(url).hostname not in ('boards.greenhouse.io','job-boards.greenhouse.io','boards.eu.greenhouse.io','jobs.lever.co','jobs.eu.lever.co'):
                raise PreparationStopped('Unsupported posting host')
            from app.application_browser.compatibility import inspect_public
            inspection=inspect_public(url)
            if inspection.get('error') or inspection.get('captcha') or inspection.get('authentication') or inspection.get('access_restriction') or inspection.get('platform')!=package['platform']:
                raise PreparationStopped('Public compatibility/restrictions revalidation failed')
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True,args=['--disable-background-networking','--disable-quic'])
            context=browser.new_context(service_workers='block',accept_downloads=False,java_script_enabled=False)
            context.set_default_timeout(5000);context.set_default_navigation_timeout(15000)
            policy={'phase':'read','action':None,'writes':0}
            origin=urlsplit(url)
            def guard(route):
                nonlocal sent
                req=route.request;p=urlsplit(req.url)
                same=(p.scheme,p.netloc)==(origin.scheme,origin.netloc)
                # Native navigation only: no telemetry, async uploads, redirects to third parties, APIs or retries.
                allowed=same and req.method=='GET' and policy['phase'] in ('read','send') and req.is_navigation_request()
                if req.method=='POST' and same and policy['phase']=='send' and req.url==policy['action'] and req.is_navigation_request() and policy['writes']==0:
                    policy['writes']+=1;sent=True;allowed=True
                if allowed:route.continue_()
                else:route.abort()
            context.route('**/*',guard)
            context.route_web_socket('**/*',lambda ws:ws.close())
            page=context.new_page()
            try:
                response=page.goto(url,wait_until='domcontentloaded')
                if not response or response.status!=200:raise PreparationStopped('Posting unavailable')
                if blockers(page):raise PreparationStopped('Access restriction or challenge')
                if not fixture_url:
                    from app.application_duplicates import normalize_url
                    body=page.locator('body').inner_text().casefold()
                    if normalize_url(page.url)!=normalize_url(package['url']) or any(not package.get(k) or package[k].casefold() not in body for k in ('company','title')):
                        raise PreparationStopped('Posting identity requires manual review')
                if re.search(r'no longer accepting|position (?:is )?closed|job (?:has been )?closed|applications? closed',page.locator('body').inner_text(),re.I):raise PreparationStopped('Posting closed')
                adapter=identify(page.url,page,bool(fixture_url))
                if not adapter.supported or adapter.name!=package['platform']:raise PreparationStopped('Unsupported or changed form')
                form=page.locator(adapter.form_selector)
                action=urljoin(page.url,form.get_attribute('action') or page.url)
                a=urlsplit(action)
                if (a.scheme,a.netloc)!=(origin.scheme,origin.netloc) or (form.get_attribute('method') or 'get').lower()!='post':raise PreparationStopped('Only same-origin native POST forms supported')
                if form.get_attribute('target') not in (None,'','_self'):raise PreparationStopped('Unsupported form target')
                fields=inspect_fields(form);policy['phase']='frozen'
                # Required schema is compared semantically to the reviewed scanner output.
                expected={f.get('semantic') for f in package['fields'] if f.get('required')}
                observed=set()
                for f in fields:
                    if f['type'] in ('submit','button','reset'):continue
                    key,reason=field_key(dict(f,mapping=''))
                    sensitive=bool(SENSITIVE.search(' '.join(str(f.get(k,'')) for k in ('name','id','label','question')))) or key in ASSERTION_KEYS or f['type'] in ('checkbox','radio','password')
                    if f['required']:observed.add(key)
                    if sensitive:
                        if f['required']:raise PreparationStopped('Required sensitive declaration')
                        continue
                    if f['required'] and (not key or key not in expected):raise PreparationStopped('Employer required fields changed')
                    control=form.locator('[data-phase1-field="'+str(f['index'])+'"]')
                    if f['type']=='file':
                        doc=package['documents'].get(key)
                        if doc:
                            path=Path(doc['path'])
                            if hashlib.sha256(path.read_bytes()).hexdigest()!=doc['sha256']:raise PreparationStopped('Document version changed')
                            accept=control.get_attribute('accept') or ''
                            if accept and not any(v.strip().lower() in (path.suffix.lower(),'application/pdf','*/*') for v in accept.split(',')):raise PreparationStopped('Unsupported attachment format')
                            control.set_input_files(str(path))
                        elif f['required']:raise PreparationStopped('Missing attachment')
                    elif key in package['values']:
                        if f['type'] not in ('text','email','tel','url','textarea'):raise PreparationStopped('Unsupported control')
                        control.fill(package['values'][key])
                    elif f['required']:raise PreparationStopped('Missing reviewed answer')
                if expected-observed:raise PreparationStopped('Required fields removed or renamed')
                if not form.evaluate('(f)=>f.checkValidity()'):raise PreparationStopped('Required browser validation failed')
                buttons=form.locator('button[type=submit],input[type=submit]')
                if buttons.count()!=1:raise PreparationStopped('Ambiguous submission control')
                policy.update(phase='send',action=action)
                with page.expect_navigation(wait_until='domcontentloaded') as navigation:
                    buttons.click()
                confirmation_response=navigation.value
                if not confirmation_response or not 200<=confirmation_response.status<300:
                    return {'state':'UNKNOWN_OUTCOME','code':'CONFIRMATION_HTTP_FAILURE'}
                page.wait_for_load_state('domcontentloaded')
                if blockers(page):return {'state':'UNKNOWN_OUTCOME','code':'POST_SUBMISSION_CHALLENGE'}
                text=page.locator('body').inner_text()
                if sent and not page.locator(adapter.form_selector).count() and re.search(r'thank you for applying|application (?:has been |was )?(?:successfully )?(?:submitted|received)|we have received your application',text,re.I):
                    # Store confirmation text plus its digest, never hidden tokens or full HTML.
                    evidence=text[:16000]
                    return {'state':'SUBMITTED_VERIFIED','confirmation_url':urlsplit(page.url)._replace(query='',fragment='').geturl(),'confirmation_text':evidence,'confirmation_sha256':hashlib.sha256(evidence.encode()).hexdigest(),'platform':adapter.name}
                return {'state':'UNKNOWN_OUTCOME','code':'NO_RELIABLE_CONFIRMATION'}
            finally:context.close();browser.close()
    except Exception:
        return {'state':'UNKNOWN_OUTCOME' if sent else 'FAILED_BEFORE_SUBMISSION','code':'BROWSER_OR_FORM_FAILURE'}
