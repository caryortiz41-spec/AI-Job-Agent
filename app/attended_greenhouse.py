"""Attended Greenhouse browser prefill, NOT unattended employer submission.

This deliberately requires an individual click in the Genesis UI and a
prior external-application-history confirmation. It opens a VISIBLE browser
on Genesis, fills only explicitly saved and supported application facts,
and leaves submission/EEOC/employer-specific assertions to the candidate.
It never clicks submit, records Submitted, or retries a prior attempt.
"""
import argparse,hashlib,os,time,re
from pathlib import Path
from urllib.parse import urlsplit
from app.application_browser.engine import inspect_fields,safe_url,blockers,PreparationStopped
from app.application_browser.profile import field_key,SENSITIVE,ASSERTION_KEYS
from app.application_automation import ROOT
from app.application_pipeline_preflight import contact_answer_health
from app.controlled_submission import package,documents_intact
from app.database import engine
from app.supervised_offline_prepare import blockers as preflight_blockers
from app.workload_lock import exclusive_lock

HOSTS={'job-boards.greenhouse.io','boards.greenhouse.io'}
FILL={'first_name','last_name','email','phone','linkedin','website'}
DOCS={'resume','cover_letter'}

def assess(job_id,target=engine):
    """Pure read-only preflight; never returns candidate values."""
    checks=contact_answer_health()
    problems=preflight_blockers(job_id,target=target,contact_statuses=checks)
    with target.connect() as db:
        p=package(db,job_id)
    if p['platform']!='Greenhouse' or urlsplit(p['url']).hostname not in HOSTS:
        problems.append('Attended prefill currently supports Greenhouse only')
    if not {'first_name','last_name','email'}<=set(p['values']):
        problems.append('Verified name and email mappings missing')
    if 'resume' not in p['documents'] or not documents_intact(p):
        problems.append('Saved resume missing, changed or unverified')
    else:
        from app.application_readiness import _valid_pdf
        if not _valid_pdf(p['documents']['resume']['path'],ROOT/'resumes'):
            problems.append('Saved resume is not a valid, selectable PDF')
    if len(p.get('fields') or [])==0:problems.append('Prior application-form inspection missing')
    target_url=urlsplit(p['url'])
    slug=target_url.path.strip('/').split('/')[0]
    board=('https://'+target_url.netloc+'/'+slug
           if target_url.scheme=='https' and target_url.hostname in HOSTS
           and re.fullmatch(r'[a-zA-Z0-9_-]+',slug) else None)
    from app.auto_apply_capability_report import posting_alerts
    posting_warning=posting_alerts([{'id':job_id,'url':p['url']}]).get(job_id)
    safe_posting=('https://'+target_url.netloc+target_url.path
                  if target_url.scheme=='https' and target_url.hostname in HOSTS
                  and target_url.username is None and target_url.password is None
                  and target_url.path.startswith(('/',)) else None)
    return {'job_id':job_id,'company':p['company'],'title':p['title'],
            'official_posting_url':safe_posting,
            'official_board_url':board,'posting_warning':posting_warning,
            'can_launch':not problems,'issues':sorted(set(problems)),
            'live_submission_automatic':False,
            'browser_requires_person_to_review_and_submit':True,
            'candidate_values_included':False}

