"""Local preview and deliberate test action. No automatic send on GET."""
import json
from fastapi import APIRouter,Request,Form,Depends,HTTPException
from fastapi.responses import HTMLResponse,RedirectResponse,FileResponse
from fastapi.templating import Jinja2Templates
from app import daily_email_reports as reports,daily_email_delivery as delivery
from app.queue_routes import same_origin

router=APIRouter(prefix='/daily-email-reports',dependencies=[Depends(same_origin)])
templates=Jinja2Templates(directory=str(reports.ROOT/'app/templates'))

@router.get('',response_class=HTMLResponse)
def index(request:Request):
    return templates.TemplateResponse(request=request,name='daily_email_reports.html',context={'reports':reports.history(),'delivery':delivery.dashboard_status(),'recipient':reports.RECIPIENT})

@router.post('/preview')
def preview():
    id=reports.generate();return RedirectResponse(f'/daily-email-reports/preview/{id}',status_code=303)

@router.get('/preview/{id}',response_class=HTMLResponse)
def view(request:Request,id:int):
    try:reports.artifact(id,'html')
    except ValueError as exc:raise HTTPException(404,str(exc))
    return templates.TemplateResponse(request=request,name='daily_email_preview.html',context={'report_id':id})

@router.get('/preview/{id}/content',response_class=HTMLResponse)
def preview_content(id:int):
    # Stored email markup stays unchanged and isolated from dashboard navigation/scripts.
    try:html=reports.artifact(id,'html').read_text()
    except ValueError as exc:raise HTTPException(404,str(exc))
    # Preview-only targets keep useful report links out of the nested frame.
    # The stored report/download bytes are never rewritten.
    from bs4 import BeautifulSoup
    preview=BeautifulSoup(html,'html.parser')
    for link in preview.find_all('a',href=True):
        link['target']='_blank';link['rel']=['noopener','noreferrer']
    return HTMLResponse(str(preview),headers={'Content-Security-Policy':"default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"})

@router.get('/download/{id}/{format}')
def download(id:int,format:str):
    try:path=reports.artifact(id,format)
    except ValueError as exc:raise HTTPException(404,str(exc))
    return FileResponse(path,filename=path.name,media_type={'html':'text/html','text':'text/plain','snapshot':'application/json'}[format])

@router.post('/send-test')
def test(report_id:int=Form(...),confirmation:str=Form('')):
    if confirmation!='send_to_cary':raise HTTPException(400,'Check the explicit confirmation before sending a test email')
    try:id,state=delivery.send_report(report_id,'test',confirmed_test=True)
    except (ValueError,delivery.ConfigurationError) as exc:raise HTTPException(400,str(exc))
    return RedirectResponse('/daily-email-reports',status_code=303)
