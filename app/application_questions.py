"""Read-only question inbox assembled from local browser preparation issues.

Never reads employer secrets, displays answer values, or authorizes submissions.
The existing source-grounded answer resolver determines whether reuse is eligible.
"""
import json
import re
from collections import Counter
from sqlalchemy import inspect, text
from app.application_browser.profile import CONTACT_KEYS, ASSERTION_KEYS, SENSITIVE, resolve

SAFE_KEYS = frozenset(CONTACT_KEYS | ASSERTION_KEYS)
KEY_PATTERN = re.compile(r'^[a-z][a-z0-9_]{0,63}$')


def inbox(engine, limit=100, *, source=None, answers=None):
    """Summarize pending issues; a saved answer never clears a prior employer validation error."""
    with engine.connect() as db:
        if not inspect(db).has_table('browser_applications'):
            return []
        records = db.execute(text("""SELECT id,job_id,company,title,state,issues_json
            FROM browser_applications WHERE state IN
            ('Awaiting User Information','Awaiting Authentication','Manual Application Required')
            ORDER BY updated_at DESC,id DESC LIMIT :limit"""), {'limit': min(max(int(limit),1),100)}).mappings()
        items=[]
        for record in records:
            try:
                issues=json.loads(record['issues_json'] or '[]')
            except (ValueError, TypeError):
                issues=[]
            if not isinstance(issues,list):issues=[]
            for issue in issues[:30]:
                if not isinstance(issue,dict):continue
                key=issue.get('field')
                if not isinstance(key,str) or not KEY_PATTERN.fullmatch(key):key='unmapped'
                # Do not render untrusted employer text, error reasons, or candidate values.
                safe=key in SAFE_KEYS and not SENSITIVE.search(key) and record['state']=='Awaiting User Information'
                ready=False
                if safe and source is not None and answers is not None:
                    try:
                        value,problem=resolve(key,source,answers)
                        ready=bool(value and not problem)
                    except (ValueError,TypeError,KeyError):
                        ready=False
                from app.application_browser.question_capture import safe_prompt
                review_prompt=issue.get('review_prompt')
                # Revalidate stored text as untrusted data, never allow a safe key to
                # become a free-text answer approval or bypass manual review.
                if safe or not isinstance(review_prompt,str) or not safe_prompt({'required':True,'type':'text','label':review_prompt}):
                    review_prompt=None
                items.append({'application_id':record['id'],'job_id':record['job_id'],
                    'company':record['company'],'title':record['title'],
                    'state':record['state'],'field_key':key if safe else 'manual_review',
                    'review_prompt':review_prompt if record['state']=='Awaiting User Information' else None,
                    'can_save':safe and not ready,'answer_ready':ready,
                    'message':('A current approved answer is available; preparation must be rerun and validated.' if ready else
                        'Review and save an answer for this recognized field.' if safe else
                        'Manual review required; no answer is saved automatically.')})
        return items


def review_summary(items):
    """Count review work without reading or exposing answer contents."""
    counts=Counter('ready' if item['answer_ready'] else 'answer_needed' if item['can_save'] else 'manual_review' for item in items)
    return {key:counts[key] for key in ('answer_needed','ready','manual_review')}


def draft_status_summary(items):
    """Count exact application-scoped written approvals, not employer readiness.

    Approval means only that the most recent local draft is approved.
    Remaining issues and employer validation are entirely separate.
    """
    counts={'approved_local_drafts':0,'written_answers_needed':0,
            'recognized_answers_ready':0,'other_manual_reviews':0}
    for item in items:
        if item.get('review_prompt'):
            key='approved_local_drafts' if item.get('draft_approved_locally') else 'written_answers_needed'
        elif item.get('answer_ready'):
            key='recognized_answers_ready'
        else:
            key='other_manual_reviews'
        counts[key]+=1
    return counts

def home_question_status(engine,limit=100):
    """Read-only, privacy-preserving current-question summary for the home page.

    Only latest exact, application-scoped local approval is counted. No saved
    answer values are exposed and no employer eligibility is inferred.
    """
    from app.question_answer_review import approval_statuses, fingerprint, valid_prompt
    items=inbox(engine,limit=limit)
    approvals=approval_statuses(engine,items)
    for item in items:
        prompt=item.get('review_prompt')
        item['draft_approved_locally']=bool(
            approvals.get((item['application_id'],fingerprint(prompt)))) if valid_prompt(prompt) else False
    return draft_status_summary(items)

def approval_queue(items):
    """Group outstanding review items by safe canonical key; never infer a question's text.

    Unknown controls are grouped as manual review and remain tied to their
    originating application. Saved answer values are never returned.
    """
    grouped={}
    for item in items:
        if item.get('answer_ready'):
            continue
        key=item.get('field_key')
        safe=bool(item.get('can_save')) and key in SAFE_KEYS and not SENSITIVE.search(key)
        group_key=key if safe else 'manual_review'
        entry=grouped.setdefault(group_key,{'field_key':group_key,
            'can_approve':safe,'applications':[], 'count':0})
        application_id=item.get('application_id')
        if isinstance(application_id,int) and application_id>0 and application_id not in entry['applications']:
            entry['applications'].append(application_id)
            entry['count']+=1
    return sorted(grouped.values(),key=lambda row:(not row['can_approve'],row['field_key']))
