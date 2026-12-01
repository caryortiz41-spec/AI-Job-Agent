"""Conservative read-only classification of scheduled resume worker log files."""
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from app.scheduled_resume_history import scheduled_resume_history
from fastapi.testclient import TestClient
from app.main import app


class ScheduledResumeHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.folder=self.root/'logs/resumes'
        self.folder.mkdir(parents=True)
        self.now=date(2026,11,15)

    def log(self, day, content, suffix='083000_001'):
        path=self.folder/f'{day}_{suffix}.log'
        path.write_text(content)
        return path

    def history(self):
        return scheduled_resume_history(root=self.root,today=self.now)

    def test_mixed_logged_outcomes_and_missing_days(self):
        self.log('20261115','Queue intake: 0; prepared attempts: 0; failures: 0\nResume preparation finished: 0 completed, 1 failed.\nNo applications submitted.')
        self.log('20261114','Queue intake: 0; prepared attempts: 0; failures: 0\nResume preparation finished: 1 completed, 0 failed.')
        self.log('20261113','Queue intake: 0; prepared attempts: 0; failures: 0\nResume preparation finished: 0 completed, 0 failed.')
        self.log('20261112','Resume preparation finished: 0 completed, 0 failed.\nQueue intake: 0; prepared attempts: 1; failures: 1')
        self.log('20261111','Preparing job #73')
        self.log('20261110','Resume preparation finished: 2 completed, 0 failed.')
        self.log('20261110','Resume preparation finished: 0 completed, 1 failed.',suffix='083100_002')
        before={p.name:p.read_bytes() for p in self.folder.iterdir()}
        data=self.history()
        self.assertEqual(len(data['days']),7)
        self.assertEqual(data['attention_days'],3)
        self.assertEqual(data['completed_work_days'],1)
        self.assertEqual(data['no_work_days'],1)
        self.assertEqual(data['unverified_days'],1)
        self.assertEqual(data['no_log_days'],1)
        self.assertEqual(data['days'][-1]['status'],'Needs attention')
        self.assertEqual(data['days'][1]['log_count'],2)
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.folder.iterdir()})

    def test_invalid_log_names_and_no_log_do_not_invent_success(self):
        self.log('20261115','',suffix='bad')
        self.log('20261115','Not a complete summary')
        self.log('20261108','Resume preparation finished: 3 completed, 0 failed.')
        data=self.history()
        self.assertEqual(data['days'][-1]['status'],'Unverified')
        self.assertEqual(data['days'][0]['status'],'No recorded log')
        self.assertEqual(data['no_log_days'],6)

    def test_live_system_health_renders_scheduled_log_history(self):
        with TestClient(app) as client:
            page=client.get('/system-health')
        self.assertEqual(page.status_code,200)
        self.assertIn('Scheduled Resume Worker — Last 7 Days',page.text)
        self.assertIn('View seven-day scheduled worker log outcomes',page.text)
        self.assertNotIn('method="post"',page.text)

if __name__=='__main__':unittest.main()
