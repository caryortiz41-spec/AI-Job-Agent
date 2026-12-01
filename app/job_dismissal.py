"""Persistent reversible dismissal, independent of application status and history."""
from datetime import datetime,timezone
from urllib.parse import urlsplit
from sqlalchemy import event,inspect,select,text
from sqlalchemy.orm import Session
from app.database import engine,SessionLocal
from app.models import Job
from app.backups import backup_database
from app.application_duplicates import normalize_text,normalize_url

class JobDismissed(ValueError):
    pass


def migrate(target_engine=None):
    target=target_engine or engine
    columns={column['name'] for column in inspect(target).get_columns('jobs')}
    if {'dismissed_at','dismissal_revision'}<=columns and inspect(target).has_table('job_dismissal_migrations'):
        with target.connect() as db:
            if db.execute(text('SELECT version FROM job_dismissal_migrations WHERE version=1')).scalar()==1:return False
    backup_database()
    with target.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        if 'dismissed_at' not in columns:db.exec_driver_sql('ALTER TABLE jobs ADD COLUMN dismissed_at TEXT')
        if 'dismissal_revision' not in columns:db.exec_driver_sql('ALTER TABLE jobs ADD COLUMN dismissal_revision INTEGER NOT NULL DEFAULT 0')
        db.exec_driver_sql('CREATE TABLE IF NOT EXISTS job_dismissal_migrations(version INTEGER PRIMARY KEY,applied_at TEXT NOT NULL)')
        db.execute(text('INSERT OR IGNORE INTO job_dismissal_migrations(version,applied_at) VALUES(1,:stamp)'),{'stamp':datetime.now(timezone.utc).isoformat()})
    return True


def equivalent(first,second):
    if getattr(first,'id',None) is not None and first.id==getattr(second,'id',None):return True
    first_url=normalize_url(getattr(first,'url',None));second_url=normalize_url(getattr(second,'url',None))
    if first_url and first_url==second_url:return True
    # Different known requisition URLs on the same provider are distinct jobs.
    if first_url and second_url and urlsplit(first_url).hostname==urlsplit(second_url).hostname:return False
    a=tuple(normalize_text(getattr(first,key,None)) for key in ('company','title','location'))
    b=tuple(normalize_text(getattr(second,key,None)) for key in ('company','title','location'))
    return all(a) and a==b


def matching_dismissed(db,candidate):
    return next((job for job in db.execute(select(Job.id,Job.title,Job.company,Job.location,Job.url,Job.dismissed_at).where(Job.dismissed_at.is_not(None))).all() if equivalent(candidate,job)),None)


def matching_imported_job(db,candidate):
    """Keep tracked and dismissed aliases out of imports, including after restoration."""
    url=normalize_url(getattr(candidate,'url',None))
    if url:
        existing=next((job for job in db.scalars(select(Job)).all() if normalize_url(job.url)==url),None)
        if existing:return existing
    # Cross-provider rediscovery must not create a fresh active copy of a tracked
    # application. Same-provider distinct requisition URLs remain distinct.
    tracked=next((job for job in db.scalars(select(Job)).all()
                  if (job.status or '').strip().casefold() in ('applied','interviewing','offer','offer received','rejected') and equivalent(candidate,job)),None)
    return tracked or matching_dismissed(db,candidate)


def begin_write(db):
    """Start the SQLite writer transaction before checking dismissal/approval state."""
    connection=db.connection()
    if not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql('BEGIN IMMEDIATE')


@event.listens_for(Session,'before_flush')
def preserve_dismissal_on_insert(db,flush_context,instances):
    candidates=[item for item in db.new if isinstance(item,Job)]
    if not candidates:return
    begin_write(db)
    for candidate in candidates:
        if candidate.dismissed_at:continue
        previous=matching_dismissed(db,candidate)
        if previous:
            candidate.dismissed_at=previous.dismissed_at
            candidate.dismissal_revision=1


def change(job_id,dismiss=True):
    """Dismiss copies of an opportunity atomically; restore only the chosen listing."""
    from app import application_queue as queue
    backup_database()
    with SessionLocal() as db:
        begin_write(db)
        selected=db.get(Job,job_id)
        if selected is None:raise ValueError('Job not found')
        if not dismiss and not selected.dismissed_at:return 0
        targets=[job for job in db.scalars(select(Job)).all() if equivalent(selected,job)] if dismiss else [selected]
        count=0
        for job in targets:
            if bool(job.dismissed_at)==dismiss:continue
            job.dismissed_at=datetime.now(timezone.utc).isoformat() if dismiss else None
            job.dismissal_revision=(job.dismissal_revision or 0)+1;count+=1
            if not queue.table_exists(db,'application_queue'):continue
            entry=db.scalar(select(queue.QueueEntry).where(queue.QueueEntry.job_id==job.id))
            if not entry or entry.state=='externally_submitted':continue
            if dismiss and entry.state!='skipped':
                old=entry.state;entry.state='skipped';entry.preparation_approved_at=None;entry.approved_at=None;entry.lease_until=None
                entry.error='Job marked Not Interested; restore it before approving fresh preparation.'
                queue.event(db,entry,old,'job_dismissed')
            elif not dismiss and entry.state=='skipped':
                last=db.scalar(select(queue.QueueEvent).where(queue.QueueEvent.queue_id==entry.id).order_by(queue.QueueEvent.id.desc()))
                if last and last.action=='job_dismissed':
                    entry.state='queued';entry.preparation_approved_at=None;entry.approved_at=None;entry.lease_until=None;entry.error=None
                    queue.event(db,entry,'skipped','job_restored')
        db.commit();return count
