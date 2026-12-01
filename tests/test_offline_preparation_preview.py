"""Offline saved-package preview never approves an application or leaks answers."""
import unittest
from unittest.mock import patch
from sqlalchemy import create_engine
from app.offline_preparation_preview import assess
from app.main import app
from fastapi.testclient import TestClient

class OfflinePreviewTests(unittest.TestCase):
    def test_live_saved_job_preview_is_read_only(self):
        data=assess(71)
        self.assertEqual(data['job_id'],71)
        self.assertFalse(data['candidate_values_included'])
        self.assertFalse(data['application_sent'])
        self.assertFalse(data['live_javascript_submission_supported'])
        self.assertIn('email',data['required_field_names'])
        self.assertTrue(any(doc['kind']=='resume' for doc in data['documents']))
    def test_preview_makes_no_pilot_submission(self):
        with patch('app.controlled_submission.execute',side_effect=AssertionError('submit prohibited')):
            with TestClient(app) as client:
                response=client.get('/applications/supervised-review/71')
        self.assertEqual(response.status_code,200)
        self.assertIn('Saved package integrity',response.text)
        self.assertIn('Remaining preparation blocker',response.text)
if __name__=='__main__':unittest.main()
