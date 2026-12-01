import unittest
from app.experience_overlap_review import overlap

class OverlapTests(unittest.TestCase):
    def test_shared_terms_only(self):
        result=overlap('Lead Active Directory, Azure and VMware migration.',
                       'Administered Active Directory and Azure, with no other listed products.')
        self.assertIn('Active Directory',result)
        self.assertIn('Azure',result)
        self.assertNotIn('VMware',result)
    def test_no_fabricated_evidence(self):
        self.assertEqual(overlap('Required PMP certification.','PowerShell and Windows Server.'),[])
        self.assertEqual(overlap(None,'profile'),[])
    def test_different_terms_not_assumed_equivalent(self):
        self.assertEqual(overlap('SOC 2 auditor and cloud governance','Experienced IT leader'),[])

if __name__=='__main__':unittest.main()
