"""Home page displays only aggregate local answer state, never answer contents."""
import json
import unittest
from sqlalchemy import create_engine,text
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient
from app.main import app
from app.application_questions import home_question_status
from app.question_answer_review import migrate,save

PROMPT='Describe your approach to infrastructure migrations'

class HomeQuestionStatusTests(unittest.TestCase):
    def setUp(self):
        self.db=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        with self.db.begin() as c:
            c.execute(text('''CREATE TABLE browser_applications(
                id INTEGER PRIMARY KEY,job_id INTEGER,company TEXT,title TEXT,
                state TEXT,issues_json TEXT,updated_at TEXT)'''))
            c.execute(text('''INSERT INTO browser_applications VALUES
                (1,5,'Example','Engineer','Awaiting User Information',:issues,'2026-11-30'),
                (2,6,'Another','Analyst','Awaiting User Information',:issues,'2026-11-30')'''),
                {'issues':json.dumps([{'field':'control_1','review_prompt':PROMPT}])})
        migrate(self.db)
    def test_latest_revision_wins_without_exposing_saved_answer(self):
        save(self.db,1,PROMPT,'PRIVATE ANSWER VALUE',approved=True)
        result=home_question_status(self.db)
        self.assertEqual(result['approved_local_drafts'],1)
        self.assertEqual(result['written_answers_needed'],1)
        self.assertNotIn('PRIVATE ANSWER VALUE',str(result))
        save(self.db,1,PROMPT,'Unapproved revision',approved=False)
        revised=home_question_status(self.db)
        self.assertEqual(revised['approved_local_drafts'],0)
        self.assertEqual(revised['written_answers_needed'],2)
    def test_home_summary_visible_separate_from_jobs_page(self):
        with TestClient(app) as c:
            home=c.get('/')
            jobs=c.get('/jobs')
        self.assertEqual(home.status_code,200)
        self.assertIn('id="home-question-status"',home.text)
        self.assertIn('Review my application questions',home.text)
        self.assertIn('not an employer-validated answer',home.text)
        self.assertEqual(jobs.status_code,200)
        self.assertNotIn('id="home-question-status"',jobs.text)
        self.assertNotIn('method="post"',home.text.split('id="home-question-status"')[1].split('</section>')[0])

if __name__=='__main__':unittest.main()
