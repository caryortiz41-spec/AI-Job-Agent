"""No stale or mismatched job alerts may be displayed as current facts."""
import hashlib,json,unittest
from unittest.mock import patch
from datetime import datetime,timedelta,timezone
from tempfile import TemporaryDirectory
from pathlib import Path
from fastapi.testclient import TestClient
from app.auto_apply_capability_report import posting_alerts
from app.main import app

URL='https://job-boards.greenhouse.io/example/jobs/123'
class PostingAlertsTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'latest.json'
        self.now=datetime(2026,11,19,16,tzinfo=timezone.utc)
        self.row={'job_id':4,'posting_url_sha256':hashlib.sha256(URL.encode()).hexdigest(),
                  'form_reason':'POSTING_REDIRECTED_OR_REMOVED'}
        self.source={'generated_at':self.now.isoformat(),'mode':'anonymous_read_only_browser_get',
                     'rows':[self.row]}
        self.jobs=[{'id':4,'url':URL}]
    def save(self):
        self.path.write_text(json.dumps(self.source))
    def test_current_exact_url_alert(self):
        self.save()
        self.assertIn(4,posting_alerts(self.jobs,self.path,self.now))
    def test_job_changed_url_or_expired_report_suppresses_warning(self):
        self.save()
        self.assertEqual(posting_alerts([{'id':4,'url':URL+'?new=true'}],self.path,self.now),{})
        self.assertEqual(posting_alerts(self.jobs,self.path,self.now+timedelta(hours=37)),{})
    def test_other_form_blockers_are_not_described_as_closed_jobs(self):
        self.row['form_reason']='CAPTCHA_OR_AUTHENTICATION'
        self.save()
        self.assertEqual(posting_alerts(self.jobs,self.path,self.now),{})
    def test_future_report_or_legacy_unbound_row_suppressed(self):
        self.save()
        self.assertEqual(posting_alerts(self.jobs,self.path,self.now-timedelta(minutes=1)),{})
        self.row.pop('posting_url_sha256')
        self.save()
        self.assertEqual(posting_alerts(self.jobs,self.path,self.now),{})
    def test_review_and_home_use_read_only_alerts(self):
        # The production database changes as stale jobs are archived. Patch
        # fresh evidence and keep this UI test independent of actual jobs.
        with patch('app.auto_apply_capability_report.posting_alerts',return_value={72:'Employer posting may no longer be available',104:'Employer posting may no longer be available'}):
            with TestClient(app) as c:
                for path in ('/','/automatic-applications','/applications/attended/104'):
                    r=c.get(path)
                    self.assertEqual(r.status_code,200)
                    self.assertIn('Employer posting may no longer be available',r.text)
            self.assertIn('View current openings at this employer',r.text)

if __name__=='__main__':unittest.main()
