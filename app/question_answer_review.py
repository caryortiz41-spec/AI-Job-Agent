"""Local, opt-in draft/approval records for exact unfamiliar application prompts.

Not wired to the browser's answer resolver. Never sends employer requests.
"""
import hashlib
from datetime import datetime, timezone
from sqlalchemy import inspect, text
from app.application_browser.question_capture import safe_prompt

TABLE='application_question_drafts'

def valid_prompt(prompt):
    return isinstance(prompt,str) and safe_prompt({'required':True,'type':'text','label':prompt})==prompt

def fingerprint(prompt):
    if not valid_prompt(prompt):raise ValueError('Question is not eligible for drafting')
    return hashlib.sha256(prompt.encode('utf-8')).hexdigest()

def migrate(engine):
    with engine.begin() as db:
        db.exec_driver_sql('''CREATE TABLE IF NOT EXISTS application_question_drafts(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            application_id INTEGER NOT NULL,
            prompt_sha256 TEXT NOT NULL,
            answer TEXT NOT NULL,
            approved INTEGER NOT NULL CHECK(approved IN (0,1)),
            created_at TEXT NOT NULL)''')
        for operation in ('UPDATE','DELETE'):
            db.exec_driver_sql(f'''CREATE TRIGGER IF NOT EXISTS immutable_question_drafts_{operation.lower()}
                BEFORE {operation} ON application_question_drafts
                BEGIN SELECT RAISE(ABORT,'Append-only answer review'); END''')

def save(engine,application_id,prompt,answer,*,approved=False):
    if not isinstance(application_id,int) or application_id<=0:raise ValueError('Invalid application')
    sha=fingerprint(prompt)
    if not isinstance(answer,str) or not answer.strip() or len(answer)>1500:raise ValueError('Answer must be 1–1500 characters')
    if any(ord(c)<32 and c not in '\n\t' for c in answer):raise ValueError('Invalid answer characters')
    # Require explicit review confirmation for every approval, not just drafting.
    with engine.begin() as db:
        if not inspect(db).has_table('browser_applications'):raise ValueError('Application not found')
        row=db.execute(text("SELECT issues_json,state FROM browser_applications WHERE id=:id"),{'id':application_id}).mappings().first()
        if not row or row['state']!='Awaiting User Information':raise ValueError('Application is not awaiting information')
        import json
        try:issues=json.loads(row['issues_json'])
        except (ValueError,TypeError):raise ValueError('Invalid application issue data')
        if not isinstance(issues,list) or not any(isinstance(issue,dict) and issue.get('review_prompt')==prompt and str(issue.get('field','')).startswith('control_') for issue in issues):
            raise ValueError('Question is no longer pending for this application')
        db.execute(text('''INSERT INTO application_question_drafts(application_id,prompt_sha256,answer,approved,created_at)
            VALUES(:id,:sha,:answer,:approved,:stamp)'''),dict(id=application_id,sha=sha,answer=answer.strip(),approved=int(approved),stamp=datetime.now(timezone.utc).isoformat()))

def latest(engine,application_id,prompt):
    sha=fingerprint(prompt)
    with engine.connect() as db:
        if not inspect(db).has_table(TABLE):return None
        row=db.execute(text('''SELECT id,answer,approved,created_at FROM application_question_drafts
            WHERE application_id=:id AND prompt_sha256=:sha ORDER BY id DESC LIMIT 1'''),dict(id=application_id,sha=sha)).mappings().first()
        return dict(row) if row else None


def history(engine,application_id,prompt,limit=20):
    """Read-only exact-question revision history; never fed to employer browser."""
    if not isinstance(application_id,int) or application_id<=0:raise ValueError('Invalid application')
    sha=fingerprint(prompt)
    with engine.connect() as db:
        if not inspect(db).has_table(TABLE):return []
        rows=db.execute(text('''SELECT id,answer,approved,created_at FROM application_question_drafts
            WHERE application_id=:id AND prompt_sha256=:sha
            ORDER BY id DESC LIMIT :limit'''),
            {'id':application_id,'sha':sha,'limit':min(max(int(limit),1),20)}).mappings()
        return [dict(row) for row in rows]


