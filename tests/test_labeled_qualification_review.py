import unittest
from app.labeled_qualification_review import labeled_qualifications

class LabeledReviewTests(unittest.TestCase):
    def test_required_and_preferred_remain_separate(self):
        text=('Education Required: Bachelor degree. Education Preferred: Master degree. '
              'Experience Required: 6+ years in security. Experience Preferred: 8+ years in security. '
              'Licenses/Certifications Required: CCNP or equivalent. '
              'Licenses/Certifications Preferred: CISSP.')
        x=labeled_qualifications(text)
        self.assertEqual(len(x),6)
        self.assertEqual(sum('Preferred only' in a['status'] for a in x),3)
        self.assertEqual(sum('Required in posting' in a['status'] for a in x),3)
        self.assertNotIn('Master',x[0]['posting_quote'])
    def test_no_label_does_not_infer(self):
        self.assertEqual(labeled_qualifications('Certifications preferred. 5+ years experience.'),[])
        self.assertEqual(labeled_qualifications(None),[])

if __name__=='__main__':unittest.main()
