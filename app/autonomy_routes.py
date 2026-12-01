"""Persistent local automation controls; deliberate POST buttons replace repetitive checkboxes."""
import threading
from pathlib import Path
from fastapi import APIRouter,Depends,Form,HTTPException,Request
from fastapi.responses import RedirectResponse,FileResponse,HTMLResponse
from fastapi.templating import Jinja2Templates
from app.queue_routes import same_origin
from app import application_autonomy as autonomy,cover_letters as covers
router=APIRouter(prefix='/application-autonomy',dependencies=[Depends(same_origin)])
templates=Jinja2Templates(directory=str(autonomy.ROOT/'app/templates'))

@router.post('/settings')
def settings(revision:int=Form(...),compatibility_enabled:bool=Form(False),preparation_enabled:bool=Form(False),cover_letters_enabled:bool=Form(False),daily_inspection_budget:int=Form(10),batch_size:int=Form(5),daily_preparation_budget:int=Form(1),daily_cover_budget:int=Form(2)):
    try:autonomy.save_settings(dict(compatibility_enabled=compatibility_enabled,preparation_enabled=preparation_enabled,cover_letters_enabled=cover_letters_enabled,daily_inspection_budget=daily_inspection_budget,batch_size=batch_size,daily_preparation_budget=daily_preparation_budget,daily_cover_budget=daily_cover_budget),revision)
    except ValueError as exc:raise HTTPException(409,str(exc))
    return RedirectResponse('/settings?message=Automation+settings+saved#automation',303)

@router.post('/pause')
def pause():
    autonomy.pause_checks();return RedirectResponse('/automatic-applications?message=Compatibility+checks+paused',303)

@router.post('/run')
def run():
    autonomy.launch();return RedirectResponse('/automatic-applications?message=Bounded+automation+worker+requested',303)

@router.post('/covers/generate')
def generate(job_id:int=Form(...),regenerate:bool=Form(False)):
    # No per-letter approval: only local generation. Never perform model work in HTTP request.
    try:
        with covers.a.engine.connect() as db:covers.a.job_ready(db,job_id,compatibility_required=False);covers.a.selected_resume(db,job_id)
    except ValueError as exc:raise HTTPException(400,str(exc))
    def work():
        try:
            id=covers.generate(job_id,regenerate)
            with autonomy.engine.begin() as db:autonomy.event(db,'cover','MANUAL_COVER_GENERATED_LOCALLY',job_id)
        except Exception:
            with autonomy.engine.begin() as db:autonomy.event(db,'cover','COVER_GENERATION_REQUIRES_ATTENTION',job_id)
    threading.Thread(target=work,daemon=True,name='source-grounded-cover-letter').start()
    return RedirectResponse('/automatic-applications?message=Cover+letter+generation+requested',303)

@router.get('/covers/{id}',response_class=HTMLResponse)
def review(request:Request,id:int):
    try:row=covers.get(id)
    except ValueError as exc:raise HTTPException(404,str(exc))
    return templates.TemplateResponse(request=request,name='cover_letter_review.html',context={'letter':row})

@router.get('/covers/{id}/{kind}')
def download(id:int,kind:str):
    if kind not in ('pdf','docx'):raise HTTPException(404,'Unknown document type')
    try:
        row=covers.get(id);path=Path(row[kind+'_path']).resolve()
        if not path.is_relative_to(covers.DIRECTORY.resolve()) or not path.is_file() or covers.sha(path.read_bytes())!=row[kind+'_sha256']:raise ValueError('Document integrity check failed')
    except ValueError as exc:raise HTTPException(404,str(exc))
    return FileResponse(path,filename=path.name,media_type='application/pdf' if kind=='pdf' else 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')

@router.post('/covers/{id}/edit')
def edit(id:int,content:str=Form(...)):
    try:new=covers.edit(id,content)
    except ValueError as exc:raise HTTPException(400,str(exc))
    return RedirectResponse(f'/application-autonomy/covers/{new}',303)
