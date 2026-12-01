"""Local review UI. All state changes are POSTs with explicit confirmations."""
from urllib.parse import urlsplit
from fastapi import APIRouter,Request,Form,HTTPException,Depends
from fastapi.responses import HTMLResponse,RedirectResponse
from fastapi.templating import Jinja2Templates
from app import application_queue as queue


def same_origin(request:Request):
    if request.method not in ('POST','PUT','PATCH','DELETE'):return
    origin=request.headers.get('origin') or request.headers.get('referer')
    if origin and urlsplit(origin).netloc!=request.url.netloc:
        raise HTTPException(403,'Cross-origin queue actions are not allowed')

router=APIRouter(prefix='/application-queue',dependencies=[Depends(same_origin)])
templates=Jinja2Templates(directory=str(queue.ROOT/'app/templates'))

@router.get('',response_class=HTMLResponse)
def index(request:Request):
    return templates.TemplateResponse(request=request,name='application_queue.html',context={'items':queue.rows(limit=500)})

@router.post('/add')
def add(job_id:int=Form(...)):
    try:queue_id=queue.enqueue(job_id)
    except ValueError as exc:raise HTTPException(400,str(exc))
    return RedirectResponse(f'/application-queue/{queue_id}',status_code=303)

@router.post('/refresh')
def refresh(confirmed:bool=Form(False)):
    if not confirmed:raise HTTPException(400,'Explicit confirmation required')
    queue.auto_enqueue()
    return RedirectResponse('/application-queue',status_code=303)

@router.get('/{queue_id}',response_class=HTMLResponse)
def review(request:Request,queue_id:int):
    try:context=queue.details(queue_id)
    except ValueError as exc:raise HTTPException(404,str(exc))
    return templates.TemplateResponse(request=request,name='application_queue_review.html',context=context)

@router.post('/{queue_id}/{action}')
def action(queue_id:int,action:str,confirmed:bool=Form(False)):
    try:queue.change(queue_id,action,confirmed)
    except ValueError as exc:raise HTTPException(400,str(exc))
    if action=='approve_preparation':queue.kick_preparation()
    return RedirectResponse(f'/application-queue/{queue_id}',status_code=303)
