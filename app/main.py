import sqlite3
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select,func
from sqlalchemy.orm import load_only

from app.database import SessionLocal, Base, engine
from app.models import Job
from app import application_queue as supervised_queue
from app.queue_routes import router as queue_router, same_origin
from app import job_dismissal
from app import application_automation
from app.application_compatibility_routes import router as compatibility_router
from app.autonomy_routes import router as autonomy_router
from app.ui_routes import router as ui_router
from app.master_resume_routes import router as master_resume_router
from app.ui_context import overview as dashboard_overview
from app import application_lifecycle as lifecycle_tracking
from app import job_pagination
from app.job_queues import populations as job_populations, QUEUES, REPORTED_STATUSES, followup_buckets
from app.application_automation_routes import router as application_automation_router
from app import daily_email_reports, daily_email_delivery
from app.daily_email_routes import router as daily_email_router
from app import weekly_reports as activity_reports
from app.weekly_report_routes import router as weekly_report_router
from app.application_links import https_application_url
from app.automation_reliability import health as automation_health
from app.backups import backup_database
from app.application_eligibility import inspect_eligible_jobs

def get_preliminary_matches(limit=200):
    from sqlalchemy import text
    with SessionLocal() as db:
        return [dict(row) for row in db.execute(text("""
            SELECT j.id, j.title, j.company, j.location, j.url,
                   j.salary_min, j.salary_max, v.attempted_score, v.review_reason
            FROM match_verifications v JOIN jobs j ON j.id = v.job_id
            WHERE v.status = 'needs_review' AND v.attempted_score IS NOT NULL AND j.dismissed_at IS NULL
            ORDER BY v.attempted_score DESC, j.id DESC LIMIT :limit
        """), {"limit": limit}).mappings()]


app = FastAPI(title="AI Job Agent")
from app.attended_greenhouse_routes import router as attended_greenhouse_router
app.include_router(attended_greenhouse_router)
from app.release_acceptance_routes import router as release_acceptance_router
app.include_router(release_acceptance_router)

@app.get('/qualification-review/{job_id}',response_class=HTMLResponse)
def qualification_review(request:Request,job_id:int):
    """Read-only evidence checklist sourced from the saved official description."""
    from app.qualification_review_brief import brief
    with SessionLocal() as db:
        job=db.get(Job,job_id)
        if job is None:raise HTTPException(404,'Job not found')
        item=brief(job)
    return templates.TemplateResponse(request=request,name='qualification_review_brief.html',
        context={'item':item})


@app.post('/applications/supervised-review/{job_id}/prepare-offline',dependencies=[__import__('fastapi').Depends(__import__('app.controlled_submission_routes',fromlist=['strict_origin']).strict_origin)])
def supervised_prepare_offline(job_id:int,confirmed:bool=__import__('fastapi').Form(False)):
    """User-started offline preparation only; never employer submission."""
    from fastapi.responses import RedirectResponse
    from app.supervised_offline_prepare import begin
    try:application_id=begin(job_id,confirmed)
    except ValueError as exc:raise HTTPException(400,str(exc))
    return RedirectResponse(f'/automatic-applications/{application_id}',status_code=303)


