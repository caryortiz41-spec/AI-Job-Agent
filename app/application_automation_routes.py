"""Manual Phase 1 controls; no submission endpoint exists."""
from pathlib import Path
from fastapi import APIRouter,Depends,Request,Form,HTTPException,UploadFile,File
from fastapi.responses import RedirectResponse,HTMLResponse,FileResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import text
from app import application_automation as automation
from app import application_compatibility as compatibility
from app import application_autonomy as autonomy,cover_letters
from app import application_readiness as readiness
from app.queue_routes import same_origin

router=APIRouter(prefix='/automatic-applications',dependencies=[Depends(same_origin)])
templates=Jinja2Templates(directory=str(automation.ROOT/'app/templates'))

@router.get('',response_class=HTMLResponse)
def index(request:Request,view:str="all"):
    if view not in ('all','prepared','covers','attention','history','cover-history'):raise HTTPException(400,'Unknown application view')
    if view in ('prepared','covers','attention','cover-history'):
        from app.card_views import records
        with automation.engine.connect() as db:items=records(db,view)
        return templates.TemplateResponse(request=request,name='application_card_results.html',context={'view':view,'results':items})
    with automation.engine.connect() as db:
        history_items=[dict(r) for r in db.execute(text('SELECT * FROM browser_applications ORDER BY id DESC')).mappings()] if view=='history' else None
        submitted=[dict(row) for row in db.execute(text("SELECT id,company,status,submitted_at FROM application_history WHERE lower(status) IN ('submitted','uncertain') ORDER BY id DESC LIMIT 30")).mappings()]
        compatibility_jobs=compatibility.eligible(db)
        compatibility_items=compatibility.rows(db)
    candidates=automation.candidates()
    from app.auto_apply_capability_report import posting_alerts
    posting_warnings=posting_alerts(candidates)
    latest=readiness.latest_for_jobs([row['id'] for row in candidates],db_engine=automation.engine)
    compatibility_by_job={row['job_id']:row for row in compatibility_items if row.get('job_id')}
    for row in candidates:
        result=latest.get(row['id'])
        inspection=compatibility_by_job.get(row['id'])
        row['readiness']=result
        row['compatibility_score']=result.get('technical_compatibility_score') if result else (inspection or {}).get('compatibility_score')
        row['compatibility_status']=result.get('compatibility_status') if result else ((inspection or {}).get('category') or 'Not inspected')
    from app.application_attention import overview,category_counts
    from app.verified_auto_apply_policy import snapshot as auto_snapshot
    from app.verified_auto_apply import candidates as auto_candidates
    auto_policy=auto_snapshot()
    auto_ready_count=len(auto_candidates()) if auto_policy['enabled'] else 0
    attention_counts=category_counts(overview(automation.engine))
    return templates.TemplateResponse(request=request,name='automatic_applications.html',context={'items':history_items if view=='history' else automation.rows(),'candidates':candidates,'readiness_assessments':readiness.recent(),'source':automation.candidate_source(),'answers':automation.answers(),'submitted':submitted,'compatibility_jobs':compatibility_jobs,'compatibility_items':compatibility_items,'compatibility_batches':compatibility.batches(),'autonomy':autonomy.snapshot(),'cover_letters':cover_letters.history(),'attention_counts':attention_counts,'auto_policy':auto_policy,'auto_ready_count':auto_ready_count,'posting_warnings':posting_warnings})


@router.post('/choice/{job_id}/skip')
def simple_skip(job_id:int):
    """A deliberate No action removes the job from the active shortlist.

    Never claims the user applied, never touches automatic-submit permissions.
    """
    from app import job_dismissal
    try:
        job_dismissal.change(job_id,True)
    except ValueError as exc:
        raise HTTPException(400,str(exc))
    return RedirectResponse('/automatic-applications?skipped=1',status_code=303)


@router.post('/readiness/{job_id}')
def assess_readiness(job_id:int):
    try:readiness.assess_and_store(job_id,db_engine=automation.engine)
    except ValueError as exc:raise HTTPException(400,str(exc))
    return RedirectResponse('/automatic-applications#application-readiness',status_code=303)


@router.post('/readiness/{job_id}/external-history')
def record_external_history(job_id:int,decision:str=Form(...),confirmation:str=Form(''),review_return:bool=Form(False)):
    try:
        readiness.migrate(automation.engine)
        readiness.record_external_history_review(job_id,decision,confirmation=='confirmed',db_engine=automation.engine)
        readiness.assess_and_store(job_id,db_engine=automation.engine)
    except ValueError as exc:raise HTTPException(400,str(exc))
    return RedirectResponse((f'/applications/supervised-review/{job_id}?message=History+review+saved#history-confirmation' if review_return else '/automatic-applications#application-readiness'),status_code=303)

