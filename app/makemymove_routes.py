"""Relocation program comparison page; no application or data transfer."""
from fastapi import APIRouter,Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from app.makemymove_watch import snapshot,ROOT
from app.relocation_job_overlaps import find
from app.daily_relocation_matches import OUTPUT as daily_output

router=APIRouter()
templates=Jinja2Templates(directory=str(ROOT/'app/templates'))

@router.get('/relocation-programs',response_class=HTMLResponse)
def relocation_programs(request:Request):
    report=snapshot()
    overlap=find(report['programs'])
    # Snapshot is a read-only prior scheduled report, not real-time eligibility.
    import json
    daily=None
    try:
        if daily_output.is_file():
            data=json.loads(daily_output.read_text(encoding='utf-8'))
            if (data.get('mode')=='read_only_saved_jobs_geographic_crossreference' and
                data.get('source_url')==report['source_url']):daily=data
    except (OSError,ValueError,TypeError):daily=None
    response=templates.TemplateResponse(request=request,name='relocation_programs.html',
        context={'report':report,'overlaps':overlap,'daily':daily,'active_section':'relocation'})
    response.headers['Cache-Control']='no-store'
    return response
