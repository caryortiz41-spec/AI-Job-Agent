"""Disposable, offline-before-fill Playwright sessions with no submission method."""
import os,re,socket,ipaddress,hashlib,json
from pathlib import Path
from urllib.parse import urlsplit,urljoin,parse_qsl
from app.application_browser.adapters import identify
from app.application_browser.question_capture import issue_for
from app.application_browser.profile import field_key,resolve,SENSITIVE

ROOT=Path(__file__).resolve().parents[2]
BROWSER_PATH=ROOT/'data/browser_runtime'
os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH',str(BROWSER_PATH))

class PreparationStopped(ValueError):pass

def safe_url(url,fixture=False):
    try:
        p=urlsplit(url)
        if fixture and p.scheme=='http' and p.hostname=='127.0.0.1':return url
        if p.scheme!='https' or not p.hostname or p.username or p.password or p.port not in (None,443):raise ValueError()
        if re.search(r'submit|confirmation|complete|register|sign.?in|log.?in|reset.?password',p.path,re.I):raise ValueError()
        if any(re.search(r'token|session|password|auth|secret',key,re.I) for key,_ in parse_qsl(p.query)):raise ValueError()
        addresses=socket.getaddrinfo(p.hostname,443,type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):raise ValueError()
    except (ValueError,OSError):raise PreparationStopped('Only public HTTPS posting URLs are permitted; use manual review') from None
    return url


def install_guards(context,start_url,fixture=False):
    """GET-only initial loading; zero network after freeze, before any profile value."""
    origin=urlsplit(start_url);policy={'frozen':False,'blocked_writes':0,'blocked_requests':0}
    def route(request_route):
        request=request_route.request;p=urlsplit(request.url)
        allowed=not policy['frozen'] and request.method=='GET' and p.scheme==origin.scheme and p.netloc==origin.netloc
        if re.search(r'submit|confirmation|register|sign.?in|log.?in|reset.?password',p.path,re.I):allowed=False
        if not allowed:
            policy['blocked_requests']+=1
            if request.method!='GET':policy['blocked_writes']+=1
            request_route.abort();return
        request_route.continue_()
    context.route('**/*',route)
    context.route_web_socket('**/*',lambda websocket:websocket.close())
    context.add_init_script('''(() => {
      for (const api of ['RTCPeerConnection','webkitRTCPeerConnection','WebTransport','Worker','SharedWorker']) {
        try { Object.defineProperty(globalThis,api,{value:undefined,writable:false,configurable:false}); } catch (_) {}
      }
      const deny = e => {e.preventDefault(); e.stopImmediatePropagation();};
      document.addEventListener('submit',deny,true);
      document.addEventListener('click',e=>{const b=e.target.closest('button,input,a');
        if(!b)return; const text=(b.innerText||b.value||'').toLowerCase();
        if((b.tagName==='BUTTON' && (!b.type || b.type==='submit')) || b.type==='submit' || /submit|send application|sign in|create account|accept|agree|consent/.test(text))deny(e);
      },true);
      document.addEventListener('keydown',e=>{if(e.key==='Enter')deny(e);},true);
      HTMLFormElement.prototype.submit=function(){throw new Error('Phase 1 submission disabled');};
      HTMLFormElement.prototype.requestSubmit=function(){throw new Error('Phase 1 submission disabled');};
    })();''')
    return policy


def inspect_fields(form):
    return form.locator('input:not([type="hidden"]),select,textarea').evaluate_all('''els=>els.map((e,i)=>{
      e.setAttribute('data-phase1-field',String(i));
      const labels=Array.from(e.labels||[]).map(l=>{const c=l.cloneNode(true);c.querySelectorAll('input,select,textarea,button').forEach(n=>n.remove());return c.textContent;}).join(' ').trim();
      return {index:i,id:e.id,name:e.name,type:e.type||e.tagName.toLowerCase(),label:labels||e.getAttribute('aria-label')||'',
        question:e.closest('fieldset')?.querySelector('legend')?.innerText||e.closest('[role=radiogroup]')?.getAttribute('aria-label')||'',autocomplete:e.autocomplete||'',required:e.required||e.getAttribute('aria-required')==='true',
        dom_role:e.getAttribute('role')||'',select_shell_internal:(!e.id&&!e.name&&e.type==='text'&&e.tabIndex===-1&&!!e.parentElement?.classList.contains('select-shell')&&!!e.parentElement.querySelector('button')),
        mapping:e.getAttribute('data-career-field')||'',visible:!!(e.offsetWidth||e.offsetHeight||e.getClientRects().length)};
    })''')


