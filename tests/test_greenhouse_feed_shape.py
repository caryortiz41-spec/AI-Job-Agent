"""Regression checks for Greenhouse response-shape validation."""
import unittest
from unittest.mock import Mock, patch
from app import greenhouse_search as search

class GreenhouseFeedShapeTests(unittest.TestCase):
    def run_feed(self, payload):
        response=Mock()
        response.json.return_value=payload
        with patch.object(search,'BOARDS',{'fixture':'Fixture'}), \
             patch.object(search,'retry_get',return_value=response), \
             patch.object(search,'record_feed') as record, \
             patch.object(search,'SessionLocal') as sessions, \
             patch.object(search.time,'sleep'):
            try:
                search.import_greenhouse()
                exited=None
            except SystemExit as exc:
                exited=exc.code
            return exited,record

    def test_missing_jobs_array_is_failure(self):
        for payload in ({},{'jobs':None},{'jobs':'not-list'},{'jobs':[None]}):
            with self.subTest(payload=payload):
                code,record=self.run_feed(payload)
                self.assertNotEqual(code,None)
                self.assertGreaterEqual(code,1)
                self.assertEqual(record.call_count,1)
                self.assertIsInstance(record.call_args.args[1],ValueError)

    def test_verified_empty_jobs_array_is_success(self):
        code,record=self.run_feed({'jobs':[]})
        self.assertIsNone(code)
        self.assertEqual(record.call_count,1)
        self.assertEqual(len(record.call_args.args),1)

if __name__=='__main__':
    unittest.main()
