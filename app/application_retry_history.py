"""Read-only browser preparation attempt history from existing audit events."""
from sqlalchemy import text

FINISHED={'PREPARATION_FINISHED_NOT_SUBMITTED','PREPARATION_REVIEW_REQUIRED',
          'BROWSER_WORKER_FAILED','PREPARATION_SAFETY_STOP','JOB_CHANGED_DURING_PREPARATION'}

def classify(code):
    """Only fixed audit codes, never raw error text or candidate answers."""
    categories={
        'PREPARATION_FINISHED_NOT_SUBMITTED':('Local preparation finished','Review current questions'),
        'PREPARATION_REVIEW_REQUIRED':('Form or field review needed','Review outstanding questions'),
        'BROWSER_WORKER_FAILED':('Browser worker unavailable','Review application details'),
        'PREPARATION_SAFETY_STOP':('Safety check stopped preparation','Review application details'),
        'JOB_CHANGED_DURING_PREPARATION':('Job eligibility changed','Review application details'),
        'BROWSER_BUSY_OR_READINESS_CHANGED':('Worker busy or readiness changed','Review application details'),
        'INTERRUPTED_WORKFLOW_RECOVERED':('Interrupted workflow recovered','Review application details'),
    }
    return categories.get(code,('Preparation not finished','Review application details'))


def history(engine,application_ids,limit=5):
    ids={x for x in application_ids if isinstance(x,int) and x>0}
    if not ids:return {}
    result={i:[] for i in ids}
    with engine.connect() as db:
        for app_id in ids:
            events=db.execute(text('''SELECT occurred_at,state,code,attempt_id FROM browser_application_events
                WHERE application_id=:id AND attempt_id IS NOT NULL ORDER BY id DESC LIMIT 250'''),{'id':app_id}).mappings()
            grouped={}
            for event in events:
                token=event['attempt_id']
                attempt=grouped.setdefault(token,{'started_at':None,'last_at':event['occurred_at'],
                    'outcome':'In progress or interrupted','last_state':event['state'],
                    'category':'Preparation not finished','review_label':'Review application details'})
                if event['code']=='MANUAL_PREPARATION_STARTED':
                    attempt['started_at']=event['occurred_at']
                if event['code'] in FINISHED and attempt['outcome']=='In progress or interrupted':
                    attempt['outcome']='Completed locally; not submitted' if event['code']=='PREPARATION_FINISHED_NOT_SUBMITTED' else 'Stopped; review required'
                    attempt['category'],attempt['review_label']=classify(event['code'])
            result[app_id]=list(grouped.values())[:limit]
    return result
