"""Deterministic Disney evidence inventory; no inferred qualification passes."""
import unittest
from app.disney_requirement_matrix import matrix,ITEMS
from app.ai_matcher import RESUME_PATH

class RequirementMatrixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile=RESUME_PATH.read_text(encoding='utf8')

    def test_missing_job_patterns_fail_closed(self):
        result=matrix('A different posting.',self.profile)
        self.assertEqual(len(result['rows']),len(ITEMS))
        self.assertFalse(any(r['posting_phrase_found'] for r in result['rows']))
        self.assertEqual(result['literal_evidence_topic_count'],0)
        self.assertFalse(result['qualification_verified'])
        self.assertFalse(result['posting_currently_verified'])
        self.assertFalse(result['application_authorized'])

    def test_exact_profile_facts_are_extractive_not_attestations(self):
        text='PowerShell, SCCM, or Jamf for device management. Windows and macOS.'
        result=matrix(text,self.profile)
        mapped={r['requirement_id']:r for r in result['rows']}
        self.assertTrue(mapped['device_management_alternatives']['posting_phrase_found'])
        self.assertEqual(mapped['device_management_alternatives']['status'],'literal_evidence_for_manual_review')
        self.assertIn('not hands-on',str(mapped['device_management_alternatives']['profile_evidence']))
        self.assertFalse(mapped['device_management_alternatives'].get('requirement_met',False))
        self.assertTrue(mapped['windows_macos']['posting_phrase_found'])
        self.assertFalse(result['qualification_verified'])

    def test_working_conditions_not_claimed_as_existing_experience(self):
        content='Late night/weekend shifts as needed. broadcast / media engineering workflows.'
        rows=matrix(content,self.profile)['rows']
        found={x['requirement_id']:x for x in rows}
        self.assertEqual(found['schedule']['status'],'unresolved_without_documented_evidence')
        self.assertEqual(found['broadcast_environment']['status'],'unresolved_without_documented_evidence')

    def test_missing_profile_fact_aborts_instead_of_fabricating(self):
        with self.assertRaises(ValueError):matrix('PowerShell, SCCM, or Jamf for device management',
                                                  self.profile.replace('Familiarity with Jamf; not hands-on experience.', ''))

if __name__=='__main__':unittest.main()
