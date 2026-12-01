"""Tests for local rolling seven-day post-repair metrics."""
import unittest
from datetime import date
from sqlalchemy import create_engine,text
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient
from app.main import app
from app.resume_rolling_health import rolling_post_repair


class RollingResumeHealthTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        with self.engine.begin() as db:
            db.execute(text('CREATE TABLE resume_history(id INTEGER PRIMARY KEY,status TEXT,completed_at TEXT)'))

    def add(self,status,when):
        with self.engine.begin() as db:
            db.execute(text('INSERT INTO resume_history(status,completed_at) VALUES (:status,:when)'),
                       dict(status=status,when=when))

    def metrics(self):
        with self.engine.connect() as db:
            return rolling_post_repair(connection=db,today=date(2026,11,15))

    def test_same_day_before_cutoff_excluded_and_aware_utc_converted(self):
        self.add('failed','2026-11-15T08:30:00')
        self.add('completed','2026-11-15T20:58:13')
        self.add('completed','2026-11-16T01:58:13+00:00')
        self.add('processing','2026-11-15T21:00:00')
        result=self.metrics()
        self.assertEqual((result['completed'],result['failed'],result['attempts']),(2,0,2))
        self.assertEqual(result['rate'],100.0)
        self.assertEqual(result['days'][-1]['state'],'Successful')
        self.assertEqual(result['no_attempt_days'],6)
        self.assertEqual(result['successful_days_only'],1)

    def test_mixed_failed_and_no_attempt_days_are_distinct(self):
        self.add('failed','2026-11-14T09:00:00') # Before repair; excluded
        self.add('failed','2026-11-15T21:00:00')
        self.add('completed','2026-11-15T21:03:00')
        result=self.metrics()
        self.assertEqual(result['mixed_days'],1)
        self.assertEqual(result['failed_days_only'],0)
        self.assertEqual(result['no_attempt_days'],6)
        self.assertEqual(result['days'][-1]['state'],'Mixed')
        self.assertEqual(result['rate'],50.0)

    def test_no_attempts_is_not_a_failure(self):
        result=self.metrics()
        self.assertEqual(result['attempts'],0)
        self.assertIsNone(result['rate'])
        self.assertEqual(result['no_attempt_days'],7)
        self.assertEqual(result['days'][-1]['state'],'No attempts')

    def test_system_health_is_read_only_and_shows_daily_summary(self):
        with TestClient(app) as client:
            response=client.get('/system-health')
        self.assertEqual(response.status_code,200)
        self.assertIn('Resume Reliability — Last 7 Days After Repair',response.text)
        self.assertIn('View daily resume attempt outcomes',response.text)
        self.assertIn('day(s) with no recorded attempts',response.text)
        self.assertNotIn('method="post"',response.text)

if __name__=='__main__':unittest.main()
