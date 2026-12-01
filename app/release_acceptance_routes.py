"""Read-only test release gate dashboard. Never enables or runs employer submissions."""
from fastapi import APIRouter,Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from app.release_acceptance import report,ROOT

router=APIRouter()
templates=Jinja2Templates(directory=str(ROOT/'app/templates'))

@router.get('/applications/release-check',response_class=HTMLResponse)
def release_check(request:Request):
    result=report()
    from app.form_handoff_summary import summarize
    handoff=summarize(result.get('current_live_form_compatibility'))
    response=templates.TemplateResponse(request=request,
        name='release_acceptance.html',context={'result':result,'handoff':handoff})
    response.headers['Cache-Control']='no-store'
    return response
