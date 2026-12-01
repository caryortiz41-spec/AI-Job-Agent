import copy
import unittest
from unittest.mock import patch

from app.verification_assessment import assess_verification


class VerificationAssessmentTests(unittest.TestCase):
    job = "Python programming experience is required."
    profile = "Developed Python applications for five years."

    def requirements(self):
        return [{
            "id": "R1", "description": "Python programming experience",
            "category": "required", "job_evidence": self.job,
            "classification": "direct", "career_evidence": self.profile,
            "evidence_review": {"status": "supported"},
        }]

    def assess(self, requirements=None):
        return assess_verification(
            self.requirements() if requirements is None else requirements,
            self.job, self.profile,
        )

    def assert_safe(self, result, status):
        self.assertEqual(result["status"], status)
        self.assertIs(result["approved"], False)
        self.assertIn("No independently attested semantic review.", result["blockers"])
        self.assertIn("No independently attested completeness.", result["blockers"])

    def test_valid_quotations_still_require_review_and_do_not_mutate(self):
        requirements = self.requirements()
        original = copy.deepcopy(requirements)
        result = self.assess(requirements)
        self.assert_safe(result, "MANUAL_REVIEW_REQUIRED")
        self.assertEqual(result["provisional_score"], 100)
        self.assertEqual(requirements, original)

    def test_self_reported_attestations_cannot_authorize(self):
        requirements = self.requirements()
        requirements[0].update(independently_verified=True, completeness=True,
                               semantic_review=True, approved=True)
        self.assert_safe(self.assess(requirements), "MANUAL_REVIEW_REQUIRED")

    def test_compound_requirements_are_blocked(self):
        for text in ("Python and Java experience", "Python or Java experience",
                     "Python/Java experience", "Python & Java experience"):
            with self.subTest(text=text):
                requirements = self.requirements()
                requirements[0]["description"] = text
                result = self.assess(requirements)
                self.assert_safe(result, "BLOCKED")
                self.assertTrue(any("ambiguous compound" in b for b in result["blockers"]))

    def test_missing_or_fabricated_evidence_is_blocked(self):
        for field, value in (("career_evidence", ""),
                             ("job_evidence", "Fabricated job evidence quotation"),
                             ("career_evidence", "Fabricated career evidence quotation"),
                             ("evidence_review", None)):
            with self.subTest(field=field, value=value):
                requirements = self.requirements()
                requirements[0][field] = value
                self.assert_safe(self.assess(requirements), "BLOCKED")

    def test_not_documented_is_explicit_missing_evidence(self):
        requirements = self.requirements()
        requirements[0].update(classification="not_documented", career_evidence="",
                               evidence_review={"status": "unverified"})
        result = self.assess(requirements)
        self.assert_safe(result, "BLOCKED")
        self.assertEqual(result["provisional_score"], 0)
        self.assertIn("Requirement 1: missing career evidence.", result["blockers"])

    def test_malformed_inputs_fail_closed(self):
        cases = [None, {}, [], [None], ["invalid"]]
        for field in ("id", "classification", "category"):
            requirements = self.requirements()
            requirements[0][field] = []
            cases.append(requirements)
        for requirements in cases:
            with self.subTest(requirements=requirements):
                result = assess_verification(requirements, self.job, self.profile)
                self.assert_safe(result, "BLOCKED")
                self.assertIsNone(result["provisional_score"])
        for job, profile in ((None, self.profile), (self.job, {}), ("", "")):
            self.assert_safe(assess_verification(self.requirements(), job, profile), "BLOCKED")

    def test_checkpoint_failure_and_malformed_scores_fail_closed(self):
        target = "app.verification_assessment.evaluate_scoring_checkpoint"
        with patch(target, side_effect=RuntimeError("failure")):
            self.assert_safe(self.assess(), "BLOCKED")
        for score in (True, "100", float("nan"), float("inf"), -1, 101):
            with self.subTest(score=score), patch(
                target, return_value={"approved": True, "provisional_score": score, "errors": []}
            ):
                result = self.assess()
                self.assert_safe(result, "BLOCKED")
                self.assertIsNone(result["provisional_score"])

    def test_checkpoint_approval_is_never_propagated(self):
        with patch("app.verification_assessment.evaluate_scoring_checkpoint",
                   return_value={"approved": True, "provisional_score": 50, "errors": []}):
            self.assert_safe(self.assess(), "MANUAL_REVIEW_REQUIRED")


if __name__ == "__main__":
    unittest.main()
