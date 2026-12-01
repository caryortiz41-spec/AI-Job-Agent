"""Bounded one-shot Greenhouse React executor.

No generic website automation, credentials, CAPTCHA handling or retries.
A live call requires an upstream audited, exact-version authorization.
Fixture calls accept ONLY synthetic values and localhost.
"""
import hashlib,re
from pathlib import Path
from urllib.parse import urlsplit
from app.application_browser.engine import safe_url,inspect_fields,blockers
from app.application_browser.profile import field_key,SENSITIVE,ASSERTION_KEYS
from app.application_readiness import _valid_pdf,ROOT

REAL_HOSTS={'job-boards.greenhouse.io','boards.greenhouse.io'}
ALLOWED={'first_name','last_name','email','phone','linkedin','website','resume'}
PUBLIC_RESOURCES={'job-boards.cdn.greenhouse.io'}
TEXT={'text','email','tel','url','textarea'}

def custom_required_safe(form,valid_identifiers,has_resume):
    """Accept only Greenhouse's exact required resume/CV upload group.

    A generic aria-required group or select remains a manual blocker.
    """
    items=form.locator('[aria-required="true"]').evaluate_all("""els=>els.map(e=>({
        tag:e.tagName.toLowerCase(),id:e.id||'',role:e.getAttribute('role')||'',
        cls:e.className||'',labelledby:e.getAttribute('aria-labelledby')||'',
        files:[...e.querySelectorAll('input[type=file]')].map(x=>x.id)
    }))""")
    for field in items:
        if field['tag'] in ('input','textarea') and field['id'] in valid_identifiers:
            continue
        if (has_resume and field['tag']=='div' and field['role']=='group' and
            field['cls']=='file-upload' and field['labelledby']=='upload-label-resume' and
            field['files']==['resume'] and 'resume' in valid_identifiers):
            continue
        return False
    return True
REQUIRED_ID={'first_name','last_name','email'}
APPLICATION_PATH=re.compile(r'(?:/jobs/|/applications?(?:/|$)|/submit(?:/|$))',re.I)
RECEIPT=re.compile(r'thank you for applying|application (?:has been |was )?(?:successfully )?(?:submitted|received)|we have received your application',re.I)