@router.post('/prepare')
def prepare(job_id:int=Form(...),confirmed:bool=Form(False)):
    # A deliberate same-origin Prepare button authorizes a local attempt; no final submission exists.
    try:
        id=automation.create(job_id)
        # Validate resume/readiness synchronously so missing input is visible instead of swallowed.
        with automation.engine.connect() as db:automation.selected_resume(db,job_id)
        automation.launch(id,True)
    except ValueError as exc:raise HTTPException(400,str(exc))
    return RedirectResponse(f'/automatic-applications/{id}',status_code=303)

@router.get('/questions',response_class=HTMLResponse)
def questions(request:Request):
    from app.application_questions import inbox,review_summary,draft_status_summary
    items=inbox(automation.engine,source=automation.candidate_source(),answers=automation.answers())
    from app.question_answer_review import approval_statuses, fingerprint, valid_prompt
    approved=approval_statuses(automation.engine,items)
    for item in items:
        prompt=item.get('review_prompt')
        item['draft_approved_locally']=bool(approved.get((item['application_id'],fingerprint(prompt)))) if valid_prompt(prompt) else False
    return templates.TemplateResponse(request=request,name='application_questions.html',context={'questions':items,'summary':review_summary(items),
                 'draft_summary':draft_status_summary(items)})

@router.get('/questions/attention',response_class=HTMLResponse)
def attention_overview(request:Request,category:str="all"):
    """Consolidated read-only application review, no employer contact."""
    from app.application_attention import overview,FILTERS,category_counts
    if category not in FILTERS:raise HTTPException(400,'Unknown attention filter')
    all_items=overview(automation.engine)
    counts=category_counts(all_items)
    visible=all_items if category=='all' else [item for item in all_items if item['category']==category]
    return templates.TemplateResponse(request=request,name='application_attention_overview.html',
        context={'items':visible,'counts':counts,'selected_category':category})


@router.get('/questions/progress-history',response_class=HTMLResponse)
def attention_progress_history(request:Request,status:str='all'):
    """Read-only audit-backed review history; never employer submissions."""
    if status not in ('all','outstanding','cleared'):
        raise HTTPException(400,'Unknown review progress filter')
    from app.application_attention import overview,progress_history,review_progress,progress_timeline
    outstanding=overview(automation.engine)
    records=progress_history(automation.engine,outstanding)
    visible=[item for item in records if status=='all' or
        (status=='outstanding' and item['status']=='Outstanding') or
        (status=='cleared' and item['status']=='Locally cleared')]
    timeline=progress_timeline(automation.engine,[item['application_id'] for item in visible])
    return templates.TemplateResponse(request=request,name='application_review_progress_history.html',
        context={'items':visible,'progress':review_progress(automation.engine,outstanding),
                 'timeline':timeline,'selected_status':status})