def prefill_visible(job_id,*,max_minutes=30):
    """A VISIBLE browser with human-submitted final form; no submit calls here."""
    from playwright.sync_api import sync_playwright
    with exclusive_lock('attended_greenhouse.lock') as acquired:
        if not acquired:raise ValueError('An attended browser session is already active')
        status=assess(job_id)
        if not status['can_launch']:
            raise ValueError('Preparation blocked: '+'; '.join(status['issues']))
        with engine.connect() as db:p=package(db,job_id)
        safe_url(p['url'])
        data=p['values'];documents=p['documents']
        for doc in documents.values():
            path=Path(doc['path'])
            if hashlib.sha256(path.read_bytes()).hexdigest()!=doc['sha256']:
                raise ValueError('Reviewed attachment changed before browser opening')
        if not os.getenv('DISPLAY'):
            raise ValueError('An interactive Genesis X11 desktop session is required')
        with sync_playwright() as pw:
            desktop_chrome=Path('/usr/bin/google-chrome')
            if not desktop_chrome.is_file():raise ValueError('Genesis Chrome is not installed')
            browser=pw.chromium.launch(headless=False,executable_path=str(desktop_chrome),
                args=['--disable-quic','--disable-background-networking'])
            context=browser.new_context(service_workers='block',accept_downloads=False,
                viewport={'width':1300,'height':920})
            context.set_default_navigation_timeout(25000)
            page=context.new_page()
            try:
                response=page.goto(p['url'],wait_until='domcontentloaded')
                if not response or response.status!=200 or urlsplit(page.url).hostname not in HOSTS:
                    raise PreparationStopped('Live job posting unavailable')
                page.wait_for_timeout(1000)
                restriction=blockers(page)
                # A human-controlled browser may display a standard CAPTCHA
                # for the candidate to solve. We do not inspect its content,
                # automate its answer, bypass it or click final Apply.
                if restriction and restriction[1]!='CAPTCHA/access restriction detected; no bypass attempted':
                    raise PreparationStopped('Employer authentication must be completed manually')
                if restriction and page.locator('iframe[src*="recaptcha"],iframe[src*="hcaptcha"],[data-sitekey]').count()==0:
                    raise PreparationStopped('Access restriction without a supported human challenge')
                form=page.locator('form#application-form.application--form')
                if form.count()!=1:raise PreparationStopped('Greenhouse form changed or not found')
                fields=inspect_fields(form)
                seen=set();filled=[];unknown=[]
                for f in fields:
                    key,_=field_key(dict(f,mapping=''))
                    identifier=' '.join(str(f.get(k,'')) for k in ('id','name','label','question'))
                    sensitive=bool(SENSITIVE.search(identifier)) or key in ASSERTION_KEYS
                    if sensitive or f['type'] in ('checkbox','radio','password'):
                        if f['required']:unknown.append('Manual required declaration')
                        continue
                    control=form.locator('[data-phase1-field="'+str(f['index'])+'"]')
                    if key in FILL and key in data and f['visible']:
                        if key in seen:continue
                        if f['type'] not in ('text','email','tel','url','textarea'):continue
                        control.fill(str(data[key]))
                        seen.add(key);filled.append(key)
                    elif key in DOCS and key in documents:
                        if key in seen:continue
                        if f['type']!='file':continue
                        doc=documents[key];path=Path(doc['path'])
                        if hashlib.sha256(path.read_bytes()).hexdigest()!=doc['sha256']:
                            raise PreparationStopped('Resume integrity check failed')
                        control.set_input_files(str(path));seen.add(key);filled.append(key)
                    elif f['required']:unknown.append('Unresolved required field')
                if not {'first_name','last_name','email'}<=set(filled):
                    raise PreparationStopped('Required identity fields were not prefilled')
                # Human is responsible for every unknown field, declaration,
                # verification prompt, and final Apply button. Do not click.
                page.evaluate('''(message)=>{
                    const banner=document.createElement('div');
                    banner.id='genesis-attended-prefill-banner';
                    banner.textContent=message;
                    banner.setAttribute('role','status');
                    banner.style.cssText='position:sticky;top:0;z-index:2147483647;background:#fff3cd;color:#202020;padding:14px 18px;border:2px solid #c68b00;font:600 16px Arial,sans-serif;';
                    document.body.prepend(banner);
                }''', 'GENESIS: Information prefilled locally. REVIEW every answer and declaration. Nothing has been submitted by Genesis. Click Apply yourself only if you agree.')
                print('ATTENDED_GREENHOUSE_STARTED',job_id,'human_captcha_may_be_required',bool(restriction),'field_types',','.join(sorted(filled)),
                      'unresolved_required_count',len(unknown),'SUBMITTED_BY_GENESIS',False,flush=True)
                until=time.monotonic()+max_minutes*60
                while time.monotonic()<until and not page.is_closed():
                    time.sleep(.4)
                print('ATTENDED_GREENHOUSE_SESSION_ENDED',job_id,
                      'NOTE: check employer confirmation manually; Genesis did not submit',flush=True)
            finally:
                context.close();browser.close()

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--job-id',type=int,required=True)
    args=parser.parse_args()
    prefill_visible(args.job_id)
