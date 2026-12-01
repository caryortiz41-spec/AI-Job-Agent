"""Explicit per-posting browser prefill handoff; manual final Apply remains required."""
import os,secrets,subprocess,sys
from pathlib import Path
from fastapi import APIRouter,Request,Form,Depends,HTTPException
from fastapi.responses import RedirectResponse,HTMLResponse
from fastapi.templating import Jinja2Templates
from app.application_automation import ROOT
from app.controlled_submission_routes import strict_origin
from app.attended_greenhouse import assess
from app.database import engine
from sqlalchemy import text

router=APIRouter(prefix='/applications/attended',dependencies=[Depends(strict_origin)])
templates=Jinja2Templates(directory=str(ROOT/'app/templates'))
COOKIE='genesis_attended_prefill_csrf'
LOGS=ROOT/'logs/attended_browser'
PID_FILE=LOGS/'current_session.pid'

def active_pid():
    try:
        pid=int(PID_FILE.read_text().strip())
        os.kill(pid,0)
        return pid
    except (OSError,ValueError,ProcessLookupError):return None

@router.get('',response_class=HTMLResponse)
def shortlist(request:Request):
    from urllib.parse import urlsplit
    with engine.connect() as db:
        saved=[dict(row) for row in db.execute(text("""SELECT id,title,company,location,match_score,url
          FROM jobs WHERE dismissed_at IS NULL AND status IN ('New','Interested')
          AND match_score>=75 ORDER BY match_score DESC,id ASC LIMIT 40""")).mappings()]
    items=[]
    for job in saved:
        if urlsplit(job['url'] or '').hostname not in ('job-boards.greenhouse.io','boards.greenhouse.io'):
            continue
        try:
            check=assess(job['id'])
            job['can_launch']=check['can_launch']
            job['blockers']=check['issues']
        except (ValueError,LookupError) as e:
            job['can_launch']=False
            job['blockers']=['Application review unavailable: '+type(e).__name__]
        items.append(job)
    return templates.TemplateResponse(request=request,name='attended_greenhouse_shortlist.html',
        context={'items':items,'ready':sum(item['can_launch'] for item in items)})

@router.get('/{job_id}',response_class=HTMLResponse)
def review(request:Request,job_id:int):
    try:info=assess(job_id)
    except ValueError as e:raise HTTPException(400,str(e))
    csrf=secrets.token_urlsafe(32)
    result=templates.TemplateResponse(request=request,
        name='attended_greenhouse_review.html',
        context={'item':info,'csrf':csrf,'active_browser':bool(active_pid()),
                 'requested':request.query_params.get('requested')=='1'})
    result.set_cookie(COOKIE,csrf,httponly=True,samesite='strict')
    result.headers['Cache-Control']='no-store'
    return result

@router.post('/{job_id}/history')
def simple_history(request:Request,job_id:int,csrf:str=Form(...),decision:str=Form(...)):
    """One clear candidate assertion, bound to this exact posting and CSRF."""
    from app import application_readiness as readiness
    saved=request.cookies.get(COOKIE,'')
    if not saved or not secrets.compare_digest(saved,csrf):
        raise HTTPException(403,'Reload application review')
    if decision not in ('confirmed_submitted','confirmed_not_submitted','unknown'):
        raise HTTPException(400,'Select an application-history answer')
    if decision=='unknown':
        return RedirectResponse(f'/applications/attended/{job_id}?history=unknown',status_code=303)
    try:
        readiness.record_external_history_review(job_id,decision,confirmed=True,db_engine=engine)
    except ValueError as exc:raise HTTPException(400,str(exc))
    return RedirectResponse(f'/applications/attended/{job_id}?history=saved',status_code=303)

@router.post('/{job_id}/launch')
def launch(request:Request,job_id:int,csrf:str=Form(...),confirmed:bool=Form(False)):
    saved=request.cookies.get(COOKIE,'')
    if not saved or not csrf or not secrets.compare_digest(saved,csrf):
        raise HTTPException(403,'Reload attended application review')
    if not confirmed:raise HTTPException(400,'Confirm the exact job and privacy handoff')
    info=assess(job_id)
    if not info['can_launch']:raise HTTPException(400,'Review remaining blockers before opening browser: '+'; '.join(info['issues']))
    LOGS.mkdir(parents=True,exist_ok=True,mode=0o700)
    if active_pid():raise HTTPException(409,'Another attended application browser is open')
    target=LOGS/(f'job_{job_id}.log')
    environment=os.environ.copy()
    if not environment.get('DISPLAY'):
        environment['DISPLAY']=':0'
        authority=Path.home()/'.Xauthority'
        if authority.is_file():environment['XAUTHORITY']=str(authority)
    with target.open('ab') as log:
        child=subprocess.Popen(
            [sys.executable,'-m','app.attended_greenhouse','--job-id',str(job_id)],
            cwd=ROOT,env=environment,stdout=log,stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,start_new_session=True,close_fds=True)
    PID_FILE.write_text(str(child.pid))
    PID_FILE.chmod(0o600)
    return RedirectResponse(f'/applications/attended/{job_id}?requested=1',status_code=303)
