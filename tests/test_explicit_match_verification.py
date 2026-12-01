"""Exact-source human review enables guarded policy eligibility, never blind score verification."""
import sqlite3,unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from sqlalchemy import create_engine,text
from fastapi.testclient import TestClient
from app import explicit_match_verification as match
from app import application_eligibility as eligibility
from app.main import app

class ExactMatchReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'jobs.db'
        self.db=create_engine('sqlite:///'+str(self.path));self.addCleanup(self.db.dispose)
        self.rules={'automatic_submission_enabled':True,'minimum_match_score':75,'minimum_annual_salary':65000,
                    'maximum_daily_applications':10,'approved_categories':['Healthcare IT'],'unknown_salary_requires_approval':True}
        with self.db.begin() as db:
            db.exec_driver_sql('CREATE TABLE jobs(id INTEGER PRIMARY KEY,company TEXT,title TEXT,description TEXT,url TEXT,location TEXT,category TEXT,salary_min REAL,salary_max REAL,match_score REAL,status TEXT,dismissed_at TEXT)')
            db.execute(text('INSERT INTO jobs VALUES(71,:company,:title,:desc,:url,:location,:category,90000,120000,85,\'New\',NULL)'),
                       {'company':'Fixture Hospital','title':'IT Infrastructure Manager','desc':'Manage healthcare infrastructure, Windows and Linux server operations, networking and medical systems. '*4,
                        'url':'https://example.com/71','location':'Remote - United States','category':'Healthcare IT'})
            db.exec_driver_sql('CREATE TABLE application_history(job_id INTEGER,status TEXT)')
            db.exec_driver_sql('CREATE TABLE application_approvals(job_id INTEGER,decision TEXT)')
            db.exec_driver_sql('CREATE TABLE application_exception_approvals(job_id INTEGER,exception_type TEXT,decision TEXT)')
    def inspected(self):
        with patch.object(eligibility,'DATABASE_PATH',self.path),patch.object(eligibility,'load_rules',return_value=self.rules):
            return eligibility.inspect_eligible_jobs()[0]
    def current(self):
        with self.db.connect() as db:return dict(db.execute(text('SELECT * FROM jobs WHERE id=71')).mappings().one())
    def test_approval_binds_to_exact_source_and_invalidates_after_change(self):
        self.assertEqual(self.inspected()['outcome'],'needs_approval')
        job=self.current();sha=match.source_digest(job)
        with patch.object(match,'load_rules',return_value=self.rules):
            with self.assertRaises(ValueError):
                match.record(71,'approved',sha,True,'wrong',target=self.db)
            match.record(71,'approved',sha,True,match.PHRASE,target=self.db)
        self.assertEqual(self.inspected()['outcome'],'auto_apply')
        with self.db.begin() as db:
            with self.assertRaises(Exception):db.execute(text("UPDATE auto_apply_match_reviews SET decision='rejected'"))
        with self.db.begin() as db:
            db.execute(text("UPDATE jobs SET description=description||' Additional unrelated requirement' WHERE id=71"))
        self.assertEqual(self.inspected()['outcome'],'needs_approval')
        with self.db.connect() as db:
            self.assertFalse(match.reviewed(self.current(),match.latest(db,71)))
    def test_rejection_and_dismissed_never_auto_apply(self):
        sha=match.source_digest(self.current())
        with patch.object(match,'load_rules',return_value=self.rules):
            match.record(71,'approved',sha,True,match.PHRASE,target=self.db)
            match.record(71,'rejected',sha,True,match.PHRASE,target=self.db)
        self.assertNotEqual(self.inspected()['outcome'],'auto_apply')
        with self.db.begin() as db:db.execute(text("UPDATE jobs SET dismissed_at='2026-11-18' WHERE id=71"))
        self.assertEqual(self.inspected()['outcome'],'skip')
    def test_review_routes_never_submit(self):
        with TestClient(app) as client:
            page=client.get('/applications/auto-policy/job/71')
            self.assertEqual(page.status_code,200)
            token=client.cookies.get('auto_apply_match_csrf')
            with patch('app.verified_auto_apply_routes.match_review.record') as save:
                data={'decision':'approved','source':match.source_digest(self.current()),
                      'confirmed':'true','phrase':match.PHRASE,'csrf':token}
                response=client.post('/applications/auto-policy/job/71/review',data=data,
                    headers={'Origin':'http://testserver'},follow_redirects=False)
                self.assertEqual(response.status_code,303)
                save.assert_called_once()
                response=client.post('/applications/auto-policy/job/71/review',data=data,
                    headers={'Origin':'https://attacker.example'},follow_redirects=False)
                self.assertEqual(response.status_code,403)
                save.assert_called_once()
if __name__=='__main__':unittest.main()
