"""Read-only job queues derived from tracking and immutable submission evidence."""
from sqlalchemy import inspect, text
from app.application_duplicates import normalize_url

QUEUES={'active':'Active Opportunities','applied':'Applied Jobs','ready':'Ready to Apply',
        'dismissed':'Not Interested / Dismissed','all':'All Jobs'}
REPORTED_STATUSES={'applied','interviewing','offer','offer received','rejected'}
OPEN_STATUSES={'','new','interested'}


def followup_buckets(jobs,today=None):
    """The existing global follow-up metric, independent of opportunity filters."""
    from datetime import date,timedelta
    today=today or date.today()
    groups={'overdue':[],'today':[],'upcoming':[]}
    for job in jobs:
        if job.dismissed_at or job.status in ('Rejected','Offer Received') or not job.follow_up_date:continue
        try:due=date.fromisoformat(job.follow_up_date)
        except ValueError:continue
        bucket='overdue' if due<today else 'today' if due==today else 'upcoming' if due<=today+timedelta(days=7) else None
        if bucket:groups[bucket].append(job)
    for values in groups.values():values.sort(key=lambda job:job.follow_up_date)
    return groups


def populations(db,jobs):
    bind=db.get_bind() if hasattr(db,'get_bind') else db
    tables=set(inspect(bind).get_table_names())
    def rows(name):
        return [dict(r) for r in db.execute(text(f'SELECT * FROM {name} ORDER BY id')).mappings()] if name in tables else []
    by_id={j.id:j for j in jobs};by_url={}
    for job in jobs:
        url=normalize_url(job.url)
        if url:by_url.setdefault(url,set()).add(job.id)
    info={id:dict(manual=False,legacy=False,prepared=False,verified=False,uncertain=False,blocked=False) for id in by_id}
    def targets(job_id,url=''):
        ids={job_id} if job_id in by_id else set()
        if job_id in by_id:url=url or by_id[job_id].url
        return ids | by_url.get(normalize_url(url),set())
    def flag(job_id,key,url=''):
        for id in targets(job_id,url):info[id][key]=True
    for job in jobs:
        status=(job.status or '').strip().casefold()
        if status in REPORTED_STATUSES or (status=='rejected' and job.applied_date):flag(job.id,'manual')
    for row in rows('application_history'):
        status=(row.get('status') or '').casefold()
        if status=='submitted':flag(row.get('job_id'),'legacy',row.get('application_url') or '')
        if status in ('uncertain','pending','processing'):flag(row.get('job_id'),'uncertain',row.get('application_url') or '')
    for table,prepared_states in (('browser_applications',{'Form Completed','Awaiting Final Approval'}),('application_queue',{'ready_for_review','approved'})):
        latest={}
        for row in rows(table):
            job_id=row.get('job_id');latest[job_id]=row
            state=row.get('state')
            if state=='externally_submitted':flag(job_id,'manual')
            if state=='Submitted':flag(job_id,'legacy')
            if state in ('Submission Uncertain','Submission Uncertain — not confirmed'):flag(job_id,'uncertain')
        for job_id,row in latest.items():
            if job_id not in info:continue
            if row.get('state') in prepared_states:info[job_id]['prepared']=True
            elif row.get('state') in ('Awaiting User Information','Awaiting Authentication','Failed','Manual Application Required','queued','preparing','failed','skipped'):
                info[job_id]['blocked']=True
    packages={r['id']:r for r in rows('pilot_packages')};latest_events={}
    for row in rows('pilot_events'):
        parent=packages.get(row['package_id'])
        if not parent:continue
        job_id=parent['job_id'];state=row['state'];latest_events[parent['id']]=row
        if state=='SUBMITTED_VERIFIED':flag(job_id,'verified',parent.get('posting_key') or '')
        if state=='UNKNOWN_OUTCOME':flag(job_id,'uncertain',parent.get('posting_key') or '')
    latest_packages={}
    for package in packages.values():latest_packages[package['job_id']]=package
    for package_id,row in latest_events.items():
        parent=packages[package_id];job_id=parent['job_id'];state=row['state']
        if state in ('AUTHORIZED','SUBMITTING'):flag(job_id,'uncertain',parent.get('posting_key') or '')
        if job_id in info and latest_packages[job_id]['id']==package_id:
            if state=='READY_FOR_REVIEW':info[job_id]['prepared']=True
            elif state in ('PREPARED','MANUAL_REVIEW_REQUIRED','FAILED_BEFORE_SUBMISSION'):info[job_id]['blocked']=True
    # Derived submission facts include explicit manual reporting activities and
    # preserve closed/applied records even when their display lifecycle changes.
    from app.application_lifecycle import read_snapshot,derive
    lifecycle=derive(read_snapshot(db))
    for id,row in lifecycle.items():
        if id not in info:continue
        for kind,key in (('manual','manual'),('legacy','legacy'),('verified','verified')):
            if kind in row['submission_kinds']:info[id][key]=True
    dismissed={j.id for j in jobs if j.dismissed_at}
    submitted={id for id,r in info.items() if r['manual'] or r['legacy'] or r['verified']}
    active={j.id for j in jobs if not j.dismissed_at and (j.status or '').strip().casefold() in OPEN_STATUSES and j.id not in submitted and not info[j.id]['uncertain']}
    ready={id for id in active if info[id]['prepared'] and not info[id]['blocked']}
    groups={'active':active,'applied':submitted,'ready':ready,'dismissed':dismissed,'all':set(by_id)}
    started={r.get('job_id') for r in rows('manual_application_events') if r.get('event_type')=='APPLICATION_STARTED'}
    labels={}
    for id,r in info.items():
        values=[]
        if id in started and id not in submitted:values.append('Application Started; submission not confirmed')
        if r['manual']:values.append('Manually reported application')
        if r['legacy']:values.append('Existing submission record; not employer-verified by pilot')
        if r['prepared']:values.append('Prepared locally; not submission evidence')
        if r['verified']:values.append('Employer-verified submission (SUBMITTED_VERIFIED)')
        if r['uncertain']:values.append('Uncertain or in-progress submission; manual review required')
        labels[id]=values
    return dict(groups=groups,counts={key:len(ids) for key,ids in groups.items()},labels=labels)
