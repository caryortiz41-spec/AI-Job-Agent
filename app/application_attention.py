"""Read-only consolidated preparation attention queue. No answer contents."""
from sqlalchemy import text
from app.application_questions import inbox
from app.application_retry_history import history


FILTERS=('all','authentication','missing_answers','failed_preparation','manual_review')

def classify(row):
    if row['authentication']:
        return 'authentication',1,'Authentication required'
    if row['state']=='Failed':
        return 'failed_preparation',2,'Failed preparation'
    if row['state']=='Application Started':
        return 'manual_review',3,'Active or interrupted preparation — inspect before recovery'
    if row['safe_questions']:
        return 'missing_answers',4,'Review captured questions and approvals'
    return 'manual_review',5,'Manual application review'


def next_review_step(row):
    """Bounded, data-free next action based only on the local review category.

    These links are for human review; never imply employer submission,
    automatic retry, or approval of a missing answer.
    """
    category=row.get('category')
    if category not in FILTERS or category=='all':
        category=classify(row)[0]
    aid=row.get('application_id')
    if type(aid) is not int or aid<=0:
        return {'label':'Review application queue','instruction':'Check the local application records.',
                'url':'/automatic-applications'}
    details='/automatic-applications/'+str(aid)
    if category=='authentication':
        return {'label':'Review sign-in steps',
                'instruction':'Open the application details to see where authentication stopped. Complete any sign-in or CAPTCHA yourself.',
                'url':details}
    if category=='failed_preparation':
        return {'label':'Inspect preparation failure',
                'instruction':'Check the recorded failure before deciding whether to prepare again. No automatic retry is started.',
                'url':details}
    if category=='missing_answers':
        return {'label':'Review question checklist',
                'instruction':'Review captured professional questions and save answers only after your approval.',
                'url':'/automatic-applications/questions/offline-readiness#review-checklist-'+str(aid)}
    if row.get('state')=='Application Started':
        return {'label':'Check interrupted preparation',
                'instruction':'Inspect the local attempt before starting another preparation.',
                'url':details}
    return {'label':'Review manual requirements',
            'instruction':'Inspect the application details and resolve employer-specific fields yourself.',
            'url':details}

def category_counts(items):
    """Counts distinct applications once in their highest-priority category."""
    counts={key:0 for key in FILTERS}
    for item in items:
        category=item.get('category')
        if category not in FILTERS or category=='all':
            category=classify(item)[0]
        counts['all']+=1
        counts[category]+=1
    return counts


def review_progress(engine,outstanding):
    """Conservative audit-backed review progress; never a submission count.

    A previously flagged application counts as locally cleared only when its
    current state is Form Completed or Awaiting Final Approval and append-only
    audit history confirms a former review-required state.
    """
    current={row['application_id'] for row in outstanding}
    with engine.connect() as db:
        rows=db.execute(text("""SELECT DISTINCT b.id FROM browser_applications b
            WHERE b.state IN ('Form Completed','Awaiting Final Approval')
            AND EXISTS (SELECT 1 FROM browser_application_events e
                WHERE e.application_id=b.id AND e.state IN
                ('Awaiting User Information','Awaiting Authentication','Manual Application Required','Failed'))""")).scalars().all()
    cleared=len(set(rows)-current)
    pending=len(current)
    return {'cleared_locally':cleared,'outstanding':pending,
            'tracked':cleared+pending}


def progress_history(engine,outstanding,limit=100):
    """Read-only review history, grounded in recorded state transitions.

    The earliest audit event showing a review-required state is the first
    *recorded* issue, not necessarily the date an employer first required it.
    """
    if not isinstance(limit,int) or not 1<=limit<=200:
        raise ValueError('Invalid progress history limit')
    pending={row['application_id']:row for row in outstanding}
    with engine.connect() as db:
        records=db.execute(text("""SELECT b.id,b.company,b.title,b.state,
            MIN(CASE WHEN e.state IN ('Awaiting User Information','Awaiting Authentication',
                'Manual Application Required','Failed') THEN e.occurred_at END) AS first_issue_at,
            MAX(CASE WHEN e.state IN ('Form Completed','Awaiting Final Approval')
                THEN e.occurred_at END) AS last_local_completion_at
            FROM browser_applications b JOIN browser_application_events e
                ON e.application_id=b.id
            WHERE e.state IN ('Awaiting User Information','Awaiting Authentication',
                'Manual Application Required','Failed','Form Completed','Awaiting Final Approval')
            GROUP BY b.id ORDER BY b.id DESC LIMIT :limit"""),{'limit':limit*3}).mappings().all()
    result=[]
    for record in records:
        aid=record['id']
        if aid not in pending and record['state'] not in ('Form Completed','Awaiting Final Approval'):
            continue
        if aid not in pending and not record['first_issue_at']:
            continue
        # A completion state alone is insufficient; audit must record a review issue.
        result.append({'application_id':aid,'company':record['company'],'title':record['title'],
            'state':record['state'],'status':'Outstanding' if aid in pending else 'Locally cleared',
            'first_issue_at':record['first_issue_at'],
            'last_local_completion_at':record['last_local_completion_at'] if aid not in pending else None,
            'category':pending[aid]['priority_label'] if aid in pending else 'Prior review issue',
            'review_url':pending[aid]['review_url'] if aid in pending else '/automatic-applications/'+str(aid)})
        if len(result)>=limit:break
    return result



