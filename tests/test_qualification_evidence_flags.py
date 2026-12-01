import unittest
from app.qualification_evidence_flags import flags

class FlagTests(unittest.TestCase):
    def test_required_pmp_prompts_only(self):
        x=flags([{'category':'Required certification','posting_quote':'PMP certification (required)'}],[])
        self.assertEqual(len(x),1)
        self.assertEqual(x[0]['type'],'credential_verification')
        self.assertEqual(x[0]['named_credential_examples'],['PMP'])
        self.assertNotIn('missing',x[0]['status'].lower())
    def test_preferred_not_required(self):
        x=flags([], [{'label':'Licenses/Certifications Preferred','posting_quote':'CISSP preferred'}])
        self.assertEqual(x,[])
    def test_examples_are_not_individual_requirements(self):
        x=flags([], [{'label':'Licenses/Certifications Required','posting_quote':'Professional industry certifications such as CCNP, CCIE'}])
        self.assertEqual(len(x),1)
        self.assertIn('alternatives',x[0]['status'])
    def test_degree_alternatives_not_rejected(self):
        x=flags([], [{'label':'Education Required','posting_quote':'Bachelor degree; related experience in lieu accepted'}])
        self.assertEqual(x[0]['type'],'education_verification')
        self.assertIn('equivalent experience',x[0]['status'])

if __name__=='__main__':unittest.main()
