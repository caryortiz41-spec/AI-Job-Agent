"""Isolated Chromium test for JavaScript-driven forms, localhost ONLY.

This module has no production submission entry point. It accepts no real
candidate profile, no real employer URL, and never enables live release.
One in-page fetch POST is allowed solely to the fixture's explicit /apply.
"""
import hashlib
import time
from urllib.parse import urlsplit
from pathlib import Path
from app.application_browser.engine import BROWSER_PATH  # Set project Chromium runtime

def simulate(url,values,*,allowed_fields=('name','email'),resume=None):
    from playwright.sync_api import sync_playwright
    origin=urlsplit(url)
    if origin.scheme!='http' or origin.hostname!='127.0.0.1' or not origin.port:
        raise ValueError('JavaScript pilot is restricted to loopback fixtures')
    if not isinstance(values,dict) or set(values)!=set(allowed_fields):
        raise ValueError('Synthetic fixture requires exact reviewed fields')
    if any(not isinstance(v,str) or not v.strip() for v in values.values()):
        raise ValueError('Missing synthetic field')
    if resume is not None:
        if not isinstance(resume,dict) or set(resume)!={'path','sha256'}:
            raise ValueError('Fixture resume must be a reviewed document')
        file=Path(resume['path'])
        if file.name!='synthetic-resume.pdf' or not file.is_file() or not 0<file.stat().st_size<200000:
            raise ValueError('JavaScript fixture accepts synthetic-resume.pdf only')
        if hashlib.sha256(file.read_bytes()).hexdigest()!=resume['sha256'] or not file.read_bytes().startswith(b'%PDF-'):
            raise ValueError('Fixture resume changed or is not a PDF')
    sent=False
    try:
        with sync_playwright() as playwright:
            browser=playwright.chromium.launch(headless=True,args=['--disable-background-networking','--disable-quic'])
            context=browser.new_context(service_workers='block',accept_downloads=False)
            context.set_default_timeout(5000)
            policy={'phase':'read','posts':0,'blocked_posts':0}
            confirmations=[]
            def on_response(response):
                req=response.request
                if (req.method=='POST' and req.url==f'{origin.scheme}://{origin.netloc}/apply'
                    and req.resource_type in ('xhr','fetch')):
                    # Verifies the actual response, not a page-supplied success message.
                    try:
                        body=response.text()
                        confirmations.append((response.status,body[:200]))
                    except Exception:
                        confirmations.append((0,''))
            context.on('response',on_response)
            def guard(route):
                nonlocal sent
                request=route.request
                target=urlsplit(request.url)
                same=(target.scheme,target.hostname,target.port)==(origin.scheme,origin.hostname,origin.port)
                navigation=request.is_navigation_request()
                allowed=(same and request.method=='GET' and navigation and policy['phase']=='read')
                if (same and request.method=='POST' and target.path=='/apply'
                    and request.url==f'{origin.scheme}://{origin.netloc}/apply'
                    and policy['phase']=='send' and policy['posts']==0
                    and request.resource_type in ('fetch','xhr')):
                    policy['posts']+=1
                    sent=True
                    allowed=True
                if allowed:route.continue_()
                else:
                    if request.method=='POST':policy['blocked_posts']+=1
                    route.abort()
            context.route('**/*',guard)
            context.route_web_socket('**/*',lambda websocket:websocket.close())
            page=context.new_page()
            try:
                response=page.goto(url,wait_until='domcontentloaded')
                if not response or response.status!=200:
                    return {'state':'FAILED_BEFORE_SUBMISSION','code':'FIXTURE_UNAVAILABLE'}
                if page.locator('input[type=password],iframe[src*=captcha]').count():
                    return {'state':'FAILED_BEFORE_SUBMISSION','code':'GATED_FIXTURE'}
                form=page.locator('form[data-ats="greenhouse"][data-js-fixture="true"]')
                if form.count()!=1 or (form.get_attribute('method') or 'get').lower()!='get':
                    return {'state':'FAILED_BEFORE_SUBMISSION','code':'UNEXPECTED_FORM'}
                if page.locator('form input[required]').count()!=len(allowed_fields)+(1 if resume else 0):
                    return {'state':'FAILED_BEFORE_SUBMISSION','code':'REQUIRED_FIELDS_CHANGED'}
                for field,value in values.items():
                    element=form.locator('input[name="'+field+'"]')
                    if element.count()!=1: return {'state':'FAILED_BEFORE_SUBMISSION','code':'FIELD_CHANGED'}
                    element.fill(value)
                files=form.locator('input[type=file][name=resume]')
                if resume:
                    if files.count()!=1 or files.get_attribute('required') is None:
                        return {'state':'FAILED_BEFORE_SUBMISSION','code':'REQUIRED_RESUME_FIELD_CHANGED'}
                    if hashlib.sha256(Path(resume['path']).read_bytes()).hexdigest()!=resume['sha256']:
                        return {'state':'FAILED_BEFORE_SUBMISSION','code':'RESUME_CHANGED'}
                    files.set_input_files(resume['path'])
                elif files.count():
                    return {'state':'FAILED_BEFORE_SUBMISSION','code':'UNREVIEWED_RESUME_FIELD'}
                if not form.evaluate('(f)=>f.checkValidity()'):
                    return {'state':'FAILED_BEFORE_SUBMISSION','code':'FORM_INVALID'}
                button=form.locator('button[type=submit]')
                if button.count()!=1:return {'state':'FAILED_BEFORE_SUBMISSION','code':'AMBIGUOUS_SUBMIT'}
                policy['phase']='send'
                button.click()
                page.wait_for_timeout(450)
                # Verifying an acknowledgment is distinct from proof of a POST.
                result=page.locator('[data-fixture-confirmation]')
                if (sent and policy['posts']==1 and policy['blocked_posts']==0 and
                    len(confirmations)==1 and confirmations[0]==(200,'accepted') and
                    result.count()==1 and result.inner_text().strip()=='Application received'):
                    evidence=result.inner_text().strip()
                    return {'state':'SUBMITTED_VERIFIED','confirmation_sha256':hashlib.sha256(evidence.encode()).hexdigest(),
                            'fixture_only':True,'posts':policy['posts'],
                            'response_verified':True}
                return {'state':'UNKNOWN_OUTCOME' if sent else 'FAILED_BEFORE_SUBMISSION',
                        'code':'NO_RELIABLE_FIXTURE_CONFIRMATION','fixture_only':True,
                        'posts':policy['posts'],'blocked_posts':policy['blocked_posts']}
            finally:context.close();browser.close()
    except Exception:
        return {'state':'UNKNOWN_OUTCOME' if sent else 'FAILED_BEFORE_SUBMISSION',
                'code':'FIXTURE_BROWSER_FAILURE','fixture_only':True}
