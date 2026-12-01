"""Standing user permission end-to-end through real SQLite eligibility evaluator.

This tests selecting a source-grounded preliminary job without ever creating
a fabricated human verification record or an employer submission.
"""
import sqlite3,unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from app import application_eligibility as eligibility

DESCRIPTION='''Manage Windows Server upgrades, Active Directory migrations, Microsoft 365
deployment, team leadership, endpoint management and troubleshooting for growing
business systems. Maintain IT infrastructure and collaborate on network projects.'''
PROFILE='''# Professional Experience
- Led Windows Server upgrades, Active Directory migrations and Microsoft 365 deployment projects.
- Managed IT infrastructure projects and teams supporting network operations in multiple locations.
'''
RULES={'automatic_submission_enabled':True,'minimum_match_score':75,'minimum_annual_salary':65000,
       'maximum_daily_applications':10,'unknown_salary_requires_approval':True,
       'approved_categories':['IT Management']}
class StandingEligibilityIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'jobs.db'
        self.profile=Path(self.temp.name)/'profile.md';self.profile.write_text(PROFILE)
        with sqlite3.connect(self.path) as db:
            db.executescript('''
            CREATE TABLE jobs(id INTEGER PRIMARY KEY,title TEXT,company TEXT,
                description TEXT,location TEXT,url TEXT,status TEXT,category TEXT,
                match_score REAL,salary_min REAL,salary_max REAL,dismissed_at TEXT);
            CREATE TABLE application_history(job_id INTEGER,status TEXT);
            CREATE TABLE application_approvals(job_id INTEGER,decision TEXT);
            CREATE TABLE application_exception_approvals(job_id INTEGER,exception_type TEXT,decision TEXT);
            CREATE TABLE auto_apply_match_reviews(id INTEGER PRIMARY KEY,
                job_id INTEGER,source_sha256 TEXT,decision TEXT);
            ''')
            db.execute('INSERT INTO jobs VALUES(1,?,?,?,?,?,?,?,?,?,?,NULL)',
                ('IT Manager','Example IT',DESCRIPTION,'Remote - United States',
                 'https://example.com/jobs/1','New','IT Management',89,90000,120000))
    def inspect(self):
        with patch.object(eligibility,'DATABASE_PATH',self.path),             patch.object(eligibility,'load_rules',return_value=RULES),             patch('app.ai_matcher.RESUME_PATH',self.profile):
            return eligibility.inspect_eligible_jobs()[0]
    def test_standing_consent_does_not_require_per_job_review(self):
        r=self.inspect()
        self.assertEqual(r['outcome'],'auto_apply',r)
        self.assertIn('preliminary',r['reason'])
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM auto_apply_match_reviews').fetchone()[0],0)
    def test_explicit_rejection_overrides_standing_consent(self):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO auto_apply_match_reviews VALUES(1,1,'prior','rejected')")
        r=self.inspect()
        self.assertEqual(r['outcome'],'skip',r)
        self.assertIn('rejected',r['reason'].lower())
    def test_logged_prior_submission_blocks(self):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO application_history VALUES(1,'submitted')")
        self.assertEqual(self.inspect()['outcome'],'skip')
    def test_salary_unknown_remains_manual_exception(self):
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE jobs SET salary_min=NULL,salary_max=NULL WHERE id=1')
        self.assertEqual(self.inspect()['outcome'],'needs_approval')
    def test_posting_edit_undermines_standing_evidence(self):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE jobs SET description='Unrelated management and finance systems responsibilities with insufficient professional IT overlap across applications.' WHERE id=1")
        self.assertNotEqual(self.inspect()['outcome'],'auto_apply')
if __name__=='__main__':unittest.main()
