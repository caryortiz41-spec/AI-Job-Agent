"""Only flag questionable AI gaps; never alter scores or approval."""
import unittest
from app.qualification_gap_crosscheck import analyze

class QualificationGapCrosscheckTests(unittest.TestCase):
    def test_preferred_sap_called_required_is_flagged_and_profile_source_quoted(self):
        desc=('Overview. Basic Qualifications: BS or equivalent experience. '
              'At least eight years of enterprise technology work. '
              'Preferred Qualifications: Familiarity with SAP, Power BI and Dataverse.')
        reason=('Qualification gaps (unverified):\n'
                '- [UNVERIFIED] No documented experience with SAP as required in preferred qualifications.')
        profile='Career profile\n- Supported SAP logistics coordination at employer.\n'
        result=analyze(desc,reason,profile)
        self.assertEqual(result['model_gap_count'],1)
        self.assertEqual(len(result['flagged_gaps']),1)
        self.assertEqual(result['flagged_gaps'][0]['preferred_section_terms'],['SAP'])
        self.assertTrue(result['flagged_gaps'][0]['profile_evidence_lines']['SAP'])
        self.assertEqual(len(result['flagged_gaps'][0]['review_flags']),2)
        self.assertFalse(result['score_modified'])
        self.assertFalse(result['application_authorized'])
    def test_no_model_gap_does_not_imply_verified(self):
        result=analyze('Basic Qualifications: 5 years.','Summary without gaps.','SAP')
        self.assertEqual(result['flagged_gaps'],[])
        self.assertFalse(result['qualifications_verified'])
    def test_basic_requirement_not_mislabeled_preferred(self):
        desc='Basic Qualifications: Experience with PowerShell. Preferred Qualifications: SAP.'
        reason='- [UNVERIFIED] PowerShell experience required in basic qualifications.'
        profile=''
        result=analyze(desc,reason,profile)
        self.assertEqual(result['flagged_gaps'],[])
if __name__=='__main__':unittest.main()