@router.get('/questions/offline-readiness',response_class=HTMLResponse)
def offline_question_readiness(request:Request):
    """Read-only per-application synthetic readiness, never real form validation."""
    from app.application_questions import inbox
    from app.application_browser.offline_readiness_report import report
    from urllib.parse import urlencode
    items=inbox(automation.engine)
    grouped={}
    for item in items:
        application_id=item['application_id']
        entry=grouped.setdefault(application_id,{'application_id':application_id,
            'company':item.get('company'),'title':item.get('title'),'synthetic_fields':[],
            'other_manual_issues':0,'review_links':[]})
        if item.get('review_prompt'):
            entry['synthetic_fields'].append({'prompt':item['review_prompt'],'type':'textarea'})
            entry['review_links'].append({'label':'Review exact question',
                'url':'/automatic-applications/questions/drafts?'+urlencode({
                    'application_id':application_id,'prompt':item['review_prompt']})})
        else:
            entry['other_manual_issues']+=1
    rows=[]
    for entry in grouped.values():
        fields=entry.pop('synthetic_fields')
        if fields and len(fields)<=10:
            assessment=report(automation.engine,entry['application_id'],fields)
            entry['ready']=assessment['ready']
            entry['manual_review']=assessment['manual_review']+entry['other_manual_issues']
            entry['total']=assessment['total']+entry['other_manual_issues']
            entry['missing_approval']=assessment['missing_approval']
            entry['unsupported_control']=assessment['unsupported_control']
            entry['manual_attention']=assessment['manual_attention']+entry['other_manual_issues']
            entry['question_checks']=assessment['fields']
        else:
            entry['ready']=0
            entry['manual_review']=len(fields)+entry['other_manual_issues']
            entry['total']=entry['manual_review']
            entry['missing_approval']=0
            entry['unsupported_control']=0
            entry['manual_attention']=entry['manual_review']
            entry['question_checks']=[{'field_number':i+1,'status':'manual_review',
                'reason':'Too many questions for offline assessment'} for i in range(len(fields))]
        # A checklist item is complete only for the narrow local draft check;
        # employer validation always remains a separate, unfinished task.
        entry['checklist']=[{'label':'Review question '+str(check['field_number']),
            'complete':check['status']=='ready','detail':check['reason'],
            'url':entry['review_links'][check['field_number']-1]['url']
                if check['field_number']<=len(entry['review_links']) else None}
            for check in entry['question_checks']]
        if entry['other_manual_issues']:
            entry['checklist'].append({'label':'Resolve other manual or authentication issues',
                'complete':False,'detail':str(entry['other_manual_issues'])+' issue(s) require review',
                'url':'/automatic-applications/questions'})
        entry['checklist'].append({'label':'Validate actual employer form and required controls',
            'complete':False,'detail':'Never verified by offline simulation',
            'url':'/automatic-applications/'+str(entry['application_id'])})
        entry['review_links']=entry['review_links'][:10]
        # Never claim the actual employer form is prepared. We have not checked
        # its current control types, required fields, or dynamic dependencies.
        # Actual control metadata was not captured in the safe prompt inbox.
        # These are unverified controls, not confirmed unsupported types.
        # A status recommendation only: never triggers preparation, browser I/O,
        # state transitions, or submission. Real employer validation is pending.
        entry['ready_for_repreparation']=bool(fields) and len(fields)<=10 and (
            entry['ready']==len(fields) and entry['other_manual_issues']==0 and
            entry['manual_review']==0)
        entry['control_type_unverified']=len(fields)
        entry['real_form_verified']=False
        rows.append(entry)
    from app.application_retry_history import history
    past=history(automation.engine,[row['application_id'] for row in rows])
    for row in rows:
        row['retry_history']=past.get(row['application_id'],[])
        for attempt in row['retry_history']:
            attempt['review_url']=('#review-checklist-'+str(row['application_id'])
                if attempt['review_label'] in ('Review current questions','Review outstanding questions')
                else '/automatic-applications/'+str(row['application_id']))
    return templates.TemplateResponse(request=request,name='application_offline_readiness.html',
        context={'reports':rows})

def _repreparation_allowed(engine,application_id):
    """Recompute local readiness from the database; UI status is not authority."""
    from app.application_questions import inbox
    from app.application_browser.offline_readiness_report import report
    if not isinstance(application_id,int) or application_id<=0:
        raise ValueError('Invalid application')
    items=[item for item in inbox(engine) if item['application_id']==application_id]
    if not items or any(not item.get('review_prompt') for item in items):
        raise ValueError('Unresolved manual or authentication questions require review')
    if len(items)>10:
        raise ValueError('Too many questions for offline readiness checks')
    assessment=report(engine,application_id,[{'prompt':item['review_prompt'],'type':'textarea'} for item in items])
    if not assessment['fully_prepared']:
        raise ValueError('Local answer approvals are incomplete or have changed')
    return True


@router.post('/questions/reprepare')
def reprepare(application_id:int=Form(...),confirmed:bool=Form(False)):
    """Explicit manual retry of preparation only; never authorizes submission."""
    if not confirmed:
        raise HTTPException(400,'Confirm the manual preparation retry')
    try:
        _repreparation_allowed(automation.engine,application_id)
        with automation.engine.connect() as db:
            row=db.execute(text('SELECT job_id,state FROM browser_applications WHERE id=:id'),
                {'id':application_id}).mappings().first()
            if not row or row['state']!='Awaiting User Information':
                raise ValueError('Application state changed; review before retrying')
            automation.job_ready(db,row['job_id'])
            automation.selected_resume(db,row['job_id'])
        automation.launch(application_id,confirmed=True)
    except ValueError as exc:
        raise HTTPException(400,str(exc))
    return RedirectResponse(f'/automatic-applications/{application_id}',status_code=303)


@router.get('/questions/approval-queue',response_class=HTMLResponse)
def question_approval_queue(request:Request):
    from app.application_questions import inbox,approval_queue
    items=inbox(automation.engine,source=automation.candidate_source(),answers=automation.answers())
    return templates.TemplateResponse(request=request,name='application_question_approval_queue.html',
        context={'queue':approval_queue(items)})

@router.get('/questions/drafts',response_class=HTMLResponse)
def question_drafts(request:Request,application_id:int,prompt:str,suggestion_id:int|None=None):
    from app import question_answer_review as review
    from app.application_questions import inbox
    items=inbox(automation.engine)
    if not any(item['application_id']==application_id and item['review_prompt']==prompt for item in items):
        raise HTTPException(404,'Question is no longer awaiting review')
    try:
        revisions=review.history(automation.engine,application_id,prompt)
        readiness=review.local_preparation_preview(automation.engine,application_id,prompt)
        suggestions=review.exact_prompt_suggestions(automation.engine,application_id,prompt)
        copied=review.select_suggestion(automation.engine,application_id,prompt,suggestion_id) if suggestion_id is not None else None
        if suggestion_id is not None and copied is None:raise HTTPException(404,'Suggestion is unavailable')
    except ValueError as exc:raise HTTPException(400,str(exc))
    return templates.TemplateResponse(request=request,name='application_question_drafts.html',
        context={'application_id':application_id,'prompt':prompt,'revisions':revisions,'suggestions':suggestions,'copied':copied,'readiness':readiness})

