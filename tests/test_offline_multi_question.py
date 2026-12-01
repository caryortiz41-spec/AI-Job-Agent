import json,unittest
from sqlalchemy import create_engine,text
from sqlalchemy.pool import StaticPool
from app.question_answer_review import migrate,save
from app.application_browser.offline_answer_fixture import probe_multiple

P1='Describe your approach to infrastructure migrations'
P2='Explain how you prioritize competing project deadlines'
P3='Describe your preferred approach to team collaboration'
class MultiQuestionTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        with self.engine.begin() as db:
            db.execute(text('CREATE TABLE browser_applications(id INTEGER PRIMARY KEY,state TEXT,issues_json TEXT)'))
            db.execute(text("INSERT INTO browser_applications VALUES(1,'Awaiting User Information',:issues)"),
                {'issues':json.dumps([{'field':f'control_{i}','review_prompt':p} for i,p in enumerate((P1,P2,P3))])})
        migrate(self.engine)
        save(self.engine,1,P1,'Phased migration',approved=True)
        save(self.engine,1,P2,'I prioritize based on impact and deadlines.',approved=True)
        save(self.engine,1,P3,'Clear communication and shared ownership.',approved=True)
        self.fields=[{'prompt':P1,'type':'select','options':['Big bang','Phased migration']},
                     {'prompt':P2,'type':'textarea'},
                     {'prompt':P3,'type':'text','dynamic':True}]
    def test_three_field_batch(self):
        result=probe_multiple(self.engine,1,self.fields)
        self.assertEqual(result['count'],3)
        self.assertTrue(result['filled'])
        self.assertEqual(result['network_requests'],0)
        self.assertFalse(result['submitted'])
        self.assertNotIn('Phased migration',str(result))
    def test_missing_approval_blocks_entire_batch(self):
        save(self.engine,1,P2,'Not yet approved',approved=False)
        result=probe_multiple(self.engine,1,self.fields)
        self.assertFalse(result['filled'])
        self.assertEqual(result['count'],0)
    def test_wrong_label_blocks_entire_batch(self):
        fields=[dict(f) for f in self.fields]
        fields[1]['label']='Explain how you prioritize competing customer requests'
        self.assertEqual(probe_multiple(self.engine,1,fields)['count'],0)
    def test_duplicate_question_blocks_entire_batch(self):
        self.assertEqual(probe_multiple(self.engine,1,[self.fields[0],self.fields[0]])['count'],0)
    def test_unsupported_control_blocks_entire_batch(self):
        fields=[dict(f) for f in self.fields]
        fields[1]['type']='checkbox'
        self.assertEqual(probe_multiple(self.engine,1,fields)['count'],0)
    def test_wrong_application_blocks_entire_batch(self):
        self.assertEqual(probe_multiple(self.engine,2,self.fields)['count'],0)
    def test_nonunique_option_blocks_entire_batch(self):
        fields=[dict(f) for f in self.fields]
        fields[0]['options']=['Phased migration','Phased migration']
        self.assertEqual(probe_multiple(self.engine,1,fields)['count'],0)
    def test_invalid_batch_size(self):
        self.assertFalse(probe_multiple(self.engine,1,[])['filled'])
        self.assertFalse(probe_multiple(self.engine,1,self.fields*4)['filled'])
