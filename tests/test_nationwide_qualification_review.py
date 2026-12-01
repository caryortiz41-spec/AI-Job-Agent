"""Nationwide triage is read-only and never asserts qualification or salary eligibility."""
import unittest
from types import SimpleNamespace
from app.nationwide_qualification_review import build, salary_review, tier

def job(**changes):
    d=dict(id=1,title='IT Infrastructure Manager',company='Example',location='Charleston, SC',
           source='test',url='https://example.com/job',category='IT Management',match_score=None,
           salary_min=None,salary_max=None,description='Required Qualifications: 5+ years of IT experience.',
           dismissed_at=None,status='New')
    d.update(changes)
    return SimpleNamespace(**d)

class ReviewTests(unittest.TestCase):
    def test_salary_unknown_and_ranges_are_not_approval(self):
        self.assertEqual(salary_review(job()),'salary_not_disclosed')
        self.assertEqual(salary_review(job(salary_min=70000)),'stated_floor_meets_minimum_verify_basis')
        self.assertEqual(salary_review(job(salary_min=45000,salary_max=85000)),'range_or_basis_needs_review')
        self.assertEqual(salary_review(job(salary_max=60000)),'stated_range_below_minimum_review')
    def test_filters_dismissed_and_inactive(self):
        result=build([job(),job(id=2,dismissed_at='2026-11-01'),job(id=3,status='Applied')])
        self.assertEqual(result['active_jobs'],1)
        self.assertEqual(result['jobs'][0]['job_id'],1)
        self.assertFalse(result['jobs'][0]['application_authorized'])
        self.assertFalse(result['jobs'][0]['qualifications_verified'])
        self.assertFalse(result['match_scores_modified'])
        self.assertFalse(result['employer_submissions'])
    def test_local_leadership_before_other_and_scores_unchanged(self):
        result=build([job(id=2,title='Software Engineer',location='Boston, MA',match_score=42),
                      job(id=1,match_score=91)])
        self.assertEqual([x['job_id'] for x in result['jobs']],[1,2])
        self.assertEqual(result['jobs'][0]['saved_match_score'],91)
        self.assertEqual(result['jobs'][1]['saved_match_score'],42)
    def test_title_order_is_not_match_score(self):
        self.assertEqual(tier('Director of IT Operations')[0],0)
        self.assertEqual(tier('Senior Network Engineer')[0],1)
        self.assertEqual(tier('Warehouse Selector')[0],4)

if __name__=='__main__':unittest.main()
