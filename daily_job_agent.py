import argparse
import subprocess
import sys
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
PYTHON = sys.executable

TASKS = [
    ("Remotive job search", "app.job_search", []),
    ("Greenhouse job search", "app.greenhouse_search", []),
    ("Lever and Ashby job search", "app.employer_board_search", []),
    ("Priority employer watch (supplemental, nationwide)", "app.employer_target_watch", []),
    ("Lifepoint Nashville verified IT postings", "app.lifepoint_direct_search", []),
    ("Riot Games verified US IT postings", "app.riot_direct_search", []),
    ("Disney verified US technology postings", "app.disney_direct_search", []),
    ("MANDEX verified US IT and network postings", "app.mandex_direct_search", []),
    ("PlayStation verified US IT postings", "app.playstation_direct_search", []),
    ("Nintendo verified US technical postings", "app.nintendo_direct_search", []),
    ("Valve Steam evergreen recruiting watch", "app.valve_evergreen_watch", []),
    ("Goodwin Recruiting verified first-page IT postings", "app.goodwin_direct_search", []),
    ("NexTech Solutions verified IT postings", "app.nextech_direct_search", []),
    ("Roper St. Francis verified Digital and IT postings", "app.rsfh_direct_search", []),
    ("Sysco verified technology postings", "app.sysco_direct_search", []),
    ("Career classification", "app.job_classifier", []),
    ("AI job matching", "app.ai_matcher", ["--limit", "10", "--run"]),
    ("Nationwide read-only qualification review", "app.nationwide_qualification_review", []),
]


def run_task(name, module, arguments):
    from app.automation_reliability import process
    log_path = BASE_DIR / 'logs/daily' / (datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '_' + module + '.log')
    code = process([PYTHON, '-B', '-u', '-m', module, *arguments], cwd=BASE_DIR,
                   log_path=log_path, timeout=2500 if module == 'app.ai_matcher' else 900)
    print(f"{name}: {'completed' if code == 0 else 'deferred' if code == 75 else 'needs review'}; log: {log_path}", flush=True)
    return code


def main():
    parser = argparse.ArgumentParser(description="Search, classify, score and run guarded auto-applications only with standing authorization and all verified checks")
    parser.add_argument("--only", choices=[module.rsplit(".",1)[1] for _,module,_ in TASKS],
                        help="Run one workflow stage for diagnostics")
    parser.add_argument("--score-limit", type=int, default=10)
    args = parser.parse_args()
    if not 1 <= args.score_limit <= 10:
        parser.error("--score-limit must be between 1 and 10")
    from app.automation_reliability import scheduled_lock, Workflow, TEMPORARY
    with scheduled_lock() as free:
        if not free:
            print('Another scheduled search or resume run is active; retry deferred.', flush=True)
            raise SystemExit(TEMPORARY)
        if args.only:
            task = next(t for t in TASKS if t[1].rsplit('.', 1)[1] == args.only)
            arguments = ['--limit', str(args.score_limit), '--run'] if task[1] == 'app.ai_matcher' else task[2]
            raise SystemExit(run_task(task[0], task[1], arguments))
        workflow = Workflow('search')
        if workflow.completed:
            print("Today's scheduled search is already complete; no repeated processing.")
            return
        if not workflow.start():
            print('Search recovery limit reached; check local logs.')
            raise SystemExit(1)
        from app.backups import backup_database
        if workflow.stage('backup', lambda: (backup_database() and 0)):
            raise SystemExit(workflow.finish())
        for name, module, arguments in TASKS:
            if module == 'app.ai_matcher':
                arguments = ['--limit', str(args.score_limit), '--run', '--scheduled']
            workflow.stage(module, lambda n=name, m=module, a=arguments: run_task(n, m, a))
        # Successful stages are never replayed during the bounded recovery attempts.
        def launch_local():
            from app.application_autonomy import launch
            try:
                return 0 if launch() else TEMPORARY
            except (OSError, subprocess.SubprocessError):
                return TEMPORARY
        workflow.stage('local-worker', launch_local)
        # Recompute geographic MakeMyMove leads AFTER search and scoring.
        # This is a read-only saved-jobs report, not an incentive application.
        workflow.stage('relocation-matches', lambda: run_task(
            'MakeMyMove relocation geographic lead crossreference',
            'app.daily_relocation_matches', []))
        # Archive only active Greenhouse jobs confirmed absent from the
        # official board AND redirected from their exact live posting.
        # Local history, scores and documents remain untouched.
        workflow.stage('greenhouse-stale-reconciliation', lambda: run_task(
            'Official Greenhouse stale requisition cleanup (two-source proof)',
            'app.greenhouse_stale_reconcile', ['--archive-confirmed']))
        workflow.stage('qualification-evidence-digest', lambda: run_task(
            'Source-grounded qualification evidence dossiers (read only)',
            'app.qualification_evidence_digest', []))
        workflow.stage('application-readiness-report', lambda: run_task(
            'Daily application readiness triage', 'app.daily_application_readiness', []))
        # Fresh, anonymous GET-only compatibility report. This prevents
        # misleading readiness claims for modern Greenhouse React forms.
        # No candidate data is entered and no application is submitted.
        workflow.stage('auto-apply-capability', lambda: run_task(
            'Live job application form compatibility (read only)',
            'app.auto_apply_capability_report', []))
        # Unattended employer submission is a separately opted-in, fail-closed
        # stage. By default it checks the disabled policy and exits without
        # contacting employers or changing application history.
        workflow.stage('verified-auto-apply', lambda: run_task(
            'Verified guarded native or JS-form auto-apply', 'app.verified_auto_apply', []))
        # Inspect append-only attempt history even when auto-apply was disabled
        # or a previous submission process crashed. Never retry the employer.
        workflow.stage('application-recovery-check', lambda: run_task(
            'Uncertain or interrupted applications requiring human reconciliation',
            'app.application_recovery_check', []))
        code = workflow.finish()
        if code:
            print('Search needs review; completed results are preserved.' if code == 1 else
                  'Temporary search interruption; bounded recovery will retry unfinished work.')
            raise SystemExit(code)
        from app.controlled_submission import LIVE_RELEASE_AUTHORIZATION
        from app.verified_auto_apply_policy import snapshot as auto_policy
        from sqlalchemy import text
        from app.database import engine
        with engine.connect() as db:
            verified=db.execute(text("SELECT COUNT(*) FROM pilot_events WHERE state='SUBMITTED_VERIFIED'")).scalar() or 0
            uncertain=db.execute(text("SELECT COUNT(*) FROM pilot_events WHERE state='UNKNOWN_OUTCOME'")).scalar() or 0
        print(f'Scheduled workflow completed; controlled-pilot verified submissions recorded: {verified}; '
              f'uncertain outcomes: {uncertain}; standing auto-apply enabled: {auto_policy()["enabled"]}; '
              f'global live release locked: {LIVE_RELEASE_AUTHORIZATION is None}. '
              'These are cumulative pilot audit counts, not applications sent by this run.')


if __name__ == "__main__":
    main()
