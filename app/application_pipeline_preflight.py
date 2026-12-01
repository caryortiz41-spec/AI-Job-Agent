"""Read-only overview of application automation stages and actual release gates."""
from sqlalchemy import inspect, text
from app.database import engine
from app import application_autonomy
from app.application_readiness import latest_for_jobs, recent
from app.controlled_submission import LIVE_RELEASE_AUTHORIZATION
from app import application_automation
from app.application_browser.profile import confirmed_contact


def contact_answer_health(source=None, saved=None):
    """Read-only contact status, without returning or exposing answer values."""
    if source is None:source=application_automation.candidate_source()
    if saved is None:saved=application_automation.answers()
    status=[]
    for key in ('email','phone','linkedin'):
        row=saved.get(key)
        if key in source.get('fields',{}):
            state='Confirmed in profile'
        elif not row or not row.get('authorized'):
            state='Missing verified answer'
        elif row.get('profile_sha256')!=source['sha256']:
            state='Needs reconfirmation after profile update'
        else:
            # Confirm format and source binding with the same production validator.
            state='Current saved answer' if confirmed_contact_from_source(source,row,key) else 'Requires review'
        status.append({'key':key,'status':state})
    return status


def confirmed_contact_from_source(source,row,key):
    # The profile catalog is versioned; no personal value is returned from this function.
    from app.application_browser.profile import resolve
    record,_=resolve(key,source,{key:row})
    if not record:return False
    value=record.get('value','')
    import re
    if key=='email':return bool(re.fullmatch(r'[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}',value,re.I))
    if key=='phone':return bool(re.fullmatch(r'[+()0-9 .-]{7,30}',value) and 10<=len(re.sub(r'\D','',value))<=15)
    if key=='linkedin':return bool(re.fullmatch(r'https://(?:www\.)?linkedin\.com/in/[A-Za-z0-9_-]+/?',value,re.I))
    return False


def pipeline_snapshot(candidate_rows=None, *, db_engine=None, settings=None, assessments=None, release=None, recent_reviews=None, contacts=None):
    """No migrations, assessments, network requests, uploads or employer submissions."""
    db_engine=db_engine or engine
    if candidate_rows is None: candidate_rows=[]
    if settings is None: settings=application_autonomy.settings()
    ids=[row['job_id'] for row in candidate_rows[:10]]
    if assessments is None: assessments=latest_for_jobs(ids,db_engine=db_engine) if ids else {}
    if release is None: release=LIVE_RELEASE_AUTHORIZATION
    if recent_reviews is None:recent_reviews=recent(6,db_engine=db_engine)
    if contacts is None:contacts=contact_answer_health()
    with db_engine.connect() as db:
        queue=[]
        if inspect(db).has_table('application_queue'):
            queue=[dict(row) for row in db.execute(text('''SELECT job_id, state, source FROM application_queue
                    WHERE state IN ('queued','preparing','ready_for_review','approved','failed')
                    ORDER BY id DESC LIMIT 10''')).mappings()]
        submissions=0
        if inspect(db).has_table('application_history'):
            submissions=db.execute(text("SELECT COUNT(*) FROM application_history WHERE lower(status)='submitted'")).scalar() or 0
    candidates=[]
    for row in candidate_rows[:10]:
        assessment=assessments.get(row['job_id'])
        candidates.append({'job_id':row['job_id'],'company':row.get('company',''),
                           'title':row.get('title',''),
                           'readiness':assessment.get('status','Unverified') if assessment else 'Not assessed',
                           'blocker_count':len(assessment.get('blockers',[])) if assessment else None,
                           'application_approval':row.get('eligibility','Unknown')})
    reviewed=[{'job_id':r['job_id'],'company':r.get('company') or '',
               'title':r.get('title') or '',
               'status':r.get('status') or 'Unknown',
               'required_gaps':list(r.get('unsupported_documented_technical_requirements') or []),
               'blocker_count':len(r.get('blockers') or [])} for r in recent_reviews[:6]]
    return {'compatibility_enabled':bool(settings.get('compatibility_enabled')),
            'preparation_enabled':bool(settings.get('preparation_enabled')),
            'cover_letters_enabled':bool(settings.get('cover_letters_enabled')),
            'submission_enabled':release is not None,
            'submission_policy':'Locked: a particular reviewed package and posting require separate release' if release is None else 'A specific package release is configured; no blanket submission permission',
            'queue':queue,'candidates':candidates,'recent_reviews':reviewed,'contact_answers':contacts,
            'local_submitted_records':submissions,
            'note':'An unassessed job or prepared document is not evidence of a completed employer application.'}
