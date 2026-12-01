"""Isolated ID-driven Greenhouse-like React fixture executor (synthetic only).

Does not support public employer URLs, real candidate values, or live release.
Exercises the ID-label mapping, reviewed PDF hash, one-fetch-post restriction,
and independent server + DOM confirmation for future adapter development.
"""
import hashlib,re
from pathlib import Path
from urllib.parse import urlsplit
from app.application_browser.engine import inspect_fields
from app.application_browser.profile import field_key,SENSITIVE,ASSERTION_KEYS

REQUIRED={'first_name','last_name','email','resume'}
SYNTHETIC={'first_name':'Test','last_name':'Candidate','email':'test@example.invalid'}

def simulate(url,resume):
    from playwright.sync_api import sync_playwright
    parsed=urlsplit(url)
    if parsed.scheme!='http' or parsed.hostname!='127.0.0.1' or not parsed.port or parsed.path!='/job':
        raise ValueError('ID-driven JavaScript executor accepts only local loopback mock job')
    pdf=Path(resume)
    if pdf.name!='synthetic-resume.pdf' or not pdf.is_file() or not pdf.read_bytes().startswith(b'%PDF-'):
        raise ValueError('Only synthetic-resume.pdf can be used by this mock')
    digest=hashlib.sha256(pdf.read_bytes()).hexdigest()
    if pdf.stat().st_size>200000:raise ValueError('Synthetic PDF too large')
    sent=False
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,args=['--disable-background-networking','--disable-quic'])
        context=browser.new_context(service_workers='block',accept_downloads=False)
        context.set_default_timeout(4000)
        state={'phase':'read','posts':0,'blocked_posts':0,'responses':[]}
        def on_response(response):
            request=response.request
            if request.method=='POST' and request.url==urlsplit(url)._replace(path='/apply',query='',fragment='').geturl():
                try:state['responses'].append((response.status,response.text()[:100]))
                except Exception:state['responses'].append((0,''))
        context.on('response',on_response)
        def guard(route):
            nonlocal sent
            req=route.request
            dest=urlsplit(req.url)
            same=(dest.scheme,dest.hostname,dest.port)==(parsed.scheme,parsed.hostname,parsed.port)
            allow=same and req.method=='GET' and req.is_navigation_request() and state['phase']=='read'
            if (same and req.method=='POST' and req.url==f'http://127.0.0.1:{parsed.port}/apply'
                and req.resource_type in ('xhr','fetch') and state['phase']=='send' and state['posts']==0):
                state['posts']+=1;sent=True;allow=True
            if allow:route.continue_()
            else:
                if req.method=='POST':state['blocked_posts']+=1
                route.abort()
        context.route('**/*',guard)
        context.route_web_socket('**/*',lambda ws:ws.close())
        page=context.new_page()
        try:
            response=page.goto(url,wait_until='domcontentloaded')
            if not response or response.status!=200:raise ValueError('Local mock unavailable')
            form=page.locator('form#application-form.application--form[data-local-mock="true"]')
            if form.count()!=1:raise ValueError('Expected local Greenhouse-like React form')
            fields=inspect_fields(form)
            mapped={};unknown=[];sensitive=[]
            for field in fields:
                key,reason=field_key(dict(field,mapping=''))
                if SENSITIVE.search(' '.join(str(field.get(k,'')) for k in ('name','id','label','question'))):
                    sensitive.append(field['id']);continue
                if field['required'] and (key not in REQUIRED):unknown.append(field['id'])
                if key in REQUIRED:
                    if key in mapped:raise ValueError('Ambiguous duplicate required field')
                    mapped[key]=field
            if sensitive or unknown:raise ValueError('Sensitive or unrecognized required form controls')
            if set(mapped)!=REQUIRED:raise ValueError('Expected exact synthetic contact and PDF fields')
            for key in ('first_name','last_name','email'):
                target=form.locator('[data-phase1-field="'+str(mapped[key]['index'])+'"]')
                if mapped[key]['type'] not in ('text','email'):raise ValueError('Unexpected contact input type')
                target.fill(SYNTHETIC[key])
            file_target=form.locator('[data-phase1-field="'+str(mapped['resume']['index'])+'"]')
            if mapped['resume']['type']!='file':raise ValueError('Expected attachment')
            if hashlib.sha256(pdf.read_bytes()).hexdigest()!=digest:raise ValueError('Synthetic resume changed')
            file_target.set_input_files(str(pdf))
            if not form.evaluate('(f)=>f.checkValidity()'):raise ValueError('Mock form invalid')
            button=form.locator('button[type=submit]')
            if button.count()!=1:raise ValueError('Ambiguous submission button')
            state['phase']='send'
            button.click();page.wait_for_timeout(500)
            confirmation=page.locator('[data-fixture-confirmation]')
            verified=(sent and state['posts']==1 and state['blocked_posts']==0
                      and state['responses']==[(200,'accepted')]
                      and confirmation.count()==1
                      and confirmation.inner_text().strip()=='Application received')
            return {'state':'SUBMITTED_VERIFIED' if verified else 'UNKNOWN_OUTCOME',
                    'mock_only':True,'posts':state['posts'],'blocked_posts':state['blocked_posts'],
                    'confirmation_verified':bool(verified)}
        except Exception:
            return {'state':'UNKNOWN_OUTCOME' if sent else 'FAILED_BEFORE_SUBMISSION',
                    'mock_only':True,'posts':state['posts'],'blocked_posts':state['blocked_posts']}
        finally:context.close();browser.close()
