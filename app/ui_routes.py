"""Central presentation/settings hub; existing authoritative mutation endpoints are reused."""
import subprocess
from fastapi import APIRouter,Request,Depends,Form,HTTPException
from fastapi.responses import HTMLResponse,RedirectResponse
from fastapi.templating import Jinja2Templates
from app import application_autonomy as autonomy,application_automation as automation,application_compatibility as compatibility
from app.automation_reliability import activity as scheduled_activity, failed_assessments
from app.application_eligibility import load_rules
from app.queue_routes import same_origin
from app import application_lifecycle as lifecycle_tracking
router=APIRouter(dependencies=[Depends(same_origin)])
templates=Jinja2Templates(directory=str(automation.ROOT/'app/templates'))

def schedules():
    result=[]
    for name,label in [('ai-job-agent','Daily search — 07:00'),('ai-job-agent-resumes','Resume preparation — 08:30'),('ai-job-agent-daily-email','Daily email — 09:15 Eastern'),('ai-job-agent-weekly-report','Weekly attorney reports — Monday 11:30 Eastern')]:
        try:
            output=subprocess.run(['systemctl','--user','show',name+'.timer','--property=ActiveState','--property=NextElapseUSecRealtime','--property=UnitFileState'],capture_output=True,text=True,timeout=2)
            values=dict(line.split('=',1) for line in output.stdout.splitlines() if '=' in line)
            result.append(dict(label=label,unit=name+'.timer',state=values.get('ActiveState','Unavailable'),enabled=values.get('UnitFileState','Unknown'),next=values.get('NextElapseUSecRealtime') or 'Not available'))
        except (OSError,subprocess.SubprocessError):result.append(dict(label=label,unit=name+'.timer',state='Unavailable',enabled='Unknown',next='Not available'))
    return result

@router.get('/settings',response_class=HTMLResponse)
def settings(request:Request):
    return templates.TemplateResponse(request=request,name='settings.html',context={'lifecycle_settings':lifecycle_tracking.settings(),'autonomy':autonomy.snapshot(),'rules':load_rules(),'source':automation.candidate_source(),'answers':automation.answers(),'schedules':schedules(),'scheduled_activity':scheduled_activity(),'failed_assessment_ids':failed_assessments(),'compatibility_batches':compatibility.batches()})

@router.get('/assessment-review',response_class=HTMLResponse)
def assessment_review(request:Request):
    """Read-only triage of failed AI preliminary evaluations."""
    from app.match_failure_triage import snapshot
    return templates.TemplateResponse(request=request,name='match_failure_triage.html',
                                      context={'report':snapshot()})

@router.get('/system-health',response_class=HTMLResponse)
def system_health_page(request:Request):
    """View existing local status only; never activate a workflow."""
    from app.system_health import snapshot
    return templates.TemplateResponse(request=request,name='system_health.html',
                                      context={'health':snapshot()})

@router.get('/resume-preparation/history',response_class=HTMLResponse)
def resume_preparation_history_page(request:Request,status:str='all'):
    from app.resume_preparation_history import FILTERS,MAX_ROWS,history
    from app.resume_success_metrics import success_metrics,repair_comparison
    if status not in FILTERS:raise HTTPException(400,'Unknown resume history filter')
    return templates.TemplateResponse(request=request,name='resume_preparation_history.html',
       context={'items':history(status),'status':status,'max_rows':MAX_ROWS,'metrics':success_metrics(),
                'comparison':repair_comparison()})

@router.get('/reports',response_class=HTMLResponse)
def reports(request:Request):
    try:master_available=bool(__import__('app.weekly_reports',fromlist=['master_workbook_path']).master_workbook_path())
    except ValueError:master_available=False
    return templates.TemplateResponse(request=request,name='reports.html',context={'master_available':master_available})

@router.post('/settings/application-lifecycle')
def save_lifecycle_settings(threshold_days:int=Form(...),revision:int=Form(...)):
    try:lifecycle_tracking.save_settings(threshold_days,revision)
    except ValueError as exc:raise HTTPException(409 if 'reload' in str(exc) else 400,str(exc))
    return RedirectResponse('/settings?message=Lifecycle+threshold+saved#application-lifecycle',status_code=303)

@router.post('/settings/jobs-per-page')
def save_jobs_per_page(page_size:str=Form(...),revision:int=Form(...),return_to:str=Form('/jobs')):
    from app.job_pagination import choice,return_url
    try:
        selected=choice(page_size,preference=True)
        current=lifecycle_tracking.settings()
        lifecycle_tracking.save_settings(current['threshold_days'],revision,jobs_per_page=selected)
    except ValueError as exc:raise HTTPException(409 if 'reload' in str(exc) else 400,str(exc))
    return RedirectResponse(return_url(return_to,selected),status_code=303)
