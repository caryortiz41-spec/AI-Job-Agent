import unittest
from unittest.mock import Mock, patch
from tempfile import TemporaryDirectory
from pathlib import Path
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from app.models import Base, Job
from app.job_search import import_jobs
from daily_job_agent import TASKS


class SearchWorkflowTests(unittest.TestCase):
    def test_remotive_keeps_description_and_deduplicates_unknown_salary(self):
        engine = create_engine('sqlite://')
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)
        response = Mock()
        response.json.return_value = {'jobs':[{
            'title':'IT Manager', 'company_name':'Example',
            'url':'https://example.com/manager', 'candidate_required_location':'USA',
            'description':'<p>Manage infrastructure and Microsoft 365.</p>',
            'salary':''}]}
        with patch('app.job_search.SessionLocal',sessions), patch('app.job_search.requests.get',return_value=response), patch('app.job_search.load_rules',return_value={'minimum_annual_salary':65000}):
            self.assertEqual(import_jobs(),(1,1))
            self.assertEqual(import_jobs(),(1,0))
        with sessions() as db:
            job=db.scalar(select(Job))
            self.assertEqual(job.description,'Manage infrastructure and Microsoft 365.')
            self.assertEqual(job.source,'Remotive')
            self.assertIsNone(job.salary_max)
        engine.dispose()

    def test_daily_searches_and_bounded_scoring_have_no_submission_task(self):
        modules = [module for _,module,_ in TASKS]
        self.assertEqual(modules,['app.job_search','app.greenhouse_search','app.employer_board_search','app.employer_target_watch','app.lifepoint_direct_search','app.riot_direct_search','app.disney_direct_search','app.mandex_direct_search','app.playstation_direct_search','app.nintendo_direct_search','app.valve_evergreen_watch','app.goodwin_direct_search','app.nextech_direct_search','app.rsfh_direct_search','app.sysco_direct_search','app.job_classifier','app.ai_matcher','app.nationwide_qualification_review'])
        self.assertEqual(next(args for _,module,args in TASKS if module=='app.ai_matcher'),['--limit','10','--run'])
        self.assertFalse(any('submission' in module or 'apply' in module for _,module,_ in TASKS))
        self.assertEqual(TASKS[-1][1],'app.nationwide_qualification_review')


class DailyFailureTests(unittest.TestCase):
    def test_all_greenhouse_requests_failed_is_failure(self):
        from app.greenhouse_search import import_greenhouse
        import requests
        with patch('app.greenhouse_search.BOARDS',{'example':'Example'}), patch('app.greenhouse_search.SessionLocal') as sessions, patch('app.greenhouse_search.record_feed'), patch('app.greenhouse_search.requests.get',side_effect=requests.ConnectionError('Unavailable')):
            with self.assertRaises(SystemExit) as exc: import_greenhouse()
            # Network outages are retryable rather than permanent failures.
            from app.automation_reliability import TEMPORARY
            self.assertEqual(exc.exception.code,TEMPORARY)

    def test_no_lever_or_ashby_boards_is_failure(self):
        from app.employer_board_search import run
        with patch('app.employer_board_search.discover',return_value=[]):
            with self.assertRaises(SystemExit) as exc:run()
            self.assertEqual(exc.exception.code,1)

    def test_daily_continues_after_failure_and_returns_nonzero(self):
        import daily_job_agent
        from app import automation_reliability as reliability
        # Isolate workflow receipts from today's actual completed production run.
        with TemporaryDirectory() as tmp:
            (Path(tmp)/'data').mkdir()
            with patch.object(reliability,'ROOT',Path(tmp)), \
                 patch('app.application_autonomy.launch',return_value=True), \
                 patch('sys.argv',['daily_job_agent.py','--score-limit','1']), \
                 patch('app.backups.backup_database',return_value='test backup'), \
                 patch('daily_job_agent.run_task',side_effect=[1]+[0]*(len(TASKS)-2)+[1,0,0,0,0,0,0]) as run:
                with self.assertRaises(SystemExit) as exc:daily_job_agent.main()
                self.assertEqual(exc.exception.code,1)
                self.assertEqual(run.call_count,len(TASKS)+7)
                self.assertEqual([call.args[1] for call in run.call_args_list[-7:]],['app.daily_relocation_matches','app.greenhouse_stale_reconcile','app.qualification_evidence_digest','app.daily_application_readiness','app.auto_apply_capability_report','app.verified_auto_apply','app.application_recovery_check'])
                self.assertEqual(run.call_args.args[2],[])
