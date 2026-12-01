"""Disney-specific resume draft must contain only extracted source facts."""
import unittest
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
    def test_different_job_cannot_use_curated_selection(self):
        with self.assertRaises(ValueError):render(RESUME_PATH.read_text(encoding='utf-8'),job_id=444)
    def test_source_fact_scope_must_match_role(self):
        profile=RESUME_PATH.read_text(encoding='utf-8')
        with patch('app.disney_resume_draft.ROLE_FACTS',{'R01':('F005',)}):
            with self.assertRaises(ValueError):render(profile)

if __name__=='__main__': unittest.main()
