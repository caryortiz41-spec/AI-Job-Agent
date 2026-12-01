"""Read-only React Greenhouse inspection must never authorize submission."""
import unittest
from app.greenhouse_js_readiness import assess

class GreenhouseReactReadinessTests(unittest.TestCase):
    def fields(self):
        return [
          {'id':'first_name','label':'First Name*','type':'text','visible':True,'required':True},
          {'id':'last_name','label':'Last Name*','type':'text','visible':True,'required':True},
          {'id':'email','label':'Email*','type':'email','visible':True,'required':True},
          {'id':'phone','label':'Phone','type':'tel','visible':True,'required':False},
          {'id':'country','label':'Country','type':'text','visible':True,'required':False,'autocomplete':'tel'},
          {'id':'iti-0__search-input','label':'Search','type':'search','visible':True,'required':False,'autocomplete':'tel'},
          {'id':'resume','label':'Resume','type':'file','visible':True,'required':False},
          {'id':'gender','label':'Gender','type':'text','visible':True,'required':False},
          {'id':'question_45','label':'LinkedIn Profile','type':'text','visible':True,'required':False}]
    def test_hydrated_fields_map_with_sensitive_and_phone_guards(self):
        result=assess(self.fields(),submit_count=1,blocked_writes=1)
        self.assertIn('country',result['mapped_fields'])
        self.assertIn('phone',result['mapped_fields'])
        self.assertIn('linkedin',result['mapped_fields'])
        self.assertIn('gender',result['sensitive_declaration_ids'])
        self.assertIn('email',result['required_field_keys'])
        self.assertNotIn('search',result['mapped_fields'])
        self.assertFalse(result['submission_supported'])
        self.assertEqual(result['background_post_blocked'],1)
    def test_missing_required_field_never_passes(self):
        fields=[f for f in self.fields() if f['id']!='email']
        result=assess(fields,submit_count=1,blocked_writes=0)
        self.assertIn('Not all expected contact/resume fields mapped',result['issues'])
        self.assertFalse(result['submission_supported'])
    def test_unmapped_required_field_is_a_blocker(self):
        fields=self.fields()+[{'id':'custom','label':'Unmapped input','type':'text','visible':True,'required':True}]
        result=assess(fields,submit_count=1,blocked_writes=0)
        self.assertIn('Unmapped required field',result['issues'])
        self.assertFalse(result['submission_supported'])
    def test_ambiguous_submit_is_a_blocker(self):
        result=assess(self.fields(),submit_count=2,blocked_writes=0)
        self.assertIn('Ambiguous or absent submit control',result['issues'])
        self.assertFalse(result['submission_supported'])
if __name__=='__main__':unittest.main()