@router.post('/questions/draft')
def save_question_draft(application_id:int=Form(...),prompt:str=Form(...),answer:str=Form(...),confirmed:bool=Form(False)):
    from app import question_answer_review as review
    try:
        if not confirmed:raise ValueError('Confirm you reviewed this exact answer')
        review.migrate(automation.engine)
        review.save(automation.engine,application_id,prompt,answer,approved=True)
    except ValueError as exc:raise HTTPException(400,str(exc))
    from urllib.parse import urlencode
    return RedirectResponse('/automatic-applications/questions/drafts?'+urlencode({
        'application_id':application_id,'prompt':prompt,'saved':'1'})+'#review-answer-editor',
        status_code=303)

@router.get('/contact-confirmations',response_class=HTMLResponse)
def contact_confirmations(request:Request):
    """Privacy-preserving contact-answer reauthorization form, no saved values in GET."""
    from app.application_pipeline_preflight import contact_answer_health
    statuses=contact_answer_health()
    return templates.TemplateResponse(request=request,name='contact_confirmations.html',
        context={'statuses':{row['key']:row['status'] for row in statuses}})


@router.post('/contact-confirmations/save')
def save_contact_confirmation(field_key:str=Form(...),value:str=Form(...),confirmed:bool=Form(False),review_job_id:int=Form(0)):
    if field_key not in ('email','phone','linkedin'):
        raise HTTPException(400,'Only contact fields can be confirmed here')
    if review_job_id:
        with automation.engine.connect() as db:
            if not db.execute(text('SELECT id FROM jobs WHERE id=:id'),{'id':review_job_id}).scalar():
                raise HTTPException(400,'Invalid review job')
    try:automation.save_answer(field_key,value,'',confirmed)
    except ValueError as exc:raise HTTPException(400,str(exc))
    if review_job_id:
        return RedirectResponse(f'/applications/supervised-review/{review_job_id}?message=Contact+confirmation+saved#contact-confirmations',status_code=303)
    return RedirectResponse('/automatic-applications/contact-confirmations?message=Confirmation+saved#confirm-'+field_key,status_code=303)


@router.post('/answers')
def answer(field_key:str=Form(...),value:str=Form(''),fact_key:str=Form(''),confirmed:bool=Form(False)):
    try:automation.save_answer(field_key,value,fact_key,confirmed)
    except ValueError as exc:raise HTTPException(400,str(exc))
    return RedirectResponse('/settings?message=Documented+answer+saved#career-profile',status_code=303)

@router.get('/{id}',response_class=HTMLResponse)
def review(request:Request,id:int):
    try:context=automation.detail(id)
    except ValueError as exc:raise HTTPException(404,str(exc))
    return templates.TemplateResponse(request=request,name='automatic_application_review.html',context=context)

@router.post('/{id}/cover-letter')
def cover_letter(id:int,document:UploadFile=File(...),confirmed:bool=Form(False)):
    try:automation.save_cover_letter(id,document.file.read(5*1024*1024+1),confirmed)
    except ValueError as exc:raise HTTPException(400,str(exc))
    finally:document.file.close()
    return RedirectResponse(f'/automatic-applications/{id}',status_code=303)

@router.post('/{id}/{action}')
def action(id:int,action:str,confirmed:bool=Form(False)):
    # Deliberate same-origin action buttons replace repetitive preparation confirmations.
    try:
        if action=='retry':automation.launch(id,True)
        elif action=='recover':automation.recover(id)
        elif action=='manual':automation.manual(id)
        else:raise HTTPException(404,'No such preparation action; submission is disabled')
    except ValueError as exc:raise HTTPException(400,str(exc))
    return RedirectResponse(f'/automatic-applications/{id}',status_code=303)

@router.get('/{id}/diagnostic/screenshot')
def screenshot(id:int):
    try:row=automation.detail(id)['application']
    except ValueError as exc:raise HTTPException(404,str(exc))
    directory=row.get('artifact_directory')
    if not directory:raise HTTPException(404,'No diagnostic image')
    path=(Path(directory)/'redacted-status.png').resolve()
    if not path.is_relative_to(automation.ARTIFACTS.resolve()) or not path.is_file():raise HTTPException(404,'No safe diagnostic image')
    return FileResponse(path,media_type='image/png')
