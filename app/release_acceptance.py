"""Read-only operational acceptance report for Genesis AI Job Agent.

Never sends candidate data, writes approval, changes policy, or attempts
employer submissions. Use --smoke to run isolated localhost submission tests.
"""
import argparse,json,subprocess,sys
from datetime import datetime,timezone
from pathlib import Path
from sqlalchemy import text,inspect
from app.database import engine
from app.verified_auto_apply_policy import snapshot as policy_snapshot
from app.application_pipeline_preflight import contact_answer_health
from app.application_eligibility import load_rules
from app.controlled_submission import LIVE_RELEASE_AUTHORIZATION
from app.makemymove_watch import snapshot as relocation_snapshot
from app import application_autonomy

ROOT=Path(__file__).resolve().parents[1]
SMOKE_MODULES=(
    'tests.test_react_local_executor',
    'tests.test_react_mock_audited',
    'tests.test_js_fixture_pilot',
    'tests.test_js_pilot_audited',
    'tests.test_live_release_route',
    'tests.test_native_live_preflight',
    'tests.test_verified_auto_apply',
    'tests.test_verified_auto_apply_policy',
    'tests.test_greenhouse_js_submission',
    'tests.test_greenhouse_offline_control_structure',
    'tests.test_greenhouse_react_preparation',
    'tests.test_application_attention_next_steps',
    'tests.test_question_editor_workflow',
    'tests.test_question_queue_draft_status',
    'tests.test_home_question_status',
    'tests.test_resume_source_identity',
    'tests.test_report_recipient_config',
    'tests.test_pilot_triage',
    'tests.test_pilot_candidate_inventory',
    'tests.test_match_failure_triage',
    'tests.test_pilot_lead_review',
    'tests.test_pilot_evidence_brief',
    'tests.test_disney_resume_draft',
    'tests.test_disney_final_preflight',
    'tests.test_disney_requirement_matrix',
    'tests.test_new_board_candidate_review',
    'tests.test_verified_board_resume_review',
    'tests.test_readonly_required_field_summary',
)
def report(target=engine,policy=None,contacts=None,rules=None,settings=None):
    policy=policy if policy is not None else policy_snapshot()
    rules=rules if rules is not None else load_rules()
    contacts=contacts if contacts is not None else contact_answer_health()
    settings=settings if settings is not None else application_autonomy.settings()
    with target.connect() as db:
        tables=set(inspect(db).get_table_names())
        def count(query,table):
            return int(db.execute(text(query)).scalar() or 0) if table in tables else 0
        jobs=count('SELECT COUNT(*) FROM jobs WHERE dismissed_at IS NULL','jobs')
        attempts=count('SELECT COUNT(*) FROM pilot_events WHERE state=\'AUTHORIZED\'','pilot_events')
        verified=count('SELECT COUNT(*) FROM pilot_events WHERE state=\'SUBMITTED_VERIFIED\'','pilot_events')
        uncertain=count('SELECT COUNT(*) FROM pilot_events WHERE state=\'UNKNOWN_OUTCOME\'','pilot_events')
        reviews=count('SELECT COUNT(*) FROM auto_apply_match_reviews WHERE decision=\'approved\'','auto_apply_match_reviews')
        status={}
        for job_id,row in ((r['id'],r) for r in db.execute(text('SELECT id,status,match_score FROM jobs WHERE id IN (71,330,339)')).mappings()):status[str(job_id)]={'status':row['status'],'preliminary_score':row['match_score']}
    missing=[x['key'] for x in contacts if x['status'] not in ('Confirmed in profile','Current saved answer')]
    thresholds=(rules.get('minimum_match_score',0)>=75 and
                rules.get('minimum_annual_salary',0)>=65000 and
                1<=rules.get('maximum_daily_applications',0)<=10 and
                rules.get('unknown_salary_requires_approval',False))
    blockers=[]
    if missing:blockers.append('Reconfirm application contact details: '+', '.join(missing))
    if not policy['enabled']:blockers.append('Standing authorization is disabled (expected in test mode)')
    if not reviews:blockers.append('No individually attested job reviews recorded; conservative delegated screening may still consider strong preliminary matches')
    from app.auto_apply_capability_report import latest as latest_capability
    compatibility=latest_capability()
    blockers.append('Greenhouse JavaScript executor is guarded but not production-proven with employer receipts')
    if compatibility and compatibility.get('form_supported_count',0)==0:
        blockers.append('Current high-scoring Greenhouse postings: none cleared read-only live form compatibility')
    if not thresholds:blockers.append('Saved eligibility limits require review')
    report={
        'generated_at':datetime.now(timezone.utc).isoformat(),
        'release_channel':'safe_testing_candidate',
        'project_root':str(ROOT),
        'operational_components':['scheduled job discovery','local AI preliminary scoring',
            'source-grounded resume preparation','dashboard and SQLite','relocation crossreference',
            'native-form controlled pilot','localhost Greenhouse React submission fixture',
            'attended visible Greenhouse browser prefill with candidate final-submit'],
        'native_live_submission_status':'implemented_with_per_posting_approval_not_production_proven',
        'greenhouse_js_real_submission_status':'IMPLEMENTED_GUARDED_NOT_PRODUCTION_PROVEN',
        'automatic_submission_policy_enabled':bool(policy['enabled']),
        'global_live_release_locked':LIVE_RELEASE_AUTHORIZATION is None,
        'salary_floor':rules.get('minimum_annual_salary'),
        'minimum_match':rules.get('minimum_match_score'),
        'daily_attempt_cap':rules.get('maximum_daily_applications'),
        'unknown_salary_requires_approval':rules.get('unknown_salary_requires_approval'),
        'eligibility_baseline_valid':bool(thresholds),
        'preparation_enabled':bool(settings.get('preparation_enabled',False)),
        'contact_confirmations':contacts,
        'missing_contact_confirmation_fields':missing,
        'active_saved_jobs':jobs,
        'source_bound_approval_event_count':reviews,
        'controlled_pilot_authorized_events':attempts,
        'controlled_pilot_verified_events':verified,
        'controlled_pilot_uncertain_events':uncertain,
        'selected_jobs':status,
        'relocation_programs':relocation_snapshot()['number_of_programs'],
        'application_submission_test_mode':'localhost_synthetic_and_live_read_only_probe',
        'real_employer_submissions_executed_by_release_check':0,
        'current_live_form_compatibility':compatibility,
        'release_blockers':blockers,
        'safe_for_mock_testing':bool(thresholds),
        'ready_for_unattended_greenhouse_auto_apply':False}
    return report

def smoke():
    command=[sys.executable,'-m','unittest',*SMOKE_MODULES,'-q']
    completed=subprocess.run(command,cwd=ROOT,env=None,capture_output=True,text=True,timeout=90)
    return {'exit_code':completed.returncode,'passed':completed.returncode==0,
            'summary':next((line.strip() for line in reversed(completed.stderr.splitlines())
                    if line.startswith('Ran ')),'No test count returned'),
            'failure_excerpt':completed.stderr[-1800:] if completed.returncode else ''}

def main():
    parser=argparse.ArgumentParser(description='Genesis read-only release and fixture acceptance check')
    parser.add_argument('--smoke',action='store_true',help='Run synthetic localhost submission regression tests')
    parser.add_argument('--json',action='store_true',help='Print only machine-readable JSON')
    args=parser.parse_args()
    result=report()
    if args.smoke:result['synthetic_smoke_suite']=smoke()
    print(json.dumps(result,indent=2,ensure_ascii=False))
    if args.smoke and not result['synthetic_smoke_suite']['passed']:
        raise SystemExit(1)
    if not result['safe_for_mock_testing']:raise SystemExit(2)

if __name__=='__main__':main()
