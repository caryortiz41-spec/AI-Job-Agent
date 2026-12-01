import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from app import main


class Phase3ADashboardTests(unittest.TestCase):
    def test_application_readiness_section_uses_existing_applications_page(self):
        with TestClient(main.app) as client:
            response=client.get('/automatic-applications')
        self.assertEqual(response.status_code,200)
        self.assertIn('Application Readiness',response.text)
        self.assertIn('Technical compatibility',response.text)
        self.assertIn('Career match',response.text)
        self.assertIn('no personal information is sent to employers',response.text)
        self.assertIn('Readiness is not submission',response.text)

    def test_weekly_report_page_has_delivery_status_and_retry_surface(self):
        with TestClient(main.app) as client:
            response=client.get('/weekly-reports')
        self.assertEqual(response.status_code,200)
        self.assertIn('Attorney report email delivery',response.text)
        # Either real recorded deliveries or an empty ledger are valid.
        self.assertTrue('No weekly email delivery attempts recorded' in response.text
                        or 'Last successful SMTP acceptance:' in response.text
                        or 'No successful weekly attorney-report email delivery is recorded.' in response.text)
        self.assertIn('Retry Delivery',(Path(__file__).resolve().parents[1]/'app/templates/weekly_reports.html').read_text())
        self.assertIn('href="/weekly-reports/master.xlsx"',response.text)
        self.assertIn('Download Master Spreadsheet',response.text)

    def test_external_history_confirmation_requires_same_origin(self):
        with TestClient(main.app) as client:
            response=client.post('/automatic-applications/readiness/1/external-history',data={'decision':'confirmed_not_submitted','confirmation':'confirmed'},headers={'Origin':'https://untrusted.example'})
        self.assertEqual(response.status_code,403)

