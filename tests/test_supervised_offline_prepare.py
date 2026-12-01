"""Supervised offline-only preparation gate; no employer submission allowed."""
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app
from app import supervised_offline_prepare as prep
from sqlalchemy import create_engine,text

class OfflinePreparationGateTests(unittest.TestCase):
    def test_cross_audit_manual_and_pilot_guards(self):
        db_engine=create_engine('sqlite:///:memory:')
        with db_engine.begin() as db:
            db.exec_driver_sql('CREATE TABLE jobs(id INTEGER PRIMARY KEY,url TEXT)')
            db.exec_driver_sql("INSERT INTO jobs VALUES(71,'https://job-boards.greenhouse.io/upstack/jobs/5441153008')")
            db.exec_driver_sql('CREATE TABLE manual_application_events(id INTEGER,job_id INTEGER,posting_key TEXT,event_type TEXT)')
            db.exec_driver_sql('CREATE TABLE pilot_packages(id INTEGER PRIMARY KEY,job_id INTEGER,posting_key TEXT)')
            db.exec_driver_sql('CREATE TABLE pilot_events(id INTEGER,package_id INTEGER,state TEXT)')
            self.assertEqual(prep.submission_audit_blockers(db,71),[])
            db.exec_driver_sql("INSERT INTO manual_application_events VALUES(1,999,'url:https://job-boards.greenhouse.io/upstack/jobs/5441153008','MANUALLY_CONFIRMED_SUBMITTED')")
            self.assertIn('Manually confirmed employer submission already recorded',prep.submission_audit_blockers(db,71))
            db.exec_driver_sql("INSERT INTO pilot_packages VALUES(1,71,'https://job-boards.greenhouse.io/upstack/jobs/5441153008')")
            db.exec_driver_sql("INSERT INTO pilot_events VALUES(1,1,'UNKNOWN_OUTCOME')")
            self.assertEqual(len(prep.submission_audit_blockers(db,71)),2)
        db_engine.dispose()
    def test_attempt_not_started_does_not_block_by_itself(self):
        db_engine=create_engine('sqlite:///:memory:')
        with db_engine.begin() as db:
            db.exec_driver_sql('CREATE TABLE jobs(id INTEGER PRIMARY KEY,url TEXT)')
            db.exec_driver_sql("INSERT INTO jobs VALUES(71,'https://example.org/jobs/71')")
            db.exec_driver_sql('CREATE TABLE pilot_packages(id INTEGER PRIMARY KEY,job_id INTEGER,posting_key TEXT)')
            db.exec_driver_sql('CREATE TABLE pilot_events(id INTEGER,package_id INTEGER,state TEXT)')
            db.exec_driver_sql("INSERT INTO pilot_packages VALUES(1,71,'https://example.org/jobs/71')")
            db.exec_driver_sql("INSERT INTO pilot_events VALUES(1,1,'READY_FOR_REVIEW')")
            self.assertEqual(prep.submission_audit_blockers(db,71),[])
            db.exec_driver_sql("INSERT INTO pilot_events VALUES(2,1,'AUTHORIZED')")
            self.assertTrue(prep.submission_audit_blockers(db,71))
        db_engine.dispose()
    def test_user_must_explicitly_approve(self):
        with self.assertRaisesRegex(ValueError,'Explicit'):
            prep.begin(71,confirmed=False)
    def test_current_upstack_is_blocked_without_mutating_records(self):
        issues=prep.blockers(71)
        self.assertIn('Confirm prior applications outside Genesis',issues)
        # Contact confirmations are mutable user settings; this test checks
        # the persistent external-history blocker, not yesterday's contact state.
        self.assertTrue(all(isinstance(x,str) and x for x in issues))
        with patch.object(prep.automation,'create') as create,patch.object(prep.automation,'launch') as launch:
            with self.assertRaisesRegex(ValueError,'blocked'):
                prep.begin(71,confirmed=True)
            create.assert_not_called();launch.assert_not_called()
    def test_approved_runner_only_calls_offline_workflow(self):
        with patch.object(prep,'blockers',return_value=[]),patch.object(prep.automation,'create',return_value=29) as create,patch.object(prep.automation,'launch') as launch:
            self.assertEqual(prep.begin(71,confirmed=True),29)
            create.assert_called_once_with(71)
            launch.assert_called_once_with(29,confirmed=True)
    def test_review_route_requires_confirmation_and_same_origin(self):
        with TestClient(app) as client:
            r=client.get('/applications/supervised-review/71')
            self.assertEqual(r.status_code,200)
            self.assertIn('Review attempt #2',r.text)
            self.assertNotIn('Start supervised offline preparation</button>',r.text)
            with patch.object(prep.automation,'create') as create:
                r=client.post('/applications/supervised-review/71/prepare-offline',data={'confirmed':'true'},headers={'Origin':'http://testserver'},follow_redirects=False)
                self.assertEqual(r.status_code,400)
                create.assert_not_called()
            r=client.post('/applications/supervised-review/71/prepare-offline',data={'confirmed':'true'},headers={'Origin':'https://bad-site.example'},follow_redirects=False)
            self.assertEqual(r.status_code,403)
    def test_missing_origin_cannot_start_preparation(self):
        with patch('app.supervised_offline_prepare.begin') as begin,TestClient(app) as client:
            result=client.post('/applications/supervised-review/71/prepare-offline',data={'confirmed':'true'},follow_redirects=False)
            self.assertEqual(result.status_code,403)
            begin.assert_not_called()
    def test_explicit_approval_routes_to_local_review_when_gate_cleared(self):
        with patch('app.supervised_offline_prepare.begin',return_value=23) as begin,TestClient(app) as client:
            response=client.post('/applications/supervised-review/71/prepare-offline',data={'confirmed':'true'},headers={'Origin':'http://testserver'},follow_redirects=False)
            self.assertEqual(response.status_code,303)
            self.assertEqual(response.headers['location'],'/automatic-applications/23')
            begin.assert_called_once_with(71,True)

if __name__=='__main__':unittest.main()
