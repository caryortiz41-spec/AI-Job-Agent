"""Explicit local POST controls; employer navigation is left to the user's browser."""
import secrets
from fastapi import APIRouter,Request,Form,Depends,HTTPException
from fastapi.responses import RedirectResponse
from app.queue_routes import same_origin
from app import manual_applications as manual

router=APIRouter(prefix='/jobs',dependencies=[Depends(same_origin)])
COOKIE='manual_application_csrf'


def csrf(request,value):
    cookie=request.cookies.get(COOKIE,'')
    if not value or not cookie or not secrets.compare_digest(value,cookie):raise HTTPException(403,'Reload the job details before recording application activity')


def target_engine():
    from app.main import SessionLocal
    with SessionLocal() as db:return db.get_bind()


@router.post('/{job_id}/start-application')
def start_application(request:Request,job_id:int,csrf_token:str=Form(...)):
    csrf(request,csrf_token)
    try:result=manual.start(job_id,target_engine())
    except ValueError as exc:raise HTTPException(400,str(exc))
    return RedirectResponse(result['url'],status_code=303,headers={'Referrer-Policy':'no-referrer'})


@router.post('/{job_id}/confirm-submission')
def confirm_application(request:Request,job_id:int,submission_date:str=Form(...),confirmation:str=Form(''),review_digest:str=Form(...),attempt_id:int=Form(0),csrf_token:str=Form(...)):
    csrf(request,csrf_token)
    try:manual.confirm(job_id,submission_date,confirmation,review_digest,attempt_id,target_engine())
    except ValueError as exc:raise HTTPException(400,str(exc))
    return RedirectResponse(f'/jobs/{job_id}?tracking_saved=1#application-tracking',status_code=303)
