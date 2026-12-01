"""Exact-question editor requires review; no browser or employer writes."""
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit,parse_qs
from fastapi.testclient import TestClient
from app.main import app

PROMPT='Describe your approach to infrastructure migrations'
SAMPLE={'application_id':44,'review_prompt':PROMPT}

class QuestionEditorTests(unittest.TestCase):
    def get_editor(self,**kwargs):
        with patch('app.application_questions.inbox',return_value=[SAMPLE]), \
             patch('app.question_answer_review.history',return_value=[]), \
             patch('app.question_answer_review.local_preparation_preview',return_value={'eligible':False,'reason':'No approved answer'}), \
             patch('app.question_answer_review.exact_prompt_suggestions',return_value=[]), \
             patch('app.question_answer_review.select_suggestion',return_value=kwargs.get('copied')):
            with TestClient(app) as client:
                return client.get('/automatic-applications/questions/drafts',params={
                    'application_id':44,'prompt':PROMPT,**({'suggestion_id':5} if 'copied' in kwargs else {})})
    def test_editor_available_before_any_draft_exists(self):
        response=self.get_editor()
        self.assertEqual(response.status_code,200)
        self.assertIn('id="review-answer-editor"',response.text)
        self.assertIn('name="answer"',response.text)
        self.assertIn('name="confirmed"',response.text)
        self.assertNotIn('candidate-secret-value',response.text)
    def test_copied_answer_requires_new_confirmation(self):
        response=self.get_editor(copied='Previously approved sample')
        self.assertEqual(response.status_code,200)
        self.assertIn('Previously approved sample',response.text)
        self.assertIn('not approved',response.text)
        self.assertIn('name="confirmed"',response.text)
    def test_save_is_confirmed_and_returns_to_exact_editor(self):
        with patch('app.question_answer_review.migrate') as migrate, \
             patch('app.question_answer_review.save') as save:
            with TestClient(app) as client:
                blocked=client.post('/automatic-applications/questions/draft',data={
                    'application_id':44,'prompt':PROMPT,'answer':'Reviewed example'},follow_redirects=False)
                self.assertEqual(blocked.status_code,400)
                save.assert_not_called()
                response=client.post('/automatic-applications/questions/draft',data={
                    'application_id':44,'prompt':PROMPT,'answer':'Reviewed example',
                    'confirmed':'true'},follow_redirects=False)
        self.assertEqual(response.status_code,303)
        migrate.assert_called_once()
        save.assert_called_once()
        dest=urlsplit(response.headers['location'])
        self.assertEqual(dest.path,'/automatic-applications/questions/drafts')
        self.assertEqual(parse_qs(dest.query),{'application_id':['44'],'prompt':[PROMPT],'saved':['1']})
        self.assertEqual(dest.fragment,'review-answer-editor')
    def test_other_question_not_visible(self):
        with patch('app.application_questions.inbox',return_value=[SAMPLE]):
            with TestClient(app) as client:
                response=client.get('/automatic-applications/questions/drafts',params={
                    'application_id':44,'prompt':'Describe your approach to cloud incident response'})
        self.assertEqual(response.status_code,404)

if __name__=='__main__':unittest.main()
