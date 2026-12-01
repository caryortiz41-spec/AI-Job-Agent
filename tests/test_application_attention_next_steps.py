"""Static read-only next-step recommendations do not approve or submit applications."""
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.application_attention import next_review_step,overview
from app.main import app

class NextStepsTests(unittest.TestCase):
    def test_category_actions_are_exact_local_urls_only(self):
        expected={'authentication':'Review sign-in steps',
                  'failed_preparation':'Inspect preparation failure',
                  'missing_answers':'Review question checklist',
                  'manual_review':'Review manual requirements'}
        for category,label in expected.items():
            with self.subTest(category=category):
                row={'application_id':23,'category':category,'state':'Awaiting User Information'}
                step=next_review_step(row)
                self.assertEqual(step['label'],label)
                self.assertTrue(step['url'].startswith('/automatic-applications/'))
                self.assertNotIn('submit',str(step).casefold())
                self.assertNotIn('apply',str(step).casefold())
    def test_active_preparation_not_treated_as_completed(self):
        result=next_review_step({'application_id':3,'category':'manual_review','state':'Application Started'})
        self.assertEqual(result['label'],'Check interrupted preparation')
    def test_invalid_id_stays_on_review_queue(self):
        for bad in (None,'8',0,-2,True):
            self.assertEqual(next_review_step({'application_id':bad,'category':'manual_review'})['url'],'/automatic-applications')
    def test_start_here_displays_only_first_three_with_no_write_controls(self):
        rows=[]
        for i in range(1,5):
            row={'application_id':i,'company':'Fixture '+str(i),'title':'IT role',
                'state':'Manual Application Required','questions':1,'authentication':False,
                'manual':1,'safe_questions':0,'category':'manual_review',
                'priority':5,'priority_label':'Manual application review',
                'last_category':'Local review','last_at':None,'review_url':f'/automatic-applications/{i}'}
            row['next_step']=next_review_step(row)
            rows.append(row)
        with patch('app.application_attention.overview',return_value=rows):
            with TestClient(app) as client:
                response=client.get('/automatic-applications/questions/attention')
        self.assertEqual(response.status_code,200)
        self.assertIn('id="attention-start-here"',response.text)
        self.assertIn('Review manual requirements',response.text)
        head=response.text.split('id="attention-start-here"',1)[1].split('</section>',1)[0]
        self.assertIn('Fixture 3',head)
        self.assertNotIn('Fixture 4',head)
        self.assertNotIn('method="post"',response.text)

if __name__=='__main__':unittest.main()