# Only these fixed state labels may appear in the public read-only timeline.
REVIEW_TIMELINE_STATES=(
    'Awaiting User Information','Awaiting Authentication',
    'Manual Application Required','Failed',
    'Form Completed','Awaiting Final Approval',
)


def progress_timeline(engine,application_ids,limit_per_application=50):
    """Chronological append-only audit states, excluding codes and private answers."""
    if not isinstance(limit_per_application,int) or not 1<=limit_per_application<=100:
        raise ValueError('Invalid timeline limit')
    ids=sorted({i for i in application_ids if isinstance(i,int) and i>0})
    if not ids:return {}
    timeline={aid:[] for aid in ids}
    with engine.connect() as db:
        for aid in ids:
            events=db.execute(text("""SELECT id,occurred_at,state
                FROM browser_application_events WHERE application_id=:aid
                AND state IN ('Awaiting User Information','Awaiting Authentication',
                    'Manual Application Required','Failed','Form Completed','Awaiting Final Approval')
                ORDER BY id DESC LIMIT :limit"""),
                {'aid':aid,'limit':limit_per_application}).mappings().all()
            timeline[aid]=[{'at':event['occurred_at'],'state':event['state']}
                           for event in reversed(events)]
    return timeline

def daily_review(items,limit=5):
    """Bounded, read-only, highest-priority current local review tasks."""
    if not isinstance(limit,int) or not 1<=limit<=10:
        raise ValueError('Daily review limit must be between 1 and 10')
    return sorted(items,key=lambda row:(row['priority'],-row['application_id']))[:limit]


def overview(engine,limit=100,category='all'):
    if category not in FILTERS:raise ValueError('Unknown attention filter')
    questions=inbox(engine,limit=limit)
    grouped={}
    for item in questions:
        aid=item['application_id']
        row=grouped.setdefault(aid,{'application_id':aid,'company':item.get('company'),
            'title':item.get('title'),'state':item.get('state'),
            'questions':0,'authentication':False,'manual':0,'safe_questions':0})
        row['questions']+=1
        row['authentication'] |= item.get('state')=='Awaiting Authentication'
        row['safe_questions']+=bool(item.get('review_prompt'))
        row['manual']+=not bool(item.get('review_prompt'))
    # Include failures with no outstanding question records.
    with engine.connect() as db:
        failed=db.execute(text("""SELECT id,company,title,state FROM browser_applications
            WHERE state IN ('Failed','Application Started') ORDER BY updated_at DESC,id DESC LIMIT :limit"""),{'limit':limit}).mappings()
        for item in failed:
            grouped.setdefault(item['id'],{'application_id':item['id'],
                'company':item['company'],'title':item['title'],'state':item['state'],
                'questions':0,'authentication':False,'manual':0,'safe_questions':0})
    attempts=history(engine,list(grouped))
    for aid,row in grouped.items():
        recent=attempts.get(aid,[])
        row['last_category']=recent[0]['category'] if recent else 'No recorded attempt outcome'
        row['last_at']=recent[0]['last_at'] if recent else None
        row['category'],row['priority'],row['priority_label']=classify(row)
        row['review_url']=('/automatic-applications/questions/offline-readiness#review-checklist-'+str(aid)
            if row['safe_questions'] else '/automatic-applications/'+str(aid))
        row['next_step']=next_review_step(row)
    return sorted((row for row in grouped.values() if category=='all' or row['category']==category),
        key=lambda row:(row['priority'],-row['application_id']))
