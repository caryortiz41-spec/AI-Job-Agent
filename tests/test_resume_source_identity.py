"""Candidate identity comes only from the original resume header."""
import unittest
from pathlib import Path
from app.resume_source import parse_profile

ROOT=Path(__file__).resolve().parents[1]

class ResumeSourceIdentityTests(unittest.TestCase):
    def test_existing_profile_preserves_name(self):
        profile=(ROOT/'data/master_career_profile.md').read_text()
        source=parse_profile(profile)
        heading=profile.split('## Original General Resume',1)[1].strip().splitlines()[0].strip()
        self.assertEqual(source['name'],heading)
    def test_replace_name_in_source_not_code(self):
        profile=(ROOT/'data/master_career_profile.md').read_text()
        name=profile.split('## Original General Resume',1)[1].strip().splitlines()[0].strip()
        before, original=profile.split('## Original General Resume',1)
        replaced=before+'## Original General Resume'+original.replace(name,'TEST PERSON',1)
        self.assertEqual(parse_profile(replaced)['name'],'TEST PERSON')
    def test_absent_resume_identity_blocks(self):
        profile=(ROOT/'data/master_career_profile.md').read_text()
        name=profile.split('## Original General Resume',1)[1].strip().splitlines()[0].strip()
        with self.assertRaisesRegex(ValueError,'missing identity'):
            parse_profile(profile.split('## Original General Resume',1)[0]+'## Original General Resume'+profile.split('## Original General Resume',1)[1].replace(name,'not an uppercase name',1))

if __name__=='__main__':unittest.main()
