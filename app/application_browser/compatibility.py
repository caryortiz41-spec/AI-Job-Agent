"""Public-page technical inspection. No candidate/profile/answer/file loading."""
import os,re,time
from urllib.parse import urlsplit,urljoin
from app.application_browser.engine import BROWSER_PATH,install_guards
from app.application_browser.inspection_security import SafeReader,URLPolicy,InspectionStopped,USER_AGENT
from app.application_browser.profile import field_key

CATEGORIES=((90,'Strong automation compatibility'),(70,'Likely compatible with limited user assistance'),(40,'Significant manual intervention expected'),(0,'Manual application recommended'))

def category(score):
    if score is None:return 'Unknown'
    return next(label for floor,label in CATEGORIES if score>=floor)

def score_findings(findings):
    """Version 1 evidence rubric, never provider reputation or career-match score."""
    unknown=findings.get('error') or not findings.get('reliable_form') or findings.get('access_restriction')
    if unknown:return {'score':None,'category':'Unknown','confidence':'Low','manual_intervention':'Unknown / manual inspection required','next_action':'Review the restriction/error and use the public employer page manually; do not bypass protections.'}
    score=50;reasons=['Observable application form: +50']
    if findings['fields']:score+=10;reasons.append('Inspectable native field structure: +10')
    if findings['required_fields'] and all(row['mapped'] for row in findings['required_fields']):score+=15;reasons.append('All observed required fields have recognized semantic mappings: +15')
    if findings['resume_controls']:score+=10;reasons.append('Resume attachment control observed: +10')
    if findings['submission_controls']:score+=10;reasons.append('Identifiable final action control: +10')
    if findings['multi_step']:score-=15;reasons.append('Multi-step progression not traversed: -15')
    unrecognized=sum(not field['mapped'] for field in findings['required_fields'])
    if unrecognized:score-=min(30,unrecognized*10);reasons.append('Unmapped required controls: -'+str(min(30,unrecognized*10)))
    if findings['sensitive_required']:score-=20;reasons.append('Sensitive/declaration controls require manual handling: -20')
    if findings['authentication'] or findings['captcha']:score=min(score,30);reasons.append('Observed authentication/CAPTCHA gate: score capped at 30')
    if findings.get('partial') or findings.get('blocked_requests'):
        score=min(score,69);reasons.append('Incomplete/dependency-blocked evidence: score capped at 69')
    score=max(0,min(100,score));confidence='Medium' if findings.get('partial') or findings['multi_step'] or findings.get('blocked_requests') else 'High'
    return {'score':score,'category':category(score),'confidence':confidence,'manual_intervention':'Low' if score>=90 else 'Limited' if score>=70 else 'Significant' if score>=40 else 'High',
            'scoring_evidence':reasons,'next_action':'Review these findings and the separate career fit. Local preparation still requires its persistent setting or a deliberate Prepare action and existing safeguards.' if score>=40 else 'Use manual application handling; do not automate the observed gate or declarations.'}


def observed_platform(url,page):
    host=(urlsplit(url).hostname or '').lower()
    if host in ('boards.greenhouse.io','job-boards.greenhouse.io','boards.eu.greenhouse.io') or page.locator('#application_form,form[data-ats="greenhouse"]').count():return 'Greenhouse'
    if host in ('jobs.lever.co','jobs.eu.lever.co') or page.locator('form.application-form,form[data-ats="lever"]').count():return 'Lever'
    if host.endswith(('.myworkdayjobs.com','.myworkdaysite.com')) or page.locator('[data-automation-id="jobApplicationPage"],form[data-ats="workday"]').count():return 'Workday'
    if host.endswith('.icims.com') or page.locator('#iCIMS_MainWrapper,form[data-ats="icims"]').count():return 'iCIMS'
    return 'Unknown / standard HTML'


