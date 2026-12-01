"""Pilot triage remains read-only, conservative, and free of personal values."""
import unittest
from app.pilot_triage import evaluate


class PilotTriageTests(unittest.TestCase):
    def test_missing_data_fails_closed(self):
        for value in (None, {}, {'rows': 'bad'}, {'rows': [None, {'job_id': -1}]}):
            with self.subTest(value=value):
                result = evaluate(value)
                self.assertEqual(result['posting_count'], 0)
                self.assertTrue(result['all_submissions_locked'])

    def test_incomplete_eligibility_and_form_have_actionable_blocks(self):
        result = evaluate({'rows': [
            {'job_id': 72, 'preliminary_score': 92.0,
             'preliminary_screen_passed': False,
             'preliminary_screen_reasons': ['Salary floor not independently established'],
             'form_reason': 'CAPTCHA_OR_AUTHENTICATION', 'form_supported': False,
             'qualification_verified': False,
             'company': 'Do not expose company', 'title': 'Do not expose title',
             'posting_url': 'https://private.example.invalid/path',
             'applicant_email': 'private-address@' + 'not-example.invalid'},
        ]})
        self.assertEqual(result['posting_count'], 1)
        row = result['posting_actions'][0]
        self.assertFalse(row['live_submission_authorized'])
        self.assertIn('Verify the listed salary', ' '.join(row['action_required']))
        self.assertIn('CAPTCHA_OR_AUTHENTICATION', result['form_issue_counts'])
        self.assertNotIn('private-address', str(result))
        self.assertNotIn('Do not expose', str(result))

    def test_even_compatible_form_requires_review(self):
        result = evaluate({'rows': [{'job_id': 15, 'preliminary_score': 99,
            'preliminary_screen_passed': True, 'qualification_verified': True,
            'form_supported': True}]})
        self.assertFalse(result['posting_actions'][0]['live_submission_authorized'])
        self.assertTrue(any('explicit pilot authorization' in s for s in result['posting_actions'][0]['action_required']))

    def test_malformed_ids_do_not_pass(self):
        self.assertEqual(evaluate({'rows': [{'job_id': True}, {'job_id': '72'}, {'job_id': 0} ]})['posting_count'], 0)

if __name__ == '__main__': unittest.main()
