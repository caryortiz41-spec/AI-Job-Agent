"""ORNL technical role title mapping; never equate solutions engineering with sales."""
import unittest
from app.job_classifier import classify

class ORNLRoleClassificationTests(unittest.TestCase):
    def test_systems_architect_engineer_is_infrastructure(self):
        self.assertEqual(classify('Senior Systems Architect/Engineer','enterprise datacenter'),'Infrastructure & Systems')
    def test_m365_solutions_engineer_is_enterprise_it(self):
        self.assertEqual(classify('Senior Microsoft 365 Solutions Engineer (Hybrid)','Power Platform SharePoint Exchange Online'),
                         'Enterprise Applications')
    def test_sales_solutions_engineer_remains_sales(self):
        self.assertEqual(classify('Solutions Engineer, Enterprise Sales','quota carrying pre-sales'),
                         'Technology Sales & Solutions')
    def test_network_architect_is_infrastructure(self):
        self.assertEqual(classify('Senior Network Architect','TCP/IP routing switching'), 'Infrastructure & Systems')
if __name__=='__main__':unittest.main()
