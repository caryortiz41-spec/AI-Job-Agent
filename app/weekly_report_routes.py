"""Local reporting and append-only activity-entry UI; no job tracking facts rewritten."""
from fastapi import APIRouter,Request,Form,HTTPException,Depends
from fastapi.responses import HTMLResponse,RedirectResponse,FileResponse
from fastapi.templating import Jinja2Templates
from app import weekly_reports as reports
from app import attorney_report_delivery as attorney_delivery
from app.queue_routes import same_origin

router=APIRouter(prefix='/weekly-reports',dependencies=[Depends(same_origin)])
templates=Jinja2Templates(directory=str(reports.ROOT/'app/templates'))

@router.get('',response_class=HTMLResponse)
def index(request:Request,start:str='',end:str='',period:str='completed'):
    try:first,last=reports.date_range(start or None,end or None,period=='current')
    except ValueError as exc:raise HTTPException(400,str(exc))
    preview=reports.build_report(reports.read_snapshot(),first.isoformat(),last.isoformat())
    try:master_path=reports.master_workbook_path();master_available=True
    except ValueError:master_path=None;master_available=False
    deliveries=attorney_delivery.history()
    last_success=next((item for item in deliveries if item['state']=='sent'),None)
    return templates.TemplateResponse(request=request,name='weekly_reports.html',context={'report':preview,'history':reports.report_history(),'activities':reports.activities(),'period':period,'master_available':master_available,'master_runs':reports.master_history(),'attorney_deliveries':deliveries,'attorney_last_success':last_success})

@router.post('/generate')
def generate(start:str=Form(...),end:str=Form(...)):
    try:report_id=reports.generate(start,end)
    except ValueError as exc:raise HTTPException(400,str(exc))
    return RedirectResponse(f'/weekly-reports?start={start}&end={end}#report-history',status_code=303)


@router.post('/delivery/{delivery_id}/retry')
def retry_delivery(delivery_id:int):
    rows=attorney_delivery.history()
    record=next((row for row in rows if row['id']==delivery_id),None)
    if not record:raise HTTPException(404,'Weekly report delivery record not found')
    if record['state'] not in ('failed','retryable'):raise HTTPException(409,'Only a safely failed delivery can be retried; uncertain or accepted sends are not resent')
    try:attorney_delivery.deliver_report(record['report_id'],retry=True)
    except attorney_delivery.ReportDeliveryError as exc:raise HTTPException(409,str(exc))
    return RedirectResponse('/weekly-reports#attorney-report-delivery',status_code=303)

@router.get('/download/{report_id}/{format}')
def download(report_id:int,format:str):
    try:path=reports.download_path(report_id,format)
    except ValueError as exc:raise HTTPException(409 if 'checksum' in str(exc) else 404,str(exc))
    types={'xlsx':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet','pdf':'application/pdf','snapshot':'application/json'}
    return FileResponse(path,filename=path.name,media_type=types[format])

@router.get('/master.xlsx')
def download_master():
    try:path=reports.master_workbook_path()
    except ValueError as exc:raise HTTPException(404,str(exc))
    return FileResponse(path,filename='MUSC_Job_Search_Master.xlsx',media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

@router.get('/activity/{activity_id}',response_class=HTMLResponse)
def activity(request:Request,activity_id:int):
    try:history=reports.activity_history(activity_id)
    except ValueError as exc:raise HTTPException(404,str(exc))
    return templates.TemplateResponse(request=request,name='weekly_activity_edit.html',context={'entry':history[-1],'audit':history})

@router.post('/activity')
async def save(request:Request):
    form=await request.form();data=dict(form)
    for key in ('is_planned','voided','date_unknown'):data[key]=form.get(key)=='yes'
    try:
        activity_id=int(form['activity_id']) if form.get('activity_id') else None
        expected=int(form['expected_revision']) if form.get('expected_revision') else None
        id=reports.save_activity(data,activity_id,expected)
    except (ValueError,TypeError) as exc:raise HTTPException(400,str(exc))
    return RedirectResponse(f'/weekly-reports/activity/{id}',status_code=303)
