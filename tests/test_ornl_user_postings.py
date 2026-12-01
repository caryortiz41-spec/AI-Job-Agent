"""User-supplied ORNL requisitions are verified and imported conservatively."""
import unittest
from unittest.mock import Mock
from app import ornl_user_postings as importer

class ORNLImportTests(unittest.TestCase):
    def test_ten_unique_requisition_urls(self):
        ids=[i for i,_ in importer.IDS_SLUGS]
        self.assertEqual(len(ids),10)
        self.assertEqual(len(set(ids)),10)
        self.assertEqual(len({importer.posting_url(i,s) for i,s in importer.IDS_SLUGS}),10)
    def test_reject_off_employer_redirect(self):
        response=Mock(status_code=200,url='https://fake.example/job/1440908100/')
        response.raise_for_status.return_value=None
        response.text='<title>Misleading</title>'
        with self.assertRaisesRegex(ValueError,'redirected off'):
            importer.details(importer.posting_url('1440908100','Senior-Microsoft-365-Solutions-Engineer-%28Hybrid%29'),get=lambda *a,**kw:response)
    def test_reject_changed_requisition(self):
        response=Mock(status_code=200,url='https://jobs.ornl.gov/job/other/9999999999/')
        response.raise_for_status.return_value=None
        with self.assertRaisesRegex(ValueError,'requisition changed'):
            importer.details(importer.posting_url('1440908100','Senior-Microsoft-365-Solutions-Engineer-%28Hybrid%29'),get=lambda *a,**kw:response)
    def test_reject_unverified_or_malformed_detail(self):
        response=Mock(status_code=200,
            url=importer.posting_url('1440908100','Senior-Microsoft-365-Solutions-Engineer-%28Hybrid%29'),
            text='<html><title>No open role</title><div class="jobDisplayShell">No vacancy</div></html>')
        response.raise_for_status.return_value=None
        with self.assertRaisesRegex(ValueError,'could not be verified'):
            importer.details(response.url,get=lambda *a,**kw:response)
if __name__=='__main__':unittest.main()
