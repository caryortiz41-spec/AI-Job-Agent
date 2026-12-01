"""Local draft approval status never means employer-side validation or submission."""
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app
from app.application_questions import draft_status_summary

PROMPT='Describe your approach to infrastructure migrations'

class QuestionQueueDraftStatusTests(unittest.TestCase):
    def test_counts_are_disjoint_and_local_only(self):
        items=[{'review_prompt':PROMPT,'draft_approved_locally':True,'answer_ready':False},
               {'review_prompt':PROMPT,'draft_approved_locally':False,'answer_ready':False},
               {'review_prompt':None,'answer_ready':True,'can_save':False},
               {'review_prompt':None,'answer_ready':False,'can_save':False}]
        self.assertEqual(draft_status_summary(items),{
            'approved_local_drafts':1,'written_answers_needed':1,
            'recognized_answers_ready':1,'other_manual_reviews':1})
    def test_queue_has_separate_statuses_and_one_editor(self):
        rows=[]
        for i,approved in enumerate((True,False),1):
            rows.append({'application_id':i,'job_id':10+i,'company':'Example',
                'title':'IT Engineer','state':'Awaiting User Information',
                'field_key':'manual_review','review_prompt':PROMPT,
                'can_save':False,'answer_ready':False,'draft_approved_locally':False,
                'message':'Manual review required'})
        with patch('app.application_questions.inbox',return_value=rows), \
             patch('app.question_answer_review.approval_statuses',return_value={
                (1,__import__('app.question_answer_review',fromlist=['fingerprint']).fingerprint(PROMPT)):True}):
            with TestClient(app) as client:
                response=client.get('/automatic-applications/questions')
        self.assertEqual(response.status_code,200)
        self.assertIn('<strong>1</strong> written answer(s) to review',response.text)
        self.assertIn('<strong>1</strong> written draft(s) approved locally',response.text)
        self.assertIn('Approved locally — employer review still required',response.text)
        self.assertIn('Written answer needs review or approval',response.text)
        self.assertIn('not submitted or validated by the employer',response.text)
        self.assertEqual(response.text.count('action="/automatic-applications/questions/drafts"'),2)
        self.assertNotIn('method="post"',response.text)
        self.assertNotIn('name="answer"',response.text)
    def test_newer_unapproved_revision_does_not_show_approved_status(self):
        from app.question_answer_review import approval_statuses,save,migrate
        from sqlalchemy import create_engine,text
        from sqlalchemy.pool import StaticPool
        import json
        db=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        with db.begin() as c:
            c.execute(text('CREATE TABLE browser_applications(id INTEGER PRIMARY KEY,state TEXT,issues_json TEXT)'))
            c.execute(text("INSERT INTO browser_applications VALUES(1,'Awaiting User Information',:issues)"),
                {'issues':json.dumps([{'field':'control_1','review_prompt':PROMPT}])})
        migrate(db);save(db,1,PROMPT,'Approved answer',approved=True)
        from app.question_answer_review import fingerprint
        key=(1,fingerprint(PROMPT))
        self.assertTrue(approval_statuses(db,[{'application_id':1,'review_prompt':PROMPT}])[key])
        save(db,1,PROMPT,'Unapproved revision',approved=False)
        self.assertFalse(approval_statuses(db,[{'application_id':1,'review_prompt':PROMPT}])[key])

if __name__=='__main__':unittest.main()
