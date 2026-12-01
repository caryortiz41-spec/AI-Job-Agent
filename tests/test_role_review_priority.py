"""Role-category ordering cannot become a candidate match score."""
import unittest
from app.role_review_priority import classify_title
from app.nationwide_qualification_review import build
from tests.test_nationwide_qualification_review import job

class RoleReviewPriorityTests(unittest.TestCase):
    def test_direct_operations_ahead_of_specialist(self):
        titles=['IT Manager','Service Delivery Manager','Lead Systems Administrator (NTD)',
                'Directory Services, Service Owner','Director of IT Operations']
        self.assertTrue(all(classify_title(t)[0]==0 for t in titles))
        specialist=['Director, IT SOX','Senior Manager, Infrastructure Asset Accounting',
                    'Engineering Manager, Data Infrastructure',
                    'Manager, IT Development (Custom Applications & ERPs)',
                    'Machine Learning Infrastructure Engineer',
                    'Finance Systems Engineer']
        self.assertTrue(all(classify_title(t)[0]==4 for t in specialist))
    def test_operations_before_high_salary_specialization(self):
        jobs=[job(id=1,title='Director, IT SOX',location='San Francisco, CA',salary_min=250000),
              job(id=2,title='IT Manager',location='Remote, USA',salary_min=None)]
        result=build(jobs,profile='Azure Active Directory')
        self.assertEqual([x['job_id'] for x in result['jobs']],[2,1])
        self.assertFalse(any(x['application_authorized'] for x in result['jobs']))
    def test_locality_breaks_ties_but_not_role_priority(self):
        jobs=[job(id=1,title='IT Manager',location='Remote, USA'),
              job(id=2,title='IT Manager',location='Charleston, SC'),
              job(id=3,title='Director IT SOX',location='Charleston, SC')]
        self.assertEqual([x['job_id'] for x in build(jobs)['jobs']],[2,1,3])

if __name__=='__main__':unittest.main()