def observe(page,url):
    from playwright.sync_api import Error as BrowserError
    platform=observed_platform(url,page)
    body=page.locator('body').inner_text(timeout=2000).lower()
    gate_text=' '.join(page.locator('h1,h2,[role=alert]').all_inner_texts()).lower()
    # Job-description prose is not evidence that this browser session requires MFA.
    authentication=[]
    if page.locator('input[type=password]').count() or re.search(r'sign in to apply|log in to apply|create an account|account registration',gate_text):authentication.append('Login/account required')
    if page.locator('input[autocomplete="one-time-code"]').count() or re.search(r'enter.{0,30}(?:verification code|one.time (?:code|password))|(?:multi.factor|two.factor|mfa) (?:authentication )?(?:required|verification)',gate_text):authentication.append('MFA/verification required')
    if re.search(r'verify your email|identity verification|reset your password',gate_text):authentication.append('Email/identity/password verification required')
    captcha=bool(page.locator('iframe[src*="recaptcha"],iframe[src*="hcaptcha"],[data-sitekey]').count() or re.search(r'verify you are human|complete the captcha',gate_text))
    restricted=bool(re.search(r'access denied|unusual traffic|automated access (?:is )?(?:prohibited|not permitted)|automation is not permitted|automated requests are blocked',body))
    candidates=page.locator('form,[role="form"]');root=None
    for index in range(min(candidates.count(),10)):
        candidate=candidates.nth(index)
        if candidate.locator('input[type=password]').count():continue
        labels=candidate.inner_text().lower()
        contact=candidate.locator('input[type=email],input[name=email],input[autocomplete=email]').count()
        files=candidate.locator('input[type=file]').evaluate_all("els=>els.map(e=>(e.name||'')+' '+(e.id||'')+' '+Array.from(e.labels||[]).map(l=>{const c=l.cloneNode(true);c.querySelectorAll('input,select,textarea,button').forEach(n=>n.remove());return c.textContent;}).join(' '))")
        file=any(re.search(r'resume|\bcv\b|curriculum vitae',label,re.I) for label in files)
        personal=candidate.locator('input[name=first_name],input[name=firstName],input[name=name],input[autocomplete=given-name]').count()
        if file or (contact and personal and re.search(r'apply|application|submit',labels)):
            root=candidate;break
    if root is None:
        return dict(platform=platform,reliable_form=False,fields=[],required_fields=[],resume_controls=0,submission_controls=0,multi_step=False,sensitive_required=0,authentication=authentication,captcha=captcha,access_restriction=restricted,
                    findings=['Public page did not expose a reliably identifiable application form.'],required_information=[])
    # Read structural metadata, never values, raw HTML, cookies, tokens or page screenshots.
    raw=root.locator('input:not([type=hidden]),select,textarea,[role=combobox]').evaluate_all('''els=>els.slice(0,150).map(e=>({type:e.type||e.getAttribute('role')||e.tagName.toLowerCase(),name:e.name||'',id:e.id||'',label:Array.from(e.labels||[]).map(l=>{const c=l.cloneNode(true);c.querySelectorAll('input,select,textarea,button').forEach(n=>n.remove());return c.textContent;}).join(' ')||e.getAttribute('aria-label')||'',question:e.closest('fieldset')?.querySelector('legend')?.innerText||e.closest('[role=radiogroup]')?.getAttribute('aria-label')||'',autocomplete:e.autocomplete||'',accept:e.accept||'',required:e.required||e.getAttribute('aria-required')==='true'}))''')
    fields=[];resume_controls=0;sensitive_required=0
    for item in raw:
        if item['type'] in ('button','submit','reset'):continue
        key,reason=field_key(item)
        if key:key=re.sub(r'\.\d+\.', '.*.',key)
        sensitive='Sensitive' in reason or item['type']=='checkbox' or bool(re.search(r'\bssn\b|passport|driver.?s? licen[cs]e|credit.card|bank account', ' '.join(item.get(k,'') for k in ('label','name','id')),re.I))
        known_type=item['type'] in ('text','email','tel','url','number','date','month','textarea','select-one','radio','file')
        known=bool(key and known_type and not sensitive)
        if item['type']=='file' and key=='resume':resume_controls+=1
        if item['required'] and sensitive:sensitive_required+=1
        file_accepts=[]
        if item['type']=='file':
            for token in item.get('accept','').split(','):
                value=token.strip().casefold()
                if 'pdf' in value:file_accepts.append('PDF')
                elif 'wordprocessingml' in value or value.endswith(('.docx','.doc')):file_accepts.append('DOCX')
                elif value:file_accepts.append('OTHER')
        fields.append({'semantic':key if key and not sensitive else 'Manual declaration/disclosure' if sensitive else 'Unmapped control','type':item['type'] if known_type or item['type'] in ('checkbox','combobox') else 'Custom control','required':bool(item['required']),'mapped':known,'accepted_document_formats':sorted(set(file_accepts))})
    buttons=root.locator('button,input[type=submit],[role=button]').evaluate_all("els=>els.slice(0,60).map(e=>({text:(e.innerText||e.getAttribute('aria-label')||e.getAttribute('value')||'').trim().toLowerCase(),type:e.type||''}))")
    submissions=sum(bool(re.fullmatch(r'(?:submit(?: application)?|send application|finish(?: application)?|apply(?: now)?)',b['text'])) for b in buttons)
    multi=any(re.fullmatch(r'next|continue|save and continue',b['text']) for b in buttons) or bool(page.locator('[role=progressbar],.application-step,[data-automation-id="progressBar"]').count())
    required=[field for field in fields if field['required']]
    return dict(platform=platform,reliable_form=True,fields=fields,required_fields=required,resume_controls=resume_controls,submission_controls=submissions,multi_step=multi,sensitive_required=sensitive_required,authentication=authentication,captcha=captcha,access_restriction=restricted,
                required_information=sorted(set(field['semantic'] for field in required)),findings=['Observed DOM controls inspected (including hidden attachment controls); no values read.','Next and final action controls identified but never activated.','Candidate information and upload contents were not loaded.'])


