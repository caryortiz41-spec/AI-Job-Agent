"""Local opt-in to automatic native-form applications; no submission on POST."""
import secrets
from fastapi import APIRouter,Request,Form,HTTPException,Depends
from fastapi.responses import RedirectResponse,HTMLResponse
from fastapi.templating import Jinja2Templates
from app.application_automation import ROOT
from app.controlled_submission_routes import strict_origin
from app import verified_auto_apply_policy as policy
from app.application_pipeline_preflight import contact_answer_health
from app.database import engine
from app import explicit_match_verification as match_review
from sqlalchemy import text

router=APIRouter(prefix='/applications/auto-policy',dependencies=[Depends(strict_origin)])
templates=Jinja2Templates(directory=str(ROOT/'app/templates'))
COOKIE='auto_apply_policy_csrf'

def token_check(request,token):
    cookie=request.cookies.get(COOKIE,'')
    if not token or not cookie or not secrets.compare_digest(token,cookie):
        raise HTTPException(403,'Reload the local standing-authorization review')

@router.get('',response_class=HTMLResponse)
def review(request:Request):
    csrf=secrets.token_urlsafe(32)
    status=policy.snapshot()
    contact=contact_answer_health()
    with engine.connect() as db:
        jobs=[dict(r) for r in db.execute(text("""SELECT * FROM jobs
             WHERE dismissed_at IS NULL AND status IN ('New','Interested')
               AND match_score>=75 ORDER BY match_score DESC,id DESC LIMIT 25""")).mappings()]
        reviewed=[]
        for job in jobs:
            review=match_review.latest(db,job['id'])
            reviewed.append({'job_id':job['id'],'company':job['company'],
                'title':job['title'],'score':job['match_score'],
                'source_approved':match_review.reviewed(job,review)})
        verified=sum(row['source_approved'] for row in reviewed)
    response=templates.TemplateResponse(request=request,name='verified_auto_apply_policy.html',
        context={'policy':status,'contacts':contact,'verified':verified,'approved':verified,
                 'review_jobs':reviewed,'csrf':csrf,'phrase':policy.PHRASE})
    response.set_cookie(COOKIE,csrf,httponly=True,samesite='strict')
    response.headers['Cache-Control']='no-store'
    return response

@router.post('/change')
def change(request:Request,enabled:bool=Form(False),version:str=Form(...),
           confirmation:str=Form(''),csrf:str=Form(...)):
    token_check(request,csrf)
    try:policy.change(enabled,version,confirmation)
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(400,str(exc))
    return RedirectResponse('/applications/auto-policy?updated=1',status_code=303)

@router.get('/job/{job_id}',response_class=HTMLResponse)
def review_job(request:Request,job_id:int):
    csrf=secrets.token_urlsafe(32)
    with engine.connect() as db:
        item=db.execute(text('SELECT * FROM jobs WHERE id=:id'),{'id':job_id}).mappings().first()
        if not item:raise HTTPException(404,'Job not found')
        job=dict(item)
        current=match_review.latest(db,job_id)
    from app.qualification_evidence_digest import digest as evidence_digest
    from app.ai_matcher import RESUME_PATH
    profile=RESUME_PATH.read_text(encoding='utf-8') if RESUME_PATH.is_file() else ''
    evidence=evidence_digest(job,profile)
    digest=match_review.source_digest(job)
    response=templates.TemplateResponse(request=request,name='verified_auto_apply_job_review.html',
        context={'job':job,'source':digest,'reviewed':match_review.reviewed(job,current),
                 'csrf':csrf,'phrase':match_review.PHRASE,'evidence':evidence})
    response.set_cookie('auto_apply_match_csrf',csrf,httponly=True,samesite='strict')
    response.headers['Cache-Control']='no-store'
    return response

@router.post('/job/{job_id}/review')
def review_job_save(request:Request,job_id:int,decision:str=Form(...),source:str=Form(...),
                    confirmed:bool=Form(False),phrase:str=Form(''),csrf:str=Form(...)):
    cookie=request.cookies.get('auto_apply_match_csrf','')
    if not cookie or not csrf or not secrets.compare_digest(cookie,csrf):
        raise HTTPException(403,'Reload the exact-job review before saving')
    try:match_review.record(job_id,decision,source,confirmed,phrase)
    except (ValueError,OSError) as exc:raise HTTPException(400,str(exc))
    return RedirectResponse('/applications/auto-policy?review_saved=1',status_code=303)
