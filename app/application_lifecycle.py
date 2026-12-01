"""Derived application lifecycle. Never rewrites application facts or emits evidence."""
from datetime import date,datetime,timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import json,os,tempfile,fcntl
from sqlalchemy import inspect,text
from app.application_duplicates import normalize_url

ROOT=Path(__file__).resolve().parents[1]
SETTINGS=ROOT/'config/application_lifecycle.json'
EASTERN=ZoneInfo('America/New_York')
LABELS={'awaiting':'Applied / Awaiting Response','inactive':'No Response / Inactive',
        'rejected':'Rejected by Employer','interviewing':'Interviewing','offers':'Offer Received',
        'date_verification':'Awaiting Date Verification'}
FILTERS={'all':'All Applied','awaiting':'Awaiting Response','inactive':'No Response / Inactive',
         'rejected':'Rejected','interviewing':'Interviewing','offers':'Offer Received'}
NOTICE='Derived current lifecycle, not new submission evidence or employer communication. Inactivity is not employer rejection.'


def settings(path=None):
    path=Path(path or SETTINGS)
    if not path.exists():return {'threshold_days':21,'revision':0,'jobs_per_page':100}
    value=json.loads(path.read_text())
    if type(value.get('threshold_days')) is not int or not 1<=value['threshold_days']<=3650:raise ValueError('Invalid lifecycle threshold configuration')
    value.setdefault('jobs_per_page',100)
    return value


def save_settings(threshold_days,revision,path=None,*,jobs_per_page=None):
    if type(threshold_days) is not int or not 1<=threshold_days<=3650:raise ValueError('Use an inactivity threshold between 1 and 3650 calendar days')
    path=Path(path or SETTINGS);path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    with (path.parent/(path.name+'.lock')).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        current=settings(path)
        if revision!=current['revision']:raise ValueError('Settings changed; reload before saving')
        from app.job_pagination import choice
        page_size=choice(current.get('jobs_per_page',100) if jobs_per_page is None else jobs_per_page,preference=True)
        value=dict(jobs_per_page=page_size,threshold_days=threshold_days,revision=revision+1,updated_at=datetime.now(timezone.utc).isoformat())
        fd,name=tempfile.mkstemp(dir=path.parent,prefix='.lifecycle-')
        try:
            with os.fdopen(fd,'w') as output:
                json.dump(value,output,indent=2);output.flush();os.fsync(output.fileno())
            os.replace(name,path)
        finally:
            if os.path.exists(name):os.unlink(name)
    return value


def day(value):
    if not value:return None
    try:
        value=str(value)
        if len(value)==10:return date.fromisoformat(value)
        stamp=datetime.fromisoformat(value.replace('Z','+00:00'))
        return stamp.astimezone(EASTERN).date() if stamp.tzinfo else stamp.date()
    except (ValueError,TypeError,OverflowError):return None


def read_snapshot(db):
    bind=db.get_bind() if hasattr(db,'get_bind') else db
    tables=set(inspect(bind).get_table_names())
    names={'jobs':'jobs','history':'application_history','queue':'application_queue',
           'revisions':'job_search_activity_revisions','pilot_packages':'pilot_packages','pilot_events':'pilot_events','manual_attempts':'manual_application_attempts','manual_events':'manual_application_events'}
    result={}
    for key,table in names.items():
        if table not in tables:result[key]=[];continue
        columns='*'
        if key=='jobs':
            available={r['name'] for r in inspect(bind).get_columns(table)}
            columns=','.join(name for name in ('id','company','title','url','status','applied_date') if name in available)
        result[key]=[dict(r) for r in db.execute(text('SELECT '+columns+' FROM '+table+' ORDER BY id')).mappings()]
    return result