def blockers(page):
    # Inspect controls and visible prompts only; never inspect password values or tokens.
    if page.locator('input[type=password]:visible').count():return 'Awaiting Authentication','Login/registration/password reset needs manual action'
    text=page.locator('body').inner_text(timeout=3000).lower()
    if page.locator('iframe[src*="recaptcha"],iframe[src*="hcaptcha"],[data-sitekey]').count() or re.search(r'verify you are human|complete the captcha|access denied|unusual traffic|automation is not permitted',text):return 'Awaiting Authentication','CAPTCHA/access restriction detected; no bypass attempted'
    if re.search(r'verification code|multi.factor|two.factor|verify your email|identity verification|create an account|sign in to apply|reset your password',text):return 'Awaiting Authentication','Authentication, verification or account creation needs manual action'
    return None


def redacted_screenshot(browser,directory,summary):
    """Capture a synthetic safe status card, never an employer page or its private content."""
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True,mode=0o700)
    page=browser.new_page(viewport={'width':1000,'height':500})
    try:
        page.set_content('<html><body style="font:20px sans-serif;padding:35px"><h1>Phase 1 — preparation only</h1><p>Automatic submissions disabled</p><p id="state"></p><p>Employer page, candidate values, account data, files and tokens are omitted.</p></body></html>')
        page.locator('#state').text_content() # Ensure the controlled DOM exists.
        page.locator('#state').evaluate('(e,v)=>e.textContent=v',summary['state'])
        path=directory/'redacted-status.png';page.screenshot(path=str(path));path.chmod(0o600)
        return path.name
    finally:page.close()


