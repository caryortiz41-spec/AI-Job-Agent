"""Disney-specific resume draft must contain only extracted source facts."""
import unittest
import hashlib
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
from app.disney_resume_draft import render
from app.ai_matcher import RESUME_PATH
from app.resume_source import parse_profile

class DisneyDraftTests(unittest.TestCase):
    def test_professional_bullets_are_exact_source_facts(self):
        profile=RESUME_PATH.read_text(encoding='utf-8')
        content,audit=render(profile)
        facts=parse_profile(profile)['facts']
        for key in audit['source_fact_ids']:
            if key in ('F117','F134'):
                continue # LinkedIn and summary are source-extracted into distinct header fields.
            self.assertIn('- '+facts[key]['text'],content)
        self.assertFalse(audit['application_authorized'])
        self.assertFalse(audit['resume_approved'])
        self.assertIn('not hands-on',content)
        self.assertNotIn('Jamf administrator',content)
        self.assertNotIn('Qualifications Requiring Review',content)
        self.assertIn('Production/broadcast', ' '.join(audit['review_notes']))
    def test_contact_only_from_current_authorized_profile_bound_answer(self):
        profile=RESUME_PATH.read_text(encoding='utf-8')
        digest=hashlib.sha256(profile.encode()).hexdigest()
        email='sample-contact'+'@example.invalid'
        phone='-'.join(('202','555','0109'))
        values={'email':{'value':email,'profile_sha256':digest,'authorized':True},
                'phone':{'value':phone,'profile_sha256':digest,'authorized':True}}
        text,audit=render(profile,authorized_answers=values)
        self.assertIn(email,text)
        self.assertIn(phone,text)
        self.assertEqual(audit['contact_keys_inserted'],['email','phone'])
        self.assertNotIn(email,str(audit))
        self.assertNotIn(phone,str(audit))
        values['email']['profile_sha256']='0'*64
        values['phone']['authorized']=False
        text,audit=render(profile,authorized_answers=values)
        self.assertNotIn(email,text)
        self.assertNotIn(phone,text)
        self.assertEqual(audit['contact_keys_inserted'],[])

    def test_different_job_cannot_use_curated_selection(self):
        with self.assertRaises(ValueError):render(RESUME_PATH.read_text(encoding='utf-8'),job_id=444)
    def test_source_fact_scope_must_match_role(self):
        profile=RESUME_PATH.read_text(encoding='utf-8')
        with patch('app.disney_resume_draft.ROLE_FACTS',{'R01':('F005',)}):
            with self.assertRaises(ValueError):render(profile)

if __name__=='__main__': unittest.main()
