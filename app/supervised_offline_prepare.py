"""Explicit, guarded, offline-only preparation entry point.

This gate does not authorize employer submission. Real application data is
only inserted after the browser has been isolated from network access.
"""
from sqlalchemy import text,inspect
from app.database import engine
from app.application_readiness import assess_job
from app.application_pipeline_preflight import contact_answer_health
from app import application_automation as automation
from app.application_duplicates import normalize_url

CONFIRMED=('Current saved answer','Confirmed in profile')

def submission_audit_blockers(db,job_id):
    """Cross-check independent append-only submission and pilot audit tables.

    A prior authorized/uncertain pilot is not proof of completion, but must
    be reconciled before starting any new application preparation.
    """
    existing={name for name in inspect(db).get_table_names()}
    job=db.execute(text('SELECT url FROM jobs WHERE id=:id'),{'id':job_id}).mappings().first()
    if not job:raise ValueError('Job not found')
    posting=normalize_url(job['url'] or '')
    issues=[]
    if 'manual_application_events' in existing:
        match=db.execute(text("""SELECT 1 FROM manual_application_events
             WHERE event_type='MANUALLY_CONFIRMED_SUBMITTED'
             AND (job_id=:id OR posting_key=:posting) LIMIT 1"""),
             {'id':job_id,'posting':'url:'+posting}).scalar()
        if match:issues.append('Manually confirmed employer submission already recorded')
    if {'pilot_packages','pilot_events'}<=existing:
        match=db.execute(text("""SELECT 1 FROM pilot_events e
             JOIN pilot_packages p ON p.id=e.package_id
             WHERE (p.job_id=:id OR p.posting_key=:posting)
               AND e.state IN ('AUTHORIZED','SUBMITTING','SUBMITTED_VERIFIED','UNKNOWN_OUTCOME') LIMIT 1"""),
             {'id':job_id,'posting':posting}).scalar()
        if match:issues.append('Prior controlled-pilot authorization or submission requires reconciliation')
    return issues

def blockers(job_id,target=engine,contact_statuses=None):
    with target.connect() as db:
        found=db.execute(text('SELECT id FROM jobs WHERE id=:id'),{'id':job_id}).scalar()
        if not found:raise ValueError('Job not found')
        assessment=assess_job(db,job_id)
        issues=submission_audit_blockers(db,job_id)
        if assessment['duplicate_warnings'].get('submitted_records'):
            issues.append('A matching application is already marked submitted')
        if not assessment['duplicate_warnings'].get('external_history_checked'):
            issues.append('Confirm prior applications outside Genesis')
        if assessment['duplicate_warnings'].get('ambiguous_requisitions'):
            issues.append('Resolve similar or duplicate posting records')
        if inspect(db).has_table('browser_applications'):
            row=db.execute(text('SELECT state FROM browser_applications WHERE job_id=:id'),{'id':job_id}).mappings().first()
            if row and row['state'] in ('Application Started','Submitted','Submission Uncertain','Submission Uncertain — not confirmed','externally_submitted'):
                issues.append('Existing preparation or submission is active, uncertain or completed')
        try:
            automation.job_ready(db,job_id)
            automation.selected_resume(db,job_id)
        except ValueError:
            issues.append('Job eligibility, compatibility or tailored resume requires review')
    states={r['key']:r['status'] for r in (contact_statuses if contact_statuses is not None else contact_answer_health())}
    for key in ('email','phone','linkedin'):
        if states.get(key) not in CONFIRMED:
            issues.append('Reconfirm '+key+' for local preparation')
    return issues

def begin(job_id,confirmed=False):
    if not confirmed:raise ValueError('Explicit offline preparation approval is required')
    issues=blockers(job_id)
    if issues:raise ValueError('Preparation blocked: '+'; '.join(issues))
    # Revalidate the currently selected job and resume inside existing
    # queue/worker logic. No employer submission endpoint is called.
    application_id=automation.create(job_id)
    automation.launch(application_id,confirmed=True)
    return application_id