def prepare(url,source,answers,resume,cover_letter=None,*,fixture=False,checkpoint=None,diagnostic_dir=None):
    from playwright.sync_api import sync_playwright,TimeoutError as BrowserTimeout,Error as BrowserError
    safe_url(url,fixture)
    if os.environ.get('PWDEBUG') or re.search(r'pw:|playwright',os.environ.get('DEBUG','')):raise PreparationStopped('Disable browser debug logging before entering private values')
    result={'state':'Application Started','platform':'Unknown','filled':[],'review_fields':[],'issues':[],'blocked_requests':0,'submission_disabled':True,'steps':0}
    def emit(state,code):
        result['state']=state
        if checkpoint:checkpoint(state,code)
    with sync_playwright() as playwright:
        browser=playwright.chromium.launch(headless=True,args=['--disable-background-networking','--disable-quic','--force-webrtc-ip-handling-policy=disable_non_proxied_udp'])
        context=browser.new_context(service_workers='block',accept_downloads=False)
        context.set_default_timeout(5000);context.set_default_navigation_timeout(15000)
        policy=install_guards(context,url,fixture)
        page=context.new_page();page.on('dialog',lambda dialog:dialog.dismiss())
        try:
            if fixture:
                page.goto(url,wait_until='domcontentloaded')
            else:
                from app.application_browser.inspection_security import SafeReader,URLPolicy,InspectionStopped
                reader=SafeReader(URLPolicy(),25,1.0,lambda:False)
                origin=urlsplit(url);allowed={url};redirects={};failures=[]
                def readonly_route(route):
                    request=route.request;parts=urlsplit(request.url)
                    try:
                        if policy['frozen'] or request.method!='GET':raise InspectionStopped('WRITE_OR_FROZEN_REQUEST_BLOCKED')
                        if (parts.scheme,parts.netloc)!=(origin.scheme,origin.netloc):raise InspectionStopped('CROSS_ORIGIN_RESOURCE_BLOCKED')
                        main=request.is_navigation_request() and request.frame==page.main_frame
                        if main and request.url not in allowed:raise InspectionStopped('UNREQUESTED_NAVIGATION_BLOCKED')
                        status,headers,body=reader.get(request.url)
                        if 300<=status<400:
                            if not main:raise InspectionStopped('RESOURCE_REDIRECT_REQUIRES_REVIEW')
                            target=headers['location'];reader.policy.validate(target)
                            if urlsplit(target).netloc!=origin.netloc:raise InspectionStopped('CROSS_ORIGIN_REDIRECT_BLOCKED')
                            redirects['url']=target;allowed.add(target)
                            route.fulfill(status=200,content_type='text/html',body='<html><body>Read-only navigation checkpoint</body></html>');return
                        route.fulfill(status=status,headers=headers,body=body)
                    except InspectionStopped:
                        failures.append('PUBLIC_RESOURCE_BLOCKED');route.abort()
                context.route('**/*',readonly_route);context.set_offline(True)
                page.goto(url,wait_until='domcontentloaded')
                for _ in range(3):
                    if not redirects:break
                    page.goto(redirects.pop('url'),wait_until='domcontentloaded')
                if redirects:raise PreparationStopped('Redirect limit requires manual review')
                result['partial_public_rendering']=bool(failures)

            # Freeze all network before any profile facts, saved answers or file contents enter DOM.
            policy['frozen']=True;context.set_offline(True)
            adapter=identify(page.url,page,fixture,preparation_only=True);result['platform']=adapter.name
            stop=blockers(page)
            if stop:
                result['issues'].append({'field':'authentication','reason':stop[1]});emit(stop[0],'AUTHENTICATION_REQUIRED');return result
            if not adapter.supported:emit('Manual Application Required','UNSUPPORTED_PLATFORM_OR_LAYOUT');return result
            if not fixture and page.locator('[data-career-field]').count():
                # Data attributes from an untrusted live page never establish arbitrary profile mappings.
                page.locator('[data-career-field]').evaluate_all("els=>els.forEach(e=>e.removeAttribute('data-career-field'))")
            form=page.locator(adapter.form_selector);processed=set()
            for step in range(1,6):
                result['steps']=step
                stop=blockers(page)
                if stop:result['issues'].append({'field':'authentication','reason':stop[1]});emit(stop[0],'AUTHENTICATION_REQUIRED');break
                missing=[];fields=inspect_fields(form)
                for field in fields:
                    if (not field['visible'] and field['type']!='file') or field['type'] in ('submit','button','reset'):continue
                    locator=form.locator('[data-phase1-field="'+str(field['index'])+'"]')
                    key,reason=field_key(field)
                    identity=(step,field['index'])
                    if identity in processed:continue
                    if field['type']=='checkbox' or SENSITIVE.search(' '.join(str(field.get(k,'')) for k in ('label','id','name'))):
                        if field['required']:missing.append({'field':'control_'+str(field['index']),'reason':'Consent/declaration/sensitive field requires manual review'})
                        continue
                    # A custom combobox may look like a normal text input and
                    # even carry a recognizable contact-field label. Never
                    # fill it as text or treat a widget's internal search box
                    # as an independent required employer answer.
                    if str(field.get('dom_role') or '').lower() in ('combobox','listbox') or field.get('select_shell_internal'):
                        if field['required']:
                            missing.append({'field':'control_'+str(field['index']),
                                'reason':'Custom selection widget requires manual review'})
                        continue
                    if key in ('resume','cover_letter') and field['type']=='file':
                        file=resume if key=='resume' else cover_letter
                        if file:
                            locator.set_input_files(str(file));result['filled'].append({'field':key,'source':'Reviewed file attachment staged locally; no server upload'})
                        elif field['required']:missing.append({'field':key,'reason':'Reviewed file unavailable'})
                        processed.add(identity);continue
                    value,problem=resolve(key,source,answers) if key else (None,reason)
                    if not value:
                        if field['required']:missing.append(issue_for(field,key,problem))
                        continue
                    if field['type']=='file':
                        if field['required']:missing.append({'field':key,'reason':'Unknown file purpose requires review'})
                        continue
                    if field['type'] in ('date','month'):
                        pattern=r'\d{4}-\d{2}-\d{2}' if field['type']=='date' else r'\d{4}-\d{2}'
                        if not re.fullmatch(pattern,value['value']):missing.append({'field':key,'reason':'Exact date/month is not documented'});continue
                    try:
                        if field['type']=='select-one':locator.select_option(label=value['value'])
                        elif field['type']=='radio':
                            if locator.get_attribute('value')==value['value'] or field['label'].strip().casefold()==value['value'].strip().casefold():locator.check()
                            else:continue
                        elif field['type'] in ('text','email','tel','url','number','date','month','textarea'):locator.fill(value['value'])
                        else:
                            if field['required']:missing.append({'field':key,'reason':'Control type requires manual review'})
                            continue
                        processed.add(identity);result['filled'].append({'field':key,'source':value['source']})
                        result['review_fields'].append({'field':key,'value':value['value'],'source':value['source'],'step':step})
                    except (BrowserError,BrowserTimeout):missing.append({'field':key,'reason':'Control rejected documented value; review required'})
                refreshed=inspect_fields(form)
                newly_visible=any(f['visible'] and f['required'] and (step,f['index']) not in processed and not any(m['field'] in (field_key(f)[0],'control_'+str(f['index'])) for m in missing) for f in refreshed if f['type'] not in ('submit','button','reset','checkbox','radio'))
                if newly_visible and step<5:
                    # Repeat the same offline DOM to observe controls conditionally revealed by input.
                    continue
                validation=form.locator('input:visible,select:visible,textarea:visible').evaluate_all('els=>els.filter(e=>e.willValidate&&!e.validity.valid).map(e=>({field:e.getAttribute("data-phase1-field"),reason:"Browser required/format validation incomplete"}))')
                errors=page.locator('[role=alert]:visible,.field-error:visible').count()
                if errors:missing.append({'field':'validation','reason':'Employer page displays a validation error'})
                if missing or validation:
                    result['issues'].extend(missing+validation);emit('Awaiting User Information','REQUIRED_FIELDS_OR_VALIDATION');break
                next_button=form.get_by_role('button',name=re.compile(r'^(next|continue|save and continue)$',re.I))
                if next_button.count()==1 and next_button.get_attribute('type')=='button':
                    # Only local, non-submit page steps; the context is already offline.
                    next_button.click();continue
                if adapter.name=='Greenhouse (offline preparation only)':
                    # This React layout does not encode its actual validation
                    # contract in static HTML. Filling known controls is NOT
                    # evidence the employer application is complete.
                    result['issues'].append({'field':'form_structure','reason':'Dynamic Greenhouse validation and employer-specific questions require manual review'})
                    emit('Manual Application Required','DYNAMIC_GREENHOUSE_REVIEW_REQUIRED');break
                emit('Form Completed','LOCAL_FORM_COMPLETED_NOT_SUBMITTED')
                emit('Awaiting Final Approval','PHASE1_STOP_BEFORE_SUBMISSION');break
            else:emit('Manual Application Required','STEP_LIMIT_REACHED')
        except BrowserTimeout:emit('Failed','BROWSER_TIMEOUT')
        except BrowserError:emit('Failed','BROWSER_INTERRUPTED_OR_LAYOUT_CHANGED')
        finally:
            result['blocked_requests']=policy['blocked_requests']
            if diagnostic_dir:
                try:result['screenshot']=redacted_screenshot(browser,diagnostic_dir,result)
                except BrowserError:result['screenshot']=None
            context.close();browser.close()
    return result
