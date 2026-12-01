"""Real Chromium, synthetic DOM only: unsupported answers remain manual.

No employer site, accounts, resumes, candidate profile or network requests.
"""
import unittest
from playwright.sync_api import sync_playwright
from app.application_browser.engine import BROWSER_PATH
from app.application_browser.greenhouse_js_preflight import (
    inspect_readonly_structure,unmapped_required_summary)

FORM='''<html><body><form id="application-form" class="application--form">
  <label for="first_name">First Name</label><input id="first_name" required autocomplete="given-name">
  <label for="last_name">Last Name</label><input id="last_name" required autocomplete="family-name">
  <label for="email">Email</label><input id="email" type="email" required autocomplete="email">
  <div class="question"><input id="question_101" role="combobox" aria-required="true" type="text" aria-expanded="false">
    <div class="select-shell"><input type="text" tabindex="-1" required><button type="button">Choose</button></div>
  </div>
  <div class="question"><input id="question_102" role="combobox" aria-required="true" type="text" aria-expanded="false">
    <div class="select-shell"><input type="text" tabindex="-1" required><button type="button">Choose</button></div>
  </div>
  <label for="question_103">Written explanation</label><textarea id="question_103" required></textarea>
  <button type="submit">Apply</button>
</form></body></html>'''

class OfflineControlStructureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright=sync_playwright().start()
        cls.browser=cls.playwright.chromium.launch(headless=True,args=['--disable-background-networking'])
    @classmethod
    def tearDownClass(cls):
        cls.browser.close();cls.playwright.stop()
    def setUp(self):
        self.context=self.browser.new_context(service_workers='block',accept_downloads=False)
        self.context.set_offline(True)
        self.page=self.context.new_page()
        self.page.set_content(FORM)
        self.addCleanup(self.context.close)
    def test_manual_fields_and_widget_internals_remain_blocked(self):
        fields=inspect_readonly_structure(self.page.locator('form'))
        report=unmapped_required_summary(fields)
        self.assertEqual(report['unmapped_required_count'],5)
        self.assertEqual(report['identified_custom_selection_count'],2)
        self.assertEqual(report['identified_multiline_answer_count'],1)
        self.assertEqual(report['unmapped_required_anonymous_count'],2)
        self.assertEqual(report['unmapped_required_select_widget_internal_count'],2)
        self.assertEqual(report['unmapped_required_identified_count'],3)
        self.assertNotIn('Written explanation',str(report))
        self.assertNotIn('question_101',str(report))
        self.assertEqual(self.page.locator('form input[required],form textarea[required]').count(),6)
    def test_no_value_filled_no_dropdown_clicked_no_submission(self):
        form=self.page.locator('form')
        before=form.locator('input,textarea').evaluate_all('els=>els.map(e=>e.value)')
        inspect_readonly_structure(form)
        after=form.locator('input,textarea').evaluate_all('els=>els.map(e=>e.value)')
        self.assertEqual(before,after)
        self.assertTrue(all(value=='' for value in after))
        self.assertEqual(self.page.locator('[aria-expanded="true"]').count(),0)
        self.assertEqual(self.page.locator('button[type=submit]').count(),1)
    def test_changed_widget_layout_must_not_be_declared_safe(self):
        self.page.locator('.select-shell button').first.evaluate('(e)=>e.remove()')
        report=unmapped_required_summary(inspect_readonly_structure(self.page.locator('form')))
        self.assertEqual(report['unmapped_required_count'],5)
        self.assertEqual(report['unmapped_required_select_widget_internal_count'],1)

if __name__=='__main__':unittest.main()
