"""Existing exception decisions, extended with atomic review and append-only audit."""
import sqlite3,json,hashlib,uuid,getpass,re
from datetime import datetime,timezone
from sqlalchemy import inspect,text
from app.application_eligibility import DATABASE_PATH,load_rules
from app.location_eligibility import evaluate_location
from app.backups import backup_database

VALID_TYPES=('salary','location','category')
VALID_DECISIONS=('pending','approved','rejected')
LABELS={'salary':'Salary','location':'Location','category':'Job Category'}
class ReviewConflict(ValueError):pass

def now():return datetime.now(timezone.utc).isoformat()
def actor():return 'Local dashboard / OS account '+getpass.getuser()+' (browser identity not authenticated)'
def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()


def get_exception_approvals(job_id,db=None):
    def fetch(connection):
        return {kind:decision for kind,decision in connection.execute('SELECT exception_type,decision FROM application_exception_approvals WHERE job_id=?',(job_id,)).fetchall()}
    if db is not None:return fetch(db)
    with sqlite3.connect(DATABASE_PATH) as connection:return fetch(connection)


def records(db,job_id):
    if isinstance(db,sqlite3.Connection):
        cursor=db.execute('SELECT * FROM application_exception_approvals WHERE job_id=? ORDER BY exception_type',(job_id,));keys=[col[0] for col in cursor.description]
        return {row['exception_type']:row for row in (dict(zip(keys,row)) for row in cursor.fetchall())}
    if not inspect(db.get_bind() if hasattr(db,'get_bind') else db).has_table('application_exception_approvals'):return {}
    return {row['exception_type']:dict(row) for row in db.execute(text('SELECT * FROM application_exception_approvals WHERE job_id=:id ORDER BY exception_type'),{'id':job_id}).mappings()}


def audit(db,job_id):
    bind=db.get_bind() if hasattr(db,'get_bind') else db
    if not inspect(bind).has_table('application_exception_audit'):return []
    return [dict(row) for row in db.execute(text('SELECT * FROM application_exception_audit WHERE job_id=:id ORDER BY id DESC'),{'id':job_id}).mappings()]


def applicable_exceptions(job,rules):
    reasons={};minimum=rules['minimum_annual_salary'];low=job.get('salary_min');high=job.get('salary_max')
    if low is None:reasons['salary']='Compensation minimum is not disclosed; confirm it meets your requirements.'
    elif low<minimum:reasons['salary']='Compensation starts below the configured minimum of $'+format(minimum,',')+'.'
    if high is not None and high<minimum:reasons['salary']='Compensation is below the configured minimum. Approval does not override eligibility safeguards.'
    if low is not None and high is not None and low>high:reasons['salary']='The recorded compensation range is inconsistent; review the posting.'
    outcome,reason=evaluate_location(job.get('location'))
    if outcome!='eligible':reasons['location']=reason
    if not job.get('category') or job['category']=='Needs Review' or job['category'] not in rules['approved_categories']:reasons['category']='The recorded job category needs review against your approved categories.'
    return reasons


def review_model(job,existing,rules=None):
    rules=rules or load_rules();applicable=applicable_exceptions(job,rules)
    job_version={key:job.get(key) for key in ('id','salary_min','salary_max','location','category','status','dismissed_at','dismissal_revision')}
    version=digest({'job':job_version,'decisions':existing,'rules':rules})
    return {'records':existing,'applicable':applicable,'version':version,'request_id':uuid.uuid4().hex,'labels':LABELS,
            'rejected':[kind for kind in applicable if existing.get(kind,{}).get('decision')=='rejected']}


def migrate():
    with sqlite3.connect(DATABASE_PATH) as db:
        if db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='application_exception_review_schema'").fetchone():return False
    backup_database()
    with sqlite3.connect(DATABASE_PATH) as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='application_exception_review_schema'").fetchone():return False
        columns={row[1] for row in db.execute('PRAGMA table_info(application_exception_approvals)')}
        if not columns:raise ValueError('Existing exception approval table is required')
        for name in ('decided_by','last_request_id'):
            if name not in columns:db.execute('ALTER TABLE application_exception_approvals ADD COLUMN '+name+' TEXT')
        db.execute('CREATE TABLE application_exception_review_schema(version INTEGER PRIMARY KEY,applied_at TEXT NOT NULL)')
        db.execute('''CREATE TABLE application_exception_audit(id INTEGER PRIMARY KEY AUTOINCREMENT,job_id INTEGER NOT NULL,
            exception_type TEXT NOT NULL,old_decision TEXT,old_reason TEXT,old_decided_at TEXT,old_decided_by TEXT,
            new_decision TEXT,new_reason TEXT,new_decided_at TEXT,new_decided_by TEXT,recorded_at TEXT NOT NULL,
            event_type TEXT NOT NULL,request_id TEXT)''')
        db.execute('''CREATE TABLE application_exception_requests(request_id TEXT PRIMARY KEY,job_id INTEGER NOT NULL,
            payload_hash TEXT NOT NULL,result_json TEXT NOT NULL,created_at TEXT NOT NULL)''')
        # Preserve existing facts with unknown actor; migration time is not the decision time.
        db.execute('''INSERT INTO application_exception_audit(job_id,exception_type,new_decision,new_reason,new_decided_at,new_decided_by,recorded_at,event_type)
            SELECT job_id,exception_type,decision,reason,decided_at,decided_by,?,'legacy_snapshot' FROM application_exception_approvals''',(now(),))
        for operation in ('INSERT','UPDATE'):
            old=('OLD.decision,OLD.reason,OLD.decided_at,OLD.decided_by' if operation=='UPDATE' else 'NULL,NULL,NULL,NULL')
            condition=" WHEN OLD.decision IS NOT NEW.decision OR OLD.reason IS NOT NEW.reason OR OLD.decided_at IS NOT NEW.decided_at OR OLD.decided_by IS NOT NEW.decided_by" if operation=='UPDATE' else ''
            db.execute(f'''CREATE TRIGGER exception_review_{operation.lower()} AFTER {operation} ON application_exception_approvals{condition}
                BEGIN INSERT INTO application_exception_audit(job_id,exception_type,old_decision,old_reason,old_decided_at,old_decided_by,
                    new_decision,new_reason,new_decided_at,new_decided_by,recorded_at,event_type,request_id)
                VALUES(NEW.job_id,NEW.exception_type,{old},NEW.decision,NEW.reason,NEW.decided_at,NEW.decided_by,
                    strftime('%Y-%m-%dT%H:%M:%fZ','now'),'decision_change',NEW.last_request_id); END''')
        for table in ('application_exception_audit','application_exception_requests'):
            for operation in ('UPDATE','DELETE'):db.execute(f"CREATE TRIGGER immutable_{table}_{operation.lower()} BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT,'Append-only exception review history'); END")
        db.execute('INSERT INTO application_exception_review_schema VALUES(1,?)',(now(),))
    return True


