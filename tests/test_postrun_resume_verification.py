"""Post-run verifier never triggers scheduler or mistakes a receipt for a PDF."""
import json
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo
from sqlalchemy import create_engine,text
from sqlalchemy.pool import StaticPool
from app.postrun_resume_verification import verify_first_postrepair_run

EST=ZoneInfo('America/New_York')

class PostrunResumeVerificationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.engine=create_engine('sqlite://',poolclass=StaticPool,connect_args={'check_same_thread':False})
        with self.engine.begin() as db:
            db.execute(text('CREATE TABLE resume_history(id INTEGER PRIMARY KEY,job_id INTEGER,status TEXT,completed_at TEXT,markdown_path TEXT,pdf_path TEXT)'))
        self.tomorrow=datetime(2026,11,16,9,0,tzinfo=EST)

    def receipt(self,status='completed',day='2026-11-16'):
        p=self.root/'data/automation_reliability/resumes.json';p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(json.dumps({'status':status,'day':day}))
        return p

    def log(self,content):
        f=self.root/'logs/resumes/20261116_083001_111.log';f.parent.mkdir(parents=True,exist_ok=True)
        f.write_text(content)
        return f

    def verify(self,when=None):
        with self.engine.connect() as db:
            return verify_first_postrepair_run(root=self.root,connection=db,now=when or self.tomorrow)

    def test_awaiting_future_does_not_read_stale_failure(self):
        self.receipt('attention','2026-11-15')
        result=self.verify(datetime(2026,11,15,22,0,tzinfo=EST))
        self.assertEqual(result['status'],'Awaiting scheduled run')
        self.assertEqual(result['worker_log_count'],0)

    def test_missing_target_day_receipt_is_not_claimed_failed(self):
        self.receipt('attention','2026-11-15')
        self.assertEqual(self.verify()['status'],'No recorded run')

    def test_attention_running_and_no_work_not_falsely_verified(self):
        self.receipt('attention')
        self.assertEqual(self.verify()['status'],'Needs attention')
        self.receipt('running')
        self.assertEqual(self.verify()['status'],'Still running or deferred')
        self.receipt('completed')
        self.log('Queue intake: 0; prepared attempts: 0; failures: 0\nResume preparation finished: 0 completed, 0 failed.')
        result=self.verify()
        self.assertEqual(result['status'],'Completed; no linked resume')
        self.assertEqual(result['verified_job_ids'],[])

    def test_reported_job_with_both_files_and_history_verifies(self):
        self.receipt()
        self.log('Completed resume for job #68\nResume preparation finished: 1 completed, 0 failed.')
        folder=self.root/'resumes';folder.mkdir()
        md=folder/'r.md';pdf=folder/'r.pdf';md.write_text('Verified');pdf.write_bytes(b'%PDF-test')
        with self.engine.begin() as db:
            db.execute(text('INSERT INTO resume_history VALUES (1,68,:state,:at,:md,:pdf)'),dict(state='completed',at='2026-11-16T08:30:10',md=str(md),pdf=str(pdf)))
        before=(self.root/'data/automation_reliability/resumes.json').read_bytes()
        self.assertEqual(self.verify()['status'],'Verified')
        self.assertEqual(self.verify()['verified_job_ids'],[68])
        self.assertEqual((self.root/'data/automation_reliability/resumes.json').read_bytes(),before)
        pdf.unlink()
        result=self.verify()
        self.assertEqual(result['status'],'Unverified')
        self.assertEqual(result['unverified_job_ids'],[68])

    def test_old_manual_resume_same_day_does_not_verify_scheduled_run(self):
        self.receipt()
        self.log('Completed resume for job #68\nResume preparation finished: 1 completed, 0 failed.')
        folder=self.root/'resumes';folder.mkdir()
        md=folder/'r.md';pdf=folder/'r.pdf';md.write_text('Verified');pdf.write_bytes(b'%PDF-test')
        with self.engine.begin() as db:
            db.execute(text('INSERT INTO resume_history VALUES (1,68,:state,:at,:md,:pdf)'),dict(state='completed',at='2026-11-16T07:00:00',md=str(md),pdf=str(pdf)))
        self.assertEqual(self.verify()['status'],'Unverified')

    def test_incomplete_worker_log_or_conflicting_failure_is_not_verified(self):
        self.receipt()
        self.log('Completed resume for job #68')
        self.assertEqual(self.verify()['status'],'Unverified')
        self.log('Completed resume for job #68\nResume preparation finished: 1 completed, 1 failed.')
        self.assertEqual(self.verify()['status'],'Needs attention')

if __name__=='__main__':unittest.main()
