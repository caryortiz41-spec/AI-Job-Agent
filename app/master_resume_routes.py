"""Read-only access to independently usable, versioned master resume artifacts."""
from fastapi import APIRouter,Depends,Request,HTTPException
from fastapi.responses import FileResponse,HTMLResponse
from fastapi.templating import Jinja2Templates
from app import master_resume as master
from app.queue_routes import same_origin
router=APIRouter(prefix='/master-resume',dependencies=[Depends(same_origin)])
templates=Jinja2Templates(directory=str(master.ROOT/'app/templates'))
@router.get('',response_class=HTMLResponse)
def index(request:Request):
    return templates.TemplateResponse(request=request,name='master_resume.html',context={'master':master.latest()})
@router.get('/{kind}')
def download(kind:str):
    try:path=master.artifact(kind)
    except ValueError as exc:raise HTTPException(404,str(exc))
    return FileResponse(path,filename=master.BASENAME+'.'+kind,media_type='application/pdf' if kind=='pdf' else 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')