def exact_prompt_suggestions(engine,application_id,prompt,limit=5):
    """Read-only candidates from *other* applications with byte-identical prompts.

    These are review suggestions, never approvals for a new employer or form.
    Do not include the employer identity or expose other application identifiers.
    """
    if not isinstance(application_id,int) or application_id<=0:
        raise ValueError('Invalid application')
    sha=fingerprint(prompt)
    with engine.connect() as db:
        if not inspect(db).has_table(TABLE):return []
        rows=db.execute(text('''SELECT id,answer,created_at FROM application_question_drafts
            WHERE prompt_sha256=:sha AND application_id != :application_id AND approved=1
            ORDER BY id DESC LIMIT :limit'''),
            {'sha':sha,'application_id':application_id,'limit':min(max(int(limit),1),5)}).mappings()
        return [dict(row) for row in rows]


def select_suggestion(engine,application_id,prompt,suggestion_id):
    """Read-only exact approved suggestion, never persisted for the destination."""
    if not isinstance(suggestion_id,int) or suggestion_id<=0:raise ValueError('Invalid suggestion')
    if not isinstance(application_id,int) or application_id<=0:raise ValueError('Invalid application')
    sha=fingerprint(prompt)
    with engine.connect() as db:
        if not inspect(db).has_table(TABLE):return None
        row=db.execute(text('''SELECT answer FROM application_question_drafts
            WHERE id=:id AND application_id != :application_id
            AND prompt_sha256=:sha AND approved=1'''),
            {'id':suggestion_id,'application_id':application_id,'sha':sha}).mappings().first()
        return row['answer'] if row else None


def approval_statuses(engine,questions):
    """Batch read approval status without exposing answers or employer writes.

    The latest revision wins, including a newer unapproved draft.
    """
    if not questions:return {}
    candidates=[]
    for item in questions:
        application_id=item.get('application_id')
        prompt=item.get('review_prompt')
        if isinstance(application_id,int) and application_id>0 and valid_prompt(prompt):
            candidates.append((application_id,fingerprint(prompt)))
    if not candidates:return {}
    with engine.connect() as db:
        if not inspect(db).has_table(TABLE):return {}
        rows=db.execute(text('''SELECT application_id,prompt_sha256,approved
            FROM application_question_drafts ORDER BY id DESC''')).mappings()
        desired=set(candidates)
        status={}
        for row in rows:
            key=(row['application_id'],row['prompt_sha256'])
            if key in desired and key not in status:
                status[key]=bool(row['approved'])
            if len(status)==len(desired):break
        return status


def local_preparation_preview(engine,application_id,prompt):
    """Fail-closed readiness for a future offline-only browser fill.

    Checks the original pending question and latest exact scoped approval.
    No browser calls, no employer writes, no application state transitions.
    """
    import json
    if not isinstance(application_id,int) or application_id<=0:
        raise ValueError('Invalid application')
    sha=fingerprint(prompt)
    with engine.connect() as db:
        if not inspect(db).has_table('browser_applications'):
            return {'eligible':False,'reason':'Application unavailable'}
        row=db.execute(text('SELECT state,issues_json FROM browser_applications WHERE id=:id'),{'id':application_id}).mappings().first()
        if not row or row['state']!='Awaiting User Information':
            return {'eligible':False,'reason':'Application is not awaiting information'}
        try:issues=json.loads(row['issues_json'])
        except (ValueError,TypeError):issues=[]
        if not isinstance(issues,list) or not any(
            isinstance(issue,dict) and issue.get('review_prompt')==prompt
            and str(issue.get('field','')).startswith('control_') for issue in issues):
            return {'eligible':False,'reason':'Exact question is no longer pending'}
        if not inspect(db).has_table(TABLE):
            return {'eligible':False,'reason':'No approved answer'}
        latest=db.execute(text('''SELECT approved,answer FROM application_question_drafts
            WHERE application_id=:id AND prompt_sha256=:sha ORDER BY id DESC LIMIT 1'''),
            {'id':application_id,'sha':sha}).mappings().first()
        if not latest or not latest['approved']:
            return {'eligible':False,'reason':'Latest answer is not approved'}
        # Deliberately return no answer text; the browser remains disconnected.
        return {'eligible':True,'reason':'Approved locally; offline form matching still required'}
