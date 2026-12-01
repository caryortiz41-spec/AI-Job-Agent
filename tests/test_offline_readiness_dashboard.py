import unittest
from fastapi.testclient import TestClient
from app.main import app
from unittest.mock import patch,MagicMock
from urllib.parse import parse_qs,urlsplit

class OfflineReadinessDashboardTests(unittest.TestCase):
    def test_page_is_read_only_and_labels_synthetic_assumptions(self):
        with TestClient(app) as client:
            response=client.get('/automatic-applications/questions/offline-readiness')
        self.assertEqual(response.status_code,200)
        self.assertIn('Offline Application Readiness',response.text)
        self.assertIn('synthetic text-area assumptions',response.text)
        self.assertIn('No employer requests',response.text)
        self.assertIn('all listed control types remain unverified',response.text)
        self.assertNotIn('type="submit"',response.text)
    def test_questions_inbox_links_to_report(self):
        with TestClient(app) as client:
            response=client.get('/automatic-applications/questions')
        self.assertEqual(response.status_code,200)
        self.assertIn('/automatic-applications/questions/offline-readiness',response.text)

    def test_exact_question_links_are_encoded_and_scoped(self):
        issue={'application_id':123,'company':'Example','title':'Engineer',
               'review_prompt':'Describe your experience with C++ & Linux?',
               'state':'Awaiting User Information'}
        with patch('app.application_questions.inbox',return_value=[issue]), patch(
                'app.application_browser.offline_readiness_report.report',return_value={
                    'ready':0,'manual_review':1,'total':1,'missing_approval':1,
                    'unsupported_control':0,'manual_attention':0,
                    'fields':[{'field_number':1,'status':'manual_review','reason':'No approved answer'}]}):
            with TestClient(app) as client:
                response=client.get('/automatic-applications/questions/offline-readiness')
        self.assertEqual(response.status_code,200)
        import re,html
        links=re.findall(r'href="([^"]+)"',response.text)
        link=next(html.unescape(x) for x in links if '/questions/drafts?' in x)
        parsed=urlsplit(link)
        self.assertEqual(parsed.path,'/automatic-applications/questions/drafts')
        self.assertEqual(parse_qs(parsed.query),{'application_id':['123'],
            'prompt':['Describe your experience with C++ & Linux?']})
        self.assertNotIn('type="submit"',response.text)

    def test_checklist_never_marks_employer_validation_complete(self):
        issue={'application_id':123,'company':'Example','title':'Engineer',
               'review_prompt':'Describe your approach to infrastructure migrations',
               'state':'Awaiting User Information'}
        with patch('app.application_questions.inbox',return_value=[issue]), patch(
                'app.application_browser.offline_readiness_report.report',return_value={
                    'ready':1,'manual_review':0,'total':1,'missing_approval':0,
                    'unsupported_control':0,'manual_attention':0,
                    'fields':[{'field_number':1,'status':'ready','reason':'Exact local approval'}]}):
            with TestClient(app) as client:
                response=client.get('/automatic-applications/questions/offline-readiness')
        self.assertEqual(response.status_code,200)
        self.assertIn('Application review checklist',response.text)
        self.assertIn('Locally checked',response.text)
        self.assertIn('Needs review — Validate actual employer form',response.text)

    def test_ready_status_requires_all_local_checks_and_no_other_issues(self):
        prompt='Describe your approach to infrastructure migrations'
        issue={'application_id':123,'company':'Example','title':'Engineer',
               'review_prompt':prompt,'state':'Awaiting User Information'}
        approved={'ready':1,'manual_review':0,'total':1,'missing_approval':0,
                  'unsupported_control':0,'manual_attention':0,
                  'fields':[{'field_number':1,'status':'ready','reason':'Exact local approval'}]}
        with patch('app.application_questions.inbox',return_value=[issue]),patch(
                'app.application_browser.offline_readiness_report.report',return_value=approved):
            with TestClient(app) as client:
                response=client.get('/automatic-applications/questions/offline-readiness')
        self.assertIn('Ready for Re-Preparation (local checks only)',response.text)
        self.assertIn('No — offline assumptions only',response.text)
        blocked=dict(issue,review_prompt=None)
        with patch('app.application_questions.inbox',return_value=[issue,blocked]),patch(
                'app.application_browser.offline_readiness_report.report',return_value=approved):
            with TestClient(app) as client:
                response=client.get('/automatic-applications/questions/offline-readiness')
        self.assertNotIn('Ready for Re-Preparation (local checks only)',response.text)
        self.assertIn('Review required before re-preparation',response.text)

    def test_manual_only_issue_links_to_question_inbox(self):
        issue={'application_id':123,'company':'Example','title':'Engineer',
               'review_prompt':None,'state':'Awaiting Authentication'}
        with patch('app.application_questions.inbox',return_value=[issue]):
            with TestClient(app) as client:
                response=client.get('/automatic-applications/questions/offline-readiness')
        self.assertEqual(response.status_code,200)
        self.assertIn('Review other unresolved questions',response.text)
        self.assertNotIn('/questions/drafts?',response.text)

    def test_retry_requires_confirmation_and_rechecks_local_readiness(self):
        with TestClient(app) as client:
            response=client.post('/automatic-applications/questions/reprepare',
                                 data={'application_id':'123'})
        self.assertEqual(response.status_code,400)
        with patch('app.application_automation_routes._repreparation_allowed',
                   side_effect=ValueError('Local answer approvals are incomplete')):
            with TestClient(app) as client:
                response=client.post('/automatic-applications/questions/reprepare',
                    data={'application_id':'123','confirmed':'true'})
        self.assertEqual(response.status_code,400)
        self.assertIn('incomplete',response.text)

    def test_retry_rechecks_job_and_resume_before_launch(self):
        from app import application_automation as automation
        mockdb=MagicMock()
        mockdb.execute.return_value.mappings.return_value.first.return_value={
            'job_id':91,'state':'Awaiting User Information'}
        with patch('app.application_automation_routes._repreparation_allowed',return_value=True),patch.object(
                automation.engine,'connect') as connection,patch.object(
                automation,'job_ready') as job_ready,patch.object(
                automation,'selected_resume') as resume,patch.object(
                automation,'launch') as launch:
            connection.return_value.__enter__.return_value=mockdb
            with TestClient(app) as client:
                response=client.post('/automatic-applications/questions/reprepare',
                    data={'application_id':'123','confirmed':'true'},follow_redirects=False)
        self.assertEqual(response.status_code,303)
        self.assertEqual(response.headers['location'],'/automatic-applications/123')
        job_ready.assert_called_once()
        resume.assert_called_once()
        launch.assert_called_once_with(123,confirmed=True)

    def test_retry_history_is_read_only_and_scoped(self):
        from app.application_retry_history import history
        from sqlalchemy import create_engine,text
        from sqlalchemy.pool import StaticPool
        engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        with engine.begin() as db:
            db.execute(text('CREATE TABLE browser_application_events(id INTEGER PRIMARY KEY,application_id INTEGER,occurred_at TEXT,state TEXT,code TEXT,attempt_id TEXT)'))
            db.execute(text("INSERT INTO browser_application_events VALUES(1,7,'2026-11-15T01:00','Application Started','MANUAL_PREPARATION_STARTED','token1')"))
            db.execute(text("INSERT INTO browser_application_events VALUES(2,7,'2026-11-15T01:02','Awaiting User Information','PREPARATION_FINISHED_NOT_SUBMITTED','token1')"))
            db.execute(text("INSERT INTO browser_application_events VALUES(3,8,'2026-11-15T01:03','Failed','BROWSER_WORKER_FAILED','token2')"))
        rows=history(engine,[7])
        self.assertEqual(len(rows[7]),1)
        self.assertEqual(rows[7][0]['outcome'],'Completed locally; not submitted')
        self.assertEqual(rows[7][0]['started_at'],'2026-11-15T01:00')
        self.assertEqual(rows[7][0]['category'],'Local preparation finished')
        self.assertEqual(rows[7][0]['review_label'],'Review current questions')
        self.assertNotIn(8,rows)

    def test_history_failure_categories_are_fixed_and_do_not_expose_errors(self):
        from app.application_retry_history import classify
        self.assertEqual(classify('BROWSER_WORKER_FAILED')[0],'Browser worker unavailable')
        self.assertEqual(classify('PREPARATION_REVIEW_REQUIRED')[1],'Review outstanding questions')
        self.assertEqual(classify('untrusted: candidate answer=secret'),
                         ('Preparation not finished','Review application details'))
