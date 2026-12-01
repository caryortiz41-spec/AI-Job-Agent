
import unittest
from app.salary_extraction import extract_annual_usd_range,published_salary_clue


class SalaryExtractionTests(unittest.TestCase):
    def test_annual_salary(self):
        self.assertEqual(
            extract_annual_usd_range(
                "Annual base salary: $100,000 - $150,000 per year"
            ),
            (100000, 150000),
        )

    def test_k_notation(self):
        self.assertEqual(
            extract_annual_usd_range(
                "Annual salary range: $90k - $130k"
            ),
            (90000, 130000),
        )

    def test_hourly_rejected(self):
        self.assertEqual(
            extract_annual_usd_range(
                "Hourly pay range: $35 - $50 per hour"
            ),
            (None, None),
        )

    def test_monthly_rejected(self):
        self.assertEqual(
            extract_annual_usd_range(
                "Monthly salary: $5,000 - $7,000 per month"
            ),
            (None, None),
        )

    def test_no_salary_rejected(self):
        self.assertEqual(
            extract_annual_usd_range(
                "Competitive compensation and great benefits."
            ),
            (None, None),
        )

    def test_published_pay_range_is_not_auto_annual(self):
        clause='For this role, the estimated base salary range is between $218,000 - $256,000.'
        clue=published_salary_clue(clause)
        self.assertEqual((clue['low'],clue['high']),(218000,256000))
        self.assertFalse(clue['period_confirmed'])
        self.assertEqual(extract_annual_usd_range(clause),(None,None))
    def test_unrelated_yearly_audit_is_not_salary_frequency(self):
        clue=published_salary_clue('We conduct a yearly pay equity audit. For this role, the estimated base salary range is between $218,000 - $256,000.')
        self.assertFalse(clue['period_confirmed'])
    def test_salary_clue_explicit_same_clause_annual(self):
        clue=published_salary_clue('Annual base salary range for this role: $117,000 — $161,000 USD')
        self.assertTrue(clue['period_confirmed'])
    def test_hourly_and_donations_not_treated_as_salary(self):
        self.assertIsNone(published_salary_clue('Hourly pay range: $35 - $50 per hour'))
        self.assertIsNone(published_salary_clue('Company matches financial donations from $1,000 - $2,000 per employee'))
    def test_job_page_only_shows_quote_without_changing_stored_salary(self):
        from fastapi.testclient import TestClient
        from app.main import app
        with TestClient(app) as client:
            page=client.get('/jobs/346')
            self.assertEqual(page.status_code,200)
            self.assertIn('$70,000 — $145,000',page.text)
            self.assertIn('not a verified annual salary for auto-apply',page.text)
    def test_ambiguous_range_rejected(self):
        self.assertEqual(
            extract_annual_usd_range(
                "Salary range: $80,000 - $120,000"
            ),
            (None, None),
        )


if __name__ == "__main__":
    unittest.main()
