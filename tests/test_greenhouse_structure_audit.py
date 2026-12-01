"""Static form auditing cannot infer required fields or authorize sends."""
import unittest
from app.greenhouse_structure_audit import analyze
class AuditTests(unittest.TestCase):
    def test_greenhouse_static_form_honestly_rejects_unsafe_mapping(self):
        html=b'''<form class="application--form" id="application-form">
          <input id="first_name"><input id="last_name">
          <input id="email"><input id="resume" type="file">
          <input id="question_101"><input id="gender">
          <button type="submit">Submit</button></form>'''
        result=analyze(html)
        self.assertTrue(result['form_identified'])
        self.assertFalse(result['ready_for_unattended_submission'])
        self.assertFalse(result['js_fixture_compatible'])
        self.assertEqual(result['declared_method'],'get')
        self.assertEqual(result['employer_question_count'],1)
        self.assertEqual(result['name_missing_count'],6)
        self.assertEqual(result['sensitive_declaration_fields'],['gender'])
        self.assertEqual(result['missing_pilot_fields'],[])
        self.assertEqual(result['static_required_fields'],[])
        self.assertNotIn('question_101',str(result))
    def test_exact_linkedin_and_website_labels_map_without_exposing_prompts(self):
        html=b'''<form id="application-form">
        <label for="question_100">LinkedIn Profile</label><input id="question_100">
        <label for="question_101">Website</label><input id="question_101">
        <label for="question_102">PRIVATE CUSTOM QUESTION</label><input id="question_102">
        <input id="gender"><button type="submit">Submit</button></form>'''
        result=analyze(html)
        self.assertEqual(result['mapped_question_semantics'],['linkedin','website'])
        self.assertEqual(result['employer_question_count'],1)
        self.assertFalse(result['ready_for_unattended_submission'])
        self.assertNotIn('PRIVATE CUSTOM QUESTION',str(result))
        self.assertNotIn('question_100',str(result))
    def test_ambiguous_question_label_is_not_inferred(self):
        html=b'''<form id="application-form">
        <label for="question_1">Website</label><label for="question_1">LinkedIn Profile</label>
        <input id="question_1"><button type="submit">Submit</button></form>'''
        result=analyze(html)
        self.assertEqual(result['employer_question_count'],1)
        self.assertEqual(result['mapped_question_semantics'],[])
    def test_aria_required_and_label_hints_separate_from_native_required(self):
        html=b'''<form id="application-form">
          <label for="first_name">First Name *</label><input id="first_name" aria-required="true">
          <label for="last_name">Last Name *</label><input id="last_name" aria-required="true">
          <label for="email">Email *</label><input id="email" aria-required="true">
          <label for="phone">Phone</label><input id="phone" aria-required="false">
          <button type="submit">Submit</button></form>'''
        result=analyze(html)
        expected=['email','first_name','last_name']
        self.assertEqual(result['aria_required_hints'],expected)
        self.assertEqual(result['label_starred_hints'],expected)
        self.assertEqual(result['static_required_fields'],[])
        self.assertFalse(result['ready_for_unattended_submission'])
    def test_native_like_form_still_needs_hydration_review(self):
        html=b'''<form id="application_form" method="post">
        <input name="first_name" required><input name="last_name" required>
        <input name="email" required><input name="resume" type="file" required>
        <button type="submit">Submit</button></form>'''
        result=analyze(html)
        self.assertEqual(result['known_semantic_fields'],['email','first_name','last_name','resume'])
        self.assertEqual(result['static_required_fields'],['email','first_name','last_name','resume'])
        self.assertFalse(result['ready_for_unattended_submission'])
    def test_unrecognized_form_is_not_ready(self):
        result=analyze(b'<html><form id="login"><input name="password"></form></html>')
        self.assertFalse(result['form_identified'])
        self.assertFalse(result['ready_for_unattended_submission'])
if __name__=='__main__':unittest.main()
