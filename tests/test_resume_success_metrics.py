"""Reliable read-only daily resume generation metrics."""
import unittest
from datetime import date,datetime,timezone
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool
from app.resume_success_metrics import success_metrics, classify_failure, repair_comparison, REPAIR_CUTOFF
from fastapi.testclient import TestClient
from app.main import app


class ResumeSuccessMetricsTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        with self.engine.begin() as db:
            db.execute(text('CREATE TABLE resume_history(id INTEGER PRIMARY KEY,status TEXT,completed_at TEXT,error_message TEXT)'))

    def add(self,status,stamp,reason=None):
        with self.engine.begin() as db:
            db.execute(text('INSERT INTO resume_history(status,completed_at,error_message) VALUES(:status,:stamp,:reason)'),
                       dict(status=status,stamp=stamp,reason=reason))

    def metrics(self):
        with self.engine.connect() as db:
            return success_metrics(connection=db,today=date(2026,11,15))

    def test_attempt_rates_daily_groups_and_failures(self):
        self.add('failed','2026-11-14T08:30:22','Resume plan rejected: Duplicate resume source selections')
        self.add('failed','2026-11-15T08:30:22','Resume plan rejected: Duplicate resume source selections')
        self.add('completed','2026-11-15T20:58:13')
        self.add('completed','2026-10-29T08:00:00')
        self.add('processing',None)
        result=self.metrics()
        self.assertEqual((result['attempts'],result['completed'],result['failed']),(4,2,2))
        self.assertEqual(result['rate'],50.0)
        self.assertEqual((result['recent_attempts'],result['recent_completed'],result['recent_failed']),(3,1,2))
        self.assertEqual(result['recent_rate'],33.3)
        self.assertEqual(result['trend'][-1]['rate'],50.0)
        self.assertEqual(result['trend'][-2]['rate'],0.0)
        self.assertIsNone(result['trend'][0]['rate'])
        self.assertEqual(result['failure_reasons'],[{'reason':'Duplicate evidence selections','count':2}])

    def test_invalid_and_missing_dates_count_all_time_only(self):
        self.add('completed',None)
        self.add('failed','invalid datetime','Connection timeout')
        result=self.metrics()
        self.assertEqual(result['attempts'],2)
        self.assertEqual(result['rate'],50.0)
        self.assertEqual(result['recent_attempts'],0)
        self.assertIsNone(result['recent_rate'])
        self.assertEqual(result['undated'],2)
        self.assertEqual(result['failure_reasons'][0]['reason'],'Model or connection interruption')

    def test_no_attempts_never_divides_by_zero(self):
        result=self.metrics()
        self.assertEqual(result['attempts'],0)
        self.assertIsNone(result['rate'])
        self.assertIsNone(result['recent_rate'])
        self.assertEqual(len(result['trend']),14)

    def test_reason_categories_are_bounded(self):
        self.assertEqual(classify_failure('Resume plan rejected: Unknown evidence ID'), 'Other resume-plan validation')
        self.assertEqual(classify_failure('PDF generation failed'), 'Document generation or files')
        self.assertEqual(classify_failure('<private untrusted error>'), 'Other recorded failure')

    def test_repair_comparison_splits_same_day_at_exact_local_cutoff(self):
        self.add('failed','2026-11-15T08:30:22','Resume plan rejected: Duplicate resume source selections')
        self.add('completed','2026-11-15T20:56:08')
        self.add('completed','2026-11-15T20:56:09')
        self.add('failed','2026-11-15T20:57:00','Another error')
        self.add('completed','2026-11-16T01:58:13+00:00')  # Nov 15 20:58 Eastern
        self.add('failed','invalid','Another error')
        with self.engine.connect() as db:
            metrics=repair_comparison(connection=db)
        self.assertEqual(metrics['cutoff'],REPAIR_CUTOFF.isoformat(timespec='seconds'))
        self.assertEqual((metrics['before']['completed'],metrics['before']['failed'],metrics['before']['rate']),(1,1,50.0))
        self.assertEqual((metrics['after']['completed'],metrics['after']['failed'],metrics['after']['rate']),(2,1,66.7))
        self.assertEqual(metrics['unclassified'],1)

    def test_before_after_handles_no_attempts_and_keeps_history_unchanged(self):
        with self.engine.connect() as db:
            before=db.execute(text('SELECT COUNT(*) FROM resume_history')).scalar_one()
            comparison=repair_comparison(connection=db)
            after=db.execute(text('SELECT COUNT(*) FROM resume_history')).scalar_one()
        self.assertEqual(before,after)
        self.assertIsNone(comparison['before']['rate'])
        self.assertIsNone(comparison['after']['rate'])

    def test_live_history_page_has_metrics_without_mutating_state(self):
        with TestClient(app) as client:
            for status in ('all','completed','failed','deferred'):
                response=client.get('/resume-preparation/history?status='+status)
                self.assertEqual(response.status_code,200)
                for phrase in ('Resume Preparation Success Rate','daily success trend','failure-reason breakdown',
                               'not unique jobs','individual completed or failed attempts','Before and After Resume Repair'):
                    self.assertIn(phrase,response.text)
                self.assertNotIn('method="post"',response.text)

if __name__=='__main__':unittest.main()