def load_job(db,job_id):
    cursor=db.execute('SELECT * FROM jobs WHERE id=?',(job_id,));row=cursor.fetchone()
    if row is None:raise ValueError('Job not found')
    return dict(zip((col[0] for col in cursor.description),row))


def save_review(job_id,action,notes,expected_version,request_id,confirm_rejections=False,*,changed_by=None,_single=None):
    if action not in ('approve_all','reject','single'):raise ValueError('Choose Approve All Exceptions or an individual rejection')
    if action=='single' and _single is None:raise ValueError('Invalid decision request')
    if not isinstance(request_id,str) or not re.fullmatch(r'[a-f0-9]{32}',request_id):raise ReviewConflict('This form is out of date. Reload the job before saving; no decisions were changed.')
    notes={key:notes.get(key,'') for key in VALID_TYPES}
    if any(not isinstance(value,str) or len(value)>2000 for value in notes.values()):raise ValueError('Each optional note must contain at most 2000 characters')
    notes={key:value.strip() for key,value in notes.items()}
    rejection=_single if action=='reject' else None
    if action=='reject' and rejection not in VALID_TYPES:raise ValueError('Choose one exception to reject')
    payload=digest({'job':job_id,'action':action,'notes':notes,'version':expected_version,'override':bool(confirm_rejections),'single':_single})
    with sqlite3.connect(DATABASE_PATH,timeout=15) as db:
        db.execute('BEGIN IMMEDIATE')
        previous=db.execute('SELECT job_id,payload_hash,result_json FROM application_exception_requests WHERE request_id=?',(request_id,)).fetchone()
        if previous:
            if previous[0]!=job_id or previous[1]!=payload:raise ReviewConflict('This form was already used with different changes. Reload to avoid conflicting decisions.')
            return dict(json.loads(previous[2]),duplicate=True)
        job=load_job(db,job_id);existing=records(db,job_id);model=review_model(job,existing)
        if expected_version!=model['version']:raise ReviewConflict('The job, rules or decisions changed since this page loaded. Latest values are shown; no changes were saved.')
        decisions={key:row['decision'] for key,row in existing.items()}
        if action=='approve_all':
            if model['rejected'] and not confirm_rejections:raise ReviewConflict('A previous rejection requires explicit confirmation before bulk approval. No changes were saved.')
            for key in model['applicable']:decisions[key]='approved'
        elif action=='reject':decisions[rejection]='rejected'
        else:
            kind,decision=_single
            if kind not in VALID_TYPES or decision not in VALID_DECISIONS:raise ValueError('Invalid exception decision')
            if existing.get(kind,{}).get('decision')=='rejected' and decision!='rejected' and not confirm_rejections:raise ReviewConflict('Changing a previous rejection requires explicit confirmation')
            decisions[kind]=decision
        changed=0;stamp=now();who=changed_by or actor()
        for key in VALID_TYPES:
            old=existing.get(key);target=decisions.get(key,'pending');note=notes[key]
            if old and old['decision']==target and (old.get('reason') or '').strip()==note:continue
            if not old and key not in decisions and not note:continue
            db.execute('''INSERT INTO application_exception_approvals(job_id,exception_type,decision,reason,decided_at,decided_by,last_request_id)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(job_id,exception_type) DO UPDATE SET decision=excluded.decision,reason=excluded.reason,
                decided_at=excluded.decided_at,decided_by=excluded.decided_by,last_request_id=excluded.last_request_id''',
                (job_id,key,target,note or None,stamp if target!='pending' else None,who,request_id))
            changed+=1
        result={'changed':changed,'duplicate':False}
        db.execute('INSERT INTO application_exception_requests VALUES(?,?,?,?,?)',(request_id,job_id,payload,json.dumps(result),stamp))
    return result


def set_exception_approval(job_id,exception_type,decision,reason=None,*,confirm_rejections=False):
    """Compatibility API: same canonical decision table and audit transaction."""
    if exception_type not in VALID_TYPES or decision not in VALID_DECISIONS:raise ValueError('Invalid exception decision')
    migrate()
    with sqlite3.connect(DATABASE_PATH) as db:
        existing=records(db,job_id);model=review_model(load_job(db,job_id),existing)
    notes={key:existing.get(key,{}).get('reason') or '' for key in VALID_TYPES}
    if reason is not None:notes[exception_type]=reason
    save_review(job_id,'single',notes,model['version'],uuid.uuid4().hex,confirm_rejections,_single=(exception_type,decision),changed_by='Local API / OS account '+getpass.getuser()+' (caller identity not authenticated)')
    return decision