def derive(snapshot,threshold_days=21,as_of=None):
    today=day(as_of) if as_of else datetime.now(EASTERN).date()
    if today is None:raise ValueError('Invalid lifecycle assessment date')
    if type(threshold_days) is not int or not 1<=threshold_days<=3650:raise ValueError('Invalid inactivity threshold')
    jobs={j['id']:j for j in snapshot.get('jobs',[])};urls={}
    for j in jobs.values():
        key=normalize_url(j.get('url'))
        if key:urls.setdefault(key,set()).add(j['id'])
    facts={id:dict(submitted=False,kinds=set(),dates=[],responses=[],interview=False,bad_date=False) for id in jobs}
    def targets(job_id=None,url=''):
        ids={job_id} if job_id in jobs else set()
        return ids|urls.get(normalize_url(url or jobs.get(job_id,{}).get('url')),set())
    def submission(job_id,raw,source,kind,explicit=False,url=''):
        for id in targets(job_id,url):
            f=facts[id];f['submitted']=True;f['kinds'].add(kind)
            if raw and day(raw):f['dates'].append((day(raw),explicit,source))
            elif raw and explicit:f['bad_date']=True
    history={r['id']:r for r in snapshot.get('history',[])}
    queues={r['id']:r for r in snapshot.get('queue',[])}
    manual_history={r.get('application_history_id') for r in queues.values() if r.get('state')=='externally_submitted'}
    for id,j in jobs.items():
        status=(j.get('status') or '').strip().casefold()
        if status in ('applied','interviewing','offer','offer received','rejected'):
            submission(id,j.get('applied_date'),'jobs:'+str(id)+':applied_date','manual',True)
        if status in ('rejected','interviewing','offer','offer received'):
            for target in targets(id):facts[target]['responses'].append('jobs:'+str(id)+':status')
    for r in history.values():
        if (r.get('status') or '').casefold()=='submitted':
            submission(r.get('job_id'),None if r['id'] in manual_history else r.get('submitted_at'),'history:'+str(r['id']),'legacy',url=r.get('application_url') or '')
    for r in queues.values():
        if r.get('state')=='externally_submitted':
            # This timestamp is the recording/confirmation time, not a verified external application date.
            submission(r.get('job_id'),None,'queue:'+str(r['id']),'manual')
    packages={r['id']:r for r in snapshot.get('pilot_packages',[])}
    for r in snapshot.get('pilot_events',[]):
        if r.get('state')=='SUBMITTED_VERIFIED' and r.get('package_id') in packages:
            p=packages[r['package_id']]
            submission(p.get('job_id'),r.get('occurred_at'),'pilot_events:'+str(r['id']),'verified',url=p.get('posting_key') or '')
    for r in snapshot.get('manual_events',[]):
        if r.get('event_type')=='MANUALLY_CONFIRMED_SUBMITTED':
            submission(r.get('job_id'),r.get('submitted_on'),'manual_application_events:'+str(r['id']),'manual',True)
    latest={}
    for r in snapshot.get('revisions',[]):
        old=latest.get(r['activity_id'])
        if old is None or r['revision']>old['revision']:latest[r['activity_id']]=r
    for r in latest.values():
        if r.get('voided') or r.get('is_planned'):continue
        jid=r.get('job_id');ref=(r.get('application_reference') or '').split(':',1)
        if len(ref)==2 and ref[1].isdigit():
            if ref[0]=='job':jid=int(ref[1])
            elif ref[0]=='history':jid=history.get(int(ref[1]),{}).get('job_id',jid)
            elif ref[0]=='queue':jid=queues.get(int(ref[1]),{}).get('job_id',jid)
        kind=r.get('activity_type');source='activity:'+str(r['activity_id'])+':revision:'+str(r['revision'])
        if kind=='application':submission(jid,r.get('event_date'),source,'manual',True,r.get('posting_url') or '')
        if kind in ('employer_response','interview'):
            occurred=day(r.get('event_date'))
            if occurred and occurred>today:continue
            for id in targets(jid,r.get('posting_url') or ''):
                facts[id]['responses'].append(source)
                if kind=='interview':facts[id]['interview']=True
    result={}
    for id,j in jobs.items():
        f=facts[id]
        if not f['submitted']:continue
        raw=j.get('applied_date');source='jobs:'+str(id)+':applied_date'
        if raw and not any(s==source for d,e,s in f['dates']):
            if day(raw):f['dates'].append((day(raw),True,source))
            else:f['bad_date']=True
        explicit={d for d,e,s in f['dates'] if e};candidates=explicit or {d for d,e,s in f['dates']}
        application_date=next(iter(candidates)) if len(candidates)==1 and not f['bad_date'] else None
        if application_date and application_date>today:application_date=None
        age=(today-application_date).days if application_date else None
        status=(j.get('status') or '').strip().casefold()
        if status=='rejected':state='rejected'
        elif status in ('offer','offer received'):state='offers'
        elif status=='interviewing' or f['interview']:state='interviewing'
        elif application_date is None:state='date_verification'
        elif not f['responses'] and age>=threshold_days:state='inactive'
        else:state='awaiting'
        result[id]=dict(job_id=id,company=j.get('company') or '',title=j.get('title') or '',
                        state=state,label=LABELS[state],original_status=j.get('status'),
                        application_date=application_date.isoformat() if application_date else None,
                        date_verification_required=application_date is None,days_since_application=age,
                        response_recorded=bool(f['responses']) or status in ('rejected','interviewing','offer','offer received'),
                        response_sources=f['responses'],date_sources=[s for d,e,s in f['dates']],
                        submission_kinds=sorted(f['kinds']),threshold_days=threshold_days,as_of=today.isoformat())
    return result


def matches(row,choice):
    return choice in ('','all') or row['state']==choice or (choice=='awaiting' and row['state']=='date_verification')


def summary(values):
    return {key:sum(matches(row,key) for row in values.values()) for key in FILTERS if key!='all'}


def for_jobs(db,threshold_days=None,as_of=None):
    return derive(read_snapshot(db),threshold_days if threshold_days is not None else settings()['threshold_days'],as_of)


def grid(values):
    return [['Application Status — derived current view, not employer rejection evidence'],[NOTICE],
            ['Job ID','Employer','Position','Original tracking status','Recorded application date','Derived lifecycle','Threshold (calendar days)','As of']]+[
             [r['job_id'],r['company'],r['title'],r['original_status'] or '',r['application_date'] or 'Awaiting Date Verification',r['label'],r['threshold_days'],r['as_of']] for r in values.values()]
