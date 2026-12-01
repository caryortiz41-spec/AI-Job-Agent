"""Read-only presentation queries. No settings writes, model/browser calls or delivery."""
from datetime import datetime,timezone
from sqlalchemy import inspect,text

def overview(db):
    bind=db.get_bind() if hasattr(db,'get_bind') else db
    tables=set(inspect(bind).get_table_names())
    def rows(table,sql):return [dict(r) for r in db.execute(text(sql)).mappings()] if table in tables else []
    jobs=rows('jobs','SELECT id,company,title,status,dismissed_at,created_at,match_score FROM jobs')
    active={r['id']:r for r in jobs if not r['dismissed_at'] and r['status'] in ('New','Interested')}
    events=rows('browser_application_events','SELECT application_id,occurred_at,state,code FROM browser_application_events')
    prepared_ids={r['application_id'] for r in events if r['state']=='Awaiting Final Approval'}
    prepared=len(prepared_ids)
    covers=rows('cover_letter_records','SELECT id,job_id,status,created_at FROM cover_letter_records ORDER BY id')
    latest={r['job_id']:r for r in covers}
    preparations=rows('browser_applications','SELECT id,job_id,company,title,state,updated_at FROM browser_applications')
    tasks=rows('application_autonomy_tasks','SELECT id,job_id,kind,status,finished_at,created_at,code FROM application_autonomy_tasks ORDER BY id DESC')
    preparation_by_job={r['job_id']:r for r in preparations}
    attention={}
    for r in preparations:
        if r['job_id'] in active and r['state'] in ('Awaiting User Information','Awaiting Authentication','Failed','Manual Application Required'):
            attention[r['job_id']]=dict(job=active[r['job_id']],reason=r['state'],url=f"/automatic-applications/{r['id']}")
    for r in tasks:
        if r['job_id'] not in active or r['status'] not in ('failed','attention'):continue
        cover=latest.get(r['job_id'])
        preparation=preparation_by_job.get(r['job_id'])
        if r['kind']=='preparation' and preparation and preparation['state']=='Awaiting Final Approval' and preparation['updated_at']>(r['finished_at'] or r['created_at']):continue
        if r['kind']=='cover' and cover and cover['status']=='ready' and cover['created_at']>(r['finished_at'] or r['created_at']):continue
        action={'cover':f"/automatic-applications?job_id={r['job_id']}#cover-letters",'inspection':f"/automatic-applications?job_id={r['job_id']}#compatibility",'preparation':f"/jobs/{r['job_id']}#resume-preparation"}.get(r['kind'],f"/jobs/{r['job_id']}")
        attention.setdefault(r['job_id'],dict(job=active[r['job_id']],reason='Local '+r['kind']+' task needs review',url=action))
    for job,cover in latest.items():
        if job in active and cover['status']=='requires_correction':attention[job]=dict(job=active[job],reason='Cover-letter draft requires correction',url=f"/application-autonomy/covers/{cover['id']}")
    recent=[]
    for r in sorted(jobs,key=lambda r:str(r['created_at'] or ''),reverse=True)[:6]:
        if r['created_at']:recent.append(dict(at=r['created_at'],text='Saved job: '+str(r['company'] or 'Employer not listed')+' — '+r['title'],url=f"/jobs/{r['id']}"))
    for r in preparations:
        recent.append(dict(at=r['updated_at'],text='Local preparation: '+str(r['company'] or 'Employer not listed')+' — '+r['state'],url=f"/automatic-applications/{r['id']}"))
    for r in covers[-6:]:recent.append(dict(at=r['created_at'],text='Cover letter #'+str(r['id'])+' — '+r['status'],url=f"/application-autonomy/covers/{r['id']}"))
    for r in rows('compatibility_inspections','SELECT id,finished_at,status,company FROM compatibility_inspections ORDER BY id DESC LIMIT 6'):
        if r['finished_at']:recent.append(dict(at=r['finished_at'],text='Compatibility: '+str(r['company'] or 'Employer not listed')+' — '+r['status']+' (not an application)',url=f"/application-compatibility/{r['id']}"))
    def order(r):
        try:
            value=datetime.fromisoformat(str(r['at']).replace('Z','+00:00'))
            if value.tzinfo is None:value=value.replace(tzinfo=timezone.utc)
            return value.timestamp()
        except (ValueError,TypeError):return 0
    return dict(prepared_ids=prepared_ids,ready_cover_ids={r['id'] for r in covers if r['status']=='ready'},all_attention=list(attention.values()),jobs_found=len(jobs),prepared=prepared,covers=sum(r['status']=='ready' for r in covers),attention_count=len(attention),attention=list(attention.values())[:6],recent=sorted(recent,key=order,reverse=True)[:6])
