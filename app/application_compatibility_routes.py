"""Deliberate inspection actions, separate from application preparation/submission."""
from fastapi import APIRouter,Depends,Request,Form,HTTPException
from fastapi.responses import RedirectResponse,HTMLResponse
from fastapi.templating import Jinja2Templates
from app import application_compatibility as compatibility
from app.queue_routes import same_origin

router=APIRouter(prefix='/application-compatibility',dependencies=[Depends(same_origin)])
templates=Jinja2Templates(directory=str(compatibility.ROOT/'app/templates'))

def redirect(result):
    compatibility.launch(result['batch_id'])
    ids=result['inspection_ids'] or result['reused_ids']
    return RedirectResponse('/application-compatibility/'+str(ids[0]) if ids else '/automatic-applications#compatibility',status_code=303)

@router.post('/check')
def check(job_id:int=Form(...),confirmed:bool=Form(False)):
    try:return redirect(compatibility.enqueue([job_id],True))
    except ValueError as exc:raise HTTPException(400,str(exc))

@router.post('/batch')
def batch(size:int=Form(5),confirmed:bool=Form(False)):
    try:return redirect(compatibility.request_batch(size,True))
    except ValueError as exc:raise HTTPException(400,str(exc))

@router.post('/batches/{batch_id}/{action}')
def action(batch_id:str,action:str,confirmed:bool=Form(False)):
    # A deliberate same-origin cancel/recover button is sufficient.
    try:
        if action=='cancel':compatibility.cancel(batch_id)
        elif action=='recover':compatibility.recover(batch_id)
        else:raise HTTPException(404,'No such compatibility action')
    except ValueError as exc:raise HTTPException(400,str(exc))
    return RedirectResponse('/automatic-applications#compatibility',status_code=303)

@router.get('/{id}',response_class=HTMLResponse)
def detail(request:Request,id:int):
    try:item=compatibility.details(id)
    except ValueError as exc:raise HTTPException(404,str(exc))
    return templates.TemplateResponse(request=request,name='application_compatibility_review.html',context={'item':item})
