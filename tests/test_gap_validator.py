"""Regression tests for AI Job Agent gap validation."""

import unittest

from app.gap_validator import (
    validate_gap_structure,
    check_explicit_skill_contradictions,
)


class GapValidatorTests(unittest.TestCase):

    PROFILE = """
    Extensive PowerShell scripting and automation experience.
    Microsoft 365 administration and support.
    SQL Server Management Studio (SSMS) experience.
    """

    def check_gap(self, gap, expected):
        result = check_explicit_skill_contradictions(
            {"gaps": ["[UNVERIFIED] " + gap]},
            self.PROFILE,
        )
        self.assertEqual(
            result["contradictions"] > 0,
            expected,
        )

    def test_powershell_experience(self):
        self.check_gap(
            "No PowerShell experience is documented.", True
        )

    def test_powershell_dsc(self):
        self.check_gap(
            "No PowerShell Desired State Configuration "
            "(DSC) experience is documented.", False
        )

    def test_microsoft_365_experience(self):
        self.check_gap(
            "Microsoft 365 experience is not documented.", True
        )

    def test_microsoft_365_certification(self):
        self.check_gap(
            "No Microsoft 365 Certified: Administrator "
            "Expert certification is documented.", False
        )

    def test_documented_skill_in_explanatory_sentence_is_not_missing_claim(self):
        self.check_gap(
            "Experience with Okta or Slack is not documented in profile. "
            "Profile mentions Microsoft 365 and Intune, but not those products.", False
        )

    def test_skill_in_same_missing_claim_still_rejected(self):
        self.check_gap(
            "Experience with SharePoint, Confluence, or Microsoft 365 is not documented. "
            "Some other systems may be relevant.", True
        )

    def test_ssms_experience(self):
        self.check_gap(
            "SSMS experience is not documented.", True
        )

    def test_sql_always_on(self):
        self.check_gap(
            "No experience managing SQL Server Always On "
            "availability groups using SSMS is documented.",
            False,
        )

    def test_valid_gap_structure(self):
        result = validate_gap_structure({
            "gaps": [
                "[UNVERIFIED] Kubernetes administration "
                "is not documented."
            ]
        })
        self.assertTrue(result["passed"])

    def test_invalid_gap_structure(self):
        result = validate_gap_structure({
            "gaps": ["Kubernetes administration is missing."]
        })
        self.assertFalse(result["passed"])


if __name__ == "__main__":
    unittest.main()