@app.get('/applications/supervised-review/{job_id}',response_class=HTMLResponse)
def supervised_application_review(request:Request,job_id:int):
    """Fresh read-only application package overview; never authorizes submission."""
    from app.controlled_submission import package
    from app.supervised_pilot_checklist import summarize_package
    from app.application_pipeline_preflight import contact_answer_health
    if job_id<=0:raise HTTPException(404,'Job not found')
    with engine.connect() as db:
        from sqlalchemy import text
        exists=db.execute(text('SELECT id FROM jobs WHERE id=:id'),{'id':job_id}).scalar()
        if not exists:raise HTTPException(404,'Job not found')
        try:
            item=summarize_package(job_id,package(db,job_id),contact_answer_health())
        except ValueError as exc:
            raise HTTPException(400,str(exc))
    from app.offline_preparation_preview import assess as offline_preview_assess
    offline_preview=offline_preview_assess(job_id)
    # Show the latest explicit transport diagnostic without performing network
    # inspection on page load or presenting an old result as authorization.
    from app.native_form_capability import OUTPUT as transport_report
    import json
    transport=None
    try:
        if transport_report.is_file():
            saved=json.loads(transport_report.read_text(encoding='utf-8'))
            transport=next((x for x in saved.get('jobs',[]) if x.get('job_id')==job_id),None)
    except (OSError,ValueError,TypeError):
        transport=None
    from app.greenhouse_structure_audit import OUTPUT as greenhouse_audit_path
    greenhouse_audit=None
    try:
        if greenhouse_audit_path.is_file():
            saved=json.loads(greenhouse_audit_path.read_text(encoding='utf-8'))
            if saved.get('job_id')==job_id and saved.get('mode')=='anonymous_static_get_only':
                greenhouse_audit=saved.get('audit')
    except (OSError,ValueError,TypeError):
        greenhouse_audit=None
    # Persisted anonymous React-DOM inspection only; no live browser work
    # or candidate data on this GET request.
    from app.greenhouse_js_readiness import OUTPUT as js_readiness_path
    js_readiness=None
    try:
        if job_id==71 and js_readiness_path.is_file():
            report=json.loads(js_readiness_path.read_text(encoding='utf-8'))
            if (report.get('mode')=='anonymous_read_only_live_dom' and
                report.get('posting_url')==item.get('posting_url') and
                report.get('private_values_entered') is False):
                js_readiness=report
    except (OSError,ValueError,TypeError):
        js_readiness=None
    # Synthetic-only hydrated staging report; never employer submission proof.
    from app.greenhouse_react_offline_bridge import OUTPUT as offline_bridge_path
    offline_bridge=None
    try:
        if job_id==71 and offline_bridge_path.is_file():
            bridge=json.loads(offline_bridge_path.read_text(encoding='utf-8'))
            if (bridge.get('mode')=='hydrated_live_form_offline_synthetic' and
                bridge.get('posting_url')==item.get('posting_url') and
                bridge.get('candidate_values_entered') is False and
                bridge.get('submitted') is False):
                offline_bridge=bridge
    except (OSError,ValueError,TypeError):
        offline_bridge=None
    from app.resume_history import latest_completed_resume
    from app.application_readiness import _valid_pdf,ROOT as resume_root
    from app.application_links import https_application_url
    handoff={'official_posting_url':https_application_url(item.get('posting_url')),
             'resume_download_url':None,'resume_available':False}
    try:
        latest=latest_completed_resume(job_id)
        if latest and _valid_pdf(latest[1],resume_root/'resumes'):
            handoff['resume_download_url']=f'/jobs/{job_id}/resume/download/pdf'
            handoff['resume_available']=True
    except (ValueError,OSError):pass
    from app.supervised_offline_prepare import blockers as preparation_blockers
    preparation_issues=preparation_blockers(job_id)
    with engine.connect() as db:
        latest_preparation=db.execute(text('SELECT id,state FROM browser_applications WHERE job_id=:id ORDER BY id DESC LIMIT 1'),{'id':job_id}).mappings().first()
    return templates.TemplateResponse(request=request,name='supervised_pilot_review.html',context={'item':item,'transport':transport,'greenhouse_audit':greenhouse_audit,'js_readiness':js_readiness,'offline_bridge':offline_bridge,'handoff':handoff,
        'preparation_issues':preparation_issues,'offline_preview':offline_preview,'latest_preparation':dict(latest_preparation) if latest_preparation else None})


@app.get('/application-readiness-report', response_class=HTMLResponse)
def application_readiness_report(request:Request):
    """Fresh read-only readiness snapshot; disk file remains a daily audit snapshot."""
    from app import daily_application_readiness
    report=None
    try:
        report=daily_application_readiness.snapshot()
    except (ValueError, OSError, RuntimeError):
        # Never display an outdated disk snapshot as if it is current.
        report=None
    return templates.TemplateResponse(request=request,name='daily_application_readiness.html',context={'report':report})

