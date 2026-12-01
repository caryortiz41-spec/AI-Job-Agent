"""Clue extraction is diagnostic, never a qualification decision."""
import unittest
from app.qualification_section_review import review_clues

class ReviewClueTests(unittest.TestCase):
    def test_required_section_finds_unlabeled_experience(self):
        rows=review_clues('Responsibilities: lead teams. Required Qualifications: 6+ years of relevant industry experience. Experience with Scrum. Desired Qualifications: 10 years of software experience.')
        self.assertTrue(any('6+ years' in row['posting_quote'] for row in rows))
        self.assertFalse(any('10 years' in row['posting_quote'] for row in rows))
        self.assertTrue(all(row['status'].startswith('Possible qualification') for row in rows))

    def test_preferred_clause_not_credential(self):
        rows=review_clues('Qualifications: Bachelor degree or equivalent experience. CCNP certification preferred. Minimum of ten (10) years of experience as a Network Engineer.')
        self.assertTrue(any('Bachelor' in r['posting_quote'] for r in rows))
        self.assertTrue(any('ten (10) years' in r['posting_quote'] for r in rows))
        self.assertFalse(any(r['category']=='Certification clue' for r in rows))

    def test_flattened_heading_and_preferred_certification(self):
        text = ("Qualifications Education Bachelor's degree or equivalent technical experience. "
                "One or more industry-recognized certifications preferred, such as Cisco CCNP/CCIE. "
                "Experience Minimum of ten (10) years of experience as a Network Engineer.")
        rows = review_clues(text)
        self.assertTrue(any('ten (10) years' in r['posting_quote'] for r in rows))
        self.assertTrue(any("Bachelor's degree" in r['posting_quote'] for r in rows))
        self.assertFalse(any(r['category']=='Certification clue' for r in rows))

    def test_flattened_nintendo_and_discord_headers(self):
        for heading in ('SUMMARY OF REQUIREMENTS', 'What you have'):
            rows = review_clues(heading+' 8+ years of IT experience. Bonus points PMP certification.')
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]['category'],'Experience clue')

    def test_no_heading_does_not_guess(self):
        self.assertEqual(review_clues("Five years of IT work and bachelor's degree."), [])
        self.assertEqual(review_clues(''), [])

if __name__=='__main__': unittest.main()
