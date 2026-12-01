"""Inventory is conservative, read-only and reveals only counts and job IDs."""
import unittest
from sqlalchemy import create_engine
from app.pilot_candidate_inventory import inventory,run
from tests.test_standing_match_screen import JOB,PROFILE,RULES

class CandidateInventoryTests(unittest.TestCase):
    def test_greenhouse_candidate_is_not_application_authorization(self):
        job=dict(JOB,id=42,url='https://job-boards.greenhouse.io/fixture/jobs/42',dismissed_at=None)
        report=inventory([job],PROFILE,RULES)
        self.assertEqual(report['candidate_job_ids'],[42])
        self.assertEqual(report['supported_host_candidates_for_read_only_inspection'],1)
        self.assertFalse(report['authorization_granted'])
        self.assertEqual(report['applications_submitted'],0)
        self.assertNotIn('fixture/jobs',str(report))

    def test_missing_salary_and_dismissal_do_not_create_candidates(self):
        job=dict(JOB,id=7,url='https://job-boards.greenhouse.io/fixture/jobs/7',salary_min=None,salary_max=None,dismissed_at=None)
        gone=dict(JOB,id=8,url='https://job-boards.greenhouse.io/fixture/jobs/8',dismissed_at='2026-12-01')
        result=inventory([job,gone],PROFILE,RULES)
        self.assertEqual(result['candidate_job_ids'],[])
        self.assertEqual(result['score_eligible_jobs'],1)
        self.assertEqual(result['preliminary_issue_counts']['SALARY_REQUIRES_VERIFICATION'],1)

    def test_below_threshold_excluded(self):
        job=dict(JOB,id=9,match_score=70,dismissed_at=None)
        result=inventory([job],PROFILE,RULES)
        self.assertEqual(result['score_eligible_jobs'],0)
        self.assertEqual(result['preliminary_issue_counts']['BELOW_SCORE_THRESHOLD_OR_UNKNOWN'],1)

    def test_db_is_not_modified(self):
        db=create_engine('sqlite:///:memory:')
        try:
            with db.begin() as conn:
                conn.exec_driver_sql('''CREATE TABLE jobs (id INTEGER PRIMARY KEY,title TEXT,description TEXT,url TEXT,
                    match_score REAL,category TEXT,salary_min INTEGER,salary_max INTEGER,location TEXT,status TEXT,dismissed_at TEXT)''')
                conn.exec_driver_sql('''INSERT INTO jobs VALUES(42,'IT Manager',:description,
                    'https://job-boards.greenhouse.io/fixture/jobs/42',90,'IT Management',90000,130000,
                    'Remote - United States','New',NULL)''',{'description':JOB['description']})
            result=run(db_engine=db,profile=PROFILE,rules=RULES)
            self.assertEqual(result['candidate_job_ids'],[42])
            with db.connect() as conn:self.assertEqual(conn.exec_driver_sql('SELECT count(*) FROM jobs').scalar(),1)
        finally:db.dispose()

if __name__=='__main__':unittest.main()
