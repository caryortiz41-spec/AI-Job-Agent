"""Read-only qualification dossier evidence and safety regression tests."""
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app
from app.qualification_evidence_digest import digest,build

RULES={'minimum_match_score':75,'minimum_annual_salary':65000,
       'approved_categories':['IT Management']}
PROFILE='''# Professional Experience
### Employer
- Led Windows Server migrations and managed infrastructure projects across multiple locations, including Active Directory environments and team oversight.
'''
JOB={'id':56,'title':'IT Manager','company':'Sample Corp',
     'description':'''Required Qualifications: Windows Server administration and Active Directory oversight are essential for this IT Manager position. Bachelor's Degree (required) and 5 years in IT leadership.''',
     'match_score':85,'category':'IT Management','salary_min':90000,'salary_max':110000}

class EvidenceDigestTests(unittest.TestCase):
    def test_source_exact_overlap_and_no_approval(self):
        result=digest(JOB,PROFILE,rules=RULES)
        self.assertFalse(result['qualification_verified'])
        self.assertFalse(result['application_authorized_by_this_report'])
        self.assertEqual(result['saved_score'],85)
        self.assertTrue(result['work_experience_leads'])
        for lead in result['work_experience_leads']:
            self.assertIn(lead['exact_profile_excerpt'],PROFILE)
            self.assertIn(lead['topic'],('Windows Server','Active Directory'))
    def test_no_fabricated_evidence_and_salary_unknown(self):
        job=dict(JOB,description='''Required Qualifications: Senior Oracle RAC database specialization and other specialized IT experience.'''
                 ,salary_min=None,salary_max=None)
        result=digest(job,PROFILE,rules=RULES)
        self.assertEqual(result['work_experience_leads'],[])
        self.assertIn('not listed',result['salary_check'])
        self.assertFalse(result['qualification_verified'])
    def test_source_changed_does_not_change_authorization(self):
        result=build([JOB],PROFILE,rules=RULES)
        self.assertFalse(result['scores_modified'])
        self.assertEqual(result['applications_sent'],0)
        self.assertFalse(result['jobs'][0]['application_authorized_by_this_report'])
    def test_exact_job_review_contains_collapsed_source_evidence(self):
        with TestClient(app) as c:
            r=c.get('/applications/auto-policy/job/72')
        self.assertEqual(r.status_code,200)
        self.assertIn('What Genesis found in your career history',r.text)
        self.assertIn('See exact source evidence',r.text)

if __name__=='__main__':unittest.main()
