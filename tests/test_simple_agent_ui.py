"""Simple Yes/No application UI keeps existing safety controls intact."""
import unittest,re
from unittest.mock import patch
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
from app.main import app

class SimpleAgentUITests(unittest.TestCase):
    def test_jobs_are_visible_with_yes_no_and_old_controls_collapsed(self):
        with TestClient(app) as client:
            response=client.get('/automatic-applications')
            self.assertEqual(response.status_code,200)
            doc=BeautifulSoup(response.text,'html.parser')
            self.assertIsNotNone(doc.select_one('.agent-intro'))
            self.assertEqual(len(doc.select('.agent-yes')),len(doc.select('.agent-no')))
            self.assertTrue(doc.select('.agent-yes'))
            advanced=doc.select_one('details#advanced-application-controls')
            self.assertIsNotNone(advanced)
            self.assertFalse(advanced.has_attr('open'))
            self.assertIsNotNone(advanced.select_one('#application-readiness'))
    def test_no_means_skip_not_submitted(self):
        with patch('app.job_dismissal.change',return_value=1) as dismiss,TestClient(app) as client:
            result=client.post('/automatic-applications/choice/71/skip',
                headers={'Origin':'http://testserver'},follow_redirects=False)
            self.assertEqual(result.status_code,303)
            self.assertEqual(result.headers['location'],'/automatic-applications?skipped=1')
            dismiss.assert_called_once_with(71,True)
    def test_yes_opens_exact_job_review_not_employer_post(self):
        with patch('app.controlled_submission.execute',side_effect=AssertionError('No employer POST')),             TestClient(app) as client:
            home=client.get('/automatic-applications')
            doc=BeautifulSoup(home.text,'html.parser')
            first=doc.select_one('.agent-yes')
            self.assertIsNotNone(first)
            page=client.get(first['href'])
            self.assertEqual(page.status_code,200)
            self.assertIn('Would you like help applying for this job?',page.text)
    def test_unknown_history_does_not_write_and_known_requires_valid_token(self):
        from app import application_readiness as readiness
        with patch.object(readiness,'record_external_history_review',side_effect=AssertionError('no write')) as record,             TestClient(app) as client:
            page=client.get('/applications/attended/71')
            token=re.search(r'name="csrf" value="([^"]+)"',page.text).group(1)
            unknown=client.post('/applications/attended/71/history',
                data={'csrf':token,'decision':'unknown'},
                headers={'Origin':'http://testserver'},follow_redirects=False)
            self.assertEqual(unknown.status_code,303)
            self.assertIn('history=unknown',unknown.headers['location'])
            wrong=client.post('/applications/attended/71/history',
                data={'csrf':'bad','decision':'confirmed_not_submitted'},
                headers={'Origin':'http://testserver'},follow_redirects=False)
            self.assertEqual(wrong.status_code,403)
            record.assert_not_called()
if __name__=='__main__':unittest.main()
