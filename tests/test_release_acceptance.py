"""Release acceptance is read-only, honest about unsupported employer flows."""
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from sqlalchemy import create_engine,text
from app.release_acceptance import report,SMOKE_MODULES
from app.main import app

class ReleaseAcceptanceTests(unittest.TestCase):
    def test_report_uses_no_employer_transport_and_never_claims_greenhouse_ready(self):
        db=create_engine('sqlite:///:memory:')
        with db.begin() as conn:
            conn.exec_driver_sql('CREATE TABLE jobs (id INTEGER PRIMARY KEY,status TEXT,match_score INTEGER,dismissed_at TEXT)')
            conn.exec_driver_sql("INSERT INTO jobs VALUES(71,'New',80,NULL)")
            conn.exec_driver_sql('CREATE TABLE pilot_events(state TEXT)')
            conn.exec_driver_sql("INSERT INTO pilot_events VALUES('UNKNOWN_OUTCOME')")
        policy={'enabled':False,'minimum_score':75,'salary_floor':65000,'maximum_daily':10}
        rules={'minimum_match_score':75,'minimum_annual_salary':65000,
               'maximum_daily_applications':10,'unknown_salary_requires_approval':True}
        contact=[{'key':'email','status':'Needs reconfirmation after profile update'},
                 {'key':'phone','status':'Confirmed in profile'},
                 {'key':'linkedin','status':'Confirmed in profile'}]
        with patch('app.release_acceptance.relocation_snapshot',return_value={'number_of_programs':6}):
            result=report(target=db,policy=policy,rules=rules,contacts=contact,settings={})
        self.assertEqual(result['active_saved_jobs'],1)
        self.assertEqual(result['controlled_pilot_uncertain_events'],1)
        self.assertEqual(result['controlled_pilot_verified_events'],0)
        self.assertFalse(result['ready_for_unattended_greenhouse_auto_apply'])
        self.assertEqual(result['missing_contact_confirmation_fields'],['email'])
        self.assertEqual(result['real_employer_submissions_executed_by_release_check'],0)
        db.dispose()
    def test_page_is_read_only_and_has_review_links(self):
        with TestClient(app) as client:
            response=client.get('/applications/release-check')
            self.assertEqual(response.status_code,200)
            self.assertIn('safe test candidate',response.text)
            self.assertIn('IMPLEMENTED_GUARDED_NOT_PRODUCTION_PROVEN',response.text)
            self.assertIn('--smoke',response.text)
            self.assertNotIn('<form',response.text)
    def test_smoke_modules_only_contain_synthetic_and_guarded_tests(self):
        self.assertTrue(SMOKE_MODULES)
        self.assertIn('tests.test_react_mock_audited',SMOKE_MODULES)
        self.assertIn('tests.test_verified_auto_apply',SMOKE_MODULES)
if __name__=='__main__':unittest.main()