def execute(package,*,fixture_url=None,live_release=False):
    """Return SUBMITTED_VERIFIED only for one successful POST and receipt DOM.

    The caller must create an append-only AUTHORIZED and SUBMITTING audit
    before calling on a live job. Any outcome after a POST is non-retryable.
    """
    from playwright.sync_api import sync_playwright
    fixture=fixture_url is not None
    url=fixture_url if fixture else package['url']
    target=urlsplit(url)
    if fixture:
        if target.scheme!='http' or target.hostname!='127.0.0.1' or not target.port or target.path!='/job':
            raise ValueError('JS test must target a local loopback job fixture')
        if package.get('values')!={'first_name':'Test','last_name':'Candidate','email':'test@example.invalid'}:
            raise ValueError('Fixture accepts exact synthetic contact data only')
        docs=package.get('documents') or {}
        if set(docs) not in (set(),{'resume'}):raise ValueError('Fixture attachments must be synthetic')
        if docs and Path(docs['resume']['path']).name!='synthetic-resume.pdf':
            raise ValueError('Fixture attachments must have the synthetic filename')
    else:
        if not live_release:raise ValueError('A bound audited live release is required')
        safe_url(url)
        if target.hostname not in REAL_HOSTS or target.scheme!='https' or package.get('platform')!='Greenhouse':
            raise ValueError('Only reviewed Greenhouse posting URLs are supported')
        if not {'first_name','last_name','email'}<=set(package.get('values') or {}):
            raise ValueError('Verified identity values missing')
        if 'resume' not in (package.get('documents') or {}):
            raise ValueError('Reviewed resume missing')
    docs=package.get('documents') or {}
    for kind,document in docs.items():
        path=Path(document['path']);digest=document.get('sha256')
        if kind!='resume' or not path.is_file() or path.stat().st_size>30_000_000 or not digest or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            raise ValueError('Reviewed document missing or has changed')
        if not fixture and not _valid_pdf(path,ROOT/'resumes'):
            raise ValueError('Document is not a verified tailored PDF')
        if fixture and (not 0<path.stat().st_size<200_000 or not path.read_bytes().startswith(b'%PDF-')):
            raise ValueError('Synthetic PDF invalid')
    sent=False
    state={'phase':'read','post_count':0,'unexpected_writes':0,'responses':[]}
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True,args=['--disable-quic','--disable-background-networking'])
            context=browser.new_context(service_workers='block',accept_downloads=False)
            context.set_default_navigation_timeout(20000)
            context.set_default_timeout(5000)
            origin=(target.scheme,target.netloc)
            def guard(route):
                nonlocal sent
                req=route.request;p=urlsplit(req.url)
                same=(p.scheme,p.netloc)==origin
                # Freeze all reads before entering candidate data so a page
                # cannot leak contact details through an unapproved GET URL.
                public_asset=(not fixture and p.scheme=='https' and p.hostname in PUBLIC_RESOURCES)
                allowed=(same or public_asset) and req.method=='GET' and state['phase']=='read'
                if (same and req.method=='POST' and state['phase']=='send' and
                    state['post_count']==0 and req.resource_type in ('xhr','fetch') and
                    APPLICATION_PATH.search(p.path) and not p.query):
                    state['post_count']+=1;sent=True;allowed=True
                if allowed:route.continue_()
                else:
                    if req.method not in ('GET','HEAD'):state['unexpected_writes']+=1
                    route.abort()
            context.route('**/*',guard)
            context.route_web_socket('**/*',lambda ws:ws.close())
            def on_response(resp):
                req=resp.request
                if (req.method=='POST' and state['post_count']==1 and
                    (urlsplit(req.url).scheme,urlsplit(req.url).netloc)==origin):
                    state['responses'].append((resp.status,req.url))
            context.on('response',on_response)
            page=context.new_page()
            try:
                response=page.goto(url,wait_until='domcontentloaded')
                if not response or response.status!=200:
                    return {'state':'FAILED_BEFORE_SUBMISSION','code':'POSTING_NOT_AVAILABLE'}
                if (urlsplit(page.url).path.rstrip('/')!=target.path.rstrip('/') or
                    'error=true' in urlsplit(page.url).query.lower()):
                    return {'state':'FAILED_BEFORE_SUBMISSION','code':'POSTING_REDIRECTED_OR_REMOVED'}
                page.wait_for_timeout(500)
                # Even a blocked CAPTCHA script is evidence that the job
                # requires a human challenge. The read-only resource policy
                # must not accidentally make a CAPTCHA appear absent.
                if (blockers(page) or page.locator('script[src*=recaptcha],script[src*=hcaptcha]').count()):
                    return {'state':'FAILED_BEFORE_SUBMISSION','code':'CAPTCHA_OR_AUTHENTICATION'}
                form=page.locator('form#application-form.application--form')
                if form.count()!=1:return {'state':'FAILED_BEFORE_SUBMISSION','code':'REACT_FORM_CHANGED'}
                fields=inspect_fields(form);seen=set();controls={}
                for f in fields:
                    key,_=field_key(dict(f,mapping=''))
                    identifier=' '.join(str(f.get(k,'')) for k in ('id','name','label','question'))
                    if (SENSITIVE.search(identifier) or key in ASSERTION_KEYS or
                        f['type'] in ('checkbox','radio','password','select-one','select-multiple')):
                        if f['required']:return {'state':'FAILED_BEFORE_SUBMISSION','code':'MANUAL_DECLARATION_REQUIRED'}
                        continue
                    if f['required'] and key not in ALLOWED:
                        return {'state':'FAILED_BEFORE_SUBMISSION','code':'UNKNOWN_REQUIRED_FIELD'}
                    if not key or key not in ALLOWED:continue
                    if key in seen:
                        if f['required']:return {'state':'FAILED_BEFORE_SUBMISSION','code':'DUPLICATE_REQUIRED_FIELD'}
                        continue
                    controls[key]=f;seen.add(key)
                if not REQUIRED_ID<=set(controls):
                    return {'state':'FAILED_BEFORE_SUBMISSION','code':'MISSING_IDENTITY_FIELDS'}
                approved={f.get('semantic') for f in package.get('fields') or [] if f.get('required')}
                required={field_key(dict(f,mapping=''))[0] for f in fields if f['required']}
                if not fixture and (required-approved or approved-required):
                    return {'state':'FAILED_BEFORE_SUBMISSION','code':'EMPLOYER_REQUIRED_FIELDS_CHANGED'}
                for f in fields:
                    if f['required'] and field_key(dict(f,mapping=''))[0] not in ALLOWED:
                        return {'state':'FAILED_BEFORE_SUBMISSION','code':'UNSUPPORTED_REQUIRED_CONTROL'}
                # Beyond native required fields, React sometimes uses custom
                # aria-required controls not represented by checkValidity().
                if not custom_required_safe(form,{f.get('id') for f in controls.values()},
                                            'resume' in docs and 'resume' in controls):
                    return {'state':'FAILED_BEFORE_SUBMISSION','code':'REACT_CUSTOM_REQUIRED_CONTROL'}
                state['phase']='frozen'
                for key,f in controls.items():
                    control=form.locator('[data-phase1-field="'+str(f['index'])+'"]')
                    if key=='resume':
                        if 'resume' in docs and f['type']=='file':
                            control.set_input_files(docs['resume']['path'])
                        elif f['required']:
                            return {'state':'FAILED_BEFORE_SUBMISSION','code':'RESUME_CONTROL_CHANGED'}
                    elif key in package.get('values',{}):
                        if f['type'] not in TEXT: return {'state':'FAILED_BEFORE_SUBMISSION','code':'FIELD_TYPE_CHANGED'}
                        control.fill(package['values'][key])
                    elif f['required']:
                        return {'state':'FAILED_BEFORE_SUBMISSION','code':'MISSING_REQUIRED_VALUE'}
                if not form.evaluate('(f)=>f.checkValidity()'):
                    return {'state':'FAILED_BEFORE_SUBMISSION','code':'BROWSER_VALIDATION_FAILED'}
                button=form.locator('button[type=submit],input[type=submit]')
                if button.count()!=1:
                    return {'state':'FAILED_BEFORE_SUBMISSION','code':'AMBIGUOUS_SUBMIT'}
                # A single sanctioned network write is allowed after all checks.
                # A successful write without independent confirmation is uncertain.
                state['phase']='send'
                button.click()
                page.wait_for_timeout(1500)
                confirmations=page.locator('body').inner_text()[:16000]
                verified=(sent and state['post_count']==1 and len(state['responses'])==1
                    and 200<=state['responses'][0][0]<300 and
                    bool(RECEIPT.search(confirmations)) and
                    not page.locator('form#application-form.application--form').count())
                if verified:
                    return {'state':'SUBMITTED_VERIFIED',
                        'confirmation_sha256':hashlib.sha256(confirmations.encode()).hexdigest(),
                        'confirmation_url':urlsplit(page.url)._replace(query='',fragment='').geturl(),
                        'platform':'Greenhouse','posts':1}
                return {'state':'UNKNOWN_OUTCOME' if sent else 'FAILED_BEFORE_SUBMISSION',
                        'code':'NO_VERIFIED_EMPLOYER_RECEIPT' if sent else 'CLIENT_VALIDATION_OR_NO_POST',
                        'posts':state['post_count']}
            finally:context.close();browser.close()
    except Exception:
        return {'state':'UNKNOWN_OUTCOME' if sent else 'FAILED_BEFORE_SUBMISSION',
                'code':'JS_BROWSER_INTERRUPTED','posts':state['post_count']}
