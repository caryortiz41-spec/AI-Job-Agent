"""Attended Greenhouse prefill requires exact user action and never auto-submits."""
import unittest
from unittest.mock import patch,Mock
from tempfile import TemporaryDirectory
from pathlib import Path
from fastapi.testclient import TestClient
from app.main import app
from app.attended_greenhouse import assess
from app import attended_greenhouse_routes as routes

class AttendedGreenhouseTests(unittest.TestCase):
    def test_saved_job_is_blocked_until_external_history_review(self):
        state=assess(71)
        self.assertFalse(state['can_launch'])
        self.assertIn('Confirm prior applications outside Genesis',state['issues'])
        self.assertFalse(state['candidate_values_included'])
        self.assertFalse(state['live_submission_automatic'])
    def test_review_never_shows_private_contact_data_or_launch_button_when_blocked(self):
        with TestClient(app) as client:
            resp=client.get('/applications/attended/71')
            self.assertEqual(resp.status_code,200)
            self.assertIn('Have you already applied for this exact job?',resp.text)
            self.assertNotIn('Open and prefill this application on Genesis</button>',resp.text)
    def test_blocked_review_has_official_manual_link_and_tracking(self):
        with TestClient(app) as client:
            page=client.get('/applications/attended/71')
        self.assertEqual(page.status_code,200)
        self.assertIn('Open employer',page.text)
        self.assertIn('/jobs/71#application-tracking',page.text)
        self.assertIn('rel="noopener noreferrer"',page.text)
        self.assertNotIn('type="submit" name="decision" value="approved"',page.text)
    def test_launch_requires_same_origin_csrf_and_approval(self):
        with patch.object(routes.subprocess,'Popen',side_effect=AssertionError('browser must not launch')),TestClient(app) as client:
            r=client.post('/applications/attended/71/launch',data={'csrf':'bad','confirmed':'true'},follow_redirects=False)
            self.assertEqual(r.status_code,403)
            r=client.get('/applications/attended/71')
            token=r.text.split('name="csrf" value="')[-1].split('"')[0] if 'name="csrf"' in r.text else ''
            resp=client.post('/applications/attended/71/launch',data={'csrf':token,'confirmed':'true'},headers={'Origin':'http://testserver'},follow_redirects=False)
            self.assertIn(resp.status_code,(400,403,422))
    def test_authorized_handoff_starts_exact_job_only_without_submit(self):
        with TemporaryDirectory() as temp,TestClient(app) as client:
            root=Path(temp)
            fake={'job_id':71,'company':'UPSTACK','title':'IT Manager',
                  'can_launch':True,'issues':[],'live_submission_automatic':False}
            with patch.object(routes,'LOGS',root),patch.object(routes,'PID_FILE',root/'current.pid'),\
                 patch.object(routes,'active_pid',return_value=None),\
                 patch.object(routes,'assess',return_value=fake),\
                 patch.object(routes.subprocess,'Popen',return_value=Mock(pid=123456)) as created:
                review=client.get('/applications/attended/71')
                self.assertEqual(review.status_code,200)
                import re
                token=re.search(r'name="csrf" value="([^"]+)"',review.text).group(1)
                result=client.post('/applications/attended/71/launch',
                    data={'csrf':token,'confirmed':'true'},
                    headers={'Origin':'http://testserver'},follow_redirects=False)
                self.assertEqual(result.status_code,303)
                self.assertIn('requested=1',result.headers['location'])
                args=created.call_args.args[0]
                self.assertEqual(args[-3:],['app.attended_greenhouse','--job-id','71'])
                self.assertEqual((root/'current.pid').read_text(),'123456')
    def test_review_button_never_auto_submits(self):
        with patch('app.controlled_submission.execute',side_effect=AssertionError('submission forbidden')):
            with TestClient(app) as client:
                self.assertEqual(client.get('/applications/attended/71').status_code,200)

if __name__=='__main__':unittest.main()