from app.controlled_submission_routes import router as controlled_submission_router
app.include_router(controlled_submission_router)
from app.makemymove_routes import router as relocation_router
app.include_router(relocation_router)
from app.verified_auto_apply_routes import router as verified_auto_apply_router
app.include_router(verified_auto_apply_router)
from app.manual_application_routes import router as manual_application_router
app.include_router(manual_application_router)
app.include_router(queue_router)
app.include_router(weekly_report_router)
app.include_router(daily_email_router)
app.include_router(application_automation_router)
app.include_router(compatibility_router)
app.include_router(autonomy_router)
app.include_router(ui_router)
app.include_router(master_resume_router)
app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="app/templates")

Base.metadata.create_all(bind=engine)


@app.get("/", response_class=HTMLResponse)
@app.get("/jobs", response_class=HTMLResponse)
def dashboard(
    request: Request,
    q: str = "",
    category: str = "",
    remote: bool = False,
    min_salary: int = 0,
    sort: str = "newest",
    status: str = "",
    scope: str = "active",
    queue: str = "",
    page: int = 1,
    page_size: str = "",
    min_match: int = 0,
    followup: str = "",
    lifecycle: str = "",
):
    if lifecycle and lifecycle not in lifecycle_tracking.FILTERS:raise HTTPException(400,'Unknown application lifecycle')
    min_salary = max(0, min_salary)
    min_match=max(0,min_match)
    if followup and followup not in ('overdue','today','upcoming'):raise HTTPException(400,'Unknown follow-up filter')
    if queue and queue not in QUEUES:raise HTTPException(400,'Unknown job queue')
    queue_view=queue or ('all' if scope=='all' else ('applied' if lifecycle or status.casefold() in REPORTED_STATUSES else 'active'))
    scope='all' if queue_view=='all' else 'active'
    requested_page_size=page_size

    with SessionLocal() as db:
        db.connection().exec_driver_sql('BEGIN')
        all_jobs = db.scalars(select(Job).options(load_only(Job.id,Job.title,Job.company,Job.location,Job.url,Job.status,Job.category,Job.dismissed_at,Job.applied_date,Job.follow_up_date,Job.match_score,Job.created_at,Job.salary_min,Job.salary_max))).all()
        overview = dashboard_overview(db)
        populations = job_populations(db,all_jobs)
        lifecycle_settings=lifecycle_tracking.settings()
        lifecycles=lifecycle_tracking.for_jobs(db,lifecycle_settings['threshold_days'])
        lifecycle_summary=lifecycle_tracking.summary(lifecycles)
        queue_items = supervised_queue.rows(db, limit=5)
        weekly_report_history = activity_reports.report_history(db)[:5]
        browser_applications = application_automation.rows(db)[:5]
        daily_email_history = daily_email_reports.history(db)[:5]
        daily_email_status = daily_email_delivery.dashboard_status(db)
        try:weekly_master_available=bool(activity_reports.master_workbook_path())
        except ValueError:weekly_master_available=False

        followups=followup_buckets(all_jobs)
        overdue_followups=followups['overdue']
        today_followups=followups['today']
        upcoming_followups=followups['upcoming']
        jobs = list(all_jobs)
        if lifecycle and lifecycle!='all':jobs=[job for job in jobs if job.id in lifecycles and lifecycle_tracking.matches(lifecycles[job.id],lifecycle)]
        if min_match:jobs=[job for job in jobs if job.match_score is not None and job.match_score>=min_match]
        if followup:
            ids={job.id for job in followups[followup]}
            jobs=[job for job in jobs if job.id in ids]

        if q.strip():
            search = q.strip().lower()
            jobs = [
                job for job in jobs
                if search in (job.title or "").lower()
                or search in (job.company or "").lower()
                or search in (job.location or "").lower()
            ]

        if category:
            jobs = [
                job for job in jobs
                if (job.category or "Needs Review") == category
            ]

        if status:
            jobs = [job for job in jobs if job.status == status]

        if remote:
            jobs = [
                job for job in jobs
                if "remote" in (job.location or "").lower()
            ]

        if min_salary > 0:
            jobs = [
                job for job in jobs
                if (
                    job.salary_max is not None
                    and job.salary_max >= min_salary
                )
            ]

        if sort == "salary":
            jobs.sort(
                key=lambda j: j.salary_max or 0,
                reverse=True
            )
        elif sort == "match":
            jobs.sort(
                key=lambda j: j.match_score or 0,
                reverse=True
            )
        else:
            sort = "newest"
            jobs.sort(
                key=lambda j: j.created_at.timestamp()
                if j.created_at else 0,
                reverse=True
            )

        active_jobs = [job for job in all_jobs if job.id in populations['groups']['active']]
        dismissed_jobs = [job for job in jobs if job.dismissed_at]
        jobs = [job for job in jobs if job.id in populations['groups'][queue_view]]
        filtered=len(jobs)
        strong_matches=sum(job.match_score is not None and job.match_score>=85 for job in jobs)
        try:page_size_choice,page_size,page_size_capped=job_pagination.resolve(requested_page_size,lifecycle_settings.get('jobs_per_page',100),filtered)
        except ValueError as exc:raise HTTPException(400,str(exc))
        total_pages=max(1,(filtered+page_size-1)//page_size)
        page=max(1,min(page,total_pages))
        import json
        membership=func.json_each(json.dumps([j.id for j in jobs])).table_valued('value')
        order=func.coalesce(Job.salary_max,0).desc() if sort=='salary' else func.coalesce(Job.match_score,0).desc() if sort=='match' else Job.created_at.desc()
        jobs=db.scalars(select(Job).where(Job.id.in_(select(membership.c.value))).order_by(order,Job.id.desc()).offset((page-1)*page_size).limit(page_size)).all() if filtered else []
        from urllib.parse import urlencode
        common={key:value for key,value in dict(q=q,category=category,remote='true' if remote else '',min_salary=min_salary or '',sort=sort,page_size=page_size_choice,min_match=min_match or '',followup=followup,lifecycle=lifecycle).items() if value!=''}
        queue_tabs=[dict(key=key,label=label,count=populations['counts'][key],url='/jobs?'+urlencode(dict({name:value for name,value in common.items() if name!='lifecycle' or key=='applied'},queue=key))) for key,label in QUEUES.items()]
        def page_url(number):return '/jobs?'+urlencode(dict(common,queue=queue_view,status=status,page=number))

        result_url='/jobs?'+urlencode(dict(common,queue=queue_view,status=status))+'#job-results'
        high_score_url='/jobs?'+urlencode(dict(common,queue=queue_view,status=status,min_match=max(85,min_match)))+'#job-results'
        lifecycle_urls={key:'/jobs?'+urlencode(dict(queue='applied',lifecycle=key))+'#job-results' for key in lifecycle_summary}
        followup_urls={key:'/jobs?'+urlencode(dict(scope='all',followup=key))+'#job-results' for key in followups}


        # Only the home overview needs the consolidated local review summary.
        from app.application_attention import overview as attention_overview, category_counts, daily_review, review_progress
        is_home=(request.url.path=='/' and not (queue or scope=='all' or q or category or remote
            or min_salary or status or sort!='newest' or min_match or followup or lifecycle))
        home_attention_items=attention_overview(engine) if is_home else []
        home_attention_counts=category_counts(home_attention_items) if is_home else None
        home_daily_review=daily_review(home_attention_items) if is_home else []
        home_review_progress=review_progress(engine,home_attention_items) if is_home else None
        from app.application_questions import home_question_status
        home_question_counts=home_question_status(engine) if is_home else None
        from app.release_acceptance import report as release_report
        home_agent_status=release_report(target=engine) if is_home else None
        from app.auto_apply_capability_report import posting_alerts
        home_posting_alerts=(posting_alerts([{'id':j.id,'url':j.url} for j in active_jobs])
                             if is_home else {})

        return templates.TemplateResponse(
            request=request,
            name="jobs.html" if (request.url.path=="/jobs" or queue or scope=="all" or q or category or remote or min_salary or status or sort!="newest" or min_match or followup or lifecycle) else "dashboard.html",
            context={
                "home_attention_counts": home_attention_counts,
                "home_daily_review": home_daily_review,
                "home_review_progress": home_review_progress,
                "home_question_counts": home_question_counts,
                "home_agent_status": home_agent_status,
                "home_posting_alerts": home_posting_alerts,
                "overdue_followups": overdue_followups,
                "today_followups": today_followups,
                "upcoming_followups": upcoming_followups,
                "jobs": jobs,
                "lifecycles": lifecycles,
                "lifecycle_filter": lifecycle,
                "lifecycle_options": lifecycle_tracking.FILTERS,
                "lifecycle_summary": lifecycle_summary,
                "lifecycle_urls": lifecycle_urls,
                "lifecycle_settings": lifecycle_settings,
                "min_match": min_match,
                "followup": followup,
                "result_url": result_url,
                "high_score_url": high_score_url,
                "followup_urls": followup_urls,
                "scope": scope,
                "queue_view": queue_view,
                "queue_label": QUEUES[queue_view],
                "queue_tabs": queue_tabs,
                "queue_counts": populations['counts'],
                "evidence_labels": populations['labels'],
                "page": page,"page_size": page_size,"total_pages": total_pages,
                "page_size_choice": str(page_size_choice),
                "page_size_options": [(str(n),'All Matching Jobs' if n=='all' else str(n)) for n in job_pagination.OPTIONS],
                "page_size_capped":page_size_capped,
                "page_size_revision":lifecycle_settings['revision'],
                "range_start": (page-1)*page_size+1 if filtered else 0,
                "range_end": min(page*page_size,filtered),
                "previous_page_url": page_url(page-1) if page>1 else None,
                "next_page_url": page_url(page+1) if page<total_pages else None,
                "overview": overview,
                "automation_notices": automation_health(),
                "active_section": "jobs" if (request.url.path=="/jobs" or queue or scope=="all" or q or category or remote or min_salary or status or sort!="newest" or min_match or followup or lifecycle) else "dashboard",
                "priority_jobs": sorted([j for j in active_jobs if j.status in ("New","Interested") and j.match_score is not None and j.match_score>=85],key=lambda j:(j.match_score,j.id),reverse=True)[:5],
                "queue_items": queue_items,
                "weekly_report_history": weekly_report_history,
                "daily_email_history": daily_email_history,
                "browser_applications": browser_applications,
                "daily_email_status": daily_email_status,
                "weekly_master_available": weekly_master_available,
                "preliminary": get_preliminary_matches(10),
                "eligibility_by_job": {
                    item["job_id"]: item
                    for item in inspect_eligible_jobs()
                },
                "total": len(all_jobs),
                "filtered": filtered,
                "active_total": len(active_jobs),
                "dismissed_count": populations['counts']['dismissed'],
                "dismissed_jobs": dismissed_jobs,
                "strong_matches": strong_matches,
                "applications": sum(
                    1 for j in all_jobs if j.status == "Applied"
                ),
                "category": category,
                "q": q,
                "remote": remote,
                "min_salary": min_salary,
                "sort": sort,
                "status": status,
                "status_options": sorted(ALLOWED_STATUSES | {job.status for job in all_jobs if job.status}),
            }
        )


from fastapi import Form
from fastapi.responses import RedirectResponse
from app import application_exception_approvals as exception_review
from app.application_exception_approvals import set_exception_approval, get_exception_approvals


def render_job_details(request,job_id,*,status_code=200,exception_error=None,draft_notes=None):
    with SessionLocal() as db:
        job=db.get(Job,job_id)
        if job is None:raise HTTPException(404,'Job not found')
        job_values={key:getattr(job,key,None) for key in ('id','salary_min','salary_max','location','category','status','dismissed_at','dismissal_revision')}
        review=exception_review.review_model(job_values,exception_review.records(db,job_id))
        import secrets
        from app import manual_applications
        from app.manual_application_routes import COOKIE
        token=request.cookies.get(COOKIE) or secrets.token_urlsafe(32)
        manual_tracking=manual_applications.detail(db,job_id)
        from app.salary_extraction import published_salary_clue
        salary_clue=(published_salary_clue(job.description or '') if job.salary_min is None and job.salary_max is None else None)
        response=templates.TemplateResponse(request=request,name='job_details.html',status_code=status_code,context={
            'attended_greenhouse_supported':__import__('urllib.parse',fromlist=['urlsplit']).urlsplit(job.url or '').hostname in ('job-boards.greenhouse.io','boards.greenhouse.io'),
            'manual_tracking':manual_tracking,'manual_csrf':token,'salary_clue':salary_clue,'job':job,'application_url':https_application_url(job.url),'exception_approvals':get_exception_approvals(job_id),
            'exception_review':review,'exception_audit':exception_review.audit(db,job_id),'exception_error':exception_error,'exception_draft_notes':draft_notes})
        response.set_cookie(COOKIE,token,httponly=True,samesite='strict')
        response.headers['Cache-Control']='no-store'
        return response


@app.get('/jobs/lookup',response_class=HTMLResponse)
def lookup_job(request:Request,job_id:str=""):
    """Exact, read-only lookup across every saved job, independent of queues."""
    import re
    value=job_id.strip()
    found=None;error=None;status_code=200
    if not re.fullmatch(r'[0-9]{1,19}',value) or int(value)==0 or int(value)>9223372036854775807:
        error='Job ID must be a positive whole number, for example 249.';status_code=400
    else:
        with SessionLocal() as db:
            row=db.get(Job,int(value))
            if row:found={key:getattr(row,key) for key in ('id','title','company','status','dismissed_at')}
        if not found:error='No saved job found for Job ID '+str(int(value))+'.';status_code=404
    return templates.TemplateResponse(request=request,name='job_id_lookup.html',status_code=status_code,context={'lookup_value':value,'found_job':found,'lookup_error':error,'active_section':'jobs'})


@app.get('/jobs/{job_id}',response_class=HTMLResponse)
def job_details(request:Request,job_id:int):
    return render_job_details(request,job_id)


@app.post('/jobs/{job_id}/exception-approval')
async def save_exception_approval(request:Request,job_id:int):
    same_origin(request)
    form=await request.form();notes={key:str(form.get('note_'+key,'')) for key in exception_review.VALID_TYPES}
    try:
        if form.get('action') not in ('approve_all','reject'):
            raise exception_review.ReviewConflict('This form is out of date. Review the refreshed exception section; no decisions were changed.')
        result=exception_review.save_review(job_id,str(form['action']),notes,str(form.get('version','')),str(form.get('request_id','')),
            form.get('confirm_rejections')=='yes',_single=form.get('reject_type') if form['action']=='reject' else None)
    except exception_review.ReviewConflict as exc:
        return render_job_details(request,job_id,status_code=409,exception_error=str(exc))
    except ValueError as exc:
        return render_job_details(request,job_id,status_code=400,exception_error=str(exc),draft_notes=notes)
    except sqlite3.Error:
        return render_job_details(request,job_id,status_code=500,exception_error='The review could not be saved. No decisions or notes were changed; please retry.',draft_notes=notes)
    notice='duplicate' if result['duplicate'] else 'saved' if result['changed'] else 'unchanged'
    return RedirectResponse(f'/jobs/{job_id}?exceptions_result={notice}#exception-review',status_code=303)


ALLOWED_STATUSES = {
    "New", "Interested", "Applied",
    "Interviewing", "Offer Received", "Rejected"
}


@app.post("/jobs/{job_id}/mark-applied")
def mark_job_applied(job_id: int):
    """Legacy one-click marking is disabled; use the reviewed confirmation form."""
    with SessionLocal() as db:
        if db.get(Job,job_id) is None:raise HTTPException(404,'Job not found')
    raise HTTPException(400,'Use I Submitted My Application and confirm the actual submission date')


@app.post("/jobs/{job_id}/update")
def update_job(
    job_id: int,
    status: str = Form(...),
    application_notes: str | None = Form(None),
    applied_date: str = Form(""),
    follow_up_date: str | None = Form(None),
):
    from datetime import date

    if status not in ALLOWED_STATUSES:
        raise HTTPException(400, "Invalid status")

    for value in (applied_date, follow_up_date):
        if value:
            try:
                date.fromisoformat(value)
            except ValueError:
                raise HTTPException(400, "Invalid date format")

    with SessionLocal() as db:
        job = db.get(Job, job_id)
        if job is None:
            raise HTTPException(404, "Job not found")

        if status=='Applied' and job.status!='Applied':raise HTTPException(400,'Use I Submitted My Application with deliberate completion confirmation')
        backup_database()
        job.status = status
        if application_notes is not None:
            job.application_notes = application_notes[:5000]

        if applied_date:
            job.applied_date = date.fromisoformat(applied_date).isoformat()

        if follow_up_date is not None:
            job.follow_up_date = follow_up_date or None
        db.commit()

    return RedirectResponse(
        url=f"/jobs/{job_id}?tracking_saved=1#application-tracking",
        status_code=303
    )


@app.post("/jobs/{job_id}/rescore")
def rescore_job(job_id: int):
    from app.ai_matcher import evaluate, RESUME_PATH, preliminary_explanation
    from app.backups import backup_database
    from app.verification_tracking import get_verification, record_verification

    if not RESUME_PATH.is_file():
        raise HTTPException(500, "Master Career Profile missing")
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        if job.dismissed_at:
            raise HTTPException(409, "Restore this Not Interested job before matching")
        expected_revision = job.dismissal_revision
        verification = get_verification(job_id)
        if job.match_score is not None or (verification and verification["status"] == "verified"):
            raise HTTPException(409, "Existing saved or verified score is protected")
        if not job.description or len(job.description.strip()) < 150:
            raise HTTPException(400, "Job description is insufficient for analysis")
        job_data = {key: getattr(job, key) for key in (
            "id", "title", "company", "description", "location", "salary_min", "salary_max")}
    profile = RESUME_PATH.read_text(encoding="utf-8")
    try:
        result = evaluate(profile, job_data)
        backup_database()
        stored = record_verification(job_id, "needs_review", attempted_score=result["score"],
                            review_reason=preliminary_explanation(result), expected_dismissal_revision=expected_revision)
    except Exception as exc:
        print(f"Local AI rescore failed for job {job_id}: {type(exc).__name__}")
        raise HTTPException(503, "Local AI analysis failed; previous score preserved")
    if stored is False:
        raise HTTPException(409, "Job was dismissed or restored during analysis; result was not saved")
    return RedirectResponse(url="/preliminary-matches", status_code=303)


# RESUME_GENERATION_ROUTES_START
from pathlib import Path
from fastapi.responses import FileResponse, JSONResponse
from app.resume_tasks import (
    start_resume_generation,
    get_resume_status,
    resume_paths,
)


@app.post("/jobs/{job_id}/resume/generate")
def generate_job_resume(job_id: int):
    with SessionLocal() as db:
        job = db.get(Job, job_id)

        if job is None:
            raise HTTPException(404, "Job not found")

        if job.dismissed_at:
            raise HTTPException(409, "Restore this Not Interested job before preparing a resume")
        if not job.description or len(job.description.strip()) < 150:
            raise HTTPException(
                400, "Job description is insufficient for resume tailoring"
            )

    started = start_resume_generation(job_id)

    return JSONResponse(
        {
            "status": "processing",
            "started": started,
        },
        status_code=202,
    )


@app.get("/jobs/{job_id}/resume/status")
def job_resume_status(job_id: int):
    status = get_resume_status(job_id)

    if status["status"] == "not_found":
        raise HTTPException(404, "Job not found")

    return status


@app.get("/jobs/{job_id}/resume/download/{file_format}")
def download_job_resume(job_id: int, file_format: str):
    if file_format not in ("md", "pdf"):
        raise HTTPException(400, "Unsupported resume format")

    if get_resume_status(job_id).get("status") == "processing":
        raise HTTPException(409, "Resume generation is still processing")

    from app.resume_history import latest_completed_resume

    with SessionLocal() as db:
        if db.get(Job, job_id) is None:
            raise HTTPException(404, "Job not found")

    latest = latest_completed_resume(job_id)

    if latest is None:
        raise HTTPException(404, "Resume has not been generated")

    markdown, pdf = latest
    path = markdown if file_format == "md" else pdf

    return FileResponse(
        path=str(path),
        filename=path.name,
        media_type=(
            "application/pdf"
            if file_format == "pdf"
            else "text/markdown"
        ),
    )
# RESUME_GENERATION_ROUTES_END


@app.get("/jobs/{job_id}/resume/history")
def job_resume_history(job_id: int):
    from pathlib import Path
    from sqlalchemy import text
    from app.database import engine

    with SessionLocal() as db:
        if db.get(Job, job_id) is None:
            raise HTTPException(404, "Job not found")

    with engine.connect() as connection:
        records = connection.execute(
            text("""
                SELECT id, status, markdown_path, pdf_path,
                       created_at, completed_at, error_message
                FROM resume_history
                WHERE job_id = :job_id
                ORDER BY id DESC
            """),
            {"job_id": job_id},
        ).mappings().all()

    history = []

    for record in records:
        pdf = record["pdf_path"]
        markdown = record["markdown_path"]

        history.append({
            "id": record["id"],
            "status": record["status"],
            "created_at": str(record["created_at"]),
            "completed_at": str(record["completed_at"] or ""),
            "error": record["error_message"],
            "pdf_available": bool(
                pdf and Path(pdf).is_file()
            ),
            "markdown_available": bool(
                markdown and Path(markdown).is_file()
            ),
        })

    return {"job_id": job_id, "history": history}


@app.get("/jobs/{job_id}/resume/history/{record_id}/download/{file_format}")
def download_resume_history(job_id: int, record_id: int, file_format: str):
    from pathlib import Path
    from sqlalchemy import text
    from app.database import engine

    if file_format not in ("pdf", "md"):
        raise HTTPException(400, "Unsupported resume format")

    with SessionLocal() as db:
        if db.get(Job, job_id) is None:
            raise HTTPException(404, "Job not found")

    with engine.connect() as connection:
        record = connection.execute(
            text("""
                SELECT markdown_path, pdf_path
                FROM resume_history
                WHERE id = :record_id
                  AND job_id = :job_id
                  AND status = 'completed'
            """),
            {"record_id": record_id, "job_id": job_id},
        ).mappings().first()

    if record is None:
        raise HTTPException(404, "Completed resume version not found")

    stored_path = (
        record["pdf_path"]
        if file_format == "pdf"
        else record["markdown_path"]
    )

    if not stored_path:
        raise HTTPException(404, "Resume file not available")

    path = Path(stored_path)

    if not path.is_file():
        raise HTTPException(404, "Resume file missing")

    return FileResponse(
        path=str(path),
        filename=path.name,
        media_type=(
            "application/pdf"
            if file_format == "pdf"
            else "text/markdown"
        ),
    )


@app.get("/preliminary-matches", response_class=HTMLResponse)
def preliminary_matches(request: Request):
    return templates.TemplateResponse(request=request, name="preliminary.html",
                                      context={"preliminary": get_preliminary_matches()})


def interest_redirect(value, job_id):
    from urllib.parse import urlsplit
    try:
        parsed=urlsplit(value)
        if parsed.scheme or parsed.netloc or parsed.path not in ('/','/jobs',f'/jobs/{job_id}') or any(ord(c)<32 for c in value) or '\\' in value:
            return '/'
        return value
    except ValueError:return '/'


@app.post('/jobs/{job_id}/not-interested')
def dismiss_job(request: Request, job_id: int, return_to: str = Form('/')):
    same_origin(request)
    try:job_dismissal.change(job_id,True)
    except ValueError as exc:raise HTTPException(404,str(exc))
    return RedirectResponse(interest_redirect(return_to,job_id),status_code=303)


@app.post('/jobs/{job_id}/restore')
def restore_job(request: Request, job_id: int, return_to: str = Form('/')):
    same_origin(request)
    try:job_dismissal.change(job_id,False)
    except ValueError as exc:raise HTTPException(404,str(exc))
    return RedirectResponse(interest_redirect(return_to,job_id),status_code=303)
