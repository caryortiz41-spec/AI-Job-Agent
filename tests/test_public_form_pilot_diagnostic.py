"""Public form diagnostic cannot authorize or submit applications."""
import unittest
from types import SimpleNamespace
from app.public_form_pilot_diagnostic import build,simplify

class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.job=SimpleNamespace(id=101,company='Example',title='IT Manager',url='https://job-boards.greenhouse.io/example/jobs/123')
    def test_extracts_structure_without_candidate_values(self):
        result=build([self.job],lambda url:{
            'platform':'Greenhouse','reliable_form':True,'required_information':['email','resume'],
            'resume_controls':1,'submission_controls':1,'blocked_requests':2,
            'blocked_reasons':['CROSS_ORIGIN_RESOURCE_BLOCKED'],'partial':True})
        self.assertEqual(len(result['jobs']),1)
        self.assertTrue(result['jobs'][0]['manual_review_needed'])
        self.assertFalse(result['jobs'][0]['candidate_data_loaded'])
        self.assertFalse(result['submissions_attempted'])
        self.assertFalse(result['jobs'][0]['submission_attempted'])
        self.assertTrue(result['browser_policy_unchanged'])
        self.assertNotIn('password',str(result))
    def test_unidentified_form_requires_manual_review(self):
        out=simplify(self.job,{'platform':'Greenhouse','reliable_form':False})
        self.assertTrue(out['manual_review_needed'])
        self.assertEqual(out['observed_required_semantics'],[])

if __name__=='__main__':unittest.main()
