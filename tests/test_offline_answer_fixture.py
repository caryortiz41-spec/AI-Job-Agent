"""Browser fixture tests must never navigate to an employer or submit a form."""
import json,unittest
from sqlalchemy import create_engine,text
from sqlalchemy.pool import StaticPool
from app.question_answer_review import migrate,save
from app.application_browser.offline_answer_fixture import probe

PROMPT='Describe your approach to infrastructure migrations'
class OfflineFixtureTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        with self.engine.begin() as db:
            db.execute(text('CREATE TABLE browser_applications(id INTEGER PRIMARY KEY,state TEXT,issues_json TEXT)'))
            db.execute(text("INSERT INTO browser_applications VALUES(1,'Awaiting User Information',:issues)"),
                {'issues':json.dumps([{'field':'control_2','review_prompt':PROMPT}])})
        migrate(self.engine)
    def test_unapproved_cannot_fill(self):
        result=probe(self.engine,1,PROMPT)
        self.assertFalse(result['filled'])
        self.assertEqual(result['network_requests'],0)
        self.assertFalse(result['submitted'])
    def test_approved_exact_question_fills_synthetic_only(self):
        save(self.engine,1,PROMPT,'I managed staged IT infrastructure migrations.',approved=True)
        result=probe(self.engine,1,PROMPT)
        self.assertTrue(result['filled'])
        self.assertEqual(result['network_requests'],0)
        self.assertFalse(result['submitted'])
        self.assertNotIn('I managed',str(result))
    def test_mismatched_label_fails_closed(self):
        save(self.engine,1,PROMPT,'Approved text',approved=True)
        result=probe(self.engine,1,PROMPT,fixture_label='Describe your approach to network deployments')
        self.assertFalse(result['filled'])
    def test_latest_unapproved_revision_blocks(self):
        save(self.engine,1,PROMPT,'Approved text',approved=True)
        save(self.engine,1,PROMPT,'Changed but unapproved',approved=False)
        self.assertFalse(probe(self.engine,1,PROMPT)['filled'])
    def test_sensitive_prompt_rejected(self):
        with self.assertRaises(ValueError):probe(self.engine,1,'What is your account password?')

    def test_approved_text_input(self):
        save(self.engine,1,PROMPT,'Planned migrations',approved=True)
        result=probe(self.engine,1,PROMPT,control_type='text')
        self.assertTrue(result['filled'])
        self.assertEqual(result['network_requests'],0)

    def test_exact_select_option(self):
        save(self.engine,1,PROMPT,'Phased migration',approved=True)
        result=probe(self.engine,1,PROMPT,control_type='select',options=['Big bang','Phased migration'])
        self.assertTrue(result['filled'])
        self.assertFalse(result['submitted'])

    def test_select_missing_or_duplicate_option_fails_closed(self):
        save(self.engine,1,PROMPT,'Phased migration',approved=True)
        for options in (['Big bang'],['Phased migration','Phased migration'],[]):
            self.assertFalse(probe(self.engine,1,PROMPT,control_type='select',options=options)['filled'])

    def test_dynamic_reveal_requires_exact_question(self):
        save(self.engine,1,PROMPT,'Reviewed response',approved=True)
        self.assertTrue(probe(self.engine,1,PROMPT,control_type='text',dynamic=True)['filled'])
        self.assertFalse(probe(self.engine,1,PROMPT,control_type='text',dynamic=True,
            fixture_label='Describe your approach to network deployments')['filled'])

    def test_unsafe_control_types_are_not_filled(self):
        save(self.engine,1,PROMPT,'Approved response',approved=True)
        for kind in ('password','checkbox','radio','file','date','number'):
            result=probe(self.engine,1,PROMPT,control_type=kind)
            self.assertFalse(result['filled'])
            self.assertEqual(result['network_requests'],0)
