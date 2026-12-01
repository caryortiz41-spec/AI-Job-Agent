import json,unittest
from sqlalchemy import create_engine,text
from sqlalchemy.pool import StaticPool
from app.question_answer_review import migrate,save
from app.application_browser.offline_readiness_report import report

P1='Describe your approach to infrastructure migrations'
P2='Explain how you prioritize competing project deadlines'
P3='Describe your preferred approach to team collaboration'
class ReadinessReportTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        with self.engine.begin() as db:
            db.execute(text('CREATE TABLE browser_applications(id INTEGER PRIMARY KEY,state TEXT,issues_json TEXT)'))
            db.execute(text("INSERT INTO browser_applications VALUES(1,'Awaiting User Information',:issues)"),
                {'issues':json.dumps([{'field':f'control_{i}','review_prompt':p} for i,p in enumerate((P1,P2,P3))])})
        migrate(self.engine)
        save(self.engine,1,P1,'Phased migration',approved=True)
        save(self.engine,1,P2,'I prioritize by impact.',approved=True)
        self.fields=[{'prompt':P1,'type':'select','options':['Phased migration','Big bang']},
                     {'prompt':P2,'type':'textarea'},
                     {'prompt':P3,'type':'text','dynamic':True}]
    def test_report_shows_ready_and_manual_review_without_values(self):
        r=report(self.engine,1,self.fields)
        self.assertEqual((r['ready'],r['manual_review'],r['total']),(2,1,3))
        self.assertFalse(r['fully_prepared'])
        self.assertTrue(r['simulation_only'])
        self.assertFalse(r['employer_submitted'])
        self.assertNotIn('Phased migration',str(r))
        self.assertNotIn('I prioritize by impact.',str(r))
    def test_all_approved_is_fully_prepared_synthetic_only(self):
        save(self.engine,1,P3,'Team collaboration answer',approved=True)
        r=report(self.engine,1,self.fields)
        self.assertTrue(r['fully_prepared'])
        self.assertEqual(r['ready'],3)
        self.assertFalse(r['employer_submitted'])
    def test_new_unapproved_revision_revokes_readiness(self):
        save(self.engine,1,P2,'New unapproved revision',approved=False)
        r=report(self.engine,1,self.fields)
        self.assertEqual(r['ready'],1)
        self.assertEqual(r['manual_review'],2)
    def test_duplicate_and_unsafe_fields_are_manual(self):
        r=report(self.engine,1,[self.fields[0],self.fields[0],{'prompt':'What is your password?','type':'text'}])
        self.assertEqual((r['ready'],r['manual_review']),(1,2))
    def test_dropdown_ambiguity_is_manual(self):
        fields=[dict(self.fields[0])]
        fields[0]['options']=['Phased migration','Phased migration']
        self.assertEqual(report(self.engine,1,fields)['manual_review'],1)
    def test_reason_categories_are_distinct(self):
        fields=[dict(self.fields[0]),dict(self.fields[1]),dict(self.fields[2])]
        fields[1]['type']='checkbox'
        r=report(self.engine,1,fields)
        self.assertEqual(r['unsupported_control'],1)
        self.assertEqual(r['missing_approval'],1)
        self.assertEqual(r['ready'],1)
        self.assertEqual(r['manual_attention'],0)

    def test_invalid_batch_rejected(self):
        for fields in ([],[{}]*11,'not fields'):
            with self.assertRaises(ValueError):report(self.engine,1,fields)
    def test_other_application_cannot_reuse_approval(self):
        self.assertEqual(report(self.engine,2,self.fields)['ready'],0)
