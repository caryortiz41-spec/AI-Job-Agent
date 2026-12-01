"""Persistent validation failures never consume future scheduled slots endlessly."""
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool
from app.resume_failure_guard import repeated_validation_failures, deferred_review_details


class ResumeFailureGuardTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        with self.engine.begin() as db:
            db.execute(text('CREATE TABLE resume_history(id INTEGER PRIMARY KEY,job_id INTEGER,status TEXT,error_message TEXT,completed_at TEXT)'))
        self.now=datetime(2026,11,15,12)

    def insert(self,job_id,status,reason,days_ago=0):
        date=(self.now-timedelta(days=days_ago)).isoformat()
        with self.engine.begin() as db:
            db.execute(text('INSERT INTO resume_history (job_id,status,error_message,completed_at) VALUES (:job,:status,:reason,:at)'),
                       dict(job=job_id,status=status,reason=reason,at=date))

    def scan(self,ids):
        with self.engine.connect() as db:
            return repeated_validation_failures(ids,connection=db,now=self.now)

    def test_two_distinct_days_same_validation_failure_are_deferred(self):
        reason='Resume plan rejected: Invalid source selection'
        self.insert(3,'failed',reason,1)
        self.insert(3,'failed',reason,0)
        self.assertEqual(self.scan([3]),{3:reason})

    def test_deferred_review_details_use_same_guard_and_display_expiry(self):
        reason='Resume plan rejected: Unknown evidence'
        self.insert(3,'failed',reason,1)
        self.insert(3,'failed',reason,0)
        with self.engine.connect() as db:
            data=deferred_review_details([3,5],connection=db,now=self.now)
        self.assertEqual(set(data),{3})
        self.assertEqual(data[3]['eligible_after'],(self.now+timedelta(days=7)).isoformat(timespec='seconds'))
        self.assertEqual(data[3]['last_failure_at'],self.now.isoformat(timespec='seconds'))
        self.assertNotIn(reason,data[3].values())

    def test_completed_resume_clears_cooldown(self):
        reason='Resume plan rejected: Duplicate resume source selections'
        self.insert(3,'failed',reason,2)
        self.insert(3,'failed',reason,1)
        self.insert(3,'completed',None,0)
        self.assertEqual(self.scan([3]),{})

    def test_single_failure_or_transient_failure_does_not_defer(self):
        self.insert(1,'failed','Resume plan rejected: Invalid evidence',0)
        self.insert(2,'failed','Network timeout',1)
        self.insert(2,'failed','Network timeout',0)
        self.assertEqual(self.scan([1,2]),{})

    def test_different_errors_or_expired_cooldown_do_not_defer(self):
        self.insert(1,'failed','Resume plan rejected: Invalid evidence',1)
        self.insert(1,'failed','Resume plan rejected: Unknown evidence',0)
        self.insert(2,'failed','Resume plan rejected: Unknown evidence',9)
        self.insert(2,'failed','Resume plan rejected: Unknown evidence',8)
        self.assertEqual(self.scan([1,2]),{})

    def test_duplicate_same_day_attempts_do_not_defer(self):
        reason='Resume plan rejected: Invalid evidence'
        self.insert(1,'failed',reason,0)
        self.insert(1,'failed',reason,0)
        self.assertEqual(self.scan([1]),{})

    def test_scheduled_selection_skips_persistent_failure_without_more_attempts(self):
        from app import auto_resume_runner
        from app.application_queue import migrate, auto_enqueue, prepare_authorized
        candidates=[dict(job_id=n,company='Example',title='IT Engineer',score=85) for n in (1,2)]
        class Job:
            def __init__(self,id):
                self.id=id;self.company='Example';self.title='IT Engineer'
                self.match_score=85;self.status='New';self.dismissed_at=None
        class DB:
            def __enter__(self):return self
            def __exit__(self,*args):return False
            def get(self,cls,id):return Job(id)
        with patch('app.application_queue.migrate'),patch('app.application_queue.auto_enqueue',return_value=0), \
             patch('app.application_queue.prepare_authorized',return_value={'processed':0,'failed':0,'skipped':False}), \
             patch('app.auto_resume_runner.select_resume_candidates',return_value=candidates), \
             patch('app.resume_failure_guard.repeated_validation_failures',return_value={1:'Resume plan rejected: bad evidence'}), \
             patch('app.automation_reliability.daily_selection',side_effect=lambda name,select:select()) as select, \
             patch('app.database.SessionLocal',return_value=DB()), \
             patch('app.models.Job'), \
             patch('app.auto_resume_runner.latest_completed_resume',return_value=None), \
             patch('app.resume_tasks._generate') as generate, \
             patch.dict('app.resume_tasks._tasks',{2:{'status':'completed'}},clear=True):
            self.assertTrue(auto_resume_runner.prepare_resumes(1,scheduled=True))
            generate.assert_called_once_with(2,reuse_existing=True)
            self.assertEqual(select.call_count,1)

if __name__=='__main__':unittest.main()
