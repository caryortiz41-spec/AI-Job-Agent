"""Expanded mandatory clauses and source-exact candidate evidence; never approval."""
import unittest
from types import SimpleNamespace
from app.qualification_review_brief import explicit_requirements,potential_evidence,brief

POSTING="""Required Qualifications:
PMP certification required.
At least 5 years of project management experience.
Bachelor's Degree required.
Preferred Qualifications: Master's degree preferred. AWS desired.
"""
PROFILE="""## IT Experience
- Coordinated cross-functional projects and managed enterprise IT infrastructure migrations, deployments, and operations.
- Certified ScrumMaster issued April 2023, expired April 2025. Never represent as active.
- Completed Project Management Fundamentals training, not PMP certification.
"""

class QualificationEvidenceExtensionTests(unittest.TestCase):
    def test_alternate_required_clauses_exclude_preferred(self):
        rows=explicit_requirements(POSTING)
        self.assertEqual(len(rows),3)
        self.assertEqual({r['category'] for r in rows},
            {'Required certification','Required experience','Required education'})
        self.assertNotIn('Master',str(rows))
        self.assertNotIn('AWS',str(rows))

    def test_no_required_heading_no_guessed_requirements(self):
        self.assertEqual(explicit_requirements('Bachelor degree preferred, five years of experience desired.'),[])
        self.assertEqual(explicit_requirements('Minimum Requirements: PMP certification preferred.'),[])

    def test_excerpts_are_exact_and_do_not_confer_pmp_or_degree(self):
        job=SimpleNamespace(id=12,title='Project Manager',company='Example',location='SC',
            url='https://example.org/posting',description=POSTING,salary_min=None,
            salary_max=None,match_score=None)
        b=brief(job,profile=PROFILE)
        self.assertEqual(b['status'],'MANUAL_QUALIFICATION_REVIEW')
        self.assertIsNone(b['saved_match_score'])
        for requirement in b['requirements']:
            if requirement['category'] in ('Required certification','Required education'):
                self.assertEqual(requirement['potential_profile_evidence'],[])
            else:
                evidence=requirement['potential_profile_evidence']
                self.assertTrue(evidence)
                self.assertTrue(all(x['exact_profile_excerpt'] in PROFILE for x in evidence))
                self.assertTrue(all('manual verification' in x['interpretation'].lower() for x in evidence))
            self.assertEqual(requirement['evidence_status'],'Not independently verified')

if __name__=='__main__':unittest.main()
