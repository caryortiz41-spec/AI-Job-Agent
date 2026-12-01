"""Do not let embedded images hide actual job requirements in the model context."""
import unittest
from app.ai_matcher import job_description_for_model

class JobDescriptionCleanupTests(unittest.TestCase):
    def test_image_base64_removed_but_later_requirements_retained(self):
        source='Lead IT systems. [data:image/png;base64,'+('A'*40000)+'] Requirements: manage infrastructure teams.'
        cleaned=job_description_for_model(source)
        self.assertLess(len(cleaned),1000)
        self.assertIn('Lead IT systems.',cleaned)
        self.assertIn('Requirements: manage infrastructure teams.',cleaned)
        self.assertNotIn('A'*500,cleaned)

    def test_normal_text_unmodified_and_bounded(self):
        self.assertEqual(job_description_for_model('Cloud infrastructure manager'),'Cloud infrastructure manager')
        self.assertEqual(len(job_description_for_model('x'*20000)),9000)

    def test_nonimage_data_not_silently_removed(self):
        source='Required skill: network operations '+('B'*510)
        self.assertEqual(job_description_for_model(source),source)

    def test_bad_input_rejected(self):
        with self.assertRaises(ValueError):job_description_for_model(None)

if __name__=='__main__':unittest.main()
