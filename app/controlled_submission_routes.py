"""Explicit local review routes. Never invoked by scheduled jobs."""
import secrets
from fastapi import APIRouter,Request,Form,HTTPException,Depends
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from app import controlled_submission as pilot
from app.application_automation import ROOT


def strict_origin(request:Request):
    if request.method!='POST':return
    from urllib.parse import urlsplit
    origin=request.headers.get('origin')
    if not origin or urlsplit(origin).netloc!=request.url.netloc or urlsplit(origin).scheme!=request.url.scheme:
        raise HTTPException(403,'A same-origin browser review is required')

router=APIRouter(prefix='/applications/pilot',dependencies=[Depends(strict_origin)])
templates=Jinja2Templates(directory=str(ROOT/'app/templates'))

@router.get('')
def index(request:Request):
    token=secrets.token_urlsafe(32)
    response=templates.TemplateResponse(request=request,name='controlled_submissions.html',context={'items':pilot.rows(),'states':pilot.STATES,'csrf':token,'live_locked':pilot.LIVE_RELEASE_AUTHORIZATION is None})
    response.set_cookie('pilot_csrf',token,httponly=True,samesite='strict');response.headers['Cache-Control']='no-store'
    return response

def csrf_check(request,value):
    if not value or not secrets.compare_digest(value,request.cookies.get('pilot_csrf','')):raise HTTPException(403,'Review token missing; reload review')

@router.post('/prepare')
def prepare(request:Request,job_id:int=Form(...),csrf:str=Form(...)):
    csrf_check(request,csrf)
    try:pilot.prepare(job_id)
    except ValueError as exc:raise HTTPException(400,str(exc))
    return RedirectResponse('/applications/pilot',status_code=303)

@router.post('/{id}/submit')
def submit(request:Request,id:int,version:str=Form(...),token:str=Form(...),csrf:str=Form(...),release_phrase:str=Form(''),confirmed:bool=Form(False)):
    csrf_check(request,csrf)
    if not confirmed or release_phrase!='SUBMIT THIS APPLICATION':
        raise HTTPException(400,'Explicit exact-posting submission confirmation required')
    candidates=[r for r in pilot.rows() if r['id']==id]
    if len(candidates)!=1 or candidates[0]['state']!='READY_FOR_REVIEW':
        raise HTTPException(400,'This reviewed package is not ready for a live attempt')
    row=candidates[0]
    if not secrets.compare_digest(row['version'],version) or not secrets.compare_digest(row['review_token'],token):
        raise HTTPException(400,'Reviewed package changed; reload before authorizing')
    if row['package']['blockers']:
        raise HTTPException(400,'The application has unresolved blockers')
    # Verify the actual public form still uses a supported native POST
    # before creating an irreversible submission-attempt audit event.
    from app.native_live_preflight import verify
    try:verify(row['package']['url'])
    except ValueError as exc:raise HTTPException(400,str(exc))
    release={'posting_key':row['posting_key'],'version':row['version']}
    try:pilot.execute(id,version,token,live_authorization=release)
    except ValueError as exc:raise HTTPException(400,str(exc))
    return RedirectResponse('/applications/pilot',status_code=303)