def inspect_public(url,*,fixture_origin=None,cancelled=lambda:False,deadline_seconds=25,min_interval=1.0):
    from playwright.sync_api import sync_playwright,Error as BrowserError,TimeoutError as BrowserTimeout
    reader=SafeReader(URLPolicy(fixture_origin),deadline_seconds,min_interval,cancelled)
    empty={'platform':'Unknown','reliable_form':False,'fields':[],'required_fields':[],'required_information':[],'resume_controls':0,'submission_controls':0,'multi_step':False,'sensitive_required':0,'authentication':[],'captcha':False,'access_restriction':False,'findings':[]}
    result=dict(empty);blocked=[];critical=[];allowed={url};origins={urlsplit(url).scheme+'://'+urlsplit(url).netloc};redirects=0;pending_redirect={}
    try:
        reader.policy.validate(url)
        if os.environ.get('PWDEBUG') or re.search(r'pw:|playwright',os.environ.get('DEBUG','')):raise InspectionStopped('DEBUG_LOGGING_NOT_ALLOWED')
        with sync_playwright() as playwright:
            browser=playwright.chromium.launch(headless=True,args=['--disable-background-networking','--disable-quic','--force-webrtc-ip-handling-policy=disable_non_proxied_udp'])
            context=browser.new_context(service_workers='block',accept_downloads=False,user_agent=USER_AGENT)
            context.set_default_timeout(2500);context.set_default_navigation_timeout(12000)
            install_guards(context,url,fixture=bool(fixture_origin));context.set_offline(True)
            page=context.new_page();page.on('dialog',lambda dialog:dialog.dismiss())
            def route(request_route):
                nonlocal redirects
                request=request_route.request;origin=urlsplit(request.url).scheme+'://'+urlsplit(request.url).netloc
                main=request.is_navigation_request() and request.frame==page.main_frame
                try:
                    if request.method!='GET':raise InspectionStopped('WRITE_REQUEST_BLOCKED')
                    if main and request.url not in allowed:raise InspectionStopped('UNREQUESTED_NAVIGATION_BLOCKED')
                    if not main and origin not in origins:raise InspectionStopped('CROSS_ORIGIN_RESOURCE_BLOCKED')
                    status,headers,body=reader.get(request.url)
                    while 300<=status<400:
                        redirects+=1
                        if redirects>3:raise InspectionStopped('REDIRECT_LIMIT')
                        target=headers['location']
                        if main:
                            allowed.add(target);p=urlsplit(target);origins.add(p.scheme+'://'+p.netloc)
                            pending_redirect['url']=target
                            # Chromium stays offline; follow with a separately validated explicit GET.
                            request_route.fulfill(status=200,content_type='text/html',body='<html><body>Read-only redirect checkpoint</body></html>')
                            return
                        if (urlsplit(target).scheme+'://'+urlsplit(target).netloc) not in origins:raise InspectionStopped('CROSS_ORIGIN_REDIRECT_BLOCKED')
                        status,headers,body=reader.get(target)
                    request_route.fulfill(status=status,headers=headers,body=body)
                except InspectionStopped as exc:
                    blocked.append(exc.code)
                    if main:critical.append(exc.code)
                    request_route.abort()
            context.route('**/*',route)
            def navigate(target):
                page.goto(target,wait_until='domcontentloaded')
                while pending_redirect:
                    reader.check();target=pending_redirect.pop('url');page.goto(target,wait_until='domcontentloaded')
            try:
                navigate(url)
                # Bounded settling lets already permitted scripts reveal controls, without clicking.
                for _ in range(4):reader.check();page.wait_for_timeout(150)
                result=observe(page,page.url)
                nofollow=any('nofollow' in (value or '').lower() for value in page.locator('meta[name=robots]').evaluate_all("els=>els.map(e=>e.getAttribute('content'))"))
                if not nofollow and not result['reliable_form'] and not result['authentication'] and not result['captcha'] and not result['access_restriction']:
                    links=page.locator('a').evaluate_all("els=>els.slice(0,200).map(e=>({text:(e.innerText||'').trim(),href:e.getAttribute('href')||'',rel:e.getAttribute('rel')||''}))")
                    for link in links:
                        if 'nofollow' in link['rel'].lower() or not re.fullmatch(r'apply|apply now|apply for this job',link['text'],re.I):continue
                        target=urljoin(page.url,link['href']);parts=urlsplit(target)
                        if (parts.scheme+'://'+parts.netloc) not in origins or not re.search(r'/(?:apply|application)(?:/|$)',parts.path,re.I):continue
                        reader.policy.validate(target);allowed.add(target)
                        navigate(target)
                        for _ in range(3):reader.check();page.wait_for_timeout(150)
                        result=observe(page,page.url);result['followed_public_apply_link']=True;break
            except InspectionStopped as exc:result['error']=exc.code
            except BrowserTimeout:result['error']='BROWSER_NAVIGATION_TIMEOUT'
            except BrowserError:result['error']=critical[0] if critical else 'BROWSER_PAGE_UNAVAILABLE'
            finally:context.close();browser.close()
    except InspectionStopped as exc:result['error']=exc.code
    except Exception:result['error']='INSPECTION_UNAVAILABLE'
    if critical:result['error']=critical[0]
    if result.get('error')=='AUTHENTICATION_ENDPOINT_NOT_FOLLOWED':result['authentication']=['Login/account endpoint detected and not followed']
    result['blocked_requests']=len(blocked);result['blocked_reasons']=sorted(set(blocked));result['partial']=bool(blocked)
    result['http_requests']=reader.request_count;result['crawl_delay_seconds']=reader.max_delay
    result.update(score_findings(result));result['policy_version']='2B-v1';result['submission_possible']=False
    return result
