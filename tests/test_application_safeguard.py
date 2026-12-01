import unittest
from app.application_eligibility import evaluate_job


class ApplicationSafeguardTests(unittest.TestCase):
    def setUp(self):
        self.job = {
            "status": "New",
            "category": "IT Management",
            "match_score": 95,
            "location": "Remote - United States",
            "salary_min": 120000,
            "salary_max": 150000,
        }
        self.rules = {
            "minimum_match_score": 70,
            "minimum_annual_salary": 70000,
            "approved_categories": ["IT Management"],
        }

    def test_no_approval_blocks_application(self):
        outcome, _ = evaluate_job(self.job, self.rules)
        self.assertNotEqual(outcome, "auto_apply")

    def test_explicit_approval_still_requires_verification(self):
        outcome, reason = evaluate_job(
            self.job, self.rules, approval="approved"
        )
        self.assertEqual(outcome, "needs_approval")
        self.assertIn("verified match", reason.lower())

    def test_rejection_blocks_application(self):
        outcome, _ = evaluate_job(
            self.job, self.rules, approval="rejected"
        )
        self.assertEqual(outcome, "skip")

    def test_verified_approved_job_requires_enabled_standing_policy(self):
        result,reason=evaluate_job(self.job,self.rules,approval='approved',verified_match=True)
        self.assertEqual(result,'needs_approval')
        self.assertIn('disabled',reason.lower())
        enabled=dict(self.rules,automatic_submission_enabled=True)
        result,reason=evaluate_job(self.job,enabled,approval='approved',verified_match=True)
        self.assertEqual(result,'auto_apply')
        self.assertEqual(reason,'Meets configured eligibility requirements')
    def test_unreviewed_category_cannot_auto_apply_even_if_match_verified(self):
        enabled=dict(self.rules,automatic_submission_enabled=True)
        unreviewed=dict(self.job,category='Needs Review')
        outcome,_=evaluate_job(unreviewed,enabled,approval='approved',verified_match=True)
        self.assertEqual(outcome,'skip')
        healthcare=dict(self.job,category='Healthcare IT')
        approved=dict(enabled,approved_categories=['IT Management','Healthcare IT'])
        outcome,_=evaluate_job(healthcare,approved,approval='approved',verified_match=True)
        self.assertEqual(outcome,'auto_apply')
    def test_salary_and_location_gates_survive_verified_approval(self):
        enabled=dict(self.rules,automatic_submission_enabled=True)
        unknown=dict(self.job,salary_min=None,salary_max=None)
        outcome,_=evaluate_job(unknown,enabled,approval='approved',verified_match=True)
        self.assertEqual(outcome,'needs_approval')
        low=dict(self.job,salary_min=10000,salary_max=50000)
        outcome,_=evaluate_job(low,enabled,approval='approved',verified_match=True)
        self.assertEqual(outcome,'skip')
        below=dict(self.job,match_score=60)
        outcome,_=evaluate_job(below,enabled,approval='approved',verified_match=True)
        self.assertEqual(outcome,'skip')
    def test_objectively_ineligible_jobs_are_skipped_before_approval(self):
        low=dict(self.job,match_score=30)
        outcome,_=evaluate_job(low,self.rules)
        self.assertEqual(outcome,'skip')
        inactive=dict(self.job,status='Rejected')
        outcome,_=evaluate_job(inactive,self.rules)
        self.assertEqual(outcome,'skip')
        dismissed=dict(self.job,dismissed_at='2026-11-18')
        outcome,_=evaluate_job(dismissed,self.rules)
        self.assertEqual(outcome,'skip')
    def test_unverified_high_score_cannot_auto_apply(self):
        for score in (None, 70, 90, 100):
            with self.subTest(score=score):
                job = dict(self.job, match_score=score)
                outcome, _ = evaluate_job(
                    job, self.rules, approval="approved"
                )
                self.assertNotEqual(outcome, "auto_apply")


if __name__ == "__main__":
    unittest.main()
