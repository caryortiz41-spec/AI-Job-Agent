"""Read-only verification of the first scheduled resume run after the Nov 15 repair.

Cross-check the daily workflow receipt, scheduled-worker log, and historical
completed resume files. Never alter workflow state or re-run preparation.
"""
from datetime import datetime, date, time
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import re
from sqlalchemy import text
from app.database import engine
from app.resume_success_metrics import GENESIS_TIMEZONE

ROOT=Path(__file__).resolve().parents[1]
TARGET=date(2026,11,16)
SCHEDULED_AT=time(8,30)
LOG_NAME=re.compile(r'^20261116_\d{6}_\d+\.log$')
JOB_DONE=re.compile(r'^Completed resume for job #(\d+)\s*$',re.MULTILINE)


def verify_first_postrepair_run(*, root=ROOT, connection=None, now=None):
    """Return conservative status for November 16, 2026 scheduled run.

    A current-day receipt alone proves workflow bookkeeping, not document delivery.
    File/history verification is possible only for job IDs in actual worker logs.
    """
    now=now or datetime.now(GENESIS_TIMEZONE)
    if now.tzinfo is None:
        now=now.replace(tzinfo=GENESIS_TIMEZONE)
    local=now.astimezone(GENESIS_TIMEZONE)
    expected=datetime.combine(TARGET,SCHEDULED_AT,tzinfo=GENESIS_TIMEZONE)
    info={'day':TARGET.isoformat(),'scheduled_at':expected.strftime('%Y-%m-%d %I:%M %p %Z'),
          'status':'Awaiting scheduled run','receipt_status':'No receipt for target day',
          'worker_log_count':0,'reported_job_ids':[], 'verified_job_ids':[],
          'unverified_job_ids':[],'notes':[]}
    if local < expected:
        info['notes'].append('Scheduled time has not arrived; no live run was triggered.')
        return info
    path=Path(root)/'data/automation_reliability/resumes.json'
    try:
        receipt=json.loads(path.read_text()) if path.exists() else {}
        if not isinstance(receipt,dict):raise ValueError('Malformed receipt')
    except (OSError,ValueError):
        info.update(status='Unverified',receipt_status='Unreadable receipt')
        info['notes'].append('Receipt could not be read; historical logs were not changed.')
        return info
    if receipt.get('day') != TARGET.isoformat():
        info.update(status='No recorded run')
        info['notes'].append('No target-day workflow receipt yet; this does not prove the timer failed.')
        return info
    state=receipt.get('status','Unknown')
    info['receipt_status']=state
    if state in ('running','retryable','pending'):
        info['status']='Still running or deferred'
        return info
    if state != 'completed':
        info['status']='Needs attention'
        return info
    logs=Path(root)/'logs/resumes'
    files=sorted(p for p in logs.iterdir() if p.is_file() and LOG_NAME.fullmatch(p.name)) if logs.is_dir() else []
    info['worker_log_count']=len(files)
    if not files:
        info['status']='Unverified'
        info['notes'].append('Completed receipt exists, but no target-day worker log was found.')
        return info
    ids=set()
    for file in files:
        try:
            content=file.read_text(encoding='utf-8',errors='replace')[:100000]
        except OSError:
            info['status']='Unverified'
            info['notes'].append('A target-day worker log was unreadable.')
            return info
        if 'Resume preparation finished:' not in content:
            info['status']='Unverified'
            info['notes'].append('Worker log has no final summary.')
            return info
        if re.search(r'Resume preparation finished: \d+ completed, [1-9]\d* failed\.',content):
            info['status']='Needs attention'
            info['notes'].append('Worker log reports failed preparation despite a completed receipt.')
            return info
        ids.update(int(value) for value in JOB_DONE.findall(content))
    info['reported_job_ids']=sorted(ids)
    if not ids:
        info['status']='Completed; no linked resume'
        info['notes'].append('The worker completed but reported no identifiable completed job; queued work or no-work runs cannot be independently linked to a resume here.')
        return info

    def check(db):
        for job_id in sorted(ids):
            records=db.execute(text('''SELECT id, completed_at, markdown_path, pdf_path
                FROM resume_history WHERE job_id=:job_id AND status='completed'
                ORDER BY id DESC'''),{'job_id':job_id}).mappings().all()
            valid=False
            for row in records:
                try:
                    stamp=datetime.fromisoformat(str(row['completed_at']))
                    if stamp.tzinfo is None:stamp=stamp.replace(tzinfo=GENESIS_TIMEZONE)
                    stamp=stamp.astimezone(GENESIS_TIMEZONE)
                except (TypeError,ValueError):continue
                if stamp < expected or stamp.date()!=TARGET:continue
                md=row['markdown_path'];pdf=row['pdf_path']
                if md and pdf and Path(md).is_file() and Path(pdf).is_file():
                    valid=True
                    break
            (info['verified_job_ids'] if valid else info['unverified_job_ids']).append(job_id)
    if connection is None:
        with engine.connect() as db:check(db)
    else:check(connection)
    info['status']='Verified' if not info['unverified_job_ids'] else 'Unverified'
    if info['unverified_job_ids']:
        info['notes'].append('One or more worker-reported jobs lack a matching completed resume record and both files after the scheduled start.')
    return info
