"""Exact posting qualifications are diagnostic only and cannot authorize application."""
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from fastapi.testclient import TestClient
from app.main import app
from app.qualification_review_brief import explicit_requirements,brief

DESCRIPTION="""Job Summary Coordinate projects. Minimum Qualifications Education and Experience:
Associate's Degree (required) Bachelor's Degree (preferred)
Licensure/Certification: Project Management Professional- Project Management Institute (required)
Work Experience: 7-10 years’ experience in Project Coordination or Project Management (required)
Skills Managing budgets and technology. """

class BriefTests(unittest.TestCase):
    def test_explicit_required_items_not_preferred_or_duties(self):
        r=explicit_requirements(DESCRIPTION)
        self.assertEqual(len(r),3)
        self.assertIn("Associate's Degree (required)",[x['posting_quote'] for x in r])
        self.assertNotIn('Bachelor',str(r))
        self.assertEqual({x['category'] for x in r},{'Required education','Required certification','Required experience'})
        self.assertEqual(explicit_requirements('Ordinary job duties and 4 years experience.'),[])

    def test_read_only_brief_does_not_infer_credentials_or_score(self):
        j=SimpleNamespace(id=314,title='IT Project Manager',company='Roper St. Francis',
            location='South Carolina',url='https://careers.rsfh.com/example',salary_min=None,
            salary_max=None,match_score=None,description=DESCRIPTION)
        b=brief(j)
        self.assertEqual(b['status'],'MANUAL_QUALIFICATION_REVIEW')
        self.assertIsNone(b['saved_match_score'])
        self.assertFalse(b['salary_known'])
        self.assertNotIn('eligible',str(b).lower())

    def test_live_page_shows_real_rsfh_review_without_submission(self):
        with TestClient(app) as client:
            response=client.get('/qualification-review/314')
        self.assertEqual(response.status_code,200)
        self.assertIn('Associate',response.text)
        self.assertIn('Project Management Professional',response.text)
        self.assertIn('Manual qualification review required',response.text)
        self.assertNotIn('submit application',response.text.lower())

if __name__=='__main__':unittest.main()
