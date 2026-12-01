"""Conservative unattended auto-apply runner with delegated standing consent.

Disabled unless the separately saved automatic_submission_enabled rule is true.
A narrowly preflighted Greenhouse JS path is available, but never CAPTCHA.
Never treats a preliminary match as independently verified, and never attempts
unsupported JS forms, missing contact confirmations,
unknown salary without explicit exception approval, or unresolved duplicates.
No retries after an authorized attempt or ambiguous employer response.
"""
from datetime import datetime
from zoneinfo import ZoneInfo
from sqlalchemy import text
from app.database import engine
from app.application_eligibility import load_rules,inspect_eligible_jobs
from app.application_pipeline_preflight import contact_answer_health
from app.application_browser.engine import safe_url
from app.native_live_preflight import verify as native_verify
from app.application_browser.greenhouse_js_preflight import verify as js_verify
from app.supervised_offline_prepare import blockers as supervised_blockers
from app import controlled_submission as pilot
from app.workload_lock import exclusive_lock

def compatible_transport(package):
    """Fresh anonymous proof; returns native or audited JS mode.

    Failed or challenge-gated JavaScript forms never reach a live attempt.
    """
    try:
        native_verify(package['url'])
        return 'native'
    except ValueError as native_error:
        if package.get('platform')!='Greenhouse':raise
        result=js_verify(package['url'])
        if not result.get('supported'):
            raise ValueError('JavaScript application is not safe for unattended submission: '+str(result.get('reason'))) from native_error
        return 'greenhouse_js_live'

EASTERN=ZoneInfo('America/New_York')
MAX_HARD_CAP=10

def attempted_today(db,day=None):
    """Count authorization events, including failed/unknown, once per package."""
    target=day or datetime.now(EASTERN).date()
    records=db.execute(text("SELECT package_id,occurred_at FROM pilot_events WHERE state='AUTHORIZED'"))
    seen=set()
    for package_id,stamp in records:
        try:
            moment=datetime.fromisoformat(stamp)
            if moment.tzinfo and moment.astimezone(EASTERN).date()==target:
                seen.add(package_id)
        except (TypeError,ValueError):continue
    return len(seen)

def ready_contact():
    return all(row['status'] in ('Current saved answer','Confirmed in profile')
               for row in contact_answer_health())

def candidates():
    # Central eligibility accepts either an exact human job-source review or
    # delegated preliminary screening under standing user consent. Neither
    # path can bypass salary, duplicate, location or employer form protections.
    return [r for r in inspect_eligible_jobs() if r['outcome']=='auto_apply']

def run(*,dry_run=False):
    rules=load_rules()
    if not rules.get('automatic_submission_enabled',False):
        return {'status':'disabled','eligible':0,'attempted':0,'verified':0,'uncertain':0}
    if not ready_contact():
        return {'status':'contact_confirmation_required','eligible':0,'attempted':0,'verified':0,'uncertain':0}
    budget=min(MAX_HARD_CAP,max(0,int(rules.get('maximum_daily_applications',0))))
    if budget<=0:return {'status':'invalid_daily_budget','eligible':0,'attempted':0,'verified':0,'uncertain':0}
    with exclusive_lock('verified_auto_apply.lock') as acquired:
        if not acquired:return {'status':'already_running','eligible':0,'attempted':0,'verified':0,'uncertain':0}
        eligible=candidates()
        results={'status':'dry_run' if dry_run else 'completed','eligible':len(eligible),
                 'attempted':0,'verified':0,'uncertain':0,'blocked':0}
        for candidate in eligible:
            with engine.connect() as db:
                if attempted_today(db)>=budget:break
            job_id=candidate['job_id']
            try:
                # Reevaluate the approval and verification state for each job
                # rather than trusting a snapshot from the start of the run.
                if job_id not in {r['job_id'] for r in candidates()}:
                    results['blocked']+=1;continue
                if supervised_blockers(job_id):
                    results['blocked']+=1;continue
                with engine.connect() as db:
                    package=pilot.package(db,job_id)
                if package['blockers'] or not pilot.documents_intact(package):
                    results['blocked']+=1;continue
                safe_url(package['url'])
                if package['platform'] not in ('Lever','Greenhouse'):
                    results['blocked']+=1;continue
                # Fresh anonymous GET checks native and then strict Greenhouse
                # React capability. Never submit CAPTCHA/manual declarations.
                transport=compatible_transport(package)
                if dry_run:continue
                current_rules=load_rules()
                if not current_rules.get('automatic_submission_enabled',False):
                    results['status']='paused';break
                current_cap=min(budget,MAX_HARD_CAP,max(0,int(current_rules.get('maximum_daily_applications',0))))
                with engine.connect() as db:
                    if attempted_today(db)>=current_cap:
                        results['status']='daily_limit_reached';break
                # User approval, verified match, and contact confirmations
                # may change while the read-only employer preflight runs.
                # Recheck all three before writing an application package.
                if not ready_contact() or job_id not in {r['job_id'] for r in candidates()}:
                    results['blocked']+=1;continue
                with engine.connect() as db:
                    if attempted_today(db)>=current_cap:
                        results['status']='daily_limit_reached';break
                package_id=pilot.prepare(job_id)
                record=next(x for x in pilot.rows() if x['id']==package_id)
                if record['state']!='READY_FOR_REVIEW':
                    results['blocked']+=1;continue
                if (not ready_contact() or
                    job_id not in {r['job_id'] for r in candidates()} or
                    not load_rules().get('automatic_submission_enabled',False)):
                    results['status']='paused';break
                # Refresh the cap immediately before dispatch. The standing
                # policy may have been tightened during package preparation.
                latest_rules=load_rules()
                if not latest_rules.get('automatic_submission_enabled',False):
                    results['status']='paused';break
                latest_cap=min(current_cap,MAX_HARD_CAP,max(0,int(latest_rules.get('maximum_daily_applications',0))))
                with engine.connect() as db:
                    if attempted_today(db)>=latest_cap:
                        results['status']='daily_limit_reached';break
                release={'posting_key':record['posting_key'],'version':record['version']}
                kwargs={'live_authorization':release,'standing_auto_apply':True}
                if transport=='greenhouse_js_live':kwargs['fixture_mode']='greenhouse_js_live'
                outcome=pilot.execute(record['id'],record['version'],record['review_token'],**kwargs)
                results['attempted']+=1
                if outcome.get('state')=='SUBMITTED_VERIFIED':results['verified']+=1
                if outcome.get('state')=='UNKNOWN_OUTCOME':
                    results['uncertain']+=1
                    results['status']='needs_reconciliation'
                    break
            except (ValueError,LookupError,StopIteration):
                # No retries of an interrupted or unknown outcome.
                results['blocked']+=1
            except Exception:
                # Unexpected errors stop the run. An audit that reached
                # AUTHORIZED/SUBMITTING must be reconciled before another
                # attempt; never restart a possibly submitted application.
                results['status']='interrupted';results['blocked']+=1;break
        return results

if __name__=='__main__':
    result=run()
    print('Verified auto-apply:',result['status'],'eligible:',result['eligible'],
          'attempted:',result['attempted'],'verified:',result['verified'],
          'uncertain:',result['uncertain'],'no automatic retries')
    if result['status'] in ('interrupted','needs_reconciliation'):
        raise SystemExit(1)
